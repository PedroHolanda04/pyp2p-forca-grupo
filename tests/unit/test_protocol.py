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
test_protocol.py: testes do formato das mensagens (protocol.py) e da trava de
rede dos próprios testes, sem rede.
"""
from __future__ import annotations

import os
import re
import socket
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402

import protocol as p  # noqa: E402


class TestTravaDeRede(unittest.TestCase):
    def test_connect_e_bloqueado(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with self.assertRaises(apoio.RedeProibida):
                s.connect(("127.0.0.1", 9))
        finally:
            s.close()

    def test_bind_e_bloqueado(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with self.assertRaises(apoio.RedeProibida):
                s.bind(("127.0.0.1", 0))
        finally:
            s.close()

    def test_dns_e_bloqueado(self):
        with self.assertRaises(apoio.RedeProibida):
            socket.getaddrinfo("pyp2p.mfcaetano.cc", 8080)


class TestEnvelope(unittest.TestCase):
    def test_build_tem_envelope_completo(self):
        m = p.build("GAME_LIST", src="bob@CIC", dst="alice@CIC")
        self.assertEqual(m["type"], "GAME_LIST")
        self.assertEqual(m["ttl"], 1)
        self.assertEqual(m["src"], "bob@CIC")
        self.assertEqual(m["dst"], "alice@CIC")
        self.assertRegex(m["msg_id"], r"^[0-9a-f-]{36}$")
        self.assertRegex(m["timestamp"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")

    def test_resposta_repete_msg_id(self):
        m = p.build("LEAVE_OK", src="a@X", dst="b@X", msg_id="abc")
        self.assertEqual(m["msg_id"], "abc")

    def test_hello_sem_src_dst_e_com_nossas_features(self):
        m = p.hello("HELLO", "alice@CIC")
        self.assertNotIn("src", m)
        self.assertNotIn("dst", m)
        self.assertNotIn("timestamp", m)
        self.assertEqual(m["version"], "1.0")
        self.assertIn("hangman", m["features"])
        self.assertEqual(m["ttl"], 1)

    def test_campo_from_do_chat(self):
        m = p.build("CHAT", src="a@X", dst="b@X", game_id="a@X/00000000", text="oi", **{"from": "c@X"})
        self.assertEqual(m["from"], "c@X")

    def test_envelope_do_que_mandamos_passa_na_conferencia(self):
        for m in (p.hello("HELLO", "a@X"), p.hello("HELLO_OK", "a@X", msg_id="m1"), p.build("PING"),
                  p.build("GUESS", src="a@X", dst="b@X", game_id="b@X/1", letter="a")):
            self.assertIsNone(p.check_envelope(m), m["type"])

    def test_hello_sem_msg_id_e_tolerado_mas_o_resto_nao(self):
        # [DECISÃO 1] o pyp2p-chat do professor manda o handshake sem msg_id
        hello = p.hello("HELLO", "a@X")
        del hello["msg_id"]
        self.assertIsNone(p.check_envelope(hello))
        jogo = p.build("GAME_LIST", src="a@X", dst="b@X")
        del jogo["msg_id"]
        self.assertIn("msg_id", p.check_envelope(jogo))

    def test_ttl_diferente_de_1(self):
        self.assertTrue(p.ttl_invalido({"ttl": 2}))
        self.assertTrue(p.ttl_invalido({"ttl": True}))
        self.assertFalse(p.ttl_invalido({"ttl": 1}))
        self.assertFalse(p.ttl_invalido({}))   # ausente não é "outro valor": vira bad_request no envelope


class TestEnquadramento(unittest.TestCase):
    def test_ida_e_volta(self):
        m = p.build("PING", timestamp=True)
        linha = p.encode_line(m)
        self.assertTrue(linha.endswith(b"\n"))
        self.assertEqual(linha.count(b"\n"), 1)
        self.assertEqual(p.decode_line(linha), m)

    def test_utf8(self):
        m = p.build("CHAT", src="a@X", dst="b@X", game_id="g", text="ação ✓")
        self.assertEqual(p.decode_line(p.encode_line(m))["text"], "ação ✓")

    def test_limite_de_32kib(self):
        m = p.build("CHAT", src="a@X", dst="b@X", game_id="g", text="x" * 40000)
        with self.assertRaises(ValueError):
            p.encode_line(m)

    def test_json_invalido_vira_bad_json(self):
        with self.assertRaises(p.ProtocolError) as ctx:
            p.decode_line(b"{isso nao e json}\n")
        self.assertEqual(ctx.exception.code, "bad_json")

    def test_json_que_nao_e_objeto_vira_bad_json(self):
        with self.assertRaises(p.ProtocolError) as ctx:
            p.decode_line(b"[1, 2, 3]\n")
        self.assertEqual(ctx.exception.code, "bad_json")

    def test_binario_vira_bad_json(self):
        # um cliente do Minecraft que conecte na nossa porta manda bytes binários
        with self.assertRaises(p.ProtocolError):
            p.decode_line(b"\x10\x00\xff\xfe\n")


class TestCampos(unittest.TestCase):
    def test_campo_obrigatorio_ausente(self):
        erro = p.check_fields({"type": "JOIN", "msg_id": "x", "ttl": 1})
        self.assertIn("game_id", erro)

    def test_bool_nao_vale_como_int(self):
        msg = {"type": "STATE", "game_id": "g", "seq": True, "masked": "_", "wrong_letters": [],
               "lives": 6, "turn": "a@X", "players": []}
        self.assertIn("seq", p.check_fields(msg))

    def test_state_completo_passa(self):
        msg = {"type": "STATE", "game_id": "g", "seq": 1, "masked": "____", "wrong_letters": [],
               "lives": 6, "turn": "a@X", "players": ["a@X"], "last_guess": None}
        self.assertIsNone(p.check_fields(msg))

    def test_opcional_com_tipo_errado(self):
        self.assertIsNotNone(p.check_fields({"type": "JOIN_OK", "game_id": "g", "players": [], "rejoin": "sim"}))

    def test_campos_extras_sao_ignorados(self):
        self.assertIsNone(p.check_fields({"type": "JOIN", "game_id": "g", "campo_novo": 123}))

    def test_peer_id(self):
        self.assertTrue(p.is_peer_id("alice@CIC"))
        self.assertFalse(p.is_peer_id("alice"))
        self.assertFalse(p.is_peer_id("a@b@c"))
        self.assertFalse(p.is_peer_id(""))
        self.assertFalse(p.is_peer_id(None))


class TestTextoDeOutroPeer(unittest.TestCase):
    def test_tira_sequencias_ansi(self):
        sujo = "oi \x1b[31mvermelho\x1b[0m \x1b[2J"
        self.assertEqual(p.clean_text(sujo), "oi vermelho")

    def test_tira_controle_e_junta_espacos(self):
        self.assertEqual(p.clean_text("a\tb\nc\x07d"), "a b c d")

    def test_corta_no_limite(self):
        self.assertEqual(len(p.clean_text("x" * 500, p.CHAT_MAX_LEN)), 300)

    def test_sem_escape_sobrando(self):
        self.assertIsNone(re.search("\x1b", p.clean_text("\x1b]0;titulo\x07texto")))


if __name__ == "__main__":
    unittest.main()
