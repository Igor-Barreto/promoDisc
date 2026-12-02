# -*- coding: utf-8 -*-
"""
Módulo de Gestão, Conversão e Observabilidade do PromoBot (PromoDisc).

Recursos:
  - Memória SQLite com fuso UTC e histórico de menor preço por produto
  - Avaliação de qualidade (score) e filtro anti-desconto artificial
  - Fila cadenciada persistente no SQLite (evita flood nos grupos)
  - Horário silencioso configurável (ex.: 23h às 07h no fuso de Brasília)
  - Monitoramento de saúde por loja com detecção de ciclos zerados e alertas
"""
import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta, timezone


def _normalizar_texto(texto):
    s = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s.lower()).strip()


# ==========================================
# 💄 CURADORIA DO NICHO FEMININO (CAÇADORA DE OFERTAS)
# ==========================================
LOJAS_FEMININO_PERMITIDAS = {
    "amazon", "shopee", "mercadolivre", "ml", "shein",
    "nike", "havaianas", "riachuelo", "cea", "ca",
}

MAPA_LOJA_CANONICA = {
    "amazon": "amazon",
    "shopee": "shopee",
    "mercadolivre": "mercadolivre",
    "ml": "mercadolivre",
    "shein": "shein",
    "kabum": "kabum",
    "aliexpress": "aliexpress",
    "nike": "nike",
    "nikebr": "nike",
    "havaianas": "havaianas",
    "havaianasbr": "havaianas",
    "riachuelo": "riachuelo",
    "riachuelobr": "riachuelo",
    "cea": "cea",
    "ca": "cea",
    "ceabr": "cea",
    "cabr": "cea",
}

MARCAS_LOJA_OFICIAL = {
    "nike": "Nike",
    "havaianas": "Havaianas",
    "riachuelo": "Riachuelo",
    "cea": "C&A",
    "ca": "C&A",
    "shein": "Shein",
}


def normalizar_chave_loja(loja):
    chave = re.sub(r"[^a-z0-9]", "", _normalizar_texto(loja))
    return MAPA_LOJA_CANONICA.get(chave, chave)


_PALAVRAS_VARIACAO = {
    "tam", "tamanho", "num", "numero", "nro", "cor", "cores",
    "pp", "p", "m", "g", "gg", "xg", "xxg", "eg", "un", "unico",
    "preto", "preta", "branco", "branca", "nude", "bege", "rosa", "azul",
    "vermelho", "vermelha", "verde", "amarelo", "amarela", "marrom",
    "caramelo", "dourado", "dourada", "prata", "prateado", "cinza",
    "roxo", "roxa", "lilas", "vinho", "off", "white", "black", "pink",
    "marsala", "terracota", "creme", "chumbo", "grafite",
}


def gerar_chave_titulo(loja, nome, nicho="geral"):
    """Gera assinatura canônica do produto ignorando variações de tamanho/cor (evita repetir mesmo sapato/roupa com ASINs diferentes)."""
    base = _normalizar_texto(nome)
    # Remove números típicos de numeração de calçado/roupa soltos no final (33 a 46)
    base = re.sub(r"[^a-z0-9]+", " ", base).strip()
    tokens = []
    for tok in base.split():
        if tok in _PALAVRAS_VARIACAO:
            continue
        if tok.isdigit() and 33 <= int(tok) <= 46:
            continue
        tokens.append(tok)
    assinatura = " ".join(tokens)[:64].strip()
    if len(assinatura) < 8:
        assinatura = base[:64].strip()
    loja_k = normalizar_chave_loja(loja)
    nicho_k = (nicho or "geral").strip().lower()
    return f"{nicho_k}::{loja_k}::{assinatura}" if assinatura else ""


def extrair_regra_desconto_texto(texto):
    """Extrai (tipo, valor, minimo) de textos de cupom como '35% OFF acima de R$ 200' ou 'R$ 50 OFF'."""
    t_norm = _normalizar_texto(texto)
    if not t_norm:
        return None, 0.0, 0.0

    minimo = 0.0
    m_min = re.search(r"(?:acima de|minimo de|a partir de|compras de|min\.?)\s*r?\$?\s*([\d.,]+)", t_norm)
    if m_min:
        minimo = limpar_preco_valor(m_min.group(1))

    m_pct = re.search(r"(\d{1,2})\s*%\s*(?:off|de desconto|desc)?", t_norm)
    if m_pct:
        pct = float(m_pct.group(1))
        if 3 <= pct <= 80:
            return "percentual", pct, minimo

    m_fixo = re.search(r"r\$\s*([\d.,]+)\s*(?:off|de desconto|desc)", t_norm)
    if m_fixo:
        val = limpar_preco_valor(m_fixo.group(1))
        if val >= 5.0:
            return "fixo", val, minimo

    return None, 0.0, minimo

