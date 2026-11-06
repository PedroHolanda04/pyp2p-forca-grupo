# =============================================================================
# PyP2P-Forca - Jogo da Forca P2P
# Redes de Computadores - UnB - 2026/2 - Prof. Marcos F. Caetano
# >>> EQUIPE (preenchido por scripts/preencher_equipe.py a partir de equipe.json)
# Grupo: <NUMERO_DO_GRUPO>
# Integrantes:
#   <NOME_COMPLETO_1> - matrícula <MATRICULA_1>
#   <NOME_COMPLETO_2> - matrícula <MATRICULA_2>
#   <NOME_COMPLETO_3> - matrícula <MATRICULA_3>
# <<< EQUIPE
# =============================================================================
"""
test_router.py: regras de processamento do envelope (message_router.py), sem rede.
Confere cada linha de "Regras de processamento" da spec.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402,F401

from fakes import FakeConn  # noqa: E402
from message_router import MessageRouter  # noqa: E402
from protocol import build  # noqa: E402


class Gravador:
    """Finge ser host/player/keepalive/app e anota o que recebeu."""

    def __init__(self) -> None:
        self.chamadas: list[tuple[str, str]] = []

    def __getattr__(self, nome):
        if nome.startswith("on_"):
            def anotar(conn, msg):
                self.chamadas.append((nome, msg.get("type")))
            return anotar
        raise AttributeError(nome)


def montar(features=("hangman", "chat")):
    router = MessageRouter("alice@CIC")
    g = Gravador()
    router.keepalive = router.host = router.player = router.app = g
    conn = FakeConn("alice@CIC", "bob@CIC", features=features)
    return router, g, conn


class TestRegrasDoEnvelope(unittest.TestCase):
    def test_tipo_desconhecido_gera_unknown_type_e_mantem_conexao(self):
        router, g, conn = montar()
        router.handle(conn, build("DANCAR", src="bob@CIC", dst="alice@CIC"))
        erro = conn.ultimos("ERROR")[0]
        self.assertEqual(erro["code"], "unknown_type")
        self.assertFalse(conn.closed)

    def test_dst_errado_gera_not_for_me(self):
        router, g, conn = montar()
        router.handle(conn, build("GAME_LIST", src="bob@CIC", dst="carol@CIC"))
        self.assertEqual(conn.ultimos("ERROR")[0]["code"], "not_for_me")
        self.assertEqual(g.chamadas, [])

    def test_ttl_diferente_de_1_e_descartado_sem_resposta(self):
        router, g, conn = montar()
        msg = build("GAME_LIST", src="bob@CIC", dst="alice@CIC")
        msg["ttl"] = 2
        router.handle(conn, msg)
        self.assertEqual(conn.sent, [])
        self.assertEqual(g.chamadas, [])

    def test_campo_faltando_gera_bad_request(self):
        router, g, conn = montar()
        router.handle(conn, build("JOIN", src="bob@CIC", dst="alice@CIC"))   # sem game_id
        erro = conn.ultimos("ERROR")[0]
        self.assertEqual(erro["code"], "bad_request")
        self.assertIn("game_id", erro["message"])

    def test_error_nunca_gera_contra_resposta(self):
        router, g, conn = montar()
        router.handle(conn, build("ERROR", src="bob@CIC", dst="alice@CIC", code="invalid_state", message="x"))
        self.assertEqual(conn.sent, [])

    def test_src_diferente_da_conexao_e_recusado(self):
        router, g, conn = montar()
        router.handle(conn, build("GUESS", src="carol@CIC", dst="alice@CIC", game_id="g", letter="a"))
        self.assertEqual(conn.ultimos("ERROR")[0]["code"], "bad_request")
        self.assertEqual(g.chamadas, [])

    def test_ref_msg_id_aponta_a_mensagem_que_causou_o_erro(self):
        router, g, conn = montar()
        msg = build("DANCAR", src="bob@CIC", dst="alice@CIC")
        router.handle(conn, msg)
        self.assertEqual(conn.ultimos("ERROR")[0]["ref_msg_id"], msg["msg_id"])

    def test_sem_hangman_nao_entra_no_lobby(self):
        router, g, conn = montar(features=())
        router.handle(conn, build("GAME_LIST", src="bob@CIC", dst="alice@CIC"))
        self.assertEqual(conn.ultimos("ERROR")[0]["code"], "invalid_state")
        self.assertEqual(g.chamadas, [])

    def test_despacho_por_tipo(self):
        router, g, conn = montar()
        router.handle(conn, build("PING"))
        router.handle(conn, build("GAME_LIST", src="bob@CIC", dst="alice@CIC"))
        router.handle(conn, build("BYE", src="bob@CIC", dst="alice@CIC", reason="shutdown"))
        self.assertEqual(g.chamadas, [("on_ping", "PING"), ("on_game_list", "GAME_LIST"), ("on_bye", "BYE")])

    def test_resposta_atrasada_nao_vira_error(self):
        router, g, conn = montar()
        router.handle(conn, build("LEAVE_OK", src="bob@CIC", dst="alice@CIC", game_id="g"))
        self.assertEqual(conn.sent, [])

    def test_campo_obrigatorio_do_envelope_ausente_gera_bad_request(self):
        # spec, Envelope comum: msg_id e ttl em toda mensagem; src e dst fora de
        # HELLO/HELLO_OK/PING/PONG; timestamp no PING/PONG
        casos = [
            ("GAME_LIST", "ttl"), ("GAME_LIST", "msg_id"), ("JOIN", "src"), ("JOIN", "dst"),
            ("PING", "timestamp"), ("PING", "msg_id"),
        ]
        for tipo, campo in casos:
            with self.subTest(tipo=tipo, campo=campo):
                router, g, conn = montar()
                if tipo == "PING":
                    msg = build("PING")
                else:
                    msg = build(tipo, src="bob@CIC", dst="alice@CIC", game_id="g")
                del msg[campo]
                router.handle(conn, msg)
                self.assertEqual(g.chamadas, [])
                erro = conn.ultimos("ERROR")[0]
                self.assertEqual(erro["code"], "bad_request")
                self.assertIn(campo, erro["message"])

    def test_ttl_diferente_de_1_e_descartado_sem_resposta(self):
        router, g, conn = montar()
        msg = build("GAME_LIST", src="bob@CIC", dst="alice@CIC")
        msg["ttl"] = 2
        router.handle(conn, msg)
        self.assertEqual((g.chamadas, conn.sent), ([], []))

    def test_error_incompleto_nao_gera_outro_error(self):
        router, g, conn = montar()
        router.handle(conn, {"type": "ERROR", "code": "bad_request"})
        self.assertEqual(conn.sent, [])

    def test_unknown_type_em_resposta_a_chat_desliga_o_chat(self):
        router, g, conn = montar()
        chat = build("CHAT", src="alice@CIC", dst="bob@CIC", game_id="g", text="oi")
        conn.send(chat)
        router.handle(conn, build("ERROR", src="bob@CIC", dst="alice@CIC", code="unknown_type",
                                  ref_msg_id=chat["msg_id"], message="?"))
        self.assertTrue(conn.chat_disabled)


class TestRequisicaoResposta(unittest.IsolatedAsyncioTestCase):
    async def test_resposta_com_mesmo_msg_id_acorda_quem_espera(self):
        router, g, conn = montar()
        pedido = build("GAME_LIST", src="alice@CIC", dst="bob@CIC")

        async def responder():
            await asyncio.sleep(0)
            router.handle(conn, build("GAME_LIST_OK", src="bob@CIC", dst="alice@CIC",
                                      msg_id=pedido["msg_id"], games=[]))

        asyncio.ensure_future(responder())
        resposta = await router.request(conn, pedido, {"GAME_LIST_OK"}, 1.0)
        self.assertEqual(resposta["type"], "GAME_LIST_OK")

    async def test_timeout_devolve_none(self):
        router, g, conn = montar()
        resposta = await router.request(conn, build("GAME_LIST", src="alice@CIC", dst="bob@CIC"),
                                        {"GAME_LIST_OK"}, 0.05)
        self.assertIsNone(resposta)

    async def test_conexao_caindo_libera_quem_espera(self):
        router, g, conn = montar()
        pedido = build("JOIN", src="alice@CIC", dst="bob@CIC", game_id="g")
        tarefa = asyncio.ensure_future(router.request(conn, pedido, {"JOIN_OK", "JOIN_ERR"}, 5.0))
        await asyncio.sleep(0)
        router.connection_closed(conn)
        self.assertIsNone(await tarefa)

    async def test_error_com_ref_msg_id_volta_para_quem_espera(self):
        router, g, conn = montar()
        pedido = build("JOIN", src="alice@CIC", dst="bob@CIC", game_id="g")

        async def responder():
            await asyncio.sleep(0)
            router.handle(conn, build("ERROR", src="bob@CIC", dst="alice@CIC", code="invalid_state",
                                      ref_msg_id=pedido["msg_id"], message="não"))

        asyncio.ensure_future(responder())
        resposta = await router.request(conn, pedido, {"JOIN_OK"}, 1.0)
        self.assertEqual(resposta["type"], "ERROR")


if __name__ == "__main__":
    unittest.main()
