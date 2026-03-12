import tkinter as tk
from tkinter import ttk, font as tkfont, messagebox
import threading
import time
import sys
import os
import json
from pathlib import Path
from datetime import datetime

# ── IQ Option API ─────────────────────────────────────────────
try:
    from iqoptionapi.stable_api import IQ_Option
    IQ_DISPONIVEL = True
except ImportError:
    IQ_DISPONIVEL = False

import warnings, logging
warnings.filterwarnings("ignore")
logging.getLogger("websocket").setLevel(logging.CRITICAL)
logging.getLogger("iqoptionapi").setLevel(logging.CRITICAL)
logging.disable(logging.CRITICAL)

# ══════════════════════════════════════════════════════════════
#  PALETA DE CORES  (mantida do FrancisTerminal original)
# ══════════════════════════════════════════════════════════════
BG       = "#0a0c0f"
SURFACE  = "#111318"
CARD     = "#161a22"
BORDER   = "#1e2330"
BORDER2  = "#252c3a"
ACCENT   = "#00d4ff"
GREEN    = "#00e676"
GREEN2   = "#00b856"
RED      = "#ff3d5a"
YELLOW   = "#ffd740"
GRAY     = "#4a5568"
TEXT     = "#e2e8f0"
TEXT2    = "#8899aa"
TEXT3    = "#4a5568"

# ══════════════════════════════════════════════════════════════
#  CONSTANTES
# ══════════════════════════════════════════════════════════════
VERSION  = "v6.0"
LOG_FILE = f"trades_{datetime.now().strftime('%Y%m%d')}.txt"
APP_DIR  = Path(os.getenv('APPDATA', os.path.expanduser('~'))) / 'FrancisTerminal'
CFG_FILE = APP_DIR / 'config.json'

ATIVOS_TESTE = [
    "EURUSD-OTC","GBPUSD-OTC","USDJPY-OTC","AUDUSD-OTC",
    "EURGBP-OTC","GBPJPY-OTC","EURUSD","GBPUSD",
    "USDCAD","USDCAD-OTC","EURJPY-OTC","NZDUSD-OTC",
    "AUDCAD-OTC","EURAUD-OTC","NZDJPY-OTC","AUDJPY-OTC",
    "CADJPY-OTC","CHFJPY-OTC","EURCHF-OTC","GBPCHF-OTC"
]

HORARIOS_RUINS = [
    (0,0,1,0),(8,25,8,35),(9,25,9,35),(17,55,18,5),(22,55,23,59)
]

ultimos_padroes = {}

# ══════════════════════════════════════════════════════════════
#  GERENCIADOR DE RISCO UNIFICADO  (3 modos)
# ══════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════
#  FILTRO DE ATIVOS RUINS
# ══════════════════════════════════════════════════════════════
class FiltroAtivos:
    """
    Monitora o desempenho por ativo em tempo real.
    Bloqueia temporariamente ativos com muitos losses consecutivos
    ou taxa de acerto abaixo do mínimo configurado.

    Parâmetros:
      max_loss_seq   — losses consecutivos para bloquear (ex: 3)
      min_winrate    — winrate mínimo % após N ops (ex: 40%)
      min_ops_wr     — número mínimo de ops para avaliar winrate
      cooldown_ops   — operações em outros ativos antes de desbloquear
    """
    def __init__(self, max_loss_seq=3, min_winrate=40.0,
                 min_ops_wr=5, cooldown_ops=10):
        self.max_loss_seq  = max_loss_seq
        self.min_winrate   = min_winrate
        self.min_ops_wr    = min_ops_wr
        self.cooldown_ops  = cooldown_ops
        self._stats   = {}   # ativo -> {wins, losses, loss_seq, bloqueado, cooldown_restante}
        self._ops_total = 0  # contador global de operações

    def _get(self, ativo):
        if ativo not in self._stats:
            self._stats[ativo] = dict(wins=0, losses=0, loss_seq=0,
                                      bloqueado=False, cooldown_restante=0)
        return self._stats[ativo]

    def registrar(self, ativo: str, resultado: str):
        """Chama após cada resultado: resultado = 'WIN' | 'LOSS' | 'EMPATE'"""
        self._ops_total += 1
        s = self._get(ativo)

        if resultado == "WIN":
            s["wins"]    += 1
            s["loss_seq"] = 0
        elif resultado == "LOSS":
            s["losses"]   += 1
            s["loss_seq"] += 1
        # EMPATE não quebra sequência nem conta

        # Decrementar cooldown de todos os ativos bloqueados a cada op
        for a, st in self._stats.items():
            if st["bloqueado"] and a != ativo:
                st["cooldown_restante"] = max(0, st["cooldown_restante"] - 1)
                if st["cooldown_restante"] == 0:
                    st["bloqueado"] = False

        # Verificar se deve bloquear
        motivo = self._checar_bloqueio(ativo)
        if motivo:
            s["bloqueado"]          = True
            s["cooldown_restante"]  = self.cooldown_ops
            return motivo
        return None

    def _checar_bloqueio(self, ativo):
        s = self._get(ativo)
        if s["bloqueado"]:
            return None  # já estava bloqueado
        # 1) Losses consecutivos
        if s["loss_seq"] >= self.max_loss_seq:
            return f"{s['loss_seq']} losses seguidos"
        # 2) Winrate baixo (após mínimo de ops)
        total = s["wins"] + s["losses"]
        if total >= self.min_ops_wr:
            wr = s["wins"] / total * 100
            if wr < self.min_winrate:
                return f"WR {wr:.0f}% < {self.min_winrate:.0f}%"
        return None

    def esta_bloqueado(self, ativo: str) -> bool:
        return self._get(ativo).get("bloqueado", False)

    def relatorio(self) -> list:
        """Retorna lista de (ativo, wins, losses, wr%, loss_seq, bloqueado)"""
        rows = []
        for a, s in self._stats.items():
            total = s["wins"] + s["losses"]
            wr = round(s["wins"] / total * 100, 1) if total > 0 else 0.0
            rows.append((a, s["wins"], s["losses"], wr, s["loss_seq"], s["bloqueado"], s["cooldown_restante"]))
        return sorted(rows, key=lambda x: x[2], reverse=True)  # mais losses primeiro

    def resetar(self):
        self._stats.clear()
        self._ops_total = 0


class GerenciadorRisco:
    """
    Modos: MARTINGALE | SOROS | RECUPERACAO
    API pública:
      obter_valor_entrada()      -> float
      registrar_resultado(lucro) -> None
      obter_relatorio()          -> dict
      resetar()                  -> None
    """
    MODOS = ["MARTINGALE", "SOROS", "RECUPERACAO"]

    def __init__(self, modo="MARTINGALE", entrada_fixa=5.0,
                 max_niveis=3, multiplicador=2.0, payout=0.80):
        if modo not in self.MODOS:
            raise ValueError(f"Modo inválido. Use: {self.MODOS}")
        self.modo          = modo
        self.entrada_fixa  = float(entrada_fixa)
        self.max_niveis    = int(max_niveis)
        self.multiplicador = float(multiplicador)
        self.payout        = float(payout) / 100 if float(payout) > 1 else float(payout)
        self._reset_estado()
        self.wins = 0
        self.losses = 0
        self.total_profit = 0.0

    # ── público ──────────────────────────────────────────────
    def obter_valor_entrada(self) -> float:
        if self.modo == "RECUPERACAO" and self.em_recuperacao and self.prejuizo_acumulado > 0.01:
            return round(max(self.prejuizo_acumulado / max(self.payout, 0.01), self.entrada_fixa), 2)
        return round(self.current_entry, 2)

    def registrar_resultado(self, lucro: float):
        self.total_profit += lucro
        if lucro > 0:
            self.wins += 1
            self._on_win(lucro)
        elif lucro < 0:
            self.losses += 1
            self._on_loss(abs(lucro))

    def resetar(self):
        self._reset_estado()

    def obter_relatorio(self) -> dict:
        total = self.wins + self.losses
        return {
            "modo":               self.modo,
            "nivel_atual":        self.nivel_atual,
            "proxima_entrada":    self.obter_valor_entrada(),
            "em_recuperacao":     self.em_recuperacao,
            "prejuizo_acumulado": round(self.prejuizo_acumulado, 2),
            "lucro_total":        round(self.total_profit, 2),
            "wins":               self.wins,
            "losses":             self.losses,
            "winrate":            round(self.wins / total * 100, 1) if total > 0 else 0.0,
        }

    # ── privado ──────────────────────────────────────────────
    def _reset_estado(self):
        self.current_entry      = self.entrada_fixa
        self.nivel_atual        = 1
        self.em_recuperacao     = False
        self.prejuizo_acumulado = 0.0

    def _on_win(self, lucro):
        if self.modo == "MARTINGALE":
            self._reset_estado()
        elif self.modo == "SOROS":
            if self.nivel_atual < self.max_niveis:
                self.current_entry = self.entrada_fixa + lucro
                self.nivel_atual  += 1
            else:
                self._reset_estado()
        elif self.modo == "RECUPERACAO":
            if self.em_recuperacao:
                self.prejuizo_acumulado -= lucro
                if self.prejuizo_acumulado <= 0.05:
                    self._reset_estado()
            else:
                if self.nivel_atual < self.max_niveis:
                    self.current_entry = self.entrada_fixa + lucro
                    self.nivel_atual  += 1
                else:
                    self._reset_estado()

    def _on_loss(self, valor):
        if self.modo == "MARTINGALE":
            if self.nivel_atual < self.max_niveis:
                self.current_entry     *= self.multiplicador
                self.nivel_atual       += 1
                self.em_recuperacao     = True
                self.prejuizo_acumulado += valor
            else:
                self._reset_estado()
        elif self.modo == "SOROS":
            self._reset_estado()
        elif self.modo == "RECUPERACAO":
            self.em_recuperacao      = True
            self.prejuizo_acumulado += valor
            self.current_entry       = self.entrada_fixa
            self.nivel_atual         = 1

# ══════════════════════════════════════════════════════════════
#  FUNÇÕES UTILITÁRIAS
# ══════════════════════════════════════════════════════════════
def horario_ok():
    h, m = datetime.now().hour, datetime.now().minute
    atual = h * 60 + m
    for h1, m1, h2, m2 in HORARIOS_RUINS:
        if (h1*60+m1) <= atual <= (h2*60+m2):
            return False, f"{h1:02d}:{m1:02d}-{h2:02d}:{m2:02d}"
    return True, ""

def garantir_conexao(iq):
    try:
        if not iq.check_connect():
            iq.connect()
            time.sleep(2)
        return iq.check_connect()
    except:
        return False

def get_candles(iq, ativo, tf_seconds=60, qtd=100):
    for tentativa in range(3):
        try:
            if not garantir_conexao(iq):
                time.sleep(2)
                continue
            candles = iq.get_candles(ativo, tf_seconds, qtd, int(time.time()))
            if candles and len(candles) >= 5:
                return candles
        except:
            if tentativa < 2:
                time.sleep(2)
    return []

def cor_vela(c):
    if c['close'] > c['open']:  return  1
    if c['close'] < c['open']:  return -1
    return 0

def executar_compra(iq, valor, ativo, direcao, duracao):
    variacoes = [ativo]
    if "-OTC" in ativo:
        variacoes.append(ativo.replace("-OTC", ""))
    else:
        variacoes.append(ativo + "-OTC")
    for a in variacoes:
        try:
            if not garantir_conexao(iq):
                time.sleep(2)
                continue
            status, order_id = iq.buy(valor, a, direcao, duracao)
            if status and order_id:
                return True, order_id, a
        except:
            pass
        time.sleep(1)
    return False, None, ativo

def verificar_resultado(iq, order_id, valor_entrada, saldo_antes, tf_seconds=60):
    """Aguarda apenas o restante da vela atual + margem, depois verifica resultado."""
    agora  = time.time()
    falta  = tf_seconds - (agora % tf_seconds)
    espera = max(5, int(falta) + 4)
    time.sleep(espera)

    for i in range(12):
        try:
            check, win = iq.check_win_v4(order_id)
            if check:
                profit = float(win)
                if profit != 0:
                    return profit
                break
        except:
            pass
        try:
            r = iq.check_win_v3(order_id)
            if isinstance(r, (tuple, list)) and len(r) >= 2 and r[0]:
                return float(r[1]) if r[1] is not None else 0.0
        except:
            pass
        try:
            history = iq.get_optioninfo_v2(10)
            if history and "msg" in history:
                for opt in history["msg"].get("closed_options", []):
                    if str(opt.get("id")) == str(order_id):
                        s   = opt.get("status", "")
                        amt = float(opt.get("amount", valor_entrada))
                        if s == "win":    return float(opt.get("win", 0)) - amt
                        elif s == "loose": return -amt
                        else:              return 0.0
        except:
            pass
        time.sleep(2)

    try:
        return round(iq.get_balance() - saldo_antes, 2)
    except:
        return 0.0

def descobrir_ativos(iq):
    try:
        todos   = iq.get_all_open_time()
        abertos = {}
        for cat in ("turbo", "binary"):
            for nome, info in todos.get(cat, {}).items():
                if info.get("open", False):
                    abertos[nome.upper()] = True
    except:
        abertos = {}
    ok = []
    for ativo in ATIVOS_TESTE:
        variacoes = [ativo]
        if "-OTC" in ativo:
            variacoes.append(ativo.replace("-OTC", ""))
        else:
            variacoes.append(ativo + "-OTC")
        encontrado = next((v for v in variacoes if abertos.get(v.upper())), None)
        ok.append((encontrado or ativo, bool(encontrado)))
    return ok

def log_trade_file(par, direcao, valor, resultado, profit, score, saldo, estrategia):
    ts    = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linha = (f"{ts} | {par:<15} | {direcao.upper():<4} | {resultado:<8} | "
             f"R$ {profit:+.2f} | {estrategia:<15} | score={score}\n")
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(linha)
    except:
        pass

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIAS (todas retornam: direcao | None, score, detalhe)
# ══════════════════════════════════════════════════════════════

# ── MHI 1 — Minoria 3 velas ──────────────────────────────────
def analisar_mhi(candles, ativo=None):
    try:
        agora_ts      = time.time()
        validos       = [c for c in candles if c.get('from', 0) + 60 <= agora_ts]
        analise       = (validos if len(validos) >= 3 else candles)[-3:]
        verdes        = sum(1 for c in analise if float(c['close']) > float(c['open']))
        vermelhas     = len(analise) - verdes
        if verdes > vermelhas:
            return "put",  85, f"🎲 MHI: {verdes}V/{vermelhas}R → PUT"
        elif vermelhas > verdes:
            return "call", 85, f"🎲 MHI: {verdes}V/{vermelhas}R → CALL"
        else:
            return None, 0, "🎲 MHI: Empate"
    except:
        return None, 0, "Erro MHI"

# ── R7 — Minoria 5 velas ─────────────────────────────────────
def analisar_r7(candles, ativo=None):
    try:
        if len(candles) < 5:
            return None, 0, "Candles insuficientes"
        agora_ts      = time.time()
        validos       = [c for c in candles if c.get('from', 0) + 60 <= agora_ts]
        analise       = (validos if len(validos) >= 5 else candles)[-5:]
        verdes        = sum(1 for c in analise if float(c['close']) > float(c['open']))
        vermelhas     = len(analise) - verdes
        if verdes > vermelhas:
            return "put",  85, f"🧩 R7: {verdes}V/{vermelhas}R → PUT"
        elif vermelhas > verdes:
            return "call", 85, f"🧩 R7: {verdes}V/{vermelhas}R → CALL"
        else:
            return None, 0, "🧩 R7: Empate"
    except:
        return None, 0, "Erro R7"

# ── Ciclos Probabilísticos ────────────────────────────────────
def analisar_ciclos(candles, ativo):
    try:
        if len(candles) < 20:
            return None, 0, "Candles insuficientes"
        global ultimos_padroes

        def cv(c):
            cl, op = float(c['close']), float(c['open'])
            return 1 if cl > op else (-1 if cl < op else 0)

        padrao = None
        # Busca padrão AZUL (3 iguais após 1 diferente) ou ROSA (alternado)
        for i in range(2, min(len(candles) - 5, 60)):
            h = [cv(candles[-i - j]) for j in range(5)]
            if 0 in h:
                continue
            # AZUL: ...X A A A → entrada contrária
            if h[4] != h[3] and h[3] == h[2] and h[2] == h[1]:
                padrao = 'AZUL'; break
            # ROSA: ...A B A B → alternado
            if h[4] == h[2] == h[0] and h[3] == h[1] and h[4] != h[3]:
                padrao = 'ROSA'; break
            # DUPLA: dois pares iguais seguidos → entrada contrária ao par
            if h[3] == h[2] and h[1] == h[0] and h[2] != h[1]:
                padrao = 'DUPLA'; break

        if padrao:
            ultimos_padroes[ativo] = padrao
        padrao = padrao or ultimos_padroes.get(ativo)
        if not padrao:
            return None, 0, "Ciclos: sem padrão detectado"

        c1 = cv(candles[-1])   # vela mais recente fechada
        c2 = cv(candles[-2])
        c3 = cv(candles[-3])

        if c1 == 0:
            return None, 0, "Ciclos: vela atual é doji"

        if padrao == 'AZUL':
            # 3 velas iguais → entra contrária
            if c3 == c2 == c1:
                direcao = "put" if c1 == 1 else "call"
                return direcao, 82, f"🔵 Ciclos AZUL: 3x{'V' if c1==1 else 'R'} → {direcao.upper()}"
        elif padrao == 'ROSA':
            # Alternado → entra na cor esperada
            if c2 != c1:
                direcao = "call" if c1 == -1 else "put"
                return direcao, 80, f"🔵 Ciclos ROSA: alternado → {direcao.upper()}"
        elif padrao == 'DUPLA':
            # Dois pares → entra contrária ao último par
            if c2 == c1:
                direcao = "put" if c1 == 1 else "call"
                return direcao, 78, f"🔵 Ciclos DUPLA: par {'VV' if c1==1 else 'RR'} → {direcao.upper()}"

        return None, 0, f"Ciclos: padrão={padrao}, sem gatilho"
    except Exception as e:
        return None, 0, f"Erro Ciclos: {e}"

# ── Harami Pro (Bollinger) ────────────────────────────────────
def _sma(values, period):
    return sum(values[-period:]) / period if len(values) >= period else None

def _stdev(values, period):
    if len(values) < period: return None
    m = sum(values[-period:]) / period
    return (sum((v - m)**2 for v in values[-period:]) / period) ** 0.5

def analisar_harami(candles, ativo=None):
    try:
        if len(candles) < 25:
            return None, 0, "Candles insuficientes"
        closes = [float(c['close']) for c in candles]
        opens  = [float(c['open'])  for c in candles]
        sma    = _sma(closes, 14)
        desvio = _stdev(closes, 20)
        if sma is None or desvio is None:
            return None, 0, "Harami: sem dados"
        upper = sma + desvio * 2.5
        lower = sma - desvio * 2.5
        o2, c2 = opens[-3], closes[-3]
        o1, c1 = opens[-2], closes[-2]
        preco  = closes[-1]
        h_alta  = o2 > c2 and o1 < c1 and o1 > c2 and c1 < o2
        h_baixa = o2 < c2 and o1 > c1 and o1 < c2 and c1 > o2
        if h_alta  and preco >= lower * 0.998:
            return "call", 85, "🔷 Harami alta"
        if h_baixa and preco <= upper * 1.002:
            return "put",  85, "🔷 Harami baixa"
        return None, 0, "Harami: sem padrão"
    except:
        return None, 0, "Erro Harami"

# ── Dupla Confirmação (Ciclos + Harami com consenso) ──────────
def analisar_dupla(candles, ativo):
    dir_c, sc_c, det_c = analisar_ciclos(candles, ativo)
    dir_h, sc_h, det_h = analisar_harami(candles)
    if dir_c and dir_h and dir_c == dir_h:
        return dir_c, 95, f"✅ DUPLA: {dir_c.upper()} ({det_c} + {det_h})"
    if dir_c and dir_h and dir_c != dir_h:
        return None, 0, "Dupla: conflito"
    return None, 0, "Dupla: sem consenso"

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 6 — MagLine (EMA adaptativa)
# ══════════════════════════════════════════════════════════════
import math

def _ema_series(values, period):
    if len(values) < period:
        return []
    k = 2 / (period + 1)
    result = [sum(values[:period]) / period]
    for v in values[period:]:
        result.append(v * k + result[-1] * (1 - k))
    return result

def _sma_val(values, period):
    if len(values) < period:
        return None
    return sum(values[-period:]) / period

def _wma(values, period):
    if len(values) < period:
        return None
    w = list(range(1, period + 1))
    return sum(v * w[i] for i, v in enumerate(values[-period:])) / sum(w)

