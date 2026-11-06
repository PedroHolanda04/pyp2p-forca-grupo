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
test_keepalive.py: PING/PONG, RTT e STALE (keep_alive.py), com relógio falso e sem rede.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402,F401

from fakes import FakeConn, Relogio  # noqa: E402
from keep_alive import KeepAlive  # noqa: E402
from protocol import build  # noqa: E402


class ServidorFalso:
    def __init__(self, *conns):
        self.conns = list(conns)

    def all(self):
        return [c for c in self.conns if not c.closed]


def montar(intervalo=30, limite=3):
    rel = Relogio()
    conn = FakeConn("alice@CIC", "bob@CIC")
    stale = []
    ka = KeepAlive(ServidorFalso(conn), interval=intervalo, miss_limit=limite, on_stale=stale.append, clock=rel)
    return ka, conn, rel, stale


class TestKeepAlive(unittest.TestCase):
    def test_primeiro_ping_um_intervalo_depois(self):
        ka, conn, rel, stale = montar()
        ka.tick()
        self.assertEqual(conn.sent, [])
        rel.andar(30)
        ka.tick()
        self.assertEqual(conn.tipos(), ["PING"])
        self.assertNotIn("src", conn.sent[0])          # mensagem de conexão: sem src/dst
        self.assertIn("timestamp", conn.sent[0])

    def test_tres_pings_sem_pong_marcam_stale(self):
        ka, conn, rel, stale = montar()
        ka.tick()
        for _ in range(3):
            rel.andar(30)
            ka.tick()
        self.assertEqual(conn.tipos(), ["PING", "PING", "PING"])
        self.assertEqual(stale, [])
        rel.andar(30)
        ka.tick()
        self.assertEqual(stale, [conn])

    def test_pong_zera_a_contagem_e_mede_rtt(self):
        ka, conn, rel, stale = montar()
        ka.tick()
        rel.andar(30)
        ka.tick()
        ping = conn.sent[-1]
        rel.andar(0.0425)
        ka.on_pong(conn, {"type": "PONG", "msg_id": ping["msg_id"], "timestamp": ping["timestamp"]})
        self.assertEqual(conn.unanswered_pings, 0)
        self.assertAlmostEqual(conn.rtt_avg, 42.5, places=3)

    def test_rtt_e_media_dos_ultimos_10(self):
        ka, conn, rel, stale = montar(intervalo=1)
        ka.tick()
        for rtt in range(1, 13):   # 12 amostras de 1 a 12 ms
            rel.andar(1)
            ka.tick()
            ping = conn.sent[-1]
            rel.andar(rtt / 1000)
            ka.on_pong(conn, {"type": "PONG", "msg_id": ping["msg_id"]})
        self.assertEqual(len(conn.rtt_samples), 10)
        self.assertAlmostEqual(conn.rtt_avg, sum(range(3, 13)) / 10, places=3)

    def test_pong_repete_msg_id_e_timestamp(self):
        ka, conn, rel, stale = montar()
        ping = build("PING", timestamp=True)
        ka.on_ping(conn, ping)
        pong = conn.sent[-1]
        self.assertEqual(pong["type"], "PONG")
        self.assertEqual(pong["msg_id"], ping["msg_id"])
        self.assertEqual(pong["timestamp"], ping["timestamp"])
        self.assertEqual(pong["ttl"], 1)

    def test_pong_desconhecido_zera_a_contagem_mas_nao_mede_rtt(self):
        ka, conn, rel, stale = montar()
        conn.unanswered_pings = 2
        ka.on_pong(conn, {"type": "PONG", "msg_id": "nao-existe"})
        self.assertEqual(conn.unanswered_pings, 0)   # qualquer PONG prova que o outro lado está vivo
        self.assertEqual(len(conn.rtt_samples), 0)


if __name__ == "__main__":
    unittest.main()
