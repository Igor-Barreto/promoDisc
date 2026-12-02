"""
🎬 GERADOR DE VÍDEO DE PROMOÇÃO
================================
Pipeline: roteiro (IA) -> narração (TTS) -> composição visual (Pillow) -> montagem final (ffmpeg).

Gera um MP4 vertical (1080x1920, formato Reels/TikTok/Stories) a partir de um dicionário de
promoção no mesmo formato usado pelo main.py (loja, nome, antigo, novo, porcentagem, imagem_url).

Uso standalone (teste): veja testar_video.py
Uso integrado: from gerador_video import gerar_video_promocao
"""
import os
import re
import io
import asyncio
import tempfile
import subprocess
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from dotenv import load_dotenv

load_dotenv()

try:
    import anthropic
except ImportError:
    anthropic = None

try:
    import edge_tts
except ImportError:
    edge_tts = None

try:
    import imageio_ffmpeg
except ImportError:
    imageio_ffmpeg = None

# ==========================================
# ⚙️ CONFIGURAÇÕES
# ==========================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONTE_BOLD = os.path.join(BASE_DIR, "assets", "fonts", "DejaVuSans-Bold.ttf")
FONTE_REGULAR = os.path.join(BASE_DIR, "assets", "fonts", "DejaVuSans.ttf")
SAIDA_DIR = os.path.join(BASE_DIR, "videos_gerados")
os.makedirs(SAIDA_DIR, exist_ok=True)

LARGURA, ALTURA = 1080, 1920  # 9:16 vertical
FPS = 30
VOZ_TTS = os.getenv("VOZ_TTS", "pt-BR-AntonioNeural")  # outras opções: pt-BR-FranciscaNeural, pt-BR-ThalitaMultilingualNeural

_ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
_cliente_ia = None
if anthropic and _ANTHROPIC_API_KEY:
    try:
        _cliente_ia = anthropic.Anthropic(api_key=_ANTHROPIC_API_KEY, timeout=15.0)
    except Exception:
        _cliente_ia = None


def _ffmpeg_path():
    if imageio_ffmpeg:
        try:
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    return "ffmpeg"  # assume que está no PATH do sistema como fallback


# ==========================================
# 📝 ROTEIRO (IA)
# ==========================================
ROTEIRO_FALLBACK_TEMPLATE = "Corre que essa oferta tá imperdível! {nome}, por {novo}, com {porcentagem}% de desconto na {loja}. Aproveita antes que acabe!"

def gerar_roteiro(promocao):
    """Gera um roteiro curto (2-3 frases, ~12-18s falado) pra narração do vídeo.
    Sempre tem fallback determinístico — nunca trava o pipeline se a IA falhar."""
    nome = promocao.get("nome", "").rstrip('.').strip()
    loja = promocao.get("loja", "")
    novo = promocao.get("novo", "")
    porcentagem = promocao.get("porcentagem", 0)

    fallback = ROTEIRO_FALLBACK_TEMPLATE.format(nome=nome, novo=novo, porcentagem=porcentagem, loja=loja)

    if not _cliente_ia:
        return fallback

    try:
        resposta = _cliente_ia.messages.create(
            model="claude-haiku-4-5",
            max_tokens=100,
            system=(
                "Roteiro p/ narração de vídeo vertical (Reels/TikTok) de oferta. PT-BR, 2-3 frases, "
                "max 50 palavras, empolgado, natural de falar, sem hashtag/emoji. Termine chamando "
                "pra ver o link nos comentários/bio. Só o texto, sem aspas."
            ),
            messages=[{"role": "user", "content": f"{nome} ({loja}) por {novo}, {porcentagem}% off"}]
        )
        texto = resposta.content[0].text.strip().strip('"').strip()
        return texto if texto else fallback
    except Exception as e:
        print(f"⚠️ IA do roteiro falhou, usando fallback: {e}")
        return fallback


# ==========================================
# 🔊 NARRAÇÃO (TTS)
# ==========================================
async def _gerar_audio_async(texto, destino):
    comunicador = edge_tts.Communicate(texto, voice=VOZ_TTS)
    await comunicador.save(destino)

def gerar_audio(texto, destino_mp3):
    if not edge_tts:
        raise RuntimeError("edge-tts não instalado. Rode: pip install edge-tts")
    asyncio.run(_gerar_audio_async(texto, destino_mp3))
    return destino_mp3

