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
game_player.py: o lado do jogador (quem entrou na partida de outro peer).

O que faz:
    Máquina de estados do jogador:

             /join -> JOIN_OK          GAME_START + STATE seq=1
      IDLE ------------------> JOINED --------------------------> PLAYING
        ^                        |                                  | STATE (seq crescente)
        |  JOIN_ERR              | /leave -> LEAVE_OK               | /guess, /word -> GUESS_RESULT
        +------------------------+----------------------------- GAME_OVER | host caiu

    O jogador não guarda a palavra nem decide nada: só aplica o STATE que o
    host manda (descartando STATE velho pelo seq), manda os palpites e, no fim,
    confere o word_hash.

Onde entra no fluxo:
    A CLI chama list_games() (/games), join(), leave(), guess(), say(). O
    message_router.py entrega GAME_START, STATE, GAME_OVER e CHAT aqui. O
    p2p_client.py avisa quando a conexão com o host cai ou volta.

Conceitos de Redes e de sistemas distribuídos:
    - consistência: o jogador nunca aplica um STATE com seq menor ou igual ao
      último, então estado velho nunca sobrescreve estado novo;
    - por que seq se o TCP já entrega em ordem? O TCP só garante ordem DENTRO
      de uma conexão. Numa reconexão (rejoin), ou quando duas conexões convivem
      por um instante (duplicadas), mensagens podem vir por caminhos diferentes;
    - compromisso com hash: o host publicou sha256(palavra) no GAME_START; no
      GAME_OVER o jogador recalcula e descobre se a palavra foi trocada.

