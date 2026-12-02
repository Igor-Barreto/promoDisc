"""Teste standalone do pipeline de vídeo — gera um MP4 de exemplo sem depender do bot rodando.
Uso: python3 testar_video.py
"""
from gerador_video import gerar_video_promocao

promocao_exemplo = {
    "loja": "KaBuM!",
    "nome": "Kit Cooler FAN com 5 Unidades Gamemax Preto 12WFBK",
    "antigo": "R$ 129,90",
    "novo": "R$ 79,90",
    "porcentagem": 38,
    "link": "https://www.kabum.com.br/produto/166490",
    "imagem_url": "https://images.kabum.com.br/produtos/fotos/sync_mirakl/166490/xlarge/Kit-Cooler-FAN-com-5-Unidades-Gamemax-Preto-12WFBK_1774448031.jpg",
    "cupom": None,
}

if __name__ == "__main__":
    caminho = gerar_video_promocao(promocao_exemplo)
    if caminho:
        print(f"\n✅ Sucesso! Vídeo salvo em: {caminho}")
    else:
        print("\n❌ Falhou — veja os erros acima.")
