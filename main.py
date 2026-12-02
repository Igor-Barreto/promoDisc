# -*- coding: utf-8 -*-
"""
PromoBot (PromoDisc) — Motor de Ofertas, Conversão e Gestão.

Recursos:
  - Scrapers corrigidos com diagnóstico por loja (Shopee API, ML, Amazon, KaBuM, AliExpress, Promobit e Cupons)
  - Auto-detecção da versão do Chrome e Shopee independente do Selenium
  - Injeção de afiliado corrigida em todas as lojas (incluindo Promobit e Shopee)
  - Fila cadenciada persistente no SQLite + score de qualidade + filtro anti-desconto artificial
  - Horário silencioso configurável + histórico de menor preço
  - Comandos de gestão via Discord (Slash Commands) e Telegram (/status, /saude, /fila, /pausar, /retomar, /forcar, /testar, /ajuda)
  - Alertas automáticos de saúde quando uma loja zera por ciclos consecutivos
"""
import asyncio
import base64
import hashlib
import html as htmllib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time as t
import urllib.parse
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv
from PIL import Image
import requests
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
import undetected_chromedriver as uc

from gestao import (
    GestorPromoBot,
    classificar_oferta_feminina,
    extrair_regra_desconto_texto,
    fmt_brl,
    gerar_chave_titulo,
    limpar_preco_valor,
    normalizar_chave_loja,
)

try:
    import anthropic
except ImportError:
    anthropic = None

load_dotenv()

# ==========================================
# ⚙️ CONFIGURAÇÕES GERAIS E AMBIENTE
# ==========================================
BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN")
DISCORD_CHANNEL_ID = int(os.getenv("DISCORD_CHANNEL_ID", 0) or 0)
DISCORD_CHANNEL_ID_RAFAEL = int(os.getenv("DISCORD_CHANNEL_ID_RAFAEL", 0) or 0)
DISCORD_ALERT_CHANNEL_ID = int(os.getenv("DISCORD_ALERT_CHANNEL_ID", 0) or 0)

TOKEN_TELEGRAM = os.getenv("TOKEN_TELEGRAM", "").strip()
CHAT_ID = os.getenv("CHAT_ID", "").strip()
TELEGRAM_ADMIN_CHAT_ID = os.getenv("TELEGRAM_ADMIN_CHAT_ID", "").strip()

INTERVALO_BUSCA = int(os.getenv("INTERVALO_BUSCA_MINUTOS", 35))
INTERVALO_DISPARO = int(os.getenv("INTERVALO_DISPARO_MINUTOS", 2))
OFERTAS_POR_DISPARO = int(os.getenv("OFERTAS_POR_DISPARO", 2))
DESCONTO_MINIMO = int(os.getenv("DESCONTO_MINIMO_PERCENTUAL", 10))
DIAS_PARA_REENVIO = int(os.getenv("DIAS_PARA_REENVIO", 2))

# --- Nicho Feminino (CAÇADORA DE OFERTAS 001) ---
FEMININO_ATIVO = os.getenv("FEMININO_ATIVO", "1") == "1"
FEMININO_PRECO_MINIMO = float(os.getenv("FEMININO_PRECO_MINIMO", 19.90))
FEMININO_OFERTAS_POR_DISPARO = int(os.getenv("FEMININO_OFERTAS_POR_DISPARO", 1))
WPP_GRUPO_FEMININO_NOME = os.getenv("WPP_GRUPO_FEMININO_NOME", "CAÇADORA DE OFERTAS 001").strip()
LINK_GRUPO_WHATSAPP_FEMININO = os.getenv(
    "LINK_GRUPO_WHATSAPP_FEMININO",
    "https://chat.whatsapp.com/LsUIm7im58U7kCw79m6Uyu?s=cl&p=a&iam=2",
)
WPP_DESTINOS_FEMININO = [
    d.strip()
    for d in os.getenv("WPP_DESTINOS_FEMININO", "").split(",")
    if d.strip()
]

SHOPEE_ENDPOINT_PADRAO = "https://open-api.affiliate.shopee.com.br/graphql"


def normalizar_shopee_endpoint(url):
    url = (url or "").strip()
    if not url:
        return SHOPEE_ENDPOINT_PADRAO
    if "/v2/api/graphql" in url:
        corrigido = url.replace("/v2/api/graphql", "/graphql")
        print(f"ℹ️ SHOPEE_API_ENDPOINT corrigido automaticamente: {url} -> {corrigido}")
        return corrigido
    return url


SHOPEE_MAX_OFERTAS = int(os.getenv("SHOPEE_MAX_OFERTAS", 15))
SHOPEE_PRECO_MINIMO = float(os.getenv("SHOPEE_PRECO_MINIMO", 15.0))
SHOPEE_DESCONTO_MINIMO = int(os.getenv("SHOPEE_DESCONTO_MINIMO", 20))
SHOPEE_API_ENDPOINT = normalizar_shopee_endpoint(os.getenv("SHOPEE_API_ENDPOINT", SHOPEE_ENDPOINT_PADRAO))
AMAZON_CEP = os.getenv("AMAZON_CEP", "01310-100").strip()

MAX_PROMOBIT_POR_LOJA = int(os.getenv("MAX_PROMOBIT_POR_LOJA", 5))
DEBUG_SCREENSHOTS = os.getenv("DEBUG_SCREENSHOTS", "0") == "1"
CONVITE_INTERVALO_HORAS = int(os.getenv("CONVITE_INTERVALO_HORAS", 2))
POSTAR_CUPOM_PURO = os.getenv("POSTAR_CUPOM_PURO", "0") == "1"

# --- Awin (MIDs aprovados + API opcional de cupons) ---
AWIN_API_TOKEN = os.getenv("AWIN_API_TOKEN", "").strip()
AWIN_MIDS = {
    "kabum": os.getenv("AWIN_KABUM_MID", "17729").strip(),
    "nike": os.getenv("AWIN_NIKE_MID", "17652").strip(),
    "havaianas": os.getenv("AWIN_HAVAIANAS_MID", "119883").strip(),
    "riachuelo": os.getenv("AWIN_RIACHUELO_MID", "86587").strip(),
    "cea": os.getenv("AWIN_CEA_MID", "17648").strip(),
}

LINK_GRUPO_WHATSAPP = os.getenv("LINK_GRUPO_WHATSAPP", "https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi")
LINK_CANAL_WHATSAPP = os.getenv("LINK_CANAL_WHATSAPP", "https://whatsapp.com/channel/0029Vb8fFxKLSmbU1tYdvO2f")
LINK_GRUPO_TELEGRAM = os.getenv("LINK_GRUPO_TELEGRAM", "https://t.me/little_promoo")

# WhatsApp (Uazapi) — configure no .env (nunca deixe token fixo no código!)
UAZAPI_URL = os.getenv("UAZAPI_URL", "https://promobotigor.uazapi.com").rstrip("/")
UAZAPI_TOKEN = os.getenv("UAZAPI_TOKEN", "").strip()
WPP_DESTINOS = [
    d.strip()
    for d in os.getenv(
        "WPP_DESTINOS",
        "120363427958595914@g.us,120363410769611518@newsletter",
    ).split(",")
    if d.strip()
]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "promocoes_enviadas.db")
COOKIES_PATH = os.path.join(BASE_DIR, "cookies_twitter.json")
COOKIES_ML_PATH = os.path.join(BASE_DIR, "cookies_ml.json")
COOKIES_ALI_PATH = os.path.join(BASE_DIR, "cookies_ali.json")

gestor = GestorPromoBot(DB_PATH)


def inicializar_banco():
    gestor.inicializar_banco()


def pode_enviar(identificador, preco_atual=0.0):
    return gestor.pode_enviar(identificador, preco_atual)


def marcar_como_enviado(identificador, preco_atual=0.0, loja="", titulo=""):
    gestor.marcar_como_enviado(identificador, preco_atual, loja=loja, titulo=titulo)


# ==========================================
# 🛠️ UTILITÁRIOS E MOTOR (DRIVER)
# ==========================================
def limpar_preco(texto):
    return limpar_preco_valor(texto)


def truncar(texto, limite=60):
    texto = re.sub(r"\s+", " ", str(texto or "")).strip()
    return texto if len(texto) <= limite else texto[:limite].rstrip() + "..."


def otimizar_imagem(url, loja):
    if not url:
        return url
    loja_normalizada = re.sub(r"[^a-z0-9]", "", str(loja).lower())
    try:
        if "i.promobit.com.br" in url:
            return re.sub(r"(i\.promobit\.com\.br)/\d+/", r"\1/900/", url, count=1)
        if "amazon" in loja_normalizada:
            return re.sub(r"\._.+?(?=\.[a-zA-Z]+$)", "", url)
        if "kabum" in loja_normalizada:
            return re.sub(r"/(tiny|small|medium|large)/", "/xlarge/", url)
        if "mercadolivre" in loja_normalizada or loja_normalizada == "ml":
            return re.sub(r"-[A-Z]\.(jpg|webp|png)$", r"-O.\1", url)
        if "aliexpress" in loja_normalizada or "ali" in loja_normalizada:
            return re.sub(r"_[0-9]+x[0-9]+.*$", "", url)
        if "shopee" in loja_normalizada and url.endswith("_tn"):
            return url[:-3]
    except Exception:
        pass
    return url


def detectar_versao_chrome():
    """Detecta automaticamente a major version do Chrome instalado na máquina/VPS."""
    env_ver = os.getenv("CHROME_VERSION_MAIN", "").strip()
    if env_ver.isdigit():
        return int(env_ver)

    candidatos = [
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
    ]
    for bin_name in candidatos:
        exe = shutil.which(bin_name)
        if not exe:
            continue
        try:
            res = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5)
            m = re.search(r"(\d+)\.\d+\.\d+", res.stdout + " " + res.stderr)
            if m:
                return int(m.group(1))
        except Exception:
            continue
    return None


def configurar_driver_unico(usar_perfil_wpp=False):
    options = uc.ChromeOptions()
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--lang=pt-BR")
    options.add_argument("--accept-lang=pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7")
    options.add_argument("--window-size=1920,1080")

    if usar_perfil_wpp:
        options.add_argument(f"--user-data-dir={os.path.join(BASE_DIR, 'perfil_wpp')}")

    proxy = os.getenv("PROXY_BRASIL", "").strip()
    if proxy:
        options.add_argument(f"--proxy-server={proxy}")

    headless = os.getenv("CHROME_HEADLESS", "0") == "1"
    versao = detectar_versao_chrome()

    try:
        kwargs = {"options": options, "headless": headless}
        if versao:
            kwargs["version_main"] = versao
        driver = uc.Chrome(**kwargs)
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": "Object.defineProperty(navigator, 'webdriver', { get: () => undefined })"},
        )
        print(f"🚗 Chrome iniciado (version_main={versao or 'auto'}, headless={headless}).")
        return driver
    except Exception as e:
        print(f"🚨 ERRO GRAVE AO LIGAR O CHROME (version_main={versao}): {e}")
        return None


def carregar_pagina(driver, url, timeout=25):
    try:
        driver.set_page_load_timeout(timeout)
        driver.get(url)
        return True
    except TimeoutException:
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass
        return True
    except Exception as e:
        print(f"⚠️ Erro ao abrir {url[:70]}: {e}")
        return False


def rolar_pagina(driver, passos=3, pausa=1.5):
    for i in range(1, passos + 1):
        try:
            driver.execute_script(
                "window.scrollTo(0, document.body.scrollHeight / arguments[0] * arguments[1]);",
                passos,
                i,
            )
            t.sleep(pausa)
        except Exception:
            pass


# ==========================================
# 🤖 IA — GANCHO DE TEXTO PERSONALIZADO
# ==========================================
_ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
_cliente_ia = None
_ia_desativada = False
if anthropic and _ANTHROPIC_API_KEY:
    try:
        _cliente_ia = anthropic.Anthropic(api_key=_ANTHROPIC_API_KEY, timeout=8.0)
    except Exception:
        _cliente_ia = None

FRASES_FALLBACK = [
    "🔥 Corre que essa aqui não vai durar muito!",
    "⚡ Preço despencou agora — aproveita antes que acabe!",
    "🎯 Achado daqueles que somem do estoque rápido!",
    "💥 Desconto de verdade pra economizar hoje!",
    "🚨 Oportunidade rara — vale garantir já!",
    "🔥 Essa oferta está valendo muito a pena!",
    "⏰ Estoque promocional limitado, corre!",
    "💸 Chance de pagar bem menos nesse produto!",
]
FRASES_FALLBACK_FEMININO = [
    "✨ Achadinho imperdível com preço lá embaixo!",
    "💖 Promoção real pra garantir antes que esgote!",
    "🛍️ Baixou o preço — vale muito a pena aproveitar!",
    "✨ Desconto real em item queridinho, corre!",
    "🌸 Oportunidade ótima pra renovar o estoque!",
    "💎 Precinho maravilhoso hoje, não deixa passar!",
]
FRASE_FALLBACK = FRASES_FALLBACK[0]
_LOCK_CHROME = threading.Lock()


def _driver_vivo(driver):
    if not driver:
        return False
    try:
        _ = driver.current_url
        return True
    except Exception:
        return False


def gerar_gancho_ia(nome_produto, loja, nicho="geral"):
    global _ia_desativada
    pool_fallback = FRASES_FALLBACK_FEMININO if nicho == "feminino" else FRASES_FALLBACK
    if not _cliente_ia or _ia_desativada:
        return random.choice(pool_fallback)
    try:
        if nicho == "feminino":
            sys_prompt = (
                "Frase elegante e animada p/ grupo feminino de ofertas de beleza/moda. "
                "PT-BR, max 8 palavras, 1 emoji sutil, sem exageros, sem repetir nome/preço. Só a frase, sem aspas."
            )
        else:
            sys_prompt = (
                "Frase de efeito p/ post de oferta. PT-BR, animada, max 8 palavras, "
                "1 emoji opcional, sem repetir nome/preço. Só a frase, sem aspas."
            )
        resposta = _cliente_ia.messages.create(
            model=os.getenv("ANTHROPIC_MODEL", "claude-haiku-4-5"),
            max_tokens=30,
            system=sys_prompt,
            messages=[{"role": "user", "content": f"{nome_produto} ({loja})"}],
        )
        frase = resposta.content[0].text.strip().strip('"').strip()
        return frase if frase else random.choice(pool_fallback)
    except Exception as e:
        msg = str(e).lower()
        if "credit balance" in msg or "invalid x-api-key" in msg or "authentication" in msg:
            _ia_desativada = True
            print("⚠️ Créditos da Anthropic esgotados/inválidos — usando frases variadas locais até recarregar.")
        else:
            print(f"⚠️ IA do gancho falhou, usando frase local: {e}")
        return random.choice(pool_fallback)


# ==========================================
# 🔗 IDENTIFICADORES E LINKS DE AFILIADO
# ==========================================
def extrair_identificador(url):
    if not url:
        return ""
    match_amz = re.search(r"/(dp|product|gp/product)/([A-Z0-9]{10})", url)
    if match_amz:
        return f"AMZ-{match_amz.group(2)}"

    match_ml = re.search(r"MLB[-]?(\d+)", url.upper())
    if match_ml:
        return f"MLB-{match_ml.group(1)}"
    if "click1.mercadolivre.com.br" in url:
        match_click = re.search(r"/([^/]+)$", url.split("?")[0])
        if match_click:
            return f"ML-CLICK-{match_click.group(1)}"

    if "s.click.aliexpress.com" in url:
        match_ali = re.search(r"%2Fitem%2F(\d+)\.html", url)
        if match_ali:
            return f"ALI-{match_ali.group(1)}"
    match_ali_direct = re.search(r"aliexpress\.com/item/(\d+)\.html", url)
    if match_ali_direct:
        return f"ALI-{match_ali_direct.group(1)}"

    if "awin1.com" in url or "kabum.com.br" in url:
        match_kb = re.search(r"produto(?:%2F|/)(\d+)", url)
        if match_kb:
            return f"KABUM-{match_kb.group(1)}"
        if "awin1.com" in url:
            qs = dict(parse_qsl(urlparse(url).query))
            ued = urllib.parse.unquote(qs.get("ued", ""))
            if ued:
                return ued.split("?")[0]

    match_shopee = re.search(r"(?:i\.(\d+\.\d+)|/product/(\d+/\d+))", url)
    if match_shopee:
        return f"SHP-{match_shopee.group(1) or match_shopee.group(2)}"

    return url.split("?")[0]


def _shopee_headers(app_id, app_secret, payload_str):
    timestamp = int(t.time())
    base_str = f"{app_id}{timestamp}{payload_str}{app_secret}"
    signature = hashlib.sha256(base_str.encode("utf-8")).hexdigest()
    return {
        "Content-Type": "application/json",
        "Authorization": f"SHA256 Credential={app_id}, Timestamp={timestamp}, Signature={signature}",
    }


