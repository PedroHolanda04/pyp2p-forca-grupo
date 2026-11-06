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
rendezvous_connection.py: conversa com o servidor Rendezvous (REGISTER,
DISCOVER e UNREGISTER).

O que faz:
    Cada comando abre uma conexão TCP nova, manda uma linha JSON, lê uma linha
    de resposta e fecha. É o modelo do servidor: ele aceita exatamente um
    comando por conexão e fecha depois de responder.

Onde entra no fluxo:
    O p2p_client.py chama register() ao ligar e a cada metade do TTL (refresh),
    discover() a cada discover_interval segundos e unregister() no /quit.

Conceitos de Redes:
    - ponto de encontro (rendezvous): peers que não se conhecem descobrem os
      endereços uns dos outros por um servidor conhecido;
    - o servidor anota o IP de ORIGEM da conexão (o que ele "vê"), não um IP
      declarado pelo peer. Atrás de NAT, esse é o IP público do roteador. A
      resposta do REGISTER é o único jeito de o peer saber o próprio IP público;
    - registro com prazo (TTL, soft-state): se o peer some sem UNREGISTER, o
      registro expira sozinho.

Analogia Minecraft/Hamachi:
    O Rendezvous é o servidor de mediação do Hamachi, só que bem mais simples:
    registra e lista, sem túnel, sem relay e sem avisar ninguém quando um
    membro entra ou sai (por isso o DISCOVER é periódico). Na prática da
    infância, o "rendezvous" era o MSN: a gente mandava "25.x.x.x:porta" para o
    amigo entrar.

Categoria predominante: [REQUISITO] (spec: Protocolo Peer–Rendezvous)
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
import time
from collections import deque

log = logging.getLogger("RDV")

LIMITE_RESPOSTA = 1 << 20   # 1 MiB: o DISCOVER sem namespace pode listar muita gente


