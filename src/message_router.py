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
message_router.py: valida o envelope de cada mensagem recebida e entrega ao
módulo certo.

O que faz:
    Para cada mensagem que chega de um peer:
      1. confere o envelope (type, ttl, dst, src) e os campos do tipo;
      2. se for resposta que alguém está esperando (JOIN_OK, BYE_OK...), acorda
         quem esperava (casando pelo msg_id);
      3. senão, despacha pelo type: sessão (keep_alive / p2p_client), lobby e
         partida (game_host / game_player) e chat;
      4. responde ERROR quando a mensagem não pode ser processada.

Onde entra no fluxo:
    PeerConnection (peer_connection.py) chama handle() a cada linha recebida.
    Quem precisa mandar uma requisição e esperar a resposta chama request().

Conceitos de Redes:
    - roteamento de mensagens dentro da aplicação (demultiplexação pelo type);
    - correlação requisição/resposta pelo msg_id, como um número de sequência;
    - tolerância: aceitar com cuidado o que vem de fora (campos extras são
      ignorados), mas nunca responder ERROR com ERROR, para não criar laço.

Categoria predominante: [REQUISITO] (spec: Envelope comum, "Regras de processamento")
"""
from __future__ import annotations

import asyncio
import logging

from protocol import (
    CONNECTION_TYPES, ERR_BAD_REQUEST, ERR_INVALID_STATE, ERR_NOT_FOR_ME, ERR_UNKNOWN_TYPE, FEATURE_HANGMAN,
    GAME_TYPES, KNOWN_TYPES, LOBBY_TYPES, RESPONSE_TYPES, build, check_envelope, check_fields, ttl_invalido,
)

log = logging.getLogger("Router")


class MessageRouter:
    """Recebe as mensagens dos peers e despacha pelo campo type."""

    def __init__(self, my_id: str) -> None:
        self.my_id = my_id
        # msg_id -> (futuro, tipos de resposta esperados, conexão do pedido, função a rodar na chegada)
        self._pendentes: dict[str, tuple] = {}
        # Módulos que tratam as mensagens (ligados pelo p2p_client.py)
        self.keepalive = None
        self.host = None
        self.player = None
        self.app = None

    # ----- entrada -----------------------------------------------------------

    def handle(self, conn, msg: dict) -> None:
        """Ponto de entrada de toda mensagem recebida (já é um dict)."""
        tipo = msg.get("type")
        if not isinstance(tipo, str) or not tipo:
            self.send_error(conn, msg, ERR_BAD_REQUEST, "campo type ausente ou inválido")
            return
        tipo = tipo.upper()
        msg["type"] = tipo

        # [REQUISITO] (spec: Envelope comum) ttl é sempre 1; outro valor é descartado
        # sem resposta. ttl ausente cai no check_envelope mais abaixo (bad_request).
        if ttl_invalido(msg):
            log.debug("Descartada (ttl=%r) de %s: %s", msg.get("ttl"), conn.peer_id, tipo)
            return

        # [REQUISITO] (spec: ERROR) ERROR nunca gera contra-resposta
        if tipo == "ERROR":
            self._recebeu_erro(conn, msg)
            return

        # [REQUISITO] (spec: Envelope comum) tipo desconhecido: ERROR unknown_type e
        # a conexão continua aberta
        if tipo not in KNOWN_TYPES:
            self.send_error(conn, msg, ERR_UNKNOWN_TYPE, f"tipo desconhecido: {tipo}")
            return

        # [REQUISITO] (spec: Envelope comum) msg_id, ttl, src/dst e o timestamp do
        # PING/PONG são obrigatórios: faltou ou veio com tipo errado, ERROR bad_request
        problema = check_envelope(msg)
        if problema:
            self.send_error(conn, msg, ERR_BAD_REQUEST, problema)
            return

        if tipo not in CONNECTION_TYPES:
            # [REQUISITO] (spec: Envelope comum) dst diferente de mim: ERROR not_for_me,
            # porque não existe relay (ninguém repassa mensagem dos outros)
            dst = msg["dst"]
            if dst != self.my_id:
                self.send_error(conn, msg, ERR_NOT_FOR_ME, f"dst={dst} não é este peer ({self.my_id}); não há relay")
                return
            # [ROBUSTEZ] anti-falsificação: quem fala nesta conexão é quem se
            # apresentou no HELLO. Um peer não pode mandar GUESS dizendo ser outro.
            src = msg["src"]
            if src != conn.peer_id:
                self.send_error(conn, msg, ERR_BAD_REQUEST,
                                f"src={src} não confere com o peer desta conexão ({conn.peer_id})")
                return

        # [REQUISITO] (spec: Envelope comum) campo obrigatório ausente ou com tipo
        # errado: ERROR bad_request
        problema = check_fields(msg)
        if problema:
            self.send_error(conn, msg, ERR_BAD_REQUEST, problema)
            return

        # Respostas que alguém está esperando (PONG vai para o keep_alive)
        if tipo in RESPONSE_TYPES and tipo != "PONG":
            if not self._resolver(conn, msg):
                self._resposta_sem_dono(conn, msg)
            return

        # [REQUISITO] (spec: HELLO / HELLO_OK) quem não anunciou "hangman" nunca
        # recebe nem manda mensagem de lobby ou de partida
        if (tipo in LOBBY_TYPES or tipo in GAME_TYPES) and not conn.has_feature(FEATURE_HANGMAN):
            self.send_error(conn, msg, ERR_INVALID_STATE, "você não anunciou a feature hangman no HELLO")
            return

        self._despachar(conn, msg, tipo)

    def _despachar(self, conn, msg: dict, tipo: str) -> None:
        if tipo == "PING":
            self.keepalive.on_ping(conn, msg)
        elif tipo == "PONG":
            self.keepalive.on_pong(conn, msg)
        elif tipo == "HELLO":
            self.send_error(conn, msg, ERR_INVALID_STATE, "HELLO repetido depois do handshake")
        elif tipo == "BYE":
            self.app.on_bye(conn, msg)
        elif tipo == "GAME_LIST":
            self.host.on_game_list(conn, msg)
        elif tipo == "JOIN":
            self.host.on_join(conn, msg)
        elif tipo == "LEAVE":
            self.host.on_leave(conn, msg)
        elif tipo == "GUESS":
            self.host.on_guess(conn, msg)
        elif tipo == "GAME_START":
            self.player.on_game_start(conn, msg)
        elif tipo == "STATE":
            self.player.on_state(conn, msg)
        elif tipo == "GAME_OVER":
            self.player.on_game_over(conn, msg)
        elif tipo == "CHAT":
            self.app.on_chat(conn, msg)   # [BÔNUS] decide se somos o host ou o jogador
        else:
            self.send_error(conn, msg, ERR_UNKNOWN_TYPE, f"tipo sem tratamento: {tipo}")

    # ----- requisição e resposta ---------------------------------------------

    async def request(self, conn, msg: dict, esperados: set[str], timeout: float, on_reply=None):
        """Manda msg e espera a resposta com o mesmo msg_id.

        Devolve a resposta (dict), um ERROR que tenha voltado com ref_msg_id
        igual, ou None se der timeout ou a conexão cair.

        on_reply (opcional) roda NA HORA em que a resposta chega, antes de
        qualquer mensagem seguinte da mesma conexão. Por que isso importa: no
        rejoin o host manda JOIN_OK e logo depois o STATE, e as duas linhas
        costumam chegar no mesmo segmento TCP. Quem está esperando com await só
        volta a rodar depois que a leitura já entregou o STATE. Se o estado
        "entrei na partida" só mudasse depois do await, o STATE seria
        descartado. (Bug achado nos testes em memória.)
        """
        msg_id = msg["msg_id"]
        futuro = asyncio.get_running_loop().create_future()
        self._pendentes[msg_id] = (futuro, set(esperados) | {"ERROR"}, conn, on_reply)
        if not conn.send(msg):
            self._pendentes.pop(msg_id, None)
            return None
        try:
            return await asyncio.wait_for(futuro, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._pendentes.pop(msg_id, None)

    def _resolver(self, conn, msg: dict) -> bool:
        pendente = self._pendentes.get(msg.get("msg_id"))
        if pendente is None:
            return False
        futuro, esperados, conn_pedido, ao_chegar = pendente
        if msg["type"] not in esperados or conn_pedido.peer_id != conn.peer_id:
            return False
        if futuro.done():
            return True
        if ao_chegar is not None:
            try:
                ao_chegar(msg)
            except Exception:
                log.exception("Erro aplicando a resposta %s de %s", msg["type"], conn.peer_id)
        futuro.set_result(msg)
        return True

    def _resposta_sem_dono(self, conn, msg: dict) -> None:
        """Resposta que ninguém espera mais (chegou depois do timeout).

        [DECISÃO 1] não vira ERROR, porque é coisa normal de tempo de rede. O
        caso especial é um JOIN_OK atrasado: o host nos colocou na partida, mas
        já desistimos de esperar. O game_player manda LEAVE para desfazer.
        """
        if msg["type"] == "JOIN_OK" and self.player is not None:
            self.player.on_late_join_ok(conn, msg)
            return
        log.debug("Resposta %s de %s sem pedido pendente (atrasada); ignorada", msg["type"], conn.peer_id)

    def connection_closed(self, conn) -> None:
        """A conexão caiu: quem esperava resposta por ela recebe None na hora."""
        for futuro, _esperados, conn_pedido, _ao_chegar in list(self._pendentes.values()):
            if conn_pedido is conn and not futuro.done():
                futuro.set_result(None)

    # ----- erros -------------------------------------------------------------

    def send_error(self, conn, ref: dict | None, codigo: str, texto: str) -> None:
        """Manda ERROR para o peer (spec: ERROR, campos ref_msg_id, code e message).

        ref_msg_id só vai quando dá para identificar a mensagem que causou o erro.
        """
        extra = {}
        if isinstance(ref, dict) and isinstance(ref.get("msg_id"), str):
            extra["ref_msg_id"] = ref["msg_id"]
        erro = build("ERROR", src=self.my_id, dst=conn.peer_id, code=codigo, message=texto, **extra)
        conn.send(erro)
        log.warning("ERROR %s para %s: %s", codigo, conn.peer_id, texto)

    def _recebeu_erro(self, conn, msg: dict) -> None:
        codigo = msg.get("code")
        ref = msg.get("ref_msg_id")
        log.warning("ERROR recebido de %s: code=%s message=%s", conn.peer_id, codigo, msg.get("message"))
        # [BÔNUS] o peer anunciou "chat" mas não entende CHAT: paramos de mandar
        if codigo == ERR_UNKNOWN_TYPE and isinstance(ref, str) and conn.recent_sent.get(ref) == "CHAT":
            conn.chat_disabled = True
            log.info("%s não entende CHAT; chat desligado para ele", conn.peer_id)
        # se era resposta a um pedido nosso, acorda quem esperava
        if isinstance(ref, str) and ref in self._pendentes:
            futuro, _esperados, conn_pedido, _ao_chegar = self._pendentes[ref]
            if conn_pedido.peer_id == conn.peer_id and not futuro.done():
                futuro.set_result(msg)