def gerar_link_afiliado(url_original, loja):
    if not url_original:
        return url_original

    loja_n = re.sub(r"[^a-z0-9]", "", str(loja).lower())

    if "amazon" in loja_n:
        partes_url = list(urlparse(url_original))
        query = dict(parse_qsl(partes_url[4]))
        query["tag"] = os.getenv("AMAZON_TAG", "littleigor05-20")
        partes_url[4] = urlencode(query)
        return urlunparse(partes_url)

    loja_canon = normalizar_chave_loja(loja)
    if loja_canon in AWIN_MIDS:
        awin_id = os.getenv("AWIN_AFFILIATE_ID", "").strip()
        mid = AWIN_MIDS.get(loja_canon, "")
        if not awin_id or not mid:
            return url_original
        if "awin1.com/cread.php" in url_original:
            return url_original
        url_encoded = urllib.parse.quote(url_original, safe="")
        return f"https://www.awin1.com/cread.php?awinmid={mid}&awinaffid={awin_id}&ued={url_encoded}"

    if "mercadolivre" in loja_n or loja_n == "ml":
        partes_url = list(urlparse(url_original))
        query = dict(parse_qsl(partes_url[4]))
        query["matt_word"] = os.getenv("MERCADOLIVRE_MATT_WORD", "igorbarretosantos")
        query["matt_tool"] = os.getenv("MERCADOLIVRE_MATT_TOOL", "78793526")
        partes_url[4] = urlencode(query)
        partes_url[5] = ""
        return urlunparse(partes_url)

    if "shopee" in loja_n:
        if "s.shopee.com.br" in url_original or "shope.ee" in url_original:
            return url_original
        try:
            app_id = os.getenv("SHOPEE_APP_ID", "").strip()
            app_secret = os.getenv("SHOPEE_APP_SECRET", "").strip()
            if not app_id or not app_secret:
                return url_original

            mutation = (
                'mutation{generateShortLink(input:{originUrl:"'
                + url_original.replace('"', '\\"')
                + '",subIds:["littlepromo"]}){shortLink}}'
            )
            payload_str = json.dumps({"query": mutation}, separators=(",", ":"))
            headers = _shopee_headers(app_id, app_secret, payload_str)
            resp = requests.post(SHOPEE_API_ENDPOINT, headers=headers, data=payload_str, timeout=15)
            if resp.status_code == 200:
                dados = resp.json()
                short = (dados.get("data") or {}).get("generateShortLink", {}).get("shortLink")
                if short:
                    return short
                if dados.get("errors"):
                    print(f"⚠️ Shopee generateShortLink erro: {dados['errors']}")
            else:
                print(f"⚠️ Shopee generateShortLink HTTP {resp.status_code}")
        except Exception as e:
            print(f"⚠️ Erro ao gerar shortlink Shopee: {e}")
        return url_original

    if "shein" in loja_n:
        shein_id = os.getenv("SHEIN_AFFILIATE_ID", "5BLU4").strip()
        base = url_original.split("?")[0]
        return f"{base}?affiliateID={shein_id}"

    if "aliexpress" in loja_n:
        aff_key = os.getenv("ALIEXPRESS_AFF_KEY", "").strip()
        tracking_id = os.getenv("ALIEXPRESS_TRACKING_ID", "littleigor_br").strip()
        if not aff_key or aff_key == "default":
            return url_original
        url_codificada = urllib.parse.quote(url_original, safe="")
        return (
            f"https://s.click.aliexpress.com/deep_link.htm?"
            f"aff_short_key={aff_key}&dl_target_url={url_codificada}&tracking_id={tracking_id}"
        )

    return url_original


# ==========================================
# 🕸️ MÓDULOS DE COLETA (COM DIAGNÓSTICO)
# ==========================================
def _registrar_saude(loja, qtd, erro="", alertas=None):
    alerta = gestor.registrar_resultado_loja(loja, qtd, erro=erro)
    status_str = f"OK ({qtd} ofertas)" if qtd > 0 else f"0 ofertas{f' [{erro}]' if erro else ''}"
    print(f"📌 [{loja}] {status_str}")
    if alerta and alertas is not None:
        alertas.append(alerta)
    return alerta


def coletar_shopee(driver=None, alertas=None):
    """Coleta ofertas da Shopee via API GraphQL oficial (independente do Selenium)."""
    promocoes = []
    erro_msg = ""
    try:
        app_id = os.getenv("SHOPEE_APP_ID", "").strip()
        secret = os.getenv("SHOPEE_APP_SECRET", "").strip()
        if not app_id or not secret:
            erro_msg = "SHOPEE_APP_ID/SHOPEE_APP_SECRET ausentes no .env"
            _registrar_saude("Shopee", 0, erro_msg, alertas)
            return promocoes

        vistos = set()
        total_api = 0
        descartados_preco = 0
        descartados_desc = 0

        # Consulta ordenações diferentes (2=maior comissão, 5=mais vendidos, 1=relevância)
        for sort_type in (2, 5, 1):
            if len(promocoes) >= SHOPEE_MAX_OFERTAS:
                break

            query = (
                f"{{productOfferV2(listType:0,sortType:{sort_type},limit:50,page:1)"
                f"{{nodes{{itemId productName imageUrl offerLink priceMin priceMax priceDiscountRate sales ratingStar}}}}}}"
            )
            payload_str = json.dumps({"query": query}, separators=(",", ":"))
            headers = _shopee_headers(app_id, secret, payload_str)

            resp = requests.post(SHOPEE_API_ENDPOINT, data=payload_str, headers=headers, timeout=15)
            if resp.status_code == 404 and SHOPEE_API_ENDPOINT != SHOPEE_ENDPOINT_PADRAO:
                headers = _shopee_headers(app_id, secret, payload_str)
                resp = requests.post(SHOPEE_ENDPOINT_PADRAO, data=payload_str, headers=headers, timeout=15)
            if resp.status_code != 200:
                erro_msg = f"HTTP {resp.status_code}: {resp.text[:140]}"
                print(f"⚠️ Shopee API (sort={sort_type}) {erro_msg}")
                continue

            dados = resp.json()
            if dados.get("errors"):
                erro_msg = f"GraphQL error: {str(dados['errors'])[:140]}"
                print(f"⚠️ Shopee API (sort={sort_type}) {erro_msg}")
                continue

            ofertas = (dados.get("data") or {}).get("productOfferV2", {}).get("nodes", []) or []
            total_api += len(ofertas)

            for item in ofertas:
                if len(promocoes) >= SHOPEE_MAX_OFERTAS:
                    break
                try:
                    link_aff = item.get("offerLink", "")
                    chave = str(item.get("itemId") or link_aff)
                    if not link_aff or chave in vistos:
                        continue

                    p_novo_raw = item.get("priceMin")
                    if p_novo_raw is None:
                        continue
                    p_novo = float(str(p_novo_raw).replace(",", "."))
                    if p_novo > 50000:
                        p_novo = p_novo / 100000.0
                    if p_novo < SHOPEE_PRECO_MINIMO:
                        descartados_preco += 1
                        continue

                    desc_raw = str(item.get("priceDiscountRate") or "0").replace("%", "").strip()
                    percent = int(float(desc_raw)) if desc_raw else 0
                    if percent < SHOPEE_DESCONTO_MINIMO or percent >= 95:
                        descartados_desc += 1
                        continue

                    p_antigo = p_novo / (1.0 - (percent / 100.0))
                    nome = item.get("productName", "Oferta Shopee")
                    img_url = item.get("imageUrl", "")

                    vistos.add(chave)
                    promocoes.append({
                        "loja": "Shopee",
                        "nome": truncar(nome, 65),
                        "antigo": fmt_brl(p_antigo),
                        "novo": fmt_brl(p_novo),
                        "porcentagem": percent,
                        "link": link_aff,
                        "imagem_url": otimizar_imagem(img_url, "Shopee"),
                        "cupom": None,
                        "desconto_artificial": False,
                    })
                except Exception:
                    continue

        if not promocoes and not erro_msg:
            erro_msg = (
                f"API retornou {total_api} itens "
                f"(descartados: {descartados_preco} preço<{SHOPEE_PRECO_MINIMO}, "
                f"{descartados_desc} desc<{SHOPEE_DESCONTO_MINIMO}%)"
            )
    except Exception as e:
        erro_msg = f"Exceção Shopee: {e}"

    _registrar_saude("Shopee", len(promocoes), "" if promocoes else erro_msg, alertas)
    return promocoes


_KEYWORDS_SHOPEE_FEMININO = [
    "kerastase",
    "wella professionals",
    "truss cabelo",
    "brae cabelo",
    "lola cosmetics",
    "loreal absolut repair",
    "eudora siage",
    "la roche posay",
    "cerave",
    "bioderma",
    "principia skincare",
    "creamy skincare",
    "sallve",
    "isdin protetor solar",
    "bruna tavares",
    "mari maria makeup",
    "maybelline",
    "o boticario feminino",
    "natura feminino",
    "granado",
    "taiff secador",
    "santa lolla bolsa",
    "schutz bolsa",
    "arezzo feminino",
    "vizzano sandalia",
    "moleca feminino",
    "beira rio feminino",
    "kipling",
    "mondaine feminino",
    "technos feminino",
]
_shopee_fem_cursor = 0


def coletar_shopee_feminino(driver=None, alertas=None):
    """Coleta ofertas de beleza, perfumaria, cabelo, moda e grandes marcas na API oficial da Shopee."""
    global _shopee_fem_cursor
    promocoes = []
    erro_msg = ""
    try:
        app_id = os.getenv("SHOPEE_APP_ID", "").strip()
        secret = os.getenv("SHOPEE_APP_SECRET", "").strip()
        if not app_id or not secret:
            erro_msg = "SHOPEE_APP_ID/SHOPEE_APP_SECRET ausentes no .env"
            _registrar_saude("Shopee Feminino", 0, erro_msg, alertas)
            return promocoes

        # Rotaciona 6 palavras-chave por rodada para manter variedade e respeitar rate limit
        lote_kw = []
        for _ in range(6):
            lote_kw.append(_KEYWORDS_SHOPEE_FEMININO[_shopee_fem_cursor % len(_KEYWORDS_SHOPEE_FEMININO)])
            _shopee_fem_cursor += 1

        vistos = set()
        for kw in lote_kw:
            if len(promocoes) >= SHOPEE_MAX_OFERTAS:
                break
            kw_esc = kw.replace('"', "")
            query = (
                f'{{productOfferV2(keyword:"{kw_esc}",sortType:2,limit:25,page:1)'
                f"{{nodes{{itemId productName imageUrl offerLink priceMin priceDiscountRate sales ratingStar}}}}}}"
            )
            payload_str = json.dumps({"query": query}, separators=(",", ":"))
            headers = _shopee_headers(app_id, secret, payload_str)

            resp = requests.post(SHOPEE_API_ENDPOINT, data=payload_str, headers=headers, timeout=15)
            if resp.status_code == 404 and SHOPEE_API_ENDPOINT != SHOPEE_ENDPOINT_PADRAO:
                headers = _shopee_headers(app_id, secret, payload_str)
                resp = requests.post(SHOPEE_ENDPOINT_PADRAO, data=payload_str, headers=headers, timeout=15)
            if resp.status_code != 200:
                erro_msg = f"HTTP {resp.status_code}"
                continue

            dados = resp.json()
            if dados.get("errors"):
                erro_msg = str(dados["errors"])[:120]
                continue

            ofertas = (dados.get("data") or {}).get("productOfferV2", {}).get("nodes", []) or []
            for item in ofertas:
                if len(promocoes) >= SHOPEE_MAX_OFERTAS:
                    break
                try:
                    link_aff = item.get("offerLink", "")
                    chave = str(item.get("itemId") or link_aff)
                    if not link_aff or chave in vistos:
                        continue

                    p_novo_raw = item.get("priceMin")
                    if p_novo_raw is None:
                        continue
                    p_novo = float(str(p_novo_raw).replace(",", "."))
                    if p_novo > 50000:
                        p_novo = p_novo / 100000.0
                    if p_novo < FEMININO_PRECO_MINIMO:
                        continue

                    desc_raw = str(item.get("priceDiscountRate") or "0").replace("%", "").strip()
                    percent = int(float(desc_raw)) if desc_raw else 0
                    if percent < SHOPEE_DESCONTO_MINIMO or percent >= 95:
                        continue

                    p_antigo = p_novo / (1.0 - (percent / 100.0))
                    candidato = {
                        "loja": "Shopee",
                        "nome": truncar(item.get("productName", "Oferta Shopee"), 65),
                        "antigo": fmt_brl(p_antigo),
                        "novo": fmt_brl(p_novo),
                        "porcentagem": percent,
                        "link": link_aff,
                        "imagem_url": otimizar_imagem(item.get("imageUrl", ""), "Shopee"),
                        "cupom": None,
                        "desconto_artificial": False,
                        "somente_feminino": True,
                        "categoria_hint": kw,
                    }
                    ok_fem, cat, marca = classificar_oferta_feminina(candidato, preco_minimo=FEMININO_PRECO_MINIMO)
                    if not ok_fem:
                        continue
                    candidato["categoria_feminino"] = cat
                    candidato["marca_destaque"] = marca
                    vistos.add(chave)
                    promocoes.append(candidato)
                except Exception:
                    continue
    except Exception as e:
        erro_msg = str(e)

    _registrar_saude("Shopee Feminino", len(promocoes), "" if promocoes else (erro_msg or "0 ofertas no filtro feminino"), alertas)
    return promocoes


def coletar_kabum(driver, alertas=None):
    promocoes = []
    if not driver:
        _registrar_saude("KaBuM!", 0, "Driver Chrome indisponível", alertas)
        return promocoes

    alvos_kabum = [
        {"nome_tag": "KaBuM!", "url": "https://www.kabum.com.br/ofertas/ofertaskabum"},
        {
            "nome_tag": "KaBuM!",
            "url": "https://www.kabum.com.br/vitrine/destaques-ninja?page_number=1&page_size=60&facet_filters=&sort=-offer_products&variant=catalog",
        },
    ]
    erro_msg = ""
    total_cards = 0

    for alvo in alvos_kabum:
        try:
            if not carregar_pagina(driver, alvo["url"], timeout=22):
                continue
            t.sleep(4)
            try:
                driver.execute_script("document.elementFromPoint(window.innerWidth/2, window.innerHeight/2).click();")
            except Exception:
                pass
            rolar_pagina(driver, passos=2, pausa=2.0)

            cards = driver.find_elements(By.CSS_SELECTOR, "a[href*='/produto/']")
            total_cards += len(cards)
            for card in cards[:25]:
                try:
                    link_parcial = card.get_attribute("href")
                    if not link_parcial:
                        continue
                    link = link_parcial if link_parcial.startswith("http") else "https://www.kabum.com.br" + link_parcial

                    try:
                        nome = card.find_element(By.CSS_SELECTOR, "span.line-clamp-2, h3, span.nameCard").text
                    except Exception:
                        nome = card.get_attribute("title") or "Oferta KaBuM!"

                    try:
                        imagem = card.find_element(By.TAG_NAME, "img").get_attribute("src")
                    except Exception:
                        imagem = ""

                    texto_busca = card.text.replace("\n", " ")
                    precos_encontrados = re.findall(r"R\$\s*[\d.,]+", texto_busca)
                    if not precos_encontrados:
                        continue

                    valores_limpos = [limpar_preco(p) for p in precos_encontrados if limpar_preco(p) > 0]
                    if not valores_limpos:
                        continue
                    maior_valor = max(valores_limpos)
                    valores_reais = [v for v in valores_limpos if v > (maior_valor * 0.3)]
                    if not valores_reais:
                        continue

                    p_novo = min(valores_reais)
                    p_antigo = max(valores_reais)
                    percent_value = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0
                    desconto_artificial = False

                    if percent_value == 0:
                        m_off = re.search(r"(\d{1,2})\s*%", texto_busca)
                        if m_off:
                            percent_value = int(m_off.group(1))
                            p_antigo = p_novo / (1.0 - percent_value / 100.0) if percent_value < 95 else p_novo
                        else:
                            desconto_artificial = True

                    if percent_value >= DESCONTO_MINIMO or desconto_artificial:
                        promocoes.append({
                            "loja": alvo["nome_tag"],
                            "nome": truncar(nome, 60),
                            "antigo": fmt_brl(p_antigo) if p_antigo > p_novo else None,
                            "novo": fmt_brl(p_novo),
                            "porcentagem": percent_value,
                            "link": gerar_link_afiliado(link, "kabum"),
                            "imagem_url": otimizar_imagem(imagem, "KaBuM!"),
                            "cupom": None,
                            "desconto_artificial": desconto_artificial,
                        })
                except Exception:
                    continue
        except Exception as e:
            erro_msg = str(e)

    if not promocoes and not erro_msg:
        erro_msg = f"0 ofertas válidas ({total_cards} cards encontrados)"
    _registrar_saude("KaBuM!", len(promocoes), "" if promocoes else erro_msg, alertas)
    return promocoes


def _extrair_preco_andes(elemento):
    """Lê preço dos componentes .andes-money-amount do Mercado Livre sem perder a vírgula."""
    try:
        frac = elemento.find_element(By.CSS_SELECTOR, ".andes-money-amount__fraction").text.strip()
        cents = "00"
        try:
            cents = elemento.find_element(By.CSS_SELECTOR, ".andes-money-amount__cents").text.strip() or "00"
        except Exception:
            pass
        return limpar_preco(f"{frac},{cents}")
    except Exception:
        return limpar_preco(elemento.text)


