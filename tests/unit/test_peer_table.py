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
test_peer_table.py: reconciliação com o Rendezvous, backoff e estados (peer_table.py), sem rede.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402,F401

from fakes import Relogio  # noqa: E402
from peer_table import CONNECTED, DISCOVERED, GONE, STALE, PeerTable  # noqa: E402


def item(nome, ip="1.1.1.1", porta=8081, ns="CIC", ttl=7200, expira=7000):
    return {"name": nome, "namespace": ns, "ip": ip, "port": porta, "ttl": ttl, "expires_in": expira}


def tabela(relogio=None, **kw):
    opcoes = dict(base_backoff=2, max_backoff=60, max_attempts=5, dial_stagger=0.0)
    opcoes.update(kw)
    return PeerTable("alice", "CIC", clock=relogio or Relogio(), **opcoes)


class TestReconciliacao(unittest.TestCase):
    def test_filtra_o_proprio_peer_pelo_nome_e_namespace(self):
        t = tabela()
        r = t.reconcile([item("alice"), item("bob")])
        self.assertEqual(r.new, ["bob@CIC"])
        self.assertIsNotNone(r.self_record)
        self.assertIsNone(t.get("alice@CIC"))

    def test_mesmo_ip_nao_e_filtrado(self):
        # atrás de NAT vários peers têm o mesmo IP; o filtro é pelo nome
        t = tabela()
        r = t.reconcile([item("alice", ip="9.9.9.9"), item("bob", ip="9.9.9.9", porta=8082)])
        self.assertEqual(r.new, ["bob@CIC"])

    def test_ignora_outro_namespace(self):
        t = tabela()
        r = t.reconcile([item("bob", ns="OUTRO")])
        self.assertEqual(r.new, [])

    def test_registro_duplicado_fica_o_mais_novo(self):
        t = tabela()
        velho = item("bob", ip="1.1.1.1", ttl=7200, expira=100)    # idade 7100 s
        novo = item("bob", ip="2.2.2.2", ttl=7200, expira=7190)    # idade 10 s
        r = t.reconcile([velho, novo])
        self.assertEqual(r.duplicates, ["bob@CIC"])
        self.assertEqual(t.get("bob@CIC").ip, "2.2.2.2")

    def test_duplicado_com_ttls_diferentes_usa_a_idade(self):
        t = tabela()
        a = item("bob", ip="1.1.1.1", ttl=100, expira=90)      # idade 10 s
        b = item("bob", ip="2.2.2.2", ttl=7200, expira=7000)   # idade 200 s (expira depois, mas é mais velho)
        t.reconcile([a, b])
        self.assertEqual(t.get("bob@CIC").ip, "1.1.1.1")

    def test_peer_que_sumiu_vira_ausente(self):
        t = tabela()
        t.reconcile([item("bob")])
        r = t.reconcile([])
        self.assertEqual(r.absent, ["bob@CIC"])

    def test_entrada_malformada_e_ignorada(self):
        t = tabela()
        r = t.reconcile([{"name": "bob"}, {"name": 1, "namespace": "CIC", "ip": "x", "port": 1},
                         item("carol")])
        self.assertEqual(r.new, ["carol@CIC"])