MARCAS_DESTAQUE_FEMININO = {
    # Cabelos & Profissional
    "kerastase": "Kérastase",
    "wella": "Wella",
    "truss": "Truss",
    "brae": "Braé",
    "lola cosmetics": "Lola Cosmetics",
    "lola from rio": "Lola",
    "joico": "Joico",
    "redken": "Redken",
    "loreal": "L'Oréal",
    "l oreal": "L'Oréal",
    "elseve": "Elseve",
    "senscience": "Senscience",
    "moroccanoil": "Moroccanoil",
    "alfaparf": "Alfaparf",
    "sebastian": "Sebastian",
    "cadiveu": "Cadiveu",
    "haskell": "Haskell",
    "amend": "Amend",
    "bio extratus": "Bio Extratus",
    "salon line": "Salon Line",
    "pantene": "Pantene",
    "eudora": "Eudora",
    "siage": "Eudora Siàge",
    "taiff": "Taiff",
    "gama italy": "GA.MA Italy",
    "babyliss": "BaByliss",
    "dyson": "Dyson",
    # Skincare & Dermocosméticos
    "la roche": "La Roche-Posay",
    "cerave": "CeraVe",
    "bioderma": "Bioderma",
    "vichy": "Vichy",
    "principia": "Principia",
    "creamy": "Creamy",
    "sallve": "Sallve",
    "neutrogena": "Neutrogena",
    "eucerin": "Eucerin",
    "isdin": "ISDIN",
    "mantecorp": "Mantecorp",
    "cetaphil": "Cetaphil",
    "nivea": "Nivea",
    "clinique": "Clinique",
    "shiseido": "Shiseido",
    "foreo": "Foreo",
    "oceane": "Océane",
    # Perfumaria & Grandes Marcas
    "lancome": "Lancôme",
    "carolina herrera": "Carolina Herrera",
    "good girl": "Carolina Herrera",
    "dior": "Dior",
    "miss dior": "Dior",
    "j adore": "Dior",
    "yves saint laurent": "YSL",
    "libre": "YSL",
    "chanel": "Chanel",
    "giorgio armani": "Armani",
    "paco rabanne": "Paco Rabanne",
    "rabanne": "Rabanne",
    "olympea": "Paco Rabanne",
    "lady million": "Paco Rabanne",
    "mugler": "Mugler",
    "calvin klein": "Calvin Klein",
    "jean paul gaultier": "Jean Paul Gaultier",
    "scandal": "Jean Paul Gaultier",
    "nina ricci": "Nina Ricci",
    "bvlgari": "Bvlgari",
    "chloe": "Chloé",
    "valentino": "Valentino",
    "prada": "Prada",
    "versace": "Versace",
    "givenchy": "Givenchy",
    "victoria secret": "Victoria's Secret",
    "victorias secret": "Victoria's Secret",
    "sol de janeiro": "Sol de Janeiro",
    "o boticario": "O Boticário",
    "boticario": "O Boticário",
    "lily": "O Boticário",
    "natura": "Natura",
    "granado": "Granado",
    "phebo": "Phebo",
    "loccitane": "L'Occitane",
    "l occitane": "L'Occitane",
    # Maquiagem
    "mac cosmetics": "MAC",
    "maybelline": "Maybelline",
    "ruby rose": "Ruby Rose",
    "boca rosa": "Boca Rosa",
    "bruna tavares": "Bruna Tavares",
    "mari maria": "Mari Maria",
    "fran by franciny": "Fran by Franciny",
    "franciny ehlke": "Fran by Franciny",
    "rare beauty": "Rare Beauty",
    "fenty beauty": "Fenty Beauty",
    "benefit": "Benefit",
    "vult": "Vult",
    "quem disse berenice": "Quem Disse, Berenice?",
    "niina secrets": "Niina Secrets",
    # Moda, Bolsas, Sapatos & Acessórios Femininos (marcas reconhecidas)
    "shein": "Shein",
    "farm rio": "Farm",
    "schutz": "Schutz",
    "arezzo": "Arezzo",
    "melissa": "Melissa",
    "anacapri": "Anacapri",
    "santa lolla": "Santa Lolla",
    "petite jolie": "Petite Jolie",
    "jorge bischoff": "Jorge Bischoff",
    "capodarte": "Capodarte",
    "luz da lua": "Luz da Lua",
    "carmen steffens": "Carmen Steffens",
    "vizzano": "Vizzano",
    "moleca": "Moleca",
    "beira rio": "Beira Rio",
    "via marte": "Via Marte",
    "dakota": "Dakota",
    "usaflex": "Usaflex",
    "piccadilly": "Piccadilly",
    "ramarim": "Ramarim",
    "bottero": "Bottero",
    "olympikus": "Olympikus",
    "nike": "Nike",
    "adidas": "Adidas",
    "new balance": "New Balance",
    "puma": "Puma",
    "vans": "Vans",
    "converse": "Converse",
    "all star": "Converse",
    "fila": "Fila",
    "mizuno": "Mizuno",
    "asics": "Asics",
    "havaianas": "Havaianas",
    "kipling": "Kipling",
    "michael kors": "Michael Kors",
    "guess": "Guess",
    "coach": "Coach",
    "tommy hilfiger": "Tommy Hilfiger",
    "lacoste": "Lacoste",
    "levis": "Levi's",
    "levi s": "Levi's",
    "vivara": "Vivara",
    "life by vivara": "Life by Vivara",
    "relogio life": "Life by Vivara",
    "pandora": "Pandora",
    "rommanel": "Rommanel",
    "swarovski": "Swarovski",
    "morana": "Morana",
    "technos": "Technos",
    "mondaine": "Mondaine",
    "fossil": "Fossil",
    "casio": "Casio",
    "ray-ban": "Ray-Ban",
    "ray ban": "Ray-Ban",
    "chilli beans": "Chilli Beans",
    "colcci": "Colcci",
    "hering": "Hering",
    "hope": "Hope",
    "lupo": "Lupo",
    "trifil": "Trifil",
    "demillus": "DeMillus",
    "renner": "Renner",
    "riachuelo": "Riachuelo",
    "cea": "C&A",
    "c&a": "C&A",
    "mindset": "C&A Mindset",
    "pool": "Riachuelo Pool",
    "zara": "Zara",
    "lattafa": "Lattafa",
    "armaf": "Armaf",
}

# Perfumaria de luxo: preço abaixo de R$ 149 indica fortemente réplica/contratipo/decant
MARCAS_PERFUME_LUXO = {
    "Lancôme", "Carolina Herrera", "Dior", "YSL", "Chanel", "Armani",
    "Paco Rabanne", "Rabanne", "Mugler", "Jean Paul Gaultier", "Nina Ricci",
    "Bvlgari", "Chloé", "Valentino", "Prada", "Versace", "Givenchy",
}

TITULOS_GENERICOS_BLOQUEADOS = {
    "oferta amazon", "oferta shopee", "oferta mercado livre", "oferta", "produto",
    "oferta especial shopee", "oferta kabum", "oferta kabum!",
}

TERMOS_BLOQUEIO_FEMININO = (
    # Masculino / Infantil / Hardware / Ferramentas / Pet / Suplementos
    "masculin", "pour homme", " homme", "barbeador", "barba", "pos barba", "cueca",
    "camisa polo masculina", "tenis masculino", "sapato masculino", "relogio masculino",
    "bermuda masculina", "calca masculina", "jaqueta masculina", "moletom masculino",
    "chinelo masculino", "sandalia masculina", "bone masculino", "camiseta masculina",
    "infantil", "kids", "menino", "juvenil", "bebe ", "baby ", "chuteira",
    "camisa de time", "camisa selecao", "camisa flamengo", "camisa corinthians",
    "camisa palmeiras", "camisa sao paulo", "camisa brasil",
    "parafusadeira", "furadeira", "esmerilhadeira", "serra ", "martelo", "chave de fenda",
    "placa de video", "rtx ", "gtx ", "ryzen", "intel core", "processador", "memoria ram",
    "ssd ", "nvme", "hd externo", "placa mae", "gabinete", "fonte atx", "water cooler",
    "teclado mecanico", "mouse gamer", "headset gamer", "monitor gamer", "controle ps5",
    "xbox", "playstation", "nintendo", "pneu ", "oleo motor", "automotivo", "capacete moto",
    "racao ", "areia para gato", "tapete higienico", "fralda geriatrica", "whey protein",
    "creatina", "pre treino", "pegboard", "motosserra", "compressor",
    "trena ", "alicate", "multimetro", "solda ", "roteador", "switch ", "no-break",
    # Livros / Papelaria / Didáticos (NUNCA no grupo feminino)
    "livro", "gramatica", "devocional", "biblia", "apostila", "ensino fundamental",
    "ensino medio", "editora", "capa dura", "capa comum", "kindle", "ebook", "e-book",
    "dicionario", "biografia", "caderno universitario", "hq ", "manga ", "leitura",
    "estudo biblico", "dias de amor com deus", "365 dias",
    # Réplicas / Contratipos / Marcas duvidosas
    "brand collection", "attracione", "flooratta", "contratipo", "inspiracao",
    "inspirado em", "similar ao", "replica", "primeira linha", "1a linha", "1 linha",
    "feromonio", "decant", "fracionado", "amostra gratis", "tester ", "testers",
    "miniaturas luxo", "miniatura 25ml", "25 ml miniatura", "perfume 25ml",
    "generico", "tipo importado", "embalagem generica",
)