def coletar_mercadolivre(driver, alertas=None):
    promocoes = []
    if not driver:
        _registrar_saude("Mercado Livre", 0, "Driver Chrome indisponível", alertas)
        return promocoes

    alvos_ml = [
        "https://www.mercadolivre.com.br/black-friday",
        "https://www.mercadolivre.com.br/ofertas?page=1",
        "https://www.mercadolivre.com.br/ofertas?promotion_type=lightning&page=1",
        "https://www.mercadolivre.com.br/ofertas?category=MLB1246&page=1",
        "https://www.mercadolivre.com.br/ofertas?category=MLB1430&page=1",
        "https://www.mercadolivre.com.br/ofertas?category=MLB1051&page=1",
    ]

    # Injeta cookies se existirem
    if os.path.exists(COOKIES_ML_PATH):
        try:
            carregar_pagina(driver, "https://www.mercadolivre.com.br", timeout=20)
            t.sleep(2)
            with open(COOKIES_ML_PATH, "r", encoding="utf-8") as f:
                for cookie in json.load(f):
                    cookie.pop("sameSite", None)
                    cookie.pop("storeId", None)
                    try:
                        driver.add_cookie(cookie)
                    except Exception:
                        pass
            print("✅ Cookies do Mercado Livre carregados.")
        except Exception as e:
            print(f"⚠️ Erro ao carregar cookies_ml.json: {e}")

    erro_msg = ""
    total_cards = 0
    bloqueado = False

    for alvo in alvos_ml:
        try:
            if not carregar_pagina(driver, alvo, timeout=22):
                continue
            t.sleep(4)

            url_atual = (driver.current_url or "").lower()
            titulo_pag = (driver.title or "").lower()
            body_head = ""
            try:
                body_head = (driver.find_element(By.TAG_NAME, "body").text or "")[:600].lower()
            except Exception:
                pass

            if DEBUG_SCREENSHOTS:
                try:
                    driver.save_screenshot(os.path.join(BASE_DIR, "debug_ml.png"))
                except Exception:
                    pass

            if (
                "account-verification" in url_atual
                or "captcha" in url_atual
                or "acesse sua conta" in body_head
                or "não sou um robô" in body_head
                or "hubo un error" in body_head
                or "suspicious" in titulo_pag
            ):
                bloqueado = True
                erro_msg = "Bloqueio/login ou verificação detectada no ML (provável IP de datacenter)"
                print(f"🛑 ML bloqueado em {alvo}: {erro_msg}")
                break

            rolar_pagina(driver, passos=2, pausa=1.5)

            cards = driver.find_elements(By.CSS_SELECTOR, ".poly-card, .promotion-item, .andes-card")
            total_cards += len(cards)

            for card in cards[:20]:
                try:
                    try:
                        nome = card.find_element(By.CSS_SELECTOR, ".poly-component__title, .promotion-item__title, h2, h3").text
                    except Exception:
                        continue

                    try:
                        link = card.find_element(By.CSS_SELECTOR, "a.poly-component__title, a[href*='mercadolivre'], a").get_attribute("href")
                    except Exception:
                        continue
                    if not link:
                        continue

                    el_novo = card.find_element(By.CSS_SELECTOR, ".poly-price__current .andes-money-amount, .promotion-item__price")
                    p_novo = _extrair_preco_andes(el_novo)
                    if p_novo <= 0:
                        continue

                    p_antigo = 0.0
                    try:
                        el_antigo = card.find_element(By.CSS_SELECTOR, ".andes-money-amount--previous, s.andes-money-amount")
                        p_antigo = _extrair_preco_andes(el_antigo)
                    except Exception:
                        pass

                    percent_value = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0
                    if percent_value == 0:
                        try:
                            txt_off = card.find_element(By.CSS_SELECTOR, ".andes-money-amount__discount, .poly-price__disc_label").text
                            m_off = re.search(r"(\d{1,2})\s*%", txt_off)
                            if m_off:
                                percent_value = int(m_off.group(1))
                                p_antigo = p_novo / (1.0 - percent_value / 100.0) if percent_value < 95 else p_novo
                        except Exception:
                            pass

                    cupom_encontrado = None
                    try:
                        for selo in card.find_elements(By.CSS_SELECTOR, ".poly-label, .andes-badge, .poly-coupons"):
                            if "CUPOM" in selo.text.upper():
                                cupom_encontrado = selo.text.strip()
                                break
                    except Exception:
                        pass

                    if percent_value >= DESCONTO_MINIMO and p_antigo > p_novo:
                        imagem = ""
                        try:
                            img_el = card.find_element(By.CSS_SELECTOR, ".poly-card__portada img, img")
                            data_src = img_el.get_attribute("data-src")
                            src = img_el.get_attribute("src")
                            if data_src and data_src.startswith("http"):
                                imagem = data_src
                            elif src and src.startswith("http") and "data:image" not in src:
                                imagem = src
                        except Exception:
                            pass

                        promocoes.append({
                            "loja": "Mercado Livre",
                            "nome": truncar(nome, 65),
                            "antigo": fmt_brl(p_antigo),
                            "novo": fmt_brl(p_novo),
                            "porcentagem": percent_value,
                            "link": gerar_link_afiliado(link, "mercadolivre"),
                            "imagem_url": otimizar_imagem(imagem, "Mercado Livre"),
                            "cupom": cupom_encontrado,
                            "desconto_artificial": False,
                        })
                except Exception:
                    continue
        except Exception as e:
            erro_msg = str(e)

    if not promocoes and not erro_msg:
        erro_msg = f"0 ofertas válidas ({total_cards} cards encontrados)" if not bloqueado else erro_msg
    _registrar_saude("Mercado Livre", len(promocoes), "" if promocoes else erro_msg, alertas)
    return promocoes


def _definir_cep_amazon(driver, cep=None):
    """Define um CEP brasileiro na Amazon BR para exibir preços em R$ mesmo rodando em VPS US-east."""
    cep_limpo = re.sub(r"\D", "", str(cep or AMAZON_CEP or "01310100"))
    if len(cep_limpo) != 8:
        cep_limpo = "01310100"
    parte1, parte2 = cep_limpo[:5], cep_limpo[5:]

    try:
        if not carregar_pagina(driver, "https://www.amazon.com.br/", timeout=22):
            return ""
        t.sleep(3)
        local_atual = ""
        try:
            local_atual = driver.find_element(By.ID, "glow-ingress-line2").text.strip()
        except Exception:
            pass

        if re.search(r"\d{5}", local_atual) and "united" not in local_atual.lower() and "estados" not in local_atual.lower():
            return local_atual

        # Abre o modal oficial "Enviar para..." e aplica o CEP brasileiro
        try:
            driver.find_element(By.ID, "nav-global-location-popover-link").click()
            t.sleep(2.5)
            inp0 = driver.find_element(By.ID, "GLUXZipUpdateInput_0")
            inp1 = driver.find_element(By.ID, "GLUXZipUpdateInput_1")
            inp0.clear()
            inp0.send_keys(parte1)
            inp1.clear()
            inp1.send_keys(parte2)
            t.sleep(0.8)
            driver.find_element(By.CSS_SELECTOR, "#GLUXZipUpdate input, #GLUXZipUpdate button, span#GLUXZipUpdate").click()
            t.sleep(3)
            try:
                driver.find_element(By.CSS_SELECTOR, "button[name='glowDoneButton'], #GLUXConfirmClose").click()
                t.sleep(2)
            except Exception:
                pass
            driver.refresh()
            t.sleep(3)
            try:
                local_atual = driver.find_element(By.ID, "glow-ingress-line2").text.strip()
            except Exception:
                local_atual = f"{parte1}-{parte2}"
            print(f"📍 Amazon CEP definido para: {local_atual}")
        except Exception as e:
            print(f"⚠️ Não foi possível definir CEP na Amazon via modal: {e}")
        return local_atual
    except Exception:
        return ""


def coletar_amazon(driver, alertas=None):
    promocoes = []
    if not driver:
        _registrar_saude("Amazon", 0, "Driver Chrome indisponível", alertas)
        return promocoes

    local_amz = _definir_cep_amazon(driver)

    alvos_amazon = [
        {"nome_tag": "Amazon", "url": "https://www.amazon.com.br/blackfriday/"},
        {"nome_tag": "Amazon", "url": "https://www.amazon.com.br/deals"},
        {"nome_tag": "Amazon", "url": "https://www.amazon.com.br/events/ofertasmensais"},
        {"nome_tag": "Amazon", "url": "https://www.amazon.com.br/gp/goldbox"},
    ]

    erro_msg = ""
    total_cards = 0
    amostra_card = ""
    vistos_asin = set()

    for alvo in alvos_amazon:
        try:
            if not carregar_pagina(driver, alvo["url"], timeout=25):
                continue
            t.sleep(5)

            body_text = ""
            try:
                body_text = (driver.find_element(By.TAG_NAME, "body").text or "")[:1200]
            except Exception:
                pass

            if DEBUG_SCREENSHOTS:
                try:
                    driver.save_screenshot(os.path.join(BASE_DIR, "debug_amazon.png"))
                except Exception:
                    pass

            if (
                "digite os caracteres" in body_text.lower()
                or "enter the characters" in body_text.lower()
                or "robot check" in (driver.title or "").lower()
            ):
                erro_msg = "Amazon exibiu verificação anti-robô (IP de datacenter)"
                print(f"🛑 {erro_msg}")
                break

            rolar_pagina(driver, passos=3, pausa=2.0)

            cards_js = driver.execute_script("""
                let vistos = new Set();
                let saida = [];

                // Âncora universal: todo produto da Amazon tem /dp/ASIN ou /gp/product/ASIN,
                // imune a mudanças de class/data-testid do layout React da /deals.
                const links = document.querySelectorAll('a[href*="/dp/"], a[href*="/gp/product/"]');
                for (const a of links) {
                    if (saida.length >= 40) break;
                    try {
                        let href = a.href || '';
                        let mAsin = href.match(/\\/(?:dp|gp\\/product)\\/([A-Z0-9]{10})/i);
                        if (!mAsin) continue;
                        let asin = mAsin[1].toUpperCase();
                        if (vistos.has(asin)) continue;

                        // Sobe no DOM até achar o container individual do card (com preço e img, mas sem englobar a grade inteira)
                        let card = a;
                        let melhor = null;
                        for (let i = 0; i < 7; i++) {
                            if (!card.parentElement) break;
                            card = card.parentElement;
                            let txt = (card.textContent || '');
                            let temPreco = txt.includes('R$') || !!card.querySelector('.a-price');
                            let temImg = !!card.querySelector('img');
                            if (temPreco && temImg) {
                                // Garante que o container não englobou vários produtos diferentes
                                let asinsNoBloco = new Set();
                                for (const subA of card.querySelectorAll('a[href*="/dp/"], a[href*="/gp/product/"]')) {
                                    let sm = (subA.href || '').match(/\\/(?:dp|gp\\/product)\\/([A-Z0-9]{10})/i);
                                    if (sm) asinsNoBloco.add(sm[1].toUpperCase());
                                    if (asinsNoBloco.size > 2) break;
                                }
                                if (asinsNoBloco.size <= 2) {
                                    melhor = card;
                                    break;
                                }
                            }
                        }
                        if (!melhor) continue;

                        vistos.add(asin);
                        let img = melhor.querySelector('img.s-image, img');
                        let imgUrl = img ? (img.src || img.getAttribute('data-src') || '') : '';
                        let nome = (img && img.alt ? img.alt.trim() : '');
                        if (nome.length < 5) {
                            let tEl = melhor.querySelector('[data-testid="product-card-title"], .a-truncate-full, h2 span, span.a-size-base-plus');
                            if (tEl) nome = (tEl.textContent || '').trim();
                        }
                        if (nome.length < 5) {
                            let aTxt = (a.innerText || a.textContent || '').trim();
                            if (aTxt.length >= 5 && !aTxt.includes('R$')) nome = aTxt;
                        }

                        let precoAtual = '';
                        let whole = melhor.querySelector('span.a-price:not(.a-text-price) span.a-price-whole');
                        let frac = melhor.querySelector('span.a-price:not(.a-text-price) span.a-price-fraction');
                        if (whole) {
                            precoAtual = whole.textContent.replace(/[.,\\s]/g, '') + ',' + (frac ? frac.textContent.trim() : '00');
                        } else {
                            let off = melhor.querySelector('span.a-price:not(.a-text-price) > span.a-offscreen');
                            if (off) precoAtual = (off.textContent || '').trim();
                        }

                        let precoAntigo = '';
                        let oldEl = melhor.querySelector('span.a-text-price > span.a-offscreen, span.a-price.a-text-price span.a-offscreen');
                        if (oldEl) precoAntigo = (oldEl.textContent || '').trim();

                        let cupom = null;
                        for (const b of melhor.querySelectorAll('.a-badge-text, .s-coupon-unclipped, [class*="badgeMessage"], span')) {
                            let bt = (b.innerText || '').trim();
                            if (bt.length < 40 && (/cupom|economize/i.test(bt))) { cupom = bt + ' (Marque no site)'; break; }
                        }

                        let textoCompleto = ((melhor.innerText || '') + ' ' + (melhor.textContent || '')).replace(/\\s+/g, ' ').trim();
                        saida.push({
                            nome: nome || 'Oferta Amazon',
                            link: 'https://www.amazon.com.br/dp/' + asin,
                            imagem: imgUrl,
                            precoAtual: precoAtual,
                            precoAntigo: precoAntigo,
                            cupom: cupom,
                            texto: textoCompleto.substring(0, 600)
                        });
                    } catch (e) {}
                }
                return saida;
            """) or []

            total_cards += len(cards_js)
            if cards_js and not amostra_card:
                amostra_card = cards_js[0].get("texto", "")[:140]

            for item in cards_js:
                try:
                    link_original = item.get("link", "")
                    ident = extrair_identificador(link_original)
                    if ident in vistos_asin:
                        continue

                    texto = item.get("texto", "")
                    p_novo = limpar_preco(item.get("precoAtual", ""))
                    p_antigo = limpar_preco(item.get("precoAntigo", ""))

                    if p_novo <= 0:
                        precos_txt = re.findall(r"R\$\s*[\d.,]+", texto)
                        valores = sorted({limpar_preco(p) for p in precos_txt if limpar_preco(p) > 0})
                        if valores:
                            p_novo = valores[0]
                            if len(valores) > 1 and p_antigo <= p_novo:
                                p_antigo = valores[-1]
                    if p_novo <= 0:
                        continue

                    percent_value = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0
                    if percent_value == 0:
                        m_off = re.search(
                            r"(?:^|\s|\-)(?P<pct>\d{1,2})\s*%\s*(?:off|de\s+desconto)?",
                            texto,
                            re.IGNORECASE,
                        )
                        if m_off:
                            pct_badge = int(m_off.group("pct"))
                            if DESCONTO_MINIMO <= pct_badge <= 90:
                                percent_value = pct_badge
                                p_antigo = p_novo / (1.0 - percent_value / 100.0)

                    if percent_value >= DESCONTO_MINIMO and p_antigo > p_novo:
                        vistos_asin.add(ident)
                        promocoes.append({
                            "loja": alvo["nome_tag"],
                            "nome": truncar(item.get("nome", "Oferta Amazon"), 60),
                            "antigo": fmt_brl(p_antigo),
                            "novo": fmt_brl(p_novo),
                            "porcentagem": percent_value,
                            "link": gerar_link_afiliado(link_original, "Amazon"),
                            "imagem_url": otimizar_imagem(item.get("imagem", ""), "Amazon"),
                            "cupom": item.get("cupom"),
                            "desconto_artificial": False,
                        })
                except Exception:
                    continue
        except Exception as e:
            erro_msg = str(e)

    if not promocoes and not erro_msg:
        if total_cards == 0:
            try:
                qtd_dp = driver.execute_script("return document.querySelectorAll('a[href*=\"/dp/\"], a[href*=\"/gp/product/\"]').length;")
                tit_amz = (driver.title or "")[:50]
                erro_msg = f"0 cards na Amazon (CEP='{local_amz}', dp_links={qtd_dp}, title='{tit_amz}')"
            except Exception:
                erro_msg = f"0 cards na Amazon (CEP='{local_amz or 'não definido'}')"
        else:
            erro_msg = f"{total_cards} cards vistos, 0 com R$ (CEP='{local_amz}' | ex: {amostra_card[:80]})"
    _registrar_saude("Amazon", len(promocoes), "" if promocoes else erro_msg, alertas)
    return promocoes


