import os
import time as t
import asyncio
import hashlib
import json
import requests
import sqlite3
import urllib.parse
import re
import io
import base64
from datetime import datetime, timedelta
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
from dotenv import load_dotenv
from PIL import Image
import discord
from discord.ext import tasks
from selenium.webdriver.common.by import By
from selenium.common.exceptions import TimeoutException
import undetected_chromedriver as uc

try:
    import anthropic
except ImportError:
    anthropic = None

load_dotenv()

# ==========================================
# ⚙️ CONFIGURAÇÕES GERAIS E BANCO DE DADOS
# ==========================================
BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN")
DISCORD_CHANNEL_ID = int(os.getenv("DISCORD_CHANNEL_ID", 0))
DISCORD_CHANNEL_ID_RAFAEL = int(os.getenv("DISCORD_CHANNEL_ID_RAFAEL", 0))
TOKEN_TELEGRAM = os.getenv("TOKEN_TELEGRAM")
CHAT_ID = os.getenv("CHAT_ID")
INTERVALO_BUSCA = int(os.getenv("INTERVALO_BUSCA_MINUTOS", 10))
DESCONTO_MINIMO = int(os.getenv("DESCONTO_MINIMO_PERCENTUAL", 10))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'promocoes_enviadas.db')
COOKIES_PATH = os.path.join(BASE_DIR, 'cookies_twitter.json')
DIAS_PARA_REENVIO = int(os.getenv("DIAS_PARA_REENVIO", 2))

