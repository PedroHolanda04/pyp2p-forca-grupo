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
test_cenarios_memoria.py: os "Cenários de Teste Mínimos" da spec rodando em
memória, com três peers completos (P2PForcaApp de verdade: router, host,
player, PeerServer, keep-alive) ligados por conexões falsas.

O que NÃO é testado aqui: sockets de verdade, o Rendezvous de verdade e o
tempo real dos timers. Isso fica para o roteiro de integração
(tests/integracao/cenarios.py), que roda no Linux.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402

import main  # noqa: E402
from fakes import FakeRendezvous, Rede  # noqa: E402
from hangman import word_hash  # noqa: E402
from p2p_client import P2PForcaApp  # noqa: E402
from peer_connection import PeerServer  # noqa: E402
from peer_table import GONE  # noqa: E402
from protocol import build  # noqa: E402


def novo_app(nome: str, **extra) -> P2PForcaApp:
    cfg = dict(main.DEFAULTS)
    cfg.update(name=nome, namespace="T", lan_discovery=False, color=False,
               words_file=os.path.join(apoio.RAIZ, "words.txt"))
    cfg.update(extra)
    servidor = PeerServer(nome + "@T", listen_host="0.0.0.0", listen_port=0)   # nunca chamamos start()
    app = P2PForcaApp(cfg, server=servidor, rdv=FakeRendezvous(), start_cli=False)
    app.host.listen_port = 9999
    return app


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rede = Rede()
        self.alice = novo_app("alice")
        self.bob = novo_app("bob")
        self.carol = novo_app("carol")
        self.rede.ligar(self.alice, self.bob)
        self.rede.ligar(self.alice, self.carol)
        self.rede.ligar(self.bob, self.carol)
        await self.rede.assentar()

    async def asyncTearDown(self):
        for app in (self.alice, self.bob, self.carol):
            app.host._cancelar_timers()

    # ----- ajudantes ---------------------------------------------------------

    async def rodar(self, corrotina):
        tarefa = asyncio.ensure_future(corrotina)
        await self.rede.assentar()
        return await tarefa

    async def entrar(self, app):
        ok, texto = await self.rodar(app.player.join("alice@T"))
        self.assertTrue(ok, texto)

    async def partida(self, palavra="banana", vidas=None):
        if vidas is not None:
            self.alice.host.default_lives = vidas
        ok, texto = self.alice.host.create(palavra)
        self.assertTrue(ok, texto)
        await self.entrar(self.bob)
        await self.entrar(self.carol)
        ok, texto = self.alice.host.start()
        self.assertTrue(ok, texto)
        await self.rede.assentar()

    async def chutar(self, app, letra=None, palavra=None):
        return await self.rodar(app.player.guess(letra=letra, palavra=palavra))

    def enviadas(self, app, para: str, tipo: str) -> list[dict]:
        conn = app.server.get(para)
        return [m for m in conn.sent if m.get("type") == tipo] if conn else []


class Cenario1Malha(Base):
    async def test_cada_um_ve_exatamente_dois_vizinhos(self):
        for app in (self.alice, self.bob, self.carol):
            self.assertEqual(len(app.server.all()), 2, app.my_id)

    async def test_conexao_duplicada_e_resolvida_sem_derrubar_ninguem(self):
        # bob abre uma segunda conexão com alice ao mesmo tempo (os dois discaram)
        nova_a, nova_b = self.rede.ligar(self.alice, self.bob, quem_abre="bob@T")
        await self.rede.assentar()
        await asyncio.sleep(0.05)
        await self.rede.assentar()
        self.assertEqual(len(self.alice.server.all()), 2)
        self.assertEqual(len(self.bob.server.all()), 2)
        self.assertTrue(nova_a.closed and nova_b.closed)   # ficou a aberta por alice (menor peer_id)
        self.assertEqual(self.alice.table.get("bob@T").state, "CONNECTED")