def coletar_amazon_feminino(driver, alertas=None):
    """Coleta ofertas da Amazon BR em Beleza, Perfumaria, Cabelos e Moda Feminina."""
    promocoes = []
    if not driver:
        _registrar_saude("Amazon Feminino", 0, "Driver Chrome indisponível", alertas)
        return promocoes

    local_amz = _definir_cep_amazon(driver)
    alvos_fem = [
        {"url": "https://www.amazon.com.br/s?i=beauty&rh=p_n_pct-off-with-tax%3A5560472011", "hint": ""},
        {"url": "https://www.amazon.com.br/s?k=kerastase+wella+loreal+cabelo&i=beauty", "hint": ""},
        {"url": "https://www.amazon.com.br/s?k=la+roche+posay+cerave+bioderma+vichy&i=beauty", "hint": ""},
        {"url": "https://www.amazon.com.br/s?i=fashion-womens&rh=p_n_pct-off-with-tax%3A5560472011", "hint": ""},
        {"url": "https://www.amazon.com.br/s?k=bolsa+santa+lolla+schutz+arezzo+kipling", "hint": ""},
        {"url": "https://www.amazon.com.br/s?k=sandalia+vizzano+moleca+beira+rio+feminino", "hint": ""},
        {"url": "https://www.amazon.com.br/s?k=relogio+mondaine+technos+vivara+feminino", "hint": ""},
    ]

    erro_msg = ""
    total_cards = 0
    vistos_asin = set()

    for alvo in alvos_fem:
        try:
            if not carregar_pagina(driver, alvo["url"], timeout=25):
                continue
            t.sleep(4)
            body_text = ""
            try:
                body_text = (driver.find_element(By.TAG_NAME, "body").text or "")[:1000]
            except Exception:
                pass
            if "digite os caracteres" in body_text.lower() or "robot check" in (driver.title or "").lower():
                erro_msg = "Amazon exibiu verificação anti-robô"
                break

            rolar_pagina(driver, passos=2, pausa=1.8)
            cards_js = driver.execute_script("""
                let vistos = new Set();
                let saida = [];
                const links = document.querySelectorAll('a[href*="/dp/"], a[href*="/gp/product/"]');
                for (const a of links) {
                    if (saida.length >= 35) break;
                    try {
                        let href = a.href || '';
                        let mAsin = href.match(/\\/(?:dp|gp\\/product)\\/([A-Z0-9]{10})/i);
                        if (!mAsin) continue;
                        let asin = mAsin[1].toUpperCase();
                        if (vistos.has(asin)) continue;

                        let card = a;
                        let melhor = null;
                        for (let i = 0; i < 7; i++) {
                            if (!card.parentElement) break;
                            card = card.parentElement;
                            let txt = (card.textContent || '');
                            if ((txt.includes('R$') || card.querySelector('.a-price')) && card.querySelector('img')) {
                                let asins = new Set();
                                for (const s of card.querySelectorAll('a[href*="/dp/"], a[href*="/gp/product/"]')) {
                                    let sm = (s.href || '').match(/\\/(?:dp|gp\\/product)\\/([A-Z0-9]{10})/i);
                                    if (sm) asins.add(sm[1].toUpperCase());
                                    if (asins.size > 2) break;
                                }
                                if (asins.size <= 2) { melhor = card; break; }
                            }
                        }
                        if (!melhor) continue;

                        vistos.add(asin);
                        let img = melhor.querySelector('img.s-image, img');
                        let imgUrl = img ? (img.src || img.getAttribute('data-src') || '') : '';
                        let nome = (img && img.alt ? img.alt.trim() : '');
                        if (nome.length < 5) {
                            let tEl = melhor.querySelector('[data-testid="product-card-title"], .a-truncate-full, h2 span, span.a-size-base-plus');
                            if (tEl) nome = (tEl.textContent || '').trim();
                        }
                        let precoAtual = '';
                        let whole = melhor.querySelector('span.a-price:not(.a-text-price) span.a-price-whole');
                        let frac = melhor.querySelector('span.a-price:not(.a-text-price) span.a-price-fraction');
                        if (whole) {
                            precoAtual = whole.textContent.replace(/[.,\\s]/g, '') + ',' + (frac ? frac.textContent.trim() : '00');
                        } else {
                            let off = melhor.querySelector('span.a-price:not(.a-text-price) > span.a-offscreen');
                            if (off) precoAtual = (off.textContent || '').trim();
                        }
                        let precoAntigo = '';
                        let oldEl = melhor.querySelector('span.a-text-price > span.a-offscreen, span.a-price.a-text-price span.a-offscreen');
                        if (oldEl) precoAntigo = (oldEl.textContent || '').trim();
                        let cupom = null;
                        for (const b of melhor.querySelectorAll('.a-badge-text, .s-coupon-unclipped, [class*="badgeMessage"], span')) {
                            let bt = (b.innerText || '').trim();
                            if (bt.length < 40 && /cupom|economize/i.test(bt)) { cupom = bt + ' (Marque no site)'; break; }
                        }
                        let textoCompleto = ((melhor.innerText || '') + ' ' + (melhor.textContent || '')).replace(/\\s+/g, ' ').trim();
                        saida.push({
                            nome: nome || 'Oferta Amazon',
                            link: 'https://www.amazon.com.br/dp/' + asin,
                            imagem: imgUrl,
                            precoAtual: precoAtual,
                            precoAntigo: precoAntigo,
                            cupom: cupom,
                            texto: textoCompleto.substring(0, 600)
                        });
                    } catch (e) {}
                }
                return saida;
            """) or []

            total_cards += len(cards_js)
            for item in cards_js:
                try:
                    ident = extrair_identificador(item["link"])
                    if ident in vistos_asin:
                        continue
                    texto = item.get("texto", "")
                    p_novo = limpar_preco(item.get("precoAtual", ""))
                    p_antigo = limpar_preco(item.get("precoAntigo", ""))
                    if p_novo <= 0:
                        precos_txt = re.findall(r"R\$\s*[\d.,]+", texto)
                        valores = sorted({limpar_preco(p) for p in precos_txt if limpar_preco(p) > 0})
                        if valores:
                            p_novo = valores[0]
                            if len(valores) > 1 and p_antigo <= p_novo:
                                p_antigo = valores[-1]
                    if p_novo <= 0:
                        continue

                    pct = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0
                    if pct == 0:
                        m_off = re.search(r"(?:^|\s|\-)(?P<pct>\d{1,2})\s*%\s*(?:off|de\s+desconto)?", texto, re.IGNORECASE)
                        if m_off:
                            pct_b = int(m_off.group("pct"))
                            if DESCONTO_MINIMO <= pct_b <= 90:
                                pct = pct_b
                                p_antigo = p_novo / (1.0 - pct / 100.0)
                    if pct < DESCONTO_MINIMO or p_antigo <= p_novo:
                        continue

                    candidato = {
                        "loja": "Amazon",
                        "nome": truncar(item.get("nome", "Oferta Amazon"), 65),
                        "antigo": fmt_brl(p_antigo),
                        "novo": fmt_brl(p_novo),
                        "porcentagem": pct,
                        "link": gerar_link_afiliado(item["link"], "Amazon"),
                        "imagem_url": otimizar_imagem(item.get("imagem", ""), "Amazon"),
                        "cupom": item.get("cupom"),
                        "desconto_artificial": False,
                        "somente_feminino": True,
                        "categoria_hint": alvo["hint"],
                    }
                    ok_fem, cat, marca = classificar_oferta_feminina(candidato, preco_minimo=FEMININO_PRECO_MINIMO)
                    if not ok_fem:
                        continue
                    candidato["categoria_feminino"] = cat
                    candidato["marca_destaque"] = marca
                    vistos_asin.add(ident)
                    promocoes.append(candidato)
                except Exception:
                    continue
        except Exception as e:
            erro_msg = str(e)

    if not promocoes and not erro_msg:
        erro_msg = f"{total_cards} cards vistos, 0 no filtro feminino (CEP='{local_amz}')"
    _registrar_saude("Amazon Feminino", len(promocoes), "" if promocoes else erro_msg, alertas)
    return promocoes


def coletar_aliexpress(driver, alertas=None):
    promocoes = []
    pids_vistos = set()
    if not driver:
        _registrar_saude("AliExpress", 0, "Driver Chrome indisponível", alertas)
        return promocoes

    if os.path.exists(COOKIES_ALI_PATH):
        try:
            carregar_pagina(driver, "https://pt.aliexpress.com", timeout=20)
            t.sleep(2)
            with open(COOKIES_ALI_PATH, "r", encoding="utf-8") as f:
                for cookie in json.load(f):
                    cookie.pop("sameSite", None)
                    cookie.pop("storeId", None)
                    try:
                        driver.add_cookie(cookie)
                    except Exception:
                        pass
        except Exception:
            pass

    abas_alvo = [
        {"aba": "SuperDeals", "url": "https://pt.aliexpress.com/ssr/300002660/Deals-lianmeng?disableNav=YES&pha_manifest=ssr&_immersiveMode=true"},
        {"aba": "Vitrine Principal", "url": "https://best.aliexpress.com/?adc_manifest=best_page&adc_disable_nav=true"},
    ]

    erro_msg = ""
    total_brutos = 0
    try:
        for alvo in abas_alvo:
            if not carregar_pagina(driver, alvo["url"], timeout=25):
                continue
            t.sleep(6)
            rolar_pagina(driver, passos=3, pausa=1.5)

            produtos_brutos = driver.execute_script(r"""
                var results = [];
                var vistos = new Set();
                var visitedObj = new Set();

                function findProducts(obj) {
                    if (!obj || typeof obj !== 'object') return;
                    if (visitedObj.has(obj)) return;
                    visitedObj.add(obj);

                    if (Array.isArray(obj)) {
                        obj.forEach(item => findProducts(item));
                    } else {
                        var title = obj.productTitle || obj.title || obj.subject || obj.itemTitle;
                        var price = obj.minPrice || obj.sellPrice || obj.discountPrice || obj.promotionPrice || obj.price;
                        var pid = obj.id || obj.productId || obj.itemId;
                        var img = obj.productImage || obj.imgUrl || obj.image || obj.imageUrl;

                        if (title && price && pid) {
                            if (!vistos.has(pid)) {
                                results.push({
                                    productTitle: title, minPrice: price,
                                    oriMinPrice: obj.oriMinPrice || obj.originalPrice || obj.normalPrice || "0",
                                    productImage: img || "", id: pid,
                                    productDetailUrl: obj.productDetailUrl || obj.linkUrl || obj.itemUrl || "",
                                    couponCode: obj.couponCode || obj.promoCode || "",
                                    raw_string: JSON.stringify(obj).substring(0, 1000)
                                });
                                vistos.add(pid);
                            }
                        } else {
                            for (var key in obj) { try { findProducts(obj[key]); } catch(e){} }
                        }
                    }
                }

                var roots = [window._dida_config_, window.runParams, window.__INITIAL_DATA__, window.__PRERENDER_INJECTED__, window._page_config_, window.pageData];
                roots.forEach(r => { if(r) findProducts(r); });
                return results;
            """) or []

            total_brutos += len(produtos_brutos)
            ofertas_adicionadas = 0
            for item in produtos_brutos:
                try:
                    pid = str(item.get("id", ""))
                    if not pid or pid in pids_vistos:
                        continue
                    nome = item.get("productTitle", "")
                    img_final = item.get("productImage", "")
                    if img_final and not img_final.startswith("http"):
                        img_final = "https:" + img_final if img_final.startswith("//") else img_final

                    pdp_npi = ""
                    match_npi = re.search(r'pdp_npi=([^&\'"\\s]+)', item.get("raw_string", ""))
                    if match_npi:
                        pdp_npi = match_npi.group(1).replace("\\", "")

                    url_bruta = item.get("productDetailUrl", "")
                    out_link = url_bruta if url_bruta else f"https://pt.aliexpress.com/item/{pid}.html"
                    if not out_link.startswith("http"):
                        out_link = "https:" + out_link if out_link.startswith("//") else "https://pt.aliexpress.com" + out_link
                    out_link = out_link.split("?")[0]
                    if pdp_npi:
                        out_link += f"?pdp_npi={pdp_npi}"

                    p_novo = limpar_preco(item.get("minPrice", 0))
                    if p_novo < 20.0:
                        continue

                    p_antigo = limpar_preco(item.get("oriMinPrice", 0))
                    desconto_artificial = p_antigo <= p_novo
                    percent = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0

                    if percent < DESCONTO_MINIMO and not desconto_artificial:
                        continue

                    link_aff = gerar_link_afiliado(out_link, "aliexpress")
                    if not link_aff:
                        continue

                    promocoes.append({
                        "loja": "AliExpress",
                        "nome": truncar(nome, 60),
                        "antigo": fmt_brl(p_antigo) if not desconto_artificial else None,
                        "novo": fmt_brl(p_novo),
                        "porcentagem": percent,
                        "link": link_aff,
                        "imagem_url": otimizar_imagem(img_final, "AliExpress"),
                        "cupom": item.get("couponCode") or None,
                        "desconto_artificial": desconto_artificial,
                    })
                    pids_vistos.add(pid)
                    ofertas_adicionadas += 1
                    if ofertas_adicionadas >= 15:
                        break
                except Exception:
                    continue
    except Exception as e:
        erro_msg = str(e)

    if not promocoes and not erro_msg:
        erro_msg = f"0 ofertas válidas ({total_brutos} itens brutos no JSON)"
    _registrar_saude("AliExpress", len(promocoes), "" if promocoes else erro_msg, alertas)
    return promocoes


# ------------------------------------------
# 🥷 TÁTICA PROMOBIT (COM LAVA-JATO HTTP + AFILIADO EM TODAS AS LOJAS)
# ------------------------------------------
_INTERMEDIARIOS_REDIRECT = (
    "promobit",
    "awin",
    "zanox",
    "linksynergy",
    "admitad",
    "afilio",
    "lomadee",
    "pelando",
    "rstyle.me",
    "redir.",
    "click.",
    "meli.la",
    "mercadolivre.com/sec/",
    "amzn.to",
    "s.shopee",
    "shope.ee",
)

_DOMINIOS_LOJA_DESTINO = (
    "mercadolivre.com.br",
    "amazon.com.br",
    "shopee.com.br",
    "kabum.com.br",
    "aliexpress.com",
    "shein.com",
)


def _eh_url_intermediaria(url):
    u = (url or "").lower()
    return any(dom in u for dom in _INTERMEDIARIOS_REDIRECT)


def _eh_url_loja_final(url):
    u = (url or "").lower()
    if any(b in u for b in ("account-verification", "captcha", "risk/challenge", "/login")):
        return False
    return any(dom in u for dom in _DOMINIOS_LOJA_DESTINO)


def extrair_url_embutida(url):
    """Extrai a URL real do produto quando ela vem embutida em parâmetros de afiliado (ued, url, murl, ulp, etc.)."""
    if not url:
        return ""
    try:
        qs = dict(parse_qsl(urlparse(url).query))
        for chave in ("ued", "url", "murl", "ulp", "dl_target_url", "redirect", "target", "go"):
            val = qs.get(chave, "")
            if val:
                dec = urllib.parse.unquote(val)
                if dec.startswith("http") and _eh_url_loja_final(dec):
                    return dec
    except Exception:
        pass
    return ""


def _resolver_link_saida(link_out, driver=None):
    """Resolve redirecionamentos passo a passo via Location header (sem abrir a página pesada da loja/login)."""
    if not link_out:
        return ""

    embutida = extrair_url_embutida(link_out)
    if embutida:
        return embutida

    # 1) Segue hops HTTP manualmente com allow_redirects=False para capturar o Location antes de bater em login/WAF
    atual = link_out
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "pt-BR,pt;q=0.9",
    }
    try:
        sess = requests.Session()
        for _ in range(10):
            embutida = extrair_url_embutida(atual)
            if embutida:
                return embutida
            if _eh_url_loja_final(atual) and not _eh_url_intermediaria(atual):
                return atual
            resp = sess.get(atual, headers=headers, allow_redirects=False, timeout=10, stream=True)
            loc = resp.headers.get("Location") or resp.headers.get("location")
            resp.close()
            if not loc:
                break
            prox = urllib.parse.urljoin(atual, loc)
            embutida = extrair_url_embutida(prox)
            if embutida:
                return embutida
            if _eh_url_loja_final(prox) and not _eh_url_intermediaria(prox):
                return prox
            atual = prox
    except Exception:
        pass

    # 2) Fallback via Selenium (só se não resolveu via HTTP)
    if driver:
        try:
            carregar_pagina(driver, atual or link_out, timeout=20)
            for _ in range(12):
                url_atual = driver.current_url or ""
                embutida = extrair_url_embutida(url_atual)
                if embutida:
                    return embutida
                if url_atual and _eh_url_loja_final(url_atual) and not _eh_url_intermediaria(url_atual):
                    return url_atual
                t.sleep(1)
            return driver.current_url or ""
        except Exception:
            pass
    return atual if _eh_url_loja_final(atual) else ""


def coletar_via_promobit(driver, url_promobit, nome_loja, alertas=None):
    promocoes = []
    chave_saude = f"Promobit ({nome_loja})"
    if not driver:
        _registrar_saude(chave_saude, 0, "Driver Chrome indisponível", alertas)
        return promocoes

    print(f"🥷 Tática Promobit: buscando ofertas da {nome_loja}...")
    erro_msg = ""

    try:
        if not carregar_pagina(driver, url_promobit, timeout=25):
            _registrar_saude(chave_saude, 0, "Falha ao abrir página do Promobit", alertas)
            return promocoes
        t.sleep(5)
        rolar_pagina(driver, passos=3, pausa=1.5)

        ofertas_preliminares = driver.execute_script("""
            let vistos = new Set();
            let saida = [];
            let links = document.querySelectorAll('a[href*="/oferta/"]');
            for (let a of links) {
                try {
                    let href = a.href || '';
                    if (!href.includes('/oferta/')) continue;
                    let urlLimpa = href.split('?')[0];
                    if (vistos.has(urlLimpa)) continue;

                    let card = a.closest('article, li, div');
                    let p = a;
                    for (let i = 0; i < 4; i++) {
                        if (p && p.innerText && p.innerText.includes('R$')) { card = p; break; }
                        if (p) p = p.parentElement;
                    }
                    if (!card) continue;

                    let texto = (card.innerText || '').replace(/\\n/g, ' ');
                    let precos = texto.match(/R\\$\\s*[\\d.,]+/g);
                    if (!precos || precos.length === 0) continue;

                    let img = card.querySelector('img');
                    let imgUrl = img ? (img.src || img.getAttribute('data-src') || '') : '';
                    let titulo = '';
                    if (img && img.alt) titulo = img.alt.replace('Imagem da oferta', '').trim();
                    if (titulo.length < 6) {
                        let h = card.querySelector('h2, h3, p, span');
                        if (h) titulo = (h.innerText || '').trim();
                    }
                    if (titulo.length < 4) continue;

                    vistos.add(urlLimpa);
                    saida.push({
                        titulo: titulo,
                        precos: precos,
                        imagem: imgUrl,
                        url_promobit: urlLimpa
                    });
                } catch (e) {}
            }
            return saida;
        """) or []

        filtradas = []
        for it in ofertas_preliminares:
            t_low = (it.get("titulo") or "").lower()
            if any(p in t_low for p in ("cupom", "não perca", "off em", "oferta relâmpago", "% off", "ganhe")):
                continue
            valores = [limpar_preco(p) for p in it.get("precos", []) if limpar_preco(p) > 0]
            if not valores:
                continue
            p_novo = min(valores)
            p_antigo = max(valores) if len(valores) > 1 and max(valores) > p_novo else 0.0
            it["valor_novo"] = p_novo
            it["valor_antigo"] = p_antigo
            filtradas.append(it)

        limite = min(len(filtradas), MAX_PROMOBIT_POR_LOJA)
        print(f"🚀 Promobit ({nome_loja}): {len(filtradas)} achados, resolvendo top {limite}...")

        sem_link_out = 0
        falha_redirect = 0
        exemplo_falha = ""

        for item in filtradas[:limite]:
            try:
                if not carregar_pagina(driver, item["url_promobit"], timeout=20):
                    continue
                t.sleep(3)

                dados_pagina = driver.execute_script("""
                    let resultado = { link: '', cupom: null };
                    window.capturedOutUrl = '';
                    window.open = function(url) { window.capturedOutUrl = url; return null; };

                    let cupomBox = document.querySelector('[class*="coupon"], span[title="Copiar cupom"], div[style*="dashed"]');
                    if (cupomBox) resultado.cupom = cupomBox.innerText.trim();

                    // 1) Procura links diretos de saída (/out/, /redirect/, /ir/, /goto/)
                    for (let a of document.querySelectorAll('a[href]')) {
                        let href = a.href || '';
                        if (href.includes('/out/') || href.includes('/redirect/') || href.includes('/ir/') || href.includes('/goto/')) {
                            resultado.link = href; return resultado;
                        }
                    }
                    // 2) Procura <a> pelo texto do botão CTA
                    for (let a of document.querySelectorAll('a[href]')) {
                        let texto = (a.innerText || a.textContent || '').toLowerCase().trim();
                        if (texto.includes('ir à loja') || texto.includes('ir para a loja') || texto.includes('pegar promoção') || texto.includes('ver oferta')) {
                            resultado.link = a.href; return resultado;
                        }
                    }
                    // 3) Se o CTA for <button>, clica capturando window.open
                    for (let btn of document.querySelectorAll('button')) {
                        let texto = (btn.innerText || btn.textContent || '').toLowerCase().trim();
                        if (texto.includes('ir à loja') || texto.includes('ir para a loja') || texto.includes('pegar promoção')) {
                            btn.click();
                            if (window.capturedOutUrl) { resultado.link = window.capturedOutUrl; return resultado; }
                        }
                    }
                    return resultado;
                """) or {}

                link_out = dados_pagina.get("link", "")
                cupom_encontrado = dados_pagina.get("cupom") or None
                if not link_out:
                    sem_link_out += 1
                    continue

                link_final_loja = _resolver_link_saida(link_out, driver=driver)
                low_final = (link_final_loja or "").lower()
                if (
                    not link_final_loja
                    or "risk/challenge" in low_final
                    or "captcha" in low_final
                    or "account-verification" in low_final
                    or "promobit.com.br" in low_final
                ):
                    falha_redirect += 1
                    if not exemplo_falha:
                        exemplo_falha = (link_final_loja or link_out)[:90]
                    continue

                link_base = link_final_loja.split("?")[0]
                link_afiliado = gerar_link_afiliado(link_base, nome_loja)

                p_novo = item["valor_novo"]
                p_antigo = item["valor_antigo"]
                tem_antigo_real = p_antigo > p_novo
                pct = int(((p_antigo - p_novo) / p_antigo) * 100) if tem_antigo_real else 0

                promocoes.append({
                    "loja": nome_loja,
                    "nome": truncar(item["titulo"], 65),
                    "antigo": fmt_brl(p_antigo) if tem_antigo_real else None,
                    "novo": fmt_brl(p_novo),
                    "porcentagem": pct,
                    "link": link_afiliado,
                    "imagem_url": otimizar_imagem(item.get("imagem", ""), nome_loja),
                    "cupom": cupom_encontrado,
                    "desconto_artificial": not tem_antigo_real,
                    "origem_curada": True,
                })
            except Exception:
                continue

        if not promocoes:
            erro_msg = (
                f"0 resolvidas de {limite} (sem_btn={sem_link_out}, redir_falhou={falha_redirect}"
                f"{f', ex={exemplo_falha}' if exemplo_falha else ''})"
            )
    except Exception as e:
        erro_msg = str(e)

    _registrar_saude(chave_saude, len(promocoes), "" if promocoes else erro_msg, alertas)
    return promocoes


