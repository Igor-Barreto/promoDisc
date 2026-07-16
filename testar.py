import os
import time as t
from main import (
    coletar_aliexpress, coletar_amazon, coletar_mercadolivre, 
    coletar_shopee, coletar_via_promobit, coletar_kabum, coletar_banggood, coletar_netshoes, configurar_driver_unico
)

def imprimir(promocoes, loja):
    print(f"\n✅ {loja}: {len(promocoes)} itens encontrados.")
    for i, p in enumerate(promocoes[:3], 1):
        print(f"{i}. {p['nome']} | {p['antigo']} -> {p['novo']} ({p['porcentagem']}%)")
        print(f"   Link: {p['link']}")

def rodar():
    print("🧪 MÓDULO DE TESTES LIMPO")
    print("1-Ali | 2-Amazon | 3-ML | 4-Shopee | 5-Magalu (Promobit) | 6-KaBuM | 7-Banggood | 8-Netshoes | 9-Shein (Promobit) | 10-TODAS")
    op = input("Escolha: ")

    print("⚙️ Ligando o navegador para o teste...")
    driver = configurar_driver_unico()

    if driver is None:
        print("❌ Falha: O navegador não conseguiu iniciar.")
        return 

    try:
        if op == '1': 
            imprimir(coletar_aliexpress(driver), "AliExpress")
        elif op == '2': 
            imprimir(coletar_amazon(driver), "Amazon")
        elif op == '3': 
            promocoes_ml = coletar_mercadolivre(driver)
            imprimir(promocoes_ml, "Mercado Livre")
        elif op == '4': 
            imprimir(coletar_shopee(driver), "Shopee")
        elif op == '5': 
            imprimir(coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/magazine-luiza/", "Magalu"), "Magalu")
        elif op == '6': 
            imprimir(coletar_kabum(driver), "KaBuM!")
        elif op == '7': 
            imprimir(coletar_banggood(driver), "Banggood")
        elif op == '8': 
            imprimir(coletar_netshoes(driver), "Netshoes")
        elif op == '9':
            imprimir(coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/shein/", "Shein"), "Shein")
        elif op == '10':
            imprimir(coletar_aliexpress(driver), "AliExpress")
            imprimir(coletar_amazon(driver), "Amazon")
            imprimir(coletar_mercadolivre(driver), "Mercado Livre")
            imprimir(coletar_shopee(driver), "Shopee")
            imprimir(coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/magazine-luiza/", "Magalu"), "Magalu")
            imprimir(coletar_kabum(driver), "KaBuM!")
            imprimir(coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/shein/", "Shein"), "Shein")
            imprimir(coletar_banggood(driver), "Banggood")
            imprimir(coletar_netshoes(driver), "Netshoes")
    finally:
        print("🛑 Fechando o navegador...")
        driver.quit()

if __name__ == "__main__":
    rodar()