import os
import subprocess
import customtkinter as ctk
from PIL import Image

# Configurações de tema
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

class AppLauncher(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Painel de Programas - Pipeway")
        self.geometry("800x500")

        # Configuração de Grid dinâmico
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Caminho da sua pasta de programas
        self.pasta_programas = r"C:\Users\Pipeway\Desktop\Programas"

        # Sidebar / Título
        self.sidebar = ctk.CTkFrame(self, width=200, corner_radius=0)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.label_titulo = ctk.CTkLabel(
            self.sidebar,
            text="MEUS APPS",
            font=ctk.CTkFont(size=20, weight="bold")
        )
        self.label_titulo.grid(row=0, column=0, padx=20, pady=20)

        # Área Central com Scroll
        self.scroll_frame = ctk.CTkScrollableFrame(self, label_text="Aplicativos Disponíveis")
        self.scroll_frame.grid(row=0, column=1, padx=20, pady=20, sticky="nsew")
        self.scroll_frame.grid_columnconfigure((0, 1, 2), weight=1)

        self.carregar_botoes()

    def carregar_botoes(self):
        # Varre a pasta e subpastas por arquivos .exe
        if not os.path.exists(self.pasta_programas):
            print("Erro: Pasta não encontrada.")
            return

        arquivos = []
        for root, dirs, files in os.walk(self.pasta_programas):
            for file in files:
                if file.endswith(".exe"):
                    caminho_completo = os.path.join(root, file)
                    arquivos.append(caminho_completo)

        if not arquivos:
            aviso = ctk.CTkLabel(self.scroll_frame, text="Nenhum aplicativo encontrado.")
            aviso.grid(row=0, column=0, padx=10, pady=10)
            return

        row = 0
        col = 0
        for caminho_completo in arquivos:
            nome_app = os.path.basename(caminho_completo).replace(".exe", "").replace("_", " ")

            btn = ctk.CTkButton(
                self.scroll_frame,
                text=nome_app,
                command=lambda p=caminho_completo: self.abrir_programa(p),
                height=60,
                corner_radius=10,
                font=ctk.CTkFont(size=14)
            )
            btn.grid(row=row, column=col, padx=10, pady=10, sticky="ew")

            col += 1
            if col > 2:  # 3 colunas por linha
                col = 0
                row += 1

    def abrir_programa(self, caminho):
        try:
            subprocess.Popen(caminho)
        except Exception as e:
            print(f"Erro ao abrir {caminho}: {e}")

if __name__ == "__main__":
    app = AppLauncher()
    app.mainloop()