def sincronizar_cupons_awin(alertas=None):
    """Puxa cupons oficiais vigentes da API da Awin (se AWIN_API_TOKEN estiver configurado no .env)."""
    if not AWIN_API_TOKEN:
        return 0
    awin_id = os.getenv("AWIN_AFFILIATE_ID", "").strip()
    if not awin_id:
        return 0

    mid_para_loja = {str(v): k for k, v in AWIN_MIDS.items() if v}
    salvos = 0
    try:
        url = f"https://api.awin.com/publisher/{awin_id}/promotions"
        headers = {
            "Authorization": f"Bearer {AWIN_API_TOKEN}",
            "Content-Type": "application/json",
        }
        payload = {
            "filters": {
                "membership": "joined",
                "status": "active",
                "type": "voucher",
                "advertiserIds": [int(m) for m in mid_para_loja.keys() if m.isdigit()],
            },
            "pagination": {"page": 1, "pageSize": 100},
        }
        resp = requests.post(url, json=payload, headers=headers, timeout=20)
        if resp.status_code != 200:
            print(f"⚠️ API Cupons Awin HTTP {resp.status_code}: {resp.text[:140]}")
            return 0
        itens = (resp.json() or {}).get("data") or []
        for it in itens:
            adv_id = str(((it.get("advertiser") or {}).get("id")) or "")
            loja_key = mid_para_loja.get(adv_id)
            voucher = it.get("voucher") or {}
            codigo = (voucher.get("code") or "").strip()
            if not loja_key or not codigo:
                continue
            texto_desc = f"{it.get('title', '')} {it.get('description', '')} {it.get('terms', '')}"
            tipo, valor, minimo = extrair_regra_desconto_texto(texto_desc)
            if not tipo or valor <= 0:
                continue
            try:
                gestor.salvar_cupom(loja_key, codigo, tipo, valor, minimo=minimo, origem="awin", validade_horas=48)
                salvos += 1
            except Exception:
                continue
        if salvos:
            print(f"🎟️ API Awin: {salvos} cupom(ns) oficial(is) sincronizado(s)!")
    except Exception as e:
        print(f"⚠️ Erro ao sincronizar cupons Awin: {e}")
    return salvos


def _extrair_cards_ecommerce_js(driver, dominio_esperado, max_itens=25):
    """Extrator DOM genérico para vitrines VTEX/Next.js/Salesforce (Nike, Havaianas, Riachuelo, C&A)."""
    return driver.execute_script(
        """
        const dominio = arguments[0].toLowerCase();
        const maxItens = arguments[1];
        const vistos = new Set();
        const saida = [];
        const links = document.querySelectorAll('a[href]');

        for (const a of links) {
            if (saida.length >= maxItens) break;
            try {
                const href = (a.href || '').split('#')[0];
                const hrefLow = href.toLowerCase();
                if (!hrefLow.includes(dominio)) continue;
                if (
                    hrefLow.includes('/login') || hrefLow.includes('/carrinho') ||
                    hrefLow.includes('/cart') || hrefLow.includes('/checkout') ||
                    hrefLow.includes('/busca') || hrefLow.includes('/search') ||
                    hrefLow.includes('/central-de-atendimento') || hrefLow.includes('/institucional')
                ) continue;

                const urlLimpa = href.split('?')[0];
                if (urlLimpa.replace('https://', '').replace('http://', '').split('/').filter(Boolean).length < 2) continue;
                if (vistos.has(urlLimpa)) continue;

                let card = a;
                let melhor = null;
                for (let i = 0; i < 6; i++) {
                    if (!card) break;
                    const txt = (card.innerText || card.textContent || '');
                    const temPreco = txt.includes('R$');
                    const temImg = !!card.querySelector('img');
                    if (temPreco && temImg) {
                        // Evita subir para o grid inteiro
                        const qtdImgs = card.querySelectorAll('img').length;
                        if (qtdImgs <= 5) {
                            melhor = card;
                            break;
                        }
                    }
                    card = card.parentElement;
                }
                if (!melhor) continue;

                const texto = (melhor.innerText || melhor.textContent || '').replace(/\\s+/g, ' ').trim();
                const precos = texto.match(/R\\$\\s*[\\d.,]+/g);
                if (!precos || precos.length === 0) continue;

                const img = melhor.querySelector('img');
                let imgUrl = '';
                if (img) {
                    imgUrl = img.getAttribute('data-src') || img.currentSrc || img.src || '';
                    if (imgUrl.startsWith('//')) imgUrl = 'https:' + imgUrl;
                }

                let nome = (img && img.alt ? img.alt.trim() : '');
                if (nome.length < 8) {
                    const titEl = melhor.querySelector('h2, h3, h4, [class*="name"], [class*="title"], [class*="Name"], [class*="Title"], p');
                    if (titEl) nome = (titEl.innerText || titEl.textContent || '').trim();
                }
                if (nome.length < 8) {
                    const aTxt = (a.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (aTxt.length >= 8 && !aTxt.startsWith('R$')) nome = aTxt;
                }
                if (nome.length < 6) continue;

                let cupom = null;
                const mCupom = texto.match(/(?:cupom|use o cupom|código)[:\\s]+([A-Z0-9]{4,18})\\b/i);
                if (mCupom) cupom = mCupom[1].toUpperCase();

                vistos.add(urlLimpa);
                saida.push({
                    nome: nome,
                    link: urlLimpa,
                    imagem: imgUrl,
                    precos: precos,
                    texto: texto.substring(0, 450),
                    cupom: cupom
                });
            } catch (e) {}
        }
        return saida;
        """,
        dominio_esperado,
        max_itens,
    ) or []


def _coletar_loja_awin_generica(driver, nome_loja, dominio, alvos, alertas=None):
    """Coleta ofertas de lojas Awin (Nike, Havaianas, Riachuelo, C&A) separando vitrine geral e feminina."""
    promocoes = []
    if not driver:
        _registrar_saude(nome_loja, 0, "Driver Chrome indisponível", alertas)
        return promocoes

    tem_cupom_loja = bool(gestor.listar_cupons(loja=nome_loja))
    vistos_url = set()
    total_brutos = 0
    erro_msg = ""

    for alvo in alvos:
        try:
            if not carregar_pagina(driver, alvo["url"], timeout=25):
                continue
            t.sleep(5)
            rolar_pagina(driver, passos=3, pausa=1.6)

            itens = _extrair_cards_ecommerce_js(driver, dominio, max_itens=25)
            total_brutos += len(itens)

            for item in itens:
                try:
                    url_prod = item.get("link", "")
                    if not url_prod or url_prod in vistos_url:
                        continue

                    # Filtra valores de parcela (ex: "10x de R$ 19,90") pegando valores reais do produto
                    texto = item.get("texto", "")
                    texto_sem_parcela = re.sub(r"\d+\s*x\s*(?:de\s*)?R\$\s*[\d.,]+", " ", texto, flags=re.IGNORECASE)
                    precos_limpos = re.findall(r"R\$\s*[\d.,]+", texto_sem_parcela) or item.get("precos", [])
                    valores = sorted({limpar_preco(p) for p in precos_limpos if limpar_preco(p) >= 15.0})
                    if not valores:
                        continue

                    p_novo = valores[0]
                    p_antigo = valores[-1] if len(valores) > 1 and valores[-1] > p_novo else 0.0
                    pct = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0

                    if pct == 0:
                        m_off = re.search(r"(\d{1,2})\s*%\s*(?:off|desc)?", texto, re.IGNORECASE)
                        if m_off:
                            pct_b = int(m_off.group(1))
                            if DESCONTO_MINIMO <= pct_b <= 85:
                                pct = pct_b
                                p_antigo = p_novo / (1.0 - pct / 100.0)

                    # Se não tem desconto nativo na vitrine, só aceita se a loja tiver cupom ativo para embutir!
                    desconto_artificial = pct < DESCONTO_MINIMO or p_antigo <= p_novo
                    if desconto_artificial and not tem_cupom_loja:
                        continue

                    promo = {
                        "loja": nome_loja,
                        "nome": truncar(item.get("nome", f"Oferta {nome_loja}"), 65),
                        "antigo": fmt_brl(p_antigo) if p_antigo > p_novo else None,
                        "novo": fmt_brl(p_novo),
                        "porcentagem": pct,
                        "link": gerar_link_afiliado(url_prod, nome_loja),
                        "imagem_url": item.get("imagem", ""),
                        "cupom": item.get("cupom"),
                        "desconto_artificial": desconto_artificial,
                        "secao_feminina": bool(alvo.get("secao_feminina", False)),
                        "somente_feminino": bool(alvo.get("somente_feminino", False)),
                    }
                    promo = gestor.aplicar_melhor_cupom(promo)
                    if promo.get("porcentagem", 0) < DESCONTO_MINIMO:
                        continue

                    vistos_url.add(url_prod)
                    promocoes.append(promo)
                except Exception:
                    continue
        except Exception as e:
            erro_msg = str(e)

    if not promocoes and not erro_msg:
        erro_msg = f"0 ofertas válidas ({total_brutos} cards vistos)"
    _registrar_saude(nome_loja, len(promocoes), "" if promocoes else erro_msg, alertas)
    return promocoes


def coletar_nike(driver, alertas=None):
    alvos = [
        {"url": "https://www.nike.com.br/nav/ofertas/ofertas", "secao_feminina": False},
        {"url": "https://www.nike.com.br/nav/genero/feminino/ofertas/ofertas", "secao_feminina": True},
    ]
    return _coletar_loja_awin_generica(driver, "Nike", "nike.com.br", alvos, alertas=alertas)


def coletar_havaianas(driver, alertas=None):
    alvos = [
        {"url": "https://www.havaianas.com.br/outlet", "secao_feminina": False},
        {"url": "https://www.havaianas.com.br/feminino/outlet", "secao_feminina": True},
    ]
    return _coletar_loja_awin_generica(driver, "Havaianas", "havaianas.com.br", alvos, alertas=alertas)


def coletar_riachuelo(driver, alertas=None):
    alvos = [
        {"url": "https://www.riachuelo.com.br/ofertas", "secao_feminina": False},
        {"url": "https://www.riachuelo.com.br/feminino/ofertas", "secao_feminina": True},
    ]
    return _coletar_loja_awin_generica(driver, "Riachuelo", "riachuelo.com.br", alvos, alertas=alertas)


def coletar_cea(driver, alertas=None):
    alvos = [
        {"url": "https://www.cea.com.br/ofertas", "secao_feminina": False},
        {"url": "https://www.cea.com.br/moda-feminina/ofertas", "secao_feminina": True},
    ]
    return _coletar_loja_awin_generica(driver, "C&A", "cea.com.br", alvos, alertas=alertas)