class Cenario2Vitoria(Base):
    async def test_partida_completa_com_vitoria(self):
        await self.partida("banana")
        self.assertEqual(self.bob.player.turn, "bob@T")
        self.assertEqual((await self.chutar(self.bob, letra="b"))[1], "acertou!")
        self.assertEqual((await self.chutar(self.carol, letra="a"))[1], "acertou!")
        with self.assertLogs("Player", level="INFO") as logs:
            await self.chutar(self.bob, letra="n")
        game_over = self.enviadas(self.alice, "bob@T", "GAME_OVER")[-1]
        self.assertEqual(game_over["result"], "WON")
        self.assertEqual(game_over["winner"], "bob@T")
        self.assertEqual(game_over["scores"], {"bob@T": 3, "carol@T": 3})
        self.assertEqual(game_over["word"], "banana")
        self.assertTrue(any("GAME_OVER WON word=banana winner=bob@T — hash OK" in l for l in logs.output))
        self.assertEqual(self.bob.player.state, "IDLE")
        self.assertEqual(self.alice.host.status, "FINISHED")

    async def test_game_start_e_state_inicial(self):
        await self.partida("banana")
        inicio = self.enviadas(self.alice, "bob@T", "GAME_START")[0]
        self.assertEqual(inicio["players"], ["bob@T", "carol@T"])
        self.assertEqual(inicio["word_hash"], word_hash("banana"))
        self.assertEqual(inicio["word_length"], 6)
        state = self.enviadas(self.alice, "bob@T", "STATE")[0]
        self.assertEqual(state["seq"], 1)
        self.assertEqual(state["masked"], "______")
        self.assertIsNone(state["last_guess"])


class Cenario3Derrota(Base):
    async def test_vidas_esgotadas(self):
        await self.partida("casa", vidas=2)
        await self.chutar(self.bob, letra="x")
        await self.chutar(self.carol, letra="z")
        game_over = self.enviadas(self.alice, "carol@T", "GAME_OVER")[-1]
        self.assertEqual(game_over["result"], "LOST")
        self.assertIsNone(game_over["winner"])
        self.assertEqual(game_over["word"], "casa")


class Cenario4ForaDoTurno(Base):
    async def test_not_your_turn_sem_state(self):
        await self.partida("banana")
        antes = len(self.enviadas(self.alice, "bob@T", "STATE"))
        ok, texto = await self.chutar(self.carol, letra="a")   # é a vez do bob
        self.assertFalse(ok)
        self.assertIn("not_your_turn", texto)
        self.assertEqual(len(self.enviadas(self.alice, "bob@T", "STATE")), antes)   # nenhum STATE novo
        ultimo_seq = self.enviadas(self.alice, "bob@T", "STATE")[-1]["seq"]
        await self.chutar(self.bob, letra="a")
        self.assertEqual(self.enviadas(self.alice, "bob@T", "STATE")[-1]["seq"], ultimo_seq + 1)


class Cenario5RepetidaEPalavra(Base):
    async def test_letra_repetida_palavra_errada_e_certa(self):
        await self.partida("banana")
        await self.chutar(self.bob, letra="a")
        ok, texto = await self.chutar(self.carol, letra="a")
        self.assertFalse(ok)
        self.assertIn("letter_already_used", texto)
        ok, texto = await self.chutar(self.carol, palavra="bonono")
        self.assertEqual(texto, "errou.")
        self.assertEqual(self.carol.player.lives, 5)
        ok, texto = await self.chutar(self.bob, palavra="banana")
        self.assertEqual(texto, "acertou!")
        self.assertEqual(self.enviadas(self.alice, "bob@T", "GAME_OVER")[-1]["result"], "WON")


class Cenario6TimeoutDeTurno(Base):
    async def test_timeout_passa_a_vez_sem_custar_vida(self):
        await self.partida("banana")
        host = self.alice.host
        host._timeout_do_turno(host._turn_gen)   # simula os 30 s passando
        await self.rede.assentar()
        state = self.enviadas(self.alice, "carol@T", "STATE")[-1]
        self.assertEqual(state["last_guess"], {"player": "bob@T", "timeout": True})
        self.assertEqual(state["turn"], "carol@T")
        self.assertEqual(state["lives"], 6)

    async def test_timer_velho_nao_dispara_depois_de_uma_jogada(self):
        await self.partida("banana")
        geracao_velha = self.alice.host._turn_gen
        await self.chutar(self.bob, letra="a")
        self.alice.host._timeout_do_turno(geracao_velha)
        await self.rede.assentar()
        self.assertEqual(self.alice.host.game.turns.current, "carol@T")