class TestBackoff(unittest.TestCase):
    def test_exponencial_com_teto(self):
        # base_backoff × 2^n, n = tentativas que já falharam (spec: Gerenciamento de Conexões)
        t = tabela()
        self.assertEqual([t.backoff(n) for n in range(0, 7)], [2, 4, 8, 16, 32, 60, 60])

    def test_esperas_depois_de_uma_queda(self):
        rel = Relogio()
        t = tabela(rel, max_attempts=5)
        t.reconcile([item("bob")])
        t.mark_connected("bob@CIC", "outbound")
        t.mark_disconnected("bob@CIC", "socket fechado")
        esperas = []
        for _ in range(5):
            rec = t.get("bob@CIC")
            esperas.append(rec.next_attempt_at - rel())
            rel.andar(esperas[-1])
            t.mark_dial_failed("bob@CIC", "timeout")
        self.assertEqual(esperas, [2, 4, 8, 16, 32])
        self.assertEqual(t.get("bob@CIC").state, GONE)

    def test_falhas_agendam_e_depois_desistem(self):
        rel = Relogio()
        t = tabela(rel, max_attempts=3)
        t.reconcile([item("bob")])
        self.assertEqual([r.peer_id for r in t.due_for_dial()], ["bob@CIC"])
        t.mark_dial_failed("bob@CIC", "timeout")
        self.assertEqual(t.due_for_dial(), [])
        rel.andar(4)
        self.assertEqual(len(t.due_for_dial()), 1)
        t.mark_dial_failed("bob@CIC", "timeout")
        t.mark_dial_failed("bob@CIC", "timeout")
        self.assertEqual(t.get("bob@CIC").state, GONE)

    def test_peer_de_id_maior_espera_o_stagger(self):
        rel = Relogio()
        t = PeerTable("zeca", "CIC", base_backoff=2, max_backoff=60, max_attempts=5, dial_stagger=1.5, clock=rel)
        t.reconcile([item("bob")])     # "zeca" > "bob": zeca espera
        self.assertEqual(t.due_for_dial(), [])
        rel.andar(1.5)
        self.assertEqual(len(t.due_for_dial()), 1)


class TestFantasmas(unittest.TestCase):
    def test_gone_so_volta_se_renovar_o_registro(self):
        rel = Relogio()
        t = tabela(rel, max_attempts=1)
        t.reconcile([item("bob", expira=7000)])
        t.mark_dial_failed("bob@CIC", "timeout")
        self.assertEqual(t.get("bob@CIC").state, GONE)
        rel.andar(20)
        # o mesmo registro, 20 s mais velho: continua GONE (é o peer fantasma)
        t.reconcile([item("bob", expira=6980)])
        self.assertEqual(t.get("bob@CIC").state, GONE)
        # ele fez REGISTER de novo (expires_in subiu): tenta outra vez
        r = t.reconcile([item("bob", expira=7200)])
        self.assertEqual(r.revived, ["bob@CIC"])
        self.assertEqual(t.get("bob@CIC").state, DISCOVERED)

    def test_gone_volta_se_mudar_de_endereco(self):
        t = tabela(max_attempts=1)
        t.reconcile([item("bob", ip="1.1.1.1")])
        t.mark_dial_failed("bob@CIC", "timeout")
        r = t.reconcile([item("bob", ip="3.3.3.3")])
        self.assertEqual(r.revived, ["bob@CIC"])


class TestEstados(unittest.TestCase):
    def test_conectar_e_cair(self):
        t = tabela()
        t.reconcile([item("bob")])
        t.mark_connected("bob@CIC", "outbound")
        self.assertEqual(t.get("bob@CIC").state, CONNECTED)
        t.mark_disconnected("bob@CIC", "socket fechado")
        self.assertEqual(t.get("bob@CIC").state, STALE)

    def test_discagem_em_andamento_nao_prende_em_connecting(self):
        rel = Relogio()
        t = tabela(rel)
        t.reconcile([item("bob")])
        t.mark_connecting("bob@CIC")
        t.retry_soon("bob@CIC", 1.0)
        self.assertEqual(t.get("bob@CIC").state, DISCOVERED)
        self.assertEqual(t.get("bob@CIC").attempts, 0)
        rel.andar(1.0)
        self.assertEqual(len(t.due_for_dial()), 1)

    def test_bye_shutdown_vira_gone(self):
        t = tabela()
        t.reconcile([item("bob")])
        t.mark_connected("bob@CIC", "inbound")
        t.mark_disconnected("bob@CIC", "BYE", graceful=True)
        self.assertEqual(t.get("bob@CIC").state, GONE)

    def test_conexao_de_entrada_vale_mesmo_com_discagem_falhando(self):
        # peer atrás de NAT: nós não conseguimos discar, mas ele conecta em nós
        t = tabela(max_attempts=2)
        t.reconcile([item("bob")])
        t.mark_dial_failed("bob@CIC", "timeout")
        t.mark_connected("bob@CIC", "inbound")
        t.mark_dial_failed("bob@CIC", "timeout")   # uma discagem atrasada não derruba o estado
        self.assertEqual(t.get("bob@CIC").state, CONNECTED)


if __name__ == "__main__":
    unittest.main()