def analisar_magline(candles, ativo=None, periodos=20):
    try:
        if len(candles) < periodos + 5:
            return None, 0, "MagLine: candles insuficientes"
        closes = [float(c['close']) for c in candles]
        mag = closes[0]
        mag_series = [mag]
        for i in range(1, len(closes)):
            clos = closes[i]
            ratio = clos / mag if mag != 0 else 1
            mag += (clos - mag) / (periodos * (ratio ** 4))
            mag = round(mag, 6)
            mag_series.append(mag)
        if len(mag_series) < 3:
            return None, 0, "MagLine: série curta"
        m_atual  = mag_series[-1]
        m_ant    = mag_series[-2]
        m_ant2   = mag_series[-3]
        subindo  = m_atual > m_ant > m_ant2
        caindo   = m_atual < m_ant < m_ant2
        preco    = closes[-1]
        if subindo and preco > m_atual:
            return "call", 82, f"📈 MagLine subindo | preço={preco:.5f} mag={m_atual:.5f}"
        if caindo and preco < m_atual:
            return "put",  82, f"📉 MagLine caindo  | preço={preco:.5f} mag={m_atual:.5f}"
        return None, 0, "MagLine: sem tendência clara"
    except Exception as e:
        return None, 0, f"Erro MagLine: {e}"

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 7 — TRIX (Triple EMA Momentum)
# ══════════════════════════════════════════════════════════════
def analisar_trix(candles, ativo=None, length=12, signal_len=8):
    try:
        if len(candles) < length * 3 + signal_len + 5:
            return None, 0, "TRIX: candles insuficientes"
        closes = [float(c['close']) for c in candles]
        ema1 = _ema_series(closes, length)
        ema2 = _ema_series(ema1, length)
        ema3 = _ema_series(ema2, length)
        if len(ema3) < signal_len + 2:
            return None, 0, "TRIX: série muito curta"
        trix_vals = []
        for i in range(1, len(ema3)):
            if ema3[i-1] != 0:
                trix_vals.append(10000 * (ema3[i] - ema3[i-1]) / ema3[i-1])
        if len(trix_vals) < signal_len + 2:
            return None, 0, "TRIX: TRIX curto"
        sig_series = _ema_series(trix_vals, signal_len)
        if len(sig_series) < 2:
            return None, 0, "TRIX: sinal curto"
        trix_now  = trix_vals[-1]
        trix_prev = trix_vals[-2]
        sig_now   = sig_series[-1]
        sig_prev  = sig_series[-2]
        cross_up   = trix_prev < sig_prev and trix_now > sig_now
        cross_down = trix_prev > sig_prev and trix_now < sig_now
        if cross_up:
            score = 88 if trix_now > 0 else 75
            return "call", score, f"⚡ TRIX cross UP | trix={trix_now:.4f} sig={sig_now:.4f}"
        if cross_down:
            score = 88 if trix_now < 0 else 75
            return "put",  score, f"⚡ TRIX cross DOWN | trix={trix_now:.4f} sig={sig_now:.4f}"
        return None, 0, "TRIX: aguardando cruzamento"
    except Exception as e:
        return None, 0, f"Erro TRIX: {e}"

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 8 — VWAP Midas
# ══════════════════════════════════════════════════════════════
def analisar_vwap(candles, ativo=None, janela=50):
    try:
        if len(candles) < 10:
            return None, 0, "VWAP: candles insuficientes"
        recentes = candles[-janela:]
        num = 0.0
        den = 0.0
        vwap_series = []
        for c in recentes:
            preco = float(c.get('close', 0))
            vol   = float(c.get('volume', 1)) or 1.0
            num  += preco * vol
            den  += vol
            vwap_series.append(num / den)
        if len(vwap_series) < 3:
            return None, 0, "VWAP: série curta"
        vwap_now  = vwap_series[-1]
        vwap_prev = vwap_series[-2]
        preco_now  = float(candles[-1]['close'])
        preco_prev = float(candles[-2]['close'])
        rom_up   = preco_prev <= vwap_prev and preco_now > vwap_now
        rom_down = preco_prev >= vwap_prev and preco_now < vwap_now
        dist = abs(preco_now - vwap_now) / vwap_now * 100
        if rom_up and dist < 0.5:
            return "call", 80, f"💧 VWAP rompe cima | dist={dist:.3f}% vwap={vwap_now:.5f}"
        if rom_down and dist < 0.5:
            return "put",  80, f"💧 VWAP rompe baixo | dist={dist:.3f}% vwap={vwap_now:.5f}"
        if preco_now > vwap_now * 1.002:
            return "call", 70, f"💧 VWAP tendência alta | {preco_now:.5f} > {vwap_now:.5f}"
        if preco_now < vwap_now * 0.998:
            return "put",  70, f"💧 VWAP tendência baixa | {preco_now:.5f} < {vwap_now:.5f}"
        return None, 0, "VWAP: preço na zona neutra"
    except Exception as e:
        return None, 0, f"Erro VWAP: {e}"

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 9 — Suporte & Resistência Automático
# ══════════════════════════════════════════════════════════════
def analisar_sr(candles, ativo=None, janelas=(10, 30, 60), tolerancia=0.001):
    try:
        if len(candles) < 65:
            return None, 0, "S/R: candles insuficientes"
        highs  = [float(c['max'])   for c in candles]
        lows   = [float(c['min'])   for c in candles]
        closes = [float(c['close']) for c in candles]
        preco  = closes[-1]
        niveis_res = []
        niveis_sup = []
        for j in janelas:
            if len(highs) >= j:
                niveis_res.append(max(highs[-j:-1]))
                niveis_sup.append(min(lows[-j:-1]))
        if not niveis_res:
            return None, 0, "S/R: sem níveis"
        for r in niveis_res:
            if abs(preco - r) / r < tolerancia:
                if float(candles[-1]['close']) < float(candles[-1]['open']):
                    return "put", 83, f"🔴 S/R resistência {r:.5f} | toque + vela vermelha"
        for s in niveis_sup:
            if abs(preco - s) / s < tolerancia:
                if float(candles[-1]['close']) > float(candles[-1]['open']):
                    return "call", 83, f"🟢 S/R suporte {s:.5f} | toque + vela verde"
        return None, 0, "S/R: preço fora dos níveis"
    except Exception as e:
        return None, 0, f"Erro S/R: {e}"

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 10 — Fibonacci Retração (RETR M5 ELITE)
# ══════════════════════════════════════════════════════════════
def analisar_fibo(candles, ativo=None, tolerancia=0.0015):
    try:
        if len(candles) < 5:
            return None, 0, "Fibo: candles insuficientes"
        ref   = candles[-2]
        high  = float(ref['max'])
        low   = float(ref['min'])
        close = float(ref['close'])
        open_ = float(ref['open'])
        M0 = (low + high) / 2
        if close < open_:
            Tx1 = M0 + (high - M0) * 0.236
            Tx2 = M0 + (high - M0) * 0.618
            Tx3 = M0 + (low  - M0) * 0.236
            Tx4 = M0 + (low  - M0) * 0.530
        else:
            Tx1 = M0 + (high - M0) * 0.530
            Tx2 = M0 + (high - M0) * 0.236
            Tx3 = M0 + (low  - M0) * 0.618
            Tx4 = M0 + (low  - M0) * 0.236
        niveis_res = [high, Tx1, Tx2]
        niveis_sup = [low,  Tx3, Tx4]
        preco_atual = float(candles[-1]['close'])
        alta_atual  = float(candles[-1]['close']) > float(candles[-1]['open'])
        for nr in niveis_res:
            if abs(preco_atual - nr) / nr < tolerancia and not alta_atual:
                return "put", 84, f"📐 Fibo resistência {nr:.5f} (M0={M0:.5f})"
        for ns in niveis_sup:
            if abs(preco_atual - ns) / ns < tolerancia and alta_atual:
                return "call", 84, f"📐 Fibo suporte {ns:.5f} (M0={M0:.5f})"
        return None, 0, f"Fibo: fora de nível (M0={M0:.5f})"
    except Exception as e:
        return None, 0, f"Erro Fibo: {e}"

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 11 — BB Cross (Compra/Venda por SMA)
# ══════════════════════════════════════════════════════════════
def analisar_bb_cross(candles, ativo=None, fast=1, slow=34, signal=5):
    try:
        if len(candles) < slow + signal + 5:
            return None, 0, "BB Cross: candles insuficientes"
        closes = [float(c['close']) for c in candles]
        sma_fast_series = [_sma_val(closes[:i+1], fast) for i in range(len(closes)) if i >= fast - 1]
        sma_slow_series = [_sma_val(closes[:i+1], slow) for i in range(len(closes)) if i >= slow - 1]
        n = min(len(sma_fast_series), len(sma_slow_series))
        if n < signal + 2:
            return None, 0, "BB Cross: série curta"
        buf1 = [sma_fast_series[-n+i] - sma_slow_series[-n+i] for i in range(n)]
        buf2 = []
        for i in range(len(buf1)):
            w = _wma(buf1[:i+1], signal)
            if w is not None:
                buf2.append(w)
        if len(buf2) < 2:
            return None, 0, "BB Cross: WMA curta"
        b1_now  = buf1[-1]
        b1_prev = buf1[-2]
        b2_now  = buf2[-1]
        b2_prev = buf2[-2]
        if b1_now > b2_now and b1_prev < b2_prev:
            return "call", 86, f"📊 BB Cross CALL | buf1={b1_now:.6f} > buf2={b2_now:.6f}"
        if b1_now < b2_now and b1_prev > b2_prev:
            return "put",  86, f"📊 BB Cross PUT  | buf1={b1_now:.6f} < buf2={b2_now:.6f}"
        return None, 0, "BB Cross: sem cruzamento"
    except Exception as e:
        return None, 0, f"Erro BB Cross: {e}"

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 12 — DUPLA PLUS (MagLine + TRIX)
# ══════════════════════════════════════════════════════════════
def analisar_dupla_plus(candles, ativo=None):
    dir_m, sc_m, det_m = analisar_magline(candles, ativo)
    dir_t, sc_t, det_t = analisar_trix(candles, ativo)
    if dir_m and dir_t and dir_m == dir_t:
        score = min(98, (sc_m + sc_t) // 2 + 10)
        return dir_m, score, f"🔥 DUPLA PLUS {dir_m.upper()} | {det_m} + {det_t}"
    if dir_m and dir_t and dir_m != dir_t:
        return None, 0, "DUPLA PLUS: conflito MagLine vs TRIX"
    return None, 0, "DUPLA PLUS: sem consenso"

# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 13 — TRIPLA ELITE (TRIX + Fibo + S/R)
# ══════════════════════════════════════════════════════════════
def analisar_tripla_elite(candles, ativo=None):
    dir_t, sc_t, det_t = analisar_trix(candles, ativo)
    dir_f, sc_f, det_f = analisar_fibo(candles, ativo)
    dir_s, sc_s, det_s = analisar_sr(candles, ativo)
    sinais = [(d, s, det, nm) for d, s, det, nm in
              [(dir_t, sc_t, det_t, "TRIX"),
               (dir_f, sc_f, det_f, "Fibo"),
               (dir_s, sc_s, det_s, "SR")] if d]
    # 3/3 — score máximo
    if len(sinais) == 3 and len(set(d for d, _, _, _ in sinais)) == 1:
        score = min(99, sum(s for _, s, _, _ in sinais) // 3 + 15)
        return sinais[0][0], score, f"👑 TRIPLA ELITE {sinais[0][0].upper()} | TRIX+Fibo+SR | score={score}"
    # 2/3 — TRIX OBRIGATÓRIO para evitar falso positivo Fibo+SR sozinhos
    if len(sinais) == 2 and len(set(d for d, _, _, _ in sinais)) == 1:
        nomes = [nm for _, _, _, nm in sinais]
        if "TRIX" not in nomes:
            return None, 0, f"TRIPLA ELITE: 2/3 mas sem TRIX (Fibo+SR insuficiente)"
        score = min(93, sum(s for _, s, _, _ in sinais) // 2 + 8)
        return sinais[0][0], score, f"⭐ TRIPLA ELITE (2/3) {sinais[0][0].upper()} | {'+'.join(nomes)} | score={score}"
    return None, 0, f"TRIPLA ELITE: {len(sinais)} sinal(ais), sem consenso"


# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 14 — TORRES GÊMEAS  (v3 — filtros rigorosos)
#
#  CORREÇÕES v3:
#  1. Tolerância reduzida: 0.0003 → 0.0015 (highs/lows realmente iguais)
#  2. Torres devem ser MÁXIMAS/MÍNIMAS LOCAIS reais:
#     - TOPO: high da torre deve ser > todos os highs entre A e B
#     - FUNDO: low da torre deve ser < todos os lows entre A e B
#  3. Distância mínima entre torres: pelo menos 2 velas entre A e B
#  4. Mercado lateral bloqueado: se range das últimas 8 velas for
#     menor que 2x o corpo médio, é lateralização → sem entrada
#  5. Torre B deve ter corpo significativo (não doji/micro-vela)
# ══════════════════════════════════════════════════════════════
def analisar_torres_gemeas(candles, ativo=None, tolerancia=0.0015, janela=40):
    """
    Torres Gêmeas v4 — lógica limpa e testada.

    Detecta topo duplo e fundo duplo reais:
      - Torre A: extremo local no histórico
      - Torre B: candles[-2] (última vela fechada)
      - High(A) ≈ High(B) → topo gêmeo
      - Low(A)  ≈ Low(B)  → fundo gêmeo
      - Nenhuma vela entre A e B pode ultrapassar o extremo
      - Entrada em candles[-1] (vela atual)

    Direção:
      Topo gêmeo: cor da torre B (verde→CALL força; vermelho→PUT rejeição)
      Fundo gêmeo: cor da torre B (verde→CALL suporte; vermelho→PUT fraqueza)
    """
    try:
        n = len(candles)
        if n < janela + 4:
            return None, 0, "Torres Gêmeas: candles insuficientes"

        def _high(c):  return float(c["max"])
        def _low(c):   return float(c["min"])
        def _close(c): return float(c["close"])
        def _open(c):  return float(c["open"])
        def _cor(c):
            cl, op = _close(c), _open(c)
            return 1 if cl > op else (-1 if cl < op else 0)
        def _corpo(c): return abs(_close(c) - _open(c))

        # ── Corpo médio de referência (últimas 30 velas, excluindo B e atual) ──
        ref = candles[-32:-2] if n >= 32 else candles[:-2]
        corpo_medio = sum(_corpo(c) for c in ref) / len(ref) if ref else 1e-9

        # ── Torre B = candles[-2] (última vela completamente fechada) ──────────
        b       = candles[-2]
        cor_b   = _cor(b)
        high_b  = _high(b)
        low_b   = _low(b)
        corpo_b = _corpo(b)

        # Torre B precisa ter corpo ACIMA da média (torre real se destaca)
        if cor_b == 0 or corpo_b < corpo_medio * 1.2:
            return None, 0, (f"Torres Gêmeas: torre B fraca "
                             f"(corpo={corpo_b:.5f} < 1.2x média={corpo_medio:.5f})")

        # ── Janela de busca da Torre A ──────────────────────────────────────────
        # Histórico = candles[-(janela+2):-2]  (excluindo B=[-2] e atual=[-1])
        hist = candles[-(janela + 2):-2]
        # hist[0] = mais antiga, hist[-1] = mais recente (vizinha de B)

        sinal_topo  = None
        sinal_fundo = None

        for i in range(len(hist) - 1, -1, -1):   # do mais recente ao mais antigo
            a       = hist[i]
            cor_a   = _cor(a)
            high_a  = _high(a)
            low_a   = _low(a)
            corpo_a = _corpo(a)

            # Torre A precisa ter corpo real
            if cor_a == 0 or corpo_a < corpo_medio * 1.0:
                continue

            # Separação mínima: 1 vela entre A e B (i < len(hist)-1 garante isso,
            # pois hist[-1] é a vizinha imediata de B)
            # Para i = len(hist)-1 → não há velas entre A e B → pular
            sep = (len(hist) - 1) - i   # número de velas entre A e B no hist
            if sep < 1:
                continue

            # Velas entre A e B
            entre = hist[i + 1:]   # hist[i+1 .. len(hist)-1]

            # ── TOPO GÊMEO ───────────────────────────────────────────────────
            if sinal_topo is None:
                dist = abs(high_a - high_b) / max(high_a, high_b)
                if dist <= tolerancia:
                    # Nenhuma vela entre A e B pode ter high maior que as torres
                    topo_ref     = max(high_a, high_b)
                    highs_entre  = [_high(c) for c in entre]
                    entre_limpo  = (not highs_entre) or max(highs_entre) <= topo_ref * 1.0008

                    # Torre B deve ser local máximo recente
                    # (high_b maior ou igual que as 3 velas imediatamente antes de B)
                    viz = candles[-5:-2]
                    b_destaca = all(_high(v) <= high_b * 1.0008 for v in viz)

                    if entre_limpo and b_destaca:
                        dir_ = "call" if cor_b == 1 else "put"
                        sinal_topo = (dir_, 87,
                            f"🏰 Torres TOPO | dist={dist*100:.3f}% | sep={sep}v "
                            f"| resist={high_b:.5f} → {dir_.upper()}")

            # ── FUNDO GÊMEO ──────────────────────────────────────────────────
            if sinal_fundo is None:
                dist = abs(low_a - low_b) / max(low_a, low_b)
                if dist <= tolerancia:
                    fundo_ref    = min(low_a, low_b)
                    lows_entre   = [_low(c) for c in entre]
                    entre_limpo  = (not lows_entre) or min(lows_entre) >= fundo_ref * 0.9992

                    viz = candles[-5:-2]
                    b_destaca = all(_low(v) >= low_b * 0.9992 for v in viz)

                    if entre_limpo and b_destaca:
                        dir_ = "call" if cor_b == 1 else "put"
                        sinal_fundo = (dir_, 87,
                            f"🏰 Torres FUNDO | dist={dist*100:.3f}% | sep={sep}v "
                            f"| sup={low_b:.5f} → {dir_.upper()}")

            if sinal_topo and sinal_fundo:
                break

        # ── Retorno ──────────────────────────────────────────────────────────
        if sinal_topo and sinal_fundo:
            if sinal_topo[0] == sinal_fundo[0]:
                return sinal_topo[0], 95, f"🏰🏰 Torres DUPLA {sinal_topo[0].upper()} (topo+fundo)"
            # Conflito: prioriza topo (resistência é mais confiável)
            return sinal_topo[0], sinal_topo[1] - 5, sinal_topo[2] + " [conflito c/ fundo]"

        if sinal_topo:  return sinal_topo
        if sinal_fundo: return sinal_fundo

        return None, 0, "Torres Gêmeas: sem par de extremos locais confirmado"

    except Exception as e:
        return None, 0, f"Erro Torres Gêmeas: {e}"


# ══════════════════════════════════════════════════════════════
#  ESTRATÉGIA 15 — QUEBRA DE TENDÊNCIA
#  Lógica baseada no print 2:
#  - Identifica sequência de velas em tendência ascendente (altas crescentes)
#  - Quando há 5+ velas predominantemente verdes ascendentes E:
#    a) A 6ª/7ª vela mostra rompimento (fecha abaixo do baixo anterior), OU
#    b) Há perda de força (corpo cada vez menor nas últimas 2-3 velas)
#    c) Ou a vela atual é vermelha rompendo a linha de tendência
#  → Entra vendido (PUT)
#
#  Lógica inversa para tendência descendente → CALL
# ══════════════════════════════════════════════════════════════
def analisar_quebra_tendencia(candles, ativo=None, min_velas=5, max_velas=8):
    try:
        if len(candles) < min_velas + 4:
            return None, 0, "Quebra Tendência: candles insuficientes"

        def cor(c):
            cl, op = float(c["close"]), float(c["open"])
            return 1 if cl > op else (-1 if cl < op else 0)

        def corpo(c):
            return abs(float(c["close"]) - float(c["open"]))

        def high(c): return float(c["max"])
        def low(c):  return float(c["min"])
        def close(c): return float(c["close"])
        def open_(c): return float(c["open"])

        # ── Analisa tendência ASCENDENTE (busca PUT) ──────────
        for n_velas in range(max_velas, min_velas - 1, -1):
            seq = candles[-(n_velas + 2):-1]  # sequência antes da vela atual
            if len(seq) < n_velas:
                continue

            seq_tend = seq[-n_velas:]
            verdes    = sum(1 for c in seq_tend if cor(c) == 1)
            vermelhas = sum(1 for c in seq_tend if cor(c) == -1)

            # Precisa de maioria verde (pelo menos 60%)
            if verdes < n_velas * 0.6:
                continue

            # Confirma ascendência: closes crescendo
            closes = [close(c) for c in seq_tend]
            ascendente = sum(1 for i in range(1, len(closes)) if closes[i] >= closes[i-1])
            if ascendente < len(closes) * 0.6:
                continue

            # Agora verifica sinais de enfraquecimento / rompimento
            vela_atual = candles[-1]
            vela_ant   = candles[-2]
            vela_ant2  = candles[-3]

            # Critério 1: Rompimento — vela atual vermelha fecha abaixo do low anterior
            if cor(vela_atual) == -1 and close(vela_atual) < low(vela_ant):
                return "put", 92, (
                    f"📉 Quebra Tendência: {n_velas} velas altas | "
                    f"ROMPIMENTO baixo | velas verdes={verdes}/{n_velas}"
                )

            # Critério 2: Perda de força — últimas 3 velas com corpo decrescente
            corpos = [corpo(seq_tend[-3]), corpo(seq_tend[-2]), corpo(seq_tend[-1])]
            perda_forca = corpos[0] > corpos[1] > corpos[2] and corpos[2] < corpos[0] * 0.4
            if perda_forca and cor(vela_atual) == -1:
                return "put", 88, (
                    f"📉 Quebra Tendência: {n_velas} velas altas | "
                    f"PERDA DE FORÇA | corpo final={corpos[2]:.5f} vs inicial={corpos[0]:.5f}"
                )

            # Critério 3: 7ª vela vermelha após 6 verdes consecutivas
            verdes_consec = 0
            for c in reversed(seq_tend):
                if cor(c) == 1: verdes_consec += 1
                else: break
            if verdes_consec >= 5 and cor(vela_atual) == -1:
                return "put", 86, (
                    f"📉 Quebra Tendência: {verdes_consec} verdes consecutivas | "
                    f"vela vermelha = reversão"
                )

        # ── Analisa tendência DESCENDENTE (busca CALL) ────────
        for n_velas in range(max_velas, min_velas - 1, -1):
            seq = candles[-(n_velas + 2):-1]
            if len(seq) < n_velas:
                continue

            seq_tend  = seq[-n_velas:]
            vermelhas = sum(1 for c in seq_tend if cor(c) == -1)
            verdes    = sum(1 for c in seq_tend if cor(c) == 1)

            if vermelhas < n_velas * 0.6:
                continue

            closes = [close(c) for c in seq_tend]
            descendente = sum(1 for i in range(1, len(closes)) if closes[i] <= closes[i-1])
            if descendente < len(closes) * 0.6:
                continue

            vela_atual = candles[-1]
            vela_ant   = candles[-2]

            # Rompimento para cima
            if cor(vela_atual) == 1 and close(vela_atual) > high(vela_ant):
                return "call", 92, (
                    f"📈 Quebra Tendência BAIXA: {n_velas} velas | "
                    f"ROMPIMENTO cima | vermelhas={vermelhas}/{n_velas}"
                )

            # Perda de força descendente
            corpos = [corpo(seq_tend[-3]), corpo(seq_tend[-2]), corpo(seq_tend[-1])]
            perda_forca = corpos[0] > corpos[1] > corpos[2] and corpos[2] < corpos[0] * 0.4
            if perda_forca and cor(vela_atual) == 1:
                return "call", 88, (
                    f"📈 Quebra Tendência BAIXA: {n_velas} velas | "
                    f"PERDA DE FORÇA ascendente"
                )

            # Consecutivas + reversão
            vermelhas_consec = 0
            for c in reversed(seq_tend):
                if cor(c) == -1: vermelhas_consec += 1
                else: break
            if vermelhas_consec >= 5 and cor(vela_atual) == 1:
                return "call", 86, (
                    f"📈 Quebra Tendência BAIXA: {vermelhas_consec} vermelhas | "
                    f"vela verde = reversão"
                )

        return None, 0, "Quebra Tendência: sem sequência/rompimento detectado"
    except Exception as e:
        return None, 0, f"Erro Quebra Tendência: {e}"


# ══════════════════════════════════════════════════════════════
#  MOTOR DE MEMÓRIA DE PADRÕES VENCEDORES
#  O bot extrai um "fingerprint" de mercado a cada operação.
#  Quando um WIN ocorre, o fingerprint é salvo na memória.
#  A cada novo ciclo, verifica se o mercado atual se assemelha
#  a algum padrão vencedor → se sim, replica a operação.
# ══════════════════════════════════════════════════════════════

import json as _json
import math  as _math
from pathlib import Path as _Path

_MEMORIA_FILE = _Path.home() / "francis_memoria_padroes.json"
_MAX_PADROES  = 200   # máximo de padrões salvos por ativo
_MIN_REPETICOES = 1   # mínimo de vezes que um padrão precisa ter vencido para ser usado
_LIMIAR_SIM   = 0.78  # similaridade mínima (0–1) para ativar replay


def _extrair_fingerprint(candles, direcao, estrategia_nome, score):
    """
    Extrai um vetor de características numéricas dos últimos candles.
    Representa o 'estado do mercado' naquele momento.
    """
    if len(candles) < 10:
        return None
    c = candles[-10:]  # últimas 10 velas fechadas

    def cor(v):   return 1 if float(v["close"]) > float(v["open"]) else -1
    def corpo(v): return abs(float(v["close"]) - float(v["open"]))
    def sombra_sup(v): return float(v["max"]) - max(float(v["open"]), float(v["close"]))
    def sombra_inf(v): return min(float(v["open"]), float(v["close"])) - float(v["min"])

    closes = [float(v["close"]) for v in c]
    corpos  = [corpo(v) for v in c]
    cores   = [cor(v)   for v in c]

    # Normalizar closes em relação ao range total (0–1)
    mn, mx = min(closes), max(closes)
    rng = mx - mn if mx != mn else 1e-9
    closes_norm = [(cl - mn) / rng for cl in closes]

    # Sequência de cores como inteiros
    padrão_cores = cores  # [-1,1,1,-1,...]

    # Momentum: slope linear dos closes (positivo = tendência alta)
    n = len(closes_norm)
    slope = sum((closes_norm[i] - closes_norm[i-1]) for i in range(1, n)) / (n - 1)

    # Volatilidade relativa: desvio padrão dos corpos normalizados
    corpo_medio = sum(corpos) / len(corpos) if corpos else 1e-9
    corpos_norm = [cp / corpo_medio for cp in corpos]
    vol = (sum((x - 1)**2 for x in corpos_norm) / len(corpos_norm)) ** 0.5

    # Sombras médias (sup e inf) como proporção do corpo médio
    ssup = sum(sombra_sup(v) for v in c) / len(c) / max(corpo_medio, 1e-9)
    sinf = sum(sombra_inf(v) for v in c) / len(c) / max(corpo_medio, 1e-9)

    # Contagem de velas de cada cor nas últimas 5
    ult5 = cores[-5:]
    n_verde  = ult5.count(1)
    n_verm   = ult5.count(-1)

    return {
        "closes_norm":   closes_norm,       # 10 floats
        "cores":         padrão_cores,      # 10 ints (-1/1)
        "slope":         round(slope, 6),
        "volatilidade":  round(vol,   4),
        "sombra_sup":    round(ssup,  4),
        "sombra_inf":    round(sinf,  4),
        "n_verde_ult5":  n_verde,
        "n_verm_ult5":   n_verm,
        "direcao":       direcao,
        "estrategia":    estrategia_nome,
        "score_orig":    score,
    }


def _similaridade(fp_a, fp_b):
    """
    Calcula similaridade entre dois fingerprints (0.0 – 1.0).
    Combina similaridade de cores (sequência) + closes normalizados
    + indicadores escalares.
    """
    if fp_a is None or fp_b is None:
        return 0.0

    # 1. Similaridade de cores (sequência exata)
    cores_a = fp_a["cores"]
    cores_b = fp_b["cores"]
    sim_cores = sum(1 for a, b in zip(cores_a, cores_b) if a == b) / len(cores_a)

    # 2. Similaridade de closes normalizados (distância euclidiana → sim)
    cl_a = fp_a["closes_norm"]
    cl_b = fp_b["closes_norm"]
    dist_cl = _math.sqrt(sum((a - b)**2 for a, b in zip(cl_a, cl_b)) / len(cl_a))
    sim_closes = max(0.0, 1.0 - dist_cl * 2)  # dist 0.5 → sim 0

    # 3. Indicadores escalares
    def sim_escalar(a, b, escala=1.0):
        return max(0.0, 1.0 - abs(a - b) / escala)

    sim_slope = sim_escalar(fp_a["slope"],        fp_b["slope"],        0.5)
    sim_vol   = sim_escalar(fp_a["volatilidade"], fp_b["volatilidade"], 2.0)
    sim_v5    = sim_escalar(fp_a["n_verde_ult5"],  fp_b["n_verde_ult5"],  3.0)

    # 4. Mesma direção bônus
    mesmo_dir = 1.0 if fp_a["direcao"] == fp_b["direcao"] else 0.0

    # Peso ponderado
    sim = (sim_cores  * 0.35 +
           sim_closes * 0.30 +
           sim_slope  * 0.15 +
           sim_vol    * 0.10 +
           sim_v5     * 0.10) * (0.7 + 0.3 * mesmo_dir)

    return round(sim, 4)


class MemoriaPadroes:
    """
    Armazena padrões vencedores e detecta cenários similares.
    Persistência em JSON no diretório home do usuário.
    """

    def __init__(self):
        self._padroes = {}   # {ativo: [{"fp": ..., "wins": int, "total": int}]}
        self._carregar()

    def _carregar(self):
        try:
            if _MEMORIA_FILE.exists():
                with open(_MEMORIA_FILE, "r", encoding="utf-8") as f:
                    self._padroes = _json.load(f)
        except Exception:
            self._padroes = {}

    def _salvar(self):
        try:
            with open(_MEMORIA_FILE, "w", encoding="utf-8") as f:
                _json.dump(self._padroes, f, ensure_ascii=False)
        except Exception:
            pass

    def registrar(self, ativo, candles, direcao, estrategia_nome, score, resultado):
        """
        Registra resultado de uma operação.
        Se WIN: salva/atualiza o padrão na memória.
        Se LOSS: penaliza padrões similares.
        """
        fp = _extrair_fingerprint(candles, direcao, estrategia_nome, score)
        if fp is None:
            return

        lista = self._padroes.setdefault(ativo, [])

        # Verifica se existe padrão muito similar
        melhor_sim = 0.0
        melhor_idx = -1
        for idx, entrada in enumerate(lista):
            sim = _similaridade(fp, entrada["fp"])
            if sim > melhor_sim:
                melhor_sim = sim
                melhor_idx = idx

        WIN = resultado == "WIN"

        if melhor_sim >= _LIMIAR_SIM and melhor_idx >= 0:
            # Atualizar entrada existente
            entrada = lista[melhor_idx]
            entrada["total"] += 1
            if WIN:
                entrada["wins"]  += 1
                # Atualizar fingerprint como média ponderada
                entrada["fp"] = fp  # simplificado: substitui pelo mais recente
            else:
                # LOSS suave: não remove, apenas contabiliza
                pass
            entrada["wr"] = round(entrada["wins"] / entrada["total"], 3)
        else:
            if WIN:
                # Novo padrão vencedor
                lista.append({"fp": fp, "wins": 1, "total": 1, "wr": 1.0})
                # Limitar tamanho por ativo
                if len(lista) > _MAX_PADROES:
                    # Remove o padrão com menor winrate
                    lista.sort(key=lambda x: x["wr"])
                    lista.pop(0)

        self._salvar()

    def buscar_similar(self, ativo, candles, ativos_disponiveis=None):
        """
        Verifica se o mercado atual (candles) se parece com algum padrão
        vencedor salvo.

        Retorna:
          (direcao, score_replay, detalhe, ativo_origem) se encontrar padrão similar
          (None, 0, motivo, None) se não encontrar
        """
        if not self._padroes:
            return None, 0, "Memória vazia", None

        # Fingerprint do cenário atual (sem direção definida ainda)
        fp_atual = _extrair_fingerprint(candles, "call", "busca", 0)
        if fp_atual is None:
            return None, 0, "Fingerprint inválido", None

        # Buscar em TODOS os ativos salvos (espelhamento cross-ativo)
        ativos_busca = list(self._padroes.keys())

        melhor_sim   = 0.0
        melhor_entry = None
        melhor_ativo = None

        for at in ativos_busca:
            lista = self._padroes.get(at, [])
            for entrada in lista:
                if entrada["wins"] < _MIN_REPETICOES:
                    continue  # padrão ainda não confirmado
                if entrada["wr"] < 0.60:
                    continue  # winrate mínimo de 60%

                # Testar com a direção salva no padrão
                fp_ref = dict(entrada["fp"])
                sim = _similaridade(fp_atual, fp_ref)

                if sim > melhor_sim:
                    melhor_sim   = sim
                    melhor_entry = entrada
                    melhor_ativo = at

        if melhor_sim < _LIMIAR_SIM or melhor_entry is None:
            total_pats = sum(len(v) for v in self._padroes.values())
            validos = sum(1 for v in self._padroes.values()
                         for e in v if e["wins"] >= _MIN_REPETICOES and e["wr"] >= 0.60)
            return (None, 0,
                    f"Memória: {total_pats} padrões ({validos} válidos) | sim máx={melhor_sim:.2f} < {_LIMIAR_SIM}",
                    None)

        fp_ref   = melhor_entry["fp"]
        direcao  = fp_ref["direcao"]
        est_orig = fp_ref.get("estrategia", "?")
        wins     = melhor_entry["wins"]
        total    = melhor_entry["total"]
        wr       = melhor_entry["wr"]

        # Score baseado na similaridade e winrate do padrão
        score_replay = int(60 + melhor_sim * 25 + wr * 15)
        score_replay = min(score_replay, 98)

        detalhe = (
            f"🧠 REPLAY | sim={melhor_sim:.0%} | "
            f"origem={melhor_ativo}({est_orig}) | "
            f"wins={wins}/{total} WR={wr:.0%}"
        )

        return direcao, score_replay, detalhe, melhor_ativo

    def estatisticas(self):
        """Retorna resumo da memória para exibição."""
        total_padroes = sum(len(v) for v in self._padroes.values())
        total_wins    = sum(e["wins"]  for v in self._padroes.values() for e in v)
        total_ops     = sum(e["total"] for v in self._padroes.values() for e in v)
        wr_geral = (total_wins / total_ops) if total_ops > 0 else 0
        return {
            "ativos":   len(self._padroes),
            "padroes":  total_padroes,
            "wins":     total_wins,
            "total":    total_ops,
            "wr_geral": wr_geral,
        }

    def limpar(self):
        self._padroes = {}
        self._salvar()

# ── Tabela de dispatch ────────────────────────────────────────
ESTRATEGIAS = {
    1:  ("MHI 1",        "Minoria 3V",      analisar_mhi),
    2:  ("R7",           "Minoria 5V",      analisar_r7),
    3:  ("Ciclos",       "AZUL/ROSA",       analisar_ciclos),
    4:  ("Harami",       "Bollinger",       analisar_harami),
    5:  ("Dupla",        "Ciclos+H",        analisar_dupla),
    6:  ("MagLine",      "EMA Adaptativa",  analisar_magline),
    7:  ("TRIX",         "Triple EMA Mom.", analisar_trix),
    8:  ("VWAP Midas",   "VWAP Âncora",     analisar_vwap),
    9:  ("Sup/Res Auto", "Pivôs HH/LL",     analisar_sr),
    10: ("Fibo Elite",   "Retração M5",     analisar_fibo),
    11: ("BB Cross",     "SMA Fast/Slow",   analisar_bb_cross),
    12: ("Dupla Plus",   "MagLine+TRIX",    analisar_dupla_plus),
    13: ("Tripla Elite", "TRIX+Fibo+SR",    analisar_tripla_elite),
    14: ("Torres Gêmeas", "Topo/Fundo Duplo", analisar_torres_gemeas),
    15: ("Quebra Trend",  "6V+Rompimento",    analisar_quebra_tendencia),
}

def analisar_estrategia(n, candles, ativo):
    if n not in ESTRATEGIAS:
        return None, 0, "Estratégia inválida"
    nome, _, fn = ESTRATEGIAS[n]
    # Todas as funções aceitam (candles, ativo) uniformemente
    return fn(candles, ativo)

# ── IA Escolhe a Melhor Estratégia ────────────────────────────
# ══════════════════════════════════════════════════════════════
#  MOTOR DE COMBINAÇÃO + IA DE ESTRATÉGIAS
# ══════════════════════════════════════════════════════════════

def analisar_combinacao(candles, ativo, numeros_selecionados, historico=None, modo_consenso="MAIORIA"):
    """
    Analisa APENAS as estratégias selecionadas pelo usuário e decide
    a melhor COMBINAÇÃO/CRUZAMENTO entre elas.

    Parâmetros:
      numeros_selecionados : list[int] — números das estratégias ativas
      historico            : dict {n: [profits]} — histórico por estratégia
      modo_consenso        : "MAIORIA" | "UNANIME" | "IA_PONDERA"

    Retorna: (numeros_usados, direcao, score, detalhe)
    """
    if historico is None:
        historico = {}
    if not numeros_selecionados:
        return None, None, 0, "Combinação: nenhuma estratégia selecionada"

    # ── Rodar todas as estratégias selecionadas ────────────
    resultados = {}  # n -> (direcao, score, detalhe)
    for n in numeros_selecionados:
        if n not in ESTRATEGIAS:
            continue
        nome, desc, fn = ESTRATEGIAS[n]
        try:
            d, s, det = fn(candles, ativo)
            resultados[n] = (d, s, det, nome)
        except Exception as e:
            resultados[n] = (None, 0, f"Erro:{e}", nome)

    ativos = {n: v for n, v in resultados.items() if v[0] is not None}

    if not ativos:
        total = len(numeros_selecionados)
        return None, None, 0, f"Combinação: 0/{total} estratégias com sinal"

    # ── Calcular votos por direção ─────────────────────────
    votos_call = {}  # n -> score_ponderado
    votos_put  = {}

    for n, (d, s, det, nome) in ativos.items():
        # Bonus WR histórico (até +25 pts)
        hist = historico.get(n, [])
        if len(hist) >= 3:
            wr = sum(1 for p in hist if p > 0) / len(hist)
            wr_bonus = wr * 25
        else:
            wr_bonus = 10.0  # neutro para estratégias sem histórico

        score_pond = s + wr_bonus

        if d == "call":
            votos_call[n] = score_pond
        else:
            votos_put[n] = score_pond

    n_call = len(votos_call)
    n_put  = len(votos_put)
    n_total = len(ativos)

    # ── Aplicar modo de consenso ──────────────────────────
    if modo_consenso == "UNANIME":
        # Exige 100% das estratégias com sinal apontando para o mesmo lado
        if n_call == n_total:
            direcao_final = "call"
            ns_usados = list(votos_call.keys())
        elif n_put == n_total:
            direcao_final = "put"
            ns_usados = list(votos_put.keys())
        else:
            return (None, None, 0,
                    f"Combinação UNÂNIME: conflito {n_call}x CALL vs {n_put}x PUT — sem entrada")

    elif modo_consenso == "MAIORIA":
        # Maioria simples (>50%)
        if n_call > n_put:
            direcao_final = "call"
            ns_usados = list(votos_call.keys())
        elif n_put > n_call:
            direcao_final = "put"
            ns_usados = list(votos_put.keys())
        else:
            return (None, None, 0,
                    f"Combinação MAIORIA: empate {n_call}x CALL vs {n_put}x PUT — sem entrada")

    else:  # IA_PONDERA — decide pelo maior score ponderado total
        score_call_total = sum(votos_call.values())
        score_put_total  = sum(votos_put.values())
        margem = abs(score_call_total - score_put_total)

        # Exige margem mínima de 15 pontos para entrada
        if margem < 15:
            return (None, None, 0,
                    f"🤖 IA Combina: margem insuficiente "
                    f"CALL={score_call_total:.0f} vs PUT={score_put_total:.0f} (Δ={margem:.0f})")

        if score_call_total > score_put_total:
            direcao_final = "call"
            ns_usados = list(votos_call.keys())
        else:
            direcao_final = "put"
            ns_usados = list(votos_put.keys())

    # ── Calcular score final da combinação ─────────────────
    votos_vencedores = votos_call if direcao_final == "call" else votos_put
    score_medio = sum(votos_vencedores.values()) / len(votos_vencedores) if votos_vencedores else 0

    # Bônus de consenso: quanto mais estratégias concordam, maior o score
    bonus_consenso = len(votos_vencedores) * 4
    # Bônus de unanimidade quando todas concordam
    bonus_unanim = 10 if len(votos_vencedores) == n_total else 0
    score_final = min(99, int(score_medio + bonus_consenso + bonus_unanim))

    # ── Montar detalhe legível ────────────────────────────
    nomes_favor    = [ESTRATEGIAS[n][0] for n in votos_vencedores if n in ESTRATEGIAS]
    nomes_contra   = [ESTRATEGIAS[n][0] for n, (d,_,_,_) in ativos.items()
                      if d != direcao_final and n in ESTRATEGIAS]
    emoji = "📈" if direcao_final == "call" else "📉"

    detalhe = (
        f"{emoji} COMBO {direcao_final.upper()} | "
        f"✅{','.join(nomes_favor)} "
        + (f"| ❌{','.join(nomes_contra)}" if nomes_contra else "")
        + f" | {len(votos_vencedores)}/{n_total} | score={score_final}"
    )

    return ns_usados, direcao_final, score_final, detalhe


def ia_escolher_estrategia(candles, ativo, historico_estrategias=None,
                            estrategias_fixas=None, modo_consenso="IA_PONDERA"):
    """
    Motor principal de análise.

    Modos:
      estrategias_fixas=None        → IA varre TODAS as 15 estratégias (comportamento antigo)
      estrategias_fixas=[1,3,7,...] → IA usa APENAS as selecionadas + faz combinação
      modo_consenso                 → "MAIORIA" | "UNANIME" | "IA_PONDERA"

    Retorna: (est_num_ou_lista, direcao, score, detalhe)
    """
    if historico_estrategias is None:
        historico_estrategias = {}

    # ── MODO COMBINAÇÃO: estratégias fixas selecionadas ───
    if estrategias_fixas and len(estrategias_fixas) > 1:
        ns, direcao, score, detalhe = analisar_combinacao(
            candles, ativo, estrategias_fixas, historico_estrategias, modo_consenso)
        return ns, direcao, score, detalhe

    # ── MODO IA CLÁSSICA: varredura de todas ──────────────
    pool = list(estrategias_fixas) if estrategias_fixas and len(estrategias_fixas)==1 else list(ESTRATEGIAS.keys())

    candidatos = []
    cache_resultados = {}

    for n in pool:
        if n not in ESTRATEGIAS:
            continue
        nome, desc, fn = ESTRATEGIAS[n]
        try:
            direcao, score, detalhe = fn(candles, ativo)
        except Exception:
            direcao, score, detalhe = None, 0, "Erro"

        cache_resultados[n] = (direcao, score)

        if not direcao:
            continue

        # Bonus WR histórico
        hist = historico_estrategias.get(n, [])
        wr_bonus = (sum(1 for p in hist if p > 0) / len(hist) * 20) if len(hist) >= 3 else 0.0

        # Bonus consenso interno (dentro do pool)
        consenso = sum(
            1 for m in pool if m != n and cache_resultados.get(m, (None,))[0] == direcao
        )
        # Para estratégias ainda não calculadas, calcular agora
        for m in pool:
            if m == n or m in cache_resultados:
                continue
            if m not in ESTRATEGIAS:
                continue
            try:
                d2, _, _ = ESTRATEGIAS[m][2](candles, ativo)
                cache_resultados[m] = (d2, 0)
                if d2 == direcao:
                    consenso += 1
            except:
                cache_resultados[m] = (None, 0)

        score_total = score + wr_bonus + consenso * 5
        candidatos.append((score_total, n, direcao, score, detalhe, nome))

    if not candidatos:
        return None, None, 0, "IA: nenhum sinal detectado"

    candidatos.sort(key=lambda x: x[0], reverse=True)
    score_total, n_best, direcao, score_orig, detalhe, nome_est = candidatos[0]
    detalhe_ia = f"🤖 IA→{nome_est} | {detalhe} | score_ia={score_total:.0f}"
    return n_best, direcao, score_orig, detalhe_ia

# ══════════════════════════════════════════════════════════════
#  WIDGETS CUSTOMIZADOS (mantidos do original)
# ══════════════════════════════════════════════════════════════
class StatusDot(tk.Canvas):
    def __init__(self, parent, **kw):
        bg_color = kw.pop("bg", None)
        if bg_color is None:
            try:    bg_color = parent["bg"]
            except: bg_color = BG
        super().__init__(parent, width=10, height=10, bg=bg_color,
                         highlightthickness=0, **kw)
        self._color = GRAY
        self._alpha = 1.0
        self._dir   = -1
        self._anim  = None
        self._draw()

    def set_state(self, state):
        if self._anim:
            self.after_cancel(self._anim)
            self._anim = None
        if state == "online":
            self._color = GREEN;  self._animate()
        elif state == "running":
            self._color = YELLOW; self._animate()
        else:
            self._color = GRAY;   self._draw()

    def _animate(self):
        self._alpha += self._dir * 0.05
        if self._alpha <= 0.2: self._dir =  1
        if self._alpha >= 1.0: self._dir = -1
        self._draw()
        self._anim = self.after(60, self._animate)

    def _draw(self):
        self.delete("all")
        c = self._blend(self._color, BG, self._alpha)
        self.create_oval(1, 1, 9, 9, fill=c, outline="")

    def _blend(self, hex_color, bg_hex, alpha):
        def parse(h): return tuple(int(h[i:i+2], 16) for i in (1, 3, 5))
        try:
            r1,g1,b1 = parse(hex_color)
            r2,g2,b2 = parse(bg_hex)
            return f"#{int(r1*alpha+r2*(1-alpha)):02x}{int(g1*alpha+g2*(1-alpha)):02x}{int(b1*alpha+b2*(1-alpha)):02x}"
        except:
            return hex_color


class ToggleSwitch(tk.Canvas):
    def __init__(self, parent, variable=None, command=None, **kw):
        bg_color = kw.pop("bg", None)
        if bg_color is None:
            try:    bg_color = parent["bg"]
            except: bg_color = BG
        super().__init__(parent, width=38, height=22, bg=bg_color,
                         highlightthickness=0, cursor="hand2", **kw)
        self.var     = variable if variable else tk.BooleanVar(value=False)
        self.command = command
        self.bind("<Button-1>", self._toggle)
        self.var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _toggle(self, e=None):
        self.var.set(not self.var.get())
        if self.command: self.command()

    def _draw(self):
        self.delete("all")
        on    = self.var.get()
        track = ACCENT if on else BORDER2
        self.create_rounded_rect(1, 4, 37, 18, radius=7, fill=track, outline="")
        x = 26 if on else 12
        self.create_oval(x-8, 3, x+8, 19, fill=ACCENT if on else TEXT2, outline="")

    def create_rounded_rect(self, x1, y1, x2, y2, radius=5, **kw):
        pts = [x1+radius,y1, x2-radius,y1, x2,y1+radius, x2,y2-radius,
               x2-radius,y2, x1+radius,y2, x1,y2-radius, x1,y1+radius]
        return self.create_polygon(pts, smooth=True, **kw)

# ══════════════════════════════════════════════════════════════
#  APLICAÇÃO PRINCIPAL — Francis Union v5.0
# ══════════════════════════════════════════════════════════════
class FrancisApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Francis Union {VERSION}")
        self.configure(bg=BG)
        self.geometry("1140x700")
        self.minsize(960, 600)

        # Fontes
        self.fn_mono   = tkfont.Font(family="Courier New", size=10, weight="bold")
        self.fn_mono_s = tkfont.Font(family="Courier New", size=9)
        self.fn_sans   = tkfont.Font(family="Segoe UI",    size=10)
        self.fn_sans_b = tkfont.Font(family="Segoe UI",    size=10, weight="bold")
        self.fn_big    = tkfont.Font(family="Courier New", size=18, weight="bold")
        self.fn_title  = tkfont.Font(family="Segoe UI",    size=9,  weight="bold")
        self.fn_small  = tkfont.Font(family="Segoe UI",    size=8)

        # Estado do bot
        self.iq              = None
        self.bot_thread      = None
        self.bot_stop        = threading.Event()
        self.wins            = 0
        self.loss            = 0
        self.lucro           = 0.0
        self.ativos_funcionais = []
        self.trades          = []
        self.gerenciador     = None
        self.cifrao          = "R$"
        self.filtro_ativos   = None
        self.ia_est_historico = {}
        # Memória de padrões persiste entre sessões (não resetar aqui)
        self.memoria_padroes  = MemoriaPadroes()  # 🧠 memória de padrões vencedores  # {est_num: [profits recentes]}
        self._nome_usuario   = "TRADER"

        self._build_ui()
        self._load_config()
        self._clock_tick()
        self._lucro_live_tick()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # Mostrar popup de login ao iniciar
        self.after(200, self._show_login_popup)

    # ══════════════════════════════════════════════════════════
    #  LOGIN POPUP  (estilo APP2 com Demo/Real)
    # ══════════════════════════════════════════════════════════
    def _show_login_popup(self):
        """Popup de login completo com seleção Demo/Real e conexão à IQ Option."""
        self.login_win = tk.Toplevel(self)
        self.login_win.title("Login — Francis Union")
        self.login_win.configure(bg=BG)
        self.login_win.geometry("380x500")
        self.login_win.resizable(False, False)
        self.login_win.transient(self)
        self.login_win.grab_set()

        # Centralizar
        self.update_idletasks()
        x = self.winfo_x() + (self.winfo_width()  // 2) - 190
        y = self.winfo_y() + (self.winfo_height() // 2) - 250
        self.login_win.geometry(f"+{x}+{y}")

        # Barra de acento no topo
        tk.Frame(self.login_win, bg=ACCENT, height=3).pack(fill="x")

        box = tk.Frame(self.login_win, bg=CARD)
        box.pack(fill="both", expand=True, padx=20, pady=20)

        # Logo
        tk.Label(box, text="🤖", bg=CARD, fg=ACCENT,
                 font=tkfont.Font(family="Segoe UI Emoji", size=36)).pack(pady=(16,4))
        tk.Label(box, text="Francis Union", bg=CARD, fg=TEXT,
                 font=self.fn_mono).pack()
        tk.Label(box, text=f"Criado por Renato Francis®", bg=SURFACE, fg=TEXT3,
                 font=self.fn_mono_s).pack(pady=(2,18))

        # Email
        tk.Label(box, text="📧  Email IQ Option", bg=CARD, fg=TEXT2,
                 font=self.fn_title).pack(anchor="w", padx=4)
        self.login_email = tk.Entry(box, bg=SURFACE, fg=TEXT, insertbackground=TEXT,
                                    relief="flat", font=self.fn_sans, bd=0,
                                    highlightbackground=BORDER2, highlightthickness=1)
        self.login_email.pack(fill="x", padx=4, ipady=7, ipadx=6, pady=(4,12))
        self.login_email.bind("<FocusIn>",  lambda e: self.login_email.config(highlightbackground=ACCENT))
        self.login_email.bind("<FocusOut>", lambda e: self.login_email.config(highlightbackground=BORDER2))

        # Senha
        tk.Label(box, text="🔒  Senha", bg=CARD, fg=TEXT2,
                 font=self.fn_title).pack(anchor="w", padx=4)
        self.login_senha = tk.Entry(box, bg=SURFACE, fg=TEXT, insertbackground=TEXT,
                                    relief="flat", font=self.fn_sans, bd=0,
                                    highlightbackground=BORDER2, highlightthickness=1,
                                    show="•")
        self.login_senha.pack(fill="x", padx=4, ipady=7, ipadx=6, pady=(4,14))
        self.login_senha.bind("<FocusIn>",  lambda e: self.login_senha.config(highlightbackground=ACCENT))
        self.login_senha.bind("<FocusOut>", lambda e: self.login_senha.config(highlightbackground=BORDER2))
        self.login_senha.bind("<Return>",   lambda e: self._do_login())

        # Tipo de conta — Demo / Real
        tk.Label(box, text="Tipo de conta", bg=CARD, fg=TEXT3,
                 font=self.fn_mono_s).pack(pady=(0,6))
        acct_row = tk.Frame(box, bg=CARD)
        acct_row.pack(fill="x", padx=4, pady=(0,16))
        acct_row.columnconfigure(0, weight=1, uniform="ac")
        acct_row.columnconfigure(1, weight=1, uniform="ac")
        self.login_acct = tk.StringVar(value="PRACTICE")
        self._login_btn_demo = self._acct_btn(acct_row, "🧪  Demo",  "PRACTICE", 0)
        self._login_btn_real = self._acct_btn(acct_row, "💰  Real",  "REAL",     1)
        self._update_acct_btns()

        # Botão conectar
        self.btn_login_conectar = tk.Button(
            box, text="🔗  Conectar", bg=ACCENT, fg="#000",
            font=tkfont.Font(family="Segoe UI", size=11, weight="bold"),
            relief="flat", padx=20, pady=10, cursor="hand2",
            command=self._do_login)
        self.btn_login_conectar.pack(fill="x", padx=4, pady=(0,8))

        tk.Button(box, text="Pular (sem conexão)", bg=BORDER2, fg=TEXT2,
                  font=self.fn_small, relief="flat", padx=10, pady=5,
                  cursor="hand2", command=self._login_skip).pack(pady=(0,8))

        self.login_email.focus_set()
        self.login_win.bind("<Escape>", lambda e: self._login_skip())

    def _acct_btn(self, parent, label, value, col):
        btn = tk.Label(parent, text=label, bg=SURFACE, fg=TEXT2,
                       font=self.fn_sans, relief="flat", cursor="hand2",
                       highlightbackground=BORDER2, highlightthickness=1, pady=8)
        btn.grid(row=0, column=col, sticky="ew", padx=(0,4) if col==0 else 0)
        btn.bind("<Button-1>", lambda e, v=value: self._set_acct(v))
        return btn

    def _set_acct(self, value):
        self.login_acct.set(value)
        self._update_acct_btns()

    def _update_acct_btns(self):
        v = self.login_acct.get()
        self._login_btn_demo.config(
            bg=CARD    if v=="PRACTICE" else SURFACE,
            fg=ACCENT  if v=="PRACTICE" else TEXT2,
            highlightbackground=ACCENT if v=="PRACTICE" else BORDER2)
        self._login_btn_real.config(
            bg=CARD    if v=="REAL" else SURFACE,
            fg=ACCENT  if v=="REAL" else TEXT2,
            highlightbackground=ACCENT if v=="REAL" else BORDER2)

    def _do_login(self):
        email = self.login_email.get().strip()
        senha = self.login_senha.get()
        if not email or not senha:
            self.login_email.config(highlightbackground=RED)
            self.login_senha.config(highlightbackground=RED)
            return
        self.btn_login_conectar.config(text="⏳  Conectando...", state="disabled")

        def _run():
            if IQ_DISPONIVEL:
                try:
                    iq = IQ_Option(email, senha)
                    ok, reason = iq.connect()
                    if ok and iq.check_connect():
                        time.sleep(1)
                        conta = self.login_acct.get()
                        iq.change_balance(conta)
                        time.sleep(1)
                        try:
                            p    = iq.get_profile_ansyc()
                            nome = (p.get("name") or p.get("nick_name") or email.split("@")[0]).split()[0].upper()
                        except:
                            nome = email.split("@")[0].upper()
                        self.iq = iq
                        self.after(0, lambda: self._post_login(email, senha, conta, nome))
                        return
                    self.after(0, lambda: self._login_failed(str(reason)))
                except Exception as ex:
                    self.after(0, lambda: self._login_failed(str(ex)))
            else:
                # Sem API instalada — modo visual
                conta = self.login_acct.get()
                nome  = email.split("@")[0].upper()
                self.after(0, lambda: self._post_login(email, senha, conta, nome))

        threading.Thread(target=_run, daemon=True).start()

    def _post_login(self, email, senha, conta, nome):
        try: self.login_win.destroy()
        except: pass
        self._nome_usuario = nome  # salvar para uso no popup de meta
        # Preencher campos da aba Configurar
        self.cfg_email.delete(0,"end"); self.cfg_email.insert(0, email)
        self.cfg_senha.delete(0,"end"); self.cfg_senha.insert(0, senha)
        # Sincronizar tipo de conta no Combobox
        conta_label = "💰  Real" if conta == "REAL" else "🧪  Demo"
        try:
            self.cfg_conta._var.set(conta_label)
        except: pass
        # Header
        tipo_label = "● CONTA REAL" if conta == "REAL" else "● CONTA DEMO"
        tipo_cor   = GREEN if conta == "REAL" else YELLOW
        self.after(0, lambda: self.lbl_tipo_conta.config(text=tipo_label, fg=tipo_cor))
        self.after(0, lambda: self.lbl_saudacao_nome.config(text=nome))
        self.status_dot.set_state("online")
        self.lbl_status.config(text="Online", fg=GREEN)
        self._log_info(f"👋  Olá, {nome}! Bons trades! 🚀")
        # Descobrir ativos em background
        threading.Thread(target=self._load_ativos_bg, daemon=True).start()

    def _login_failed(self, msg):
        try:
            self.btn_login_conectar.config(text="🔗  Conectar", state="normal")
        except: pass
        self._log_loss(f"❌  Falha no login: {msg[:80]}")

    def _login_skip(self):
        try: self.login_win.destroy()
        except: pass
        self._log_sys("Login ignorado. Configure manualmente na aba Configurar.")

    def _load_ativos_bg(self):
        """Descobre ativos funcionais após login e popula a Listbox."""
        self._log_sys("🔍  Verificando ativos disponíveis...")
        if self.iq:
            resultados = descobrir_ativos(self.iq)
        else:
            resultados = [(a, i % 3 != 0) for i, a in enumerate(ATIVOS_TESTE)]
        self.ativos_funcionais = [a for a, ok in resultados if ok]
        self.after(0, lambda: self._render_ativos_listbox(resultados))

    # ══════════════════════════════════════════════════════════
    #  BUILD UI
    # ══════════════════════════════════════════════════════════
    def _build_ui(self):
        self._build_header()
        self._build_body()
        self._switch_tab("tab_dashboard")

    # ── HEADER ───────────────────────────────────────────────
    def _build_header(self):
        hdr = tk.Frame(self, bg=SURFACE, height=58)
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)
        tk.Frame(hdr, bg=BORDER, height=1).pack(side="bottom", fill="x")

        # ── LOGO esquerda ─────────────────────────────────────
        logo = tk.Frame(hdr, bg=SURFACE)
        logo.pack(side="left", padx=16, pady=10)
        tk.Label(logo, text="🤖", bg="#1a3a4a", fg=ACCENT,
                 font=self.fn_sans_b, width=3, relief="flat").pack(side="left", padx=(0,8))
        name_col = tk.Frame(logo, bg=SURFACE)
        name_col.pack(side="left")
        tk.Label(name_col, text="FRANCIS UNION", bg=SURFACE, fg=TEXT,
                 font=self.fn_mono).pack(anchor="w")
        tk.Label(name_col, text=VERSION, bg=SURFACE, fg=ACCENT,
                 font=self.fn_mono_s).pack(anchor="w")

        # ── CENTRO — conta + saudação ─────────────────────────
        center = tk.Frame(hdr, bg=SURFACE)
        center.place(relx=0.5, rely=0.5, anchor="center")

        # Linha 1: tipo de conta (REAL / DEMO)
        self.lbl_tipo_conta = tk.Label(center, text="", bg=SURFACE, fg=TEXT3,
                                       font=self.fn_title)
        self.lbl_tipo_conta.pack()

        # Linha 2: saudação "BONS TRADES · NOME"
        saud_row = tk.Frame(center, bg=SURFACE)
        saud_row.pack()
        tk.Label(saud_row, text="BONS TRADES  ·  ", bg=SURFACE, fg=TEXT2,
                 font=tkfont.Font(family="Segoe UI", size=10)).pack(side="left")
        self.lbl_saudacao_nome = tk.Label(saud_row, text="—", bg=SURFACE, fg=ACCENT,
                                          font=tkfont.Font(family="Segoe UI", size=13, weight="bold"))
        self.lbl_saudacao_nome.pack(side="left")
        # Iniciar animação cintilante no nome
        self._shimmer_colors = ["#00d4ff","#00ffcc","#ffffff","#00ffcc","#00d4ff","#0099cc"]
        self._shimmer_idx    = 0
        self._shimmer_tick()

        # ── DIREITA — status + saldo + relógio ────────────────
        right = tk.Frame(hdr, bg=SURFACE)
        right.pack(side="right", padx=16)

        self.status_dot = StatusDot(right, bg=SURFACE)
        self.status_dot.pack(side="left", padx=(0,5))
        self.lbl_status = tk.Label(right, text="Offline", bg=SURFACE, fg=TEXT2,
                                   font=self.fn_sans)
        self.lbl_status.pack(side="left", padx=(0,16))

        tk.Frame(right, bg=BORDER2, width=1).pack(side="left", fill="y", pady=10, padx=(0,8))

        saldo_box = tk.Frame(right, bg=SURFACE)
        saldo_box.pack(side="left")
        tk.Label(saldo_box, text="SALDO", bg=SURFACE, fg=TEXT3,
                 font=self.fn_title).pack(anchor="w")
        self.lbl_header_saldo = tk.Label(saldo_box, text="R$ —", bg=SURFACE, fg=GREEN,
                                         font=tkfont.Font(family="Courier New", size=13, weight="bold"))
        self.lbl_header_saldo.pack(anchor="w")

        tk.Frame(right, bg=BORDER2, width=1).pack(side="left", fill="y", pady=10, padx=(8,0))

        self.lbl_clock = tk.Label(right, text="--:--:--", bg=SURFACE, fg=TEXT3,
                                  font=self.fn_mono_s, padx=12)
        self.lbl_clock.pack(side="left")

        # frm_user mantido para compatibilidade (não exibido no novo layout)
        self.frm_user = tk.Frame(right, bg=CARD)
        self.frm_user.pack_forget()
        avatar = tk.Label(self.frm_user, text="?", bg=ACCENT, fg="#000",
                          font=self.fn_title, width=2)
        avatar.pack(side="left", padx=(4,4), pady=3)
        self.lbl_user = tk.Label(self.frm_user, text="—", bg=CARD, fg=TEXT2,
                                 font=self.fn_sans, padx=6)
        self.lbl_user.pack(side="left")
        self._user_avatar = avatar

    # ── BODY ─────────────────────────────────────────────────
    def _build_body(self):
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True)
        self._build_sidebar_left(body)
        self._build_center(body)
        self._build_sidebar_right(body)

    # ── SIDEBAR ESQUERDA ─────────────────────────────────────
    def _build_sidebar_left(self, parent):
        sb = tk.Frame(parent, bg=SURFACE, width=210)
        sb.pack(side="left", fill="y")
        sb.pack_propagate(False)
        tk.Frame(sb, bg=BORDER, width=1).pack(side="right", fill="y")

        nav = tk.Frame(sb, bg=SURFACE)
        nav.pack(fill="x", pady=(12,0), padx=10)
        self._nav_label(nav, "NAVEGAÇÃO")
        self._nav_items = {}
        for icon, label, key in [
            ("📊","Dashboard","tab_dashboard"),
            ("⚙️","Configurar","tab_config"),
            ("📋","Trades","tab_trades"),
            ("🖥️","Terminal","tab_log"),
        ]:
            btn = self._nav_btn(nav, icon, label, lambda k=key: self._switch_tab(k))
            self._nav_items[key] = btn

        tk.Frame(sb, bg=BORDER, height=1).pack(fill="x", padx=10, pady=8)

        bot_f = tk.Frame(sb, bg=SURFACE)
        bot_f.pack(fill="x", padx=10)
        self._nav_label(bot_f, "BOT")
        self.btn_start_side = self._nav_btn(bot_f, "▶", "Iniciar Bot", self.start_bot)
        self.btn_stop_side  = self._nav_btn(bot_f, "⏹", "Parar Bot",  self.stop_bot, disabled=True)

        # Lucro quick-view
        qs = tk.Frame(sb, bg=SURFACE)
        qs.pack(side="bottom", fill="x", padx=10, pady=12)
        qc = tk.Frame(qs, bg=CARD)
        qc.pack(fill="x")
        tk.Frame(qc, bg=BORDER2, height=1).pack(fill="x")
        qi = tk.Frame(qc, bg=CARD)
        qi.pack(fill="x", padx=10, pady=8)
        tk.Label(qi, text="LUCRO HOJE", bg=CARD, fg=TEXT3, font=self.fn_title).pack(anchor="w")
        self.lbl_qs_lucro = tk.Label(qi, text="R$ 0,00", bg=CARD, fg=GREEN, font=self.fn_big)
        self.lbl_qs_lucro.pack(anchor="w", pady=(2,0))
        self.lbl_qs_wr = tk.Label(qi, text="0W / 0L · 0%", bg=CARD, fg=TEXT2, font=self.fn_mono_s)
        self.lbl_qs_wr.pack(anchor="w")

    def _nav_label(self, parent, text):
        tk.Label(parent, text=text, bg=parent["bg"], fg=TEXT3,
                 font=self.fn_title).pack(anchor="w", padx=8, pady=(4,4))

    def _nav_btn(self, parent, icon, label, cmd=None, disabled=False):
        frm = tk.Frame(parent, bg=parent["bg"], cursor="hand2")
        frm.pack(fill="x", pady=1)

        def on_enter(e):
            frm.config(bg=CARD); il.config(bg=CARD); tl.config(bg=CARD)
        def on_leave(e):
            c = CARD if frm._active else parent["bg"]
            frm.config(bg=c); il.config(bg=c); tl.config(bg=c)

        il = tk.Label(frm, text=icon, bg=parent["bg"], fg=TEXT2 if not disabled else TEXT3,
                      font=self.fn_sans, width=2, anchor="center")
        il.pack(side="left", padx=(6,4), pady=5)
        tl = tk.Label(frm, text=label, bg=parent["bg"], fg=TEXT2 if not disabled else TEXT3,
                      font=self.fn_sans, anchor="w")
        tl.pack(side="left", fill="x", expand=True)

        frm._active  = False
        frm._icon    = il
        frm._text    = tl
        frm._enabled = not disabled

        if not disabled and cmd:
            for w in (frm, il, tl):
                w.bind("<Button-1>", lambda e, f=frm, c=cmd: c() if getattr(f,"_enabled",True) else None)
                w.bind("<Enter>", on_enter)
                w.bind("<Leave>", on_leave)
        return frm

    def _nav_set_active(self, key):
        for k, frm in self._nav_items.items():
            active = (k == key)
            frm._active = active
            c   = CARD if active else SURFACE
            clr = ACCENT if active else TEXT2
            frm.config(bg=c)
            frm._icon.config(bg=c, fg=clr)
            frm._text.config(bg=c, fg=clr)

    # ── CENTRO / TABS ─────────────────────────────────────────
    def _build_center(self, parent):
        center = tk.Frame(parent, bg=BG)
        center.pack(side="left", fill="both", expand=True)

        tabbar = tk.Frame(center, bg=SURFACE, height=44)
        tabbar.pack(fill="x")
        tabbar.pack_propagate(False)
        tk.Frame(tabbar, bg=BORDER, height=1).pack(side="bottom", fill="x")

        self._tabs        = {}
        self._active_tab  = None
        for label, key in [
            ("📊 Dashboard","tab_dashboard"),
            ("⚙️ Configurar","tab_config"),
            ("📋 Trades","tab_trades"),
            ("🖥️ Terminal","tab_log"),
        ]:
            btn = tk.Label(tabbar, text=label, bg=SURFACE, fg=TEXT2,
                           font=self.fn_sans, padx=16, pady=12, cursor="hand2")
            btn.pack(side="left")
            btn._key  = key
            btn._line = tk.Frame(tabbar, bg=SURFACE, height=2)
            btn._line.place(x=0, y=41, width=0)
            btn.bind("<Button-1>", lambda e, k=key, b=btn: self._switch_tab(k))
            btn.bind("<Enter>",    lambda e, b=btn: b.config(fg=TEXT) if b._key != self._active_tab else None)
            btn.bind("<Leave>",    lambda e, b=btn: b.config(fg=TEXT2) if b._key != self._active_tab else None)
            self._tabs[key] = btn

        self.content  = tk.Frame(center, bg=BG)
        self.content.pack(fill="both", expand=True)
        self._panels  = {}
        self._build_tab_dashboard()
        self._build_tab_config()
        self._build_tab_trades()
        self._build_tab_log()

    def _switch_tab(self, key):
        for k, p in self._panels.items():
            p.pack_forget()
        self._panels[key].pack(fill="both", expand=True)
        self._active_tab = key
        self._nav_set_active(key)
        for k, btn in self._tabs.items():
            if k == key:
                btn.config(fg=ACCENT)
                btn.update_idletasks()
                btn._line.place(x=btn.winfo_x(), y=41, width=btn.winfo_width(), height=2)
                btn._line.config(bg=ACCENT)
            else:
                btn.config(fg=TEXT2)
                btn._line.config(bg=SURFACE)

    # ══════════════════════════════════════════════════════════
    #  TAB DASHBOARD
    # ══════════════════════════════════════════════════════════
    def _build_tab_dashboard(self):
        p = tk.Frame(self.content, bg=BG)
        self._panels["tab_dashboard"] = p

        # Frame direto sem canvas — permite expand da tabela até o fim da janela
        p.rowconfigure(0, weight=1)
        p.columnconfigure(0, weight=1)
        inner = tk.Frame(p, bg=BG)
        inner.pack(fill="both", expand=True)
        inner.rowconfigure(4, weight=1)   # linha da tabela de trades expande

        pad = 16

        # Controles do bot
        ctrl = self._card(inner)
        ctrl.pack(fill="x", padx=pad, pady=(pad,0))
        ci = tk.Frame(ctrl, bg=CARD)
        ci.pack(fill="x", padx=12, pady=10)
        left = tk.Frame(ci, bg=CARD)
        left.pack(side="left", fill="x", expand=True)
        nr = tk.Frame(left, bg=CARD)
        nr.pack(anchor="w")
        self.bot_dot = StatusDot(nr, bg=CARD)
        self.bot_dot.pack(side="left", padx=(0,6))
        self.lbl_bot_state = tk.Label(nr, text="Bot parado", bg=CARD, fg=TEXT, font=self.fn_sans_b)
        self.lbl_bot_state.pack(side="left")
        self.lbl_bot_sub = tk.Label(left, text="Configure e inicie para começar",
                                    bg=CARD, fg=TEXT2, font=self.fn_mono_s)
        self.lbl_bot_sub.pack(anchor="w", pady=(2,0))
        br = tk.Frame(ci, bg=CARD)
        br.pack(side="right")
        self.btn_start_main = self._btn(br, "▶  Iniciar", self.start_bot, color=GREEN, fg="#000")
        self.btn_start_main.pack(side="left", padx=(0,8))
        self.btn_stop_main  = self._btn(br, "⏹  Parar",  self.stop_bot,  color=RED,   fg="#fff")
        self.btn_stop_main.pack(side="left")
        self.btn_stop_main.config(state="disabled")
        self.btn_reset_main = self._btn(br, "🗑  Resetar", self._reset_stats, color=BORDER2, fg=TEXT2)
        self.btn_reset_main.pack(side="left", padx=(8,0))

        # Score cards — 4 colunas: WINS | LOSS | WIN RATE | LUCRO
        scores = tk.Frame(inner, bg=BG)
        scores.pack(fill="x", padx=pad, pady=(10,0))
        for i in range(4): scores.columnconfigure(i, weight=1, uniform="sc")
        self.sc_wins  = self._score_card(scores, "WINS",     "0",        GREEN,  0)
        self.sc_loss  = self._score_card(scores, "LOSS",     "0",        RED,    1)
        self.sc_wr    = self._score_card(scores, "WIN RATE", "0%",       ACCENT, 2)
        self.sc_lucro = self._score_card(scores, "LUCRO",    "R$ 0,00",  TEXT,   3)

        # Barra de progresso meta/stop
        prog_card = self._card(inner)
        prog_card.pack(fill="x", padx=pad, pady=(10,0))
        pi = tk.Frame(prog_card, bg=CARD)
        pi.pack(fill="x", padx=12, pady=10)
        self._section_title(pi, "Meta Diária")
        self.prog_meta_lbl = self._progress_bar(pi, "Progresso", GREEN)
        self.prog_stop_lbl = self._progress_bar(pi, "Stop Loss",  RED)

        # Tabela últimas entradas — ocupa todo espaço restante
        tbl_card = self._card(inner)
        tbl_card.pack(fill="both", expand=True, padx=pad, pady=(10,pad))
        ti = tk.Frame(tbl_card, bg=CARD)
        ti.pack(fill="both", expand=True, padx=12, pady=10)
        self._section_title(ti, "Últimas Entradas")
        self.recent_table = self._build_table(
            ti, ["Hora","Ativo","Dir","Valor","Resultado","P&L","Estratégia"],
            [75, 110, 55, 75, 90, 80, 100], height=20)

    def _build_placar_card(self, parent, col):
        """Card WIN x LOSS com placar e barra de winrate."""
        frm = tk.Frame(parent, bg=CARD)
        frm.grid(row=0, column=col, sticky="ew", padx=(0,8), pady=0)
        tk.Frame(frm, bg=BORDER, height=1).pack(fill="x")
        tk.Frame(frm, bg=BORDER2, width=1).pack(side="left", fill="y")
        inner = tk.Frame(frm, bg=CARD)
        inner.pack(fill="both", expand=True, padx=8, pady=8)
        tk.Label(inner, text="PLACAR", bg=CARD, fg=TEXT3, font=self.fn_title).pack(anchor="w")

        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x", pady=(4,0))

        # WIN box
        wf = tk.Frame(row, bg="#0a1f0a", highlightbackground=GREEN2, highlightthickness=1)
        wf.pack(side="left", expand=True, fill="x", padx=(0,4))
        tk.Label(wf, text="W", bg="#0a1f0a", fg=GREEN, font=self.fn_title).pack(pady=(4,0))
        self.lbl_placar_w = tk.Label(wf, text="0", bg="#0a1f0a", fg=GREEN,
                                     font=tkfont.Font(family="Courier New", size=16, weight="bold"))
        self.lbl_placar_w.pack(pady=(0,4))

        # LOSS box
        lf = tk.Frame(row, bg="#1f0a0a", highlightbackground=RED, highlightthickness=1)
        lf.pack(side="left", expand=True, fill="x", padx=(4,0))
        tk.Label(lf, text="L", bg="#1f0a0a", fg=RED, font=self.fn_title).pack(pady=(4,0))
        self.lbl_placar_l = tk.Label(lf, text="0", bg="#1f0a0a", fg=RED,
                                     font=tkfont.Font(family="Courier New", size=16, weight="bold"))
        self.lbl_placar_l.pack(pady=(0,4))

        # Barra winrate
        track = tk.Frame(inner, bg=BORDER2, height=5)
        track.pack(fill="x", pady=(6,0))
        self.placar_bar = tk.Frame(track, bg=GREEN, height=5)
        self.placar_bar.place(x=0, y=0, relheight=1, relwidth=0)

        tk.Frame(frm, bg=BORDER,  height=1).pack(fill="x", side="bottom")
        tk.Frame(frm, bg=BORDER2, width=1).pack(side="right", fill="y")

    def _score_card(self, parent, label, value, color, col):
        frm = tk.Frame(parent, bg=CARD)
        frm.grid(row=0, column=col, sticky="ew", padx=(0,8) if col < 4 else 0)
        tk.Frame(frm, bg=BORDER, height=1).pack(fill="x")
        tk.Frame(frm, bg=BORDER2, width=1).pack(side="left", fill="y")
        inner = tk.Frame(frm, bg=CARD)
        inner.pack(fill="both", expand=True, padx=12, pady=10)
        tk.Label(inner, text=label, bg=CARD, fg=TEXT3, font=self.fn_title).pack(anchor="w")
        lbl = tk.Label(inner, text=value, bg=CARD, fg=color, font=self.fn_big)
        lbl.pack(anchor="w", pady=(3,0))
        tk.Frame(frm, bg=BORDER, height=1).pack(fill="x", side="bottom")
        tk.Frame(frm, bg=BORDER2, width=1).pack(side="right", fill="y")
        return lbl

    def _progress_bar(self, parent, label, color):
        frm = tk.Frame(parent, bg=CARD)
        frm.pack(fill="x", pady=(6,0))
        row = tk.Frame(frm, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text=label, bg=CARD, fg=TEXT2, font=self.fn_mono_s).pack(side="left")
        val_lbl = tk.Label(row, text="R$ 0,00 / R$ 0,00", bg=CARD, fg=TEXT2, font=self.fn_mono_s)
        val_lbl.pack(side="right")
        track = tk.Frame(frm, bg=BORDER2, height=4)
        track.pack(fill="x", pady=(3,0))
        fill = tk.Frame(track, bg=color, height=4)
        fill.place(x=0, y=0, relheight=1, width=0)
        val_lbl._fill  = fill
        val_lbl._track = track
        return val_lbl

    # ══════════════════════════════════════════════════════════
    #  TAB CONFIGURAR
    # ══════════════════════════════════════════════════════════
    def _build_tab_config(self):
        p = tk.Frame(self.content, bg=BG)
        self._panels["tab_config"] = p

        canvas = tk.Canvas(p, bg=BG, highlightthickness=0)
        sb = tk.Scrollbar(p, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        inner = tk.Frame(canvas, bg=BG)
        wid   = canvas.create_window((0,0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(wid, width=e.width))

        pad = 16

        # ── ACESSO ────────────────────────────────────────────
        ac = self._card(inner); ac.pack(fill="x", padx=pad, pady=(pad,0))
        ai = tk.Frame(ac, bg=CARD); ai.pack(fill="x", padx=12, pady=10)
        self._section_title(ai, "Acesso IQ Option")
        row1 = tk.Frame(ai, bg=CARD); row1.pack(fill="x")
        for i in range(2): row1.columnconfigure(i, weight=1, uniform="cfg")
        self.cfg_email = self._field(row1, "📧  Email", 0, 0, is_entry=True)
        self.cfg_senha = self._field(row1, "🔒  Senha", 0, 1, is_entry=True, show="•")
        row2 = tk.Frame(ai, bg=CARD); row2.pack(fill="x", pady=(10,0))
        for i in range(2): row2.columnconfigure(i, weight=1, uniform="cfg2")
        self.cfg_conta = self._field_select(row2, "Tipo de Conta", 0, 0,
                                             [("💰  Real","REAL"),("🧪  Demo","PRACTICE")])
        self.cfg_tf    = self._field_select(row2, "Timeframe", 0, 1,
                                             [("M1 — 1 min","M1"),("M5 — 5 min","M5"),("M15 — 15 min","M15")])

        # ── ESTRATÉGIA (5 cards) ──────────────────────────────
        est = self._card(inner); est.pack(fill="x", padx=pad, pady=(10,0))
        ei  = tk.Frame(est, bg=CARD); ei.pack(fill="x", padx=12, pady=10)
        self._section_title(ei, "Estratégia")
        sg = tk.Frame(ei, bg=CARD); sg.pack(fill="x")
        for i in range(5): sg.columnconfigure(i, weight=1, uniform="st")

        self.cfg_estrategia  = tk.IntVar(value=3)
        self.cfg_estrategias_selecionadas = {3}  # set com os números selecionados
        self._strategy_cards = []
        ICONS_EST = {
            1:"🎲", 2:"🧩", 3:"✅", 4:"🔵", 5:"🔷",
            6:"📈", 7:"⚡",  8:"💧", 9:"🔴", 10:"📐",
            11:"📊", 12:"🔥", 13:"👑",
            14:"🏰", 15:"📉",
        }

        # ── Label de modo ativo ──────────────────────────────
        self._lbl_modo_est = tk.Label(ei, text="📌 MODO FIXO — 1 estratégia",
                                       bg=CARD, fg=ACCENT,
                                       font=tkfont.Font(family="Segoe UI", size=9, weight="bold"))
        self._lbl_modo_est.pack(anchor="w", pady=(0,4))

        # ── Modo consenso (visível só no modo combo) ─────────
        self._frm_consenso = tk.Frame(ei, bg=CARD)
        self._frm_consenso.pack(fill="x", pady=(0,6))
        self._frm_consenso.pack_forget()  # escondido por padrão

        tk.Label(self._frm_consenso, text="Modo consenso:", bg=CARD, fg=TEXT2,
                 font=tkfont.Font(family="Segoe UI", size=9)).pack(side="left", padx=(0,6))
        self.cfg_modo_consenso = tk.StringVar(value="IA_PONDERA")
        for lbl, val in [("🤖 IA Pondera","IA_PONDERA"),("✅ Maioria","MAIORIA"),("🔒 Unânime","UNANIME")]:
            rb = tk.Radiobutton(self._frm_consenso, text=lbl, variable=self.cfg_modo_consenso,
                                value=val, bg=CARD, fg=TEXT, selectcolor=CARD,
                                activebackground=CARD, activeforeground=ACCENT,
                                font=tkfont.Font(family="Segoe UI", size=8))
            rb.pack(side="left", padx=4)

        # ── Grade de cards ───────────────────────────────────
        COLS = 5
        ests_list = sorted(ESTRATEGIAS.items())
        sg_rows = {}
        for idx, (n, (name, desc, _)) in enumerate(ests_list):
            row_idx = idx // COLS
            col_idx = idx % COLS
            if row_idx not in sg_rows:
                if row_idx == 0:
                    sg_rows[row_idx] = sg
                else:
                    sg_new = tk.Frame(ei, bg=CARD)
                    sg_new.pack(fill="x", pady=(4, 0))
                    for ci in range(COLS):
                        sg_new.columnconfigure(ci, weight=1, uniform=f"st{row_idx}")
                    sg_rows[row_idx] = sg_new
            icon = ICONS_EST.get(n, "🔹")
            c = self._strategy_card(sg_rows[row_idx], n, icon, name, desc, col_idx)
            self._strategy_cards.append(c)

        # ── Botão Limpar seleção ─────────────────────────────
        btn_clear = tk.Button(ei, text="✕ Limpar seleção", bg=SURFACE,
                              fg=TEXT2, relief="flat", bd=0, cursor="hand2",
                              font=tkfont.Font(family="Segoe UI", size=8),
                              command=self._clear_estrategias)
        btn_clear.pack(anchor="e", pady=(4,0))

        # ── VALORES ───────────────────────────────────────────
        val = self._card(inner); val.pack(fill="x", padx=pad, pady=(10,0))
        vi  = tk.Frame(val, bg=CARD); vi.pack(fill="x", padx=12, pady=10)
        self._section_title(vi, "Valores")
        vg = tk.Frame(vi, bg=CARD); vg.pack(fill="x")
        for i in range(4): vg.columnconfigure(i, weight=1, uniform="vl")
        self.cfg_entrada = self._field(vg, "Entrada base (R$)", 0, 0, default="5")
        self.cfg_meta    = self._field(vg, "Meta diária (R$)",  0, 1, default="30")
        self.cfg_stop    = self._field(vg, "Stop loss (R$)",    0, 2, default="20")
        # Delay — Combobox com opções claras
        delay_frm = tk.Frame(vg, bg=CARD)
        delay_frm.grid(row=0, column=3, sticky="ew", padx=(0,0), pady=(0,6))
        tk.Label(delay_frm, text="Delay entre ops (s)", bg=CARD, fg=TEXT2,
                 font=self.fn_title).pack(anchor="w", pady=(0,3))
        self.cfg_delay_var = tk.StringVar(value="5")
        self.cfg_delay = ttk.Combobox(delay_frm, textvariable=self.cfg_delay_var,
                                       values=["3 — Agressivo","5 — Normal","10 — Conservador","15","20","30","60"],
                                       font=self.fn_sans, width=14, state="readonly")
        self.cfg_delay.pack(fill="x", ipady=4)
        self.cfg_delay.set("5 — Normal")

        # ── GESTÃO DE RISCO (3 modos) ─────────────────────────
        gest = self._card(inner); gest.pack(fill="x", padx=pad, pady=(10,0))
        gi   = tk.Frame(gest, bg=CARD); gi.pack(fill="x", padx=12, pady=10)
        self._section_title(gi, "Gestão de Risco")

        # ── Seletor: 2 modos mutuamente exclusivos ────────────
        mode_row = tk.Frame(gi, bg=CARD); mode_row.pack(fill="x", pady=(0,8))
        for i in range(2): mode_row.columnconfigure(i, weight=1, uniform="gm")
        self.cfg_gestao_modo = tk.StringVar(value="MARTINGALE")
        self._gestao_btn_mg  = self._gestao_card(mode_row, "MARTINGALE", "🔄", "Martingale",
                                                  "Dobra após loss", 0)
        self._gestao_btn_sor = self._gestao_card(mode_row, "SOROS_REC",  "📈", "Soros + Rec.",
                                                  "Reinveste + recupera", 1)

        # Campos Martingale (visível por padrão)
        self.cfg_mg_frame = tk.Frame(gi, bg=CARD)
        self.cfg_mg_frame.pack(fill="x")
        fg2 = tk.Frame(self.cfg_mg_frame, bg=CARD); fg2.pack(fill="x", pady=(4,0))
        for i in range(2): fg2.columnconfigure(i, weight=1, uniform="mg")
        self.cfg_fator_mg = self._field(fg2, "Fator MG",    0, 0, default="2.0")
        self.cfg_max_mg   = self._field(fg2, "Máx. níveis", 0, 1, default="3")

        # Campos Soros + Recuperação (oculto até selecionar)
        self.cfg_soros_frame = tk.Frame(gi, bg=CARD)
        fsr = tk.Frame(self.cfg_soros_frame, bg=CARD); fsr.pack(fill="x", pady=(4,0))
        for i in range(3): fsr.columnconfigure(i, weight=1, uniform="sr")
        self.cfg_soros_niveis = self._field(fsr, "Níveis Soros", 0, 0, default="3")
        self.cfg_rec_payout   = self._field(fsr, "Payout (%)",   0, 1, default="80")
        self.cfg_rec_niveis   = self._field(fsr, "Níveis Rec.",   0, 2, default="3")
        self.cfg_soros_frame.pack_forget()
        # alias para compatibilidade
        self.cfg_rec_frame = self.cfg_soros_frame

        # ── OPÇÕES ────────────────────────────────────────────
        opts = self._card(inner); opts.pack(fill="x", padx=pad, pady=(10,0))
        oi   = tk.Frame(opts, bg=CARD); oi.pack(fill="x", padx=12, pady=10)
        self._section_title(oi, "Opções")
        self.cfg_filtro_hora = tk.BooleanVar(value=True)
        self._toggle_row(oi, "Filtro de horários ruins",
                         "Bloqueia abertura e fechamento de mercados", self.cfg_filtro_hora)
        self.cfg_auto_ativo  = tk.BooleanVar(value=True)
        self._toggle_row(oi, "IA escolhe o ativo",
                         "O bot seleciona o melhor ativo disponível", self.cfg_auto_ativo)

        # Toggle IA escolhe estratégia
        self.cfg_ia_estrategia = tk.BooleanVar(value=False)
        self._toggle_row(oi, "🤖 IA escolhe a estratégia",
                         "Avalia e seleciona a melhor estratégia para o momento",
                         self.cfg_ia_estrategia,
                         cmd=self._on_ia_estrategia_toggle)

        # ── MEMÓRIA DE PADRÕES VENCEDORES ─────────────────────
        sep_mem = tk.Frame(oi, bg=BORDER2, height=1)
        sep_mem.pack(fill="x", pady=(8,8))

        self.cfg_memoria_on = tk.BooleanVar(value=True)
        self._toggle_row(oi, "🧠 Memória de padrões vencedores",
                         "Replica cenários que já deram WIN anteriormente",
                         self.cfg_memoria_on)

        self._lbl_mem_stats = tk.Label(oi, text="🧠 Memória: inicializando...",
                                        bg=CARD, fg=TEXT2,
                                        font=tkfont.Font(family="Segoe UI", size=8))
        self._lbl_mem_stats.pack(anchor="w", pady=(2,4))
        self.after(800, self._atualizar_stats_memoria)

        btn_row_mem = tk.Frame(oi, bg=CARD)
        btn_row_mem.pack(fill="x", pady=(0,4))
        self._btn(btn_row_mem, "📋 Ver padrões",
                  self._ver_memoria, color=BORDER2, fg=TEXT2).pack(side="left", padx=(0,6))
        self._btn(btn_row_mem, "🗑 Limpar memória",
                  self._limpar_memoria, color="#3a1010", fg=RED).pack(side="left")

        # ── NOTIFICAÇÕES TELEGRAM ─────────────────────────────
        tg_card = self._card(inner)
        tg_card.pack(fill="x", padx=pad, pady=(10,0))
        tgi = tk.Frame(tg_card, bg=CARD)
        tgi.pack(fill="x", padx=12, pady=10)
        self._section_title(tgi, "📲 Notificações Telegram")

        # Toggle on/off
        self.cfg_telegram_on = tk.BooleanVar(value=False)
        self._toggle_row(tgi, "Enviar alertas para o Telegram",
                         "Receba sinais, resultados e resumo diário no seu celular",
                         self.cfg_telegram_on)

        # Campos token e chat_id
        tg_grid = tk.Frame(tgi, bg=CARD)
        tg_grid.pack(fill="x", pady=(8,0))
        tg_grid.columnconfigure(0, weight=1)
        tg_grid.columnconfigure(1, weight=1)

        # Token
        frm_tok = tk.Frame(tg_grid, bg=CARD)
        frm_tok.grid(row=0, column=0, sticky="ew", padx=(0,8), pady=(0,6))

        lbl_tok_row = tk.Frame(frm_tok, bg=CARD)
        lbl_tok_row.pack(fill="x")
        tk.Label(lbl_tok_row, text="Token do Bot", bg=CARD, fg=TEXT2,
                 font=self.fn_title).pack(side="left")
        lbl_tok_help = tk.Label(lbl_tok_row, text=" ⓘ", bg=CARD, fg=ACCENT,
                                font=self.fn_title, cursor="hand2")
        lbl_tok_help.pack(side="left")
        self._tooltip(lbl_tok_help,
            "Como obter o Token:\n\n1. Abra o Telegram\n2. Pesquise por @BotFather\n3. Digite /newbot\n4. Escolha um nome (ex: MeuBotFrancis)\n5. Username terminando em bot (ex: meufrancisbot)\n6. BotFather envia o Token\n   Ex: 123456789:ABCdef-GHIjkl...\n\nCole o token completo no campo.")

        self.cfg_tg_token = tk.Entry(frm_tok, bg=SURFACE, fg=TEXT,
                                      insertbackground=TEXT, relief="flat",
                                      font=self.fn_sans, bd=0,
                                      highlightbackground=BORDER2, highlightthickness=1,
                                      show="")
        self.cfg_tg_token.pack(fill="x", ipady=6, ipadx=6)
        self.cfg_tg_token.bind("<FocusIn>",  lambda e: self.cfg_tg_token.config(highlightbackground=ACCENT))
        self.cfg_tg_token.bind("<FocusOut>", lambda e: self.cfg_tg_token.config(highlightbackground=BORDER2))

        # Chat ID
        frm_cid = tk.Frame(tg_grid, bg=CARD)
        frm_cid.grid(row=0, column=1, sticky="ew", pady=(0,6))

        lbl_cid_row = tk.Frame(frm_cid, bg=CARD)
        lbl_cid_row.pack(fill="x")
        tk.Label(lbl_cid_row, text="Chat ID", bg=CARD, fg=TEXT2,
                 font=self.fn_title).pack(side="left")
        lbl_cid_help = tk.Label(lbl_cid_row, text=" ⓘ", bg=CARD, fg=ACCENT,
                                font=self.fn_title, cursor="hand2")
        lbl_cid_help.pack(side="left")
        self._tooltip(lbl_cid_help,
            "Como obter o Chat ID:\n\n1. Abra o Telegram\n2. Pesquise @userinfobot\n3. Clique Iniciar ou envie /start\n4. Ele mostra seu ID: 987654321\n\nOU acesse no navegador:\napi.telegram.org/bot<TOKEN>/getUpdates\ne copie o id em chat.")

        self.cfg_tg_chatid = tk.Entry(frm_cid, bg=SURFACE, fg=TEXT,
                                       insertbackground=TEXT, relief="flat",
                                       font=self.fn_sans, bd=0,
                                       highlightbackground=BORDER2, highlightthickness=1)
        self.cfg_tg_chatid.pack(fill="x", ipady=6, ipadx=6)
        self.cfg_tg_chatid.bind("<FocusIn>",  lambda e: self.cfg_tg_chatid.config(highlightbackground=ACCENT))
        self.cfg_tg_chatid.bind("<FocusOut>", lambda e: self.cfg_tg_chatid.config(highlightbackground=BORDER2))

        # Botão testar
        btn_tg_row = tk.Frame(tgi, bg=CARD)
        btn_tg_row.pack(fill="x", pady=(4,0))
        self._btn(btn_tg_row, "📤 Testar conexão",
                  self._testar_telegram, color=BORDER2, fg=ACCENT).pack(side="left")
        self._lbl_tg_status = tk.Label(btn_tg_row, text="", bg=CARD, fg=TEXT2,
                                        font=tkfont.Font(family="Segoe UI", size=8))
        self._lbl_tg_status.pack(side="left", padx=(10,0))

        # ── LISTBOX DE ATIVOS FUNCIONAIS ──────────────────────
        atv = self._card(inner); atv.pack(fill="x", padx=pad, pady=(10,0))
        avi = tk.Frame(atv, bg=CARD); avi.pack(fill="x", padx=12, pady=10)
        self._section_title(avi, "Ativo para Operar")

        # Frame com Listbox scrollável
        lb_frame = tk.Frame(avi, bg=CARD)
        lb_frame.pack(fill="x")
        lb_vsb = tk.Scrollbar(lb_frame, orient="vertical")
        lb_vsb.pack(side="right", fill="y")
        self.cfg_ativos_listbox = tk.Listbox(
            lb_frame, bg=SURFACE, fg=TEXT, selectbackground=ACCENT,
            selectforeground="#000", font=self.fn_sans, height=6,
            relief="flat", bd=0, highlightbackground=BORDER2,
            highlightthickness=1, activestyle="none",
            yscrollcommand=lb_vsb.set)
        lb_vsb.config(command=self.cfg_ativos_listbox.yview)
        self.cfg_ativos_listbox.pack(fill="x", side="left", expand=True)

        # Popular com opção IA Escolhe + ativos padrão
        self._render_ativos_listbox([(a, True) for a in ["IA Escolhe"] + ATIVOS_TESTE])

        tk.Label(avi, text="↑ Selecione um ativo ou deixe 'IA Escolhe'",
                 bg=CARD, fg=TEXT3, font=self.fn_small).pack(anchor="w", pady=(4,0))
        self.cfg_ativos_listbox.bind("<<ListboxSelect>>", self._on_listbox_ativo_select)

        # Campo ativo fixo (texto, visível quando não é auto-ativo E listbox não selecionado)
        self.cfg_ativo_fixo_frame = tk.Frame(avi, bg=CARD)
        self.cfg_ativo_fixo_frame.pack(fill="x", pady=(6,0))
        ar = tk.Frame(self.cfg_ativo_fixo_frame, bg=CARD); ar.pack(fill="x")
        ar.columnconfigure(0, weight=1)
        self.cfg_ativo_fixo = self._field(ar, "Ativo fixo manual (ex: EURUSD-OTC)", 0, 0, default="EURUSD-OTC")
        self.cfg_ativo_fixo_frame.pack_forget()
        self.cfg_auto_ativo.trace_add("write", lambda *a: self._on_auto_ativo_toggle())
        fat = self._card(inner); fat.pack(fill="x", padx=pad, pady=(10,0))
        fi  = tk.Frame(fat, bg=CARD); fi.pack(fill="x", padx=12, pady=10)
        self._section_title(fi, "Filtro de Ativos Ruins")

        self.cfg_filtro_ativo_on = tk.BooleanVar(value=True)
        self._toggle_row(fi, "Ativar filtro de ativos",
                         "Bloqueia automaticamente ativos com muitos losses",
                         self.cfg_filtro_ativo_on)

        ffg = tk.Frame(fi, bg=CARD); ffg.pack(fill="x", pady=(8,0))
        for i in range(3): ffg.columnconfigure(i, weight=1, uniform="ff")
        self.cfg_max_loss_seq = self._field(ffg, "Losses seguidos p/ bloquear", 0, 0, default="3")
        self.cfg_min_winrate  = self._field(ffg, "WR mínimo % (após N ops)",    0, 1, default="40")
        self.cfg_min_ops_wr   = self._field(ffg, "N ops p/ avaliar WR",         0, 2, default="5")

        ffg2 = tk.Frame(fi, bg=CARD); ffg2.pack(fill="x", pady=(6,0))
        ffg2.columnconfigure(0, weight=1); ffg2.columnconfigure(1, weight=2)
        self.cfg_cooldown_ops = self._field(ffg2, "Cooldown (ops em outros ativos)", 0, 0, default="10")
        tk.Label(ffg2, text="ℹ  Ativo desbloqueado após o cooldown de ops nos demais ativos.",
                 bg=CARD, fg=TEXT3, font=self.fn_small,
                 wraplength=260, justify="left").grid(row=0, column=1, sticky="w", padx=(10,0))

        # ── BOTÕES ────────────────────────────────────────────
        btn_bar = tk.Frame(inner, bg=BG)
        btn_bar.pack(fill="x", padx=pad, pady=(10,pad))
        self._btn(btn_bar, "▶  Salvar e Iniciar", self._save_and_start,
                  color=ACCENT, fg="#000", big=True).pack(side="left", padx=(0,8))
        self._btn(btn_bar, "💾  Salvar",   self._save_config,  color=BORDER2, fg=TEXT).pack(side="left", padx=(0,8))
        self._btn(btn_bar, "↩  Restaurar", self._reset_config, color=BORDER2, fg=TEXT2).pack(side="left")

    def _on_auto_ativo_toggle(self):
        auto = self.cfg_auto_ativo.get()
        if auto:
            self.cfg_ativo_fixo_frame.pack_forget()
            # Selecionar "IA Escolhe" na listbox
            try:
                self.cfg_ativos_listbox.selection_clear(0, "end")
                self.cfg_ativos_listbox.selection_set(0)
                self.cfg_ativos_listbox.see(0)
            except: pass
        else:
            # Deixar listbox controlar — mostrar campo manual só se não tiver seleção válida
            sel = self.cfg_ativos_listbox.curselection()
            if not sel or self.cfg_ativos_listbox.get(sel[0]) == "IA Escolhe":
                self.cfg_ativo_fixo_frame.pack(fill="x", pady=(6,0))


    # ══════════════════════════════════════════════════════════
    #  MEMÓRIA DE PADRÕES — MÉTODOS DA UI
    # ══════════════════════════════════════════════════════════
    def _atualizar_stats_memoria(self):
        try:
            stats = self.memoria_padroes.estatisticas()
            if stats["padroes"] == 0:
                txt = "🧠 Memória: vazia (aprende com cada WIN)"
            else:
                txt = (f"🧠 {stats['padroes']} padrões | "
                       f"{stats['ativos']} ativos | "
                       f"WR={stats['wr_geral']:.0%} | "
                       f"{stats['wins']}/{stats['total']} ops")
            self._lbl_mem_stats.config(text=txt)
        except Exception:
            pass
        self.after(10000, self._atualizar_stats_memoria)  # atualiza a cada 10s

    def _ver_memoria(self):
        stats = self.memoria_padroes.estatisticas()
        padroes_por_ativo = {}
        for at, lista in self.memoria_padroes._padroes.items():
            melhores = sorted(lista, key=lambda x: x["wr"], reverse=True)[:5]
            padroes_por_ativo[at] = melhores

        win = tk.Toplevel(self)
        win.title("🧠 Memória de Padrões Vencedores")
        win.configure(bg=BG)
        win.geometry("680x480")

        tk.Label(win, text="🧠 Padrões Vencedores Salvos",
                 bg=BG, fg=ACCENT,
                 font=tkfont.Font(family="Segoe UI", size=13, weight="bold")).pack(pady=(16,4))

        sub = (f"  {stats['padroes']} padrões | "
               f"{stats['ativos']} ativos | "
               f"WR geral={stats['wr_geral']:.0%} | "
               f"{stats['wins']}/{stats['total']} operações registradas")
        tk.Label(win, text=sub, bg=BG, fg=TEXT2,
                 font=tkfont.Font(family="Segoe UI", size=9)).pack(pady=(0,10))

        frm = tk.Frame(win, bg=BG)
        frm.pack(fill="both", expand=True, padx=16, pady=(0,16))

        vsb = tk.Scrollbar(frm, orient="vertical")
        vsb.pack(side="right", fill="y")

        cols = ["Ativo","Estratégia","Direção","Wins","Total","WR","Sim.Mín"]
        style_m = ttk.Style()
        style_m.configure("Mem.Treeview", background=CARD, foreground=TEXT2,
                          fieldbackground=CARD, rowheight=24,
                          font=("Segoe UI", 9))
        style_m.configure("Mem.Treeview.Heading", background=BORDER2,
                          foreground=YELLOW, font=("Segoe UI", 9, "bold"))

        tv = ttk.Treeview(frm, columns=cols, show="headings",
                          height=16, style="Mem.Treeview",
                          yscrollcommand=vsb.set, selectmode="none")
        vsb.config(command=tv.yview)

        widths = [100, 120, 70, 50, 55, 55, 70]
        for c, w in zip(cols, widths):
            tv.heading(c, text=c, anchor="center")
            tv.column(c, width=w, minwidth=w, anchor="center")

        tv.tag_configure("hi",  foreground=GREEN)
        tv.tag_configure("med", foreground=YELLOW)
        tv.tag_configure("low", foreground=RED)

        for at, lista in sorted(padroes_por_ativo.items()):
            for e in lista:
                fp   = e.get("fp", {})
                est  = fp.get("estrategia", "?")
                d    = fp.get("direcao",    "?").upper()
                wins = e["wins"]
                tot  = e["total"]
                wr   = e["wr"]
                tag  = "hi" if wr >= 0.75 else ("med" if wr >= 0.60 else "low")
                tv.insert("", "end",
                          values=[at, est, d, wins, tot, f"{wr:.0%}", f"{_LIMIAR_SIM:.0%}"],
                          tags=(tag,))

        if stats["padroes"] == 0:
            tv.insert("", "end", values=["—","Nenhum padrão","—","—","—","—","—"])

        tv.pack(fill="both", expand=True)
        tk.Button(win, text="Fechar", bg=BORDER2, fg=TEXT, relief="flat",
                  command=win.destroy,
                  font=tkfont.Font(family="Segoe UI", size=10)).pack(pady=(0,12))

    def _limpar_memoria(self):
        from tkinter import messagebox as _mb
        if _mb.askyesno("Limpar Memória",
                        "Apagar TODOS os padrões vencedores salvos?\n"
                        "Esta ação não pode ser desfeita."):
            self.memoria_padroes.limpar()
            self._log_warn("🧠 Memória de padrões apagada.")
            self._atualizar_stats_memoria()


    # ══════════════════════════════════════════════════════════
    #  TOOLTIP
    # ══════════════════════════════════════════════════════════
    def _tooltip(self, widget, text):
        """Exibe tooltip ao passar o mouse sobre o widget."""
        tip = None

        def _show(event):
            nonlocal tip
            x = widget.winfo_rootx() + 20
            y = widget.winfo_rooty() + 20
            tip = tk.Toplevel(widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            tip.attributes("-topmost", True)
            frm = tk.Frame(tip, bg="#1a2332",
                           highlightbackground=ACCENT, highlightthickness=1)
            frm.pack()
            tk.Label(frm, text=text, bg="#1a2332", fg=TEXT,
                     font=tkfont.Font(family="Segoe UI", size=9),
                     justify="left", padx=12, pady=10).pack()

        def _hide(event):
            nonlocal tip
            if tip:
                tip.destroy()
                tip = None

        widget.bind("<Enter>", _show)
        widget.bind("<Leave>", _hide)

    # ══════════════════════════════════════════════════════════
    #  TELEGRAM — MOTOR DE NOTIFICAÇÕES
    # ══════════════════════════════════════════════════════════
    def _tg_send(self, msg, parse_mode="HTML"):
        """Envia mensagem pelo Telegram em thread separada."""
        token   = self.cfg_tg_token.get().strip()
        chat_id = self.cfg_tg_chatid.get().strip()
        if not token or not chat_id or not self.cfg_telegram_on.get():
            return
        import threading, urllib.request, urllib.parse
        def _do():
            try:
                url  = f"https://api.telegram.org/bot{token}/sendMessage"
                data = urllib.parse.urlencode({
                    "chat_id":    chat_id,
                    "text":       msg,
                    "parse_mode": parse_mode,
                }).encode()
                req = urllib.request.Request(url, data=data, method="POST")
                with urllib.request.urlopen(req, timeout=8) as r:
                    r.read()
            except Exception as e:
                self.after(0, lambda: self._log_warn(f"Telegram erro: {e}"))
        threading.Thread(target=_do, daemon=True).start()

    def _testar_telegram(self):
        """Testa a conexão com o Telegram com diagnóstico detalhado."""
        token   = self.cfg_tg_token.get().strip()
        chat_id = self.cfg_tg_chatid.get().strip()

        # ── Validações antes de enviar ────────────────────────
        if not token:
            self._lbl_tg_status.config(text="⚠ Token vazio", fg=RED); return
        if not chat_id:
            self._lbl_tg_status.config(text="⚠ Chat ID vazio", fg=RED); return

        # Token deve ter formato XXXXXXXXX:AAA...
        if ":" not in token:
            self._lbl_tg_status.config(
                text="⚠ Token inválido — formato: 123456789:ABCdef...", fg=RED); return

        # Chat ID deve ser numérico (pode ter - no início para grupos)
        chat_id_clean = chat_id.lstrip("-")
        if not chat_id_clean.isdigit():
            self._lbl_tg_status.config(
                text="⚠ Chat ID inválido — use só números (ex: 987654321)", fg=RED); return

        self._lbl_tg_status.config(text="⏳ Verificando token...", fg=YELLOW)

        import threading, urllib.request, urllib.parse, json as _j
        def _do():
            try:
                # Passo 1: validar token com getMe
                url_me = f"https://api.telegram.org/bot{token}/getMe"
                req_me = urllib.request.Request(url_me, method="GET")
                with urllib.request.urlopen(req_me, timeout=8) as r:
                    resp_me = _j.loads(r.read())

                if not resp_me.get("ok"):
                    self.after(0, lambda: self._lbl_tg_status.config(
                        text="❌ Token inválido — verifique o token do @BotFather", fg=RED))
                    return

                bot_name = resp_me["result"].get("username","?")
                self.after(0, lambda n=bot_name: self._lbl_tg_status.config(
                    text=f"✅ Token OK (@{n}) — enviando mensagem...", fg=YELLOW))

                # Passo 2: enviar mensagem de teste
                url_send = f"https://api.telegram.org/bot{token}/sendMessage"
                msg = (
                    "\U0001f916 <b>Francis Terminal \u2014 Conectado!</b>\n\n"
                    "\u2705 Notificações ativadas com sucesso.\n"
                    "Você receberá sinais, resultados e resumo diário aqui."
                )
                data = urllib.parse.urlencode({
                    "chat_id": chat_id, "text": msg, "parse_mode": "HTML"
                }).encode()
                req_send = urllib.request.Request(url_send, data=data, method="POST")
                with urllib.request.urlopen(req_send, timeout=8) as r:
                    resp_send = _j.loads(r.read())

                if resp_send.get("ok"):
                    self.after(0, lambda: self._lbl_tg_status.config(
                        text="✅ Mensagem enviada com sucesso!", fg=GREEN))
                else:
                    desc = resp_send.get("description","erro desconhecido")
                    self.after(0, lambda d=desc: self._lbl_tg_status.config(
                        text=f"❌ {d}", fg=RED))

            except urllib.error.HTTPError as e:
                code = e.code
                if code == 400:
                    hint = "Chat ID incorreto ou bot não iniciado — abra o bot no Telegram e envie /start"
                elif code == 401:
                    hint = "Token inválido — copie novamente do @BotFather"
                elif code == 403:
                    hint = "Bot bloqueado — desbloqueie o bot no Telegram"
                else:
                    hint = f"HTTP {code}"
                self.after(0, lambda h=hint: self._lbl_tg_status.config(
                    text=f"❌ {h}", fg=RED))
            except Exception as e:
                self.after(0, lambda err=e: self._lbl_tg_status.config(
                    text=f"❌ {err}", fg=RED))

        threading.Thread(target=_do, daemon=True).start()

    def _tg_sinal(self, ativo, direcao, score, estrategia, valor):
        """Notifica sinal antes da entrada."""
        emoji = "📈" if direcao == "call" else "📉"
        msg = (
            f"{emoji} <b>SINAL DETECTADO</b>\n"
            f"━━━━━━━━━━━━━━\n"
            f"🪙 <b>Ativo:</b> {ativo}\n"
            f"🎯 <b>Direção:</b> {direcao.upper()}\n"
            f"📊 <b>Score:</b> {score}/100\n"
            f"⚡ <b>Estratégia:</b> {estrategia}\n"
            f"💵 <b>Valor:</b> R$ {valor:.2f}\n"
            f"🕐 <b>Hora:</b> {__import__('datetime').datetime.now().strftime('%H:%M:%S')}"
        )
        self._tg_send(msg)

    def _tg_resultado(self, ativo, direcao, resultado, profit, lucro_total, wins, losses):
        """Notifica resultado da operação."""
        if resultado == "WIN":
            emoji, cor = "✅", "🟢"
        elif resultado == "LOSS":
            emoji, cor = "❌", "🔴"
        else:
            emoji, cor = "➖", "🟡"
        wr = f"{wins/(wins+losses)*100:.0f}%" if (wins+losses) > 0 else "—"
        msg = (
            f"{emoji} <b>{resultado}</b> — {ativo} {direcao.upper()}\n"
            f"━━━━━━━━━━━━━━\n"
            f"{cor} <b>P&L:</b> R$ {profit:+.2f}\n"
            f"💰 <b>Lucro total:</b> R$ {lucro_total:+.2f}\n"
            f"📈 <b>Wins:</b> {wins}  📉 <b>Losses:</b> {losses}\n"
            f"🎯 <b>Win Rate:</b> {wr}\n"
            f"🕐 {__import__('datetime').datetime.now().strftime('%H:%M:%S')}"
        )
        self._tg_send(msg)

    def _tg_resumo_diario(self):
        """Envia resumo diário."""
        import datetime
        wins   = self.wins
        losses = self.loss
        total  = wins + losses
        wr     = f"{wins/total*100:.0f}%" if total > 0 else "—"
        lucro  = self.lucro
        emoji_lucro = "🏆" if lucro >= 0 else "⛔"
        msg = (
            f"📋 <b>RESUMO DO DIA</b>\n"
            f"━━━━━━━━━━━━━━\n"
            f"📅 {datetime.datetime.now().strftime('%d/%m/%Y')}\n\n"
            f"✅ <b>Wins:</b> {wins}\n"
            f"❌ <b>Losses:</b> {losses}\n"
            f"🎯 <b>Total:</b> {total} operações\n"
            f"📊 <b>Win Rate:</b> {wr}\n"
            f"{emoji_lucro} <b>Lucro:</b> R$ {lucro:+.2f}\n\n"
            f"🧠 <b>Memória:</b> {self.memoria_padroes.estatisticas()['padroes']} padrões salvos"
        )
        self._tg_send(msg)

    def _on_ia_estrategia_toggle(self):
        """Quando IA estratégia é ativada, desabilita visualmente os cards de estratégia."""
        ia_on = self.cfg_ia_estrategia.get()
        for cv in self._strategy_cards:
            try:
                cv.config(state="disabled" if ia_on else "normal")
            except: pass
        if ia_on:
            self._log_info("🤖 IA estratégia ativada: selecionará a melhor estratégia automaticamente.")
        else:
            self._log_sys("Seleção manual de estratégia reativada.")
        self._atualizar_modo_label()

    def _render_ativos_listbox(self, resultados):
        """Popula a Listbox de ativos. resultados = [(nome, ok), ...]"""
        try:
            self.cfg_ativos_listbox.delete(0, "end")
        except: return

        # Primeiro item sempre: IA Escolhe
        self.cfg_ativos_listbox.insert("end", "🤖  IA Escolhe")
        self.cfg_ativos_listbox.itemconfig(0, fg=ACCENT, selectforeground="#000")

        for ativo, ok in resultados:
            if ativo == "IA Escolhe":
                continue
            self.cfg_ativos_listbox.insert("end", ativo)
            idx = self.cfg_ativos_listbox.size() - 1
            cor = TEXT if ok else GRAY
            self.cfg_ativos_listbox.itemconfig(idx, fg=cor)

        # Selecionar IA Escolhe por padrão
        self.cfg_ativos_listbox.selection_set(0)

        # Atualizar lista de ativos funcionais
        self.ativos_funcionais = [a for a, ok in resultados if ok and a != "IA Escolhe"]

    def _on_listbox_ativo_select(self, event=None):
        """Callback quando usuário seleciona ativo na Listbox."""
        try:
            sel = self.cfg_ativos_listbox.curselection()
            if not sel:
                return
            ativo_sel = self.cfg_ativos_listbox.get(sel[0])
            if "IA Escolhe" in ativo_sel:
                self.cfg_auto_ativo.set(True)
                self.cfg_ativo_fixo_frame.pack_forget()
            else:
                self.cfg_auto_ativo.set(False)
                # Preencher campo fixo com o ativo selecionado
                ativo_clean = ativo_sel.strip()
                self.cfg_ativo_fixo.delete(0, "end")
                self.cfg_ativo_fixo.insert(0, ativo_clean)
                self.cfg_ativo_fixo_frame.pack_forget()  # campo manual desnecessário quando listbox ok
        except: pass

    # ── Strategy card canvas (original do FrancisTerminal) ───
    def _strategy_card(self, parent, n, icon, name, desc, col):
        # Fonte de verdade = set de selecionados, não o IntVar
        active = (n in self.cfg_estrategias_selecionadas)
        frm    = tk.Frame(parent, bg=CARD if active else SURFACE, cursor="hand2")
        frm.grid(row=0, column=col, sticky="ew", padx=(0,8) if col < 4 else 0)
        cv = tk.Canvas(frm, bg=parent["bg"], highlightthickness=0, height=78)
        cv.pack(fill="x")
        cv._n      = n
        cv._active = active

        def draw_card(cv=cv, n=n, icon=icon, name=name, desc=desc):
            cv.delete("all")
            w  = cv.winfo_width() or 90
            bc = ACCENT if cv._active else BORDER2
            bg = CARD   if cv._active else SURFACE
            r  = 6
            cv.create_polygon(r,0, w-r,0, w,r, w,74-r, w-r,74, r,74, 0,74-r, 0,r,
                               smooth=True, fill=bg, outline=bc, width=2 if cv._active else 1)
            cv.create_text(w//2, 18, text=icon, font=("Segoe UI Emoji",13), fill=TEXT, anchor="center")
            nc = ACCENT if cv._active else TEXT
            cv.create_text(w//2, 42, text=name, font=("Courier New",8,"bold"), fill=nc,  anchor="center")
            cv.create_text(w//2, 58, text=desc, font=("Segoe UI",7),           fill=TEXT3, anchor="center")

        cv.bind("<Configure>", lambda e, c=cv: draw_card(c))
        cv.bind("<Button-1>",  lambda e, c=cv: self._select_strategy_event(e, c))
        cv._draw = draw_card
        return cv

    def _select_strategy_event(self, event, clicked_cv):
        """Wrapper que passa o estado do evento (Ctrl) para _select_strategy."""
        clicked_cv._last_event_state = event.state
        self._select_strategy(clicked_cv)

    def _select_strategy(self, clicked_cv):
        """Toggle multi-seleção de estratégias.
        - Clique simples: seleciona APENAS esse card (modo fixo)
        - Ctrl+Clique: adiciona/remove do grupo (modo combinação)
        """
        n = clicked_cv._n

        # Detectar se Ctrl está pressionado para multi-seleção
        try:
            ctrl_pressionado = bool(getattr(clicked_cv, "_last_event_state", 0) & 0x0004)
        except:
            ctrl_pressionado = False

        if ctrl_pressionado and len(self.cfg_estrategias_selecionadas) > 0:
            # CTRL: toggle — adiciona ou remove do grupo
            if n in self.cfg_estrategias_selecionadas:
                if len(self.cfg_estrategias_selecionadas) > 1:
                    self.cfg_estrategias_selecionadas.discard(n)
            else:
                self.cfg_estrategias_selecionadas.add(n)
        else:
            # Clique normal: seleciona SOMENTE este card
            self.cfg_estrategias_selecionadas = {n}

        # cfg_estrategia = número clicado (compatibilidade com save/load)
        self.cfg_estrategia.set(n)

        # Redesenhar todos os cards
        for cv in self._strategy_cards:
            cv._active = (cv._n in self.cfg_estrategias_selecionadas)
            cv._draw()

        self._atualizar_modo_label()

    def _clear_estrategias(self):
        """Mantém apenas a primeira selecionada."""
        primeiro = min(self.cfg_estrategias_selecionadas) if self.cfg_estrategias_selecionadas else 3
        self.cfg_estrategias_selecionadas = {primeiro}
        self.cfg_estrategia.set(primeiro)
        for cv in self._strategy_cards:
            cv._active = (cv._n == primeiro)
            cv._draw()
        self._atualizar_modo_label()

    def _atualizar_modo_label(self):
        """Atualiza o label de modo e mostra/esconde painel de consenso."""
        try:
            n_sel = len(self.cfg_estrategias_selecionadas)
            ia_on = self.cfg_ia_estrategia.get()

            if ia_on:
                texto = "🤖 MODO IA — varredura automática"
                cor   = YELLOW
            elif n_sel == 1:
                n = next(iter(self.cfg_estrategias_selecionadas))
                nome = ESTRATEGIAS.get(n, ("?","",""))[0]
                texto = f"📌 MODO FIXO — {nome}"
                cor   = ACCENT
            else:
                nomes = "+".join(ESTRATEGIAS.get(n,("?","",""))[0]
                                 for n in sorted(self.cfg_estrategias_selecionadas))
                texto = f"🔀 MODO COMBINAÇÃO — {n_sel} estratégias: {nomes}"
                cor   = GREEN

            self._lbl_modo_est.config(text=texto, fg=cor)

            # Mostrar/esconder painel de consenso
            if n_sel > 1 and not ia_on:
                self._frm_consenso.pack(fill="x", pady=(0,6))
            else:
                self._frm_consenso.pack_forget()
        except Exception:
            pass

    # ── Gestão card ──────────────────────────────────────────
    def _gestao_card(self, parent, mode, icon, name, desc, col):
        frm = tk.Frame(parent, bg=CARD if mode == "MARTINGALE" else SURFACE,
                       cursor="hand2",
                       highlightbackground=ACCENT if mode=="MARTINGALE" else BORDER2,
                       highlightthickness=1)
        frm.grid(row=0, column=col, sticky="ew", padx=(0,8) if col < 2 else 0, pady=(0,4))
        frm._mode = mode
        inner = tk.Frame(frm, bg=frm["bg"])
        inner.pack(padx=10, pady=8)
        tk.Label(inner, text=icon, bg=frm["bg"], fg=TEXT, font=self.fn_sans).pack()
        nm = tk.Label(inner, text=name, bg=frm["bg"], fg=ACCENT if mode=="MARTINGALE" else TEXT,
                      font=self.fn_sans_b)
        nm.pack()
        tk.Label(inner, text=desc, bg=frm["bg"], fg=TEXT3, font=self.fn_mono_s).pack()
        frm._name_lbl = nm
        for w in (frm, inner, nm):
            w.bind("<Button-1>", lambda e, m=mode: self._on_gestao_mode(m))
        return frm

    def _on_gestao_mode(self, mode):
        """mode = MARTINGALE ou SOROS_REC (mutuamente exclusivos)."""
        self.cfg_gestao_modo.set(mode)
        btns = {
            "MARTINGALE": self._gestao_btn_mg,
            "SOROS_REC":  self._gestao_btn_sor,
        }
        for m, btn in btns.items():
            active = (m == mode)
            bg = CARD if active else SURFACE
            bc = ACCENT if active else BORDER2
            fc = ACCENT if active else TEXT
            btn.config(bg=bg, highlightbackground=bc)
            for w in btn.winfo_children():
                try: w.config(bg=bg)
                except: pass
                for ww in w.winfo_children():
                    try: ww.config(bg=bg)
                    except: pass
            try: btn._name_lbl.config(fg=fc)
            except: pass

        # Mostrar campos do modo ativo
        self.cfg_mg_frame.pack_forget()
        self.cfg_soros_frame.pack_forget()
        if mode == "MARTINGALE": self.cfg_mg_frame.pack(fill="x")
        else:                    self.cfg_soros_frame.pack(fill="x")

    # ══════════════════════════════════════════════════════════
    #  TAB TRADES
    # ══════════════════════════════════════════════════════════
    def _build_tab_trades(self):
        p = tk.Frame(self.content, bg=BG)
        self._panels["tab_trades"] = p
        pad = 16
        c   = self._card(p); c.pack(fill="both", expand=True, padx=pad, pady=pad)
        inner = tk.Frame(c, bg=CARD); inner.pack(fill="both", expand=True, padx=12, pady=10)

        hdr = tk.Frame(inner, bg=CARD); hdr.pack(fill="x")
        self._section_title(hdr, "Histórico de Trades")
        self._btn(hdr, "🗑  Limpar", self._clear_trades, color=BORDER2, fg=TEXT2, small=True).pack(side="right")

        cols   = ["Hora","Ativo","Direção","Valor","Resultado","P&L","Estratégia","Score","Saldo"]
        widths = [75, 110, 70, 80, 90, 90, 110, 60, 90]
        self.all_trades_table = self._build_table(inner, cols, widths, height=20)

    # ══════════════════════════════════════════════════════════
    #  TAB LOG / TERMINAL
    # ══════════════════════════════════════════════════════════
    def _build_tab_log(self):
        p = tk.Frame(self.content, bg=BG)
        self._panels["tab_log"] = p
        pad = 16
        c   = self._card(p); c.pack(fill="both", expand=True, padx=pad, pady=pad)
        inner = tk.Frame(c, bg=CARD); inner.pack(fill="both", expand=True, padx=12, pady=10)

        hdr = tk.Frame(inner, bg=CARD); hdr.pack(fill="x")
        self._section_title(hdr, "Terminal Log")
        self._btn(hdr, "🗑  Limpar", self._clear_log, color=BORDER2, fg=TEXT2, small=True).pack(side="right")

        self.terminal = tk.Text(inner, bg="#050708", fg=TEXT2, font=self.fn_mono_s,
                                bd=0, relief="flat", insertbackground=TEXT, wrap="word",
                                state="disabled",
                                highlightbackground=BORDER, highlightthickness=1)
        vsb = tk.Scrollbar(inner, command=self.terminal.yview)
        self.terminal.config(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.terminal.pack(fill="both", expand=True, pady=(8,0))

        self.terminal.tag_configure("win",    foreground=GREEN)
        self.terminal.tag_configure("loss",   foreground=RED)
        self.terminal.tag_configure("warn",   foreground=YELLOW)
        self.terminal.tag_configure("info",   foreground=ACCENT)
        self.terminal.tag_configure("sys",    foreground=TEXT3)
        self.terminal.tag_configure("normal", foreground=TEXT2)

        self._log_sys(f"Francis Union {VERSION} pronto.")

    # ══════════════════════════════════════════════════════════
    #  SIDEBAR DIREITA — Sinal atual + Gestão em tempo real
    # ══════════════════════════════════════════════════════════
    def _build_sidebar_right(self, parent):
        sb = tk.Frame(parent, bg=SURFACE, width=256)
        sb.pack(side="right", fill="y")
        sb.pack_propagate(False)
        tk.Frame(sb, bg=BORDER, width=1).pack(side="left", fill="y")

        inner = tk.Frame(sb, bg=SURFACE)
        inner.pack(fill="both", expand=True, padx=12, pady=12)

        # ── Sinal atual ──────────────────────────────────────
        self._sr_label(inner, "📡  SINAL ATUAL")
        self.signal_frame = tk.Frame(inner, bg=CARD)
        self.signal_frame.pack(fill="x", pady=(4,12))
        tk.Frame(self.signal_frame, bg=BORDER, height=1).pack(fill="x")
        si = tk.Frame(self.signal_frame, bg=CARD)
        si.pack(fill="x", padx=10, pady=10)

        self.sig_searching = tk.Frame(si, bg=CARD)
        self.sig_searching.pack(fill="x")
        sr = tk.Frame(self.sig_searching, bg=CARD)
        sr.pack()
        self.spin_lbl = tk.Label(sr, text="⏳", bg=CARD, fg=TEXT2, font=self.fn_sans)
        self.spin_lbl.pack(side="left", padx=(0,6))
        tk.Label(sr, text="BOT procurando entrada...", bg=CARD, fg=TEXT2, font=self.fn_mono_s).pack(side="left")

        self.sig_found = tk.Frame(si, bg=CARD)
        self.sig_asset_lbl  = tk.Label(self.sig_found, text="—",      bg=CARD, fg=TEXT,   font=self.fn_sans_b)
        self.sig_asset_lbl.pack()
        self.sig_dir_lbl    = tk.Label(self.sig_found, text="—",      bg=CARD, fg=ACCENT, font=self.fn_big)
        self.sig_dir_lbl.pack()
        self.sig_score_lbl  = tk.Label(self.sig_found, text="score=—", bg=CARD, fg=TEXT3, font=self.fn_mono_s)
        self.sig_score_lbl.pack()
        self.sig_est_lbl    = tk.Label(self.sig_found, text="",        bg=CARD, fg=YELLOW, font=self.fn_mono_s)
        self.sig_est_lbl.pack()
        self.sig_det_lbl    = tk.Label(self.sig_found, text="",        bg=CARD, fg=TEXT2, font=self.fn_mono_s,
                                       wraplength=200, justify="center")
        self.sig_det_lbl.pack(pady=(2,0))

        # ── Gestão em tempo real ──────────────────────────────
        self._sr_label(inner, "📊  GESTÃO")
        gest_card = tk.Frame(inner, bg=CARD)
        gest_card.pack(fill="x", pady=(4,12))
        tk.Frame(gest_card, bg=BORDER, height=1).pack(fill="x")
        gi = tk.Frame(gest_card, bg=CARD)
        gi.pack(fill="x", padx=10, pady=10)

        def _gfield(label):
            tk.Label(gi, text=label, bg=CARD, fg=TEXT3, font=self.fn_title).pack(anchor="w", pady=(6,0))
            lbl = tk.Label(gi, text="—", bg=CARD, fg=TEXT, font=self.fn_sans)
            lbl.pack(anchor="w")
            return lbl

        self.lbl_gest_modo   = _gfield("Modo")
        self.lbl_gest_prox   = _gfield("Próxima entrada")
        self.lbl_gest_nivel  = _gfield("Nível")
        self.lbl_gest_rec    = _gfield("Em recuperação")

        # ── Filtro de ativos ──────────────────────────────────
        self._sr_label(inner, "🚫  ATIVOS BLOQUEADOS")
        self.filtro_frame = tk.Frame(inner, bg=CARD)
        self.filtro_frame.pack(fill="x", pady=(4,0))
        tk.Frame(self.filtro_frame, bg=BORDER, height=1).pack(fill="x")
        self.filtro_inner = tk.Frame(self.filtro_frame, bg=CARD)
        self.filtro_inner.pack(fill="x", padx=8, pady=6)
        self.lbl_filtro_vazio = tk.Label(self.filtro_inner, text="Nenhum bloqueado",
                                          bg=CARD, fg=TEXT3, font=self.fn_small)
        self.lbl_filtro_vazio.pack(anchor="w")

    def _sr_label(self, parent, text):
        tk.Label(parent, text=text, bg=parent["bg"], fg=TEXT3,
                 font=self.fn_title).pack(anchor="w", pady=(8,2))

    # ══════════════════════════════════════════════════════════
    #  HELPERS UI
    # ══════════════════════════════════════════════════════════
    def _card(self, parent, pad=0):
        return tk.Frame(parent, bg=CARD, bd=0)

    def _section_title(self, parent, text):
        tk.Label(parent, text=text, bg=CARD, fg=TEXT3,
                 font=self.fn_title).pack(anchor="w", pady=(0,8))

    def _field(self, parent, label, row, col, is_entry=False, show=None, default=""):
        frm = tk.Frame(parent, bg=CARD)
        frm.grid(row=row, column=col, sticky="ew",
                 padx=(0,10) if col == 0 else 0, pady=(0,6))
        tk.Label(frm, text=label, bg=CARD, fg=TEXT2, font=self.fn_title).pack(anchor="w", pady=(0,3))
        e = tk.Entry(frm, bg=SURFACE, fg=TEXT, insertbackground=TEXT, relief="flat",
                     font=self.fn_sans, bd=0,
                     highlightbackground=BORDER2, highlightthickness=1,
                     show=show or "")
        e.pack(fill="x", ipady=6, ipadx=6)
        if default: e.insert(0, default)
        e.bind("<FocusIn>",  lambda ev, w=e: w.config(highlightbackground=ACCENT))
        e.bind("<FocusOut>", lambda ev, w=e: w.config(highlightbackground=BORDER2))
        return e

    def _field_select(self, parent, label, row, col, options):
        frm = tk.Frame(parent, bg=CARD)
        frm.grid(row=row, column=col, sticky="ew",
                 padx=(0,10) if col == 0 else 0, pady=(0,6))
        tk.Label(frm, text=label, bg=CARD, fg=TEXT2, font=self.fn_title).pack(anchor="w", pady=(0,3))
        var = tk.StringVar(value=options[0][0])
        cb  = ttk.Combobox(frm, textvariable=var, values=[o[0] for o in options],
                           state="readonly", font=self.fn_sans)
        cb.pack(fill="x")
        cb._options = options
        cb._var     = var
        return cb

    def _toggle_row(self, parent, name, desc, var, cmd=None):
        frm = tk.Frame(parent, bg=CARD)
        frm.pack(fill="x", pady=(4,0))
        tk.Frame(frm, bg=BORDER, height=1).pack(fill="x")
        inner = tk.Frame(frm, bg=CARD)
        inner.pack(fill="x", pady=7)
        info  = tk.Frame(inner, bg=CARD)
        info.pack(side="left", fill="x", expand=True)
        tk.Label(info, text=name, bg=CARD, fg=TEXT, font=self.fn_sans).pack(anchor="w")
        tk.Label(info, text=desc, bg=CARD, fg=TEXT3, font=self.fn_mono_s).pack(anchor="w")
        ToggleSwitch(inner, variable=var, command=cmd).pack(side="right", padx=(8,0))

    def _btn(self, parent, text, cmd, color=BORDER2, fg=TEXT, big=False, small=False):
        sz = 11 if big else (8 if small else 9)
        fn = tkfont.Font(family="Segoe UI", size=sz, weight="bold")
        return tk.Button(parent, text=text, bg=color, fg=fg, activebackground=color,
                         font=fn, relief="flat", padx=14, pady=8 if big else 4,
                         cursor="hand2", command=cmd)

    def _build_table(self, parent, cols, widths, height=6):
        # Estilo único por nome para evitar conflito entre tabelas
        style_name = f"FT{id(parent)}.Treeview"
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(style_name,
                        background=CARD, foreground=TEXT2,
                        fieldbackground=CARD, rowheight=26,
                        font=("Segoe UI", 10))
        style.configure(f"{style_name}.Heading",
                        background=BORDER2, foreground=YELLOW,
                        font=("Segoe UI", 11, "bold"),
                        relief="flat", borderwidth=0)
        style.map(style_name,
                  background=[("selected", "#1e2a38")],
                  foreground=[("selected", ACCENT)])
        style.map(f"{style_name}.Heading",
                  background=[("active", BORDER2)])

        frm = tk.Frame(parent, bg=BG)
        frm.pack(fill="both", expand=True)

        vsb = tk.Scrollbar(frm, orient="vertical")
        vsb.pack(side="right", fill="y")

        tv = ttk.Treeview(frm, columns=cols, show="headings",
                          height=height, style=style_name,
                          yscrollcommand=vsb.set, selectmode="none")
        vsb.config(command=tv.yview)

        for c, w in zip(cols, widths):
            tv.heading(c, text=c, anchor="center")
            tv.column(c, width=w, minwidth=w, anchor="center", stretch=True)

        tv.pack(fill="both", expand=True)
        # Permite que a Treeview cresça junto com a janela
        frm.rowconfigure(0, weight=1)
        frm.columnconfigure(0, weight=1)

        tv.tag_configure("win",  foreground=GREEN)
        tv.tag_configure("loss", foreground=RED)
        tv.tag_configure("tie",  foreground=YELLOW)
        return tv

    # ══════════════════════════════════════════════════════════
    #  CLOCK
    # ══════════════════════════════════════════════════════════
    def _clock_tick(self):
        self.lbl_clock.config(text=datetime.now().strftime("%H:%M:%S"))
        self.after(1000, self._clock_tick)

    def _shimmer_tick(self):
        """Animação cintilante no nome do usuário no header."""
        try:
            cor = self._shimmer_colors[self._shimmer_idx % len(self._shimmer_colors)]
            self.lbl_saudacao_nome.config(fg=cor)
            self._shimmer_idx += 1
        except: pass
        self.after(400, self._shimmer_tick)

    def _lucro_live_tick(self):
        """Atualiza o campo Lucro Hoje da sidebar a cada segundo, mesmo fora do bot."""
        try:
            total = self.wins + self.loss
            wr    = round(self.wins / total * 100, 1) if total > 0 else 0.0
            cor   = GREEN if self.lucro >= 0 else RED
            self.lbl_qs_lucro.config(
                text=f"R$ {self.lucro:+,.2f}", fg=cor)
            self.lbl_qs_wr.config(
                text=f"{self.wins}W / {self.loss}L · {wr:.1f}%")
        except: pass
        self.after(1000, self._lucro_live_tick)

    # ══════════════════════════════════════════════════════════
    #  LOG
    # ══════════════════════════════════════════════════════════
    def _log(self, msg, tag="normal"):
        def _do():
            self.terminal.config(state="normal")
            ts = datetime.now().strftime("%H:%M:%S")
            self.terminal.insert("end", f"[{ts}] ", "sys")
            self.terminal.insert("end", f"{msg}\n", tag)
            self.terminal.see("end")
            self.terminal.config(state="disabled")
        self.after(0, _do)

    def _log_sys(self, msg):  self._log(msg, "sys")
    def _log_win(self, msg):  self._log(msg, "win")
    def _log_loss(self, msg): self._log(msg, "loss")
    def _log_warn(self, msg): self._log(msg, "warn")
    def _log_info(self, msg): self._log(msg, "info")

    def _bot_rodando(self) -> bool:
        return bool(self.bot_thread and self.bot_thread.is_alive())

    def _clear_log(self):
        if self._bot_rodando():
            messagebox.showwarning("Bot ativo", "Pare o bot antes de limpar o terminal.")
            return
        self.terminal.config(state="normal")
        self.terminal.delete("1.0", "end")
        self.terminal.config(state="disabled")
        self._log_sys("Terminal limpo.")

    def _clear_trades(self):
        if self._bot_rodando():
            messagebox.showwarning("Bot ativo", "Pare o bot antes de limpar os trades.")
            return
        for item in self.all_trades_table.get_children():
            self.all_trades_table.delete(item)
        for item in self.recent_table.get_children():
            self.recent_table.delete(item)
        self._log_sys("Histórico de trades limpo.")

    def _reset_stats(self):
        if self._bot_rodando():
            messagebox.showwarning("Bot ativo", "Pare o bot antes de resetar as estatísticas.")
            return
        if not messagebox.askyesno("Resetar", "Resetar wins, losses, lucro e trades?"):
            return
        self.wins  = 0
        self.loss  = 0
        self.lucro = 0.0
        self.trades.clear()
        if self.gerenciador: self.gerenciador.resetar()
        if self.filtro_ativos: self.filtro_ativos.resetar()
        # Limpar tabelas
        for item in self.all_trades_table.get_children():
            self.all_trades_table.delete(item)
        for item in self.recent_table.get_children():
            self.recent_table.delete(item)
        # Limpar terminal
        self.terminal.config(state="normal")
        self.terminal.delete("1.0", "end")
        self.terminal.config(state="disabled")
        # Zerar scorecards
        self.sc_wins.config(text="0")
        self.sc_loss.config(text="0")
        self.sc_wr.config(text="0%",  fg=ACCENT)
        self.sc_lucro.config(text="R$ 0,00", fg=TEXT)
        try:
            self.lbl_placar_w.config(text="0")
            self.lbl_placar_l.config(text="0")
            self.placar_bar.place(relwidth=0)
        except: pass
        self.lbl_qs_lucro.config(text="R$ 0,00", fg=GREEN)
        self.lbl_qs_wr.config(text="0W / 0L · 0%")
        # Zerar barras de progresso
        try:
            self.prog_meta_lbl._fill.place(relwidth=0)
            self.prog_stop_lbl._fill.place(relwidth=0)
        except: pass
        # Zerar sidebar filtro
        self._update_filtro_sidebar()
        self._log_sys("Estatísticas resetadas.")
        self._log_sys(f"Francis Union {VERSION} pronto.")

    # ══════════════════════════════════════════════════════════
    #  ATUALIZAR DASHBOARD
    # ══════════════════════════════════════════════════════════
    def _update_scores(self, meta=None, stop=None):
        total = self.wins + self.loss
        wr    = round(self.wins / total * 100, 1) if total > 0 else 0.0

        self.sc_wins.config(text=str(self.wins))
        self.sc_loss.config(text=str(self.loss))
        self.sc_wr.config(text=f"{wr:.1f}%",
                          fg=GREEN if wr >= 60 else YELLOW if wr >= 45 else RED)
        self.sc_lucro.config(text=f"R$ {self.lucro:+.2f}",
                             fg=GREEN if self.lucro >= 0 else RED)


        # Sidebar lucro
        self.lbl_qs_lucro.config(text=f"R$ {self.lucro:+,.2f}",
                                  fg=GREEN if self.lucro >= 0 else RED)
        self.lbl_qs_wr.config(text=f"{self.wins}W / {self.loss}L · {wr:.1f}%")

        # Progress bars
        if meta and stop:
            try:
                mf = max(0, min(self.lucro / meta, 1)) if meta > 0 else 0
                sf = max(0, min(abs(min(self.lucro, 0)) / stop, 1)) if stop > 0 else 0
                self.prog_meta_lbl._fill._track = self.prog_meta_lbl._track
                self.prog_meta_lbl.config(text=f"R$ {self.lucro:.2f} / R$ {meta:.2f}")
                self.prog_meta_lbl._fill.place(relwidth=mf)
                self.prog_stop_lbl.config(text=f"R$ {abs(min(self.lucro,0)):.2f} / R$ {stop:.2f}")
                self.prog_stop_lbl._fill.place(relwidth=sf)
            except:
                pass

        # Sidebar gestão
        if self.gerenciador:
            r = self.gerenciador.obter_relatorio()
            self.lbl_gest_modo.config(text=r["modo"])
            self.lbl_gest_prox.config(text=f"R$ {r['proxima_entrada']:.2f}")
            self.lbl_gest_nivel.config(text=f"{r['nivel_atual']} / {self.gerenciador.max_niveis}")
            rec_txt = f"Sim (R${r['prejuizo_acumulado']:.2f})" if r["em_recuperacao"] else "Não"
            self.lbl_gest_rec.config(text=rec_txt, fg=YELLOW if r["em_recuperacao"] else GREEN)

    def _add_trade_to_table(self, row_data, result):
        tag = "win" if result == "WIN" else ("loss" if result == "LOSS" else "tie")
        # Recent table (dashboard) — max 10 linhas
        self.recent_table.insert("", 0, values=row_data[:7], tags=(tag,))
        if len(self.recent_table.get_children()) > 10:
            self.recent_table.delete(self.recent_table.get_children()[-1])
        # All trades table
        self.all_trades_table.insert("", 0, values=row_data, tags=(tag,))

    # ══════════════════════════════════════════════════════════
    #  SIGNAL UI
    # ══════════════════════════════════════════════════════════
    def _show_signal(self, ativo, direcao, score, detalhe, est_nome=""):
        def _do():
            self.sig_searching.pack_forget()
            self.sig_found.pack(fill="x")
            self.sig_asset_lbl.config(text=ativo)
            cor = GREEN if direcao == "call" else RED
            self.sig_dir_lbl.config(text=direcao.upper(), fg=cor)
            self.sig_score_lbl.config(text=f"score = {score}")
            self.sig_est_lbl.config(text=f"⚡ {est_nome}" if est_nome else "")
            self.sig_det_lbl.config(text=detalhe)
        self.after(0, _do)

    def _show_searching(self):
        def _do():
            self.sig_found.pack_forget()
            self.sig_searching.pack(fill="x")
        self.after(0, _do)

    def _update_filtro_sidebar(self):
        """Atualiza painel de ativos bloqueados na sidebar."""
        try:
            for w in self.filtro_inner.winfo_children():
                w.destroy()
            if not self.filtro_ativos:
                tk.Label(self.filtro_inner, text="Filtro desativado",
                         bg=CARD, fg=TEXT3, font=self.fn_small).pack(anchor="w")
                return
            rel = self.filtro_ativos.relatorio()
            bloqueados = [(a, w, l, wr, ls, cd) for a, w, l, wr, ls, bl, cd in rel if bl]
            if not bloqueados:
                tk.Label(self.filtro_inner, text="Nenhum bloqueado ✓",
                         bg=CARD, fg=GREEN2, font=self.fn_small).pack(anchor="w")
                return
            for ativo, w, l, wr, ls, cd in bloqueados[:6]:
                row = tk.Frame(self.filtro_inner, bg=CARD)
                row.pack(fill="x", pady=1)
                # Ícone + nome
                tk.Label(row, text="🚫", bg=CARD, fg=RED,
                         font=self.fn_small).pack(side="left", padx=(0,4))
                tk.Label(row, text=ativo, bg=CARD, fg=RED,
                         font=self.fn_small).pack(side="left")
                # Info compacta
                info = f"{w}W/{l}L  WR:{wr:.0f}%  cd:{cd}"
                tk.Label(row, text=info, bg=CARD, fg=TEXT3,
                         font=self.fn_small).pack(side="right")
            # Totais
            total_bl = len(bloqueados)
            total_ok = len([r for r in rel if not r[5]])
            tk.Label(self.filtro_inner,
                     text=f"{total_bl} bloqueado(s) · {total_ok} disponível(is)",
                     bg=CARD, fg=YELLOW, font=self.fn_small).pack(anchor="w", pady=(4,0))
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════
    #  CONFIG — SALVAR / CARREGAR / RESETAR
    # ══════════════════════════════════════════════════════════
    def _get_combo_value(self, cb):
        """Retorna o valor real (não o label) de um campo _field_select."""
        try:
            label = cb._var.get()
            for lbl, val in cb._options:
                if lbl == label:
                    return val
            return label
        except:
            return cb.get()

    def _save_config(self):
        APP_DIR.mkdir(parents=True, exist_ok=True)
        data = {
            "email":        self.cfg_email.get(),
            "senha":        self.cfg_senha.get(),
            "conta":        self._get_combo_value(self.cfg_conta),
            "tf":           self._get_combo_value(self.cfg_tf),
            "estrategia":   self.cfg_estrategia.get(),
            "tg_token":     self.cfg_tg_token.get(),
            "tg_chatid":    self.cfg_tg_chatid.get(),
            "telegram_on":  self.cfg_telegram_on.get(),
            "estrategias_selecionadas": list(self.cfg_estrategias_selecionadas),
            "modo_consenso": self.cfg_modo_consenso.get(),
            "entrada":      self.cfg_entrada.get(),
            "meta":         self.cfg_meta.get(),
            "stop":         self.cfg_stop.get(),
            "delay":        self.cfg_delay.get(),
            "gestao_modo":  self.cfg_gestao_modo.get(),  # MARTINGALE ou SOROS_REC
            "fator_mg":     self.cfg_fator_mg.get(),
            "max_mg":       self.cfg_max_mg.get(),
            "soros_niveis": self.cfg_soros_niveis.get(),
            "rec_payout":   self.cfg_rec_payout.get(),
            "rec_niveis":   self.cfg_rec_niveis.get(),
            "filtro_hora":  self.cfg_filtro_hora.get(),
            "auto_ativo":   self.cfg_auto_ativo.get(),
            "ia_estrategia": self.cfg_ia_estrategia.get(),
            "ativo_fixo":   self.cfg_ativo_fixo.get(),
            "filtro_ativo_on":  self.cfg_filtro_ativo_on.get(),
            "max_loss_seq":     self.cfg_max_loss_seq.get(),
            "min_winrate":      self.cfg_min_winrate.get(),
            "min_ops_wr":       self.cfg_min_ops_wr.get(),
            "cooldown_ops":     self.cfg_cooldown_ops.get(),
        }
        try:
            with open(CFG_FILE, "w") as f: json.dump(data, f, indent=2)
            self._log_sys("Configurações salvas.")
        except Exception as e:
            self._log_warn(f"Erro ao salvar config: {e}")

    def _load_config(self):
        try:
            if not CFG_FILE.exists(): return
            with open(CFG_FILE) as f: d = json.load(f)
            def _set(w, val):
                try: w.delete(0,"end"); w.insert(0, val)
                except: pass
            _set(self.cfg_email,    d.get("email",""))
            _set(self.cfg_senha,    d.get("senha",""))
            _set(self.cfg_entrada,  d.get("entrada","5"))
            _set(self.cfg_meta,     d.get("meta","30"))
            _set(self.cfg_stop,     d.get("stop","20"))
            try: self.cfg_delay.set(str(d.get("delay","5 — Normal")))
            except: pass
            _set(self.cfg_fator_mg, d.get("fator_mg","2.0"))
            _set(self.cfg_max_mg,   d.get("max_mg","3"))
            _set(self.cfg_soros_niveis, d.get("soros_niveis","3"))
            _set(self.cfg_rec_payout,   d.get("rec_payout","80"))
            _set(self.cfg_rec_niveis,   d.get("rec_niveis","3"))
            _set(self.cfg_ativo_fixo,   d.get("ativo_fixo","EURUSD-OTC"))
            _set(self.cfg_max_loss_seq, d.get("max_loss_seq","3"))
            _set(self.cfg_min_winrate,  d.get("min_winrate","40"))
            _set(self.cfg_min_ops_wr,   d.get("min_ops_wr","5"))
            _set(self.cfg_cooldown_ops, d.get("cooldown_ops","10"))
            try: self.cfg_estrategia.set(d.get("estrategia", 3))
            except: pass
            try:
                gm = d.get("gestao_modo","MARTINGALE")
                # Compatibilidade com versão anterior que salvava SOROS ou RECUPERACAO
                if gm in ("SOROS","RECUPERACAO"): gm = "SOROS_REC"
                self.cfg_gestao_modo.set(gm)
                self._on_gestao_mode(gm)
            except: pass
            try: self.cfg_filtro_hora.set(d.get("filtro_hora", True))
            except: pass
            try: self.cfg_auto_ativo.set(d.get("auto_ativo", True))
            except: pass
            try: self.cfg_ia_estrategia.set(d.get("ia_estrategia", False))
            except: pass
            try:
                tgt = d.get("tg_token","");  self.cfg_tg_token.delete(0,"end"); self.cfg_tg_token.insert(0,tgt)
            except: pass
            try:
                tgc = d.get("tg_chatid",""); self.cfg_tg_chatid.delete(0,"end"); self.cfg_tg_chatid.insert(0,tgc)
            except: pass
            try: self.cfg_telegram_on.set(d.get("telegram_on", False))
            except: pass
            try: self.cfg_filtro_ativo_on.set(d.get("filtro_ativo_on", True))
            except: pass
            # Sincronizar estrategia cards (multi-seleção)
            n = self.cfg_estrategia.get()
            # Restaurar seleção salva
            ests_saved = d.get("estrategias_selecionadas", [n])
            try:
                self.cfg_estrategias_selecionadas = set(ests_saved)
            except:
                self.cfg_estrategias_selecionadas = {n}
            for cv in self._strategy_cards:
                cv._active = (cv._n in self.cfg_estrategias_selecionadas)
                cv.after(100, cv._draw)
            self.after(200, self._atualizar_modo_label)
            # Sincronizar gestão cards
            self._on_gestao_mode(d.get("gestao_modo","MARTINGALE"))
        except Exception as e:
            self._log_warn(f"Erro ao carregar config: {e}")

    def _reset_config(self):
        defaults = {"email":"","senha":"","entrada":"5","meta":"30","stop":"20",
                    "fator_mg":"2.0","max_mg":"3","soros_niveis":"3",
                    "rec_payout":"80","rec_niveis":"3","ativo_fixo":"EURUSD-OTC"}
        for attr, val in defaults.items():
            try:
                w = getattr(self, f"cfg_{attr}")
                w.delete(0,"end"); w.insert(0, val)
            except: pass
        self.cfg_estrategia.set(3)
        self._on_gestao_mode("MARTINGALE")
        self._log_sys("Configurações restauradas.")

    def _save_and_start(self):
        self._save_config()
        self._switch_tab("tab_dashboard")
        self.start_bot()

    # ══════════════════════════════════════════════════════════
    #  BOT — START / STOP / UI STATE
    # ══════════════════════════════════════════════════════════
    def start_bot(self):
        if self.bot_thread and self.bot_thread.is_alive():
            self._log_warn("Bot já está rodando!"); return

        # Validar e ler config
        try:
            entrada_val = float(self.cfg_entrada.get().replace(",","."))
            meta_val    = float(self.cfg_meta.get().replace(",","."))
            stop_val    = float(self.cfg_stop.get().replace(",","."))
            # Extrai só os dígitos do campo delay (suporta "10 — Conservador", "10s", "10", etc.)
            import re as _re
            _delay_raw = self.cfg_delay.get().strip()
            _delay_match = _re.match(r"[\d]+", _delay_raw)
            delay_val = max(1, int(_delay_match.group())) if _delay_match else 5
        except:
            messagebox.showerror("Erro", "Valores de entrada/meta/stop inválidos."); return

        modo_cfg = self.cfg_gestao_modo.get()
        try:
            if modo_cfg == "MARTINGALE":
                niveis = int(self.cfg_max_mg.get())
                fator  = float(self.cfg_fator_mg.get().replace(",","."))
                payout = 80.0
                modo_ger = "MARTINGALE"
            else:  # SOROS_REC — usa RECUPERACAO como modo base com Soros embutido
                niveis = int(self.cfg_rec_niveis.get())
                fator  = 1.0
                payout = float(self.cfg_rec_payout.get().replace(",","."))
                modo_ger = "RECUPERACAO"  # recuperação já integra soros no win
        except:
            messagebox.showerror("Erro", "Parâmetros de gestão inválidos."); return

        # Soros separado para reinvestir wins antes de ir para recuperação
        self._soros_niveis_cfg = int(self.cfg_soros_niveis.get()) if modo_cfg == "SOROS_REC" else 0
        self.gerenciador = GerenciadorRisco(
            modo=modo_ger, entrada_fixa=entrada_val,
            max_niveis=niveis, multiplicador=fator, payout=payout
        )

        conta        = self._get_combo_value(self.cfg_conta)
        tf_label     = self._get_combo_value(self.cfg_tf)
        tf_seconds   = {"M1":60,"M5":300,"M15":900}.get(tf_label, 60)
        tf_duracao   = {"M1":1, "M5":5,  "M15":15}.get(tf_label, 1)
        # Fonte única de verdade: sempre pegar da lista de selecionados
        try:
            est_num = min(self.cfg_estrategias_selecionadas) if self.cfg_estrategias_selecionadas else self.cfg_estrategia.get()
        except:
            est_num = self.cfg_estrategia.get()
        ia_estrategia = self.cfg_ia_estrategia.get()
        filtro_hora  = self.cfg_filtro_hora.get()

        # Ativo: prioridade Listbox > cfg_auto_ativo
        auto_ativo  = True
        ativo_fixo  = ""
        try:
            sel = self.cfg_ativos_listbox.curselection()
            if sel:
                ativo_sel = self.cfg_ativos_listbox.get(sel[0])
                if "IA Escolhe" in ativo_sel:
                    auto_ativo = True
                    ativo_fixo = ""
                else:
                    auto_ativo = False
                    ativo_fixo = ativo_sel.strip().upper()
            else:
                auto_ativo = self.cfg_auto_ativo.get()
                ativo_fixo = self.cfg_ativo_fixo.get().upper()
        except:
            auto_ativo = self.cfg_auto_ativo.get()
            ativo_fixo = self.cfg_ativo_fixo.get().upper()

        # Coletar estratégias selecionadas (multi-seleção) e modo consenso
        try:
            ests_sel = list(self.cfg_estrategias_selecionadas)  # set -> list
        except:
            ests_sel = [est_num]
        try:
            modo_cons = self.cfg_modo_consenso.get()
        except:
            modo_cons = "IA_PONDERA"

        params = dict(
            email=self.cfg_email.get(), senha=self.cfg_senha.get(),
            conta=conta, tf_seconds=tf_seconds, tf_duracao=tf_duracao,
            est_num=est_num, meta=meta_val, stop=stop_val,
            delay=delay_val,
            auto_ativo=auto_ativo, ativo_fixo=ativo_fixo,
            filtro_hora=filtro_hora,
            ia_estrategia=ia_estrategia,
            estrategias_selecionadas=ests_sel,
            modo_consenso=modo_cons,
            memoria_on=self.cfg_memoria_on.get(),
        )

        self.bot_stop.clear()
        self.wins = self.loss = 0
        self.lucro = 0.0
        self.trades.clear()
        self.gerenciador.resetar()
        self.ia_est_historico = {}

        # Criar filtro de ativos ruins
        filtro_on = self.cfg_filtro_ativo_on.get()
        try:
            mls  = int(self.cfg_max_loss_seq.get())
            mwr  = float(self.cfg_min_winrate.get().replace(",","."))
            mops = int(self.cfg_min_ops_wr.get())
            cool = int(self.cfg_cooldown_ops.get())
        except:
            mls, mwr, mops, cool = 3, 40.0, 5, 10
        self.filtro_ativos = FiltroAtivos(
            max_loss_seq=mls, min_winrate=mwr,
            min_ops_wr=mops, cooldown_ops=cool
        ) if filtro_on else None

        self._set_bot_ui(True)
        self.bot_thread = threading.Thread(target=self._run_bot, args=(params,), daemon=True)
        self.bot_thread.start()

    def stop_bot(self):
        self.bot_stop.set()
        self._log_warn("Parando bot...")
        self.after(500, self._tg_resumo_diario)  # envia resumo ao parar

    def _set_bot_ui(self, running: bool):
        def _do():
            if running:
                self.btn_start_main.config(state="disabled")
                self.btn_stop_main.config(state="normal")
                self.btn_reset_main.config(state="disabled")
                self.btn_start_side._enabled = False
                self.btn_stop_side._enabled  = True
                self.btn_start_side._text.config(fg=TEXT3)
                self.btn_stop_side._text.config(fg=TEXT2)
                self.status_dot.set_state("running")
                self.lbl_status.config(text="Rodando", fg=YELLOW)
                self.lbl_bot_state.config(text="Bot rodando")
                self.lbl_bot_sub.config(text="Analisando mercado...")
                self.bot_dot.set_state("running")
            else:
                self.btn_start_main.config(state="normal")
                self.btn_stop_main.config(state="disabled")
                self.btn_reset_main.config(state="normal")
                self.btn_start_side._enabled = True
                self.btn_stop_side._enabled  = False
                self.btn_start_side._text.config(fg=TEXT2)
                self.btn_stop_side._text.config(fg=TEXT3)
                self.status_dot.set_state("online")
                self.lbl_status.config(text="Online",  fg=GREEN)
                self.lbl_bot_state.config(text="Bot parado")
                self.lbl_bot_sub.config(text="Configure e inicie para começar")
                self.bot_dot.set_state("online")
                self._show_searching()
        self.after(0, _do)

    # ══════════════════════════════════════════════════════════
    #  BOT LOOP PRINCIPAL
    # ══════════════════════════════════════════════════════════
    def _run_bot(self, params):
        email        = params["email"]
        senha        = params["senha"]
        conta        = params["conta"]
        tf_seconds   = params["tf_seconds"]
        tf_duracao   = params["tf_duracao"]
        est_num_raw           = params["est_num"]
        meta                  = params["meta"]
        stop                  = params["stop"]
        auto_ativo            = params["auto_ativo"]
        ativo_fixo            = params["ativo_fixo"]
        filtro_hora           = params["filtro_hora"]
        delay                 = params.get("delay", 3)
        ia_estrategia         = params.get("ia_estrategia", False)
        estrategias_sel       = params.get("estrategias_selecionadas", [est_num_raw])
        modo_consenso         = params.get("modo_consenso", "IA_PONDERA")
        modo_combo            = len(estrategias_sel) > 1  # True = modo combinação

        # CORREÇÃO: no modo fixo, est_num SEMPRE vem de ests_sel[0]
        # para garantir que o número selecionado no card seja respeitado
        est_num  = estrategias_sel[0] if (not modo_combo and estrategias_sel) else est_num_raw
        est_nome = ESTRATEGIAS.get(est_num, (str(est_num),"",""))[0]
        if modo_combo:
            nomes_combo = "+".join(ESTRATEGIAS.get(n,("?","",""))[0] for n in estrategias_sel)
            self._log_sys(f"🔀 MODO COMBINAÇÃO: [{nomes_combo}] | consenso={modo_consenso}")
        elif ia_estrategia:
            self._log_sys(f"🤖 MODO IA: varredura de todas as estratégias")
        else:
            self._log_sys(f"📌 MODO FIXO: {est_nome}")

        import random

        self._log_info(f"Conectando como {email}...")

        if not IQ_DISPONIVEL:
            self._log_loss("ERRO: iqoptionapi não instalada.")
            self.after(0, lambda: self._set_bot_ui(False)); return

        # ── CONEXÃO ──────────────────────────────────────────
        try:
            iq = IQ_Option(email, senha)
            ok, reason = iq.connect()
            if not ok:
                self._log_loss(f"Falha na conexão: {reason}")
                self.after(0, lambda: self._set_bot_ui(False)); return
            iq.change_balance(conta)
            saldo = iq.get_balance()
            self._log_win(f"Conectado! Conta: {conta} | Saldo: R$ {saldo:.2f}")
            self.after(0, lambda s=saldo: self.lbl_header_saldo.config(text=f"R$ {s:.2f}"))
            self.after(0, lambda: self.status_dot.set_state("online"))
            self.after(0, lambda: self.lbl_status.config(text="Online", fg=GREEN))
            # Preencher centro do header: tipo de conta + saudação com nome
            try:
                profile      = iq.get_profile_ansyc()
                # Nome completo do perfil, ou fallback para parte do email
                nome_perfil  = ""
                try:
                    nome_perfil = profile.get("name", "") or profile.get("nick_name", "")
                except: pass
                if not nome_perfil:
                    nome_perfil = email.split("@")[0].upper()
                else:
                    nome_perfil = nome_perfil.upper()
                nome_perfil = nome_perfil
                tipo_conta_label = "● CONTA REAL" if conta == "REAL" else "● CONTA DEMO"
                tipo_cor = GREEN if conta == "REAL" else YELLOW
                self.after(0, lambda t=tipo_conta_label, c=tipo_cor: (
                    self.lbl_tipo_conta.config(text=t, fg=c)
                ))
                self.after(0, lambda n=nome_perfil: (
                    self.lbl_saudacao_nome.config(text=n),
                    setattr(self, '_nome_usuario', n)
                ))
            except:
                # Fallback sem profile
                nome_fallback   = email.split("@")[0].upper()[:20]
                tipo_fallback   = "● CONTA REAL" if conta == "REAL" else "● CONTA DEMO"
                tipo_cor_fb     = GREEN if conta == "REAL" else YELLOW
                self.after(0, lambda t=tipo_fallback, c=tipo_cor_fb: (
                    self.lbl_tipo_conta.config(text=t, fg=c)
                ))
                self.after(0, lambda n=nome_fallback: (
                    self.lbl_saudacao_nome.config(text=n)
                ))
        except Exception as e:
            self._log_loss(f"Erro conexão: {e}")
            self.after(0, lambda: self._set_bot_ui(False)); return

        self.iq = iq

        # ── DESCOBRIR ATIVOS ─────────────────────────────────
        self._log_info("Descobrindo ativos...")
        ativos_info = descobrir_ativos(iq)
        self.ativos_funcionais = [a for a, ok in ativos_info if ok]
        if not self.ativos_funcionais:
            self.ativos_funcionais = ATIVOS_TESTE[:8]
        self._log_sys(f"{len(self.ativos_funcionais)} ativos disponíveis.")

        est_nome_full = ESTRATEGIAS[est_num][0] if est_num in ESTRATEGIAS else str(est_num)
        estrategia_log = "🤖 IA Escolhe" if ia_estrategia else est_nome_full
        self._log_info(f"Bot iniciado | Estratégia: {estrategia_log} | "
                       f"TF: {tf_seconds}s | Gestão: {self.gerenciador.modo}")

        # ── LOOP PRINCIPAL ───────────────────────────────────
        while not self.bot_stop.is_set():
            try:
                # Stop / Meta
                if self.lucro <= -stop:
                    self._log_loss(f"⛔ STOP LOSS atingido: R$ {self.lucro:.2f}")
                    self.after(0, lambda: self._tg_send(
                        f"⛔ <b>STOP LOSS ATINGIDO!</b>\n"
                        f"━━━━━━━━━━━━━━\n"
                        f"📉 Prejuízo: R$ {self.lucro:.2f}\n"
                        f"✅ Wins: {self.wins}  ❌ Losses: {self.loss}\n"
                        f"🛑 Bot encerrado para proteger a banca."))
                    break
                if self.lucro >= meta:
                    self._log_win(f"🏆 META atingida: R$ {self.lucro:.2f}")
                    self.after(0, self._show_meta_popup)
                    self.after(0, lambda: self._tg_send(
                        f"🏆 <b>META DIÁRIA ATINGIDA!</b>\n"
                        f"━━━━━━━━━━━━━━\n"
                        f"💰 Lucro: R$ {self.lucro:+.2f}\n"
                        f"✅ Wins: {self.wins}  ❌ Losses: {self.loss}\n"
                        f"🎯 Win Rate: {self.wins/(self.wins+self.loss)*100:.0f}% \n"
                        f"🛑 Bot encerrado automaticamente."))
                    break

                # Filtro horário
                if filtro_hora:
                    ok_h, bloco = horario_ok()
                    if not ok_h:
                        self._log_sys(f"Horário ruim ({bloco}). Aguardando...")
                        for _ in range(30):
                            if self.bot_stop.is_set(): break
                            time.sleep(2)
                        continue

                # Escolher ativo
                if not auto_ativo and ativo_fixo:
                    ativo = ativo_fixo
                else:
                    # Filtrar ativos bloqueados
                    if self.filtro_ativos:
                        disponiveis = [a for a in self.ativos_funcionais
                                       if not self.filtro_ativos.esta_bloqueado(a)]
                        if not disponiveis:
                            self._log_warn("Todos os ativos estão bloqueados. Aguardando cooldown...")
                            time.sleep(15); continue
                        ativo = random.choice(disponiveis)
                    else:
                        ativo = random.choice(self.ativos_funcionais)

                # Candles
                candles = get_candles(iq, ativo, tf_seconds, 100)
                if not candles or len(candles) < 5:
                    self._log_warn(f"Sem candles para {ativo}.")
                    time.sleep(15); continue

                # ── 🧠 VERIFICAR MEMÓRIA DE PADRÕES ─────────────
                usar_replay = False
                replay_dir = replay_score = replay_det = replay_origem = None
                try:
                    mem_on = params.get("memoria_on", True)
                    if mem_on:
                        replay_dir, replay_score, replay_det, replay_origem =                             self.memoria_padroes.buscar_similar(ativo, candles, self.ativos_funcionais)
                        if replay_dir and replay_score >= 80:
                            usar_replay = True
                            self._log_win(f"🧠 PADRÃO VENCEDOR DETECTADO! {replay_det}")
                except Exception as _me2:
                    self._log_sys(f"Memória busca: {_me2}")

                # Analisar
                self._show_searching()
                if modo_combo:
                    # MODO COMBINAÇÃO: cruzamento das estratégias selecionadas
                    ns_usados, direcao, score, detalhe = ia_escolher_estrategia(
                        candles, ativo, self.ia_est_historico,
                        estrategias_fixas=estrategias_sel,
                        modo_consenso=modo_consenso)
                    est_num_usado = ns_usados[0] if isinstance(ns_usados, list) and ns_usados else est_num
                    nomes_usados  = ("+".join(ESTRATEGIAS.get(n,("?",))[0] for n in ns_usados)
                                     if isinstance(ns_usados, list) and ns_usados else "COMBO")
                    est_nome_full = f"🔀 {nomes_usados}"
                elif ia_estrategia:
                    # MODO IA CLÁSSICA: varredura de todas
                    est_num_usado, direcao, score, detalhe = ia_escolher_estrategia(
                        candles, ativo, self.ia_est_historico)
                    est_nome_full = ESTRATEGIAS.get(est_num_usado, (str(est_num_usado),"",""))[0] if est_num_usado else "IA"
                else:
                    # MODO FIXO: única estratégia
                    direcao, score, detalhe = analisar_estrategia(est_num, candles, ativo)
                    est_num_usado = est_num
                    est_nome_full = est_nome

                # Replay sobrescreve sinal fraco OU sinal ausente
                if usar_replay and (not direcao or replay_score > score):
                    direcao       = replay_dir
                    score         = replay_score
                    detalhe       = replay_det
                    est_nome_full = f"🧠 Replay({replay_origem})"
                    est_num_usado = est_num_usado if direcao else est_num

                if not direcao:
                    self._log_sys(f"Sem sinal em {ativo}: {detalhe}")
                    time.sleep(tf_seconds * 0.7); continue

                # Mostrar sinal
                self._show_signal(ativo, direcao, score, detalhe, est_nome_full)
                valor = self.gerenciador.obter_valor_entrada()
                self._log_warn(f"SINAL: {ativo} {direcao.upper()} | {est_nome_full} | score={score} | R${valor:.2f}")
                # 📲 Notificar sinal no Telegram
                self.after(0, lambda a=ativo, d=direcao, sc=score, e=est_nome_full, v=valor:
                           self._tg_sinal(a, d, sc, e, v))

                # ── Delay de entrada: após sinal, antes de comprar ──
                # Igual ao modelo FrancisX: aguarda estabilização antes de abrir a ordem
                self._log_sys(f"⏳ Aguardando {delay}s para confirmar entrada...")
                for _i in range(delay):
                    if self.bot_stop.is_set(): break
                    time.sleep(1)
                if self.bot_stop.is_set(): break

                # Comprar — entra imediatamente após o sinal na vela atual
                saldo_antes = iq.get_balance()
                ok, order_id, ativo_usado = executar_compra(iq, valor, ativo, direcao, tf_duracao)
                if not ok:
                    self._log_loss(f"Falha ao abrir ordem em {ativo}.")
                    time.sleep(5); continue
                self._log_info(f"Ordem #{order_id} | {ativo_usado} {direcao.upper()} R${valor:.2f}")

                # Aguardar resultado
                profit    = verificar_resultado(iq, order_id, valor, saldo_antes, tf_seconds)
                resultado = "WIN" if profit > 0 else ("EMPATE" if profit == 0 else "LOSS")

                self.lucro += profit
                self.gerenciador.registrar_resultado(profit)
                rel = self.gerenciador.obter_relatorio()

                if profit > 0:
                    self.wins += 1
                    self._log_win(f"WIN +R${profit:.2f} | Lucro total: R${self.lucro:+.2f}")
                elif profit < 0:
                    self.loss += 1
                    self._log_loss(f"LOSS R${profit:.2f} | Lucro total: R${self.lucro:+.2f}")
                    # Notificar gestão
                    if rel["nivel_atual"] > 1 or rel["em_recuperacao"]:
                        label = {"MARTINGALE":"MG","SOROS":"Soros","RECUPERACAO":"Rec"}.get(rel["modo"],"")
                        self._log_warn(
                            f"{label} nível {rel['nivel_atual']}: próxima R${rel['proxima_entrada']:.2f}")
                else:
                    self._log_sys(f"EMPATE R${profit:.2f}")
                # 📲 Notificar resultado no Telegram
                self.after(0, lambda a=ativo_usado, d=direcao, res=resultado,
                                      p=profit, lt=self.lucro, w=self.wins, l=self.loss:
                           self._tg_resultado(a, d, res, p, lt, w, l))

                # 🧠 Registrar na memória de padrões (aprende com WIN e LOSS)
                try:
                    self.memoria_padroes.registrar(
                        ativo_usado, candles,
                        direcao, est_nome_full, score, resultado)
                    stats_mem = self.memoria_padroes.estatisticas()
                    if profit > 0:
                        self._log_sys(
                            f"🧠 Padrão salvo | "
                            f"memória: {stats_mem['padroes']} padrões em "
                            f"{stats_mem['ativos']} ativos | "
                            f"WR geral={stats_mem['wr_geral']:.0%}")
                except Exception as _me:
                    self._log_sys(f"Memória: {_me}")

                # Registrar no filtro de ativos
                if self.filtro_ativos:
                    motivo_bloqueio = self.filtro_ativos.registrar(ativo_usado, resultado)
                    if motivo_bloqueio:
                        self._log_warn(f"🚫 {ativo_usado} BLOQUEADO ({motivo_bloqueio}) — cooldown {self.filtro_ativos.cooldown_ops} ops")
                    self.after(0, self._update_filtro_sidebar)

                # Registrar histórico da estratégia usada (para IA aprender)
                if (ia_estrategia or modo_combo) and est_num_usado:
                    # No modo combo, registra para todas as estratégias que participaram
                    ns_para_hist = (estrategias_sel if modo_combo
                                    else ([est_num_usado] if not isinstance(est_num_usado, list)
                                          else est_num_usado))
                    for _hn in ns_para_hist:
                        hist = self.ia_est_historico.setdefault(_hn, [])
                        hist.append(profit)
                        if len(hist) > 20:
                            hist.pop(0)

                # Atualizar UI
                hora_str = datetime.now().strftime("%H:%M:%S")
                try:
                    saldo_atual = iq.get_balance()
                    self.after(0, lambda s=saldo_atual: self.lbl_header_saldo.config(text=f"R$ {s:.2f}"))
                except:
                    saldo_atual = 0.0

                row = (hora_str, ativo_usado, direcao.upper(), f"R${valor:.2f}",
                       resultado, f"R${profit:+.2f}", est_nome_full, score, f"R${saldo_atual:.2f}")
                self.after(0, lambda r=row, res=resultado: self._add_trade_to_table(r, res))
                self.after(0, lambda mv=meta, sv=stop: self._update_scores(mv, sv))
                log_trade_file(ativo_usado, direcao, valor, resultado, profit, score, saldo_atual, est_nome_full)

                # Pausa fixa pós-resultado antes do próximo ciclo (igual ao modelo FrancisX)
                time.sleep(3)

            except Exception as e:
                self._log_loss(f"Erro no loop: {e}")
                time.sleep(5)

        # ── FIM ──────────────────────────────────────────────
        self._log_sys("Bot finalizado.")
        self.after(0, lambda: self._set_bot_ui(False))
        self.after(0, lambda: self.status_dot.set_state("online"))
        self.after(0, lambda: self.lbl_status.config(text="Online", fg=GREEN))
        self._show_searching()

    # ══════════════════════════════════════════════════════════
    #  POPUP META BATIDA
    # ══════════════════════════════════════════════════════════
    def _show_meta_popup(self):
        """Popup comemorativo quando a meta diária é atingida."""
        nome = getattr(self, '_nome_usuario', 'TRADER')

        dlg = tk.Toplevel(self)
        dlg.title("META BATIDA!")
        dlg.configure(bg="#000000")
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()
        dlg.lift()
        dlg.focus_force()

        # Centralizar
        dlg.update_idletasks()
        w, h = 560, 340
        x = self.winfo_x() + (self.winfo_width()  - w) // 2
        y = self.winfo_y() + (self.winfo_height() - h) // 2
        dlg.geometry(f"{w}x{h}+{x}+{y}")

        # Borda verde brilhante
        tk.Frame(dlg, bg=GREEN, height=4).pack(fill="x", side="top")
        tk.Frame(dlg, bg=GREEN, height=4).pack(fill="x", side="bottom")

        body = tk.Frame(dlg, bg="#000000")
        body.pack(fill="both", expand=True, padx=6, pady=6)

        fn_trophy = tkfont.Font(family="Segoe UI",    size=28)
        fn_title  = tkfont.Font(family="Courier New", size=18, weight="bold")
        fn_name   = tkfont.Font(family="Segoe UI",    size=13, weight="bold")
        fn_msg    = tkfont.Font(family="Segoe UI",    size=10, weight="bold")
        fn_btn    = tkfont.Font(family="Segoe UI",    size=11, weight="bold")

        # Troféu separado do título para controlar tamanho individualmente
        tk.Label(body, text="🏆",
                 bg="#000000", fg=GREEN, font=fn_trophy).pack(pady=(20, 0))

        tk.Label(body, text="META  BATIDA!!!",
                 bg="#000000", fg=GREEN, font=fn_title).pack(pady=(2, 6))

        # Nome truncado para não transbordar
        nome_exib = nome[:28] + "..." if len(nome) > 28 else nome
        tk.Label(body, text=nome_exib,
                 bg="#000000", fg=GREEN, font=fn_name).pack(pady=(0, 6))

        tk.Label(body, text="PARABÉNS, FIZEMOS UM BOM TRABALHO!!!",
                 bg="#000000", fg=GREEN, font=fn_msg).pack(pady=(0, 20))

        btn = tk.Button(body, text="OK", bg=GREEN, fg="#000000",
                        font=fn_btn, relief="flat", width=14, pady=8,
                        cursor="hand2", command=dlg.destroy)
        btn.pack()

        # Piscar borda para chamar atenção
        self._meta_blink(dlg, True)
        dlg.bind("<Return>", lambda e: dlg.destroy())
        dlg.bind("<Escape>", lambda e: None)  # bloqueia Escape

    def _meta_blink(self, dlg, state):
        """Pisca a borda do popup de meta."""
        try:
            cor = GREEN if state else "#003300"
            for w in dlg.winfo_children():
                if isinstance(w, tk.Frame) and w.cget("height") == 4:
                    w.config(bg=cor)
            dlg.after(500, lambda: self._meta_blink(dlg, not state))
        except: pass

    # ══════════════════════════════════════════════════════════
    #  FECHAR
    # ══════════════════════════════════════════════════════════
    def _on_close(self):
        self._save_config()
        self.bot_stop.set()
        self.destroy()


# ══════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except:
        pass
    app = FrancisApp()
    app.mainloop()
