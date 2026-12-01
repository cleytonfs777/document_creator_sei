import unittest

from kb.busca import (
    escolher_acompanhamento,
    encurtar_trecho,
    nucleo_pedido,
    preparar_consulta,
    selecionar,
    termos_or,
)


class TestConsultaCurta(unittest.TestCase):
    def test_nucleo_ignora_timbre(self):
        trecho = (
            "GOVERNO DO ESTADO DE MINAS GERAIS\n"
            "Corpo de Bombeiros Militar\n"
            "Em atenção ao ofício, solicito acesso ao SIGP para consulta de férias.\n"
        )
        nucleo = nucleo_pedido(trecho)
        self.assertNotIn("GOVERNO", nucleo)
        self.assertIn("SIGP", nucleo)

    def test_termos_priorizam_o_assunto_e_usam_or(self):
        fts = termos_or("Escala BM", extra="Em atenção solicito acesso ao SIGP para consulta de férias do militar")
        self.assertTrue(fts.startswith("Escala or "))
        self.assertIn(" or ", fts)
        self.assertNotIn("atenção", fts.casefold())
        self.assertLessEqual(len(fts.split(" or ")), 12)

    def test_preparar_consulta_corta_o_texto_do_embedding(self):
        semantica, fts = preparar_consulta(
            ["Ofício 12", "implantação do SIGP"],
            "GOVERNO DO ESTADO\n" + ("texto genérico do processo " * 80),
        )
        self.assertLessEqual(len(semantica), 700)
        self.assertIn("SIGP", semantica)
        self.assertIn(" or ", fts)

    def test_encurtar_fica_perto_do_termo(self):
        texto = ("aaaa " * 200) + "reunião sobre o SIGP " + ("bbbb " * 200)
        recorte = encurtar_trecho(texto, ["SIGP"], limite=80)
        self.assertIn("SIGP", recorte)
        self.assertLess(len(recorte), 120)


class TestSelecao(unittest.TestCase):
    def test_reserva_norma_e_comentario_mesmo_com_muitos_cartoes(self):
        hibridos = [
            {
                "titulo": f"Card {i}",
                "texto": f"descrição longa do card {i}",
                "fonte": "trello_card",
                "fonte_id": f"c{i}",
                "score": 0.9 - i / 100,
            }
            for i in range(10)
        ]
        normativos = [
            {
                "titulo": "Resolução 1157, Art. 3",
                "texto": "artigo sobre sistemas",
                "fonte": "lei",
                "fonte_id": "lei-1",
                "score": 0.01,
            }
        ]
        comentarios = [
            {
                "titulo": "Escala BM",
                "texto": "## Comentários\n- reunião de alinhamento da escala",
                "fonte": "trello_card",
                "fonte_id": "escala",
                "score": 0.2,
            }
        ]
        lote = selecionar(hibridos, normativos, comentarios, k=4)
        fontes = {item["fonte"] for item in lote}
        titulos = {item["titulo"] for item in lote}
        self.assertIn("lei", fontes)
        self.assertIn("Escala BM", titulos)
        self.assertLessEqual(len(lote), 4)

    def test_comentario_vem_antes_de_outro_trecho_do_mesmo_cartao(self):
        rows = [
            {
                "titulo": "Escala BM",
                "texto": "descrição do sistema de escala",
                "fonte": "trello_card",
                "fonte_id": "escala",
                "score": 0.9,
            },
            {
                "titulo": "Escala BM",
                "texto": "## Comentários\n- reunião com a ajudância",
                "fonte": "trello_card",
                "fonte_id": "escala",
                "score": 0.1,
            },
        ]
        escolhidos = escolher_acompanhamento(rows, n=1)
        self.assertEqual(len(escolhidos), 1)
        self.assertIn("reunião", escolhidos[0]["texto"])


if __name__ == "__main__":
    unittest.main()
