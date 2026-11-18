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
    """Lê quantos segundos faltam para o servidor liberar o IP bloqueado."""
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

    def _checar_cota(self, essencial: bool) -> None:
        agora = self._clock()
        while self._enviadas and self._enviadas[0] < agora - 60:
            self._enviadas.popleft()
        if essencial:
            return   # UNREGISTER pode sair mesmo estourando a cota
        if agora < self.blocked_until:
            falta = int(self.blocked_until - agora) + 1
            raise RdvError(f"IP bloqueado pelo Rendezvous por excesso de requisições; libera em ~{falta} s")
        if len(self._enviadas) >= self.max_per_minute:
            # cota local menor que a do servidor (50/min) para não chegar perto do bloqueio
            raise RdvError(f"limite local de {self.max_per_minute} requisições/min atingido; tente daqui a pouco")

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
            # servidor fechou sem responder: é o sinal dele de bloqueio por taxa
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

    async def register(self, namespace: str, name: str, port: int, ttl: int) -> dict:
        # o IP devolvido é o que o servidor viu; é esse que os outros vão discar
        resposta = await self._request({"type": "REGISTER", "namespace": namespace, "name": name,
                                         "port": port, "ttl": ttl})
        if not isinstance(resposta.get("ip"), str):
            raise RdvError(f"resposta de REGISTER sem ip: {resposta}")
        if not isinstance(resposta.get("ttl"), int) or isinstance(resposta.get("ttl"), bool):
            resposta["ttl"] = ttl
        return resposta

    async def discover(self, namespace: str | None = None) -> list[dict]:
        """DISCOVER: lista os peers (de um namespace, ou de todos se namespace=None)."""
        pedido: dict = {"type": "DISCOVER"}
        if namespace is not None:
            pedido["namespace"] = namespace
        resposta = await self._request(pedido)
        peers = resposta.get("peers")
        if not isinstance(peers, list):
            raise RdvError("resposta de DISCOVER sem a lista peers")
        return [p for p in peers if isinstance(p, dict)]

    async def unregister(self, namespace: str, name: str, port: int) -> None:
        """UNREGISTER no encerramento limpo."""
        await self._request({"type": "UNREGISTER", "namespace": namespace, "name": name, "port": port},
                            essencial=True)