Categoria predominante: [REQUISITO] (spec: Máquina de estados, Jogador; GAME_START; STATE;
GAME_OVER; Tratamento de falhas)
"""
from __future__ import annotations

import asyncio
import logging
import time

import visual
from hangman import normalize, word_hash
from protocol import CHAT_MAX_LEN, ERR_INVALID_STATE, FEATURE_CHAT, FEATURE_HANGMAN, build, clean_text

log = logging.getLogger("Player")
game_log = logging.getLogger("Game")
chat_log = logging.getLogger("Chat")

IDLE = "IDLE"
JOINED = "JOINED"
PLAYING = "PLAYING"

REJOIN_JANELA = 120.0   # segundos em que ainda tentamos voltar sozinhos depois de perder o host

# Explicação em português de cada motivo de recusa (spec: JOIN_ERR e GUESS_RESULT)
MOTIVOS = {
    "unknown_game": "essa partida não existe mais",
    "game_full": "a partida está cheia",
    "game_running": "a partida já começou",
    "game_finished": "a partida já terminou",
    "already_joined": "você já está nessa partida",
    "not_your_turn": "não é a sua vez",
    "letter_already_used": "essa letra já foi tentada",
    "invalid_letter": "letra inválida (use uma letra de a a z)",
    "invalid_word": "palavra inválida (de 3 a 20 letras a-z)",
    "game_not_running": "a partida não está em andamento",
}


class GamePlayer:
    """Estado do jogador numa partida hospedada por outro peer."""

    def __init__(self, my_id: str, net, router, *, default_turn_timeout: int) -> None:
        self.my_id = my_id
        self.net = net          # PeerServer: get(), all()
        self.router = router    # MessageRouter: request()
        self.default_turn_timeout = default_turn_timeout
        self.is_hosting = None  # função que diz se este peer está hospedando (um jogo por vez)
        self.rejoin_memory: dict | None = None
        # [DECISÃO 12] host -> game_id visto no último /games (o /join usa daqui)
        self.jogos_vistos: dict[str, str] = {}
        self._tarefas: set = set()
        self._reset()

    def _reset(self) -> None:
        self.state = IDLE
        self.host_id: str | None = None
        self.game_id: str | None = None
        self.players: list[str] = []
        self.last_seq = 0
        self.word_hash: str | None = None
        self.word_length: int | None = None
        self.lives_initial: int | None = None
        self.turn_timeout = self.default_turn_timeout
        self.masked: str | None = None
        self.wrong: list[str] = []
        self.lives: int | None = None
        self.turn: str | None = None
        self.last_guess: dict | None = None
        self.turn_started_at: float | None = None

    # ----- lobby -------------------------------------------------------------

    async def list_games(self, timeout: float = 3.0) -> list[tuple[str, dict]]:
        """/games: manda GAME_LIST a TODOS os vizinhos e junta as respostas.

        [REQUISITO] (spec: GAME_LIST / GAME_LIST_OK) os pedidos vão em paralelo;
        quem não anunciou "hangman" fica de fora.
        """
        conexoes = [c for c in self.net.all() if c.has_feature(FEATURE_HANGMAN)]
        pedidos = [self.router.request(c, build("GAME_LIST", src=self.my_id, dst=c.peer_id), {"GAME_LIST_OK"}, timeout)
                   for c in conexoes]
        respostas = await asyncio.gather(*pedidos) if pedidos else []
        achados: list[tuple[str, dict]] = []
        for conn, resposta in zip(conexoes, respostas):
            if not resposta or resposta.get("type") != "GAME_LIST_OK":
                continue
            jogos = [j for j in resposta.get("games", []) if _jogo_valido(j)]
            for jogo in jogos:
                achados.append((conn.peer_id, jogo))
            if jogos:
                self.jogos_vistos[conn.peer_id] = jogos[0]["game_id"]
            else:
                self.jogos_vistos.pop(conn.peer_id, None)
        return achados

    async def join(self, host_id: str) -> tuple[bool, str]:
        """/join <host_peer_id>: entra na partida do host.

        O comando só tem o peer_id do host, mas o JOIN precisa do game_id.
        [DECISÃO 12] como no "Exemplo Completo de Sessão" da spec, usamos o game_id
        que o último /games trouxe desse host, e o JOIN é a primeira mensagem do
        /join. Se o /games não foi usado antes, perguntamos ao host com GAME_LIST.
        """
        if self.state != IDLE:
            return False, "você já está numa partida (use /leave antes)"
        if self.is_hosting is not None and self.is_hosting():
            # [REQUISITO] (spec: Identidade e Escopo) no máximo uma partida por vez
            return False, "você está hospedando uma partida; um peer participa de uma partida por vez"
        if host_id == self.my_id:
            return False, "o host não entra na própria partida (spec: Regras do jogo, item 1)"
        conn = self.net.get(host_id)
        if conn is None:
            return False, f"sem conexão com {host_id} (confira /peers e /conn)"
        if not conn.has_feature(FEATURE_HANGMAN):
            return False, f"{host_id} não anunciou a feature hangman"
        game_id = self.jogos_vistos.get(host_id)
        do_games = game_id is not None
        if game_id is None:
            resposta = await self.router.request(conn, build("GAME_LIST", src=self.my_id, dst=host_id),
                                                 {"GAME_LIST_OK"}, 3.0)
            jogos = resposta.get("games", []) if resposta and resposta.get("type") == "GAME_LIST_OK" else []
            jogo = next((j for j in jogos if _jogo_valido(j)), None)
            if jogo is None:
                return False, f"{host_id} não está hospedando partida agora"
            game_id = jogo["game_id"]
        ok, texto = await self._mandar_join(conn, game_id, memoria=None)
        if not ok:
            # na próxima tentativa, pergunta de novo ao host qual é a partida dele
            self.jogos_vistos.pop(host_id, None)
            if do_games and "unknown_game" in texto:
                texto += ". A lista do /games estava velha: mande /join de novo"
        return ok, texto

    async def _mandar_join(self, conn, game_id: str, memoria: dict | None,
                           reafirmar: bool = False) -> tuple[bool, str]:
        """Manda JOIN e aplica a resposta.

        reafirmar=True: já estamos na partida e só queremos confirmar com o host
        (a conexão com ele foi trocada; ver on_connection_up).
        """
        pedido = build("JOIN", src=self.my_id, dst=conn.peer_id, game_id=game_id)
        aplicado: list[bool] = []
        desfeito: list[bool] = []

        def mesma_partida() -> bool:
            return self.state != IDLE and self.host_id == conn.peer_id and self.game_id == game_id

        def ao_chegar(resposta: dict) -> None:
            # Roda no instante em que a resposta chega, ANTES da próxima mensagem da
            # conexão. No rejoin o host manda o STATE logo atrás do JOIN_OK; se a
            # mudança para JOINED esperasse o await terminar, esse STATE seria
            # descartado (ver MessageRouter.request).
            if resposta["type"] == "JOIN_OK":
                if self.state == IDLE:
                    self._entrar(conn.peer_id, resposta, memoria)
                    aplicado.append(True)
                elif mesma_partida():
                    self.players = [p for p in resposta["players"] if isinstance(p, str)]
                    aplicado.append(True)
            elif resposta["type"] == "JOIN_ERR" and resposta.get("reason") == "already_joined":
                if mesma_partida():
                    aplicado.append(True)   # reafirmação (on_connection_up): já estamos dentro, está certo
                elif self.state == IDLE:
                    # [DECISÃO 6] a máquina de estados da spec manda ficar em IDLE no JOIN_ERR.
                    # O host ainda nos conta como jogador (ex.: o programa reiniciou e ele não
                    # percebeu): mandamos LEAVE para ele nos tirar, e o /join seguinte funciona.
                    conn.send(build("LEAVE", src=self.my_id, dst=conn.peer_id, game_id=game_id))
                    desfeito.append(True)

        resposta = await self.router.request(conn, pedido, {"JOIN_OK", "JOIN_ERR"}, 5.0, on_reply=ao_chegar)
        if resposta is None:
            # se o JOIN_OK chegar atrasado, on_late_join_ok manda LEAVE
            return False, "o host não respondeu ao JOIN"
        if resposta["type"] == "ERROR":
            codigo = resposta.get("code")
            return False, "o host respondeu ERROR " + str(codigo)
        if resposta["type"] == "JOIN_ERR":
            motivo = resposta.get("reason")
            if aplicado:
                return True, "você já estava nessa partida"
            log.info("JOIN_ERR %s from %s", motivo, conn.peer_id)
            if reafirmar and mesma_partida() and motivo in ("unknown_game", "game_finished"):
                game_log.info("A partida %s acabou enquanto a conexão com o host era trocada", self.game_id)
                self._reset()
            texto = f"entrada recusada: {MOTIVOS.get(motivo, motivo)} ({motivo})"
            if desfeito:
                texto += ". O host ainda te contava como jogador; pedimos para ele te tirar. Mande /join de novo"
            return False, texto
        if not aplicado:
            # entramos em outra partida enquanto esperávamos: desfaz
            conn.send(build("LEAVE", src=self.my_id, dst=conn.peer_id, game_id=resposta["game_id"]))
            return False, "você já estava em outra partida"
        return True, ""

    def _entrar(self, host_id: str, resposta: dict, memoria: dict | None) -> None:
        """Aplica um JOIN_OK: IDLE -> JOINED (spec: Máquina de estados, Jogador)."""
        rejoin = resposta.get("rejoin") is True
        self.state = JOINED
        self.host_id = host_id
        self.game_id = resposta["game_id"]
        self.players = [p for p in resposta["players"] if isinstance(p, str)]
        self.last_seq = 0
        if rejoin and memoria and memoria.get("game_id") == self.game_id:
            # [DECISÃO 6] no rejoin o host não manda GAME_START: usamos o que guardamos antes da queda
            self.word_hash = memoria.get("word_hash")
            self.word_length = memoria.get("word_length")
            self.lives_initial = memoria.get("lives_initial")
            self.turn_timeout = memoria.get("turn_timeout") or self.default_turn_timeout
        log.info("JOIN_OK %s rejoin=%s players=%s", self.game_id, "true" if rejoin else "false",
                 ",".join(self.players))
        if rejoin:
            game_log.info("Você voltou para a partida %s (rejoin). Esperando o estado atual do host.", self.game_id)
        else:
            game_log.info("Você entrou na partida %s. Esperando o host dar /start.", self.game_id)

    def on_late_join_ok(self, conn, msg: dict) -> None:
        """JOIN_OK que chegou depois do timeout: o host nos colocou na partida, mas já desistimos.

        [ROBUSTEZ] mandamos LEAVE para o host não ficar esperando um jogador fantasma.
        """
        if self.state != IDLE and conn.peer_id == self.host_id and msg["game_id"] == self.game_id:
            return
        log.info("JOIN_OK atrasado de %s; mandando LEAVE para desfazer", conn.peer_id)
        conn.send(build("LEAVE", src=self.my_id, dst=conn.peer_id, game_id=msg["game_id"]))

    async def leave(self, timeout: float = 2.0) -> tuple[bool, str]:
        """/leave (e também o /quit de quem é jogador): manda LEAVE e espera LEAVE_OK.

        [REQUISITO] (spec: BYE / BYE_OK) jogador que vai encerrar manda LEAVE antes do BYE.
        """
        if self.state == IDLE:
            return False, "você não está em nenhuma partida"
        host, game_id = self.host_id, self.game_id
        self._reset()
        self.rejoin_memory = None
        conn = self.net.get(host)
        if conn is None:
            return True, "você saiu da partida"
        resposta = await self.router.request(conn, build("LEAVE", src=self.my_id, dst=host, game_id=game_id),
                                             {"LEAVE_OK"}, timeout)
        if resposta is not None and resposta.get("type") == "LEAVE_OK":
            log.info("LEAVE_OK de %s", host)
        else:
            log.info("Sem LEAVE_OK de %s; saindo mesmo assim", host)
        game_log.info("Você saiu da partida %s", game_id)
        return True, "você saiu da partida"

    # ----- mensagens do host -------------------------------------------------

    def _da_minha_partida(self, conn, msg: dict) -> bool:
        return self.state != IDLE and conn.peer_id == self.host_id and msg.get("game_id") == self.game_id

    def _fora_de_contexto(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: Envelope comum, "contexto inválido") mensagem de partida
        em que não estamos: ERROR invalid_state."""
        tipo, jogo = msg.get("type"), msg.get("game_id")
        self.router.send_error(conn, msg, ERR_INVALID_STATE, f"{tipo} da partida {jogo}, mas não estamos nela")

    def on_game_start(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: GAME_START) guarda ordem, vidas, tamanho e word_hash."""
        if not self._da_minha_partida(conn, msg):
            self._fora_de_contexto(conn, msg)
            if self.state == IDLE:
                # [DECISÃO 6] o host acha que estamos na partida dele (ex.: JOIN_OK perdido):
                # além do ERROR, o LEAVE nos tira do rodízio dele
                log.info("GAME_START de %s sem estarmos na partida; mandando LEAVE", conn.peer_id)
                conn.send(build("LEAVE", src=self.my_id, dst=conn.peer_id, game_id=msg["game_id"]))
            return
        self.players = [p for p in msg["players"] if isinstance(p, str)]
        self.lives_initial = msg["lives"]
        self.lives = msg["lives"]
        self.word_length = msg["word_length"]
        self.word_hash = msg["word_hash"].lower()
        if isinstance(msg.get("turn_timeout"), int):
            self.turn_timeout = msg["turn_timeout"]
        log.info("GAME_START %s players=%s lives=%d word_length=%d", self.game_id, ",".join(self.players),
                 self.lives, self.word_length)
        game_log.info("A partida começou! %d letras, %d vidas. Ordem dos turnos: %s",
                      self.word_length, self.lives, ", ".join(self.players))

    def on_state(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: STATE) aplica o estado do host, descartando seq velho."""
        if not self._da_minha_partida(conn, msg):
            self._fora_de_contexto(conn, msg)
            return
        seq = msg["seq"]
        if seq <= self.last_seq:
            # [REQUISITO] (spec: Tratamento de falhas, "STATE fora de ordem") descarta e registra DEBUG
            log.debug("STATE seq=%d ignored (already at seq=%d)", seq, self.last_seq)
            return
        novo_lance = msg.get("last_guess") != self.last_guess or msg.get("turn") != self.turn
        self.last_seq = seq
        self.masked = msg["masked"]
        self.wrong = [str(x) for x in msg["wrong_letters"]]
        self.lives = msg["lives"]
        self.turn = msg.get("turn")
        self.players = [p for p in msg["players"] if isinstance(p, str)]
        lance = msg.get("last_guess")
        self.last_guess = lance
        if self.lives_initial is None:
            self.lives_initial = max(self.lives, 1)
        if self.word_length is None:
            self.word_length = len(self.masked)
        if novo_lance:
            self.turn_started_at = time.monotonic()
        self.state = PLAYING

        minha_vez = self.turn == self.my_id
        log.info("STATE seq=%d applied: %s lives=%d turn=%s%s", seq, self.masked, self.lives, self.turn,
                 " (você)" if minha_vez else "")
        if novo_lance and isinstance(lance, dict):
            game_log.info(_descrever_lance(lance))
        erradas = " ".join(self.wrong) or "-"
        game_log.info("%s   vidas %d/%d   erradas: %s   vez de: %s", visual.spaced(self.masked), self.lives,
                      self.lives_initial, erradas, self.turn)
        if minha_vez and novo_lance:
            game_log.info("Sua vez! /guess <letra> ou /word <palavra> (%d s)", self.turn_timeout)

    def on_game_over(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: GAME_OVER) confere sha256(word) com o word_hash do GAME_START."""
        if not self._da_minha_partida(conn, msg):
            self._fora_de_contexto(conn, msg)
            return
        resultado = msg["result"]
        palavra = msg.get("word")
        vencedor = msg.get("winner")
        if not isinstance(palavra, str):
            # [REQUISITO] (spec: GAME_OVER) sem a palavra não dá para conferir o hash,
            # que a spec manda conferir: isso vai para o log como WARNING
            conferencia = "hash not verifiable (no word in GAME_OVER)"
            if self.word_hash:
                log.warning("GAME_OVER sem o campo word: não deu para conferir o word_hash do GAME_START")
        elif self.word_hash:
            if word_hash(palavra) == self.word_hash:
                conferencia = "hash OK"
            else:
                conferencia = "HASH MISMATCH"
                log.warning("host cheated: hash mismatch (GAME_START trouxe %s, mas sha256(%s) = %s)",
                            self.word_hash, palavra, word_hash(palavra))
        else:
            # [DECISÃO 6] entrou por rejoin sem GAME_START, ou a partida foi cancelada antes de começar
            conferencia = "hash not verifiable (no GAME_START)"
        log.info("GAME_OVER %s word=%s winner=%s — %s", resultado, palavra, vencedor or "null", conferencia)
        if resultado == "WON":
            game_log.info("Fim de jogo: VITÓRIA! A palavra era %s. Quem completou: %s", palavra, vencedor)
        elif resultado == "LOST":
            game_log.info("Fim de jogo: derrota, as vidas acabaram. A palavra era %s", palavra)
        else:
            motivo = msg.get("reason") or "-"
            game_log.info("Fim de jogo: partida abortada (%s). A palavra era %s", motivo, palavra)
        pontos = msg.get("scores")
        if isinstance(pontos, dict) and pontos:
            game_log.info("Placar: %s", ", ".join(f"{p}={n}" for p, n in pontos.items()))
        self._reset()
        self.rejoin_memory = None

    def on_chat(self, conn, msg: dict) -> None:
        """[BÔNUS] fala de alguém da partida, repassada pelo host."""
        autor = clean_text(str(msg.get("from") or conn.peer_id), 64)
        texto = clean_text(msg["text"], CHAT_MAX_LEN)
        if texto:
            chat_log.info("<%s> %s", autor, texto)

    # ----- quedas e reconexões -----------------------------------------------

    def on_peer_down(self, peer_id: str, motivo: str, graceful: bool = False) -> None:
        """[REQUISITO] (spec: Tratamento de falhas, "Host cai") encerra localmente e volta a IDLE.

        Não tenta assumir o papel de host (comportamento mínimo da spec).
        """
        if self.state == IDLE or peer_id != self.host_id:
            return
        log.warning("Host %s unreachable — game aborted", peer_id)
        game_log.warning("Host %s unreachable — game aborted", peer_id)
        if not graceful:
            # [REQUISITO] (spec: Tratamento de falhas, "Jogador volta") se a conexão
            # voltar, reenviamos JOIN. Guardamos o hash para ainda poder conferir.
            self.rejoin_memory = {"host": self.host_id, "game_id": self.game_id, "word_hash": self.word_hash,
                                  "word_length": self.word_length, "lives_initial": self.lives_initial,
                                  "turn_timeout": self.turn_timeout, "until": time.monotonic() + REJOIN_JANELA}
        self._reset()

    def on_connection_up(self, peer_id: str) -> None:
        """Uma conexão com o peer ficou ativa (nova, ou trocada por outra no desempate)."""
        conn = self.net.get(peer_id)
        if conn is None:
            return

        if self.state != IDLE and peer_id == self.host_id:
            # [ROBUSTEZ] a conexão com o host foi TROCADA no meio da partida (ex.: a rede
            # caiu e voltou rápido, e o host reconectou antes de percebermos a queda).
            # O host pode ter nos tirado da partida sem a gente saber, e aí nunca mais
            # receberíamos STATE. Reafirmamos com um JOIN: se ainda estamos no rodízio,
            # o host só devolve o STATE corrente; se tinha nos tirado, nos põe de volta.
            log.info("Conexão com o host %s foi trocada; reafirmando a participação com JOIN", peer_id)
            self._agendar(self._mandar_join(conn, self.game_id, memoria=None, reafirmar=True))
            return

        memoria = self.rejoin_memory
        if memoria is None or peer_id != memoria["host"] or self.state != IDLE:
            return
        if time.monotonic() > memoria["until"] or (self.is_hosting is not None and self.is_hosting()):
            self.rejoin_memory = None
            return
        self.rejoin_memory = None
        # [REQUISITO] (spec: Tratamento de falhas, "Jogador volta") reenvia JOIN ao reconectar
        log.info("Reconectado a %s: reenviando JOIN para voltar à partida %s", peer_id, memoria["game_id"])
        self._agendar(self._mandar_join(conn, memoria["game_id"], memoria=memoria))

    def _agendar(self, corrotina) -> None:
        """Roda em segundo plano, guardando a referência (senão o coletor de lixo pode matar a tarefa)."""
        tarefa = asyncio.ensure_future(corrotina)
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)

    # ----- jogadas -----------------------------------------------------------

    async def guess(self, letra: str | None = None, palavra: str | None = None) -> tuple[bool, str]:
        """/guess <letra> e /word <palavra>.

        Não bloqueamos aqui letra repetida nem jogada fora da vez: quem decide é
        o host, e o GUESS_RESULT com o motivo é o que a spec testa (cenários 4 e 5).
        """
        if self.state != PLAYING:
            return False, "você não está jogando uma partida em andamento"
        conn = self.net.get(self.host_id)
        if conn is None:
            return False, "sem conexão com o host"
        campos = {"letter": normalize(letra)} if letra is not None else {"word": normalize(palavra or "")}
        pedido = build("GUESS", src=self.my_id, dst=self.host_id, game_id=self.game_id, **campos)
        resposta = await self.router.request(conn, pedido, {"GUESS_RESULT"}, 5.0)
        if resposta is None:
            return False, "o host não respondeu ao palpite"
        if resposta["type"] == "ERROR":
            codigo = resposta.get("code")
            return False, "o host respondeu ERROR " + str(codigo)
        if resposta.get("accepted"):
            log.info("GUESS_RESULT accepted correct=%s", "true" if resposta.get("correct") else "false")
            return True, "acertou!" if resposta.get("correct") else "errou."
        motivo = resposta.get("reason")
        log.info("GUESS_RESULT rejected reason=%s", motivo)
        return False, f"jogada recusada: {MOTIVOS.get(motivo, motivo)} ({motivo})"

    def say(self, texto_bruto: str) -> tuple[bool, str]:
        """[BÔNUS] /say: manda a fala para o host, que repassa aos outros jogadores."""
        if self.state == IDLE:
            return False, "o chat só funciona dentro de uma partida"
        conn = self.net.get(self.host_id)
        if conn is None:
            return False, "sem conexão com o host"
        if not conn.has_feature(FEATURE_CHAT) or conn.chat_disabled:
            return False, "o host não suporta chat (não anunciou a feature chat)"
        texto = clean_text(texto_bruto, CHAT_MAX_LEN)
        if not texto:
            return False, "mensagem vazia"
        conn.send(build("CHAT", src=self.my_id, dst=self.host_id, game_id=self.game_id, text=texto))
        chat_log.info("<%s> %s", self.my_id, texto)   # o host não devolve a fala para o autor
        return True, ""

    # ----- exibição ----------------------------------------------------------

    def status_lines(self) -> list[str]:
        """Linhas do /status visto pelo jogador (formato mínimo da spec, seção Interface)."""
        if self.state == IDLE:
            return []
        if self.state == JOINED:
            jogadores = ", ".join(self.players)
            return [f"{self.game_id}  (host: {self.host_id})  status: OPEN (aguardando /start)",
                    f"Jogadores: {jogadores}"]
        restantes = ""
        if self.turn_started_at is not None:
            falta = max(0, int(self.turn_timeout - (time.monotonic() - self.turn_started_at)))
            restantes = f"  — {falta} s restantes"
        voce = " (você)" if self.turn == self.my_id else ""
        palavra = visual.spaced(self.masked or "")
        erradas = " ".join(self.wrong) or "-"
        jogadores = ", ".join(self.players)
        linhas = [f"{self.game_id}  (host: {self.host_id})  status: RUNNING",
                  f"Palavra: {palavra}     Vidas: {self.lives} / {self.lives_initial}     Erradas: {erradas}",
                  f"Jogadores: {jogadores}   Vez de: {self.turn}{voce}{restantes}"]
        linhas += visual.gallows(self.lives or 0, self.lives_initial or 0)
        return linhas


def _jogo_valido(jogo: object) -> bool:
    """Confere a forma de uma entrada do GAME_LIST_OK antes de usar."""
    if not isinstance(jogo, dict):
        return False
    return (isinstance(jogo.get("game_id"), str) and isinstance(jogo.get("host"), str)
            and isinstance(jogo.get("status"), str) and isinstance(jogo.get("players"), list))


def _descrever_lance(lance: dict) -> str:
    """Texto do último lance do STATE (last_guess)."""
    quem = lance.get("player")
    if lance.get("timeout"):
        return f"{quem} demorou demais e perdeu a vez (timeout)"
    acerto = "acertou!" if lance.get("correct") else "errou."
    if "letter" in lance:
        letra = lance.get("letter")
        return f"{quem} chutou a letra {letra}: {acerto}"
    chute = lance.get("word")
    return f"{quem} chutou a palavra {chute}: {acerto}"
