import os
import sys
import subprocess
import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont, ImageTk
import tkinter as tk
from tkinter import ttk
import random
import time

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

# FUNÇÃO resource_path DEVE SER DEFINIDA AQUI, ANTES DE QUALQUER CLASSE
def resource_path(relative_path):
    """ Get absolute path to resource, works for dev and for PyInstaller """
    try:
        # PyInstaller creates a temp folder and stores path in _MEIPASS
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    
    return os.path.join(base_path, relative_path)

class AppLauncher(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Painel de Programas - Pipeway")
        self.geometry("1000x700")
        self.current_letter = None
        
        # Configurar fundo branco
        self.configure(fg_color="white")
        
        # Frame principal
        self.main_frame = ctk.CTkFrame(self, fg_color="white")
        self.main_frame.pack(fill="both", expand=True, padx=20, pady=20)
        
        # Tabs
        self.tabs = ttk.Notebook(self.main_frame)
        self.tabs.pack(fill="both", expand=True)
        
        # Tab Aplicativos
        self.frame_apps = ctk.CTkFrame(self.tabs, fg_color="white")
        self.tabs.add(self.frame_apps, text="Aplicativos")
        
        # Tab Sobre
        self.frame_sobre = ctk.CTkFrame(self.tabs, fg_color="white")
        self.tabs.add(self.frame_sobre, text="Sobre")
        
        # Buscar aplicativos primeiro
        self.todos_apps = self.buscar_apps()
        
        # Configurar as abas
        self.setup_apps_tab()
        self.create_about_tab()
        
        # Mostrar tela inicial
        self.show_welcome_screen()

    def setup_apps_tab(self):
        """Configura a tab de aplicativos"""
        # Frame para conteúdo principal
        self.content_frame = ctk.CTkFrame(self.frame_apps, fg_color="white")
        self.content_frame.pack(fill="both", expand=True)
        
        # Frame para conteúdo da tela inicial (texto + logo)
        self.welcome_content_frame = ctk.CTkFrame(self.content_frame, fg_color="white")
        self.welcome_content_frame.pack(fill="both", expand=True)
        
        # Frame para os botões das letras (embaixo do conteúdo)
        self.letters_frame = ctk.CTkFrame(self.content_frame, fg_color="white", height=400)
        self.letters_frame.pack(fill="x", side="bottom", pady=(20, 0))
        self.letters_frame.pack_propagate(False)
        
        # Frame para os aplicativos (inicialmente escondido)
        self.apps_frame = ctk.CTkScrollableFrame(self.content_frame, fg_color="white")
        # Não empacotar inicialmente - será mostrado quando clicar em uma letra

    def show_welcome_screen(self):
        """Mostra tela inicial com texto e logo"""
        # Limpar conteúdo anterior
        for widget in self.welcome_content_frame.winfo_children():
            widget.destroy()
        
        # Verificar se há programas
        letras_com_programas = self.get_letras_com_programas()
        total_programas = len(self.todos_apps)
        
        # Container para centralizar o conteúdo
        container = ctk.CTkFrame(self.welcome_content_frame, fg_color="white")
        container.pack(expand=True, fill="both")
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(0, weight=1)
        
        content_frame = ctk.CTkFrame(container, fg_color="white")
        content_frame.grid(row=0, column=0, sticky="nsew")
        
        # Carregar imagem/logo
        try:
            image_filename = "Logo.png"
            image_path = resource_path(image_filename)  # USANDO A FUNÇÃO
            
            if os.path.exists(image_path):
                print(f"Carregando imagem personalizada de: {image_path}")
                custom_image = Image.open(image_path)
                custom_image = custom_image.resize((120, 120), Image.Resampling.LANCZOS)
                self.custom_photo = ImageTk.PhotoImage(custom_image)
                
                image_label = tk.Label(content_frame, image=self.custom_photo, bg="white")
                image_label.pack(pady=(30, 20))
            else:
                # Fallback para emoji
                icon_label = ctk.CTkLabel(
                    content_frame,
                    text="📁",
                    font=ctk.CTkFont(size=80),
                    text_color="#10b981"
                )
                icon_label.pack(pady=(50, 20))
        except Exception as e:
            print(f"Erro ao carregar imagem personalizada: {e}")
            # Fallback para emoji
            icon_label = ctk.CTkLabel(
                content_frame,
                text="📁",
                font=ctk.CTkFont(size=80),
                text_color="#10b981"
            )
            icon_label.pack(pady=(50, 20))
        
        welcome_label = ctk.CTkLabel(
            content_frame,
            text="Painel de Programas - Pipeway",
            font=ctk.CTkFont(size=28, weight="bold"),
            text_color="#10b981"
        )
        welcome_label.pack(pady=(0, 10))
        
        status_label = ctk.CTkLabel(
            content_frame,
            text=f"{total_programas} programa{'s' if total_programas > 1 else ''} disponível{'s' if total_programas > 1 else ''}",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color="#333333"
        )
        status_label.pack(pady=(0, 5))
        
        if letras_com_programas:
            letras_text = "Letras disponíveis: " + ", ".join(letras_com_programas)
            letras_label = ctk.CTkLabel(
                content_frame,
                text=letras_text,
                font=ctk.CTkFont(size=14),
                text_color="#666666"
            )
            letras_label.pack(pady=(0, 20))
        
        instruction_label = ctk.CTkLabel(
            content_frame,
            text="Selecione uma letra abaixo\npara ver os aplicativos disponíveis",
            font=ctk.CTkFont(size=18),
            text_color="#666666"
        )
        instruction_label.pack(pady=(0, 50))
        
        # Agora mostrar a grade de letras
        self.show_letters_grid()

    def show_letters_grid(self):
        """Mostra a grade de letras na parte inferior"""
        for widget in self.letters_frame.winfo_children():
            widget.destroy()
        
        # Obter letras com programas
        letras_com_programas = self.get_letras_com_programas()
        
        if not letras_com_programas:
            return
        
        # Título da grade
        title_frame = ctk.CTkFrame(self.letters_frame, fg_color="white")
        title_frame.pack(fill="x", pady=(0, 15))
        
        title_label = ctk.CTkLabel(
            title_frame,
            text="Selecione uma letra:",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color="#333333"
        )
        title_label.pack()
        
        # Container para a grade
        grid_container = ctk.CTkFrame(self.letters_frame, fg_color="white")
        grid_container.pack(expand=True, fill="both")
        
        # Calcular layout da grade
        num_letras = len(letras_com_programas)
        cols = 8  # Número de colunas fixo para caber melhor
        rows = (num_letras + cols - 1) // cols
        
        # Criar grade
        for i, letra in enumerate(letras_com_programas):
            # Calcular posição na grade
            row = i // cols
            col = i % cols
            
            if col == 0:
                # Nova linha
                row_frame = ctk.CTkFrame(grid_container, fg_color="white")
                row_frame.pack(pady=3)
            
            # Contar programas nesta letra
            qtd_programas = sum(1 for n, _ in self.todos_apps if n.upper().startswith(letra))
            
            # Criar botão da letra
            btn = LetterButton(
                row_frame,
                text=f"{letra}\n({qtd_programas})",
                width=100,
                height=100,
                command=lambda l=letra: self.show_apps_for_letter(l),
                corner_radius=15,
                font=ctk.CTkFont(size=20, weight="bold"),
                fg_color="#10b981",
                hover_color="#059669",
                text_color="white"
            )
            btn.pack(side="left", padx=3, pady=3)
            
            # Destacar letras com muitos programas
            if qtd_programas >= 5:
                btn.configure(
                    fg_color="#059669",
                    hover_color="#047857",
                    font=ctk.CTkFont(size=22, weight="bold")
                )
            elif qtd_programas >= 10:
                btn.configure(
                    fg_color="#047857",
                    hover_color="#065f46",
                    font=ctk.CTkFont(size=24, weight="bold")
                )

    def get_letras_com_programas(self):
        """Retorna as letras que possuem pelo menos um programa"""
        letras_com_programas = set()
        if hasattr(self, 'todos_apps'):
            for nome, _ in self.todos_apps:
                if nome and nome[0].isalpha():
                    letra = nome[0].upper()
                    letras_com_programas.add(letra)
        
        # Ordenar as letras
        return sorted(list(letras_com_programas))

    def show_apps_for_letter(self, letra):
        """Mostra os aplicativos para uma letra específica"""
        # Esconder conteúdo da tela inicial
        self.welcome_content_frame.pack_forget()
        self.letters_frame.pack_forget()
        
        # Mostrar frame dos apps
        self.apps_frame.pack(fill="both", expand=True)
        
        # Limpar frame anterior
        for widget in self.apps_frame.winfo_children():
            widget.destroy()
        
        # Filtrar apps por letra
        filtrados = [(n, p) for n, p in self.todos_apps if n.upper().startswith(letra)]
        
        # Header com botão voltar
        header_frame = ctk.CTkFrame(self.apps_frame, fg_color="white")
        header_frame.pack(fill="x", pady=(0, 20))
        
        btn_voltar = ctk.CTkButton(
            header_frame,
            text="← Voltar ao Início",
            command=self.return_to_welcome,
            width=120,
            height=40,
            corner_radius=20,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#4a5568",
            hover_color="#2d3748",
            text_color="white"
        )
        btn_voltar.pack(side="left", padx=(0, 20))
        
        title_label = ctk.CTkLabel(
            header_frame,
            text=f"Aplicativos com a letra '{letra}' ({len(filtrados)})",
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color="#10b981"
        )
        title_label.pack(side="left")
        
        if not filtrados:
            empty_frame = ctk.CTkFrame(self.apps_frame, fg_color="white")
            empty_frame.pack(expand=True, fill="both")
            
            empty_label = ctk.CTkLabel(
                empty_frame,
                text=f"📭\nNenhum aplicativo encontrado\ncom a letra '{letra}'",
                font=ctk.CTkFont(size=18),
                text_color="#666666"
            )
            empty_label.pack(expand=True)
            return
        
        # Grid para os apps
        apps_grid_frame = ctk.CTkFrame(self.apps_frame, fg_color="white")
        apps_grid_frame.pack(fill="both", expand=True)
        
        # Configurar grid (3 colunas)
        for i in range(3):
            apps_grid_frame.grid_columnconfigure(i, weight=1, uniform="col")
        
        row = 0
        col = 0
        for nome, caminho in filtrados:
            # Obter ícone (usando fallback por enquanto)
            icon_photo = self.create_fallback_icon(nome[0])
            
            btn = AppButton(
                apps_grid_frame,
                text=f" {nome}",
                image=icon_photo,
                compound="left",
                command=lambda p=caminho: self.abrir_programa(p),
                height=80,
                corner_radius=15,
                font=ctk.CTkFont(size=14, weight="bold"),
                fg_color="#f0f0f0",
                hover_color="#e0e0e0",
                text_color="#333333",
                anchor="w"
            )
            btn.image = icon_photo
            btn.grid(row=row, column=col, padx=10, pady=10, sticky="nsew")
            
            col += 1
            if col > 2:
                col = 0
                row += 1

    def return_to_welcome(self):
        """Volta para a tela inicial"""
        # Esconder frame dos apps
        self.apps_frame.pack_forget()
        
        # Mostrar conteúdo da tela inicial
        self.welcome_content_frame.pack(fill="both", expand=True)
        self.letters_frame.pack(fill="x", side="bottom", pady=(20, 0))
        
        # Atualizar conteúdo se necessário
        self.show_welcome_screen()

    def create_fallback_icon(self, letra):
        """Cria um ícone fallback"""
        img = Image.new("RGBA", (60, 60), self.cor_aleatoria())
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 28)
        except:
            font = ImageFont.load_default()
        
        bbox = draw.textbbox((0, 0), letra, font=font)
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(((60-w)/2, (60-h)/2), letra, fill="white", font=font)
        
        # Adicionar efeito de brilho
        glow = Image.new("RGBA", (70, 70), (0, 0, 0, 0))
        draw_glow = ImageDraw.Draw(glow)
        draw_glow.ellipse((0, 0, 70, 70), fill=(16, 185, 129, 40))
        glow.paste(img, (5, 5), img)
        
        return ImageTk.PhotoImage(glow)

    def cor_aleatoria(self):
        cores = [
            (52, 152, 219),   # Azul
            (46, 204, 113),   # Verde
            (231, 76, 60),    # Vermelho
            (155, 89, 182),   # Roxo
            (241, 196, 15),   # Amarelo
            (230, 126, 34)    # Laranja
        ]
        return random.choice(cores)

    def buscar_apps(self):
        apps = []
        pasta_programas = resource_path("Programas")  # USANDO A FUNÇÃO
        print(f"Buscando apps em: {pasta_programas}")
        
        if not os.path.exists(pasta_programas):
            print(f"ERRO: Pasta não encontrada: {pasta_programas}")
            alternativos = [
                os.path.join(os.path.dirname(sys.executable), "Programas"),
                os.path.join(os.path.dirname(__file__), "Programas"),
                os.path.join(os.getcwd(), "Programas"),
                r"C:\Users\Pipeway\Desktop\Programas"
            ]
            
            for alt in alternativos:
                if os.path.exists(alt):
                    pasta_programas = alt
                    print(f"Usando pasta alternativa: {alt}")
                    break
        
        try:
            for root, dirs, files in os.walk(pasta_programas):
                for file in files:
                    if file.endswith(".exe"):
                        caminho = os.path.join(root, file)
                        nome = os.path.basename(file).replace(".exe", "").replace("_", " ")
                        # Ignorar nomes vazios ou que não começam com letra
                        if nome and nome[0].isalpha():
                            apps.append((nome, caminho))
                            print(f"Encontrado: {nome} - {caminho}")
        except Exception as e:
            print(f"Erro ao buscar apps: {e}")
            
        print(f"Total de apps encontrados: {len(apps)}")
        return apps

    def abrir_programa(self, caminho):
        try:
            if os.path.exists(caminho):
                subprocess.Popen(caminho)
                print(f"Programa aberto: {caminho}")
                
                # Feedback visual
                original_title = self.title()
                self.title(f"✓ {original_title}")
                self.after(1000, lambda: self.title(original_title))
                
            else:
                print(f"Erro: Arquivo não encontrado: {caminho}")
        except Exception as e:
            print(f"Erro ao abrir {caminho}: {e}")

    def create_about_tab(self):
        """Cria o conteúdo da aba Sobre"""
        container = ctk.CTkFrame(self.frame_sobre, fg_color="white")
        container.pack(expand=True, fill="both")
        
        # Logo
        try:
            logo_path = resource_path("Logo.png")  # USANDO A FUNÇÃO
            if os.path.exists(logo_path):
                logo_img = Image.open(logo_path)
                logo_img = logo_img.resize((150, 150), Image.Resampling.LANCZOS)
                self.about_logo_photo = ImageTk.PhotoImage(logo_img)
                
                logo_label = tk.Label(container, image=self.about_logo_photo, bg="white")
                logo_label.pack(pady=(30, 20))
        except:
            pass
        
        # Título
        title_label = ctk.CTkLabel(
            container,
            text="Painel de Programas - Pipeway",
            font=ctk.CTkFont(size=28, weight="bold"),
            text_color="#10b981"
        )
        title_label.pack(pady=(0, 10))
        
        # Criador
        creator_label = ctk.CTkLabel(
            container,
            text="Criado por Renato Francis®",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color="#333333"
        )
        creator_label.pack(pady=20)
        
        # Versão
        version_label = ctk.CTkLabel(
            container,
            text="Versão 3.0",
            font=ctk.CTkFont(size=16),
            text_color="#666666"
        )
        version_label.pack(pady=10)
        
        # Descrição
        desc_label = ctk.CTkLabel(
            container,
            text="Sistema de gerenciamento de aplicativos\npara facilitar o acesso aos programas",
            font=ctk.CTkFont(size=14),
            text_color="#666666"
        )
        desc_label.pack(pady=20)
        
        # Total de programas
        if hasattr(self, 'todos_apps'):
            total = len(self.todos_apps)
            total_label = ctk.CTkLabel(
                container,
                text=f"{total} programas disponíveis",
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color="#10b981"
            )
            total_label.pack(pady=10)


class LetterButton(ctk.CTkButton):
    """Botão personalizado para letras"""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.bind("<Enter>", self.on_hover)
        self.bind("<Leave>", self.on_leave)
        self.original_fg_color = self.cget("fg_color")
        
    def on_hover(self, event):
        self.configure(fg_color=self.cget("hover_color"))
        
    def on_leave(self, event):
        self.configure(fg_color=self.original_fg_color)


class AppButton(ctk.CTkButton):
    """Botão personalizado para aplicativos"""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.bind("<Enter>", self.on_hover)
        self.bind("<Leave>", self.on_leave)
        self.bind("<Button-1>", self.on_click)
        self.original_fg_color = self.cget("fg_color")
        self.original_height = self.cget("height")
        
    def on_hover(self, event):
        self.configure(fg_color=self.cget("hover_color"))
        
    def on_leave(self, event):
        self.configure(fg_color=self.original_fg_color)
        
    def on_click(self, event):
        # Efeito de clique
        self.configure(height=self.original_height - 5)
        self.after(100, lambda: self.configure(height=self.original_height))


if __name__ == "__main__":
    app = AppLauncher()
    app.mainloop()