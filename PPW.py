import os
import sys
import subprocess
import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont, ImageTk
import tkinter as tk
from tkinter import ttk
import random
self.pasta_programas = resource_path("Programas")

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

def resource_path(relative_path):
    """Retorna caminho absoluto para recurso, funciona no .exe e no .py"""
    try:
        base_path = sys._MEIPASS  # usado pelo Nuitka/PyInstaller
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

class AppLauncher(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Painel de Programas - Pipeway")
        self.geometry("1000x600")

        self.pasta_programas = r"C:\Users\Pipeway\Desktop\Programas"

        # Marca d'água com opacidade
        self.bg_image_path = resource_path("logo.jpeg")  # nome da sua imagem
        bg = Image.open(self.bg_image_path).resize((1000, 600)).convert("RGBA")
        alpha = 80  # transparência (0 invisível, 255 opaco)
        bg.putalpha(alpha)
        self.bg_photo = ImageTk.PhotoImage(bg)

        # Canvas para fundo
        self.canvas = tk.Canvas(self, width=1000, height=600)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_image(0, 0, image=self.bg_photo, anchor="nw")

        # Frame principal sobre o canvas
        self.main_frame = ctk.CTkFrame(self.canvas, fg_color="transparent")
        self.canvas.create_window(0, 0, anchor="nw", window=self.main_frame)

        # Menu de abas
        self.tabs = ttk.Notebook(self.main_frame)
        self.tabs.pack(fill="both", expand=True)

        # Aba principal
        self.frame_principal = ctk.CTkFrame(self.tabs)
        self.tabs.add(self.frame_principal, text="Aplicativos")

        # Aba sobre
        self.frame_sobre = ctk.CTkFrame(self.tabs)
        self.tabs.add(self.frame_sobre, text="Sobre")
        label_sobre = ctk.CTkLabel(
            self.frame_sobre,
            text="Criado por Renato Francis®",
            font=ctk.CTkFont(size=20, weight="bold")
        )
        label_sobre.pack(pady=30)

        # Layout da aba principal
        self.frame_principal.grid_columnconfigure(1, weight=1)
        self.frame_principal.grid_rowconfigure(0, weight=1)

        # Barra lateral com A-Z
        self.sidebar = ctk.CTkFrame(self.frame_principal, width=80, corner_radius=0)
        self.sidebar.grid(row=0, column=0, sticky="ns")
        letras = [chr(i) for i in range(65, 91)]  # A-Z
        for i, letra in enumerate(letras):
            btn = ctk.CTkButton(
                self.sidebar,
                text=letra,
                width=60,
                command=lambda l=letra: self.filtrar_por_letra(l)
            )
            btn.grid(row=i, column=0, padx=5, pady=2)

        # Área central com scroll
        self.scroll_frame = ctk.CTkScrollableFrame(self.frame_principal, label_text="Aplicativos Disponíveis")
        self.scroll_frame.grid(row=0, column=1, padx=20, pady=20, sticky="nsew")
        self.scroll_frame.grid_columnconfigure((0, 1, 2), weight=1)

        self.todos_apps = self.buscar_apps()
        self.exibir_botoes(self.todos_apps)

    def buscar_apps(self):
        apps = []
        for root, dirs, files in os.walk(self.pasta_programas):
            for file in files:
                if file.endswith(".exe"):
                    caminho = os.path.join(root, file)
                    nome = os.path.basename(file).replace(".exe", "").replace("_", " ")
                    apps.append((nome, caminho))
        return apps

    def gerar_icone(self, letra):
        # Gera ícone quadrado com letra
        img = Image.new("RGBA", (40, 40), self.cor_aleatoria())
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default()
        w, h = draw.textsize(letra, font=font)
        draw.text(((40-w)/2, (40-h)/2), letra, fill="white", font=font)
        return ImageTk.PhotoImage(img)

    def cor_aleatoria(self):
        cores = [
            (52, 152, 219), (46, 204, 113),
            (231, 76, 60), (155, 89, 182),
            (241, 196, 15)
        ]
        return random.choice(cores)

    def exibir_botoes(self, lista_apps):
        for widget in self.scroll_frame.winfo_children():
            widget.destroy()

        row = 0
        col = 0
        for nome, caminho in lista_apps:
            letra = nome[0].upper()
            icon_photo = self.gerar_icone(letra)

            btn = ctk.CTkButton(
                self.scroll_frame,
                text=nome,
                image=icon_photo,
                compound="left",
                command=lambda p=caminho: self.abrir_programa(p),
                height=60,
                corner_radius=10,
                font=ctk.CTkFont(size=14)
            )
            btn.image = icon_photo
            btn.grid(row=row, column=col, padx=10, pady=10, sticky="ew")

            col += 1
            if col > 2:
                col = 0
                row += 1

    def filtrar_por_letra(self, letra):
        filtrados = [(n, p) for n, p in self.todos_apps if n.upper().startswith(letra)]
        self.exibir_botoes(filtrados)

    def abrir_programa(self, caminho):
        try:
            subprocess.Popen(caminho)
        except Exception as e:
            print(f"Erro ao abrir {caminho}: {e}")

if __name__ == "__main__":
    app = AppLauncher()
    app.mainloop()