def obter_duracao_audio(caminho_audio):
    """Lê a duração do áudio via ffmpeg (parseando o stderr), sem precisar do ffprobe."""
    ffmpeg = _ffmpeg_path()
    try:
        resultado = subprocess.run(
            [ffmpeg, "-i", caminho_audio],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20
        )
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", resultado.stderr)
        if match:
            h, m, s = match.groups()
            return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:
        pass
    return 15.0  # fallback conservador


# ==========================================
# 🖼️ COMPOSIÇÃO VISUAL (Pillow)
# ==========================================
def _baixar_imagem_pil(url):
    resposta = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
    resposta.raise_for_status()
    img = Image.open(io.BytesIO(resposta.content))
    if img.mode != "RGB":
        img = img.convert("RGB")
    return img

def montar_cena_base(imagem_produto):
    """Fundo 1080x1920: a própria foto do produto, borrada/escurecida e ampliada como pano de
    fundo, com a foto nítida centralizada por cima. Evita barras pretas feias em fotos de proporções variadas."""
    fundo = imagem_produto.resize((LARGURA, ALTURA), Image.LANCZOS)
    fundo = fundo.filter(ImageFilter.GaussianBlur(45))
    fundo = Image.eval(fundo, lambda x: int(x * 0.5))  # escurece pra dar contraste ao texto

    escala = (LARGURA * 0.85) / imagem_produto.width
    novo_tam = (int(imagem_produto.width * escala), int(imagem_produto.height * escala))
    altura_max = ALTURA * 0.5
    if novo_tam[1] > altura_max:
        escala = altura_max / imagem_produto.height
        novo_tam = (int(imagem_produto.width * escala), int(imagem_produto.height * escala))

    produto_redim = imagem_produto.resize(novo_tam, Image.LANCZOS)
    pos_x = (LARGURA - novo_tam[0]) // 2
    pos_y = int(ALTURA * 0.22)

    cena = fundo.copy()
    cena.paste(produto_redim, (pos_x, pos_y))
    return cena

def _fonte(tamanho, negrito=True):
    return ImageFont.truetype(FONTE_BOLD if negrito else FONTE_REGULAR, tamanho)

def _quebrar_texto(draw, texto, fonte, largura_max):
    palavras = texto.split()
    linhas, linha_atual = [], ""
    for palavra in palavras:
        teste = f"{linha_atual} {palavra}".strip()
        if draw.textlength(teste, font=fonte) <= largura_max:
            linha_atual = teste
        else:
            if linha_atual:
                linhas.append(linha_atual)
            linha_atual = palavra
    if linha_atual:
        linhas.append(linha_atual)
    return linhas