def inicializar_banco():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS enviados (
            id TEXT PRIMARY KEY,
            data_envio TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            preco REAL DEFAULT 0
        )
    ''')
    # 🩹 Migração pra bancos antigos que já existiam sem a coluna 'preco'
    try:
        cursor.execute("ALTER TABLE enviados ADD COLUMN preco REAL DEFAULT 0")
    except sqlite3.OperationalError:
        pass  # coluna já existe
    conn.commit()
    conn.close()

def pode_enviar(identificador, preco_atual=0.0):
    """Decide se uma promoção pode ser (re)enviada.
    Regras: nunca enviada -> pode. Preço caiu em relação ao último envio -> pode.
    Já se passaram DIAS_PARA_REENVIO dias desde o último envio e ela ainda está ativa -> pode (lembrete)."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT data_envio, preco FROM enviados WHERE id = ?", (identificador,))
    resultado = cursor.fetchone()
    conn.close()

    if not resultado:
        return True

    data_envio_str, preco_anterior = resultado
    preco_anterior = preco_anterior or 0.0

    # 💰 Achou por um preço menor? Libera na hora, não precisa esperar os dias todos.
    if preco_atual > 0 and preco_anterior > 0 and preco_atual < (preco_anterior - 0.01):
        return True

    # ⏰ Continua ativa depois de X dias? Manda de novo como lembrete.
    try:
        data_envio = datetime.strptime(str(data_envio_str).split('.')[0], "%Y-%m-%d %H:%M:%S")
        if datetime.now() - data_envio >= timedelta(days=DIAS_PARA_REENVIO):
            return True
    except Exception:
        pass

    return False

def marcar_como_enviado(identificador, preco_atual=0.0):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute('''
            INSERT INTO enviados (id, data_envio, preco) VALUES (?, CURRENT_TIMESTAMP, ?)
            ON CONFLICT(id) DO UPDATE SET data_envio = CURRENT_TIMESTAMP, preco = excluded.preco
        ''', (identificador, preco_atual))
        conn.commit()
    except sqlite3.IntegrityError:
        pass
    conn.close()

inicializar_banco()

# ==========================================
# 🛠️ FUNÇÕES UTILITÁRIAS E O MOTOR (DRIVER)
# ==========================================
def limpar_preco(texto):
    clean = str(texto).replace("R$", "").replace("\n", "").replace(".", "").replace(",", ".").strip()
    try: return float(clean)
    except: return 0.0

def otimizar_imagem(url, loja):
    if not url: return url
    loja_lower = loja.lower()
    # 🩹 Sem espaço/pontuação pra "Mercado Livre" e "Magazine Luiza" baterem com "mercadolivre"/"magazineluiza"
    loja_normalizada = re.sub(r'[^a-z0-9]', '', loja_lower)

    try:
        if "amazon" in loja_normalizada:
            return re.sub(r'\._[a-zA-Z0-9_-]+_(?=\.[a-zA-Z]+$)', '', url)

        elif "magalu" in loja_normalizada or "magazineluiza" in loja_normalizada:
            url = re.sub(r'/[0-9]+x[0-9]+/', '/1000x1000/', url)
            return url.replace('/sz/', '/').replace('/250/', '/1000/')

        elif "mercadolivre" in loja_normalizada or loja_normalizada == "ml":
            return re.sub(r'-[A-Z]\.(jpg|webp|png)$', r'-O.\1', url)

        elif "aliexpress" in loja_normalizada or "ali" in loja_normalizada:
            return re.sub(r'_[0-9]+x[0-9]+.*$', '', url)

        elif "shopee" in loja_normalizada:
            if url.endswith('_tn'):
                return url[:-3]

    except Exception as e:
        pass

    return url

# ==========================================
# 🤖 IA - GANCHO DE TEXTO PERSONALIZADO
# ==========================================
_ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
_cliente_ia = None
if anthropic and _ANTHROPIC_API_KEY:
    try:
        _cliente_ia = anthropic.Anthropic(api_key=_ANTHROPIC_API_KEY, timeout=8.0)
    except Exception:
        _cliente_ia = None

FRASE_FALLBACK = "🔥 Corre que essa aqui não vai durar muito!"

def gerar_gancho_ia(nome_produto, loja):
    """Gera uma frase curta e descontraída pra abrir o anúncio (ex: ar-condicionado -> 'pra esfriar a cabeça nesse calorzão').
    Se a IA não estiver configurada ou falhar, cai numa frase padrão — nunca trava o envio."""
    if not _cliente_ia:
        return FRASE_FALLBACK
    try:
        resposta = _cliente_ia.messages.create(
            model="claude-haiku-4-5",
            max_tokens=40,
            messages=[{
                "role": "user",
                "content": (
                    f"Crie UMA frase curta (no máximo 10 palavras), descontraída e em português do Brasil, "
                    f"pra abrir o anúncio de uma promoção do produto \"{nome_produto}\" vendido na loja {loja}. "
                    f"Pode usar 1 emoji. Não repita o nome do produto nem o preço. "
                    f"Responda só com a frase pronta, sem aspas e sem explicações."
                )
            }]
        )
        frase = resposta.content[0].text.strip().strip('"').strip()
        return frase if frase else FRASE_FALLBACK
    except Exception as e:
        print(f"⚠️ IA do gancho falhou, usando frase padrão: {e}")
        return FRASE_FALLBACK

def configurar_driver_unico(usar_perfil_wpp=False):
    options = uc.ChromeOptions()
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    
    # 🇧🇷 FORÇANDO A IDENTIDADE BRASILEIRA (Adicione estas linhas!)
    options.add_argument("--lang=pt-BR")
    options.add_argument("--accept-lang=pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7")
    
    if usar_perfil_wpp:
        options.add_argument("--user-data-dir=/root/promoDisc/perfil_wpp")
    
    options.add_argument("--window-size=1920,1080")
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

    proxy = os.getenv("PROXY_BRASIL")
    if proxy:
        options.add_argument(f'--proxy-server={proxy}')

    try:
        driver = uc.Chrome(options=options, version_main=147, headless=False)
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": "Object.defineProperty(navigator, 'webdriver', { get: () => undefined })"
        })
        return driver
    except Exception as e:
        print(f"🚨 ERRO GRAVE AO LIGAR O CHROME: {e}")
        return None

def extrair_identificador(url):
    match_amz = re.search(r"/(dp|product)/([A-Z0-9]{10})", url)
    if match_amz: return f"AMZ-{match_amz.group(2)}"
    
    match_ml = re.search(r"MLB[-]?(\d+)", url.upper())
    if match_ml: return f"MLB-{match_ml.group(1)}"
    elif "click1.mercadolivre.com.br" in url:
        match_click = re.search(r"/([^/]+)$", url.split('?')[0])
        if match_click: return f"ML-CLICK-{match_click.group(1)}"
    
    if "s.click.aliexpress.com" in url:
        match_ali = re.search(r"%2Fitem%2F(\d+)\.html", url)
        if match_ali: return f"ALI-{match_ali.group(1)}"
        
    if "awin1.com" in url:
        match_kb = re.search(r"produto(?:%2F|/)(\d+)", url)
        if match_kb: return f"KABUM-{match_kb.group(1)}"

    if "linksynergy.com" in url:
        match_rakuten = re.search(r"murl=([^&]+)", url)
        if match_rakuten:
            return urllib.parse.unquote(match_rakuten.group(1)).split('?')[0]

    return url.split('?')[0]

def gerar_link_afiliado(url_original, loja):
    loja = loja.lower() 
    
    if "amazon" in loja:
        partes_url = list(urlparse(url_original))
        query = dict(parse_qsl(partes_url[4]))
        query['tag'] = os.getenv("AMAZON_TAG", 'littleigor05-20')
        partes_url[4] = urlencode(query)
        return urlunparse(partes_url)
    
    elif "magalu" in loja or "magazine luiza" in loja:
        if "magazineluiza.com.br" in url_original:
            magalu_id = os.getenv("MAGALU_ID", "magazinelittleigor")
            return url_original.replace("magazineluiza.com.br", f"magazinevoce.com.br/{magalu_id}")
        return url_original

    elif "kabum" in loja:
        awin_id = os.getenv("AWIN_AFFILIATE_ID")
        kabum_mid = os.getenv("AWIN_KABUM_MID", "17729")
        url_encoded = urllib.parse.quote(url_original)
        return f"https://www.awin1.com/cread.php?awinmid={kabum_mid}&awinaffid={awin_id}&ued={url_encoded}"
    
    elif "mercadolivre" in loja:
        parametros_afiliado = "matt_word=igorbarretosantos&matt_tool=78793526"
        separador = "&" if "?" in url_original else "?"
        return f"{url_original}{separador}{parametros_afiliado}"
    
    elif "shopee" in loja:
        try:
            app_id = os.getenv("SHOPEE_APP_ID")
            app_secret = os.getenv("SHOPEE_APP_SECRET")
            endpoint = os.getenv("SHOPEE_API_ENDPOINT", "https://open-api.affiliate.shopee.com.br/v2/api/graphql")
            if not app_id or not app_secret: return url_original
            
            timestamp = int(t.time())
            query = 'mutation{generateShortLink(input:{originUrls:["' + url_original + '"],subIds:["littlepromo"]}){shortLinkList{shortLink}}}'
            body = json.dumps({'query': query})
            base_str = app_id + str(timestamp) + body + app_secret
            sign = hashlib.sha256(base_str.encode()).hexdigest()
            
            headers = {
                'Authorization': f'SHA256 {sign}',
                'Timestamp': str(timestamp),
                'AppID': app_id,
                'Content-Type': 'application/json'
            }
            t.sleep(2) 
            resposta = requests.post(endpoint, headers=headers, data=body, timeout=20)
            if resposta.status_code == 200:
                dados = resposta.json()
                return dados['data']['generateShortLink']['shortLinkList'][0]['shortLink']
        except: pass
        return url_original
    
    elif "banggood" in loja:
        bg_id = os.getenv("BANGGOOD_AFFILIATE_ID")
        if not bg_id: return url_original
        separador = "&" if "?" in url_original else "?"
        return f"{url_original}{separador}p={bg_id}"

    elif "netshoes" in loja:
        rakuten_id = os.getenv("RAKUTEN_NETSHOES_ID")
        if not rakuten_id: return url_original
        url_codificada = urllib.parse.quote(url_original, safe='')
        return f"https://click.linksynergy.com/deeplink?id={rakuten_id}&mid=43984&murl={url_codificada}"

    elif loja == "aliexpress":
        aff_key = os.getenv("ALIEXPRESS_AFF_KEY", "") 
        tracking_id = "littleigor_br" 
        if not aff_key or aff_key == "default": return url_original 
        url_codificada = urllib.parse.quote(url_original, safe='')
        return f"https://s.click.aliexpress.com/deep_link.htm?aff_short_key={aff_key}&dl_target_url={url_codificada}&tracking_id={tracking_id}"
        
    return url_original

# ==========================================
# 🕸️ MÓDULOS DE EXTRAÇÃO (WEB SCRAPING)
# ==========================================
def coletar_kabum(driver):
    promocoes = []
    alvos_kabum = [
        {"nome_tag": "KaBuM!", "url": "https://www.kabum.com.br/ofertas/ofertaskabum"},
        {"nome_tag": "KaBuM!", "url": "https://www.kabum.com.br/vitrine/destaques-ninja?page_number=1&page_size=60&facet_filters=&sort=-offer_products&variant=catalog"},
    ]
    for alvo in alvos_kabum:
        try:
            driver.set_page_load_timeout(20) 
            try: driver.get(alvo["url"])
            except TimeoutException: driver.execute_script("window.stop();")
            except Exception as e:
                if "Read timed out" in str(e) or "timeout" in str(e).lower(): continue
            
            driver.set_page_load_timeout(300)
            try:
                t.sleep(4)
                driver.execute_script("document.elementFromPoint(window.innerWidth/2, window.innerHeight/2).click();")
            except: pass
            
            driver.execute_script("window.scrollTo(0, 800);")
            t.sleep(2)
            driver.execute_script("window.scrollTo(800, 1800);")
            t.sleep(3) 

            cards = driver.find_elements(By.CSS_SELECTOR, "a[href*='/produto/']")
            for card in cards[:15]:
                try:
                    link_parcial = card.get_attribute("href")
                    if not link_parcial: continue
                    link = link_parcial if "http" in link_parcial else "https://www.kabum.com.br" + link_parcial

                    try: nome = card.find_element(By.CSS_SELECTOR, "span.line-clamp-2").text
                    except: nome = "Oferta KaBuM"
                    
                    try: imagem = card.find_element(By.TAG_NAME, "img").get_attribute("src")
                    except: imagem = "https://via.placeholder.com/300?text=KaBuM"

                    texto_busca = card.text.replace('\n', ' ')
                    precos_encontrados = re.findall(r'R\$\s*[\d.,]+', texto_busca)
                    if not precos_encontrados: continue

                    valores_limpos = [limpar_preco(p) for p in precos_encontrados]
                    maior_valor = max(valores_limpos)
                    valores_reais = [v for v in valores_limpos if v > (maior_valor * 0.3)]
                    if not valores_reais: continue

                    p_novo = min(valores_reais)
                    p_antigo = max(valores_reais)
                    percent_value = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0

                    if percent_value == 0:
                        percent_value = 15
                        p_antigo = p_novo * 1.15 

                    if percent_value >= DESCONTO_MINIMO:
                        promocoes.append({
                            "loja": alvo["nome_tag"],
                            "nome": nome[:50] + "...",
                            "antigo": f"R$ {p_antigo:.2f}".replace('.', ','),
                            "novo": f"R$ {p_novo:.2f}".replace('.', ','),
                            "porcentagem": percent_value,
                            "link": gerar_link_afiliado(link, "kabum"),
                            "imagem_url": otimizar_imagem(imagem, "KaBuM!"),
                            "cupom": None
                        })
                except Exception: continue
        except Exception: pass
            
    try: driver.set_page_load_timeout(300) 
    except: pass
    return promocoes

def coletar_netshoes(driver):
    promocoes = []
    if not driver: return promocoes
    try:
        driver.get("https://www.netshoes.com.br/lst/ofertas")
        t.sleep(8) 
        for i in range(1, 4):
            try:
                driver.execute_script(f"window.scrollTo(0, document.body.scrollHeight / 4 * {i});")
                t.sleep(2)
            except: pass

        produtos_brutos = driver.execute_script("""
            var results = [];
            var vistos = new Set();
            var images = document.querySelectorAll('img');
            for(var img of images) {
                try {
                    var card = img.closest('a');
                    if(!card) continue;
                    var url = card.href.split('?')[0];
                    if(vistos.has(url) || url.length < 40 || url.includes('/busca') || url.includes('/lst/') || url.includes('carrinho')) continue;
                    
                    var parent = card;
                    var max = 4;
                    while(parent && max > 0 && !parent.innerText.includes('R$')) {
                        parent = parent.parentElement; max--;
                    }
                    if(!parent || !parent.innerText.includes('R$')) continue;
                    
                    var texto = parent.innerText.replace(/\\n/g, ' ');
                    var precos = texto.match(/R\\$\\s*[\\d.,]+/g);
                    if(!precos) continue;
                    
                    var nome = img.alt ? img.alt.trim() : "";
                    if(nome.length < 15 || nome.toLowerCase().includes('calçado') || nome.toLowerCase().includes('chinelo') || nome.toLowerCase() === 'roupas') {
                        var spans = parent.querySelectorAll('span, p, h2, h3');
                        for(var el of spans) {
                            var t_el = el.innerText.trim();
                            if(t_el.length > 15 && !t_el.includes('R$') && !t_el.includes('%') && !t_el.toLowerCase().includes('frete')) {
                                nome = t_el; break;
                            }
                        }
                    }
                    if(nome.length < 15) continue;

                    var cupom = null;
                    if(texto.toUpperCase().includes('CUPOM')) {
                        var matchCupom = texto.match(/(?:CUPOM|USE O CUPOM)\\s*([A-Z0-9]+)/i);
                        if(matchCupom) cupom = matchCupom[1].toUpperCase();
                    }
                    var img_url = img.src || img.getAttribute('data-src') || "";
                    results.push({ nome: nome, link: url, precos: precos, img: img_url, cupom: cupom });
                    vistos.add(url);
                } catch(e) {}
            }
            return results;
        """)

        for item in produtos_brutos[:15]:
            try:
                valores = [limpar_preco(p) for p in item['precos']]
                valores = [v for v in valores if v > 0]
                if not valores: continue
                
                p_novo = min(valores)
                p_antigo = max(valores)
                if p_antigo <= p_novo: p_antigo = p_novo * 1.25
                percent = int(((p_antigo - p_novo) / p_antigo) * 100)
                
                if percent >= int(os.getenv("DESCONTO_MINIMO_PERCENTUAL", 10)):
                    link_aff = gerar_link_afiliado(item['link'], "netshoes")
                    if not link_aff: continue
                    promocoes.append({
                        "loja": "Netshoes",
                        "nome": item['nome'][:60] + "...",
                        "antigo": f"R$ {p_antigo:.2f}".replace('.', ','),
                        "novo": f"R$ {p_novo:.2f}".replace('.', ','),
                        "porcentagem": percent,
                        "link": link_aff,
                        "imagem_url": otimizar_imagem(item['img'], "Netshoes"),
                        "cupom": item['cupom']
                    })
            except: continue
    except Exception: pass
    return promocoes

def coletar_banggood(driver):
    promocoes = []
    try:
        driver.get("https://br.banggood.com/Flashdeals.html")
        t.sleep(10)
        for i in range(1, 4):
            driver.execute_script(f"window.scrollTo(0, document.body.scrollHeight / 4 * {i});")
            t.sleep(2)

        produtos_brutos = driver.execute_script("""
            var results = [];
            var vistos = new Set();
            var links = document.querySelectorAll('a[href*=".html"]');
            for(var a of links) {
                try {
                    var url = a.href.split('?')[0];
                    if(!url.includes('banggood.com') || url.includes('Flashdeals')) continue;
                    if(vistos.has(url)) continue;
                    
                    var parent = a;
                    var max = 5;
                    while(parent && max > 0 && !parent.innerText.includes('R$')) {
                        parent = parent.parentElement; max--;
                    }
                    if(!parent || !parent.innerText.includes('R$')) continue;
                    
                    var texto = parent.innerText.replace(/\\n/g, ' ');
                    var precos = texto.match(/R\\$\\s*[\\d.,]+/g);
                    if(!precos) continue;
                    
                    var img = parent.querySelector('img');
                    var img_url = img ? (img.src || img.getAttribute('data-src') || "") : "";
                    var nome = img && img.alt && img.alt.length > 5 ? img.alt : "Oferta Banggood";
                    if(nome === "Oferta Banggood" && a.innerText.length > 10 && !a.innerText.includes('R$')) {
                        nome = a.innerText.replace(/\\n/g, ' ').trim();
                    }
                    results.push({ nome: nome, link: a.href, precos: precos, img: img_url });
                    vistos.add(url);
                } catch(e) {}
            }
            return results;
        """)

        for item in produtos_brutos[:15]:
            try:
                valores = [limpar_preco(p) for p in item['precos']]
                valores = [v for v in valores if v > 0]
                if not valores: continue
                
                p_novo = min(valores)
                p_antigo = max(valores)
                if p_antigo <= p_novo: p_antigo = p_novo * 1.25
                percent = int(((p_antigo - p_novo) / p_antigo) * 100)
                
                if percent >= int(os.getenv("DESCONTO_MINIMO_PERCENTUAL", 10)):
                    link_aff = gerar_link_afiliado(item['link'], "banggood")
                    if not link_aff: continue
                    promocoes.append({
                        "loja": "Banggood",
                        "nome": item['nome'][:60] + "...",
                        "antigo": f"R$ {p_antigo:.2f}".replace('.', ','),
                        "novo": f"R$ {p_novo:.2f}".replace('.', ','),
                        "porcentagem": percent,
                        "link": link_aff,
                        "imagem_url": otimizar_imagem(item['img'], "Banggood"),
                        "cupom": None
                    })
            except: continue
    except Exception: pass
    return promocoes

def coletar_mercadolivre(driver):
    promocoes = []
    if not driver: return promocoes
  
    alvos_ml=[
     "https://www.mercadolivre.com.br/ofertas?category=MLB1246#filter_applied=category&filter_position=4&origin=qcat",
     "https://www.mercadolivre.com.br/ofertas?container_id=MLB1298579-1&deal_ids=MLB1298579#filter_applied=container_id&filter_position=3&is_recommended_domain=false&origin=scut",
     "https://www.mercadolivre.com.br/ofertas?container_id=MLB779362-1&promotion_type=lightning#filter_applied+promotion_type&filter_position=2&is_recommended_domain=false&origin=scut",
     "https://www.mercadolivre.com.br/ofertas?category=MLB1246&promotion_type=lightning#filter_applied=promotion_type&filter_position=3&origin=qcat",
     "https://www.mercadolivre.com.br/ofertas#nav-header"
    ]

    import time as t

    for alvo in alvos_ml:
        try:
            print(f"🔎 Acessando ML para tirar foto...")
            driver.get(alvo)
            t.sleep(6) # Tempo extra para garantir que carregou tudo (ou o Captcha)
            
            # 📸 A MÁGICA DA FOTO AQUI
            caminho_foto = "debug_ml.png"
            driver.save_screenshot(caminho_foto)
            print(f"📸 Foto salva com sucesso: {caminho_foto}! Abra para ver o que o robô está enxergando.")
            
            driver.execute_script("window.scrollTo(0, 800);")
            t.sleep(2)
            driver.execute_script("window.scrollTo(800, 1600);")
            t.sleep(2)
        
            cards = driver.find_elements(By.CLASS_NAME, "poly-card")
            if len(cards) == 0: 
                cards = driver.find_elements(By.CLASS_NAME, "promotion-item")

            for card in cards[:15]: 
                try:
                     nome = card.find_element(By.CLASS_NAME, "poly-component__title").text
                     link = card.find_element(By.TAG_NAME, "a").get_attribute("href")
                     preco_novo = card.find_element(By.CSS_SELECTOR, ".poly-price__current .andes-money-amount").text
                
                     try: preco_antigo = card.find_element(By.CLASS_NAME, "andes-money-amount--previous").text
                     except: preco_antigo = preco_novo 

                     p_novo = limpar_preco(preco_novo)
                     p_antigo = limpar_preco(preco_antigo)
                     percent_value = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0
                
                     cupom_encontrado = None
                     try:
                         selos = card.find_elements(By.CSS_SELECTOR, ".poly-label, .andes-badge")
                         for selo in selos:
                             if "CUPOM" in selo.text.upper():
                                cupom_encontrado = selo.text.strip()
                                break
                     except: pass

                     if percent_value >= DESCONTO_MINIMO:
                         try:
                             img_element = card.find_element(By.CSS_SELECTOR, ".poly-card__portada img")
                             src = img_element.get_attribute("src")
                             data_src = img_element.get_attribute("data-src")
                             if data_src and "http" in data_src: imagem = data_src
                             elif src and "http" in src and "data:image" not in src: imagem = src
                             else: imagem = "https://via.placeholder.com/300?text=Sem+Imagem"
                         except: imagem = "https://via.placeholder.com/300?text=Erro+ML"

                         promocoes.append({
                             "loja": "Mercado Livre",
                             "nome": nome[:60] + "...",
                             "antigo": f"R$ {p_antigo:.2f}".replace('.', ','),
                             "novo": f"R$ {p_novo:.2f}".replace('.', ','),
                             "porcentagem": percent_value,
                             "link": gerar_link_afiliado(link, "mercadolivre"),
                             "imagem_url": otimizar_imagem(imagem, "Mercado Livre"),
                             "cupom": cupom_encontrado
                         })
                except: continue
        except Exception: pass
    return promocoes

def coletar_amazon(driver):
    promocoes = []
    alvos_amazon = [
        {"nome_tag": "Amazon", "url": "https://www.amazon.com.br/deals"},
        {"nome_tag": "Amazon", "url": "https://www.amazon.com.br/events/ofertasmensais"},
        {"nome_tag": "Amazon", "url": "https://www.amazon.com.br/s?rh=n%3A16754347011%2Cp_n_deal_type%3A23565493011&dc&qid=1777766648&rnid=23565491011&ref=sr_nr_p_n_deal_type_3"}
    ]

    for alvo in alvos_amazon:
        try:
            driver.get(alvo["url"])
            t.sleep(7) 
            driver.execute_script("window.scrollTo(0, 1000);")
            t.sleep(3)
            
            cards = driver.find_elements(By.CSS_SELECTOR, 'div[data-testid="product-card"], div[data-testid*="deal-card"], div.a-cardui, div.puis-card-container, div[data-component-type="s-search-result"]')
            for card in cards[:15]: 
                try:
                    try: link_original = card.find_element(By.CSS_SELECTOR, 'a[data-testid="product-card-link"]').get_attribute('href')
                    except: 
                        try: link_original = card.find_element(By.CSS_SELECTOR, 'h2 a').get_attribute('href')
                        except: link_original = card.find_element(By.TAG_NAME, 'a').get_attribute('href')
                    if not link_original: continue

                    try:
                        img_tag = card.find_element(By.CSS_SELECTOR, 'img.s-image, img')
                        imagem = img_tag.get_attribute('src')
                        if not imagem or "data:image" in imagem or "transparent" in imagem:
                            imagem = img_tag.get_attribute('data-src')
                        nome = img_tag.get_attribute('alt') 
                    except:
                        imagem = "https://via.placeholder.com/300?text=Amazon"
                        nome = ""

                    if not nome:
                        try: nome = card.find_element(By.CSS_SELECTOR, 'h2 span').text
                        except: 
                            try: nome = card.find_element(By.CSS_SELECTOR, '.a-truncate-full').get_attribute("textContent")
                            except: nome = "Oferta Amazon"

                    try:
                        whole = card.find_element(By.CSS_SELECTOR, 'span.a-price-whole').text.replace(',', '').replace('.', '')
                        fraction = card.find_element(By.CSS_SELECTOR, 'span.a-price-fraction').text
                        valor_novo = f"{whole},{fraction}"
                    except:
                        try:
                            el_novo = card.find_element(By.CSS_SELECTOR, 'span.a-price > span.a-offscreen')
                            valor_novo = el_novo.get_attribute("textContent").split("R$")[-1].strip()
                        except: continue 

                    p_novo = limpar_preco(valor_novo)
                    if p_novo <= 0: continue 

                    valor_antigo = "---"
                    p_antigo = 0.0
                    try:
                        el_antigo = card.find_element(By.CSS_SELECTOR, 'span.a-text-price > span.a-offscreen').get_attribute("textContent")
                        valor_limpo = el_antigo.split("R$")[-1].strip()
                        valor_antigo = f"R$ {valor_limpo}"
                        p_antigo = limpar_preco(valor_limpo)
                    except: pass 

                    percent_value = int(((p_antigo - p_novo) / p_antigo) * 100) if p_antigo > p_novo else 0
                    
                    cupom_encontrado = None
                    try:
                        badges = card.find_elements(By.CSS_SELECTOR, '.a-badge-text, .s-coupon-unclipped, .style_badgeMessage__xR2lh')
                        for badge in badges:
                            texto = badge.text.upper()
                            if "CUPOM" in texto or "ECONOMIZE" in texto:
                                cupom_encontrado = badge.text.strip() + " (Marque no site)"
                                break
                    except: pass

                    if percent_value >= DESCONTO_MINIMO:
                        promocoes.append({
                            "loja": alvo["nome_tag"], 
                            "nome": nome[:50] + "...",
                            "antigo": valor_antigo,
                            "novo": f"R$ {p_novo:.2f}".replace('.', ','),
                            "porcentagem": percent_value,
                            "link": gerar_link_afiliado(link_original, "Amazon"),
                            "imagem_url": otimizar_imagem(imagem, "Amazon"),
                            "cupom": cupom_encontrado
                        })
                except: continue
        except Exception: pass
    return promocoes

def coletar_shopee(driver=None):
    promocoes = []
    try:
        app_id = os.getenv("SHOPEE_APP_ID", "").strip()
        secret = os.getenv("SHOPEE_APP_SECRET", "").strip()
        url = "https://open-api.affiliate.shopee.com.br/graphql" 

        if not app_id or not secret: return promocoes

        payload_str = '{"query":"{productOfferV2(listType:0,sortType:1,limit:30){nodes{productName imageUrl offerLink priceMin priceDiscountRate}}}"}'
        timestamp = int(t.time())
        msg = f"{app_id}{timestamp}{payload_str}{secret}"
        signature = hashlib.sha256(msg.encode('utf-8')).hexdigest()
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"SHA256 Credential={app_id}, Timestamp={timestamp}, Signature={signature}"
        }

        resp = requests.post(url, data=payload_str, headers=headers, timeout=15)
        if resp.status_code != 200 or "errors" in resp.json(): return promocoes
            
        ofertas = resp.json().get("data", {}).get("productOfferV2", {}).get("nodes", [])
        if not ofertas: return promocoes
            
        for item in ofertas[:5]:
            try:
                nome = item.get("productName", "Oferta Especial Shopee")
                img_url = item.get("imageUrl", "")
                link_aff = item.get("offerLink", "")
                
                p_novo_str = item.get("priceMin")
                if not p_novo_str: continue
                
                p_novo = float(str(p_novo_str).replace(',', '.'))
                if p_novo > 50000: p_novo = p_novo / 100000.0 
                if p_novo < 20.00: continue
                
                desc_str = str(item.get("priceDiscountRate", "0")).replace('%', '').strip()
                percent = int(float(desc_str)) if desc_str else 0
                
                minimo_shopee = max(30, int(os.getenv("DESCONTO_MINIMO_PERCENTUAL", 10)))
                if percent < minimo_shopee: continue
                    
                p_antigo = p_novo / (1 - (percent / 100.0)) if percent > 0 else p_novo * 1.25
                
                if link_aff:
                    promocoes.append({
                        "loja": "Shopee",
                        "nome": nome[:60] + "...",
                        "antigo": f"R$ {p_antigo:.2f}".replace('.', ','),
                        "novo": f"R$ {p_novo:.2f}".replace('.', ','),
                        "porcentagem": percent,
                        "link": link_aff,
                        "imagem_url": otimizar_imagem(img_url, "Shopee"),
                        "cupom": None
                    })
            except: pass
    except: pass
    return promocoes

def coletar_aliexpress(driver):
    promocoes = []
    pids_vistos = set() 
    if not driver: return promocoes

    try:
        driver.get("https://pt.aliexpress.com")
        t.sleep(3)
        with open("cookies_ali.json", "r") as f:
            cookies = json.load(f)
            for cookie in cookies:
                cookie.pop('sameSite', None)
                cookie.pop('storeId', None)
                try: driver.add_cookie(cookie)
                except: pass
    except: pass

    abas_alvo = [
        {"aba": "SuperDeals", "url": "https://pt.aliexpress.com/ssr/300002660/Deals-lianmeng?disableNav=YES&pha_manifest=ssr&_immersiveMode=true"},
        {"aba": "Vitrine Principal", "url": "https://best.aliexpress.com/?adc_manifest=best_page&adc_disable_nav=true"}
    ]

    try:
        for alvo in abas_alvo:
            try: driver.get(alvo['url'])
            except: continue
            
            t.sleep(7)
            for i in range(1, 5):
                try:
                    driver.execute_script(f"window.scrollTo(0, document.body.scrollHeight / 5 * {i});")
                    t.sleep(1.5)
                except: pass
            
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
            """)

            if not produtos_brutos: continue

            ofertas_adicionadas = 0
            for item in produtos_brutos:
                try:
                    pid = str(item.get("id", ""))
                    if not pid or pid in pids_vistos: continue
                        
                    nome = item.get("productTitle", "")
                    img_final = item.get("productImage", "")
                    if img_final and not img_final.startswith("http"):
                        img_final = "https:" + img_final if img_final.startswith("//") else img_final

                    pdp_npi = ""
                    match_npi = re.search(r'pdp_npi=([^&\'"\\s]+)', item.get("raw_string", ""))
                    if match_npi: pdp_npi = match_npi.group(1).replace('\\', '')

                    url_bruta = item.get("productDetailUrl", "")
                    out_link = url_bruta if url_bruta else f"https://pt.aliexpress.com/item/{pid}.html"
                    if not out_link.startswith("http"): out_link = "https:" + out_link if out_link.startswith("//") else "https://pt.aliexpress.com" + out_link
                    
                    out_link = out_link.split('?')[0]
                    if pdp_npi: out_link += f"?pdp_npi={pdp_npi}"

                    p_novo_bruto = item.get("minPrice", 0)
                    str_novo = str(p_novo_bruto).replace("R$", "").replace(".", "").replace(",", ".").strip()
                    try: p_novo = float(str_novo)
                    except ValueError: continue

                    if p_novo < 20.00:
                        continue

                    p_antigo_bruto = item.get("oriMinPrice", 0)
                    str_antigo = str(p_antigo_bruto).replace("R$", "").replace(".", "").replace(",", ".").strip()
                    try: p_antigo = float(str_antigo) if str_antigo != "0" else p_novo * 1.25
                    except ValueError: p_antigo = p_novo * 1.25

                    if p_antigo <= p_novo: p_antigo = p_novo * 1.25
                    percent = int(((p_antigo - p_novo) / p_antigo) * 100)

                    if percent < int(os.getenv("DESCONTO_MINIMO_PERCENTUAL", 10)): continue

                    link_aff = gerar_link_afiliado(out_link, "aliexpress")
                    if not link_aff: continue

                    promocoes.append({
                        "loja": "AliExpress",
                        "nome": nome[:60] + "...",
                        "antigo": f"R$ {p_antigo:.2f}".replace('.', ','),
                        "novo": f"R$ {p_novo:.2f}".replace('.', ','),
                        "porcentagem": percent,
                        "link": link_aff,
                        "imagem_url": otimizar_imagem(img_final, "AliExpress"),
                        "cupom": item.get("couponCode")
                    })
                    
                    pids_vistos.add(pid)
                    ofertas_adicionadas += 1
                    if ofertas_adicionadas >= 15: break
                except: continue
    except: pass
    finally:
        try: driver.set_page_load_timeout(300)
        except: pass
    return promocoes

def coletar_via_promobit(driver, url_promobit, nome_loja):
    promocoes = []
    if not driver: return promocoes
    
    print(f"🥷 Tática Promobit: Raio-X e Lava-Jato de Links na {nome_loja}...")
    
    try:
        import time
        import re
        import os

        driver.get(url_promobit)
        time.sleep(6) 
        
        # Desce a página para carregar as ofertas
        for i in range(1, 4):
            driver.execute_script(f"window.scrollTo(0, document.body.scrollHeight / 4 * {i});")
            time.sleep(1.5)

        html = driver.page_source
        blocos = html.split('href="/oferta/')
        if len(blocos) <= 1: return promocoes
            
        ofertas_preliminares = []
        
        for bloco in blocos[1:]:
            try:
                link_parcial = bloco.split('"')[0]
                url_oferta_promobit = "https://www.promobit.com.br/oferta/" + link_parcial
                
                texto_limpo = re.sub(r'<[^>]+>', ' ', bloco)
                precos = re.findall(r'R\$\s*([\d.,]+)', texto_limpo)
                if not precos: continue
                
                valor = float(precos[0].replace('.', '').replace(',', '.'))
                if valor <= 0: continue
                
                titulo = f"Oferta {nome_loja}"
                match_titulo = re.search(r'alt="([^"]+)"', bloco)
                if match_titulo:
                    titulo = match_titulo.group(1).replace("Imagem da oferta", "").strip()
                else:
                    titulo = " ".join(link_parcial.split('-')[:-1]).title()

                t_lower = titulo.lower()
                if any(palavra in t_lower for palavra in ["cupom", "não perca", "off em", "oferta relâmpago", "% off", "ganhe"]):
                    continue

                imagem = ""
                match_img = re.search(r'src="([^"]+)"', bloco)
                if match_img and "http" in match_img.group(1):
                    imagem = match_img.group(1)
                
                ofertas_preliminares.append({
                    "titulo": titulo,
                    "valor": valor,
                    "imagem": imagem,
                    "url_promobit": url_oferta_promobit
                })
                
            except Exception:
                continue

        print(f"🚀 Resolvendo os links reais de {min(len(ofertas_preliminares), 8)} produtos selecionados...")
        
        for item in ofertas_preliminares[:8]:
            try:
                driver.get(item["url_promobit"])
                time.sleep(4) 
                
                dados_pagina = driver.execute_script("""
                    let resultado = { link: '', cupom: null };
                    let cupomBox = document.querySelector('[class*="coupon"], span[title="Copiar cupom"], div[style*="dashed"]');
                    if(cupomBox) resultado.cupom = cupomBox.innerText.trim();

                    let links = document.querySelectorAll('a');
                    for (let a of links) {
                        let href = a.href || '';
                        if (href.includes('/out/') || href.includes('/redirect/')) {
                            resultado.link = href; return resultado;
                        }
                    }
                    for (let a of links) {
                        let texto = (a.innerText || a.textContent || '').toLowerCase().trim();
                        if (texto === 'ir à loja' || texto === 'ir para a loja' || texto.includes('ir à loja')) {
                            resultado.link = a.href; return resultado;
                        }
                    }
                    return resultado;
                """)
                
                link_out = dados_pagina.get('link', '')
                cupom_encontrado = dados_pagina.get('cupom', None)
                            
                if not link_out:
                    continue
                    
                driver.get(link_out)
                
                tempo_espera = 0
                while True:
                    url_atual = driver.current_url.lower()
                    if ("promobit" not in url_atual and 
                        "awin" not in url_atual and 
                        "zanox" not in url_atual and 
                        "linksynergy" not in url_atual and 
                        "admitad" not in url_atual and
                        "afilio" not in url_atual and
                        "lomadee" not in url_atual and
                        "pelando" not in url_atual):
                        break
                    if tempo_espera > 20: 
                        break
                    time.sleep(1)
                    tempo_espera += 1
                    
                link_final_loja = driver.current_url
                
                if "risk/challenge" in link_final_loja or "captcha" in link_final_loja:
                    continue
                
                if "promobit" in link_final_loja:
                    continue

                link_base = link_final_loja.split('?')[0]
                
                if nome_loja.lower() == "shein":
                    link_final_loja = link_base + "?affiliateID=5BLU4"
                    
                elif nome_loja.lower() == "magalu":
                    match_magalu = re.search(r'magazineluiza\.com\.br/([^/]+)/.*?(?:oferta|p|produto)/([a-z0-9]{7,10})', link_base)
                    magalu_id = os.getenv("MAGALU_ID", "magazinelittleigor")
                    
                    if match_magalu:
                        nome_produto = match_magalu.group(1)
                        codigo_produto = match_magalu.group(2)
                        link_final_loja = f"https://www.magazinevoce.com.br/{magalu_id}/p/{nome_produto}/{codigo_produto}/"
                    else:
                        link_final_loja = gerar_link_afiliado(link_base, "magalu")

                promocoes.append({
                    "loja": nome_loja,
                    "nome": item['titulo'][:60] + "...",
                    "antigo": f"R$ {(item['valor']*1.2):.2f}".replace('.', ','),
                    "novo": f"R$ {item['valor']:.2f}".replace('.', ','),
                    "porcentagem": 20,
                    "link": link_final_loja,
                    "imagem_url": otimizar_imagem(item['imagem'], nome_loja),
                    "cupom": cupom_encontrado
                })
                
            except Exception as e:
                continue

    except Exception as e:
        print(f"Erro no Raio-X do Promobit ({nome_loja}): {e}")

    return promocoes

def coletar_cupons_promobit(driver):
    cupons_encontrados = []
    if not driver: return cupons_encontrados
    
    print("🥷 Tática Promobit: Modo Curador Sniper (Sem Vitrine Estática)...")
    
    # 🎯 URLs DEFINITIVAS COM LOGOS HOSPEDADAS NO IMGBB (Coloque seus links reais aqui)
    LOJAS_CONFIG = {

        "ifood": {"url": "https://www.promobit.com.br/promocoes/loja/ifood/", "logo": "https://i.ibb.co/BV4frp2N/logo-ifood.png"},

        "amazon": {"url": "https://www.promobit.com.br/cupons/loja/amazon/", "logo": "https://i.ibb.co/MyXH5bLT/logo-amazon.png"},

        "aliexpress": {"url": "https://www.promobit.com.br/cupons/loja/aliexpress/", "logo": "https://i.ibb.co/ZRR7z94s/logo-ali.png"},

        "shopee": {"url": "https://www.promobit.com.br/cupons/loja/shopee/", "logo": "https://i.ibb.co/RGyHfp1R/logo-shopee.png"},

        "magalu": {"url": "https://www.promobit.com.br/cupons/loja/magazine-luiza/", "logo": "https://i.ibb.co/yBmMmJJB/logo-magalu.png"},

        "mercado livre": {"url": "https://www.promobit.com.br/cupons/loja/mercado-livre/", "logo": "https://i.ibb.co/nM9Yprn8/logo-mercado.png"},

        "kabum": {"url": "https://www.promobit.com.br/cupons/loja/kabum/", "logo": "https://i.ibb.co/KcHd1Lw2/kabum.png"},

        "netshoes": {"url": "https://www.promobit.com.br/cupons/loja/netshoes/", "logo": "https://i.ibb.co/r9GrM8x/logo-netshoes.png"}

    }

    import time
    import re
    import os

    # 🚫 O DICIONÁRIO DE PALAVRAS PROIBIDAS (A Mente do Robô)
    INVALIDOS = ["MERCADO", "LIVRE", "AMAZON", "SHOPEE", "IFOOD", "MAGALU", "MAGAZINE", "LUIZA", "KABUM", "NETSHOES", "ALIEXPRESS", "CUPOM", "GRUPO", "WHATSAPP", "PROMOBIT", "OFERTA", "OFERTAS", "ENTRAR", "LIBERADO", "OFF", "DESCONTO", "EXCLUSIVO", "COMPRAS", "ACIMA", "REGRAS", "APROVEITE", "APP", "SITE", "VÁLIDO", "SELECIONADOS", "LISTA", "ALERTAS"]

    for nome_loja, dados in LOJAS_CONFIG.items():
        print(f"\n🔎 Invasão Humana na loja: {nome_loja.upper()}...")
        try:
            driver.get(dados["url"])
            time.sleep(5)
            
            driver.execute_script("window.scrollTo(0, 400);")
            time.sleep(2)

            # 1. INJETA O SEQUESTRADOR E CLICA NO BOTÃO
            dados_cupom = driver.execute_script("""
                // 🏴‍☠️ SEQUESTRO DE NAVEGAÇÃO
                window.capturedOutUrl = '';
                window.open = function(url) { 
                    window.capturedOutUrl = url; 
                    return null; 
                };

                let botoes = Array.from(document.querySelectorAll('button, a, div, span')).filter(el =>
                    el.innerText && el.innerText.trim().toLowerCase() === 'pegar cupom'
                );

                let btn = botoes.sort((a, b) => b.querySelectorAll('*').length - a.querySelectorAll('*').length).pop();
                if(!btn) return null;

                let card = btn.closest('div');
                let parent = btn.parentElement;
                for(let i=0; i<6; i++) {
                    if(parent && parent.innerText && parent.innerText.length > 30) {
                        card = parent; break;
                    }
                    if(parent) parent = parent.parentElement;
                }

                let title = "Cupom Oculto";
                if(card) {
                    let txts = Array.from(card.querySelectorAll('p, h2, h3, span, div')).filter(e => e.innerText && e.innerText.length > 15 && !e.innerText.toLowerCase().includes('pegar cupom'));
                    if(txts.length > 0) title = txts[0].innerText.split('\\n')[0];
                }

                btn.click();
                if(btn.parentElement) btn.parentElement.click();

                return {titulo: title};
            """)

            if not dados_cupom:
                print(f"   -> Nenhum botão 'Pegar cupom' visível na tela.")
                continue

            titulo = dados_cupom['titulo']
            print(f"   -> Botão clicado! Título: {titulo[:40]}...")
            time.sleep(6) 

            # 2. LÊ O CÓDIGO (COM FILTRO BLINDADO)
            modal_dados = driver.execute_script(rf"""
                let res = {{codigo: '', link_out: window.capturedOutUrl}};
                let invalidos = {INVALIDOS};

                function isValido(c) {{
                    if(!c) return false;
                    c = c.toUpperCase().trim();
                    if (/[\s%]/.test(c)) return false; 
                    if (c.length < 3 || c.length > 20) return false;
                    if (invalidos.includes(c)) return false;
                    return true;
                }}

                let inputs = document.querySelectorAll('input[readonly], input[type="text"]');
                for(let i of inputs) {{
                    if(isValido(i.value)) {{
                        res.codigo = i.value.trim(); break;
                    }}
                }}
                
                if(!res.codigo) {{
                    let elements = document.querySelectorAll('div, span, p, b, strong');
                    for(let el of elements) {{
                        let txt = (el.innerText || '').trim();
                        if (isValido(txt)) {{
                            let style = window.getComputedStyle(el);
                            if (style.borderStyle.includes('dashed') || (el.className && typeof el.className === 'string' && el.className.toLowerCase().includes('copy'))) {{
                                res.codigo = txt; break;
                            }}
                        }}
                    }}
                }}

                if(!res.codigo) {{
                    let text = document.body.innerText;
                    let match = text.match(/(?:código|cupom)[:\s]+([a-zA-Z0-9]{3,20})\b/i);
                    if (match && isValido(match[1])) res.codigo = match[1].toUpperCase();
                }}

                if(!res.link_out) {{
                    let links = document.querySelectorAll('a');
                    for(let a of links) {{
                        let href = a.href || '';
                        let txt = (a.innerText || '').toLowerCase();
                        if(href.includes('/out/') || href.includes('/redirect/') || txt.includes('loja') || txt.includes('comprar')) {{
                            if(!href.includes('whatsapp') && !href.includes('/cupons/')) {{
                                res.link_out = href; break;
                            }}
                        }}
                    }}
                }}
                
                return res;
            """)

            codigo = modal_dados.get('codigo', '')
            link_out = modal_dados.get('link_out', '')

            # Tentar ler o código no título
            match_tit = re.search(r'(?:cupom|código)(?!\s+liberado)[\s:]*([A-Za-z0-9]+)', titulo, re.IGNORECASE)
            if match_tit:
                possivel_cod = match_tit.group(1).upper()
                if possivel_cod not in INVALIDOS:
                    codigo = possivel_cod

            if not link_out:
                print(f"   ⚠️ Falha ao achar o link de saída.")
                continue

            if not codigo or codigo.strip() == "":
                codigo = "Aplicado no Link!"

            print(f"   -> Código achado ({codigo}). Resolvendo link de destino...")

            # 3. NAVEGA NO LINK NA MESMA ABA (LAVA-JATO OFICIAL)
            driver.get(link_out)
            tempo_espera = 0
            while tempo_espera < 15:
                url_atual = driver.current_url.lower()
                if "promobit.com.br" not in url_atual:
                    break
                time.sleep(1)
                tempo_espera += 1

            link_final_loja = driver.current_url
            
            # 🛡️ PROTEÇÃO ANTI-LINK QUEBRADO
            if "promobit" in link_final_loja or "traffic/error" in link_final_loja:
                print(f"   ⚠️ Link preso ou erro detectado. Redirecionando para a Home Oficial como fallback...")
                homes = {
                    "amazon": "https://www.amazon.com.br/",
                    "aliexpress": "https://pt.aliexpress.com/",
                    "shopee": "https://shopee.com.br/",
                    "magalu": "https://www.magazineluiza.com.br/",
                    "mercado livre": "https://www.mercadolivre.com.br/",
                    "kabum": "https://www.kabum.com.br/",
                    "netshoes": "https://www.netshoes.com.br/"
                }
                link_final_loja = homes.get(nome_loja, "https://www.google.com.br")

            link_base = link_final_loja.split('?')[0]

            # 4. INJEÇÃO DE COMISSÃO (Colocando a sua Tag na Página de Produtos)
            if nome_loja == "shein":
                link_final_loja = link_base + "?affiliateID=5BLU4"
            elif nome_loja == "magalu":
                match_magalu = re.search(r'magazineluiza\.com\.br/([^/]+)/.*?(?:oferta|p|produto)/([a-z0-9]{7,10})', link_base)
                magalu_id = os.getenv("MAGALU_ID", "magazinelittleigor")
                if match_magalu:
                    link_final_loja = f"https://www.magazinevoce.com.br/{magalu_id}/p/{match_magalu.group(1)}/{match_magalu.group(2)}/"
                else:
                    try: 
                        from main import gerar_link_afiliado
                        link_final_loja = gerar_link_afiliado(link_base, "magalu")
                    except: link_final_loja = link_base
            elif nome_loja != "ifood":
                try:
                    from main import gerar_link_afiliado
                    link_final_loja = gerar_link_afiliado(link_base, nome_loja)
                except: pass

            print(f"   ✔️ SUCESSO ABSOLUTO! CÓDIGO: {codigo}")

            cupons_encontrados.append({
                "is_cupom_puro": True, 
                "loja": nome_loja.capitalize(),
                "nome": titulo,
                "antigo": "N/A",
                "novo": "N/A",
                "porcentagem": 0,
                "link": link_final_loja,
                "imagem_url": dados["logo"],
                "cupom": codigo
            })

        except Exception as e:
            print(f"   ⚠️ Erro inesperado na loja {nome_loja}: {e}")
            continue

    return cupons_encontrados

def coletar_todas_promocoes():
    todas_promocoes = []
    os.system("pkill -9 -f chrome > /dev/null 2>&1")
    os.system("pkill -9 -f chromedriver > /dev/null 2>&1")
    t.sleep(2)

    driver = configurar_driver_unico()
    if driver is None: return []

    try:
        todas_promocoes.extend(coletar_shopee(driver=None))
        todas_promocoes.extend(coletar_aliexpress(driver))
        todas_promocoes.extend(coletar_kabum(driver))
        
        try: driver.quit()
        except: pass
        driver = configurar_driver_unico()
        
        todas_promocoes.extend(coletar_amazon(driver))
        
        try: driver.quit()
        except: pass
        driver = configurar_driver_unico()
        
        todas_promocoes.extend(coletar_mercadolivre(driver))
        todas_promocoes.extend(coletar_netshoes(driver))
        todas_promocoes.extend(coletar_banggood(driver))
        
        todas_promocoes.extend(coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/shein/", "Shein"))
        todas_promocoes.extend(coletar_via_promobit(driver, "https://www.promobit.com.br/promocoes/loja/magazine-luiza/", "Magalu"))
        
        # 🌟 O MOTOR DOS CUPONS LIGADO AQUI!
        todas_promocoes.extend(coletar_cupons_promobit(driver))
        
    finally:
        try: driver.quit()
        except: pass

    return [p for p in todas_promocoes if p.get("porcentagem", 0) >= DESCONTO_MINIMO or p.get("is_cupom_puro")]

# ==========================================
# 📡 ENVIOS DE MENSAGEM (DISCORD, WHATSAPP, TELEGRAM, X)
# ==========================================
def formatar_mensagem_wpp(promo):
    is_cupom_puro = promo.get("is_cupom_puro", False)
    
    # 🛡️ Correção Anti-Crash: Verifica se o cupom existe antes de dar .strip()
    cupom_bruto = promo.get('cupom')
    cupom_texto = cupom_bruto.strip() if cupom_bruto else ""

    if is_cupom_puro:
        if cupom_texto == "Aplicado no Link!":
            mensagem = (
                f"NOVO CUPOM {promo['loja'].upper()}\n\n"
                f"⚠️ *cupom:* _Aplicado no Link!_ 🎫\n"
                f"{promo['nome']}\n\n"
                f"↪️ *Ative aqui e pesquise pelo produto desejado:*\n"
                f"{promo['link']} 😎"
            )
        else:
            mensagem = (
                f"🚨 *Cupom {promo['loja']}*\n\n"
                f"🏷️ {promo['nome']}\n\n"
                f"🎟️ *Cupom:* {cupom_texto}\n\n"
                f"🛒 *Resgate aqui:* {promo['link']}\n\n"
                f"🚀 *Mais ofertas e cupons:* https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi"
            )
    else:
        mensagem = f"🚨 *Oferta {promo['loja']}*\n\n"
        gancho_ia = promo.get('gancho_ia')
        if gancho_ia:
            mensagem += f"_{gancho_ia}_\n\n"
        mensagem += f"🏷️ *{promo['nome']}*\n"
        mensagem += f"❌ De: ~{promo['antigo']}~\n"
        mensagem += f"✅ Por: *{promo['novo']}* ({promo['porcentagem']}% OFF!)\n\n"
        
        # Só exibe se cupom_texto existir e for diferente de "Ver na página!"
        if cupom_texto and cupom_texto != "Ver na página!":
            mensagem += f"🎟️ Use o cupom: {cupom_texto}\n"
            
        mensagem += f"\n🛒 *Resgate aqui:* {promo['link']}\n\n"
        mensagem += f"🔗 *Mais ofertas e cupons:* https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi"
        
    return mensagem

def enviar_whatsapp(texto_promocao, imagem_url=None):
    url_servidor = "https://promobotigor.uazapi.com"
    token_instancia = "ed3356c9-800f-450e-be0c-a7bfa0d6ea1c"
    headers = {"token": token_instancia, "Content-Type": "application/json"}

    destinos = [
        "120363427958595914@g.us",
        "120363410769611518@newsletter"
    ]
    
    try:
        b64_data = None
        if imagem_url and imagem_url.startswith("http"):
            try:
                res_img = requests.get(imagem_url, timeout=12)
                if res_img.status_code == 200:
                    import io, base64
                    from PIL import Image
                    
                    buffer = io.BytesIO()
                    img = Image.open(io.BytesIO(res_img.content))
                    if img.mode in ("RGBA", "P"): img = img.convert("RGB")
                    img.save(buffer, format="JPEG")
                    img_bytes = buffer.getvalue()
                    b64_string = base64.b64encode(img_bytes).decode('utf-8')
                    b64_data = f"data:image/jpeg;base64,{b64_string}"
            except:
                pass

        for id_destino in destinos:
            enviou_com_foto = False

            if b64_data:
                payload_media = {
                    "number": id_destino,
                    "type": "image",
                    "file": b64_data,
                    "caption": texto_promocao,
                    "text": texto_promocao
                }
                url_media = f"{url_servidor}/send/media"
                res = requests.post(url_media, json=payload_media, headers=headers, timeout=20)
                
                if res.status_code in [200, 201]:
                    enviou_com_foto = True
            
            if not enviou_com_foto:
                payload_text = {"number": id_destino, "text": texto_promocao}
                url_texto = f"{url_servidor}/send/text"
                requests.post(url_texto, json=payload_text, headers=headers, timeout=15)
                
        return True
    except:
        return False

def enviar_mensagem_convite():
    url_servidor = "https://promobotigor.uazapi.com" 
    token_instancia = "ed3356c9-800f-450e-be0c-a7bfa0d6ea1c"
    
    destinos = [
        "120363427958595914@g.us",
        "120363410769611518@newsletter"
    ]
    
    texto_convite = (
        "🚀 *AJUDE O NOSSO GRUPO A CRESCER!*\n\n"
        "Está curtindo as promoções e economizando muito nas compras? "
        "Compartilhe o nosso grupo e nosso canal com seus amigos e familiares para eles não perderem esses achados também!\n\n"
        "👉 *Link do Grupo:* https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi\n\n"
        "👉 *Link do Canal:* https://whatsapp.com/channel/0029Vb8fFxKLSmbU1tYdvO2f\n\n"
        "Quanto mais gente no grupo, mais ofertas exclusivas e cupons secretos nós conseguimos trazer! 🔥"
    )
    
    headers = {"token": token_instancia, "Content-Type": "application/json"}
    caminho_imagem = "convite.png" 

    try:
        b64_data = None
        if os.path.exists(caminho_imagem):
            with open(caminho_imagem, "rb") as image_file:
                img_bytes = image_file.read()
                b64_string = base64.b64encode(img_bytes).decode('utf-8')
                b64_data = f"data:image/png;base64,{b64_string}"

        for id_destino in destinos:
            enviou_com_foto = False
            
            if b64_data:
                payload_media = {
                    "number": id_destino,
                    "type": "image",
                    "file": b64_data,
                    "caption": texto_convite,
                    "text": texto_convite
                }
                res = requests.post(f"{url_servidor}/send/media", json=payload_media, headers=headers, timeout=20)
                
                if res.status_code in [200, 201]:
                    enviou_com_foto = True
            
            if not enviou_com_foto:
                payload_text = {
                    "number": id_destino,
                    "text": texto_convite
                }
                requests.post(f"{url_servidor}/send/text", json=payload_text, headers=headers, timeout=15)
                
    except: 
        pass

async def enviar_telegram(loja, nome, antigo, novo, porcentagem, link, imagem_url, cupom=None, **kwargs):
    if not TOKEN_TELEGRAM or not CHAT_ID: return
    
    is_cupom_puro = kwargs.get("is_cupom_puro", False)
    
    if is_cupom_puro:
        if cupom and cupom.strip() == "Aplicado no Link!":
            texto = (
                f"#anuncio\n\n"
                f"<b>NOVO CUPOM {loja.upper()}</b>\n\n"
                f"⚠️ <b>cupom:</b> <i>Aplicado no Link!</i> 🎫\n"
                f"{nome}\n\n"
                f"↪️ <b>Ative aqui e pesquise pelo produto desejado:</b>\n"
                f"{link} 😎\n\n"
                f"🚀 <b>Mais ofertas e cupons:</b> https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi"
            )
        else:
            texto = (
                f"#anuncio\n\n"
                f"🚨 <b>Cupom {loja}</b>\n\n"
                f"🏷️ {nome}\n\n"
                f"🎟️ <b>Cupom:</b> <code>{cupom}</code>\n\n"
                f"🛒 <b>Resgate aqui:</b> {link}\n\n"
                f"🚀 <b>Mais ofertas e cupons:</b> https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi"
            )
    else:
        gancho_ia = kwargs.get("gancho_ia")
        texto = f"#anuncio\n\n🚨 <b>Oferta {loja}</b>\n\n"
        if gancho_ia:
            texto += f"<i>{gancho_ia}</i>\n\n"
        texto += (
            f"🏷️ <b>{nome}</b>\n"
            f"❌ De: <s>{antigo}</s>\n"
            f"✅ Por: <b>{novo}</b> ({porcentagem}% OFF!)\n"
        )
        if cupom and cupom != "Ver na página!":
            texto += f"\n🎟️ Use o cupom: <code>{cupom}</code>\n"
            
        texto += f"\n🛒 <b>Resgate aqui:</b> {link}\n\n"
        texto += f"🔗 <b>Mais ofertas e cupons:</b> https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi"
    
    payload = {"chat_id": CHAT_ID, "parse_mode": "HTML"}
    
    if imagem_url:
        url_api = f"https://api.telegram.org/bot{TOKEN_TELEGRAM}/sendPhoto"
        payload["photo"] = imagem_url
        payload["caption"] = texto
    else:
        url_api = f"https://api.telegram.org/bot{TOKEN_TELEGRAM}/sendMessage"
        payload["text"] = texto

    try:
        import requests
        resposta = await asyncio.to_thread(requests.post, url_api, json=payload)
        
        if resposta.status_code != 200 and imagem_url:
            url_fallback = f"https://api.telegram.org/bot{TOKEN_TELEGRAM}/sendMessage"
            payload_fallback = {
                "chat_id": CHAT_ID, 
                "text": texto, 
                "parse_mode": "HTML", 
                "disable_web_page_preview": True
            }
            await asyncio.to_thread(requests.post, url_fallback, json=payload_fallback)
    except: pass

async def enviar_discord_embed(canal, loja, nome, antigo, novo, porcentagem, link, imagem_url, cupom=None, **kwargs):
    url_api = f"https://discord.com/api/v9/channels/{canal}/messages"
    headers = {"Authorization": f"Bot {BOT_TOKEN}", "Content-Type": "application/json"}
    
    is_cupom_puro = kwargs.get("is_cupom_puro", False)
    
    if is_cupom_puro:
        if cupom and cupom.strip() == "Aplicado no Link!":
            descricao = f"⚠️ **cupom:** *Aplicado no Link!* 🎫\n{nome}\n\n↪️ **Ative aqui e pesquise pelo produto desejado:**\n{link} 😎\n\n🚀 **Mais ofertas:** [Entre no nosso grupo VIP!](https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi)"
        else:
            descricao = f"🏷️ {nome}\n\n🎟️ **Cupom:** `{cupom}`\n\n🛒 **Resgate aqui:** {link}\n\n🚀 **Mais ofertas e cupons:** [Entre no nosso grupo VIP!](https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi)"
        
        embed = {
            "title": f"NOVO CUPOM {loja.upper()}",
            "description": descricao,
            "color": 3447003,
            "image": {"url": imagem_url} if imagem_url else {}
        }
    else:
        gancho_ia = kwargs.get("gancho_ia")
        descricao = ""
        if gancho_ia:
            descricao += f"*{gancho_ia}*\n\n"
        descricao += f"🏷️ **{nome[:100]}...**\n❌ De: ~~{antigo}~~\n✅ Por: **{novo}** ({porcentagem}% OFF!)\n"
        if cupom and cupom != "Ver na página!":
            descricao += f"\n🎟️ Use o cupom: `{cupom}`\n"
            
        descricao += f"\n🛒 **Resgate aqui:** {link}\n\n🔗 **Mais ofertas e cupons:** [Entre no nosso grupo VIP!](https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi)"
        
        embed = {
            "title": f"🚨 Oferta {loja.upper()}",
            "description": descricao,
            "color": 15158332,
            "image": {"url": imagem_url} if imagem_url else {}
        }

    try: await asyncio.to_thread(requests.post, url_api, headers=headers, json={"embeds": [embed]})
    except: pass

def enviar_twitter_sync(loja, nome, antigo, novo, porcentagem, link, cupom=None, **kwargs):
    if kwargs.get("is_cupom_puro", False): return # Ignora cupons no twitter
    if porcentagem < 60: return
    try:
        if float(str(novo).replace('R$', '').replace('.', '').replace(',', '.').strip()) < 30.00: return
    except: pass
    if not os.path.exists(COOKIES_PATH): return

    driver = configurar_driver_unico()
    if not driver: return
    try:
        driver.set_page_load_timeout(35)
        driver.get("https://x.com/404")
        t.sleep(3)
        try:
            with open(COOKIES_PATH, "r", encoding="utf-8") as f:
                cookies = json.load(f)
                for cookie in cookies:
                    try: driver.add_cookie({'name': cookie['name'], 'value': cookie['value'], 'domain': cookie['domain']})
                    except: pass
        except: return

        link_whatsapp = os.getenv("LINK_GRUPO_WHATSAPP", "https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi")
        link_telegram = os.getenv("LINK_GRUPO_TELEGRAM", "https://t.me/little_promoo")
        loja_hashtag = loja.replace(" ", "").replace("!", "")
        texto_tweet = f"🚨 {loja.upper()}\n\n📦 {nome[:55]}...\n\nDe: {antigo}\nPor: {novo} ({porcentagem}% OFF! 🔥)\n"
        if cupom and cupom != "Ver na página!": texto_tweet += f"🎟️ Cupom: {cupom}\n"
        texto_tweet += f"\n🛒 COMPRE AQUI:\n{link}\n\n👇 MAIS OFERTAS:\nTELEGRAM:{link_telegram}\n\nWHATSAPP:{link_whatsapp}\n\n#{loja_hashtag}"

        texto_codificado = urllib.parse.quote(texto_tweet)
        driver.get(f"https://x.com/intent/tweet?text={texto_codificado}")
        t.sleep(10) 

        if "login" in driver.current_url or driver.current_url.endswith("x.com/"): return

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
        clicou = driver.execute_script(script_clique)
        if not clicou:
            t.sleep(4) 
            clicou = driver.execute_script(script_clique)
        t.sleep(5)
    except: pass
    finally:
        try: driver.quit()
        except: pass

# ==========================================
# 🤖 BOT DISCORD E LOOP PRINCIPAL
# ==========================================
class PromoBot(discord.Client):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.id_do_grupo = "120363427958595914@g.us" 

    def processar_whatsapp_em_lote(self, promocoes_para_enviar):
        if not promocoes_para_enviar: return
        print(f"\n🚀 Iniciando lote do WhatsApp (Uazapi) com {len(promocoes_para_enviar)} ofertas!")
        for promo in promocoes_para_enviar:
            texto_pronto = formatar_mensagem_wpp(promo)
            enviou = enviar_whatsapp(texto_pronto, promo.get("imagem_url"))
            if enviou:
                print(f"✅ WhatsApp: Oferta enviada - {promo['nome'][:30]}...")
                t.sleep(10) 
            else:
                print(f"❌ WhatsApp: Falha ao enviar - {promo['nome'][:30]}...")

    @tasks.loop(hours=2)
    async def rotina_do_convite(self):
        print("⏰ Hora de enviar o convite do WhatsApp!")
        await asyncio.to_thread(enviar_mensagem_convite)

    async def on_ready(self):
        if not self.rotina_do_convite.is_running(): self.rotina_do_convite.start()
        print(f"🟢 Bot conectado como {self.user}! Dando a partida no motor...")
        if not self.monitoramento.is_running(): self.monitoramento.start()

    @tasks.loop(minutes=INTERVALO_BUSCA)
    async def monitoramento(self):
        print("\n🔍 Iniciando nova patrulha de ofertas...")
        try:
            promocoes = await asyncio.to_thread(coletar_todas_promocoes)
            promocoes_novas_whatsapp = []
            print(f"✅ Patrulha finalizada! {len(promocoes)} promoções passaram no filtro.")

            for i, promocao in enumerate(promocoes, 1):
                await asyncio.sleep(2)
                

                # 🌟 O BLOQUEIO CRÍTICO DO CUPOM ÚNICO RESOLVIDO AQUI
                if promocao.get("is_cupom_puro"):
                    # Pega os primeiros 20 caracteres do título para garantir que cada oferta seja única no banco de dados!
                    id_titulo = promocao['nome'].replace(" ", "").replace("\n", "")[:20]
                    identificador = f"CUPOM-{promocao['loja']}-{id_titulo}"
                else:
                    identificador = extrair_identificador(promocao["link"])

                preco_atual = limpar_preco(promocao.get("novo", "0"))

                if pode_enviar(identificador, preco_atual):
                    try:
                        print(f"📡 Processando ({i}/{len(promocoes)}): {promocao['nome'][:30]}...")

                        # 🤖 Gera o gancho personalizado da IA antes de disparar pras plataformas
                        if not promocao.get("is_cupom_puro"):
                            promocao["gancho_ia"] = await asyncio.to_thread(gerar_gancho_ia, promocao["nome"], promocao["loja"])

                        await enviar_discord_embed(canal=DISCORD_CHANNEL_ID, **promocao)
                        await asyncio.sleep(1.5)
                        await enviar_discord_embed(canal=DISCORD_CHANNEL_ID_RAFAEL, **promocao)
                        await asyncio.sleep(1.5)

                        await asyncio.to_thread(
                            enviar_twitter_sync, loja=promocao["loja"], nome=promocao["nome"], antigo=promocao["antigo"],
                            novo=promocao["novo"], porcentagem=promocao["porcentagem"], link=promocao["link"], cupom=promocao.get("cupom"), is_cupom_puro=promocao.get("is_cupom_puro")
                        )
                        await enviar_telegram(**promocao)
                        promocoes_novas_whatsapp.append(promocao)
                        marcar_como_enviado(identificador, preco_atual)
                        await asyncio.sleep(4)
                    except Exception as e: print(f"⚠️ Erro ao processar oferta: {e}")
                        
            if promocoes_novas_whatsapp:
                print(f"\n🚀 Iniciando lote do WhatsApp com {len(promocoes_novas_whatsapp)} promoções!")
                await asyncio.to_thread(self.processar_whatsapp_em_lote, promocoes_novas_whatsapp)
            else:
                print("\n💤 Nenhuma oferta nova para o WhatsApp nesta rodada.")
                
        except Exception as e:
            print(f"Erro no loop de monitoramento: {e}")

if __name__ == "__main__":
    intents = discord.Intents.default()
    client = PromoBot(intents=intents)
    client.run(BOT_TOKEN)