class Cenario7a9Quedas(Base):
    async def test_7_queda_de_jogador(self):
        await self.partida("banana")
        with self.assertLogs("Host", level="INFO") as logs:
            self.alice.server.get("carol@T").close("socket fechado pelo outro lado", flush=False)
            await self.rede.assentar()
        self.assertTrue(any("Player carol@T STALE — removed from game" in l for l in logs.output))
        state = self.enviadas(self.alice, "bob@T", "STATE")[-1]
        self.assertEqual(state["players"], ["bob@T"])

    async def test_7_queda_de_quem_estava_na_vez_passa_o_turno(self):
        await self.partida("banana")
        self.alice.server.get("bob@T").close("socket fechado pelo outro lado", flush=False)
        await self.rede.assentar()
        self.assertEqual(self.enviadas(self.alice, "carol@T", "STATE")[-1]["turn"], "carol@T")

    async def test_8_reconexao_volta_sozinha_com_rejoin(self):
        await self.partida("banana")
        self.alice.server.get("carol@T").close("socket fechado pelo outro lado", flush=False)
        await self.rede.assentar()
        self.assertEqual(self.carol.player.state, "IDLE")
        self.rede.ligar(self.alice, self.carol, quem_abre="carol@T")   # a conexão volta
        await self.rede.assentar()
        join_ok = self.enviadas(self.alice, "carol@T", "JOIN_OK")[-1]
        self.assertTrue(join_ok["rejoin"])
        self.assertEqual(self.carol.player.state, "PLAYING")
        self.assertEqual(self.carol.player.players, ["bob@T", "carol@T"])   # voltou no fim do rodízio
        self.assertEqual(self.carol.player.word_hash, word_hash("banana"))   # guardou o hash

    async def test_8_jogador_reiniciado_volta_com_join_manual(self):
        await self.partida("banana")
        self.alice.server.get("carol@T").close("socket fechado pelo outro lado", flush=False)
        await self.rede.assentar()
        nova_carol = novo_app("carol")   # processo novo, sem memória
        self.rede.ligar(self.alice, nova_carol)
        await self.rede.assentar()
        ok, texto = await self.rodar(nova_carol.player.join("alice@T"))
        self.assertTrue(ok, texto)
        self.assertEqual(nova_carol.player.state, "PLAYING")
        self.assertIsNone(nova_carol.player.word_hash)   # sem GAME_START: hash não verificável

    async def test_troca_silenciosa_de_conexao_reafirma_com_join(self):
        # A alice (host) derruba a conexão com o bob e o tira da partida, mas o bob não
        # percebe (o RST se perdeu numa queda de rede). A rede volta e a alice reconecta.
        # Do lado do bob a conexão só é TROCADA (sem aviso de queda): ele precisa
        # reafirmar com JOIN, senão ficaria em PLAYING sem receber mais nada.
        await self.partida("banana")
        velha = self.alice.server.get("bob@T")
        velha.par = None                                   # o bob não fica sabendo do fechamento
        velha.close("STALE (3 PINGs sem PONG)", flush=False)
        await self.rede.assentar()
        self.assertEqual(self.alice.host.game.turns.players, ["carol@T"])
        self.assertEqual(self.bob.player.state, "PLAYING")   # ainda acha que está jogando
        self.rede.ligar(self.alice, self.bob, quem_abre="alice@T")
        await self.rede.assentar()
        self.assertEqual(self.alice.host.game.turns.players, ["carol@T", "bob@T"])
        self.assertEqual(self.bob.player.state, "PLAYING")
        self.assertEqual(self.bob.player.players, ["carol@T", "bob@T"])
        self.assertEqual(self.bob.player.last_seq, self.alice.host.seq)

    async def test_already_joined_fica_em_idle_e_manda_leave(self):
        # spec, Máquina de estados (Jogador): JOIN_ERR -> IDLE. [DECISÃO 6] o LEAVE tira o
        # "fantasma" do rodízio do host, e o /join seguinte funciona.
        self.alice.host.create("banana")
        await self.entrar(self.bob)
        self.bob.player._reset()       # o bob "esqueceu" que entrou; a alice ainda o lista
        ok, texto = await self.rodar(self.bob.player.join("alice@T"))
        self.assertFalse(ok)
        self.assertIn("already_joined", texto)
        self.assertEqual(self.bob.player.state, "IDLE")
        self.assertNotIn("bob@T", self.alice.host.players)
        await self.entrar(self.bob)
        self.assertEqual(self.bob.player.state, "JOINED")

    async def test_join_usa_o_game_id_do_games_como_no_exemplo_da_spec(self):
        # spec, Exemplo Completo de Sessão: /games, depois /join manda JOIN direto
        self.alice.host.create("banana")
        jogos = await self.rodar(self.carol.player.list_games())
        self.assertEqual([h for h, _ in jogos], ["alice@T"])
        antes = len(self.enviadas(self.carol, "alice@T", "GAME_LIST"))
        await self.entrar(self.carol)
        self.assertEqual(len(self.enviadas(self.carol, "alice@T", "GAME_LIST")), antes)

    async def test_join_com_lista_velha_recebe_unknown_game(self):
        self.alice.host.create("banana")
        await self.rodar(self.carol.player.list_games())
        self.alice.host.cancel()
        self.alice.host._voltar_para_idle()      # passou o FINISHED
        self.alice.host.create("casa")
        ok, texto = await self.rodar(self.carol.player.join("alice@T"))
        self.assertFalse(ok)
        self.assertIn("unknown_game", texto)
        await self.entrar(self.carol)            # sem a lista velha, pergunta ao host e entra
        self.assertEqual(self.carol.player.game_id, self.alice.host.game_id)

    async def test_state_de_partida_em_que_nao_estamos_gera_invalid_state(self):
        await self.partida("banana")
        conn = self.alice.server.get("bob@T")
        estado = build("STATE", src="alice@T", dst="bob@T", game_id="outra@T/1", seq=9, masked="___",
                       wrong_letters=[], lives=6, turn=None, players=[])
        conn.send(estado)
        await self.rede.assentar()
        erros = [m for m in self.enviadas(self.bob, "alice@T", "ERROR") if m.get("ref_msg_id") == estado["msg_id"]]
        self.assertEqual([e["code"] for e in erros], ["invalid_state"])

    async def test_9_queda_do_host(self):
        await self.partida("banana")
        with self.assertLogs("Player", level="WARNING") as logs:
            self.bob.server.get("alice@T").close("socket fechado pelo outro lado", flush=False)
            self.carol.server.get("alice@T").close("socket fechado pelo outro lado", flush=False)
            await self.rede.assentar()
        self.assertTrue(any("Host alice@T unreachable — game aborted" in l for l in logs.output))
        self.assertEqual(self.bob.player.state, "IDLE")
        self.assertEqual(self.carol.player.state, "IDLE")


