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
test_tiebreak.py: desempate de conexões duplicadas (PeerServer.register), com
conexões falsas e sem rede. O PeerServer é o de verdade; só não chamamos start().
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402,F401

from fakes import FakeConn  # noqa: E402
from peer_connection import PeerServer  # noqa: E402


def servidor(my_id, prova_responde=True):
    s = PeerServer(my_id, listen_host="0.0.0.0", listen_port=0)
    s.subiu, s.caiu = [], []
    s.on_peer_up = lambda pid, conn: s.subiu.append((pid, conn))
    s.on_peer_down = lambda pid, conn, motivo: s.caiu.append((pid, conn, motivo))

    async def prova(conn, timeout):
        return prova_responde

    async def pedido(conn, msg, tipos, timeout):
        conn.send(msg)
        return None

    s.probe = prova
    s.request = pedido
    return s


def conexao(s, peer_id, abridor):
    c = FakeConn(s.my_id, peer_id, direction="outbound" if abridor == s.my_id else "inbound", opened_by=abridor)
    c.on_closed = s._conexao_fechou
    return c


class TestDesempate(unittest.IsolatedAsyncioTestCase):
    async def test_fica_a_aberta_pelo_menor_peer_id_quando_eu_sou_o_menor(self):
        s = servidor("alice@CIC")
        entrada = conexao(s, "bob@CIC", "bob@CIC")        # bob abriu
        saida = conexao(s, "bob@CIC", "alice@CIC")        # eu (alice, menor) abri
        s.register(entrada)
        s.register(saida)
        await asyncio.sleep(0.01)
        self.assertIs(s.get("bob@CIC"), saida)
        self.assertEqual(entrada.ultimos("BYE")[0]["reason"], "duplicate")
        self.assertTrue(entrada.closed)
        self.assertEqual(s.caiu, [])      # fechar a duplicada não derruba o peer

    async def test_fica_a_dele_quando_ele_e_o_menor(self):
        s = servidor("zeca@CIC")
        saida = conexao(s, "bob@CIC", "zeca@CIC")
        entrada = conexao(s, "bob@CIC", "bob@CIC")        # bob é menor
        s.register(saida)
        s.register(entrada)
        await asyncio.sleep(0.01)
        self.assertIs(s.get("bob@CIC"), entrada)
        self.assertTrue(saida.closed)
        self.assertEqual(s.caiu, [])

    async def test_mantem_a_antiga_se_ela_responder_a_prova(self):
        s = servidor("alice@CIC", prova_responde=True)
        antiga = conexao(s, "bob@CIC", "alice@CIC")       # aberta por mim (menor): é a que fica
        nova = conexao(s, "bob@CIC", "bob@CIC")
        s.register(antiga)
        s.register(nova)
        await asyncio.sleep(0.01)
        self.assertIs(s.get("bob@CIC"), antiga)
        self.assertTrue(nova.closed)
        self.assertEqual(nova.ultimos("BYE")[0]["reason"], "duplicate")

    async def test_troca_pela_nova_se_a_antiga_estiver_meio_aberta(self):
        s = servidor("alice@CIC", prova_responde=False)
        antiga = conexao(s, "bob@CIC", "alice@CIC")
        nova = conexao(s, "bob@CIC", "bob@CIC")
        s.register(antiga)
        s.register(nova)
        await asyncio.sleep(0.01)
        self.assertIs(s.get("bob@CIC"), nova)
        self.assertTrue(antiga.closed)
        self.assertEqual(s.caiu, [])

    async def test_mesmo_lado_reabrindo_substitui(self):
        s = servidor("alice@CIC")
        velha = conexao(s, "bob@CIC", "bob@CIC")
        nova = conexao(s, "bob@CIC", "bob@CIC")
        s.register(velha)
        s.register(nova)
        self.assertIs(s.get("bob@CIC"), nova)
        self.assertTrue(velha.closed)
        self.assertEqual(s.caiu, [])

    async def test_queda_da_unica_conexao_avisa(self):
        s = servidor("alice@CIC")
        c = conexao(s, "bob@CIC", "bob@CIC")
        s.register(c)
        c.close("socket fechado pelo outro lado", flush=False)
        self.assertEqual(len(s.caiu), 1)
        self.assertIsNone(s.get("bob@CIC"))


if __name__ == "__main__":
    unittest.main()
