# -*- coding: utf-8 -*-
"""Testes automatizados para gestao.py e utilitários do main.py."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from gestao import (
    GestorPromoBot,
    classificar_oferta_feminina,
    extrair_regra_desconto_texto,
    fmt_brl,
    limpar_preco_valor,
)


class TestGestorPromoBot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        self.gestor = GestorPromoBot(
            self.db_path,
            config={
                "dias_para_reenvio": 2,
                "desconto_minimo": 10,
                "desconto_suspeito": 90,
                "rejeitar_desconto_artificial": True,
                "silencio_ativo": True,
                "silencio_inicio": 23,
                "silencio_fim": 7,
                "tz_offset_horas": -3,
                "alerta_ciclos_zerados": 3,
                "alerta_cooldown_horas": 6,
            },
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_limpar_preco_brl(self):
        self.assertAlmostEqual(limpar_preco_valor("R$ 1.299,90"), 1299.90)
        self.assertAlmostEqual(limpar_preco_valor("R$ 89,50"), 89.50)
        self.assertAlmostEqual(limpar_preco_valor("199.90"), 199.90)
        self.assertEqual(fmt_brl(1299.9), "R$ 1.299,90")

    def test_horario_silencioso(self):
        tz = timezone(timedelta(hours=-3))
        self.assertTrue(self.gestor.esta_em_horario_silencioso(datetime(2026, 11, 26, 23, 30, tzinfo=tz)))
        self.assertTrue(self.gestor.esta_em_horario_silencioso(datetime(2026, 11, 26, 3, 15, tzinfo=tz)))
        self.assertFalse(self.gestor.esta_em_horario_silencioso(datetime(2026, 11, 26, 7, 0, tzinfo=tz)))
        self.assertFalse(self.gestor.esta_em_horario_silencioso(datetime(2026, 11, 26, 14, 0, tzinfo=tz)))

    def test_filtro_desconto_artificial_e_curado(self):
        fake = {
            "loja": "KaBuM!",
            "nome": "Mouse Gamer",
            "antigo": None,
            "novo": "R$ 100,00",
            "porcentagem": 0,
            "link": "https://www.kabum.com.br/produto/123",
            "desconto_artificial": True,
        }
        ok, motivo, _ = self.gestor.pontuar_e_validar(fake, "KABUM-123")
        self.assertFalse(ok)
        self.assertEqual(motivo, "desconto_artificial")

        curado = dict(fake, loja="Mercado Livre", origem_curada=True)
        ok_c, _, p_c = self.gestor.pontuar_e_validar(curado, "MLB-999")
        self.assertTrue(ok_c)
        self.assertIsNone(p_c["antigo"])
        self.assertEqual(p_c["porcentagem"], 0)

    def test_menor_preco_historico_e_fila_por_score(self):
        self.gestor.marcar_como_enviado("AMZ-B000000001", 200.0, loja="Amazon", titulo="Fone")
        # Mesmo preço -> bloqueado
        ok_same, motivo_same, _ = self.gestor.avaliar_envio("AMZ-B000000001", 200.0)
        self.assertFalse(ok_same)
        self.assertEqual(motivo_same, "duplicada")

        # Preço menor -> libera como menor preço histórico!
        oferta_menor = {
            "loja": "Amazon",
            "nome": "Fone",
            "antigo": "R$ 250,00",
            "novo": "R$ 150,00",
            "porcentagem": 40,
            "link": "https://www.amazon.com.br/dp/B000000001",
            "imagem_url": "https://m.media-amazon.com/images/I/test.jpg",
        }
        oferta_normal = {
            "loja": "Shopee",
            "nome": "Cabo USB",
            "antigo": "R$ 50,00",
            "novo": "R$ 40,00",
            "porcentagem": 20,
            "link": "https://s.shopee.com.br/abc",
            "imagem_url": "https://cf.shopee.com.br/file/test",
        }
        add, desc = self.gestor.enfileirar([
            ("SHP-1", oferta_normal),
            ("AMZ-B000000001", oferta_menor),
        ])
        self.assertEqual(add, 2)
        self.assertEqual(desc, {})

        lote = self.gestor.retirar_proximos_da_fila(limite=1)
        self.assertEqual(len(lote), 1)
        self.assertEqual(lote[0]["identificador"], "AMZ-B000000001")
        self.assertTrue(lote[0]["promo"].get("menor_preco_historico"))

    def test_alerta_saude_lojas_e_cooldown(self):
        self.assertIsNone(self.gestor.registrar_resultado_loja("Amazon", 0, "bloqueio"))
        self.assertIsNone(self.gestor.registrar_resultado_loja("Amazon", 0, "bloqueio"))
        alerta = self.gestor.registrar_resultado_loja("Amazon", 0, "bloqueio")
        self.assertIsNotNone(alerta)
        self.assertIn("Amazon", alerta)
        # 4º ciclo dentro do cooldown -> não repete alerta
        self.assertIsNone(self.gestor.registrar_resultado_loja("Amazon", 0, "bloqueio"))
        # Recuperou -> zera contador
        self.assertIsNone(self.gestor.registrar_resultado_loja("Amazon", 5))
        rel = self.gestor.obter_relatorio_saude()
        self.assertEqual(rel[0]["ciclos_zerados"], 0)


    def test_classificador_feminino_e_filas_separadas(self):
        # 1) Grande marca de beleza na Amazon -> APROVADA com marca destacada
        perfume = {
            "loja": "Amazon",
            "nome": "Perfume Carolina Herrera Good Girl Eau de Parfum 80ml",
            "antigo": "R$ 699,00",
            "novo": "R$ 449,00",
            "porcentagem": 36,
            "link": "https://www.amazon.com.br/dp/B07XXXXXXX",
        }
        ok, cat, marca = classificar_oferta_feminina(perfume)
        self.assertTrue(ok)
        self.assertEqual(cat, "Perfumaria")
        self.assertEqual(marca, "Carolina Herrera")

        # Bolsas, Sapatos e Acessórios (exemplos dos prints)
        bolsa = {"loja": "Shopee", "nome": "Bolsa Tiracolo Santa Lolla Preta", "novo": "R$ 159,90"}
        ok_b, cat_b, marca_b = classificar_oferta_feminina(bolsa)
        self.assertTrue(ok_b)
        self.assertEqual(cat_b, "Bolsas")
        self.assertEqual(marca_b, "Santa Lolla")

        sapato = {"loja": "Amazon", "nome": "Sandália Salto Bloco Vizzano Nude", "novo": "R$ 89,90"}
        ok_s, cat_s, marca_s = classificar_oferta_feminina(sapato)
        self.assertTrue(ok_s)
        self.assertEqual(cat_s, "Sapatos")
        self.assertEqual(marca_s, "Vizzano")

        relogio = {"loja": "Mercado Livre", "nome": "Relógio Life Formatura Feminino Aço Dourado", "novo": "R$ 270,00"}
        ok_r, cat_r, marca_r = classificar_oferta_feminina(relogio)
        self.assertTrue(ok_r)
        self.assertEqual(cat_r, "Acessórios")
        self.assertEqual(marca_r, "Life by Vivara")

        # 2) Perfume masculino, hardware, livros e marcas duvidosas/réplicas -> BLOQUEADOS!
        masc = dict(perfume, nome="Perfume Dior Sauvage Masculino Pour Homme 100ml")
        self.assertFalse(classificar_oferta_feminina(masc)[0])

        # Exemplos reais dos prints que NÃO podem passar nunca:
        livro1 = {
            "loja": "Amazon",
            "nome": "Gramática Fundamental 5",
            "novo": "R$ 80,98",
            "link": "https://www.amazon.com.br/dp/8516123456?tag=littleigor05-20",
            "categoria_hint": "beleza skincare perfume cabelo",
        }
        self.assertFalse(classificar_oferta_feminina(livro1)[0])

        livro2 = {
            "loja": "Amazon",
            "nome": "Oferta Amazon",
            "novo": "R$ 22,72",
            "link": "https://www.amazon.com.br/dp/6583195313?tag=littleigor05-20",
        }
        self.assertFalse(classificar_oferta_feminina(livro2)[0])

        replica1 = {
            "loja": "Shopee",
            "nome": "Body splash Feminino Perfume Deo Colônia Flooratta Red 200ML",
            "novo": "R$ 29,50",
        }
        self.assertFalse(classificar_oferta_feminina(replica1)[0])

        duvidoso = {
            "loja": "Shopee",
            "nome": "Perfume Attracione Feminino by Attracione Woman Mulher",
            "novo": "R$ 49,00",
        }
        self.assertFalse(classificar_oferta_feminina(duvidoso)[0])

        brand_coll = {
            "loja": "Shopee",
            "nome": "Perfumes Importados Brand Collection 25 ml Miniaturas Luxo Feminino",
            "novo": "R$ 49,90",
        }
        self.assertFalse(classificar_oferta_feminina(brand_coll)[0])

        # Trava anti-réplica: Dior/Good Girl por R$ 49 -> BLOQUEADO!
        fake_luxo = dict(perfume, novo="R$ 49,90")
        self.assertFalse(classificar_oferta_feminina(fake_luxo)[0])

        tool = {
            "loja": "Amazon",
            "nome": "Parafusadeira Furadeira de Impacto Sem Fio",
            "novo": "R$ 199,00",
        }
        self.assertFalse(classificar_oferta_feminina(tool)[0])

        # 3) Loja fora das 4 permitidas (KaBuM!) -> BLOQUEADA no feminino
        kabum_item = dict(perfume, loja="KaBuM!")
        self.assertFalse(classificar_oferta_feminina(kabum_item)[0])

        # 4) Filas 'geral' e 'feminino' totalmente independentes
        perfume["marca_destaque"] = marca
        perfume["categoria_feminino"] = cat
        add_g, _ = self.gestor.enfileirar([("AMZ-1", tool)], nicho="geral")
        add_f, _ = self.gestor.enfileirar([("AMZ-2", perfume)], nicho="feminino")
        self.assertEqual(add_g, 0)  # tool sem desconto real (porcentagem 0) é descartada
        self.assertEqual(add_f, 1)

        lote_g = self.gestor.retirar_proximos_da_fila(limite=2, nicho="geral")
        lote_f = self.gestor.retirar_proximos_da_fila(limite=2, nicho="feminino")
        self.assertEqual(len(lote_g), 0)
        self.assertEqual(len(lote_f), 1)
        self.assertEqual(lote_f[0]["nicho"], "feminino")
        self.assertTrue(lote_f[0]["identificador"].startswith("FEM::"))

    def test_lojas_awin_femininas_e_cupons_embutidos(self):
        # 1) Nike, Havaianas, Riachuelo e C&A: só feminino passa na Caçadora
        calca_cea = {
            "loja": "C&A",
            "nome": "Calça Jeans Feminina Oversized com Cintura Média Azul",
            "antigo": None,
            "novo": "R$ 129,99",
            "porcentagem": 0,
            "desconto_artificial": True,
            "secao_feminina": True,
            "link": "https://www.cea.com.br/calca-jeans-oversized-123/p",
        }
        ok_cea, cat_cea, marca_cea = classificar_oferta_feminina(calca_cea)
        self.assertTrue(ok_cea)
        self.assertEqual(cat_cea, "Moda Feminina")
        self.assertEqual(marca_cea, "C&A")

        # Masculino / infantil nessas lojas -> BLOQUEADO na Caçadora!
        nike_masc = {"loja": "Nike", "nome": "Tênis Nike Revolution 7 Masculino Preto", "novo": "R$ 299,90"}
        self.assertFalse(classificar_oferta_feminina(nike_masc)[0])
        chuteira = {"loja": "Nike", "nome": "Chuteira Nike Tiempo Infantil Campo", "novo": "R$ 189,90"}
        self.assertFalse(classificar_oferta_feminina(chuteira)[0])

        # Havaianas feminina -> APROVADA
        hav_fem = {"loja": "Havaianas", "nome": "Sandália Havaianas Slim Feminina Glitz", "novo": "R$ 49,90", "secao_feminina": True}
        self.assertTrue(classificar_oferta_feminina(hav_fem)[0])

        # 2) Motor de Cupons Embutidos (reproduzindo exatamente o print da DICADAJUH!)
        self.gestor.salvar_cupom("cea", "BLACK35", "percentual", 35, minimo=0, origem="manual")
        calca_com_cupom = self.gestor.aplicar_melhor_cupom(calca_cea)
        self.assertEqual(calca_com_cupom["antigo"], "R$ 129,99")
        self.assertEqual(calca_com_cupom["novo"], "R$ 84,49")
        self.assertEqual(calca_com_cupom["porcentagem"], 35)
        self.assertEqual(calca_com_cupom["cupom"], "BLACK35")
        self.assertFalse(calca_com_cupom["desconto_artificial"])

        # Parser automático de texto de cupom
        tipo, val, minimo = extrair_regra_desconto_texto("Ganhe 20% OFF em compras acima de R$ 250,00")
        self.assertEqual((tipo, val, minimo), ("percentual", 20.0, 250.0))

    def test_deduplicacao_variacoes_mesmo_produto_asins_diferentes(self):
        # Caso real dos prints: 4 ASINs diferentes (tamanhos 35/36/37/38) da mesma Sandália Beira Rio
        base = {
            "loja": "Amazon",
            "nome": "Sandália Salto Médio Quadrado Feminina Beira Rio 8436.245",
            "antigo": "R$ 157,30",
            "novo": "R$ 118,65",
            "porcentagem": 25,
            "marca_destaque": "Beira Rio",
        }
        pares = [
            ("AMZ-B0GZX8G5LZ", dict(base, link="https://www.amazon.com.br/dp/B0GZX8G5LZ")),
            ("AMZ-B0GZXJGWG6", dict(base, link="https://www.amazon.com.br/dp/B0GZXJGWG6")),
            ("AMZ-B0GZXKB65J", dict(base, link="https://www.amazon.com.br/dp/B0GZXKB65J")),
            ("AMZ-B0GZX864WK", dict(base, link="https://www.amazon.com.br/dp/B0GZX864WK")),
        ]
        # 1) Na fila: só pode entrar 1 dos 4 tamanhos!
        add, desc = self.gestor.enfileirar(pares, nicho="feminino")
        self.assertEqual(add, 1)
        self.assertEqual(desc.get("duplicada_fila"), 3)

        # 2) Após publicar o 1º ASIN, outro ASIN (outro tamanho/cor) do mesmo modelo NÃO pode entrar de novo
        item = self.gestor.retirar_proximos_da_fila(limite=1, nicho="feminino")[0]
        self.gestor.marcar_como_enviado(item["identificador"], 118.65, loja="Amazon", titulo=base["nome"])
        self.gestor.concluir_item_fila(item["id_fila"], enviado=True)

        variacao_nova = dict(
            base,
            nome="Sandália Salto Médio Quadrado Feminina Beira Rio 8436.245 Preto 38",
            link="https://www.amazon.com.br/dp/B0GZX99999",
        )
        add2, desc2 = self.gestor.enfileirar([("AMZ-B0GZX99999", variacao_nova)], nicho="feminino")
        self.assertEqual(add2, 0)
        self.assertEqual(desc2.get("duplicada_variacao"), 1)

        # 3) Mas se o preço cair de verdade (R$ 118,65 -> R$ 89,90), aí libera!
        queda = dict(variacao_nova, novo="R$ 89,90", porcentagem=43)
        add3, _ = self.gestor.enfileirar([("AMZ-B0GZX99999", queda)], nicho="feminino")
        self.assertEqual(add3, 1)


class TestMainIntegracao(unittest.TestCase):
    def test_imports_e_links_afiliado(self):
        import main

        for fn in (
            "configurar_driver_unico",
            "coletar_aliexpress",
            "coletar_amazon",
            "coletar_mercadolivre",
            "coletar_shopee",
            "coletar_shopee_feminino",
            "coletar_amazon_feminino",
            "coletar_via_promobit",
            "coletar_kabum",
            "coletar_nike",
            "coletar_havaianas",
            "coletar_riachuelo",
            "coletar_cea",
            "sincronizar_cupons_awin",
            "coletar_cupons_promobit",
            "gerar_link_afiliado",
            "normalizar_shopee_endpoint",
            "extrair_url_embutida",
            "resolver_destinos_wpp_feminino",
            "formatar_mensagem_wpp_feminino",
        ):
            self.assertTrue(hasattr(main, fn), f"Faltando função {fn} em main.py")

        # Lojas removidas não devem mais existir
        self.assertFalse(hasattr(main, "coletar_netshoes"))
        self.assertFalse(hasattr(main, "coletar_banggood"))

        # Normalização do endpoint legado /v2/api/graphql -> /graphql
        self.assertEqual(
            main.normalizar_shopee_endpoint("https://open-api.affiliate.shopee.com.br/v2/api/graphql"),
            "https://open-api.affiliate.shopee.com.br/graphql",
        )

        # Extração de URL embutida em link de afiliado (sem precisar abrir Chrome)
        url_awin = "https://www.awin1.com/cread.php?awinmid=17729&awinaffid=123&ued=https%3A%2F%2Fwww.kabum.com.br%2Fproduto%2F99999"
        self.assertEqual(
            main.extrair_url_embutida(url_awin),
            "https://www.kabum.com.br/produto/99999",
        )

        ml = main.gerar_link_afiliado(
            "https://www.mercadolivre.com.br/produto-p-MLB123456#polycard_client=abc",
            "Mercado Livre",
        )
        self.assertIn("matt_word=", ml)
        self.assertIn("matt_tool=", ml)
        self.assertNotIn("#polycard", ml)

        amz = main.gerar_link_afiliado("https://www.amazon.com.br/dp/B09XS7JWHH", "Amazon")
        self.assertIn("tag=", amz)

        # Links de afiliado Awin das 4 lojas novas com os MIDs exatos
        os.environ["AWIN_AFFILIATE_ID"] = "2872277"
        self.assertIn("awinmid=17652&awinaffid=2872277", main.gerar_link_afiliado("https://www.nike.com.br/tenis-123", "Nike"))
        self.assertIn("awinmid=119883&awinaffid=2872277", main.gerar_link_afiliado("https://www.havaianas.com.br/slim-123", "Havaianas"))
        self.assertIn("awinmid=86587&awinaffid=2872277", main.gerar_link_afiliado("https://www.riachuelo.com.br/vestido-123", "Riachuelo"))
        self.assertIn("awinmid=17648&awinaffid=2872277", main.gerar_link_afiliado("https://www.cea.com.br/calca-123", "C&A"))

        msg = main.formatar_mensagem_wpp({
            "loja": "Amazon",
            "nome": "Echo Dot 5ª Geração",
            "antigo": None,
            "novo": "R$ 249,00",
            "porcentagem": 0,
            "link": amz,
            "menor_preco_historico": True,
        })
        self.assertIn("MENOR PREÇO JÁ REGISTRADO", msg)
        self.assertNotIn("De: ~", msg)

        msg_fem = main.formatar_mensagem_wpp({
            "nicho": "feminino",
            "loja": "Amazon",
            "marca_destaque": "Kérastase",
            "categoria_feminino": "Cabelos",
            "nome": "Máscara Capilar Kérastase Nutritive 200ml",
            "antigo": "R$ 320,00",
            "novo": "R$ 219,00",
            "porcentagem": 32,
            "link": amz,
        })
        self.assertIn("Kérastase", msg_fem)
        self.assertIn("LsUIm7im58U7kCw79m6Uyu?s=cl&p=a&iam=2", msg_fem)


if __name__ == "__main__":
    unittest.main()