def desenhar_legendas(cena, promocao):
    """Sobrepõe badge da loja, nome do produto e caixa de preço (de/por + % OFF) na cena."""
    cena = cena.convert("RGBA")
    overlay = Image.new("RGBA", cena.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    margem = 60

    # Badge da loja (topo)
    fonte_loja = _fonte(46)
    loja_texto = str(promocao.get("loja", "")).upper()
    largura_badge = draw.textlength(loja_texto, font=fonte_loja) + 60
    draw.rounded_rectangle([margem, 70, margem + largura_badge, 150], radius=20, fill=(230, 30, 30, 235))
    draw.text((margem + 30, 88), loja_texto, font=fonte_loja, fill="white")

    # Nome do produto
    fonte_nome = _fonte(56)
    altura_linha = 76
    nome = str(promocao.get("nome", "")).rstrip('.').strip()
    linhas_nome = _quebrar_texto(draw, nome, fonte_nome, LARGURA - margem * 2)[:3]
    y = int(ALTURA * 0.58)
    for linha in linhas_nome:
        draw.text((margem, y), linha, font=fonte_nome, fill="white", stroke_width=3, stroke_fill="black")
        y += altura_linha

    # Caixa de preço
    y_caixa = y + 40
    fonte_preco_antigo = _fonte(42, negrito=False)
    fonte_preco_novo = _fonte(88)
    fonte_desconto = _fonte(48)

    antigo = str(promocao.get("antigo", ""))
    novo = str(promocao.get("novo", ""))
    porcentagem = promocao.get("porcentagem", 0)

    draw.rounded_rectangle([margem, y_caixa, LARGURA - margem, y_caixa + 210], radius=30, fill=(20, 160, 70, 235))

    if antigo and antigo not in ("N/A", "---"):
        texto_antigo = f"De {antigo}"
        draw.text((margem + 40, y_caixa + 20), texto_antigo, font=fonte_preco_antigo, fill=(230, 230, 230, 255))
        largura_antigo = draw.textlength(texto_antigo, font=fonte_preco_antigo)
        linha_y = y_caixa + 42
        draw.line([(margem + 40, linha_y), (margem + 40 + largura_antigo, linha_y)], fill="white", width=3)

    draw.text((margem + 40, y_caixa + 75), f"Por {novo}", font=fonte_preco_novo, fill="white")

    if porcentagem:
        texto_desc = f"-{porcentagem}%"
        largura_desc = draw.textlength(texto_desc, font=fonte_desconto) + 50
        x0 = LARGURA - margem - largura_desc - 20
        draw.rounded_rectangle([x0, y_caixa - 30, x0 + largura_desc + 20, y_caixa + 40], radius=20, fill=(255, 200, 0, 255))
        draw.text((x0 + 25, y_caixa - 14), texto_desc, font=fonte_desconto, fill="black")

    # CTA final (sem emoji — a fonte DejaVu não tem glifos coloridos, viraria quadradinho)
    fonte_cta = _fonte(36, negrito=False)
    draw.text((margem, ALTURA - 90), "Link nos comentários / bio", font=fonte_cta, fill="white", stroke_width=2, stroke_fill="black")

    return Image.alpha_composite(cena, overlay).convert("RGB")


# ==========================================
# 🎞️ MONTAGEM FINAL (ffmpeg)
# ==========================================
def montar_video_final(caminho_frame, caminho_audio, duracao_segundos, caminho_saida):
    """Anima a cena estática com um zoom lento (efeito Ken Burns), mixa a narração e
    exporta o MP4 final vertical, pronto pra Reels/Stories/TikTok."""
    ffmpeg = _ffmpeg_path()
    total_frames = max(int(duracao_segundos * FPS), 1)
    zoom_final = 1.12
    incremento = (zoom_final - 1) / total_frames
    fade_out_inicio = max(duracao_segundos - 0.5, 0)

    filtro_video = (
        f"scale=2160:-1,"
        f"zoompan=z='min(zoom+{incremento:.6f},{zoom_final})':d=1:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={LARGURA}x{ALTURA}:fps={FPS},"
        f"format=yuv420p,fade=t=in:st=0:d=0.5,fade=t=out:st={fade_out_inicio:.2f}:d=0.5"
    )
    filtro_audio = f"afade=t=in:st=0:d=0.3,afade=t=out:st={fade_out_inicio:.2f}:d=0.5"

    comando = [
        ffmpeg, "-y",
        "-loop", "1", "-i", caminho_frame,
        "-i", caminho_audio,
        "-vf", filtro_video,
        "-af", filtro_audio,
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-c:a", "aac", "-b:a", "128k",
        "-t", f"{duracao_segundos:.2f}",
        "-movflags", "+faststart",
        caminho_saida
    ]
    resultado = subprocess.run(comando, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
    if resultado.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou: {resultado.stderr[-800:]}")
    return caminho_saida


# ==========================================
# 🚀 PIPELINE COMPLETO
# ==========================================
def gerar_video_promocao(promocao):
    """Roda o pipeline inteiro (roteiro -> narração -> composição -> montagem) e
    retorna o caminho do MP4 gerado, ou None se algo essencial falhar."""
    imagem_url = promocao.get("imagem_url")
    if not imagem_url or not imagem_url.startswith("http"):
        print("⚠️ Sem imagem válida pra gerar vídeo, pulando.")
        return None

    with tempfile.TemporaryDirectory(prefix="promo_video_") as tmp:
        try:
            imagem_produto = _baixar_imagem_pil(imagem_url)
            cena = montar_cena_base(imagem_produto)
            frame_final = desenhar_legendas(cena, promocao)
            caminho_frame = os.path.join(tmp, "frame.jpg")
            frame_final.save(caminho_frame, quality=92)

            roteiro = gerar_roteiro(promocao)
            caminho_audio = os.path.join(tmp, "narracao.mp3")
            gerar_audio(roteiro, caminho_audio)
            duracao = obter_duracao_audio(caminho_audio) + 1.0  # +1s de respiro no final

            id_arquivo = re.sub(r'[^a-zA-Z0-9]+', '-', promocao.get("nome", "video"))[:40].strip('-').lower()
            caminho_saida = os.path.join(SAIDA_DIR, f"{id_arquivo or 'promo'}.mp4")
            montar_video_final(caminho_frame, caminho_audio, duracao, caminho_saida)

            print(f"🎬 Vídeo gerado: {caminho_saida}")
            return caminho_saida
        except Exception as e:
            print(f"⚠️ Falha ao gerar vídeo da promoção: {e}")
            return None