CATEGORIAS_FEMININO = {
    "Perfumaria": (
        "perfume feminino", "eau de parfum", "eau de toilette", "deo colonia",
        "body splash", "perfume importado", "perfume arabe", "lattafa", "arabians",
        "colonia feminina", "desodorante colonia",
    ),
    "Cabelos": (
        "mascara capilar", "mascara de hidratacao", "mascara de nutricao", "mascara de reconstrucao",
        "shampoo", "condicionador", "oleo capilar", "oleo reparador", "leave-in", "leave in",
        "protetor termico", "acidificante", "cronograma capilar", "tonico capilar",
        "secador de cabelo", "chapinha", "prancha de cabelo", "escova secadora",
        "escova rotativa", "modelador de cachos", "babyliss", "difusor de cachos",
    ),
    "Skincare & Cosméticos": (
        "skincare", "serum facial", "acido hialuronico", "vitamina c facial", "niacinamida",
        "retinol", "protetor solar facial", "protetor solar com cor", "agua micelar",
        "gel de limpeza facial", "espuma de limpeza", "hidratante facial", "hidratante corporal",
        "creme anti-idade", "creme facial", "esfoliante corporal", "oleo corporal",
        "manteiga corporal", "creme para maos", "balm labial", "lip oil", "sabonete facial",
    ),
    "Maquiagem": (
        "maquiagem", "batom", "gloss labial", "lip tint", "rimel", "mascara de cilios",
        "base liquida", "base facial", "corretivo facial", "blush", "iluminador facial",
        "paleta de sombras", "delineador", "po compacto", "po solto", "po translúcido",
        "po translucido", "primer facial", "fixador de maquiagem", "bruma fixadora",
        "kit pinceis", "esponja de maquiagem",
    ),
    "Moda Feminina": (
        "vestido", "blusa feminina", "camisa feminina", "calca feminina", "calca jeans feminina",
        "saia ", "short feminino", "cropped", "macacao feminino", "conjunto feminino",
        "blazer feminino", "jaqueta feminina", "casaco feminino", "cardigan", "lingerie",
        "sutia", "calcinha", "pijama feminino", "biquini", "maio feminino",
        "legging", "top academia", "conjunto fitness",
    ),
    "Bolsas": (
        "bolsa feminina", "bolsa tiracolo", "bolsa transversal", "bolsa tote", "bolsa ombro",
        "bolsa de ombro", "bolsa baguete", "bolsa bucket", "bolsa clutch", "bolsa pequena",
        "bolsa grande", "bolsa sacola", "bolsa estruturada", "bolsa de couro feminina",
        "carteira feminina", "mochila feminina", "necessaire", "frasqueira", "pochete feminina",
    ),
    "Sapatos": (
        "sapato feminino", "sandalia", "rasteirinha", "rasteira", "papete", "mule feminino",
        "mocassim feminino", "sapatilha", "scarpin", "salto alto", "salto bloco", "salto fino",
        "anabela", "tamanco", "bota feminina", "coturno feminino", "tenis feminino",
        "chinelo feminino", "slip on feminino", "espadrille", "slingback",
    ),
    "Acessórios": (
        "relogio feminino", "relogio dourado", "relogio rose", "pulseira feminina",
        "colar feminino", "gargantilha", "choker", "brinco", "argola dourada", "argola prata",
        "anel feminino", "tornozeleira", "semijoia", "prata 925", "berloque", "pingente",
        "oculos de sol", "cinto feminino", "lenco feminino", "presilha de cabelo",
        "piranha de cabelo", "tiara", "porta joias", "porta-joias", "caixa organizadora de joias",
    ),
}


def _eh_livro_amazon(url):
    """Livros na Amazon usam ISBN-10 (10 dígitos ou 9 dígitos + X, ex: 8516123456), nunca ASIN 'B0...'."""
    if not url:
        return False
    m = re.search(r"amazon\.com\.br/(?:dp|gp/product)/([A-Z0-9]{10})", str(url), re.IGNORECASE)
    if not m:
        return False
    asin = m.group(1).upper()
    return bool(re.fullmatch(r"\d{9}[\dX]", asin))


def classificar_oferta_feminina(promo, preco_minimo=19.90, exigir_marca=True):
    """Decide com rigor se uma oferta pertence ao grupo CAÇADORA DE OFERTAS (feminino).

    Usa SOMENTE o título real do produto (nunca hints de URL), bloqueia livros/ISBN-10,
    bloqueia réplicas/contratipos/marcas duvidosas e exige marca reconhecida na whitelist.

    Retorna (aprovada: bool, categoria: str, marca_destaque: str | None).
    """
    loja_n = re.sub(r"[^a-z0-9]", "", str(promo.get("loja", "")).lower())
    if loja_n not in LOJAS_FEMININO_PERMITIDAS:
        return False, "", None

    # Bloqueia livros da Amazon pelo ISBN-10 na URL
    if loja_n == "amazon" and _eh_livro_amazon(promo.get("link", "")):
        return False, "", None

    nome_norm = _normalizar_texto(promo.get("nome", ""))
    if not nome_norm or len(nome_norm) < 8 or nome_norm in TITULOS_GENERICOS_BLOQUEADOS:
        return False, "", None

    # 1) Bloqueio estrito anti-ruído, anti-livro e anti-réplica (preserva credibilidade do grupo)
    for proibido in TERMOS_BLOQUEIO_FEMININO:
        if proibido in nome_norm:
            return False, "", None

    # 2) Identifica marca reconhecida (whitelist ou loja oficial da própria marca)
    marca_encontrada = None
    for chave_marca, nome_bonito in MARCAS_DESTAQUE_FEMININO.items():
        if re.search(rf"(?<![a-z0-9]){re.escape(chave_marca)}(?![a-z0-9])", nome_norm):
            marca_encontrada = nome_bonito
            break
    if not marca_encontrada and loja_n in MARCAS_LOJA_OFICIAL:
        marca_encontrada = MARCAS_LOJA_OFICIAL[loja_n]

    # 3) Identifica categoria feminina pelo título REAL do produto
    categoria_encontrada = ""
    for cat, termos in CATEGORIAS_FEMININO.items():
        if any(t in nome_norm for t in termos):
            categoria_encontrada = cat
            break

    # Regras compostas quando palavras vêm separadas (ex.: "Relógio Life Formatura Feminino")
    if not categoria_encontrada:
        if "relogio" in nome_norm and ("feminin" in nome_norm or marca_encontrada):
            categoria_encontrada = "Acessórios"
        elif "bolsa" in nome_norm and ("feminin" in nome_norm or marca_encontrada) and "termica" not in nome_norm and "notebook" not in nome_norm:
            categoria_encontrada = "Bolsas"
        elif any(p in nome_norm for p in ("sapato", "tenis", "bota", "mocassim", "coturno", "chinelo", "slide", "slim")) and ("feminin" in nome_norm or marca_encontrada):
            categoria_encontrada = "Sapatos"

    if loja_n == "shein" and not categoria_encontrada:
        categoria_encontrada = "Moda Feminina"

    # Produtos vindos de seção explicitamente feminina das lojas oficiais (Nike/C&A/Riachuelo/Havaianas)
    if not categoria_encontrada and promo.get("secao_feminina") and loja_n in MARCAS_LOJA_OFICIAL:
        if loja_n == "havaianas":
            categoria_encontrada = "Sapatos"
        else:
            categoria_encontrada = "Moda Feminina"

    # EXIGE marca reconhecida (elimina marcas duvidosas/desconhecidas)
    if exigir_marca and not marca_encontrada:
        return False, "", None

    # Exige também contexto de categoria feminina (evita, ex., produto aleatório de marca mista)
    if not categoria_encontrada:
        # Marcas 100% beleza/perfumaria podem passar mesmo sem repetir palavra genérica
        marcas_puramente_beleza = {
            "Kérastase", "Wella", "Truss", "Braé", "Lola Cosmetics", "Lola", "Joico",
            "Redken", "L'Oréal", "Elseve", "Senscience", "Moroccanoil", "Alfaparf",
            "Sebastian", "Cadiveu", "Haskell", "Amend", "Bio Extratus", "Salon Line",
            "Eudora", "Eudora Siàge", "La Roche-Posay", "CeraVe", "Bioderma", "Vichy",
            "Principia", "Creamy", "Sallve", "Eucerin", "ISDIN", "Mantecorp", "Cetaphil",
            "Clinique", "Shiseido", "Foreo", "Océane", "Lancôme", "MAC", "Maybelline",
            "Ruby Rose", "Boca Rosa", "Bruna Tavares", "Mari Maria", "Fran by Franciny",
            "Rare Beauty", "Fenty Beauty", "Benefit", "Vult", "Quem Disse, Berenice?",
            "Niina Secrets", "Victoria's Secret", "Sol de Janeiro", "O Boticário",
            "Natura", "Granado", "Phebo", "L'Occitane",
        }
        if marca_encontrada in marcas_puramente_beleza:
            categoria_encontrada = "Beleza & Grandes Marcas"
        else:
            return False, "", None

    # 4) Validação de preço mínimo + trava anti-falsificação para perfumes importados de luxo
    if not promo.get("is_cupom_puro", False):
        preco = limpar_preco_valor(promo.get("novo", 0))
        if preco > 0:
            if marca_encontrada in MARCAS_PERFUME_LUXO and (
                categoria_encontrada == "Perfumaria"
                or any(w in nome_norm for w in ("perfume", "eau de", "parfum", "toilette", "colonia"))
            ):
                if preco < 149.00:
                    return False, "", None
            minimo_efetivo = min(preco_minimo, 14.90) if marca_encontrada else preco_minimo
            if preco < minimo_efetivo:
                return False, "", None

    return True, categoria_encontrada, marca_encontrada


