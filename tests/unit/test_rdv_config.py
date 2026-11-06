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
test_rdv_config.py: partes do cliente do Rendezvous que não precisam de rede
(leitura da mensagem de bloqueio e limitador local) e a configuração (main.py).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402,F401

import main  # noqa: E402
from fakes import Relogio  # noqa: E402
from rendezvous_connection import RdvError, RendezvousClient, first_line, parse_block_seconds  # noqa: E402


class TestRendezvousSemRede(unittest.TestCase):
    def test_le_segundos_do_bloqueio(self):
        texto = ("Connection from 203.0.113.42:40046 has been blocked due to excessive login attempts "
                 "(limit: 50). The block will be lifted in 59 seconds.")
        self.assertEqual(parse_block_seconds(texto), 59)
        self.assertIsNone(parse_block_seconds("bad_port"))

    def test_primeira_linha(self):
        self.assertEqual(first_line(b'{"status":"OK"}\n'), b'{"status":"OK"}')
        self.assertEqual(first_line(b""), b"")

    def test_limitador_local_para_antes_do_servidor(self):
        rel = Relogio()
        cliente = RendezvousClient("x", 1, max_per_minute=3, clock=rel)
        for _ in range(3):
            cliente._checar_cota(False)
            cliente._enviadas.append(rel())
        with self.assertRaises(RdvError):
            cliente._checar_cota(False)
        cliente._checar_cota(True)   # UNREGISTER passa mesmo assim
        rel.andar(61)
        cliente._checar_cota(False)  # a janela de 1 minuto andou

    def test_bloqueio_do_servidor_e_respeitado(self):
        rel = Relogio()
        cliente = RendezvousClient("x", 1, clock=rel)
        cliente.blocked_until = rel() + 30
        with self.assertRaises(RdvError):
            cliente._checar_cota(False)


class TestConfiguracao(unittest.TestCase):
    def arquivo(self, conteudo: dict) -> str:
        pasta = tempfile.mkdtemp()
        caminho = os.path.join(pasta, "config.json")
        with open(caminho, "w", encoding="utf-8") as fh:
            json.dump(conteudo, fh)
        return caminho

    def test_padroes_da_spec(self):
        cfg = main.build_config(main.parse_args(["--config", self.arquivo({})]))
        self.assertEqual(cfg["rdv_port"], 8080)
        self.assertEqual(cfg["ping_interval"], 30)
        self.assertEqual(cfg["lives"], 6)

    def test_linha_de_comando_vence_o_arquivo(self):
        caminho = self.arquivo({"name": "alice", "listen_port": 8081})
        cfg = main.build_config(main.parse_args(["--config", caminho, "--name", "bob", "--listen-port", "8082"]))
        self.assertEqual(cfg["name"], "bob")
        self.assertEqual(cfg["listen_port"], 8082)

    def test_flags_booleanas(self):
        cfg = main.build_config(main.parse_args(["--config", self.arquivo({}), "--no-lan", "--no-color"]))
        self.assertFalse(cfg["lan_discovery"])
        self.assertFalse(cfg["color"])

    def test_toda_chave_tem_flag(self):
        # spec: "Todos podem ser sobrescritos por linha de comando"
        com_flag = {chave for chave, _t, _a in main.OPCOES} | {"lan_discovery", "color"}
        self.assertEqual(com_flag, set(main.DEFAULTS))

    def test_valores_invalidos(self):
        for args in (["--rdv-port", "0"], ["--register-ttl", "90000"], ["--name", "a@b"], ["--lives", "0"]):
            with self.assertRaises(main.ConfigError):
                main.build_config(main.parse_args(["--config", self.arquivo({})] + args))

    def test_config_json_do_projeto_e_valido(self):
        cfg = main.build_config(main.parse_args(["--config", os.path.join(apoio.RAIZ, "config.json")]))
        self.assertEqual(cfg["rdv_host"], "pyp2p.mfcaetano.cc")


if __name__ == "__main__":
    unittest.main()
