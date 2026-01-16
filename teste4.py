from iqoptionapi.stable_api import IQ_Option
import pandas_ta as ta
import numpy as np
import time

# Credenciais
email = "seu_email"
password = "sua_senha"

# Conectar à IQ Option
Iq = IQ_Option(email, password)
Iq.connect()

# Verificar se a conexão foi bem-sucedida
if not Iq.check_connect():
    print("Erro ao conectar à IQ Option")
    exit()
else:
    print("Conectado com sucesso!")

# Configurações
goal = "EURUSD"  # Par que queremos obter informações
size = 10  # Tamanho do candle (em minutos)
maxdict = 20  # Número máximo de velas a serem armazenadas
timeperiod = 10  # Período para o cálculo do RSI

# Iniciar o stream de velas
print("Iniciando o stream de velas...")
Iq.start_candles_stream(goal, size, maxdict)

try:
    while True:
        # Obter as velas em tempo real
        candles = Iq.get_realtime_candles(goal, size)

        # Preparar os dados para o cálculo do RSI
        close_prices = np.array([candles[timestamp]["close"] for timestamp in candles])

        # Calcular o RSI usando pandas_ta
        rsi_value = ta.rsi(close_prices, length=timeperiod)[-1]
        print(f"RSI: {rsi_value}")

        # Aguardar 5 segundos antes da próxima iteração
        time.sleep(5)

except KeyboardInterrupt:
    # Parar o stream de velas ao interromper o script
    print("Parando o stream de velas...")
    Iq.stop_candles_stream(goal, size)
    print("Stream de velas parado.")
