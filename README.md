# 🚀 PromoDisc: Automação Inteligente de Promoções + Mirror Bot

O **PromoDisc** é um sistema avançado e híbrido de automação de afiliados. Desenvolvido para atuar com dupla ignição, ele combina motores próprios de extração web (Selenium/API) com um Módulo Espião (Mirror Bot) que clona ofertas de grupos concorrentes no Telegram em milissegundos.

O sistema filtra oportunidades de alto impacto e dispara os links de afiliado convertidos simultaneamente no Discord, Telegram e Twitter (X).

## 🛠️ Como Funciona
O PromoDisc opera em duas frentes simultâneas gerenciadas por um loop assíncrono:

1. **Motores de Extração (Scrapers Nativos):**
   * Varredura direta na Amazon, Mercado Livre, KaBuM!, Netshoes, Banggood, Magalu (via interceptação), Shopee (via API Oficial GraphQL) e AliExpress.
   * Utiliza o `undetected-chromedriver` com JavaScript injetado para leitura direta da memória RAM e DOM, evitando bloqueios de interface e captchas de arrasto.
   * Trava de segurança por preço mínimo e desconto percentual.

2. **Módulo Espião (Telethon Mirror Bot):**
   * Conecta diretamente à infraestrutura do Telegram como um usuário autêntico (via `API_ID` e `API_HASH`).
   * Escuta silenciosamente múltiplos grupos alvo concorrentes simultaneamente.
   * Intercepta mensagens com promoções, expande URLs encurtadas na surdina (`requests`), converte para os links de afiliado do próprio projeto e republica no canal oficial de forma instantânea.

3. **Automação de Disparo (Twitter Bypass):**
   * Para o X (Twitter), utiliza injeção direta de `cookies_twitter.json` contornando proteções de login, publicando de forma orgânica simulando cliques reais em botões, blindando a conta contra suspensões de API tradicionais.

## 🏗️ Requisitos do Servidor (VPS)
* Linux (Debian/Ubuntu recomendado) com `xvfb` instalado.
* Python 3.12+
* Google Chrome nativo e ChromeDriver compatível.
* Conexão estável para a verificação de links via `Telethon` e `cffi_requests`.

## 🚀 Como Clonar e Rodar

### 1. Clonagem e Dependências
```bash
git clone [https://github.com/seu-usuario/promoDisc.git](https://github.com/seu-usuario/promoDisc.git)
cd promoDisc
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt