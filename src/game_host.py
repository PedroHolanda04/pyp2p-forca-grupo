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
game_host.py: o lado do host da partida (quem deu /create).

O que faz:
    Máquina de estados do host:

          /create                 /start (>= 1 jogador)
      IDLE -------> OPEN ---------------------------> RUNNING
        ^            | JOIN/LEAVE/GAME_LIST              | GUESS, LEAVE, timeout,
        |            | /cancel                           | jogador STALE -> STATE
        |            v                                   v
        +------ FINISHED <------ GAME_OVER (WON | LOST | ABORTED)
              (responde GAME_LIST_OK com FINISHED por 60 s, depois IDLE)

    O host guarda a palavra, valida cada jogada (usando hangman.py), controla
    os turnos e o timeout de turno, e difunde o estado (STATE) para todos os
    jogadores depois de qualquer mudança.

Onde entra no fluxo:
    O message_router.py entrega GAME_LIST, JOIN, LEAVE, GUESS e CHAT aqui. A
    CLI chama create(), start() e cancel(). O p2p_client.py avisa quando a
    conexão com um jogador cai (on_peer_down). Para mandar mensagem, o host usa
    o PeerServer (send_to), pela mesma conexão TCP da malha.

Conceitos de Redes e de sistemas distribuídos:
    - estado autoritativo num nó só (o host): os jogadores só exibem o que o
      host manda; não existe estado de jogo trocado entre jogadores;
    - topologia em estrela por partida, montada em cima da malha;
    - número de sequência (seq) no STATE para o jogador descartar estado velho;
    - o papel de host é temporário: qualquer peer pode ser host, e o papel some
      quando a partida acaba ("P2P híbrido com coordenação eleita por partida").

Analogia Minecraft/Hamachi:
    É o "Abrir para LAN": quem abre o mundo vira o servidor, e o mundo só existe
    enquanto ele está online. Se o host cai, a partida cai junto (a migração de
    host é bônus e fica para a próxima rodada).

Categoria predominante: [REQUISITO] (spec: Mensagens de lobby; Mensagens de partida;
Regras do jogo; Máquina de estados, Host; Tratamento de falhas)
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time

import visual
from hangman import HangmanGame, is_valid_word, load_words, normalize, pick_random, word_hash
from protocol import CHAT_MAX_LEN, ERR_BAD_REQUEST, ERR_INVALID_STATE, FEATURE_CHAT, build, clean_text

log = logging.getLogger("Host")
game_log = logging.getLogger("Game")
chat_log = logging.getLogger("Chat")

IDLE = "IDLE"
OPEN = "OPEN"
RUNNING = "RUNNING"
FINISHED = "FINISHED"


class GameHost:
    """Estado e regras do lado do host. Hospeda no máximo uma partida por vez."""

    def __init__(self, my_id: str, net, *, lives: int, max_players: int, turn_timeout: int,
                 finished_linger: float, words_file: str) -> None:
        self.my_id = my_id
        self.net = net                      # PeerServer: get(peer_id) e send_to(peer_id, msg)
        self.default_lives = lives
        self.default_max_players = max_players
        self.turn_timeout = turn_timeout
        self.finished_linger = finished_linger
        self.words_file = words_file
        self.listen_port: int | None = None
        self.send_error = None              # MessageRouter.send_error (ligado pelo p2p_client)
        self._reset()

    def _reset(self) -> None:
        self.status = IDLE
        self.game_id: str | None = None
        self.word: str | None = None
        self.word_hash: str | None = None
        self.max_players = self.default_max_players
        self.lives_initial = self.default_lives
        self.players: list[str] = []        # ordem de entrada (fase OPEN)
        self.game: HangmanGame | None = None
        self.seq = 0
        self.result_info: dict | None = None
        self._turn_handle = None
        self._turn_gen = 0
        self._turn_owner: str | None = None
        self.turn_started_at: float | None = None
        self._linger_handle = None
        self._finished_ate = 0.0
        self._chat_ultimo: dict[str, float] = {}

    # ----- consultas ---------------------------------------------------------

    def is_active(self) -> bool:
        """Hospedando uma partida aberta ou em andamento?"""
        return self.status in (OPEN, RUNNING)

    def active_players(self) -> list[str]:
        if self.status == RUNNING and self.game is not None:
            return list(self.game.turns.players)
        return list(self.players)

    def lan_status(self) -> str:
        """Texto curto para o anúncio na LAN (aparece como nome do mundo no Minecraft)."""
        if self.status == OPEN:
            return f"partida aberta {len(self.players)}/{self.max_players}"
        if self.status == RUNNING:
            return "partida em andamento"
        return "sem partida"

    def _game_summary(self) -> dict:
        """Uma entrada do GAME_LIST_OK (spec: GAME_LIST / GAME_LIST_OK)."""
        jogadores = list(self.game.turns.players) if self.game is not None else list(self.players)
        return {"game_id": self.game_id, "host": self.my_id, "status": self.status, "players": jogadores,
                "max_players": self.max_players, "lives": self.lives_initial, "word_length": len(self.word or "")}

    # ----- comandos da CLI ---------------------------------------------------

    def create(self, palavra_bruta: str, max_players: int | None = None) -> tuple[bool, str]:
        """/create <palavra> [max_players]: abre uma partida e vira host.

        [REQUISITO] (spec: Regras do jogo, item 2) a palavra é normalizada
        (minúsculas, sem acento) e recusada se sobrar caractere inválido. O
        word_hash é calculado sobre a palavra já normalizada.
        """
        if self.is_active():
            return False, "você já hospeda uma partida (use /cancel antes)"
        if self.status == FINISHED:
            # [REQUISITO] (spec: Máquina de estados, Host) o /create só sai de IDLE. A partida
            # que terminou fica em FINISHED por 60 s, respondendo GAME_LIST_OK com esse status.
            falta = max(1, int(self._finished_ate - time.monotonic() + 0.999))
            return False, (f"a partida anterior ainda fica {falta} s em FINISHED, como a spec manda; "
                           "espere para criar outra")
        palavra = normalize(palavra_bruta)
        if not is_valid_word(palavra):
            return False, "palavra inválida: use de 3 a 20 letras a-z (acentos são removidos)"
        if max_players is not None and max_players < 1:
            return False, "max_players precisa ser pelo menos 1"
        self._cancelar_timers()
        self._reset()
        # [REQUISITO] (spec: Identidade e Escopo) game_id = <host_peer_id>/<8 hex>:
        # o prefixo garante que é único sem coordenação; o sufixo separa partidas
        # seguidas do mesmo host.
        self.game_id = f"{self.my_id}/{secrets.token_hex(4)}"
        self.word = palavra
        self.word_hash = word_hash(palavra)
        self.max_players = max_players or self.default_max_players
        self.lives_initial = self.default_lives
        self.status = OPEN
        log.info("Game %s created (word_length=%d, lives=%d)", self.game_id, len(palavra), self.lives_initial)
        # [FLAVOUR] a mensagem que o Minecraft mostra no "Abrir para LAN"
        game_log.info("Jogo local hospedado na porta %s. Os outros entram com /join %s",
                      self.listen_port if self.listen_port is not None else "?", self.my_id)
        return True, f"partida {self.game_id} criada ({len(palavra)} letras, até {self.max_players} jogadores)"

    def create_random(self, max_players: int | None = None) -> tuple[bool, str]:
        """/create --random [max_players]: sorteia uma palavra do words.txt."""
        try:
            palavras = load_words(self.words_file)
        except OSError as exc:
            return False, f"não consegui ler {self.words_file}: {exc}"
        if not palavras:
            return False, f"{self.words_file} não tem nenhuma palavra válida"
        return self.create(pick_random(palavras), max_players)

    def start(self) -> tuple[bool, str]:
        """/start: OPEN -> RUNNING. Manda GAME_START a cada jogador e logo depois o STATE seq=1.

        [REQUISITO] (spec: Regras do jogo, item 1) o host não joga e precisa de
        pelo menos 1 jogador; /start com 0 jogadores é recusado aqui mesmo.
        """
        if self.status != OPEN:
            return False, "não há partida aberta para iniciar"
        if not self.players:
            return False, "é preciso pelo menos 1 jogador para iniciar (o host não joga)"
        self.game = HangmanGame(self.word, self.lives_initial, self.players)
        self.status = RUNNING
        self.seq = 0
        for jogador in self.players:
            self.net.send_to(jogador, build(
                "GAME_START", src=self.my_id, dst=jogador, game_id=self.game_id, players=list(self.players),
                lives=self.lives_initial, word_length=len(self.word), word_hash=self.word_hash,
                turn_timeout=self.turn_timeout))
        log.info("Game %s started: players=%s", self.game_id, ", ".join(self.players))
        game_log.info("Partida iniciada com %d jogador(es). Ordem dos turnos: %s",
                      len(self.players), ", ".join(self.players))
        # [REQUISITO] (spec: GAME_START) imediatamente depois vem o primeiro STATE (seq 1)
        self._difundir_state(reiniciar_timer=True)
        return True, "partida iniciada"

    def cancel(self) -> tuple[bool, str]:
        """/cancel: OPEN ou RUNNING -> ABORTED.

        [DECISÃO 5] a spec só define os motivos "host_shutdown" e "no_players";
        usamos host_shutdown, que a spec descreve como "host encerrou".
        """
        if not self.is_active():
            return False, "não há partida para cancelar"
        self._encerrar("ABORTED", reason="host_shutdown")
        return True, "partida cancelada"

    def abort_for_shutdown(self) -> None:
        """/quit com partida aberta ou em andamento: GAME_OVER ABORTED antes do BYE.

        [REQUISITO] (spec: BYE / BYE_OK) se quem manda BYE shutdown é host de
        partida em andamento, antes manda GAME_OVER result ABORTED aos jogadores.
        """
        if self.is_active():
            self._encerrar("ABORTED", reason="host_shutdown")

    # ----- mensagens de lobby ------------------------------------------------

    def on_game_list(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: GAME_LIST / GAME_LIST_OK) zero ou uma partida; um peer sem partida responde []."""
        jogos = [] if self.status == IDLE else [self._game_summary()]
        conn.send(build("GAME_LIST_OK", src=self.my_id, dst=conn.peer_id, msg_id=msg.get("msg_id"), games=jogos))

    def on_join(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: JOIN / JOIN_OK / JOIN_ERR) com todos os casos de JOIN_ERR."""
        quem = conn.peer_id
        game_id = msg["game_id"]

        def recusar(motivo: str) -> None:
            conn.send(build("JOIN_ERR", src=self.my_id, dst=quem, msg_id=msg.get("msg_id"),
                            game_id=game_id, reason=motivo))
            log.info("JOIN de %s recusado: %s", quem, motivo)

        def aceitar(jogadores: list[str], rejoin: bool) -> None:
            conn.send(build("JOIN_OK", src=self.my_id, dst=quem, msg_id=msg.get("msg_id"),
                            game_id=game_id, players=jogadores, rejoin=rejoin))

        if self.status == IDLE or game_id != self.game_id:
            recusar("unknown_game")
            return
        if self.status == FINISHED:
            recusar("game_finished")
            return

        if self.status == OPEN:
            if quem in self.players:
                recusar("already_joined")
                return
            if len(self.players) >= self.max_players:
                recusar("game_full")
                return
            self.players.append(quem)
            aceitar(list(self.players), False)
            log.info("%s joined (%d/%d)", quem, len(self.players), self.max_players)
            game_log.info("%s entrou no jogo", quem)   # [FLAVOUR] como o "fulano joined the game"
            return

        # RUNNING
        jogo = self.game
        if quem not in jogo.ever_players:
            # [REQUISITO] (spec: JOIN, regras) src novo em partida RUNNING: game_running
            recusar("game_running")
            return
        if quem in jogo.turns.players:
            # [DECISÃO 3] ainda estava no rodízio (o host não tinha percebido a queda):
            # aceita como rejoin, mantém a posição e manda o STATE corrente
            aceitar(list(jogo.turns.players), True)
            conn.send(self._state_msg(quem))
            log.info("%s rejoined (ainda estava no rodízio)", quem)
            return
        # [REQUISITO] (spec: Tratamento de falhas, "Jogador volta") rejoin: true,
        # depois o STATE corrente; o jogador volta no fim do rodízio
        jogo.readd_player(quem)
        aceitar(list(jogo.turns.players), True)
        log.info("%s rejoined — back at the end of the turn order", quem)
        game_log.info("%s voltou para o jogo", quem)
        # [ROBUSTEZ] o STATE de quem voltou vai pela MESMA conexão do JOIN_OK. Se o
        # JOIN chegou por uma conexão que ainda não é a atual (desempate em
        # andamento), por outra conexão o STATE poderia chegar antes do JOIN_OK.
        self._difundir_state(conexao_de=(quem, conn))

    def on_leave(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: LEAVE / LEAVE_OK) saída voluntária, antes ou durante a partida.

        [DECISÃO 5] sempre responde LEAVE_OK (sair é idempotente).
        """
        quem = conn.peer_id
        conn.send(build("LEAVE_OK", src=self.my_id, dst=quem, msg_id=msg.get("msg_id"), game_id=msg["game_id"]))
        if self.status == IDLE or msg["game_id"] != self.game_id:
            return
        self._remover_jogador(quem, "LEAVE", caiu=False)

    def on_peer_down(self, peer_id: str, motivo: str) -> None:
        """A conexão com um jogador caiu (3 PINGs sem PONG ou socket fechado).

        [REQUISITO] (spec: Tratamento de falhas, "Jogador cai") remove da
        partida e difunde STATE; se era a vez dele, o turno passa; se não sobra
        ninguém, ABORTED.
        """
        if self.status in (OPEN, RUNNING):
            self._remover_jogador(peer_id, motivo, caiu=True)

    def _remover_jogador(self, quem: str, motivo: str, *, caiu: bool) -> None:
        if self.status == OPEN:
            if quem in self.players:
                self.players.remove(quem)
                if caiu:
                    log.info("Player %s STALE — removed from game (%s)", quem, motivo)
                else:
                    log.info("%s left (%d/%d)", quem, len(self.players), self.max_players)
                game_log.info("%s saiu do jogo", quem)
            # [DECISÃO 5] em OPEN a partida continua aberta mesmo com 0 jogadores
            return
        if self.status != RUNNING or self.game is None:
            return
        if not self.game.remove_player(quem):
            return
        if caiu:
            log.info("Player %s STALE — removed from game (%s)", quem, motivo)
        else:
            log.info("%s left the game", quem)
        game_log.info("%s saiu do jogo", quem)
        if not self.game.turns.players:
            # [REQUISITO] (spec: LEAVE / LEAVE_OK) sem jogadores: GAME_OVER ABORTED
            # enviado a ninguém, só registrado, e volta a IDLE
            self._encerrar("ABORTED", reason="no_players", para_ninguem=True)
            return
        # [REQUISITO] (spec: STATE) STATE depois de qualquer mudança, inclusive saída.
        # Se era a vez dele, TurnOrder.remove já passou a vez para o seguinte.
        self._difundir_state()

    # ----- mensagens de partida ----------------------------------------------

    def on_guess(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: GUESS / GUESS_RESULT) valida a jogada e responde só ao autor.

        [DECISÃO 4] ordem das checagens: partida existe e quem manda é jogador
        (senão ERROR invalid_state, como no exemplo de ERROR da spec), partida
        RUNNING (senão game_not_running), vez, formato e letra repetida (essas
        três ficam no hangman.py).
        """
        quem = conn.peer_id
        if self.status == IDLE or msg["game_id"] != self.game_id:
            self.send_error(conn, msg, ERR_INVALID_STATE, "GUESS received but no game running")
            return
        participantes = self.game.ever_players if self.game is not None else self.players
        if quem not in participantes:
            self.send_error(conn, msg, ERR_INVALID_STATE, "você não é jogador desta partida")
            return
        if self.status != RUNNING:
            self._responder_guess(conn, msg, accepted=False, reason="game_not_running")
            return

        letra = msg.get("letter")
        palavra = msg.get("word")
        if (letra is None) == (palavra is None):
            # [REQUISITO] (spec: GUESS) exatamente um dos campos letter ou word
            self.send_error(conn, msg, ERR_BAD_REQUEST, "GUESS precisa de exatamente um dos campos letter ou word")
            return

        if letra is not None:
            resultado = self.game.guess_letter(quem, letra)
            descricao = "letter=" + letra
        else:
            resultado = self.game.guess_word(quem, palavra)
            descricao = "word=" + palavra

        if not resultado.accepted:
            # [REQUISITO] (spec: GUESS_RESULT) jogada recusada não consome o turno nem gera STATE
            self._responder_guess(conn, msg, accepted=False, reason=resultado.reason)
            log.info("GUESS %s %s → rejected (%s)", quem, descricao, resultado.reason)
            return

        self._responder_guess(conn, msg, accepted=True, correct=resultado.correct)
        log.info("GUESS %s %s → %s, masked=%s", quem, descricao,
                 "correct" if resultado.correct else "wrong", self.game.masked)
        if resultado.finished:
            self._encerrar(resultado.result)
        else:
            self._difundir_state(reiniciar_timer=True)

    def _responder_guess(self, conn, msg: dict, *, accepted: bool, reason: str | None = None,
                         correct: bool | None = None) -> None:
        campos: dict = {"game_id": msg["game_id"], "accepted": accepted}
        if accepted:
            campos["correct"] = bool(correct)
        else:
            campos["reason"] = reason
        conn.send(build("GUESS_RESULT", src=self.my_id, dst=conn.peer_id, msg_id=msg.get("msg_id"), **campos))

    # ----- STATE e turnos ----------------------------------------------------

    def _state_msg(self, destino: str) -> dict:
        """STATE autoritativo (spec: STATE)."""
        jogo = self.game
        return build("STATE", src=self.my_id, dst=destino, game_id=self.game_id, seq=self.seq, masked=jogo.masked,
                     wrong_letters=list(jogo.wrong_letters), lives=jogo.lives, turn=jogo.turns.current,
                     players=list(jogo.turns.players), last_guess=jogo.last_guess)

    def _difundir_state(self, reiniciar_timer: bool = False, conexao_de: tuple | None = None) -> None:
        """Manda o STATE para todos os jogadores, com seq + 1.

        [REQUISITO] (spec: STATE) seq começa em 1 e cresce de 1 a cada STATE; o
        jogador descarta STATE com seq menor ou igual ao último que aplicou.
        O host gera uma mensagem para cada jogador (difusão na aplicação), sempre
        pela conexão direta com ele: não existe relay.
        conexao_de=(peer_id, conexão): para esse jogador, usa essa conexão.
        """
        self.seq += 1
        turno = self.game.turns.current
        if reiniciar_timer or turno != self._turn_owner:
            self._iniciar_timer_do_turno(turno)
        for jogador in list(self.game.turns.players):
            if conexao_de is not None and jogador == conexao_de[0]:
                conexao_de[1].send(self._state_msg(jogador))
            else:
                self.net.send_to(jogador, self._state_msg(jogador))
        log.debug("STATE seq=%d masked=%s lives=%d turn=%s", self.seq, self.game.masked, self.game.lives, turno)

    def _iniciar_timer_do_turno(self, turno: str | None) -> None:
        """[REQUISITO] (spec: Regras do jogo, item 7) timeout de turno.

        Cada turno tem um número de geração. Se o turno mudar antes do timer
        disparar, o timer antigo vê que a geração mudou e não faz nada.
        """
        self._cancelar_timer_do_turno()
        self._turn_owner = turno
        if turno is None:
            return
        self._turn_gen += 1
        geracao = self._turn_gen
        self.turn_started_at = time.monotonic()
        self._turn_handle = asyncio.get_running_loop().call_later(self.turn_timeout, self._timeout_do_turno, geracao)
        log.info("Turn: %s (timeout %d s)", turno, self.turn_timeout)

    def _timeout_do_turno(self, geracao: int) -> None:
        if geracao != self._turn_gen or self.status != RUNNING or self.game is None:
            return
        quem = self.game.skip_turn_by_timeout()
        if quem is None:
            return
        log.info("Turn timeout for %s — skipping", quem)
        game_log.info("%s demorou demais e perdeu a vez", quem)
        # STATE com last_guess {"player": ..., "timeout": true}; não custa vida
        self._difundir_state(reiniciar_timer=True)

    def _cancelar_timer_do_turno(self) -> None:
        if self._turn_handle is not None:
            self._turn_handle.cancel()
            self._turn_handle = None

    def _cancelar_timers(self) -> None:
        self._cancelar_timer_do_turno()
        if self._linger_handle is not None:
            self._linger_handle.cancel()
            self._linger_handle = None

    # ----- fim de partida ----------------------------------------------------

    def _encerrar(self, resultado: str, *, reason: str | None = None, para_ninguem: bool = False) -> None:
        """Manda GAME_OVER e passa para FINISHED (ou IDLE, quando ninguém sobrou).

        [REQUISITO] (spec: GAME_OVER) result WON/LOST/ABORTED, a palavra
        revelada, o vencedor (quem completou a palavra) e os pontos de cada
        jogador. O jogador confere sha256(word) com o word_hash do GAME_START.
        [DECISÃO 5] em WON/LOST vai GUESS_RESULT e depois GAME_OVER, sem STATE
        final, como no exemplo de sessão da spec. scores inclui todo mundo que
        jogou, mesmo com 0.
        """
        self._cancelar_timer_do_turno()
        jogo = self.game
        destinos = [] if para_ninguem else self.active_players()
        vencedor = jogo.winner if (jogo is not None and resultado == "WON") else None
        if jogo is not None:
            pontos = {p: jogo.scores.get(p, 0) for p in jogo.ever_players}
        else:
            pontos = {p: 0 for p in self.players}
        if jogo is not None and resultado == "ABORTED":
            jogo.abort()

        for jogador in destinos:
            campos: dict = {"game_id": self.game_id, "result": resultado, "word": self.word,
                            "winner": vencedor, "scores": pontos}
            if reason:
                campos["reason"] = reason
            self.net.send_to(jogador, build("GAME_OVER", src=self.my_id, dst=jogador, **campos))

        self.result_info = {"result": resultado, "winner": vencedor, "word": self.word, "reason": reason,
                            "scores": pontos}
        if resultado == "WON":
            log.info("Game %s finished: WON by %s", self.game_id, vencedor)
            game_log.info("Fim de jogo: a palavra %s foi descoberta! Vencedor: %s", self.word, vencedor)
        else:
            motivo = " (" + reason + ")" if reason else ""
            log.info("Game %s finished: %s%s", self.game_id, resultado, motivo)
            game_log.info("Fim de jogo: %s%s. A palavra era %s", resultado, motivo, self.word)
        if pontos:
            game_log.info("Placar: %s", ", ".join(f"{p}={n}" for p, n in pontos.items()))

        if para_ninguem:
            self._voltar_para_idle()
            return
        self.status = FINISHED
        # [REQUISITO] (spec: Máquina de estados, Host) FINISHED por 60 s, depois IDLE
        self._finished_ate = time.monotonic() + self.finished_linger
        self._linger_handle = asyncio.get_running_loop().call_later(self.finished_linger, self._fim_do_finished)

    def _fim_do_finished(self) -> None:
        if self.status == FINISHED:
            self._voltar_para_idle()

    def _voltar_para_idle(self) -> None:
        self._cancelar_timers()
        self._reset()

    # ----- chat --------------------------------------------------------------

    def on_chat(self, conn, msg: dict) -> None:
        """[BÔNUS] (spec: Critérios de Avaliação, "chat na partida (CHAT difundido pelo host)").

        [DECISÃO 10] a spec não define o formato; o nosso está em docs/DECISOES.md.
        O jogador manda o CHAT para o host; o host repassa para os outros
        jogadores, gerando uma mensagem nova para cada um (difusão, não relay:
        o ttl continua 1). Só jogador da partida pode falar, e no máximo uma
        mensagem por segundo.
        """
        quem = conn.peer_id
        if not self.is_active() or msg["game_id"] != self.game_id:
            self.send_error(conn, msg, ERR_INVALID_STATE, "não há partida com esse game_id neste host")
            return
        if quem not in self.active_players():
            self.send_error(conn, msg, ERR_INVALID_STATE, "só jogadores da partida podem usar o chat")
            return
        agora = time.monotonic()
        if agora - self._chat_ultimo.get(quem, 0.0) < 1.0:
            log.info("CHAT de %s descartado (mais de 1 mensagem por segundo)", quem)
            return
        self._chat_ultimo[quem] = agora
        texto = clean_text(msg["text"], CHAT_MAX_LEN)   # [ROBUSTEZ] sem ANSI nem controle
        if not texto:
            return
        chat_log.info("<%s> %s", quem, texto)
        self._repassar_chat(quem, texto, exceto=quem)

    def say(self, texto_bruto: str) -> tuple[bool, str]:
        """[BÔNUS] /say do próprio host: vai para todos os jogadores."""
        if not self.is_active():
            return False, "não há partida"
        texto = clean_text(texto_bruto, CHAT_MAX_LEN)
        if not texto:
            return False, "mensagem vazia"
        chat_log.info("<%s> %s", self.my_id, texto)
        self._repassar_chat(self.my_id, texto, exceto=None)
        return True, ""

    def _repassar_chat(self, autor: str, texto: str, *, exceto: str | None) -> None:
        for jogador in self.active_players():
            if jogador == exceto:
                continue
            conn = self.net.get(jogador)
            # só manda para quem anunciou "chat" e não recusou um CHAT antes
            if conn is None or not conn.has_feature(FEATURE_CHAT) or conn.chat_disabled:
                continue
            conn.send(build("CHAT", src=self.my_id, dst=jogador, game_id=self.game_id, text=texto,
                            **{"from": autor}))

    # ----- exibição ----------------------------------------------------------

    def status_lines(self) -> list[str]:
        """Linhas do /status visto pelo host (formato mínimo da spec, seção Interface)."""
        if self.status == IDLE:
            return []
        linhas = [f"{self.game_id}  (host: {self.my_id})  status: {self.status}"]
        if self.status == OPEN:
            jogadores = ", ".join(self.players) or "-"
            linhas.append(f"Palavra: {len(self.word)} letras     Vidas: {self.lives_initial}     "
                          f"Jogadores ({len(self.players)}/{self.max_players}): {jogadores}")
            linhas.append(f"(você é o host e não joga; palavra secreta: {self.word}; use /start)")
            return linhas
        if self.status == FINISHED:
            info = self.result_info or {}
            resultado = info.get("result")
            vencedor = info.get("winner")
            linhas.append(f"Resultado: {resultado}   palavra: {self.word}   vencedor: {vencedor}")
            return linhas
        jogo = self.game
        restantes = ""
        if self.turn_started_at is not None:
            falta = max(0, int(self.turn_timeout - (time.monotonic() - self.turn_started_at)))
            restantes = f"  — {falta} s restantes"
        palavra = " ".join(jogo.masked)
        erradas = " ".join(jogo.wrong_letters) or "-"
        jogadores = ", ".join(jogo.turns.players)
        linhas.append(f"Palavra: {palavra}     Vidas: {jogo.lives} / {jogo.initial_lives}     Erradas: {erradas}")
        linhas.append(f"Jogadores: {jogadores}   Vez de: {jogo.turns.current}{restantes}")
        linhas.append(f"(você é o host; palavra secreta: {jogo.word})")
        linhas += visual.gallows(jogo.lives, jogo.initial_lives)   # [REQUISITO] (spec: Interface, /status: "forca")
        return linhas