class RdvError(Exception):
    """Falha numa operação com o Rendezvous. message traz o código do servidor quando houver."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def parse_block_seconds(message: str) -> int | None:
    """Lê quantos segundos faltam para o servidor liberar o IP bloqueado.

    Exemplo de mensagem do servidor (spec: Proteção contra abusos):
    "Connection from 203.0.113.42:40046 has been blocked ... lifted in 59 seconds."
    """
    achado = re.search(r"lifted in (\d+) seconds", message)
    return int(achado.group(1)) if achado else None


def first_line(dados: bytes) -> bytes:
    """Primeira linha da resposta (o servidor responde uma linha e fecha)."""
    return dados.split(b"\n", 1)[0].strip()


class RendezvousClient:
    """Cliente do Rendezvous. Uma conexão TCP nova por comando."""

    def __init__(self, host: str, port: int, *, bind_ip: str | None = None, timeout: float = 5.0,
                 max_per_minute: int = 40, clock=time.monotonic) -> None:
        self.host = host
        self.port = port
        self.bind_ip = bind_ip
        self.timeout = timeout
        self.max_per_minute = max_per_minute
        self._clock = clock
        self._enviadas: deque[float] = deque()   # instantes das últimas requisições
        self.blocked_until = 0.0

    # ----- limitador ---------------------------------------------------------

    def _checar_cota(self, essencial: bool) -> None:
        """[ROBUSTEZ] (spec: Proteção contra abusos) o servidor aceita 50
        requisições por minuto por IP e bloqueia o IP por 1 minuto se passar.

        Contamos as nossas e paramos antes (40/min por padrão). Atrás de NAT,
        todo mundo da mesma rede divide o mesmo IP público e a mesma cota, então
        um bug de laço sem espera bloquearia também os colegas.
        O UNREGISTER do /quit é essencial: passa mesmo com a cota cheia.
        """
        agora = self._clock()
        while self._enviadas and self._enviadas[0] < agora - 60:
            self._enviadas.popleft()
        if essencial:
            return
        if agora < self.blocked_until:
            falta = int(self.blocked_until - agora) + 1
            raise RdvError(f"IP bloqueado pelo Rendezvous por excesso de requisições; libera em ~{falta} s")
        if len(self._enviadas) >= self.max_per_minute:
            raise RdvError(f"limite local de {self.max_per_minute} requisições/min atingido; tente daqui a pouco")

    # ----- uma requisição ----------------------------------------------------

    async def _request(self, payload: dict, *, essencial: bool = False) -> dict:
        """Abre a conexão, manda uma linha, lê a resposta e fecha (um comando por conexão)."""
        self._checar_cota(essencial)
        self._enviadas.append(self._clock())
        linha = json.dumps(payload, separators=(",", ":")) + "\n"
        log.debug("→ %s:%d %s", self.host, self.port, linha.strip())

        local = (self.bind_ip, 0) if self.bind_ip else None
        try:
            # IPv4: o servidor do professor só escuta em IPv4 (socket AF_INET), e o
            # nosso PeerServer também. Assim o IP registrado é sempre IPv4.
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port, local_addr=local, family=socket.AF_INET),
                self.timeout)
        except (OSError, asyncio.TimeoutError) as exc:
            raise RdvError(f"não consegui conectar em {self.host}:{self.port}: {exc!r}") from exc

        try:
            writer.write(linha.encode("utf-8"))
            await asyncio.wait_for(writer.drain(), self.timeout)
            dados = await asyncio.wait_for(self._ler_resposta(reader), self.timeout)
        except (OSError, asyncio.TimeoutError) as exc:
            raise RdvError(f"falha conversando com o Rendezvous: {exc!r}") from exc
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 1.0)
            except (OSError, asyncio.TimeoutError):
                pass

        resposta_bruta = first_line(dados)
        log.debug("← %s:%d %s", self.host, self.port, resposta_bruta.decode("utf-8", errors="replace"))
        if not resposta_bruta:
            # [ROBUSTEZ] no código do servidor (rendezvous.py do professor, commit
            # 0fbdb32, linhas 106-116), a conexão que ESTOURA o limite de taxa é
            # fechada sem mensagem; só as seguintes, durante o bloqueio, recebem o
            # erro descrito na spec. Resposta vazia, então, é bloqueio provável.
            self.blocked_until = self._clock() + 60
            raise RdvError("resposta vazia: o servidor fechou sem responder (provável bloqueio por "
                           "limite de taxa, 50 req/min por IP)")
        try:
            resposta = json.loads(resposta_bruta.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RdvError(f"resposta não é JSON: {resposta_bruta[:200]!r}") from exc
        if not isinstance(resposta, dict):
            raise RdvError("resposta do Rendezvous não é um objeto JSON")

        if resposta.get("status") != "OK":
            mensagem = str(resposta.get("message", "erro sem mensagem"))
            segundos = parse_block_seconds(mensagem)
            if segundos is not None:
                self.blocked_until = self._clock() + segundos + 1
                log.warning("Rendezvous bloqueou este IP por excesso de requisições (50/min por IP; "
                            "atrás de NAT a cota é dividida com a rede toda). Libera em %d s.", segundos)
            raise RdvError(mensagem)
        return resposta

    async def _ler_resposta(self, reader: asyncio.StreamReader) -> bytes:
        """Lê até o primeiro "\\n" ou até o servidor fechar (EOF)."""
        dados = b""
        while b"\n" not in dados:
            pedaco = await reader.read(65536)
            if not pedaco:
                break
            dados += pedaco
            if len(dados) > LIMITE_RESPOSTA:
                raise RdvError("resposta do Rendezvous grande demais")
        return dados

    # ----- comandos ----------------------------------------------------------

    async def register(self, namespace: str, name: str, port: int, ttl: int) -> dict:
        """REGISTER: registra ou renova o registro (refresh é o mesmo comando).

        [REQUISITO] (spec: REGISTER) a resposta traz o IP que o servidor
        observou, que é o IP público deste peer.
        """
        resposta = await self._request({"type": "REGISTER", "namespace": namespace, "name": name,
                                         "port": port, "ttl": ttl})
        if not isinstance(resposta.get("ip"), str):
            raise RdvError(f"resposta de REGISTER sem ip: {resposta}")
        if not isinstance(resposta.get("ttl"), int) or isinstance(resposta.get("ttl"), bool):
            resposta["ttl"] = ttl   # [ROBUSTEZ] sem ttl na resposta: vale o que pedimos
        return resposta

    async def discover(self, namespace: str | None = None) -> list[dict]:
        """DISCOVER: lista os peers (de um namespace, ou de todos se namespace=None).

        [REQUISITO] (spec: DISCOVER) só é atendido se este IP tiver registro
        válido; a lista inclui o próprio peer (quem filtra é a PeerTable).
        """
        pedido: dict = {"type": "DISCOVER"}
        if namespace is not None:
            pedido["namespace"] = namespace
        resposta = await self._request(pedido)
        peers = resposta.get("peers")
        if not isinstance(peers, list):
            raise RdvError("resposta de DISCOVER sem a lista peers")
        return [p for p in peers if isinstance(p, dict)]

    async def unregister(self, namespace: str, name: str, port: int) -> None:
        """UNREGISTER no encerramento limpo.

        [ROBUSTEZ] mandamos SEMPRE name e port. Sem name, o servidor apaga
        TODOS os registros do mesmo IP naquele namespace (peer_db.py do
        professor, remove_peer): atrás de NAT, isso derrubaria colegas da mesma
        rede.
        """
        await self._request({"type": "UNREGISTER", "namespace": namespace, "name": name, "port": port},
                            essencial=True)
