# 🚀 PromoBot (PromoDisc) - O Motor Definitivo de Ofertas e Cupons

Um bot automatizado e inteligente construído em Python e Selenium para rastrear, extrair e publicar as melhores promoções e cupons da internet. Ele atua como um "Sniper Curador", interceptando descontos ocultos, convertendo-os em links de afiliado e disparando em massa para grupos de **WhatsApp, Telegram, Discord e Twitter (X)**.

## ✨ Principais Funcionalidades

* **🕵️‍♂️ Extração Inteligente (Bypass de Bloqueios):** Navega invisível (Headless + Xvfb) e burla sistemas anti-bot e geolocalização de e-commerces.
* **🎯 Modo Curador (Filtro Anti-Lixo):** Limpa quebras de linha e detecta automaticamente se o desconto exige um código digitável ou se já está "Aplicado no Link!".
* **🛡️ Escudo Anti-Link Quebrado:** Intercepta redirecionamentos falhos e injeta o seu link de afiliado diretamente na URL oficial da oferta.
* **🔗 Auto-Afiliado:** Converte automaticamente links limpos para os seus links de comissão (Amazon, AliExpress, Shopee, Magalu, Mercado Livre, KaBuM!, Netshoes e Banggood).
* **💾 Memória Anti-Flood (SQLite):** Banco de dados integrado que memoriza ofertas enviadas pelo ID/Título para nunca enviar itens duplicados nos seus grupos.
* **📱 Multi-Plataforma:** Dispara mensagens com layouts personalizados (Rich Embeds no Discord, HTML no Telegram e formatação nativa via API Uazapi no WhatsApp).

## 🏪 Lojas Suportadas
* 🛒 Mercado Livre
* 📦 Amazon
* 🛍️ AliExpress
* 🟠 Shopee
* 🔵 Magalu
* 🥷 KaBuM!
* 👟 Netshoes
* 🌐 Banggood
* 👗 Shein

## ⚙️ Pré-requisitos e Instalação

Você precisará de um ambiente Linux (ou WSL), Python 3 instalado e o Google Chrome atualizado.

1. **Clone o repositório:**
   ```bash
   git clone [https://github.com/seu-usuario/promoDisc.git](https://github.com/seu-usuario/promoDisc.git)
   cd promoDisc
Crie um ambiente virtual e instale as dependências:

Bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
(Dependências principais: discord.py, selenium, undetected-chromedriver, requests, curl_cffi, Pillow, python-dotenv)

Configuração do Xvfb (Para VPS/Servidores sem monitor):

Bash
sudo apt-get install xvfb
🔐 Configuração das Variáveis de Ambiente (.env)
Crie um arquivo .env na raiz do projeto e preencha com as suas chaves (nunca comite este arquivo!):

Snippet de código
# Tokens dos Bots
DISCORD_BOT_TOKEN=seu_token_discord
DISCORD_CHANNEL_ID=id_do_canal_principal
TOKEN_TELEGRAM=seu_token_bot_telegram
CHAT_ID=id_do_chat_telegram

# Configurações do Motor
INTERVALO_BUSCA_MINUTOS=10
DESCONTO_MINIMO_PERCENTUAL=10
LINK_GRUPO_TELEGRAM=[https://t.me/seu_grupo](https://t.me/seu_grupo)

# Tags de Afiliado (Crucial para as comissões)
AMAZON_TAG=sua_tag
MAGALU_ID=seu_id
AWIN_AFFILIATE_ID=seu_id_awin
AWIN_KABUM_MID=seu_id
SHOPEE_APP_ID=seu_app_id
SHOPEE_APP_SECRET=seu_app_secret
BANGGOOD_AFFILIATE_ID=seu_id_banggood
RAKUTEN_NETSHOES_ID=seu_id_rakuten
ALIEXPRESS_AFF_KEY=sua_chave_ali

# Opcional
PROXY_BRASIL=http://usuario:senha@ip:porta
🚀 Como Rodar o Robô
No seu servidor (VPS) ou terminal Linux local, inicie o robô utilizando o display virtual para evitar que o Chrome consuma recursos de interface gráfica ou seja barrado por proteções headless:

Bash
xvfb-run -a python3 main.py
🧹 Manutenção: Como limpar o Banco de Dados
Se você precisar zerar o histórico do robô para que ele reenvie as promoções ativas, basta parar a execução e apagar o banco SQLite. Ele será recriado automaticamente na próxima execução.

Bash
pkill -9 python3
rm promocoes_enviadas.db
xvfb-run -a python3 main.py
Feito com ☕ e código focado em conversão máxima.

projeto funcionando: https://chat.whatsapp.com/KLqr9ea4MMu1wCAcVXMPQi

Pronto! Se quiser que eu altere ou adicione mais algum detalhe na documentação, é só dar o grito. Missão cumprida! 🚀👨‍💻