class Cenario10EncerramentoLimpo(Base):
    async def test_quit_do_host_na_ordem_certa(self):
        await self.partida("banana")
        await self.rodar(self.alice.shutdown())
        # as conexões já fecharam; o histórico fica guardado na Rede
        para_bob = self.rede.historico("alice@T", "bob@T")
        tipos = [m["type"] for m in para_bob]
        self.assertLess(tipos.index("GAME_OVER"), tipos.index("BYE"))
        game_over = next(m for m in para_bob if m["type"] == "GAME_OVER")
        self.assertEqual(game_over["result"], "ABORTED")
        self.assertEqual(game_over["reason"], "host_shutdown")
        bye = next(m for m in para_bob if m["type"] == "BYE")
        self.assertEqual(bye["reason"], "shutdown")
        self.assertIn("BYE_OK", [m["type"] for m in self.rede.historico("bob@T", "alice@T")])
        self.assertEqual(self.alice.rdv.chamadas[-1][0], "UNREGISTER")
        self.assertEqual(self.alice.rdv.chamadas[-1][1:], ("alice", "T", 0))   # sempre com name e port
        self.assertEqual(self.bob.table.get("alice@T").state, GONE)   # BYE shutdown: saiu de vez
        self.assertEqual(self.bob.player.state, "IDLE")

    async def test_quit_do_jogador_manda_leave_antes_do_bye(self):
        await self.partida("banana")
        await self.rodar(self.carol.shutdown())
        tipos = [m["type"] for m in self.rede.historico("carol@T", "alice@T")]
        self.assertLess(tipos.index("LEAVE"), tipos.index("BYE"))
        self.assertEqual(self.alice.host.game.turns.players, ["bob@T"])


