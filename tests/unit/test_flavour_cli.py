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
test_flavour_cli.py: o flavour Minecraft/Hamachi (nat.py, lan_discovery.py,
visual.py, escolha de endereços) e a CLI, sem rede.
"""
from __future__ import annotations

import asyncio
import errno
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402,F401

import nat  # noqa: E402
import visual  # noqa: E402
from cli import AJUDA, CLI, parse_command  # noqa: E402
from lan_discovery import LanDiscovery, build_announcement, parse_announcement, peer_id_from_motd  # noqa: E402
from peer_table import PeerRecord  # noqa: E402
from test_cenarios_memoria import novo_app  # noqa: E402


class TestNat(unittest.TestCase):
    def test_atras_de_nat(self):
        v = nat.classify("192.168.0.10", "200.1.2.3", 8081)
        self.assertEqual(v.kind, "nat")
        self.assertIn("8081", v.detail)

    def test_cgnat_local_tambem_e_nat(self):
        self.assertEqual(nat.classify("100.70.1.2", "200.1.2.3", 8081).kind, "nat")

    def test_ip_publico_direto(self):
        self.assertEqual(nat.classify("200.1.2.3", "200.1.2.3", 8081).kind, "publico")

    def test_rendezvous_local(self):
        self.assertEqual(nat.classify("127.0.0.1", "127.0.0.1", 8081).kind, "rdv_local")

    def test_rendezvous_na_lan(self):
        self.assertEqual(nat.classify("192.168.0.10", "192.168.0.10", 8081).kind, "rdv_lan")

    def test_overlays(self):
        self.assertEqual(nat.classify("25.1.2.3", "25.1.2.3", 8081).kind, "overlay")
        self.assertEqual(nat.overlay_name("25.1.2.3"), "Hamachi")
        self.assertEqual(nat.overlay_name("26.6.176.220"), "Radmin VPN")
        self.assertIn("Tailscale", nat.overlay_name("100.101.102.103"))
        self.assertIsNone(nat.overlay_name("8.8.8.8"))

    def test_erros_de_discagem(self):
        self.assertEqual(nat.classify_dial_error(ConnectionRefusedError())[0], "refused")
        self.assertEqual(nat.classify_dial_error(asyncio.TimeoutError())[0], "timeout")
        self.assertEqual(nat.classify_dial_error(OSError(errno.EHOSTUNREACH, "x"))[0], "unreachable")
        self.assertEqual(nat.classify_dial_error("handshake falhou")[0], "handshake")

    def test_reconhece_wsl2_wsl1_e_linux_instalado(self):
        self.assertEqual(nat.wsl_version("5.15.167.4-microsoft-standard-WSL2\n"), "WSL2")
        self.assertEqual(nat.wsl_version("4.19.128-microsoft-standard"), "WSL2")   # WSL2 antigo
        self.assertEqual(nat.wsl_version("4.4.0-19041-Microsoft"), "WSL1")
        self.assertIsNone(nat.wsl_version("6.8.0-48-generic"))

    def test_nota_do_wsl_so_aparece_no_wsl(self):
        self.assertIn("NAT a mais", nat.wsl_note("WSL2"))
        self.assertIn("prefira o WSL2", nat.wsl_note("WSL1"))
        self.assertIsNone(nat.wsl_note(None))


class TestNatNoApp(unittest.IsolatedAsyncioTestCase):
    async def test_painel_nat_mostra_o_aviso_do_wsl(self):
        app = novo_app("alice")
        app.wsl = "WSL2"
        self.assertTrue(any(linha.startswith("WSL2:") for linha in app.nat_lines()))
        app.wsl = None
        self.assertFalse(any("WSL" in linha for linha in app.nat_lines()))


class TestLan(unittest.TestCase):
    def test_formato_do_minecraft(self):
        dados = build_announcement("alice@CIC", 8081, "partida aberta 1/4")
        self.assertEqual(dados, b"[MOTD]PyP2P-Forca alice@CIC | partida aberta 1/4[/MOTD][AD]8081[/AD]")
        motd, porta = parse_announcement(dados)
        self.assertEqual(porta, 8081)
        self.assertEqual(peer_id_from_motd(motd), "alice@CIC")

    def test_mundo_do_minecraft_nao_e_peer(self):
        motd, porta = parse_announcement(b"[MOTD]Mundo do Pedro[/MOTD][AD]54321[/AD]")
        self.assertIsNone(peer_id_from_motd(motd))
        self.assertEqual(porta, 54321)

    def test_lixo_e_ignorado(self):
        self.assertIsNone(parse_announcement(b"qualquer coisa"))

    def test_guarda_peers_e_mundos(self):
        lan = LanDiscovery("bob@CIC", group="224.0.2.60", port=4445, interval=1.5, interface_ip=None,
                           listen_port_fn=lambda: 8082, status_fn=lambda: "sem partida")
        lan.on_datagram(build_announcement("alice@CIC", 8081, "x"), ("192.168.0.5", 4445))
        lan.on_datagram(build_announcement("bob@CIC", 8082, "x"), ("192.168.0.6", 4445))   # eu mesmo
        lan.on_datagram(b"[MOTD]Mundo do Pedro[/MOTD][AD]54321[/AD]", ("192.168.0.7", 4445))
        self.assertEqual(lan.fresh("alice@CIC"), ("192.168.0.5", 8081))   # IP da ORIGEM do datagrama
        self.assertIsNone(lan.fresh("bob@CIC"))
        self.assertIn(("192.168.0.7", 54321), lan.mc_worlds)


class TestVisual(unittest.TestCase):
    def test_barras_de_sinal(self):
        visual.configure(False)
        self.assertEqual(visual.signal_bars(40), "▮▮▮▮▮")
        self.assertEqual(visual.signal_bars(200), "▮▮▮▮▯")
        self.assertEqual(visual.signal_bars(1500), "▮▯▯▯▯")
        self.assertEqual(visual.signal_bars(None), "·····")

    def test_forca_tem_sete_linhas_e_enforca_no_fim(self):
        self.assertEqual(len(visual.gallows(6, 6)), 7)
        self.assertNotIn("O", "".join(visual.gallows(6, 6)))
        self.assertIn(" / \\", "".join(visual.gallows(0, 6)))

    def test_sem_cor_fora_do_terminal(self):
        visual.configure(True)   # stdout dos testes não é terminal
        self.assertEqual(visual.paint("x", "verde"), "x")


class TestEscolhaDeEndereco(unittest.IsolatedAsyncioTestCase):
    async def test_ordem_lan_loopback_publico(self):
        app = novo_app("alice")
        app.public_ip = "200.1.2.3"
        app.lan = LanDiscovery("alice@T", group="224.0.2.60", port=4445, interval=1.5, interface_ip=None,
                               listen_port_fn=lambda: 1, status_fn=lambda: "")
        app.lan.on_datagram(build_announcement("bob@T", 8082, "x"), ("192.168.0.9", 4445))
        rec = PeerRecord("bob@T", "bob", "T", ip="200.1.2.3", port=8082)   # mesmo IP público = mesma casa
        self.assertEqual(app._candidatos(rec), [("192.168.0.9", 8082, "lan"), ("127.0.0.1", 8082, "loopback"),
                                                ("200.1.2.3", 8082, "rdv")])

    async def test_ip_publico_diferente_vai_direto(self):
        app = novo_app("alice")
        app.public_ip = "200.1.2.3"
        rec = PeerRecord("bob@T", "bob", "T", ip="45.6.7.8", port=8082)
        self.assertEqual(app._candidatos(rec), [("45.6.7.8", 8082, "rdv")])


class TestCli(unittest.IsolatedAsyncioTestCase):
    def test_parse(self):
        self.assertEqual(parse_command("/JOIN alice@CIC"), ("/join", ["alice@CIC"]))
        self.assertEqual(parse_command("   "), ("", []))

    def test_ajuda_cobre_todos_os_comandos_da_spec(self):
        nomes = " ".join(nome for _cat, cmds in AJUDA for nome, _t in cmds)
        for comando in ("/peers", "/conn", "/rtt", "/reconnect", "/games", "/create", "/start", "/cancel",
                        "/join", "/leave", "/guess", "/word", "/status", "/log", "/help", "/quit"):
            self.assertIn(comando, nomes)
        self.assertEqual([cat for cat, _ in AJUDA], ["Requisitos da spec", "Bônus", "Flavour Minecraft/Hamachi"])

    async def test_create_e_status_pela_cli(self):
        app = novo_app("alice")
        cli = CLI(app)
        with self.assertLogs("CLI", level="INFO"):
            await cli.execute("/create Banana 2")
        self.assertEqual(app.host.status, "OPEN")
        self.assertEqual(app.host.max_players, 2)
        with self.assertLogs("Game", level="INFO") as logs:
            await cli.execute("/status")
        self.assertTrue(any("status: OPEN" in l for l in logs.output))
        app.host._cancelar_timers()

    async def test_log_muda_so_a_tela(self):
        app = novo_app("alice")
        ok, _ = app.set_log_level("debug")
        self.assertTrue(ok)
        self.assertFalse(app.set_log_level("verboso")[0])


if __name__ == "__main__":
    unittest.main()
