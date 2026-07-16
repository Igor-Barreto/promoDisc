import os
import time as t

# Importa as ferramentas direto do seu main.py
from main import configurar_driver_unico, coletar_cupons_promobit

print("🔧 LIGANDO O MOTOR DE TESTE EXCLUSIVO DE CUPONS...")
driver = configurar_driver_unico()

if driver:
    print("🌐 Navegador invisível iniciado. Iniciando a varredura no Promobit...\n")
    try:
        # Chama APENAS a caçadora de cupons
        cupons_encontrados = coletar_cupons_promobit(driver)
        
        print(f"\n✅ Varredura finalizada! {len(cupons_encontrados)} cupons válidos das nossas lojas foram encontrados.")
        
        for i, cupom in enumerate(cupons_encontrados, 1):
            print(f"\n{'='*40}")
            print(f"🎟️ CUPOM {i}")
            print(f"{'='*40}")
            print(f"🏪 Loja: {cupom['loja']}")
            print(f"🏷️ Título: {cupom['nome']}")
            print(f"🔑 Código: {cupom['cupom']}")
            print(f"🔗 Link Afiliado: {cupom['link']}")
            print(f"📸 Logo URL: {cupom['imagem_url']}")
            
    except Exception as e:
        print(f"❌ Erro durante o teste: {e}")
        
    finally:
        driver.quit()
        print("\n🛑 Navegador fechado e teste encerrado.")
else:
    print("❌ Falha grave ao iniciar o navegador do Chrome.")