def coletar_cupons_promobit(driver, alertas=None):
    cupons_encontrados = []
    if not driver:
        _registrar_saude("Cupons Promobit", 0, "Driver Chrome indisponível", alertas)
        return cupons_encontrados

    print("🥷 Tática Promobit: buscando cupons para embutir nas ofertas...")

    lojas_config = {
        "amazon": {"url": "https://www.promobit.com.br/cupons/loja/amazon/", "logo": "https://i.ibb.co/MyXH5bLT/logo-amazon.png"},
        "aliexpress": {"url": "https://www.promobit.com.br/cupons/loja/aliexpress/", "logo": "https://i.ibb.co/ZRR7z94s/logo-ali.png"},
        "shopee": {"url": "https://www.promobit.com.br/cupons/loja/shopee/", "logo": "https://i.ibb.co/RGyHfp1R/logo-shopee.png"},
        "mercado livre": {"url": "https://www.promobit.com.br/cupons/loja/mercado-livre/", "logo": "https://i.ibb.co/nM9Yprn8/logo-mercado.png"},
        "kabum": {"url": "https://www.promobit.com.br/cupons/loja/kabum/", "logo": "https://i.ibb.co/KcHd1Lw2/kabum.png"},
        "nike": {"url": "https://www.promobit.com.br/cupons/loja/nike/", "logo": ""},
        "havaianas": {"url": "https://www.promobit.com.br/cupons/loja/havaianas/", "logo": ""},
        "riachuelo": {"url": "https://www.promobit.com.br/cupons/loja/riachuelo/", "logo": ""},
        "cea": {"url": "https://www.promobit.com.br/cupons/loja/c-a/", "logo": ""},
    }

    invalidos = [
        "MERCADO", "LIVRE", "AMAZON", "SHOPEE", "IFOOD", "MAGALU", "MAGAZINE", "LUIZA",
        "KABUM", "NETSHOES", "ALIEXPRESS", "CUPOM", "GRUPO", "WHATSAPP", "PROMOBIT",
        "OFERTA", "OFERTAS", "ENTRAR", "LIBERADO", "OFF", "DESCONTO", "EXCLUSIVO",
        "COMPRAS", "ACIMA", "REGRAS", "APROVEITE", "APP", "SITE", "VÁLIDO",
        "SELECIONADOS", "LISTA", "ALERTAS",
    ]

    for nome_loja, dados in lojas_config.items():
        try:
            if not carregar_pagina(driver, dados["url"], timeout=22):
                continue
            t.sleep(4)
            driver.execute_script("window.scrollTo(0, 400);")
            t.sleep(1.5)

            dados_cupom = driver.execute_script("""
                window.capturedOutUrl = '';
                window.open = function(url) { window.capturedOutUrl = url; return null; };

                let botoes = Array.from(document.querySelectorAll('button, a, div, span')).filter(el =>
                    el.innerText && el.innerText.trim().toLowerCase() === 'pegar cupom'
                );
                let btn = botoes.sort((a, b) => b.querySelectorAll('*').length - a.querySelectorAll('*').length).pop();
                if (!btn) return null;

                let card = btn.closest('div');
                let parent = btn.parentElement;
                for (let i = 0; i < 6; i++) {
                    if (parent && parent.innerText && parent.innerText.length > 30) { card = parent; break; }
                    if (parent) parent = parent.parentElement;
                }

                let title = "Cupom Oculto";
                if (card) {
                    let txts = Array.from(card.querySelectorAll('p, h2, h3, span, div')).filter(
                        e => e.innerText && e.innerText.length > 15 && !e.innerText.toLowerCase().includes('pegar cupom')
                    );
                    if (txts.length > 0) title = txts[0].innerText.split('\\n')[0];
                }

                btn.click();
                if (btn.parentElement) btn.parentElement.click();
                return { titulo: title };
            """)

            if not dados_cupom:
                continue

            titulo = dados_cupom["titulo"]
            t.sleep(5)

            modal_dados = driver.execute_script(rf"""
                let res = {{codigo: '', link_out: window.capturedOutUrl}};
                let invalidos = {json.dumps(invalidos)};

                function isValido(c) {{
                    if (!c) return false;
                    c = c.toUpperCase().trim();
                    if (/[\s%]/.test(c)) return false;
                    if (c.length < 3 || c.length > 20) return false;
                    if (invalidos.includes(c)) return false;
                    return true;
                }}

                for (let i of document.querySelectorAll('input[readonly], input[type="text"]')) {{
                    if (isValido(i.value)) {{ res.codigo = i.value.trim(); break; }}
                }}
                if (!res.codigo) {{
                    for (let el of document.querySelectorAll('div, span, p, b, strong')) {{
                        let txt = (el.innerText || '').trim();
                        if (isValido(txt)) {{
                            let style = window.getComputedStyle(el);
                            if (style.borderStyle.includes('dashed') || (typeof el.className === 'string' && el.className.toLowerCase().includes('copy'))) {{
                                res.codigo = txt; break;
                            }}
                        }}
                    }}
                }}
                if (!res.codigo) {{
                    let match = document.body.innerText.match(/(?:código|cupom)[:\s]+([a-zA-Z0-9]{{3,20}})\b/i);
                    if (match && isValido(match[1])) res.codigo = match[1].toUpperCase();
                }}
                if (!res.link_out) {{
                    for (let a of document.querySelectorAll('a')) {{
                        let href = a.href || '';
                        let txt = (a.innerText || '').toLowerCase();
                        if (href.includes('/out/') || href.includes('/redirect/') || txt.includes('loja') || txt.includes('comprar')) {{
                            if (!href.includes('whatsapp') && !href.includes('/cupons/')) {{
                                res.link_out = href; break;
                            }}
                        }}
                    }}
                }}
                return res;
            """) or {}

            codigo = modal_dados.get("codigo", "")
            link_out = modal_dados.get("link_out", "")

            match_tit = re.search(r"(?:cupom|código)(?!\s+liberado)[\s:]*([A-Za-z0-9]+)", titulo, re.IGNORECASE)
            if match_tit:
                possivel = match_tit.group(1).upper()
                if possivel not in invalidos:
                    codigo = possivel

            if not link_out:
                continue
            if not codigo or not codigo.strip():
                codigo = "Aplicado no Link!"

            link_final_loja = _resolver_link_saida(link_out, driver=driver)
            if not link_final_loja or "promobit" in link_final_loja.lower() or "traffic/error" in link_final_loja.lower():
                homes = {
                    "amazon": "https://www.amazon.com.br/",
                    "aliexpress": "https://pt.aliexpress.com/",
                    "shopee": "https://shopee.com.br/",
                    "mercado livre": "https://www.mercadolivre.com.br/",
                    "kabum": "https://www.kabum.com.br/",
                    "nike": "https://www.nike.com.br/",
                    "havaianas": "https://www.havaianas.com.br/",
                    "riachuelo": "https://www.riachuelo.com.br/",
                    "cea": "https://www.cea.com.br/",
                }
                link_final_loja = homes.get(nome_loja, "https://www.promobit.com.br/")

            link_base = link_final_loja.split("?")[0]
            if nome_loja != "ifood":
                link_final_loja = gerar_link_afiliado(link_base, nome_loja)

            # Salva cupons com código + regra de desconto no Motor de Cupons para embutir nas ofertas!
            if codigo and codigo != "Aplicado no Link!":
                tipo_d, val_d, min_d = extrair_regra_desconto_texto(titulo)
                if tipo_d and val_d > 0:
                    try:
                        gestor.salvar_cupom(nome_loja, codigo, tipo_d, val_d, minimo=min_d, origem="promobit", validade_horas=48)
                        print(f"🎟️ Cupom salvo para embutir [{nome_loja.upper()}]: {codigo} (-{val_d}{'%' if tipo_d == 'percentual' else ' R$'})")
                    except Exception:
                        pass

            if POSTAR_CUPOM_PURO:
                cupons_encontrados.append({
                    "is_cupom_puro": True,
                    "loja": nome_loja.title(),
                    "nome": truncar(titulo, 80),
                    "antigo": "N/A",
                    "novo": "N/A",
                    "porcentagem": 0,
                    "link": link_final_loja,
                    "imagem_url": dados["logo"],
                    "cupom": codigo,
                })
        except Exception as e:
            print(f"⚠️ Erro cupom {nome_loja}: {e}")
            continue

    total_cupons_ativos = len(gestor.listar_cupons())
    _registrar_saude(
        "Cupons Promobit",
        len(cupons_encontrados) if POSTAR_CUPOM_PURO else total_cupons_ativos,
        "" if (cupons_encontrados or total_cupons_ativos) else "Nenhum cupom ativo extraído",
        alertas,
    )
    return cupons_encontrados


def coletar_todas_promocoes(alertas=None):
    todas_promocoes = []
    if alertas is None:
        alertas = []

    # 0) Sincroniza cupons oficiais da Awin (se AWIN_API_TOKEN configurado) antes dos scrapers
    sincronizar_cupons_awin(alertas=alertas)

    # 1) Shopee roda SEMPRE, mesmo que o Chrome tenha problema!
    todas_promocoes.extend(coletar_shopee(driver=None, alertas=alertas))
    if FEMININO_ATIVO:
        todas_promocoes.extend(coletar_shopee_feminino(driver=None, alertas=alertas))

    # 2) Scrapers que usam Selenium (serializados pelo lock para nunca colidir com Twitter ou /testar)
    with _LOCK_CHROME:
        if sys.platform != "win32":
            os.system("pkill -9 -f chrome > /dev/null 2>&1")
            os.system("pkill -9 -f chromedriver > /dev/null 2>&1")
            t.sleep(1.5)

        driver = configurar_driver_unico()
        if driver is None:
            _registrar_saude("Chrome/Selenium", 0, "Falha ao iniciar undetected-chromedriver", alertas)
            return todas_promocoes

        try:
            # Coleta cupons do Promobit ANTES das lojas para já embutir nas ofertas da rodada!
            if _driver_vivo(driver):
                todas_promocoes.extend(coletar_cupons_promobit(driver, alertas=alertas))

            coletores_chrome = [
                coletar_kabum,
                coletar_amazon,
                coletar_mercadolivre,
                coletar_nike,
                coletar_havaianas,
                coletar_riachuelo,
                coletar_cea,
                coletar_aliexpress,
            ]
            if FEMININO_ATIVO:
                coletores_chrome.insert(2, coletar_amazon_feminino)
            for coletor_fn in coletores_chrome:
                if not _driver_vivo(driver):
                    print("🔄 Driver Chrome caiu — reiniciando automaticamente...")
                    driver = configurar_driver_unico()
                if driver:
                    todas_promocoes.extend(coletor_fn(driver, alertas=alertas))

            # Reinicia o Chrome antes do bloco Promobit para liberar memória
            try:
                if driver:
                    driver.quit()
            except Exception:
                pass
            driver = configurar_driver_unico()
            if driver:
                lojas_promobit = [
                    ("https://www.promobit.com.br/promocoes/loja/mercado-livre/", "Mercado Livre"),
                    ("https://www.promobit.com.br/promocoes/loja/amazon/", "Amazon"),
                    ("https://www.promobit.com.br/promocoes/loja/shopee/", "Shopee"),
                    ("https://www.promobit.com.br/promocoes/loja/nike/", "Nike"),
                    ("https://www.promobit.com.br/promocoes/loja/c-a/", "C&A"),
                    ("https://www.promobit.com.br/promocoes/loja/riachuelo/", "Riachuelo"),
                    ("https://www.promobit.com.br/promocoes/loja/havaianas/", "Havaianas"),
                    ("https://www.promobit.com.br/promocoes/loja/shein/", "Shein"),
                    ("https://www.promobit.com.br/promocoes/loja/kabum/", "Kabum"),
                ]
                for url_p, nome_p in lojas_promobit:
                    if not _driver_vivo(driver):
                        driver = configurar_driver_unico()
                    if driver:
                        todas_promocoes.extend(coletar_via_promobit(driver, url_p, nome_p, alertas=alertas))
        finally:
            if driver:
                try:
                    driver.quit()
                except Exception:
                    pass

    return todas_promocoes


def testar_loja_isolada(chave_loja):
    """Executa apenas uma loja sob demanda (usado pelo comando /testar)."""
    chave = (chave_loja or "").strip().lower()
    if chave == "shopee":
        return coletar_shopee(driver=None)
    if chave in ("shopee_feminino", "shopee_fem"):
        return coletar_shopee_feminino(driver=None)

    with _LOCK_CHROME:
        driver = configurar_driver_unico()
        if not driver:
            raise RuntimeError("Não foi possível iniciar o navegador Chrome na VPS.")
        try:
            mapa = {
                "amazon": lambda: coletar_amazon(driver),
                "amazon_feminino": lambda: coletar_amazon_feminino(driver),
                "amazon_fem": lambda: coletar_amazon_feminino(driver),
                "ml": lambda: coletar_mercadolivre(driver),
                "mercadolivre": lambda: coletar_mercadolivre(driver),
                "kabum": lambda: coletar_kabum(driver),
                "nike": lambda: coletar_nike(driver),
                "havaianas": lambda: coletar_havaianas(driver),
                "riachuelo": lambda: coletar_riachuelo(driver),
                "cea": lambda: coletar_cea(driver),
                "c&a": lambda: coletar_cea(driver),
                "aliexpress": lambda: coletar_aliexpress(driver),
                "cupons": lambda: coletar_cupons_promobit(driver),
                "promobit_ml": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/mercado-livre/", "Mercado Livre"),
                "promobit_amazon": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/amazon/", "Amazon"),
                "promobit_shopee": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/shopee/", "Shopee"),
                "promobit_nike": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/nike/", "Nike"),
                "promobit_cea": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/c-a/", "C&A"),
                "promobit_riachuelo": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/riachuelo/", "Riachuelo"),
                "promobit_havaianas": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/havaianas/", "Havaianas"),
                "promobit_kabum": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/kabum/", "Kabum"),
                "promobit_shein": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/shein/", "Shein"),
                "promobit_aliexpress": lambda: coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/aliexpress/", "AliExpress"),
            }
            if chave not in mapa:
                opcoes = ", ".join(sorted(set(mapa.keys()) | {"shopee", "shopee_feminino"}))
                raise ValueError(f"Loja '{chave_loja}' não reconhecida. Opções: {opcoes}")
            return mapa[chave]()
        finally:
            try:
                driver.quit()
            except Exception:
                pass


# ==========================================
# 📡 ENVIOS DE MENSAGEM (WHATSAPP, TELEGRAM, DISCORD, X)
# ==========================================
_wpp_destinos_fem_cache = None


def _norm_nome_grupo(txt):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(txt or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s.lower()).strip()


def resolver_destinos_wpp_feminino():
    """Retorna os JIDs de WhatsApp do grupo CAÇADORA DE OFERTAS 001 (via .env ou auto-descoberta na Uazapi)."""
    global _wpp_destinos_fem_cache
    if WPP_DESTINOS_FEMININO:
        return list(WPP_DESTINOS_FEMININO)
    if _wpp_destinos_fem_cache is not None:
        return list(_wpp_destinos_fem_cache)
    if not UAZAPI_TOKEN or not WPP_GRUPO_FEMININO_NOME:
        return []

    alvo = _norm_nome_grupo(WPP_GRUPO_FEMININO_NOME)
    headers = {"token": UAZAPI_TOKEN, "Content-Type": "application/json"}
    encontrados = []

    for rota in ("/group/list", "/group/listall"):
        try:
            resp = requests.get(f"{UAZAPI_URL}{rota}", headers=headers, timeout=15)
            if resp.status_code != 200:
                continue
            dados = resp.json()
            grupos = dados if isinstance(dados, list) else (dados.get("groups") or dados.get("data") or [])
            for g in grupos:
                if not isinstance(g, dict):
                    continue
                nome = _norm_nome_grupo(g.get("Name") or g.get("name") or g.get("Subject") or g.get("subject") or "")
                jid = g.get("JID") or g.get("jid") or g.get("id") or ""
                if jid and (nome == alvo or alvo in nome):
                    encontrados.append(str(jid))
            if encontrados:
                break
        except Exception:
            continue

    if encontrados:
        _wpp_destinos_fem_cache = encontrados
        print(f"💄 Grupo feminino localizado na Uazapi ({WPP_GRUPO_FEMININO_NOME}): {', '.join(encontrados)}")
    else:
        print(
            f"⚠️ Grupo '{WPP_GRUPO_FEMININO_NOME}' não localizado automaticamente na Uazapi — "
            f"defina WPP_DESTINOS_FEMININO=<id>@g.us no .env."
        )
    return list(encontrados)


def formatar_mensagem_wpp(promo):
    nicho = promo.get("nicho", "geral")
    if nicho == "feminino":
        return formatar_mensagem_wpp_feminino(promo)

    is_cupom_puro = promo.get("is_cupom_puro", False)
    cupom_bruto = promo.get("cupom")
    cupom_texto = cupom_bruto.strip() if cupom_bruto else ""

    if is_cupom_puro:
        if cupom_texto == "Aplicado no Link!":
            return (
                f"NOVO CUPOM {promo['loja'].upper()}\n\n"
                f"⚠️ *cupom:* _Aplicado no Link!_ 🎫\n"
                f"{promo['nome']}\n\n"
                f"↪️ *Ative aqui e pesquise pelo produto desejado:*\n"
                f"{promo['link']} 😎"
            )
        return (
            f"🚨 *Cupom {promo['loja']}*\n\n"
            f"🏷️ {promo['nome']}\n\n"
            f"🎟️ *Cupom:* {cupom_texto}\n\n"
            f"🛒 *Resgate aqui:* {promo['link']}\n\n"
            f"🚀 *Mais ofertas e cupons:* {LINK_GRUPO_WHATSAPP}"
        )

    mensagem = f"🚨 *Oferta {promo['loja']}*\n\n"
    if promo.get("menor_preco_historico"):
        mensagem += "📉 *MENOR PREÇO JÁ REGISTRADO!*\n"
    gancho_ia = promo.get("gancho_ia")
    if gancho_ia:
        mensagem += f"_{gancho_ia}_\n\n"
    mensagem += f"🏷️ *{promo['nome']}*\n"

    if promo.get("antigo") and promo.get("porcentagem", 0) > 0:
        mensagem += f"❌ De: ~{promo['antigo']}~\n"
        mensagem += f"✅ Por: *{promo['novo']}* ({promo['porcentagem']}% OFF!)\n\n"
    else:
        mensagem += f"✅ Por: *{promo['novo']}* 🔥\n\n"

    if cupom_texto and cupom_texto != "Ver na página!":
        mensagem += f"🎟️ Use o cupom: {cupom_texto}\n"

    mensagem += f"\n🛒 *Resgate aqui:* {promo['link']}\n\n"
    mensagem += f"🔗 *Mais ofertas e cupons:* {LINK_GRUPO_WHATSAPP}"
    return mensagem


def formatar_mensagem_wpp_feminino(promo):
    """Formatação limpa, direta e de alta credibilidade (estilo DICADAJUH / Achadinhos) para CAÇADORA DE OFERTAS 001."""
    cupom_bruto = promo.get("cupom")
    cupom_texto = cupom_bruto.strip() if cupom_bruto else ""
    nome_limpo = str(promo.get("nome", "")).rstrip(".").strip()

    mensagem = f"🛍️ *{nome_limpo}*\n\n"
    if promo.get("menor_preco_historico"):
        mensagem += "💎 _Menor preço já registrado_\n"

    if promo.get("antigo") and promo.get("porcentagem", 0) > 0:
        mensagem += f"de ~{promo['antigo']}~\n"
        mensagem += f"por *{promo['novo']}* 🔥\n"
    else:
        mensagem += f"por *{promo['novo']}* 🔥\n"

    if cupom_texto and cupom_texto != "Ver na página!":
        mensagem += f"\n🎟️ cupom: *{cupom_texto}*\n"

    mensagem += f"\n🔗 Compre aqui: {promo['link']}\n\n"
    mensagem += f"💌 grupo com vagas: {LINK_GRUPO_WHATSAPP_FEMININO}"
    return mensagem


def enviar_whatsapp(texto_promocao, imagem_url=None, destinos=None):
    lista_destinos = destinos if destinos is not None else WPP_DESTINOS
    if not UAZAPI_TOKEN or not lista_destinos:
        print("⚠️ UAZAPI_TOKEN ou destinos WhatsApp não configurados — envio ignorado.")
        return False

    headers = {"token": UAZAPI_TOKEN, "Content-Type": "application/json"}
    try:
        b64_data = None
        if imagem_url and imagem_url.startswith("http"):
            try:
                res_img = requests.get(imagem_url, timeout=12)
                if res_img.status_code == 200:
                    buffer = io.BytesIO()
                    img = Image.open(io.BytesIO(res_img.content))
                    if img.mode in ("RGBA", "P"):
                        img = img.convert("RGB")
                    img.save(buffer, format="JPEG")
                    b64_string = base64.b64encode(buffer.getvalue()).decode("utf-8")
                    b64_data = f"data:image/jpeg;base64,{b64_string}"
            except Exception:
                pass

        for id_destino in lista_destinos:
            enviou_com_foto = False
            if b64_data:
                payload_media = {
                    "number": id_destino,
                    "type": "image",
                    "file": b64_data,
                    "caption": texto_promocao,
                    "text": texto_promocao,
                }
                res = requests.post(f"{UAZAPI_URL}/send/media", json=payload_media, headers=headers, timeout=20)
                if res.status_code in (200, 201):
                    enviou_com_foto = True
                else:
                    print(f"⚠️ Uazapi /send/media ({id_destino}) HTTP {res.status_code}: {res.text[:120]}")

            if not enviou_com_foto:
                payload_text = {"number": id_destino, "text": texto_promocao}
                res_txt = requests.post(f"{UAZAPI_URL}/send/text", json=payload_text, headers=headers, timeout=15)
                if res_txt.status_code not in (200, 201):
                    print(f"⚠️ Uazapi /send/text ({id_destino}) HTTP {res_txt.status_code}: {res_txt.text[:120]}")
                    return False

        return True
    except Exception as e:
        print(f"⚠️ Falha no disparo Uazapi: {e}")
        return False


