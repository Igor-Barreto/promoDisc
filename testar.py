import os
import time as t
from main import (
    coletar_aliexpress,
    coletar_amazon,
    coletar_kabum,
    coletar_mercadolivre,
    coletar_shopee,
    coletar_via_promobit,
    configurar_driver_unico,
)


def imprimir(promocoes, loja):
    print(f"\n✅ {loja}: {len(promocoes)} itens encontrados.")
    for i, p in enumerate(promocoes[:3], 1):
        print(f"{i}. {p['nome']} | {p.get('antigo') or '-'} -> {p['novo']} ({p['porcentagem']}%)")
        print(f"   Link: {p['link']}")


def rodar():
    print("🧪 MÓDULO DE TESTES LIMPO")
    print("1-AliExpress | 2-Amazon | 3-ML | 4-Shopee | 5-KaBuM | 6-Shein (Promobit) | 7-ML (Promobit) | 8-TODAS")
    op = input("Escolha: ").strip()

    if op == "4":
        imprimir(coletar_shopee(None), "Shopee")
        return

    print("⚙️ Ligando o navegador para o teste...")
    driver = configurar_driver_unico()

    if driver is None:
        print("❌ Falha: O navegador não conseguiu iniciar.")
        return

    try:
        if op == "1":
            imprimir(coletar_aliexpress(driver), "AliExpress")
        elif op == "2":
            imprimir(coletar_amazon(driver), "Amazon")
        elif op == "3":
            imprimir(coletar_mercadolivre(driver), "Mercado Livre")
        elif op == "5":
            imprimir(coletar_kabum(driver), "KaBuM!")
        elif op == "6":
            imprimir(coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/shein/", "Shein"), "Shein")
        elif op == "7":
            imprimir(
                coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/mercado-livre/", "Mercado Livre"),
                "Mercado Livre (Promobit)",
            )
        elif op == "8":
            imprimir(coletar_shopee(None), "Shopee")
            imprimir(coletar_aliexpress(driver), "AliExpress")
            imprimir(coletar_amazon(driver), "Amazon")
            imprimir(coletar_mercadolivre(driver), "Mercado Livre")
            imprimir(coletar_kabum(driver), "KaBuM!")
            imprimir(coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/shein/", "Shein"), "Shein")
    finally:
        print("🛑 Fechando o navegador...")
        driver.quit()


if __name__ == "__main__":
    rodar()
