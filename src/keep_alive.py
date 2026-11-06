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
keep_alive.py: PING/PONG, medição de RTT e detecção de peer morto (STALE).

O que faz:
    - A cada ping_interval segundos manda PING em cada conexão (os DOIS lados
      mandam, cada um por conta própria).
    - Responde PONG a todo PING, repetindo o msg_id e o timestamp.
    - Mede o RTT: hora em que chegou o PONG menos a hora em que saiu o PING com
      o mesmo msg_id. Guarda os últimos 10 e mostra a média.
    - Depois de 3 PINGs seguidos sem PONG, marca a conexão como STALE e fecha.

Onde entra no fluxo:
    O p2p_client.py chama tick() uma vez por segundo. O message_router.py
    entrega PING e PONG aqui. Quando uma conexão fica STALE, o p2p_client.py é
    avisado e repassa ao jogo (game_host / game_player) e à PeerTable.

Conceitos de Redes:
    - detecção de falha por timeout: não dá para distinguir "morreu" de
      "está lento demais", então se define um limite (3 PINGs);
    - RTT (round-trip time) medido na aplicação;
    - por que precisa disso se o TCP já tem keepalive? O do TCP demora horas
      por padrão. E um processo travado (kill -STOP) continua com o socket
      aberto: o kernel até confirma os bytes, mas a aplicação não responde.
      Só um PING da aplicação percebe isso.
    - kill -9 é diferente: o kernel fecha os sockets do processo que morreu e
      manda FIN/RST, e o outro lado percebe na hora pelo "socket fechado", sem
      esperar os 3 PINGs.

Analogia Minecraft/Hamachi:
    O Minecraft faz parecido: o servidor manda Keep Alive com um id, o cliente
    devolve o mesmo id, e se a resposta não vem em alguns segundos (o limite
    mudou entre versões, na casa de 15 a 30 s) o jogador cai com "Timed out".
    As barrinhas de ping do TAB saem dessa medição.

Categoria predominante: [REQUISITO] (spec: PING / PONG)
"""
from __future__ import annotations

import asyncio
import logging
import time

from protocol import build, now_iso

log = logging.getLogger("KeepAlive")


class KeepAlive:
    """Manda PING periódico em cada conexão e detecta conexões mortas."""

    def __init__(self, server, *, interval: float, miss_limit: int, on_stale, clock=time.monotonic) -> None:
        self.server = server          # PeerServer (ou um falso nos testes): tem .all()
        self.interval = interval
        self.miss_limit = miss_limit
        self.on_stale = on_stale      # chamado com a conexão que ficou STALE
        self._clock = clock

    def tick(self) -> None:
        """Roda uma vez por segundo: manda os PINGs que venceram e detecta STALE.

        [REQUISITO] (spec: PING / PONG) após 3 PINGs consecutivos sem PONG, o
        peer é marcado STALE, a conexão é fechada e a reconexão é acionada.
        """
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
                log.warning("%s missed %d PINGs — marking STALE", conn.peer_id, conn.unanswered_pings)
                self.on_stale(conn)
                continue
            self._mandar_ping(conn, agora)
            conn.next_ping_at = agora + self.interval

    def _mandar_ping(self, conn, agora: float) -> str:
        # PING é mensagem de conexão: sem src/dst, com timestamp (spec: Envelope comum)
        ping = build("PING", timestamp=True)
        conn.ping_sent_at[ping["msg_id"]] = agora
        while len(conn.ping_sent_at) > self.miss_limit + 5:   # não deixa crescer sem fim
            conn.ping_sent_at.pop(next(iter(conn.ping_sent_at)))
        conn.unanswered_pings += 1
        conn.send(ping)
        return ping["msg_id"]

    def on_ping(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: PING / PONG) o PONG repete o msg_id e o timestamp do PING.

        Repetir o timestamp deixa o outro lado calcular o RTT sem guardar
        estado. Nós guardamos a hora de envio pelo msg_id, que é o que a spec
        pede ("casado por msg_id").
        """
        pong = build("PONG", msg_id=msg.get("msg_id") if isinstance(msg.get("msg_id"), str) else None,
                     timestamp=False)
        pong["timestamp"] = msg.get("timestamp") if isinstance(msg.get("timestamp"), str) else now_iso()
        conn.send(pong)

    def on_pong(self, conn, msg: dict) -> None:
        # [ROBUSTEZ] qualquer PONG prova que o outro lado está vivo, então zera a
        # contagem mesmo se o msg_id não casar (outra implementação pode errar o eco).
        # O RTT só é medido quando o msg_id casa com um PING nosso.
        conn.unanswered_pings = 0
        msg_id = msg.get("msg_id")
        enviado = conn.ping_sent_at.pop(msg_id, None) if isinstance(msg_id, str) else None
        if enviado is None:
            log.debug("PONG de %s sem PING correspondente (atrasado); sem medir RTT", conn.peer_id)
            return
        rtt_ms = (self._clock() - enviado) * 1000.0
        conn.rtt_samples.append(rtt_ms)
        # [REQUISITO] (spec: Gerenciamento de Conexões) RTT por conexão, média móvel dos últimos 10.
        # Em INFO, como no exemplo de log da spec ("[KeepAlive] bob@CIC RTT=41.7 ms (avg 43.2 ms)").
        log.info("%s RTT=%.1f ms (avg %.1f ms)", conn.peer_id, rtt_ms, conn.rtt_avg)
        futuro = conn.probes.pop(msg_id, None)
        if futuro is not None and not futuro.done():
            futuro.set_result(True)

    async def probe(self, conn, timeout: float) -> bool:
        """[ROBUSTEZ] PING avulso para saber se uma conexão ainda responde.

        Usado no desempate de conexões duplicadas (peer_connection.py).
        """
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
