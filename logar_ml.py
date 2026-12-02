import os
import time
import undetected_chromedriver as uc

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PERFIL_DIR = os.path.join(BASE_DIR, "perfil_ml")

print("🚀 Abrindo o Chrome para Login no Mercado Livre...")
options = uc.ChromeOptions()
options.add_argument(f"--user-data-dir={PERFIL_DIR}")
options.add_argument("--window-size=1280,800")
options.add_argument("--lang=pt-BR")

driver = uc.Chrome(options=options)
driver.get("https://www.mercadolivre.com.br/ofertas")

print("\n" + "="*60)
print("👉 FAÇA SEU LOGIN NA JANELA DO CHROME QUE ABRIU!")
print("👉 Vá até a tela de ofertas do ML para garantir que está logado.")
print("👉 Quando terminar, aperte ENTER aqui no terminal para salvar!")
print("="*60 + "\n")

input("Pressione ENTER após fazer o login no Mercado Livre...")

driver.quit()
print("✅ Perfil do Mercado Livre salvo com sucesso na pasta 'perfil_ml'!")