def _agora_utc_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _agora_local(tz_offset_horas=-3):
    return datetime.now(timezone(timedelta(hours=tz_offset_horas)))


def limpar_preco_valor(texto):
    """Extrai valor float de textos monetários em BRL (ex: 'R$ 1.299,90' -> 1299.9)."""
    if texto is None:
        return 0.0
    if isinstance(texto, (int, float)):
        return float(texto)
    bruto = re.sub(r"[^\d.,]", "", str(texto)).strip()
    if not bruto:
        return 0.0
    # Se tiver ponto e vírgula, padrão BRL: 1.234,56
    if "," in bruto and "." in bruto:
        if bruto.rfind(",") > bruto.rfind("."):
            bruto = bruto.replace(".", "").replace(",", ".")
        else:
            bruto = bruto.replace(",", "")
    elif "," in bruto:
        bruto = bruto.replace(",", ".")
    elif bruto.count(".") > 1:
        bruto = bruto.replace(".", "")
    try:
        return float(bruto)
    except ValueError:
        return 0.0


def fmt_brl(valor):
    s = f"{float(valor):,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


class GestorPromoBot:
    def __init__(self, db_path, config=None):
        self.db_path = db_path
        cfg = config or {}
        self.dias_para_reenvio = int(cfg.get("dias_para_reenvio", os.getenv("DIAS_PARA_REENVIO", 2)))
        self.desconto_minimo = int(cfg.get("desconto_minimo", os.getenv("DESCONTO_MINIMO_PERCENTUAL", 10)))
        self.desconto_suspeito = int(cfg.get("desconto_suspeito", os.getenv("DESCONTO_MAXIMO_SUSPEITO", 90)))
        self.rejeitar_desconto_artificial = str(
            cfg.get("rejeitar_desconto_artificial", os.getenv("REJEITAR_DESCONTO_ARTIFICIAL", "1"))
        ).strip() in ("1", "true", "True", "sim", "yes")
        self.tz_offset_horas = int(cfg.get("tz_offset_horas", os.getenv("TIMEZONE_OFFSET_HORAS", -3)))
        self.silencio_inicio = int(cfg.get("silencio_inicio", os.getenv("HORARIO_SILENCIOSO_INICIO", 23)))
        self.silencio_fim = int(cfg.get("silencio_fim", os.getenv("HORARIO_SILENCIOSO_FIM", 7)))
        self.silencio_ativo = str(
            cfg.get("silencio_ativo", os.getenv("HORARIO_SILENCIOSO_ATIVO", "1"))
        ).strip() in ("1", "true", "True", "sim", "yes")
        self.ttl_fila_horas = int(cfg.get("ttl_fila_horas", os.getenv("TTL_FILA_HORAS", 12)))
        self.alerta_ciclos_zerados = int(cfg.get("alerta_ciclos_zerados", os.getenv("ALERTA_CICLOS_ZERADOS", 3)))
        self.alerta_cooldown_horas = int(cfg.get("alerta_cooldown_horas", os.getenv("ALERTA_COOLDOWN_HORAS", 6)))

        self.pausado = False
        self.ultima_patrulha_utc = None
        self.ultima_duracao_seg = 0.0
        self.ultimo_total_coletado = 0

        self.inicializar_banco()

    def _conectar(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def inicializar_banco(self):
        conn = self._conectar()
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS enviados (
                id TEXT PRIMARY KEY,
                data_envio TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                preco REAL DEFAULT 0
            )
        """)
        for col_sql in (
            "ALTER TABLE enviados ADD COLUMN preco REAL DEFAULT 0",
            "ALTER TABLE enviados ADD COLUMN menor_preco REAL DEFAULT 0",
            "ALTER TABLE enviados ADD COLUMN loja TEXT DEFAULT ''",
            "ALTER TABLE enviados ADD COLUMN titulo TEXT DEFAULT ''",
            "ALTER TABLE enviados ADD COLUMN chave_titulo TEXT DEFAULT ''",
        ):
            try:
                cur.execute(col_sql)
            except sqlite3.OperationalError:
                pass

        cur.execute("""
            CREATE TABLE IF NOT EXISTS fila_envio (
                id_fila INTEGER PRIMARY KEY AUTOINCREMENT,
                identificador TEXT UNIQUE NOT NULL,
                loja TEXT NOT NULL,
                preco REAL DEFAULT 0,
                score REAL DEFAULT 0,
                payload_json TEXT NOT NULL,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status TEXT DEFAULT 'pendente',
                nicho TEXT DEFAULT 'geral',
                chave_titulo TEXT DEFAULT ''
            )
        """)
        for col_fila in (
            "ALTER TABLE fila_envio ADD COLUMN nicho TEXT DEFAULT 'geral'",
            "ALTER TABLE fila_envio ADD COLUMN chave_titulo TEXT DEFAULT ''",
        ):
            try:
                cur.execute(col_fila)
            except sqlite3.OperationalError:
                pass

        cur.execute("""
            CREATE TABLE IF NOT EXISTS saude_lojas (
                loja TEXT PRIMARY KEY,
                ultima_execucao TIMESTAMP,
                ultimo_sucesso TIMESTAMP,
                ultimos_itens INTEGER DEFAULT 0,
                ciclos_zerados INTEGER DEFAULT 0,
                total_coletado INTEGER DEFAULT 0,
                ultimo_erro TEXT DEFAULT '',
                ultimo_alerta TIMESTAMP
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS cupons_ativos (
                id_cupom INTEGER PRIMARY KEY AUTOINCREMENT,
                loja TEXT NOT NULL,
                codigo TEXT NOT NULL,
                tipo TEXT NOT NULL,
                valor REAL NOT NULL,
                minimo REAL DEFAULT 0,
                teto REAL DEFAULT 0,
                origem TEXT DEFAULT 'manual',
                expira_em TIMESTAMP,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(loja, codigo)
            )
        """)

        # Remove registros antigos de lojas desativadas (Netshoes, Banggood, Magalu)
        for termo in ("%netshoes%", "%banggood%", "%magalu%", "%magazine%"):
            cur.execute("DELETE FROM saude_lojas WHERE LOWER(loja) LIKE ?", (termo,))
            cur.execute("DELETE FROM fila_envio WHERE LOWER(loja) LIKE ? AND status = 'pendente'", (termo,))

        # Backfill de chave_titulo no histórico antigo (para já bloquear variações do que acabou de ser enviado!)
        cur.execute("SELECT id, loja, titulo FROM enviados WHERE (chave_titulo IS NULL OR chave_titulo = '') AND titulo != ''")
        for row in cur.fetchall():
            nicho_row = "feminino" if str(row["id"]).startswith("FEM::") else "geral"
            chave = gerar_chave_titulo(row["loja"], row["titulo"], nicho=nicho_row)
            if chave:
                cur.execute("UPDATE enviados SET chave_titulo = ? WHERE id = ?", (chave, row["id"]))

        # Revalida fila feminina pendente + deduplica variações (mesmo título/marca/loja) já acumuladas na fila
        cur.execute("SELECT id_fila, loja, score, payload_json, COALESCE(nicho, 'geral') AS nicho FROM fila_envio WHERE status = 'pendente' ORDER BY score DESC, id_fila ASC")
        chaves_vistas = set()
        for row in cur.fetchall():
            try:
                p = json.loads(row["payload_json"])
                nicho_r = row["nicho"]
                if nicho_r == "feminino":
                    ok, _, _ = classificar_oferta_feminina(p)
                    if not ok:
                        cur.execute("DELETE FROM fila_envio WHERE id_fila = ?", (row["id_fila"],))
                        continue
                chave = gerar_chave_titulo(row["loja"], p.get("nome", ""), nicho=nicho_r)
                if chave and chave in chaves_vistas:
                    cur.execute("DELETE FROM fila_envio WHERE id_fila = ?", (row["id_fila"],))
                    continue
                if chave:
                    chaves_vistas.add(chave)
                    cur.execute("UPDATE fila_envio SET chave_titulo = ? WHERE id_fila = ?", (chave, row["id_fila"]))
            except Exception:
                cur.execute("DELETE FROM fila_envio WHERE id_fila = ?", (row["id_fila"],))

        conn.commit()
        conn.close()

    # ------------------------------------------
    # 🕒 HORÁRIO SILENCIOSO
    # ------------------------------------------
    def esta_em_horario_silencioso(self, agora=None):
        if not self.silencio_ativo:
            return False
        if self.silencio_inicio == self.silencio_fim:
            return False
        hora = (agora or _agora_local(self.tz_offset_horas)).hour
        if self.silencio_inicio > self.silencio_fim:
            # Ex.: 23h até 07h (cruza meia-noite)
            return hora >= self.silencio_inicio or hora < self.silencio_fim
        return self.silencio_inicio <= hora < self.silencio_fim

    def hora_local_formatada(self):
        return _agora_local(self.tz_offset_horas).strftime("%d/%m %H:%M")

    # ------------------------------------------
    # 💾 HISTÓRICO DE PREÇOS E ANTI-REPETIÇÃO (UTC)
    # ------------------------------------------
    def avaliar_envio(self, identificador, preco_atual=0.0, chave_titulo=""):
        """Retorna (pode_enviar: bool, motivo: str, menor_preco_anterior: float).

        Deduplica tanto por ID/ASIN quanto por chave_titulo (evita reenviar o mesmo sapato/roupa
        em tamanhos/cores diferentes com ASINs distintos).
        """
        conn = self._conectar()
        cur = conn.cursor()
        cur.execute(
            "SELECT data_envio, preco, menor_preco FROM enviados WHERE id = ?",
            (identificador,),
        )
        row = cur.fetchone()
        encontrou_por_titulo = False

        if not row and chave_titulo:
            cur.execute(
                """
                SELECT data_envio, preco, menor_preco
                FROM enviados
                WHERE chave_titulo = ?
                ORDER BY data_envio DESC
                LIMIT 1
                """,
                (chave_titulo,),
            )
            row = cur.fetchone()
            encontrou_por_titulo = row is not None
        conn.close()

        if not row:
            return True, "nova", 0.0

        data_envio_str = row["data_envio"]
        preco_anterior = float(row["preco"] or 0.0)
        menor_anterior = float(row["menor_preco"] or preco_anterior or 0.0)

        if preco_atual > 0 and menor_anterior > 0 and preco_atual < (menor_anterior - 0.01):
            return True, "menor_preco_historico", menor_anterior

        if preco_atual > 0 and preco_anterior > 0 and preco_atual < (preco_anterior - 0.01):
            return True, "queda_preco", menor_anterior

        try:
            data_envio = datetime.strptime(str(data_envio_str).split(".")[0], "%Y-%m-%d %H:%M:%S")
            if _agora_utc_naive() - data_envio >= timedelta(days=self.dias_para_reenvio):
                return True, "repescagem", menor_anterior
        except Exception:
            pass

        return False, ("duplicada_variacao" if encontrou_por_titulo else "duplicada"), menor_anterior

    def pode_enviar(self, identificador, preco_atual=0.0, chave_titulo=""):
        pode, _, _ = self.avaliar_envio(identificador, preco_atual, chave_titulo=chave_titulo)
        return pode

    def marcar_como_enviado(self, identificador, preco_atual=0.0, loja="", titulo="", chave_titulo=""):
        if not chave_titulo and titulo:
            nicho_id = "feminino" if str(identificador).startswith("FEM::") else "geral"
            chave_titulo = gerar_chave_titulo(loja, titulo, nicho=nicho_id)
        conn = self._conectar()
        cur = conn.cursor()
        cur.execute("SELECT menor_preco, preco FROM enviados WHERE id = ?", (identificador,))
        row = cur.fetchone()
        menor_novo = float(preco_atual or 0.0)
        if row:
            anteriores = [v for v in (row["menor_preco"], row["preco"]) if v and v > 0]
            if anteriores:
                menor_antigo = min(anteriores)
                if menor_novo <= 0 or menor_antigo < menor_novo:
                    menor_novo = menor_antigo
        try:
            cur.execute(
                """
                INSERT INTO enviados (id, data_envio, preco, menor_preco, loja, titulo, chave_titulo)
                VALUES (?, CURRENT_TIMESTAMP, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    data_envio = CURRENT_TIMESTAMP,
                    preco = excluded.preco,
                    menor_preco = excluded.menor_preco,
                    loja = COALESCE(NULLIF(excluded.loja, ''), enviados.loja),
                    titulo = COALESCE(NULLIF(excluded.titulo, ''), enviados.titulo),
                    chave_titulo = COALESCE(NULLIF(excluded.chave_titulo, ''), enviados.chave_titulo)
                """,
                (
                    identificador,
                    float(preco_atual or 0.0),
                    menor_novo,
                    loja or "",
                    (titulo or "")[:120],
                    chave_titulo or "",
                ),
            )
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------
    # 🎯 FILTRO DE OFERTA REAL & SCORE DE CONVERSÃO
    # ------------------------------------------
    def pontuar_e_validar(self, promo, identificador):
        """Valida se a promoção é real (sem descontos fabricados) e atribui score de prioridade.

        Retorna (aprovada: bool, motivo_rejeicao_ou_envio: str, promo_enriquecida: dict).
        """
        promo = dict(promo)
        is_cupom = bool(promo.get("is_cupom_puro", False))
        preco_atual = limpar_preco_valor(promo.get("novo", 0))
        nicho = promo.get("nicho") or ("feminino" if str(identificador).startswith("FEM::") else "geral")
        chave_titulo = "" if is_cupom else gerar_chave_titulo(promo.get("loja", ""), promo.get("nome", ""), nicho=nicho)

        pode, motivo, menor_anterior = self.avaliar_envio(identificador, preco_atual, chave_titulo=chave_titulo)
        if not pode:
            return False, motivo, promo

        if is_cupom:
            score = 65.0
            cupom_txt = (promo.get("cupom") or "").strip()
            if cupom_txt and cupom_txt != "Aplicado no Link!":
                score += 15.0
            promo["score"] = round(score, 1)
            promo["motivo_envio"] = motivo
            return True, motivo, promo

        if preco_atual <= 0:
            return False, "preco_invalido", promo

        porcentagem = int(promo.get("porcentagem", 0) or 0)
        desconto_artificial = bool(promo.get("desconto_artificial", False))
        origem_curada = bool(promo.get("origem_curada", False))

        # Bloqueia descontos "inventados" (exceto ofertas curadas com aviso limpo ou queda real no SQLite)
        if desconto_artificial and self.rejeitar_desconto_artificial:
            if motivo in ("menor_preco_historico", "queda_preco"):
                # Caiu de verdade em relação ao histórico do banco!
                if menor_anterior > preco_atual:
                    porcentagem = max(1, round(((menor_anterior - preco_atual) / menor_anterior) * 100))
                    promo["antigo"] = fmt_brl(menor_anterior)
                    promo["porcentagem"] = porcentagem
                    promo["desconto_artificial"] = False
            elif origem_curada:
                # Oferta curada (ex.: Promobit sem preço "De"): aceita sem inventar preço antigo falso
                promo["antigo"] = None
                promo["porcentagem"] = 0
                porcentagem = 0
            else:
                return False, "desconto_artificial", promo

        if not origem_curada and porcentagem < self.desconto_minimo:
            if motivo not in ("menor_preco_historico", "queda_preco"):
                return False, "desconto_abaixo_minimo", promo

        if porcentagem > self.desconto_suspeito:
            return False, "desconto_suspeito", promo

        score = float(min(porcentagem, 70))
        if origem_curada and porcentagem == 0:
            score = 35.0
        if motivo == "menor_preco_historico":
            score += 25.0
            promo["menor_preco_historico"] = True
        elif motivo == "queda_preco":
            score += 15.0
        if promo.get("cupom") and promo.get("cupom") != "Ver na página!":
            score += 10.0
        if promo.get("marca_destaque"):
            score += 15.0
        img = promo.get("imagem_url") or ""
        if img.startswith("http") and "placeholder.com" not in img:
            score += 5.0

        promo["score"] = round(min(score, 100.0), 1)
        promo["motivo_envio"] = motivo
        return True, motivo, promo

    # ------------------------------------------
    # 📥 FILA CADENCIADA PERSISTENTE
    # ------------------------------------------
    def limpar_fila_expirada(self):
        conn = self._conectar()
        cur = conn.cursor()
        limite = (_agora_utc_naive() - timedelta(hours=self.ttl_fila_horas)).strftime("%Y-%m-%d %H:%M:%S")
        cur.execute(
            "DELETE FROM fila_envio WHERE status = 'pendente' AND criado_em < ?",
            (limite,),
        )
        removidos = cur.rowcount
        conn.commit()
        conn.close()
        return removidos

    def enfileirar(self, promocoes_com_id, nicho="geral"):
        """Recebe lista de tuplas (identificador, promo_dict). Retorna contagem de novas enfileiradas."""
        self.limpar_fila_expirada()
        conn = self._conectar()
        cur = conn.cursor()
        adicionadas = 0
        descartadas = {}
        nicho = (nicho or "geral").strip().lower()

        for ident_bruto, promo in promocoes_com_id:
            identificador = f"FEM::{ident_bruto}" if nicho == "feminino" and not str(ident_bruto).startswith("FEM::") else ident_bruto
            promo_com_nicho = dict(promo)
            promo_com_nicho["nicho"] = nicho

            aprovada, motivo, promo_ok = self.pontuar_e_validar(promo_com_nicho, identificador)
            if not aprovada:
                descartadas[motivo] = descartadas.get(motivo, 0) + 1
                continue

            preco = limpar_preco_valor(promo_ok.get("novo", 0))
            score = float(promo_ok.get("score", 0.0))
            payload = json.dumps(promo_ok, ensure_ascii=False)
            chave_titulo = (
                ""
                if promo_ok.get("is_cupom_puro")
                else gerar_chave_titulo(promo_ok.get("loja", ""), promo_ok.get("nome", ""), nicho=nicho)
            )

            cur.execute("SELECT id_fila, score, preco FROM fila_envio WHERE identificador = ? AND status = 'pendente'", (identificador,))
            existente = cur.fetchone()
            if not existente and chave_titulo:
                cur.execute(
                    "SELECT id_fila, score, preco FROM fila_envio WHERE chave_titulo = ? AND status = 'pendente' LIMIT 1",
                    (chave_titulo,),
                )
                existente = cur.fetchone()

            if existente:
                # Se já há o mesmo produto (mesmo em outro tamanho/ASIN) na fila, só substitui se for mais barato ou maior score
                preco_ant = float(existente["preco"] or 0)
                melhor_preco = preco > 0 and preco_ant > 0 and preco < (preco_ant - 0.01)
                if melhor_preco or score > float(existente["score"] or 0):
                    cur.execute(
                        "UPDATE fila_envio SET payload_json = ?, score = ?, preco = ?, nicho = ?, chave_titulo = ?, criado_em = CURRENT_TIMESTAMP WHERE id_fila = ?",
                        (payload, score, preco, nicho, chave_titulo, existente["id_fila"]),
                    )
                else:
                    descartadas["duplicada_fila"] = descartadas.get("duplicada_fila", 0) + 1
                continue

            cur.execute(
                """
                INSERT INTO fila_envio (identificador, loja, preco, score, payload_json, status, nicho, chave_titulo)
                VALUES (?, ?, ?, ?, ?, 'pendente', ?, ?)
                ON CONFLICT(identificador) DO UPDATE SET
                    loja = excluded.loja,
                    preco = excluded.preco,
                    score = excluded.score,
                    payload_json = excluded.payload_json,
                    nicho = excluded.nicho,
                    chave_titulo = excluded.chave_titulo,
                    criado_em = CURRENT_TIMESTAMP,
                    status = 'pendente'
                """,
                (identificador, promo_ok.get("loja", ""), preco, score, payload, nicho, chave_titulo),
            )
            adicionadas += 1

        conn.commit()
        conn.close()
        return adicionadas, descartadas

    def retirar_proximos_da_fila(self, limite=1, nicho="geral"):
        """Retorna até `limite` itens pendentes de maior score para o nicho informado."""
        self.limpar_fila_expirada()
        conn = self._conectar()
        cur = conn.cursor()
        nicho = (nicho or "geral").strip().lower()
        cur.execute(
            """
            SELECT id_fila, identificador, loja, preco, score, payload_json, COALESCE(nicho, 'geral') AS nicho
            FROM fila_envio
            WHERE status = 'pendente' AND COALESCE(nicho, 'geral') = ?
            ORDER BY score DESC, criado_em ASC
            LIMIT ?
            """,
            (nicho, max(int(limite), 1) * 3),
        )
        rows = cur.fetchall()
        conn.close()

        selecionados = []
        lojas_usadas = set()
        restantes = []

        for r in rows:
            item = {
                "id_fila": r["id_fila"],
                "identificador": r["identificador"],
                "loja": r["loja"],
                "preco": r["preco"],
                "score": r["score"],
                "nicho": r["nicho"],
                "promo": json.loads(r["payload_json"]),
            }
            if r["loja"] not in lojas_usadas and len(selecionados) < limite:
                selecionados.append(item)
                lojas_usadas.add(r["loja"])
            else:
                restantes.append(item)

        while len(selecionados) < limite and restantes:
            selecionados.append(restantes.pop(0))

        return selecionados

    def concluir_item_fila(self, id_fila, enviado=True):
        conn = self._conectar()
        cur = conn.cursor()
        if enviado:
            cur.execute("DELETE FROM fila_envio WHERE id_fila = ?", (id_fila,))
        else:
            cur.execute("UPDATE fila_envio SET status = 'erro' WHERE id_fila = ?", (id_fila,))
        conn.commit()
        conn.close()

    def limpar_fila(self):
        conn = self._conectar()
        cur = conn.cursor()
        cur.execute("DELETE FROM fila_envio WHERE status = 'pendente'")
        qtd = cur.rowcount
        conn.commit()
        conn.close()
        return qtd

    def listar_fila(self, limite=10, nicho=None):
        self.limpar_fila_expirada()
        conn = self._conectar()
        cur = conn.cursor()
        if nicho:
            cur.execute(
                "SELECT COUNT(*) AS total FROM fila_envio WHERE status = 'pendente' AND COALESCE(nicho, 'geral') = ?",
                (nicho,),
            )
            total = int(cur.fetchone()["total"])
            cur.execute(
                """
                SELECT loja, score, preco, payload_json, COALESCE(nicho, 'geral') AS nicho
                FROM fila_envio
                WHERE status = 'pendente' AND COALESCE(nicho, 'geral') = ?
                ORDER BY score DESC, criado_em ASC
                LIMIT ?
                """,
                (nicho, limite),
            )
        else:
            cur.execute("SELECT COUNT(*) AS total FROM fila_envio WHERE status = 'pendente'")
            total = int(cur.fetchone()["total"])
            cur.execute(
                """
                SELECT loja, score, preco, payload_json, COALESCE(nicho, 'geral') AS nicho
                FROM fila_envio
                WHERE status = 'pendente'
                ORDER BY score DESC, criado_em ASC
                LIMIT ?
                """,
                (limite,),
            )
        itens = []
        for r in cur.fetchall():
            p = json.loads(r["payload_json"])
            itens.append({
                "loja": r["loja"],
                "score": r["score"],
                "nicho": r["nicho"],
                "novo": p.get("novo", "N/A"),
                "porcentagem": p.get("porcentagem", 0),
                "nome": p.get("nome", ""),
                "marca": p.get("marca_destaque"),
            })
        conn.close()
        return total, itens

    # ------------------------------------------
    # 🩺 SAÚDE DAS LOJAS & ALERTAS AUTOMÁTICOS
    # ------------------------------------------
    def registrar_resultado_loja(self, loja, quantidade, erro=""):
        """Atualiza métricas da loja e retorna mensagem de alerta se atingiu limite de ciclos zerados."""
        agora_str = _agora_utc_naive().strftime("%Y-%m-%d %H:%M:%S")
        conn = self._conectar()
        cur = conn.cursor()
        cur.execute("SELECT * FROM saude_lojas WHERE loja = ?", (loja,))
        row = cur.fetchone()

        alerta_msg = None
        if row:
            ciclos_zerados = 0 if (quantidade > 0 and not erro) else int(row["ciclos_zerados"] or 0) + 1
            total_coletado = int(row["total_coletado"] or 0) + int(quantidade)
            ultimo_sucesso = agora_str if quantidade > 0 else row["ultimo_sucesso"]
            ultimo_alerta = row["ultimo_alerta"]
        else:
            ciclos_zerados = 0 if (quantidade > 0 and not erro) else 1
            total_coletado = int(quantidade)
            ultimo_sucesso = agora_str if quantidade > 0 else None
            ultimo_alerta = None

        deve_alertar = False
        if ciclos_zerados >= self.alerta_ciclos_zerados:
            if not ultimo_alerta:
                deve_alertar = True
            else:
                try:
                    dt_alerta = datetime.strptime(str(ultimo_alerta).split(".")[0], "%Y-%m-%d %H:%M:%S")
                    if _agora_utc_naive() - dt_alerta >= timedelta(hours=self.alerta_cooldown_horas):
                        deve_alertar = True
                except Exception:
                    deve_alertar = True

        if deve_alertar:
            ultimo_alerta = agora_str
            motivo_txt = f" | Motivo: {erro}" if erro else " | 0 ofertas encontradas (possível bloqueio ou mudança de layout)"
            alerta_msg = (
                f"⚠️ ALERTA DE SAÚDE [{loja}]: {ciclos_zerados} ciclos seguidos sem coletar ofertas"
                f"{motivo_txt}"
            )

        cur.execute(
            """
            INSERT INTO saude_lojas (
                loja, ultima_execucao, ultimo_sucesso, ultimos_itens,
                ciclos_zerados, total_coletado, ultimo_erro, ultimo_alerta
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(loja) DO UPDATE SET
                ultima_execucao = excluded.ultima_execucao,
                ultimo_sucesso = excluded.ultimo_sucesso,
                ultimos_itens = excluded.ultimos_itens,
                ciclos_zerados = excluded.ciclos_zerados,
                total_coletado = excluded.total_coletado,
                ultimo_erro = excluded.ultimo_erro,
                ultimo_alerta = excluded.ultimo_alerta
            """,
            (loja, agora_str, ultimo_sucesso, int(quantidade), ciclos_zerados, total_coletado, (erro or "")[:240], ultimo_alerta),
        )
        conn.commit()
        conn.close()
        return alerta_msg

    def obter_relatorio_saude(self):
        conn = self._conectar()
        cur = conn.cursor()
        cur.execute("SELECT * FROM saude_lojas ORDER BY ciclos_zerados DESC, loja ASC")
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return rows

    def formatar_status_texto(self):
        total_geral, _ = self.listar_fila(limite=1, nicho="geral")
        total_fem, _ = self.listar_fila(limite=1, nicho="feminino")
        saude = self.obter_relatorio_saude()
        lojas_ok = sum(1 for r in saude if (r.get("ciclos_zerados") or 0) == 0)
        lojas_alerta = sum(1 for r in saude if (r.get("ciclos_zerados") or 0) >= self.alerta_ciclos_zerados)
        estado = "⏸️ PAUSADO" if self.pausado else "🟢 ATIVO"
        silencio = "🌙 SIM (disparos retidos)" if self.esta_em_horario_silencioso() else "☀️ NÃO"
        ultima = (
            f"{self.ultima_patrulha_utc.strftime('%H:%M:%S')} UTC ({self.ultima_duracao_seg:.0f}s, {self.ultimo_total_coletado} coletadas)"
            if self.ultima_patrulha_utc
            else "Ainda não executada"
        )
        return (
            f"📊 STATUS DO PROMOBOT\n"
            f"• Estado: {estado}\n"
            f"• Hora local (UTC{self.tz_offset_horas:+d}): {self.hora_local_formatada()}\n"
            f"• Horário silencioso ({self.silencio_inicio:02d}h-{self.silencio_fim:02d}h): {silencio}\n"
            f"• Fila Geral (Caçador): {total_geral} oferta(s)\n"
            f"• Fila Feminino (Caçadora): {total_fem} oferta(s)\n"
            f"• Saúde das lojas: {lojas_ok} OK | {lojas_alerta} em alerta | {len(saude)} monitoradas\n"
            f"• Última patrulha: {ultima}"
        )

    def formatar_saude_texto(self):
        saude = self.obter_relatorio_saude()
        if not saude:
            return "🩺 Nenhuma coleta registrada ainda. Aguarde a primeira patrulha ou use /forcar."
        linhas = ["🩺 SAÚDE DAS LOJAS"]
        for r in saude:
            z = int(r.get("ciclos_zerados") or 0)
            icone = "🔴" if z >= self.alerta_ciclos_zerados else ("🟡" if z > 0 else "🟢")
            erro = f" — {r['ultimo_erro'][:70]}" if r.get("ultimo_erro") else ""
            linhas.append(
                f"{icone} {r['loja']}: última={r['ultimos_itens']} | zerados={z} | total={r['total_coletado']}{erro}"
            )
        return "\n".join(linhas)

    def formatar_fila_texto(self, limite=6):
        total_g, itens_g = self.listar_fila(limite=limite, nicho="geral")
        total_f, itens_f = self.listar_fila(limite=limite, nicho="feminino")
        if total_g == 0 and total_f == 0:
            return "📭 Ambas as filas estão vazias no momento."
        linhas = []
        if total_g > 0:
            linhas.append(f"📥 FILA GERAL ({total_g} pendente(s), top {len(itens_g)}):")
            for idx, it in enumerate(itens_g, 1):
                desc_txt = f" ({it['porcentagem']}% OFF)" if it["porcentagem"] else ""
                linhas.append(f"{idx}. [{it['loja']}] Score {it['score']} | {it['novo']}{desc_txt} — {it['nome'][:42]}")
        if total_f > 0:
            if linhas:
                linhas.append("")
            linhas.append(f"💄 FILA CAÇADORA FEMININO ({total_f} pendente(s), top {len(itens_f)}):")
            for idx, it in enumerate(itens_f, 1):
                desc_txt = f" ({it['porcentagem']}% OFF)" if it["porcentagem"] else ""
                marca_txt = f" ✨{it['marca']}" if it.get("marca") else ""
                linhas.append(f"{idx}. [{it['loja']}{marca_txt}] Score {it['score']} | {it['novo']}{desc_txt} — {it['nome'][:38]}")
        return "\n".join(linhas)

    # ------------------------------------------
    # 🎟️ MOTOR DE CUPONS EMBUTIDOS NAS OFERTAS
    # ------------------------------------------
    def limpar_cupons_expirados(self):
        conn = self._conectar()
        cur = conn.cursor()
        agora_str = _agora_utc_naive().strftime("%Y-%m-%d %H:%M:%S")
        cur.execute(
            "DELETE FROM cupons_ativos WHERE expira_em IS NOT NULL AND expira_em < ?",
            (agora_str,),
        )
        removidos = cur.rowcount
        conn.commit()
        conn.close()
        return removidos

    def salvar_cupom(self, loja, codigo, tipo, valor, minimo=0.0, teto=0.0, origem="manual", validade_horas=None):
        loja_key = normalizar_chave_loja(loja)
        codigo_limpo = re.sub(r"\s+", "", str(codigo or "")).upper()
        if not loja_key or len(codigo_limpo) < 3 or len(codigo_limpo) > 28:
            raise ValueError("Loja ou código de cupom inválido.")
        if tipo not in ("percentual", "fixo"):
            raise ValueError("Tipo de desconto deve ser 'percentual' ou 'fixo'.")
        valor_f = float(valor)
        if tipo == "percentual" and not (1 <= valor_f <= 80):
            raise ValueError("Desconto percentual deve estar entre 1% e 80%.")
        if tipo == "fixo" and valor_f <= 0:
            raise ValueError("Desconto fixo deve ser maior que zero.")

        expira_str = None
        if validade_horas is not None and float(validade_horas) > 0:
            expira_str = (_agora_utc_naive() + timedelta(hours=float(validade_horas))).strftime("%Y-%m-%d %H:%M:%S")
        elif origem != "manual":
            # Cupons automáticos (Promobit/Awin sem data) expiram em 48h para não ficarem vencidos
            expira_str = (_agora_utc_naive() + timedelta(hours=48)).strftime("%Y-%m-%d %H:%M:%S")

        conn = self._conectar()
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO cupons_ativos (loja, codigo, tipo, valor, minimo, teto, origem, expira_em)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(loja, codigo) DO UPDATE SET
                tipo = excluded.tipo,
                valor = excluded.valor,
                minimo = excluded.minimo,
                teto = excluded.teto,
                origem = excluded.origem,
                expira_em = excluded.expira_em,
                criado_em = CURRENT_TIMESTAMP
            """,
            (loja_key, codigo_limpo, tipo, valor_f, float(minimo or 0.0), float(teto or 0.0), origem, expira_str),
        )
        conn.commit()
        conn.close()
        return {"loja": loja_key, "codigo": codigo_limpo, "tipo": tipo, "valor": valor_f, "minimo": float(minimo or 0.0)}

    def remover_cupom(self, id_ou_codigo):
        termo = str(id_ou_codigo or "").strip()
        conn = self._conectar()
        cur = conn.cursor()
        if termo.isdigit():
            cur.execute("DELETE FROM cupons_ativos WHERE id_cupom = ?", (int(termo),))
        else:
            cur.execute("DELETE FROM cupons_ativos WHERE UPPER(codigo) = ?", (termo.upper(),))
        qtd = cur.rowcount
        conn.commit()
        conn.close()
        return qtd

    def listar_cupons(self, loja=None):
        self.limpar_cupons_expirados()
        conn = self._conectar()
        cur = conn.cursor()
        if loja:
            cur.execute(
                "SELECT * FROM cupons_ativos WHERE loja = ? ORDER BY origem = 'manual' DESC, valor DESC",
                (normalizar_chave_loja(loja),),
            )
        else:
            cur.execute("SELECT * FROM cupons_ativos ORDER BY loja ASC, valor DESC")
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return rows

    def formatar_cupons_texto(self):
        cupons = self.listar_cupons()
        if not cupons:
            return "🎟️ Nenhum cupom ativo cadastrado.\nUse /cupom_add (Discord) ou /cupom add <loja> <codigo> <desconto> [minimo] (Telegram)."
        linhas = [f"🎟️ CUPONS ATIVOS EMBUTIDOS ({len(cupons)}):"]
        for c in cupons:
            desc_str = f"{c['valor']:.0f}%" if c["tipo"] == "percentual" else fmt_brl(c["valor"])
            min_str = f" (mín {fmt_brl(c['minimo'])})" if (c.get("minimo") or 0) > 0 else ""
            linhas.append(f"#{c['id_cupom']} [{c['loja'].upper()}] {c['codigo']} -> -{desc_str}{min_str} ({c['origem']})")
        return "\n".join(linhas)

    def aplicar_melhor_cupom(self, promo):
        """Aplica o melhor cupom ativo da loja diretamente sobre o preço da oferta (estilo DICADAJUH).

        Se houver cupom aplicável, recalcula o preço final ('novo'), preserva/define 'antigo',
        atualiza 'porcentagem', define 'cupom' com o código e limpa 'desconto_artificial'.
        """
        if not promo or promo.get("is_cupom_puro"):
            return promo

        preco_base = limpar_preco_valor(promo.get("novo", 0))
        if preco_base <= 0:
            return promo

        # Não sobrescreve se o card já trouxe um cupom próprio com código explícito
        cupom_existente = (promo.get("cupom") or "").strip()
        if cupom_existente and "marque no site" not in cupom_existente.lower() and cupom_existente != "Ver na página!":
            return promo

        cupons = self.listar_cupons(loja=promo.get("loja", ""))
        if not cupons:
            return promo

        melhor_preco = preco_base
        melhor_cupom = None

        for c in cupons:
            minimo = float(c.get("minimo") or 0.0)
            if minimo > 0 and preco_base < minimo:
                continue
            if c["tipo"] == "percentual":
                desconto = preco_base * (float(c["valor"]) / 100.0)
                teto = float(c.get("teto") or 0.0)
                if teto > 0:
                    desconto = min(desconto, teto)
            else:
                desconto = float(c["valor"])
                # Evita aplicar cupom fixo de R$ 100 em produto de R$ 105 por engano
                if desconto >= preco_base * 0.85:
                    continue

            preco_final = round(preco_base - desconto, 2)
            if preco_final > 0 and preco_final < melhor_preco - 0.99:
                melhor_preco = preco_final
                melhor_cupom = c

        if not melhor_cupom:
            return promo

        promo_novo = dict(promo)
        p_antigo_atual = limpar_preco_valor(promo_novo.get("antigo", 0))
        p_ref = max(p_antigo_atual, preco_base)
        pct_total = int(round(((p_ref - melhor_preco) / p_ref) * 100)) if p_ref > melhor_preco else 0

        promo_novo["antigo"] = fmt_brl(p_ref)
        promo_novo["novo"] = fmt_brl(melhor_preco)
        promo_novo["porcentagem"] = pct_total
        promo_novo["cupom"] = melhor_cupom["codigo"]
        promo_novo["desconto_artificial"] = False
        promo_novo["cupom_embutido"] = True
        return promo_novo
