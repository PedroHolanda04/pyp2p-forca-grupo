# =============================================================================
# PyP2P-Forca - Jogo da Forca P2P
# Redes de Computadores - UnB - 2026/2 - Prof. Marcos F. Caetano
# Grupo: 6
# Integrantes:
#   Artur Kohara Guerra - matrícula 231025181
#   Bernardo Gomes Rodrigues - matrícula 231034190
#   Pedro do Nascimento Holanda - matrícula 232005998
# =============================================================================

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


    def handle(self, conn, msg: dict) -> None:
        """Ponto de entrada de toda mensagem recebida (já é um dict)."""
        tipo = msg.get("type")
        if not isinstance(tipo, str) or not tipo:
            self.send_error(conn, msg, ERR_BAD_REQUEST, "campo type ausente ou inválido")
            return
        tipo = tipo.upper()
        msg["type"] = tipo

        if ttl_invalido(msg):
            # ttl sempre 1: valor diferente indica tentativa de encaminhamento
            log.debug("Descartada (ttl=%r) de %s: %s", msg.get("ttl"), conn.peer_id, tipo)
            return

        if tipo == "ERROR":
            self._recebeu_erro(conn, msg)
            return

        if tipo not in KNOWN_TYPES:
            self.send_error(conn, msg, ERR_UNKNOWN_TYPE, f"tipo desconhecido: {tipo}")
            return

        problema = check_envelope(msg)
        if problema:
            self.send_error(conn, msg, ERR_BAD_REQUEST, problema)
            return

        if tipo not in CONNECTION_TYPES:
            dst = msg["dst"]
            if dst != self.my_id:
                self.send_error(conn, msg, ERR_NOT_FOR_ME, f"dst={dst} não é este peer ({self.my_id}); não há relay")
                return
            src = msg["src"]
            if src != conn.peer_id:
                self.send_error(conn, msg, ERR_BAD_REQUEST,
                                f"src={src} não confere com o peer desta conexão ({conn.peer_id})")
                return

        problema = check_fields(msg)
        if problema:
            self.send_error(conn, msg, ERR_BAD_REQUEST, problema)
            return

        # Respostas que alguém está esperando (PONG vai para o keep_alive)
        if tipo in RESPONSE_TYPES and tipo != "PONG":
            if not self._resolver(conn, msg):
                self._resposta_sem_dono(conn, msg)
            return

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
            self.app.on_chat(conn, msg)
        else:
            self.send_error(conn, msg, ERR_UNKNOWN_TYPE, f"tipo sem tratamento: {tipo}")

    async def request(self, conn, msg: dict, esperados: set[str], timeout: float, on_reply=None):
        """Manda msg e espera a resposta com o mesmo msg_id."""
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
        # só serve se o msg_id bater e a resposta vier da mesma conexão do pedido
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
        """Resposta que ninguém espera mais (chegou depois do timeout)."""
        if msg["type"] == "JOIN_OK" and self.player is not None:
            # um JOIN_OK atrasado pode ser o rejoin: deixa o player decidir
            self.player.on_late_join_ok(conn, msg)
            return
        log.debug("Resposta %s de %s sem pedido pendente (atrasada); ignorada", msg["type"], conn.peer_id)

    def connection_closed(self, conn) -> None:
        """A conexão caiu: quem esperava resposta por ela recebe None na hora."""
        for futuro, _esperados, conn_pedido, _ao_chegar in list(self._pendentes.values()):
            if conn_pedido is conn and not futuro.done():
                futuro.set_result(None)

    def send_error(self, conn, ref: dict | None, codigo: str, texto: str) -> None:
        """Manda ERROR para o peer."""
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
        if codigo == ERR_UNKNOWN_TYPE and isinstance(ref, str) and conn.recent_sent.get(ref) == "CHAT":
            # o par não entende CHAT: desliga o chat só para essa conexão
            conn.chat_disabled = True
            log.info("%s não entende CHAT; chat desligado para ele", conn.peer_id)
        # se era resposta a um pedido nosso, acorda quem esperava
        if isinstance(ref, str) and ref in self._pendentes:
            futuro, _esperados, conn_pedido, _ao_chegar = self._pendentes[ref]
            if conn_pedido.peer_id == conn.peer_id and not futuro.done():
                futuro.set_result(msg)
