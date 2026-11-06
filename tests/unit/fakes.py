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
fakes.py: peças falsas para testar a lógica sem rede.

- FakeConn imita uma PeerConnection: mesma interface (peer_id, direction,
  opened_by, features, send, close...), mas em vez de socket guarda o que foi
  enviado numa lista e, se estiver ligada a outra FakeConn, entrega a mensagem
  do outro lado.
- Rede liga vários P2PForcaApp em memória, como se o TCP e o HELLO já tivessem
  acontecido, e entrega as mensagens em ordem.
- FakeRendezvous imita o servidor Rendezvous e anota cada chamada (para
  conferir a ordem do /quit).

Toda mensagem passa por json.dumps/json.loads, então o que não for
serializável quebra aqui do mesmo jeito que quebraria na rede.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict, deque


class FakeConn:
    """Conexão falsa com a mesma interface da PeerConnection."""

    def __init__(self, my_id: str, peer_id: str, *, direction: str = "outbound", opened_by: str | None = None,
                 features=("hangman", "chat")) -> None:
        self.my_id = my_id
        self.peer_id = peer_id
        self.direction = direction
        self.opened_by = opened_by or (my_id if direction == "outbound" else peer_id)
        self.features = set(features)
        self.via = "teste"
        self.remote_addr = ("10.0.0.1", 9999)
        self.established_at = time.monotonic()
        self.closed = False
        self.close_reason = None
        self.unanswered_pings = 0
        self.next_ping_at = 0.0
        self.ping_sent_at: dict = {}
        self.rtt_samples: deque = deque(maxlen=10)
        self.probes: dict = {}
        self.chat_disabled = False
        self.recent_sent: OrderedDict = OrderedDict()
        self.sent: list[dict] = []
        self.par: FakeConn | None = None
        self.rede: Rede | None = None
        self.on_message = None
        self.on_closed = None

    def has_feature(self, nome: str) -> bool:
        return nome in self.features

    @property
    def rtt_avg(self):
        return sum(self.rtt_samples) / len(self.rtt_samples) if self.rtt_samples else None

    def describe_addr(self) -> str:
        return "10.0.0.1:9999"

    def send(self, msg: dict) -> bool:
        if self.closed:
            return False
        copia = json.loads(json.dumps(msg))
        self.sent.append(copia)
        if isinstance(copia.get("msg_id"), str):
            self.recent_sent[copia["msg_id"]] = copia.get("type")
        if self.rede is not None and self.par is not None:
            self.rede.enfileirar(self.par, copia)
        return True

    def close(self, reason: str, *, flush: bool = True) -> None:
        if self.closed:
            return
        self.closed = True
        self.close_reason = reason
        for futuro in self.probes.values():
            if not futuro.done():
                futuro.set_result(False)
        if self.on_closed is not None:
            self.on_closed(self)
        # como o FIN do TCP: o outro lado percebe que a conexão fechou
        if self.rede is not None and self.par is not None and not self.par.closed:
            self.rede.fechar(self.par)

    async def wait_closed(self, timeout=None) -> None:
        return None

    def tipos(self) -> list[str]:
        return [m.get("type") for m in self.sent]

    def ultimos(self, tipo: str) -> list[dict]:
        return [m for m in self.sent if m.get("type") == tipo]


class Rede:
    """Liga apps em memória e entrega as mensagens na ordem em que foram enviadas."""

    def __init__(self) -> None:
        self.fila: deque = deque()
        self.conexoes: list[FakeConn] = []   # todas as que já existiram (o histórico fica mesmo depois de fechar)

    def historico(self, de: str, para: str) -> list[dict]:
        """Tudo que o peer `de` mandou para o peer `para`, em todas as conexões entre eles."""
        return [m for c in self.conexoes if c.my_id == de and c.peer_id == para for m in c.sent]

    def ligar(self, app_a, app_b, *, quem_abre: str | None = None):
        """Cria a conexão entre dois apps, como se o TCP e o HELLO/HELLO_OK já tivessem acontecido."""
        a, b = app_a.my_id, app_b.my_id
        abridor = quem_abre or a
        ca = FakeConn(a, b, direction="outbound" if abridor == a else "inbound", opened_by=abridor)
        cb = FakeConn(b, a, direction="outbound" if abridor == b else "inbound", opened_by=abridor)
        ca.par, cb.par = cb, ca
        ca.rede = cb.rede = self
        self.conexoes += [ca, cb]
        ca.on_message = app_a.router.handle
        cb.on_message = app_b.router.handle
        ca.on_closed = app_a.server._conexao_fechou
        cb.on_closed = app_b.server._conexao_fechou
        app_a.server.register(ca)
        app_b.server.register(cb)
        return ca, cb

    def enfileirar(self, destino: FakeConn, msg: dict) -> None:
        self.fila.append(("msg", destino, msg))

    def fechar(self, conn: FakeConn) -> None:
        self.fila.append(("fechar", conn, None))

    async def assentar(self, voltas: int = 400) -> None:
        """Entrega tudo que está na fila e dá vez às corrotinas até ficar tudo parado."""
        paradas = 0
        for _ in range(voltas):
            while self.fila:
                acao, conn, msg = self.fila.popleft()
                if acao == "msg":
                    if not conn.closed and conn.on_message is not None:
                        conn.on_message(conn, msg)
                else:
                    conn.close("socket fechado pelo outro lado", flush=False)
            await asyncio.sleep(0)
            if self.fila:
                paradas = 0
            else:
                paradas += 1
                if paradas >= 20:
                    return


class FakeRendezvous:
    """Rendezvous falso: responde como o servidor e anota as chamadas."""

    def __init__(self, ip: str = "200.0.0.1") -> None:
        self.ip = ip
        self.chamadas: list[tuple] = []
        self.peers: list[dict] = []
        self.falhar_discover: str | None = None

    async def register(self, namespace: str, name: str, port: int, ttl: int) -> dict:
        self.chamadas.append(("REGISTER", name, namespace, port))
        return {"status": "OK", "ttl": ttl, "ip": self.ip, "port": port}

    async def discover(self, namespace=None) -> list[dict]:
        self.chamadas.append(("DISCOVER", namespace))
        if self.falhar_discover:
            from rendezvous_connection import RdvError
            raise RdvError(self.falhar_discover)
        return list(self.peers)

    async def unregister(self, namespace: str, name: str, port: int) -> None:
        self.chamadas.append(("UNREGISTER", name, namespace, port))


class Relogio:
    """Relógio manual para testar tempo sem esperar de verdade."""

    def __init__(self, inicio: float = 1000.0) -> None:
        self.agora = inicio

    def __call__(self) -> float:
        return self.agora

    def andar(self, segundos: float) -> None:
        self.agora += segundos