class ChatNaPartida(Base):
    async def test_host_repassa_para_os_outros_e_nao_devolve_ao_autor(self):
        await self.partida("banana")
        ok, _ = self.bob.player.say("alguém chuta o r")
        self.assertTrue(ok)
        await self.rede.assentar()
        para_carol = self.enviadas(self.alice, "carol@T", "CHAT")
        self.assertEqual(len(para_carol), 1)
        self.assertEqual(para_carol[0]["from"], "bob@T")
        self.assertEqual(para_carol[0]["text"], "alguém chuta o r")
        self.assertEqual(para_carol[0]["ttl"], 1)                 # difusão, não relay
        self.assertEqual(self.enviadas(self.alice, "bob@T", "CHAT"), [])

    async def test_chat_limpa_ansi(self):
        await self.partida("banana")
        self.bob.player.say("\x1b[2J\x1b[31mvermelho")
        await self.rede.assentar()
        self.assertEqual(self.enviadas(self.alice, "carol@T", "CHAT")[0]["text"], "vermelho")

    async def test_quem_nao_e_jogador_nao_fala(self):
        await self.partida("banana")
        dave = novo_app("dave")
        self.rede.ligar(self.alice, dave)
        await self.rede.assentar()
        conn = dave.server.get("alice@T")
        conn.send(build("CHAT", src="dave@T", dst="alice@T", game_id=self.alice.host.game_id, text="oi"))
        await self.rede.assentar()
        erro = [m for m in self.alice.server.get("dave@T").sent if m["type"] == "ERROR"][-1]
        self.assertEqual(erro["code"], "invalid_state")

    async def test_nao_manda_chat_para_quem_nao_anunciou(self):
        await self.partida("banana")
        self.alice.server.get("carol@T").features.discard("chat")
        self.bob.player.say("oi")
        await self.rede.assentar()
        self.assertEqual(self.enviadas(self.alice, "carol@T", "CHAT"), [])

    async def test_limite_de_uma_mensagem_por_segundo(self):
        await self.partida("banana")
        self.bob.player.say("um")
        self.bob.player.say("dois")
        await self.rede.assentar()
        self.assertEqual(len(self.enviadas(self.alice, "carol@T", "CHAT")), 1)


class RejoinPelaMesmaConexao(unittest.IsolatedAsyncioTestCase):
    async def test_state_de_quem_volta_vai_pela_conexao_do_join(self):
        # Se o JOIN chega por uma conexão que ainda não é a atual (desempate em
        # andamento), o STATE de quem voltou tem que ir pela mesma conexão do JOIN_OK.
        from fakes import FakeConn
        from game_host import GameHost
        servidor = PeerServer("alice@T", listen_host="0.0.0.0", listen_port=0)
        host = GameHost("alice@T", servidor, lives=6, max_players=4, turn_timeout=30, finished_linger=60,
                        words_file=os.path.join(apoio.RAIZ, "words.txt"))
        host.send_error = lambda *args: None
        atual_bob = FakeConn("alice@T", "bob@T")
        atual_carol = FakeConn("alice@T", "carol@T")
        servidor.register(atual_bob)
        servidor.register(atual_carol)
        host.create("banana")
        host.on_join(atual_bob, build("JOIN", src="bob@T", dst="alice@T", game_id=host.game_id))
        host.on_join(atual_carol, build("JOIN", src="carol@T", dst="alice@T", game_id=host.game_id))
        host.start()
        host.on_peer_down("bob@T", "teste")
        outra = FakeConn("alice@T", "bob@T", direction="inbound")
        host.on_join(outra, build("JOIN", src="bob@T", dst="alice@T", game_id=host.game_id))
        self.assertEqual([m["type"] for m in outra.sent], ["JOIN_OK", "STATE"])
        self.assertEqual(outra.sent[1]["seq"], host.seq)
        self.assertNotIn(host.seq, [m["seq"] for m in atual_bob.ultimos("STATE")])
        host._cancelar_timers()


