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
import time

from protocol import build, now_iso

log = logging.getLogger("KeepAlive")


class KeepAlive:
    """Manda PING periódico em cada conexão e detecta conexões mortas."""

    def __init__(self, server, *, interval: float, miss_limit: int, on_stale, clock=time.monotonic) -> None:
        self.server = server
        self.interval = interval
        self.miss_limit = miss_limit
        self.on_stale = on_stale      # chamado com a conexão que ficou STALE
        self._clock = clock

    def tick(self) -> None:
        """Roda uma vez por segundo: manda os PINGs que venceram e detecta STALE."""
        agora = self._clock()
        for conn in self.server.all():
            if conn.closed:
                continue
            if conn.next_ping_at == 0.0:
                # primeiro PING um intervalo depois de conectar
                conn.next_ping_at = agora + self.interval
                continue
            if agora < conn.next_ping_at:
                continue
            if conn.unanswered_pings >= self.miss_limit:
                # vários PINGs seguidos sem resposta: a conexão provavelmente morreu
                log.warning("%s missed %d PINGs — marking STALE", conn.peer_id, conn.unanswered_pings)
                self.on_stale(conn)
                continue
            self._mandar_ping(conn, agora)
            conn.next_ping_at = agora + self.interval

    def _mandar_ping(self, conn, agora: float) -> str:
        # PING é mensagem de conexão: sem src/dst, com timestamp
        ping = build("PING", timestamp=True)
        conn.ping_sent_at[ping["msg_id"]] = agora
        while len(conn.ping_sent_at) > self.miss_limit + 5:   # não deixa crescer sem fim
            conn.ping_sent_at.pop(next(iter(conn.ping_sent_at)))
        conn.unanswered_pings += 1
        conn.send(ping)
        return ping["msg_id"]

    def on_ping(self, conn, msg: dict) -> None:
        """Devolve o mesmo timestamp para o outro peer medir o RTT dele"""
        pong = build("PONG", msg_id=msg.get("msg_id") if isinstance(msg.get("msg_id"), str) else None,
                     timestamp=False)
        pong["timestamp"] = msg.get("timestamp") if isinstance(msg.get("timestamp"), str) else now_iso()
        conn.send(pong)

    def on_pong(self, conn, msg: dict) -> None:
        conn.unanswered_pings = 0
        msg_id = msg.get("msg_id")
        enviado = conn.ping_sent_at.pop(msg_id, None) if isinstance(msg_id, str) else None
        if enviado is None:
            log.debug("PONG de %s sem PING correspondente (atrasado); sem medir RTT", conn.peer_id)
            return
        rtt_ms = (self._clock() - enviado) * 1000.0
        conn.rtt_samples.append(rtt_ms)
        log.info("%s RTT=%.1f ms (avg %.1f ms)", conn.peer_id, rtt_ms, conn.rtt_avg)
        futuro = conn.probes.pop(msg_id, None)
        if futuro is not None and not futuro.done():
            futuro.set_result(True)

    async def probe(self, conn, timeout: float) -> bool:
        """Manda um PING e espera o PONG; serve para desempatar conexões duplicadas."""
        if conn.closed:
            return False
        msg_id = self._mandar_ping(conn, self._clock())
        futuro = asyncio.get_running_loop().create_future()
        conn.probes[msg_id] = futuro
        try:
            return bool(await asyncio.wait_for(futuro, timeout))
        except asyncio.TimeoutError:
            return False
        finally:
            conn.probes.pop(msg_id, None)