def _enviar_convite_para(destinos, texto_convite, nome_arquivo_img):
    if not UAZAPI_TOKEN or not destinos:
        return
    headers = {"token": UAZAPI_TOKEN, "Content-Type": "application/json"}
    base_nome, _ = os.path.splitext(nome_arquivo_img)
    candidatos = [
        nome_arquivo_img,
        f"{base_nome}.png",
        f"{base_nome}.jpg",
        f"{base_nome}.jpeg",
    ]
    caminho_imagem = None
    for cand in candidatos:
        p = os.path.join(BASE_DIR, cand)
        if os.path.exists(p):
            caminho_imagem = p
            break

    try:
        b64_data = None
        if caminho_imagem:
            mime = "image/jpeg" if caminho_imagem.lower().endswith((".jpg", ".jpeg")) else "image/png"
            with open(caminho_imagem, "rb") as image_file:
                b64_string = base64.b64encode(image_file.read()).decode("utf-8")
                b64_data = f"data:{mime};base64,{b64_string}"

        for id_destino in destinos:
            enviou_com_foto = False
            if b64_data:
                payload_media = {
                    "number": id_destino,
                    "type": "image",
                    "file": b64_data,
                    "caption": texto_convite,
                    "text": texto_convite,
                }
                res = requests.post(f"{UAZAPI_URL}/send/media", json=payload_media, headers=headers, timeout=20)
                if res.status_code in (200, 201):
                    enviou_com_foto = True
            if not enviou_com_foto:
                requests.post(
                    f"{UAZAPI_URL}/send/text",
                    json={"number": id_destino, "text": texto_convite},
                    headers=headers,
                    timeout=15,
                )
    except Exception as e:
        print(f"⚠️ Erro no envio de convite: {e}")


def enviar_mensagem_convite():
    texto_geral = (
        "🚀 *AJUDE O NOSSO GRUPO A CRESCER!*\n\n"
        "Está curtindo as promoções e economizando muito nas compras? "
        "Compartilhe o nosso grupo e nosso canal com seus amigos e familiares para eles não perderem esses achados também!\n\n"
        f"👉 *Link do Grupo:* {LINK_GRUPO_WHATSAPP}\n\n"
        f"👉 *Link do Canal:* {LINK_CANAL_WHATSAPP}\n\n"
        "Quanto mais gente no grupo, mais ofertas exclusivas e cupons secretos nós conseguimos trazer! 🔥"
    )
    _enviar_convite_para(WPP_DESTINOS, texto_geral, "convite.png")

    if FEMININO_ATIVO:
        destinos_fem = resolver_destinos_wpp_feminino()
        if destinos_fem:
            texto_fem = (
                "✨ *CONVIDE SUAS AMIGAS PARA A CAÇADORA DE OFERTAS!*\n\n"
                "Está amando os achadinhos de perfumaria, cabelos, skincare, moda e grandes marcas? "
                "Compartilhe o link do grupo com suas amigas pra elas economizarem também! 💖\n\n"
                f"💌 *Link do Grupo:* {LINK_GRUPO_WHATSAPP_FEMININO}\n\n"
                "Aqui só entra desconto real em marcas que a gente ama! 🛍️"
            )
            _enviar_convite_para(destinos_fem, texto_fem, "convite_feminino.png")