class LobbyJoinErr(Base):
    async def test_join_err_game_full_e_game_running(self):
        ok, _ = self.alice.host.create("banana", 1)
        await self.entrar(self.bob)
        ok, texto = await self.rodar(self.carol.player.join("alice@T"))
        self.assertFalse(ok)
        self.assertIn("game_full", texto)
        self.alice.host.start()
        await self.rede.assentar()
        ok, texto = await self.rodar(self.carol.player.join("alice@T"))
        self.assertIn("game_running", texto)

    async def test_start_sem_jogador_e_recusado(self):
        self.alice.host.create("banana")
        ok, texto = self.alice.host.start()
        self.assertFalse(ok)

    async def test_leave_em_open_mantem_partida_aberta(self):
        self.alice.host.create("banana")
        await self.entrar(self.bob)
        ok, _ = await self.rodar(self.bob.player.leave())
        self.assertTrue(ok)
        self.assertEqual(self.alice.host.status, "OPEN")
        self.assertEqual(self.alice.host.players, [])

    async def test_cancel_avisa_quem_esperava(self):
        self.alice.host.create("banana")
        await self.entrar(self.bob)
        self.alice.host.cancel()
        await self.rede.assentar()
        game_over = self.enviadas(self.alice, "bob@T", "GAME_OVER")[-1]
        self.assertEqual(game_over["result"], "ABORTED")
        self.assertEqual(self.bob.player.state, "IDLE")

    async def test_games_consolida_os_vizinhos(self):
        self.alice.host.create("banana")
        linhas = await self.rodar(self.bob.cmd_games())
        self.assertTrue(any("alice@T/" in l and "0/4 jogadores" in l for l in linhas), linhas)

    async def test_guess_sem_partida_gera_error_invalid_state(self):
        conn = self.bob.server.get("alice@T")
        conn.send(build("GUESS", src="bob@T", dst="alice@T", game_id="x", letter="a"))
        await self.rede.assentar()
        erro = [m for m in self.alice.server.get("bob@T").sent if m["type"] == "ERROR"][-1]
        self.assertEqual(erro["code"], "invalid_state")
        self.assertEqual(erro["message"], "GUESS received but no game running")


class ConferenciaComASpec(Base):
    """Pontos achados na conferência linha a linha com a spec (06/11/2026)."""

    async def test_join_err_unknown_game_e_game_finished(self):
        # spec, JOIN_ERR: os cinco motivos. Estes dois aparecem com JOIN montado à mão
        # (ou com o game_id velho de um /games)
        self.alice.host.create("banana")
        conn = self.bob.server.get("alice@T")
        errado = build("JOIN", src="bob@T", dst="alice@T", game_id="alice@T/naoexiste")
        conn.send(errado)
        await self.rede.assentar()
        resp = [m for m in self.enviadas(self.alice, "bob@T", "JOIN_ERR") if m["msg_id"] == errado["msg_id"]]
        self.assertEqual(resp[0]["reason"], "unknown_game")
        jogo = self.alice.host.game_id
        self.alice.host.cancel()                      # OPEN -> ABORTED -> FINISHED
        await self.rede.assentar()
        tarde = build("JOIN", src="bob@T", dst="alice@T", game_id=jogo)
        conn.send(tarde)
        await self.rede.assentar()
        resp = [m for m in self.enviadas(self.alice, "bob@T", "JOIN_ERR") if m["msg_id"] == tarde["msg_id"]]
        self.assertEqual(resp[0]["reason"], "game_finished")

    async def test_create_durante_finished_e_recusado(self):
        # spec, Máquina de estados (Host): o /create só sai de IDLE; FINISHED dura 60 s
        self.alice.host.create("banana")
        self.alice.host.cancel()
        ok, texto = self.alice.host.create("casa")
        self.assertFalse(ok)
        self.assertIn("FINISHED", texto)
        self.alice.host._fim_do_finished()            # passaram os 60 s
        ok, texto = self.alice.host.create("casa")
        self.assertTrue(ok, texto)

    async def test_status_mostra_a_partida_em_que_estamos_jogando(self):
        # quem terminou de hospedar (FINISHED) e entrou na partida de outro vê a partida em que joga
        self.bob.host.create("casa")
        self.bob.host.cancel()
        self.alice.host.create("banana")
        await self.entrar(self.bob)
        self.assertIn("(host: alice@T)", self.bob.status_lines()[0])

    async def test_status_do_host_tambem_desenha_a_forca(self):
        # spec, Interface: o /status mostra a forca
        await self.partida("banana")
        self.assertEqual(self.alice.host.status_lines()[-7:], self.bob.player.status_lines()[-7:])

    async def test_quem_sumiu_do_rendezvous_continua_gone_depois_do_bye(self):
        # spec, Gerenciamento de Conexões: ausente do Rendezvous vira GONE e a conexão fecha com BYE
        self.alice.table.mark_gone("carol@T", "ausente do Rendezvous")
        self.alice.server.get("carol@T").close("BYE (sumiu do Rendezvous)", flush=False)
        await self.rede.assentar()
        self.assertEqual(self.alice.table.get("carol@T").state, GONE)
        self.assertEqual(self.alice.table.get("carol@T").gone_reason, "ausente do Rendezvous")


if __name__ == "__main__":
    unittest.main()
