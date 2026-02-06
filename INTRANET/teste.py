import sys
import os

# Esse bloco garante que o Python encontre a pasta da API mesmo na raiz
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), ".")))

try:
    from iqoptionapi.stable_api import IQ_Option
    print("✅ API importada com sucesso!")
except ImportError as e:
    print(f"❌ Erro ao importar: {e}")
    print("\nVerifique se a pasta 'iqoptionapi' está dentro de 'D:\\iqoptionapi'")
    sys.exit()

# Tente apenas inicializar (não coloque sua senha real aqui ainda se for printar)
API = IQ_Option("usuario@email.com", "senha123")
print("✅ Objeto da API criado. Pronto para conectar.")