async def enviar_telegram(loja, nome, antigo, novo, porcentagem, link, imagem_url, cupom=None, **kwargs):
    if not TOKEN_TELEGRAM or not CHAT_ID:
        return

    loja_esc = htmllib.escape(str(loja or ""))
    nome_esc = htmllib.escape(str(nome or ""))
    cupom_esc = htmllib.escape(str(cupom or ""))
    link_esc = htmllib.escape(str(link or ""))
    is_cupom_puro = kwargs.get("is_cupom_puro", False)

    if is_cupom_puro:
        if cupom and cupom.strip() == "Aplicado no Link!":
            texto = (
                f"#anuncio\n\n"
                f"<b>NOVO CUPOM {loja_esc.upper()}</b>\n\n"
                f"⚠️ <b>cupom:</b> <i>Aplicado no Link!</i> 🎫\n"
                f"{nome_esc}\n\n"
                f"↪️ <b>Ative aqui e pesquise pelo produto desejado:</b>\n"
                f"{link_esc} 😎\n\n"
                f"🚀 <b>Mais ofertas e cupons:</b> {LINK_GRUPO_WHATSAPP}"
            )
        else:
            texto = (
                f"#anuncio\n\n"
                f"🚨 <b>Cupom {loja_esc}</b>\n\n"
                f"🏷️ {nome_esc}\n\n"
                f"🎟️ <b>Cupom:</b> <code>{cupom_esc}</code>\n\n"
                f"🛒 <b>Resgate aqui:</b> {link_esc}\n\n"
                f"🚀 <b>Mais ofertas e cupons:</b> {LINK_GRUPO_WHATSAPP}"
            )
    else:
        gancho_ia = kwargs.get("gancho_ia")
        texto = f"#anuncio\n\n🚨 <b>Oferta {loja_esc}</b>\n\n"
        if kwargs.get("menor_preco_historico"):
            texto += "📉 <b>MENOR PREÇO JÁ REGISTRADO!</b>\n"
        if gancho_ia:
            texto += f"<i>{htmllib.escape(str(gancho_ia))}</i>\n\n"
        texto += f"🏷️ <b>{nome_esc}</b>\n"
        if antigo and porcentagem and int(porcentagem) > 0:
            texto += (
                f"❌ De: <s>{htmllib.escape(str(antigo))}</s>\n"
                f"✅ Por: <b>{htmllib.escape(str(novo))}</b> ({porcentagem}% OFF!)\n"
            )
        else:
            texto += f"✅ Por: <b>{htmllib.escape(str(novo))}</b> 🔥\n"
        if cupom and cupom != "Ver na página!":
            texto += f"\n🎟️ Use o cupom: <code>{cupom_esc}</code>\n"
        texto += f"\n🛒 <b>Resgate aqui:</b> {link_esc}\n\n"
        texto += f"🔗 <b>Mais ofertas e cupons:</b> {LINK_GRUPO_WHATSAPP}"

    payload = {"chat_id": CHAT_ID, "parse_mode": "HTML"}
    if imagem_url and str(imagem_url).startswith("http"):
        url_api = f"https://api.telegram.org/bot{TOKEN_TELEGRAM}/sendPhoto"
        payload["photo"] = imagem_url
        payload["caption"] = texto
    else:
        url_api = f"https://api.telegram.org/bot{TOKEN_TELEGRAM}/sendMessage"
        payload["text"] = texto

    try:
        resposta = await asyncio.to_thread(requests.post, url_api, json=payload, timeout=15)
        if resposta.status_code != 200 and imagem_url:
            url_fallback = f"https://api.telegram.org/bot{TOKEN_TELEGRAM}/sendMessage"
            payload_fallback = {
                "chat_id": CHAT_ID,
                "text": texto,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            await asyncio.to_thread(requests.post, url_fallback, json=payload_fallback, timeout=15)
    except Exception as e:
        print(f"⚠️ Erro Telegram: {e}")


async def enviar_telegram_texto(chat_id, texto):
    if not TOKEN_TELEGRAM or not chat_id:
        return
    try:
        await asyncio.to_thread(
            requests.post,
            f"https://api.telegram.org/bot{TOKEN_TELEGRAM}/sendMessage",
            json={"chat_id": chat_id, "text": texto[:4000], "disable_web_page_preview": True},
            timeout=15,
        )
    except Exception as e:
        print(f"⚠️ Erro ao enviar mensagem Telegram admin: {e}")


async def enviar_discord_embed(canal, loja, nome, antigo, novo, porcentagem, link, imagem_url, cupom=None, **kwargs):
    if not canal or not BOT_TOKEN:
        return
    url_api = f"https://discord.com/api/v9/channels/{canal}/messages"
    headers = {"Authorization": f"Bot {BOT_TOKEN}", "Content-Type": "application/json"}
    is_cupom_puro = kwargs.get("is_cupom_puro", False)

    if is_cupom_puro:
        if cupom and cupom.strip() == "Aplicado no Link!":
            descricao = (
                f"⚠️ **cupom:** *Aplicado no Link!* 🎫\n{nome}\n\n"
                f"↪️ **Ative aqui e pesquise pelo produto desejado:**\n{link} 😎\n\n"
                f"🚀 **Mais ofertas:** [Entre no nosso grupo VIP!]({LINK_GRUPO_WHATSAPP})"
            )
        else:
            descricao = (
                f"🏷️ {nome}\n\n🎟️ **Cupom:** `{cupom}`\n\n"
                f"🛒 **Resgate aqui:** {link}\n\n"
                f"🚀 **Mais ofertas e cupons:** [Entre no nosso grupo VIP!]({LINK_GRUPO_WHATSAPP})"
            )
        embed = {
            "title": f"NOVO CUPOM {loja.upper()}",
            "description": descricao,
            "color": 3447003,
            "image": {"url": imagem_url} if imagem_url else {},
        }
    else:
        gancho_ia = kwargs.get("gancho_ia")
        descricao = ""
        if kwargs.get("menor_preco_historico"):
            descricao += "📉 **MENOR PREÇO JÁ REGISTRADO!**\n"
        if gancho_ia:
            descricao += f"*{gancho_ia}*\n\n"
        descricao += f"🏷️ **{nome[:100]}**\n"
        if antigo and porcentagem and int(porcentagem) > 0:
            descricao += f"❌ De: ~~{antigo}~~\n✅ Por: **{novo}** ({porcentagem}% OFF!)\n"
        else:
            descricao += f"✅ Por: **{novo}** 🔥\n"
        if cupom and cupom != "Ver na página!":
            descricao += f"\n🎟️ Use o cupom: `{cupom}`\n"
        descricao += f"\n🛒 **Resgate aqui:** {link}\n\n🔗 **Mais ofertas e cupons:** [Entre no nosso grupo VIP!]({LINK_GRUPO_WHATSAPP})"
        embed = {
            "title": f"🚨 Oferta {loja.upper()}",
            "description": descricao,
            "color": 15158332,
            "image": {"url": imagem_url} if imagem_url else {},
        }

    try:
        await asyncio.to_thread(requests.post, url_api, headers=headers, json={"embeds": [embed]}, timeout=15)
    except Exception as e:
        print(f"⚠️ Erro Discord embed: {e}")


def enviar_twitter_sync(loja, nome, antigo, novo, porcentagem, link, cupom=None, **kwargs):
    if kwargs.get("is_cupom_puro", False):
        return
    if int(porcentagem or 0) < 60:
        return
    if limpar_preco(novo) < 30.0:
        return
    if not os.path.exists(COOKIES_PATH):
        return
    # Não disputa Chrome se uma patrulha/teste já estiver rodando
    if not _LOCK_CHROME.acquire(blocking=False):
        return

    driver = None
    try:
        driver = configurar_driver_unico()
        if not driver:
            return
        carregar_pagina(driver, "https://x.com/404", timeout=35)
        t.sleep(3)
        with open(COOKIES_PATH, "r", encoding="utf-8") as f:
            for cookie in json.load(f):
                try:
                    driver.add_cookie({"name": cookie["name"], "value": cookie["value"], "domain": cookie["domain"]})
                except Exception:
                    pass

        loja_hashtag = loja.replace(" ", "").replace("!", "")
        nicho = kwargs.get("nicho", "geral")
        if nicho == "feminino":
            texto_tweet = f"✨ ACHADO {loja.upper()}\n\n🛍️ {nome[:55]}\n\nDe: {antigo}\nPor: {novo} ({porcentagem}% OFF 💖)\n"
            if cupom and cupom != "Ver na página!":
                texto_tweet += f"🎟️ Cupom: {cupom}\n"
            texto_tweet += (
                f"\n🔗 GARANTA AQUI:\n{link}\n\n💌 MAIS ACHADINHOS NO WHATSAPP:\n"
                f"{LINK_GRUPO_WHATSAPP_FEMININO}\n\n#{loja_hashtag} #Beleza #Achadinhos"
            )
        else:
            texto_tweet = f"🚨 {loja.upper()}\n\n📦 {nome[:55]}\n\nDe: {antigo}\nPor: {novo} ({porcentagem}% OFF! 🔥)\n"
            if cupom and cupom != "Ver na página!":
                texto_tweet += f"🎟️ Cupom: {cupom}\n"
            texto_tweet += (
                f"\n🛒 COMPRE AQUI:\n{link}\n\n👇 MAIS OFERTAS:\n"
                f"TELEGRAM:{LINK_GRUPO_TELEGRAM}\n\nWHATSAPP:{LINK_GRUPO_WHATSAPP}\n\n#{loja_hashtag}"
            )
        carregar_pagina(driver, f"https://x.com/intent/tweet?text={urllib.parse.quote(texto_tweet)}", timeout=35)
        t.sleep(10)

        if "login" in driver.current_url or driver.current_url.endswith("x.com/"):
            return

        script_clique = """
        let botoes = document.querySelectorAll('[data-testid="tweetButton"], [data-testid="tweetButtonInline"], button');
        for (let btn of botoes) {
            let texto = btn.innerText || btn.textContent;
            if (texto && (texto.includes('Post') || texto.includes('Postar') || texto.includes('Tweet'))) {
                btn.click(); return true;
            }
        }
        return false;
        """
        if not driver.execute_script(script_clique):
            t.sleep(4)
            driver.execute_script(script_clique)
        t.sleep(5)
    except Exception:
        pass
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass
        _LOCK_CHROME.release()


# ==========================================
# 🤖 BOT DISCORD + TELEGRAM ADMIN + FILA CADENCIADA
# ==========================================
TEXTO_AJUDA = (
    "🤖 COMANDOS DO PROMOBOT\n"
    "• /status — estado geral, filas (Caçador e Caçadora) e horário silencioso\n"
    "• /saude — relatório de saúde de cada loja (zerados/erros)\n"
    "• /fila — próximas ofertas nas filas Geral e Feminino ordenadas por score\n"
    "• /cupom_add <loja> <codigo> <desconto> [minimo] — cadastra cupom para embutir nas ofertas (ex: cea BLACK35 35%)\n"
    "• /cupom_listar — lista os cupons ativos embutidos\n"
    "• /cupom_remover <codigo_ou_id> — remove um cupom ativo\n"
    "• /pausar | /retomar | /forcar | /limpar_fila\n"
    "• /testar <loja> — testa 1 loja (shopee, shopee_feminino, amazon, amazon_feminino, ml, nike, havaianas, riachuelo, cea, kabum, aliexpress, promobit_shein)"
)


class PromoBot(discord.Client):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tree = app_commands.CommandTree(self)
        self._lock_patrulha = asyncio.Lock()
        self._tg_offset = 0
        self._registrar_slash_commands()

    def _registrar_slash_commands(self):
        @self.tree.command(name="status", description="Mostra estado do bot, fila e horário silencioso")
        async def cmd_status(interaction: discord.Interaction):
            await interaction.response.send_message(f"```\n{gestor.formatar_status_texto()}\n```", ephemeral=True)

        @self.tree.command(name="saude", description="Mostra a saúde de cada loja monitorada")
        async def cmd_saude(interaction: discord.Interaction):
            await interaction.response.send_message(f"```\n{gestor.formatar_saude_texto()[:1900]}\n```", ephemeral=True)

        @self.tree.command(name="fila", description="Mostra as próximas ofertas pendentes na fila")
        async def cmd_fila(interaction: discord.Interaction):
            await interaction.response.send_message(f"```\n{gestor.formatar_fila_texto()[:1900]}\n```", ephemeral=True)

        @self.tree.command(name="pausar", description="Pausa a coleta e os disparos")
        async def cmd_pausar(interaction: discord.Interaction):
            gestor.pausado = True
            await interaction.response.send_message("⏸️ PromoBot **PAUSADO**. Use `/retomar` para voltar.", ephemeral=True)

        @self.tree.command(name="retomar", description="Retoma a coleta e os disparos")
        async def cmd_retomar(interaction: discord.Interaction):
            gestor.pausado = False
            await interaction.response.send_message("▶️ PromoBot **RETOMADO**!", ephemeral=True)

        @self.tree.command(name="limpar_fila", description="Limpa todas as ofertas pendentes na fila")
        async def cmd_limpar_fila(interaction: discord.Interaction):
            qtd = gestor.limpar_fila()
            await interaction.response.send_message(f"🧹 {qtd} oferta(s) removida(s) da fila.", ephemeral=True)

        @self.tree.command(name="forcar", description="Executa uma patrulha de ofertas imediatamente")
        async def cmd_forcar(interaction: discord.Interaction):
            await interaction.response.defer(ephemeral=True)
            resumo = await self.executar_patrulha(manual=True)
            await interaction.followup.send(resumo, ephemeral=True)

        @self.tree.command(name="testar", description="Testa uma loja isoladamente (ex: nike, cea, riachuelo, havaianas, amazon)")
        @app_commands.describe(loja="Nome da loja (shopee, amazon, ml, nike, havaianas, riachuelo, cea, kabum, etc.)")
        async def cmd_testar(interaction: discord.Interaction, loja: str):
            await interaction.response.defer(ephemeral=True)
            resumo = await self._executar_teste_loja(loja)
            await interaction.followup.send(f"```\n{resumo[:1900]}\n```", ephemeral=True)

        @self.tree.command(name="cupom_add", description="Cadastra cupom para ser embutido direto nas ofertas da loja")
        @app_commands.describe(
            loja="Loja (cea, riachuelo, nike, havaianas, amazon, shopee, ml, kabum)",
            codigo="Código do cupom (ex: BLACK35)",
            desconto="Valor do desconto (ex: 35% ou 50)",
            minimo="Pedido mínimo em R$ (opcional, padrão 0)",
            validade_horas="Validade em horas (opcional, 0 = sem expirar)",
        )
        async def cmd_cupom_add(
            interaction: discord.Interaction,
            loja: str,
            codigo: str,
            desconto: str,
            minimo: float = 0.0,
            validade_horas: float = 0.0,
        ):
            try:
                desc_str = desconto.strip()
                if "%" in desc_str:
                    tipo = "percentual"
                    val = float(desc_str.replace("%", "").replace(",", ".").strip())
                else:
                    tipo = "fixo"
                    val = limpar_preco(desc_str)
                res = gestor.salvar_cupom(
                    loja, codigo, tipo, val, minimo=minimo, origem="manual", validade_horas=validade_horas or None
                )
                txt_d = f"{res['valor']:.0f}%" if res["tipo"] == "percentual" else fmt_brl(res["valor"])
                await interaction.response.send_message(
                    f"🎟️ Cupom **{res['codigo']}** ({txt_d} OFF) salvo para **{res['loja'].upper()}**! Será embutido automaticamente nas próximas ofertas.",
                    ephemeral=True,
                )
            except Exception as e:
                await interaction.response.send_message(f"❌ Erro ao cadastrar cupom: {e}", ephemeral=True)

        @self.tree.command(name="cupom_listar", description="Lista todos os cupons ativos embutidos nas ofertas")
        async def cmd_cupom_listar(interaction: discord.Interaction):
            await interaction.response.send_message(f"```\n{gestor.formatar_cupons_texto()[:1900]}\n```", ephemeral=True)

        @self.tree.command(name="cupom_remover", description="Remove um cupom ativo pelo código ou ID")
        @app_commands.describe(codigo_ou_id="Código do cupom (ex: BLACK35) ou número #ID")
        async def cmd_cupom_remover(interaction: discord.Interaction, codigo_ou_id: str):
            qtd = gestor.remover_cupom(codigo_ou_id)
            msg = f"🧹 Cupom `{codigo_ou_id}` removido." if qtd else f"⚠️ Cupom `{codigo_ou_id}` não encontrado."
            await interaction.response.send_message(msg, ephemeral=True)

        @self.tree.command(name="ajuda", description="Lista os comandos de gestão do PromoBot")
        async def cmd_ajuda(interaction: discord.Interaction):
            await interaction.response.send_message(f"```\n{TEXTO_AJUDA}\n```", ephemeral=True)

    async def _executar_teste_loja(self, loja):
        try:
            itens = await asyncio.to_thread(testar_loja_isolada, loja)
            if not itens:
                saude = [r for r in gestor.obter_relatorio_saude() if loja.lower() in r["loja"].lower()]
                detalhe = saude[0]["ultimo_erro"] if saude and saude[0].get("ultimo_erro") else "Sem detalhes"
                return f"🧪 Teste [{loja}]: 0 ofertas encontradas.\nMotivo: {detalhe}"
            linhas = [f"🧪 Teste [{loja}]: {len(itens)} oferta(s) encontrada(s)!"]
            for idx, p in enumerate(itens[:5], 1):
                desc = f" ({p['porcentagem']}% OFF)" if p.get("porcentagem") else ""
                linhas.append(f"{idx}. {p['nome'][:48]} | {p['novo']}{desc}")
            return "\n".join(linhas)
        except Exception as e:
            return f"❌ Erro ao testar '{loja}': {e}"

    async def enviar_alerta_admin(self, texto):
        print(texto)
        if DISCORD_ALERT_CHANNEL_ID:
            canal = self.get_channel(DISCORD_ALERT_CHANNEL_ID)
            if canal:
                try:
                    await canal.send(texto[:1950])
                except Exception:
                    pass
        if TELEGRAM_ADMIN_CHAT_ID:
            await enviar_telegram_texto(TELEGRAM_ADMIN_CHAT_ID, texto)

    async def executar_patrulha(self, manual=False):
        if self._lock_patrulha.locked():
            return "⏳ Já existe uma patrulha em andamento. Aguarde concluir."

        async with self._lock_patrulha:
            inicio = t.time()
            print(f"\n🔍 Iniciando patrulha de ofertas ({'manual' if manual else 'automática'})...")
            alertas = []
            promocoes = await asyncio.to_thread(coletar_todas_promocoes, alertas)

            pares_geral = []
            pares_feminino = []
            for promo in promocoes:
                if promo.get("is_cupom_puro"):
                    if not POSTAR_CUPOM_PURO:
                        continue
                    id_titulo = promo["nome"].replace(" ", "").replace("\n", "")[:24]
                    ident = f"CUPOM-{promo['loja']}-{id_titulo}"
                else:
                    # Aplica o melhor cupom ativo da loja direto sobre o preço da oferta (estilo DICADAJUH)
                    promo = gestor.aplicar_melhor_cupom(promo)
                    ident = extrair_identificador(promo["link"])

                if not promo.get("somente_feminino"):
                    pares_geral.append((ident, promo))

                if FEMININO_ATIVO:
                    if promo.get("somente_feminino"):
                        pares_feminino.append((ident, promo))
                    elif not promo.get("is_cupom_puro"):
                        ok_fem, cat, marca = classificar_oferta_feminina(promo, preco_minimo=FEMININO_PRECO_MINIMO)
                        if ok_fem:
                            copia_fem = dict(promo)
                            copia_fem["categoria_feminino"] = cat
                            copia_fem["marca_destaque"] = marca
                            pares_feminino.append((ident, copia_fem))

            add_g, desc_g = gestor.enfileirar(pares_geral, nicho="geral")
            add_f, desc_f = (gestor.enfileirar(pares_feminino, nicho="feminino") if FEMININO_ATIVO else (0, {}))
            gestor.ultima_patrulha_utc = datetime.now(timezone.utc)
            gestor.ultima_duracao_seg = t.time() - inicio
            gestor.ultimo_total_coletado = len(promocoes)

            if alertas:
                await self.enviar_alerta_admin("\n".join(alertas))

            total_g, _ = gestor.listar_fila(limite=1, nicho="geral")
            total_f, _ = gestor.listar_fila(limite=1, nicho="feminino")
            resumo = (
                f"✅ Patrulha concluída em {gestor.ultima_duracao_seg:.0f}s!\n"
                f"• Coletadas brutas: {len(promocoes)}\n"
                f"• Fila Geral (Caçador): +{add_g} (total: {total_g}) | descartadas: {desc_g or 'nenhuma'}\n"
                f"• Fila Feminino (Caçadora): +{add_f} (total: {total_f}) | descartadas: {desc_f or 'nenhuma'}"
            )
            print(resumo)
            return resumo

    async def publicar_oferta(self, item_fila):
        promo = item_fila["promo"]
        nicho = item_fila.get("nicho") or promo.get("nicho") or "geral"
        promo["nicho"] = nicho
        identificador = item_fila["identificador"]
        preco_atual = limpar_preco(promo.get("novo", "0"))
        chave_titulo = (
            ""
            if promo.get("is_cupom_puro")
            else gerar_chave_titulo(promo.get("loja", ""), promo.get("nome", ""), nicho=nicho)
        )

        # Trava final anti-repetição (mesmo produto em outro tamanho/ASIN já enviado recentemente)
        if not gestor.pode_enviar(identificador, preco_atual, chave_titulo=chave_titulo):
            gestor.concluir_item_fila(item_fila["id_fila"], enviado=True)
            print(f"⏭️ Pulada variação duplicada [{nicho}]: {promo.get('nome', '')[:45]}")
            return

        if not promo.get("is_cupom_puro"):
            promo["gancho_ia"] = await asyncio.to_thread(gerar_gancho_ia, promo["nome"], promo["loja"], nicho)

        if nicho == "feminino":
            # Nicho Feminino (CAÇADORA DE OFERTAS 001): dispara APENAS no WhatsApp feminino e Twitter
            destinos_fem = await asyncio.to_thread(resolver_destinos_wpp_feminino)
            if not destinos_fem:
                print("⚠️ Disparo feminino adiado: destino WhatsApp de CAÇADORA DE OFERTAS 001 não localizado.")
                return
            texto_wpp = formatar_mensagem_wpp(promo)
            enviou = await asyncio.to_thread(enviar_whatsapp, texto_wpp, promo.get("imagem_url"), destinos_fem)
            if not enviou:
                return
            await asyncio.to_thread(
                enviar_twitter_sync,
                loja=promo["loja"],
                nome=promo["nome"],
                antigo=promo.get("antigo"),
                novo=promo.get("novo"),
                porcentagem=promo.get("porcentagem", 0),
                link=promo["link"],
                cupom=promo.get("cupom"),
                is_cupom_puro=promo.get("is_cupom_puro", False),
                nicho="feminino",
            )
            marcar_como_enviado(identificador, preco_atual, loja=promo.get("loja", ""), titulo=promo.get("nome", ""))
            gestor.concluir_item_fila(item_fila["id_fila"], enviado=True)
            print(f"💄 Publicada [Caçadora | Score {item_fila['score']} | {promo['loja']}]: {promo['nome'][:45]}")
            return

        # Nicho Geral (CAÇADOR DE OFERTAS 001): Discord + Telegram + WhatsApp Geral + Twitter
        if DISCORD_CHANNEL_ID:
            await enviar_discord_embed(canal=DISCORD_CHANNEL_ID, **promo)
            await asyncio.sleep(1.0)
        if DISCORD_CHANNEL_ID_RAFAEL:
            await enviar_discord_embed(canal=DISCORD_CHANNEL_ID_RAFAEL, **promo)
            await asyncio.sleep(1.0)

        await enviar_telegram(**promo)

        texto_wpp = formatar_mensagem_wpp(promo)
        await asyncio.to_thread(enviar_whatsapp, texto_wpp, promo.get("imagem_url"), WPP_DESTINOS)

        await asyncio.to_thread(
            enviar_twitter_sync,
            loja=promo["loja"],
            nome=promo["nome"],
            antigo=promo.get("antigo"),
            novo=promo.get("novo"),
            porcentagem=promo.get("porcentagem", 0),
            link=promo["link"],
            cupom=promo.get("cupom"),
            is_cupom_puro=promo.get("is_cupom_puro", False),
            nicho="geral",
        )

        marcar_como_enviado(identificador, preco_atual, loja=promo.get("loja", ""), titulo=promo.get("nome", ""))
        gestor.concluir_item_fila(item_fila["id_fila"], enviado=True)
        print(f"🚀 Publicada [Geral | Score {item_fila['score']} | {promo['loja']}]: {promo['nome'][:45]}")

    async def on_ready(self):
        print(f"🟢 Bot conectado como {self.user}!")
        if not UAZAPI_TOKEN:
            print("⚠️ ATENÇÃO: UAZAPI_TOKEN ausente no .env — configure UAZAPI_URL e UAZAPI_TOKEN para enviar no WhatsApp!")
        elif FEMININO_ATIVO:
            await asyncio.to_thread(resolver_destinos_wpp_feminino)
        try:
            await self.tree.sync()
            print("✅ Slash commands sincronizados no Discord.")
        except Exception as e:
            print(f"⚠️ Falha ao sincronizar slash commands: {e}")

        if not self.monitoramento.is_running():
            self.monitoramento.start()
        if not self.despachante_fila.is_running():
            self.despachante_fila.start()
        if not self.rotina_do_convite.is_running():
            self.rotina_do_convite.start()
        if TELEGRAM_ADMIN_CHAT_ID and TOKEN_TELEGRAM and not self.polling_telegram_admin.is_running():
            self.polling_telegram_admin.start()

    @tasks.loop(minutes=INTERVALO_BUSCA)
    async def monitoramento(self):
        if gestor.pausado:
            print("⏸️ Patrulha ignorada (bot pausado).")
            return
        try:
            await self.executar_patrulha(manual=False)
        except Exception as e:
            print(f"⚠️ Erro no loop de monitoramento: {e}")

    @tasks.loop(minutes=INTERVALO_DISPARO)
    async def despachante_fila(self):
        if gestor.pausado:
            return
        if gestor.esta_em_horario_silencioso():
            return
        try:
            lote_geral = gestor.retirar_proximos_da_fila(limite=OFERTAS_POR_DISPARO, nicho="geral")
            for item in lote_geral:
                try:
                    await self.publicar_oferta(item)
                    await asyncio.sleep(5)
                except Exception as e:
                    print(f"⚠️ Erro ao publicar item geral #{item['id_fila']}: {e}")
                    gestor.concluir_item_fila(item["id_fila"], enviado=False)

            if FEMININO_ATIVO:
                lote_fem = gestor.retirar_proximos_da_fila(limite=FEMININO_OFERTAS_POR_DISPARO, nicho="feminino")
                for item in lote_fem:
                    try:
                        await self.publicar_oferta(item)
                        await asyncio.sleep(5)
                    except Exception as e:
                        print(f"⚠️ Erro ao publicar item feminino #{item['id_fila']}: {e}")
                        gestor.concluir_item_fila(item["id_fila"], enviado=False)
        except Exception as e:
            print(f"⚠️ Erro no despachante da fila: {e}")

    @tasks.loop(hours=CONVITE_INTERVALO_HORAS)
    async def rotina_do_convite(self):
        if gestor.pausado or gestor.esta_em_horario_silencioso():
            return
        print("⏰ Enviando convite periódico do WhatsApp...")
        await asyncio.to_thread(enviar_mensagem_convite)

    @tasks.loop(seconds=5)
    async def polling_telegram_admin(self):
        """Permite controlar o bot pelo Telegram (somente do TELEGRAM_ADMIN_CHAT_ID)."""
        try:
            resp = await asyncio.to_thread(
                requests.get,
                f"https://api.telegram.org/bot{TOKEN_TELEGRAM}/getUpdates",
                params={"offset": self._tg_offset, "timeout": 1, "allowed_updates": ["message"]},
                timeout=8,
            )
            if resp.status_code != 200:
                return
            for upd in resp.json().get("result", []):
                self._tg_offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                chat_id = str((msg.get("chat") or {}).get("id", ""))
                texto = (msg.get("text") or "").strip()
                if not texto.startswith("/") or chat_id != TELEGRAM_ADMIN_CHAT_ID:
                    continue

                partes = texto.split(maxsplit=1)
                cmd = partes[0].lower().split("@")[0]
                arg = partes[1].strip() if len(partes) > 1 else ""

                if cmd == "/status":
                    await enviar_telegram_texto(chat_id, gestor.formatar_status_texto())
                elif cmd == "/saude":
                    await enviar_telegram_texto(chat_id, gestor.formatar_saude_texto())
                elif cmd == "/fila":
                    await enviar_telegram_texto(chat_id, gestor.formatar_fila_texto())
                elif cmd == "/pausar":
                    gestor.pausado = True
                    await enviar_telegram_texto(chat_id, "⏸️ PromoBot PAUSADO.")
                elif cmd == "/retomar":
                    gestor.pausado = False
                    await enviar_telegram_texto(chat_id, "▶️ PromoBot RETOMADO!")
                elif cmd == "/limpar_fila":
                    qtd = gestor.limpar_fila()
                    await enviar_telegram_texto(chat_id, f"🧹 {qtd} oferta(s) removida(s) da fila.")
                elif cmd == "/forcar":
                    await enviar_telegram_texto(chat_id, "🔍 Patrulha manual iniciada...")
                    resumo = await self.executar_patrulha(manual=True)
                    await enviar_telegram_texto(chat_id, resumo)
                elif cmd == "/testar":
                    if not arg:
                        await enviar_telegram_texto(chat_id, "Use: /testar <loja> (ex: /testar nike)")
                    else:
                        await enviar_telegram_texto(chat_id, f"🧪 Testando {arg}...")
                        resumo = await self._executar_teste_loja(arg)
                        await enviar_telegram_texto(chat_id, resumo)
                elif cmd == "/cupom":
                    sub = arg.split()
                    if not sub or sub[0].lower() in ("list", "listar"):
                        await enviar_telegram_texto(chat_id, gestor.formatar_cupons_texto())
                    elif sub[0].lower() == "add" and len(sub) >= 4:
                        try:
                            lj, cod, desc_s = sub[1], sub[2], sub[3]
                            min_v = float(sub[4].replace(",", ".")) if len(sub) >= 5 else 0.0
                            tipo = "percentual" if "%" in desc_s else "fixo"
                            val = float(desc_s.replace("%", "").replace(",", ".")) if tipo == "percentual" else limpar_preco(desc_s)
                            res = gestor.salvar_cupom(lj, cod, tipo, val, minimo=min_v, origem="manual")
                            await enviar_telegram_texto(chat_id, f"🎟️ Cupom {res['codigo']} salvo para {res['loja'].upper()}!")
                        except Exception as e:
                            await enviar_telegram_texto(chat_id, f"❌ Erro: {e}")
                    elif sub[0].lower() in ("del", "rem", "remover") and len(sub) >= 2:
                        qtd = gestor.remover_cupom(sub[1])
                        await enviar_telegram_texto(chat_id, f"🧹 Removido: {sub[1]}" if qtd else "⚠️ Cupom não encontrado.")
                    else:
                        await enviar_telegram_texto(
                            chat_id,
                            "Uso:\n/cupom list\n/cupom add <loja> <codigo> <35% ou 50> [minimo]\n/cupom del <codigo_ou_id>",
                        )
                elif cmd in ("/ajuda", "/help", "/start"):
                    await enviar_telegram_texto(chat_id, TEXTO_AJUDA)
        except Exception:
            pass


if __name__ == "__main__":
    if not BOT_TOKEN:
        print("❌ Erro: DISCORD_BOT_TOKEN não encontrado no arquivo .env")
        sys.exit(1)

    intents = discord.Intents.default()
    client = PromoBot(intents=intents)
    client.run(BOT_TOKEN)
