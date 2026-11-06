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
cli.py: os comandos que o usuário digita.

O que faz:
    Lê linhas do teclado, separa comando e argumentos e chama o módulo certo.
    A saída sai pelo logger "CLI" (aparece sempre na tela e vai para o arquivo
    de log, com hora e nível).

Onde entra no fluxo:
    O p2p_client.py liga a CLI no início. Cada comando chama o p2p_client.py
    (rede e tabela), o game_host.py (partida que eu hospedo) ou o
    game_player.py (partida em que eu jogo).

Detalhe técnico:
    O teclado é lido numa thread separada com os.read(0, ...), e cada linha é
    entregue ao laço do asyncio com call_soon_threadsafe. Ler o teclado
    bloqueia; se fosse dentro do laço, o programa inteiro parava esperando
    alguém digitar (sem PING, sem STATE, sem nada). A thread é "daemon" e não
    segura lock do sys.stdin, então o processo pode sair a qualquer hora.

Categoria predominante: [REQUISITO] (spec: Interface de Usuário (CLI)).
/nat e /lan são [FLAVOUR]; /say é [BÔNUS].
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading

log = logging.getLogger("CLI")

# Comandos agrupados por categoria (é o que o /help mostra)
AJUDA = [
    ("Requisitos da spec", [
        ("/peers [* | #namespace]", "descobrir e listar peers (padrão: o seu namespace)"),
        ("/conn", "conexões ativas: inbound/outbound, estado e RTT"),
        ("/rtt", "RTT médio por peer"),
        ("/reconnect", "reconcilia com o Rendezvous agora e tenta reconectar"),
        ("/games", "pergunta a todos os vizinhos se hospedam partida (GAME_LIST)"),
        ("/create <palavra> [max]", "cria uma partida e vira host"),
        ("/create --random [max]", "cria uma partida com palavra sorteada do words.txt"),
        ("/start", "inicia a partida que você hospeda (precisa de 1 jogador ou mais)"),
        ("/cancel", "cancela a partida que você hospeda"),
        ("/join <host_peer_id>", "entra na partida de um host"),
        ("/leave", "sai da partida atual"),
        ("/guess <letra>", "palpite de letra"),
        ("/word <palavra>", "palpite da palavra inteira"),
        ("/status", "estado da partida (forca, letras, vidas, vez de quem)"),
        ("/log <nível>", "nível do log na tela: DEBUG, INFO, WARNING ou ERROR"),
        ("/help", "esta lista"),
        ("/quit", "sai do jeito certo: LEAVE/GAME_OVER, BYE para todos e UNREGISTER"),
    ]),
    ("Bônus", [
        ("/say <texto>", "chat na partida (o host repassa para os outros jogadores)"),
    ]),
    ("Flavour Minecraft/Hamachi", [
        ("/nat", "diagnóstico de NAT: IP local, IP público e quem alcança quem"),
        ("/lan", "o que foi visto no 'Abrir para LAN' (peers e mundos do Minecraft)"),
    ]),
]


def parse_command(linha: str) -> tuple[str, list[str]]:
    """Separa "/join alice@CIC" em ("/join", ["alice@CIC"]). Comando em minúsculas."""
    partes = linha.strip().split()
    if not partes:
        return "", []
    return partes[0].lower(), partes[1:]


class CLI:
    """Lê comandos do teclado e executa."""

    def __init__(self, app) -> None:
        self.app = app
        self._fila: asyncio.Queue | None = None
        self._parar = False

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._fila = asyncio.Queue()
        thread = threading.Thread(target=self._ler_teclado, args=(loop,), name="teclado", daemon=True)
        thread.start()

    def stop(self) -> None:
        self._parar = True

    def _ler_teclado(self, loop: asyncio.AbstractEventLoop) -> None:
        """Roda na thread: lê bytes do stdin e entrega linha por linha ao asyncio."""
        acumulado = b""
        while not self._parar:
            try:
                pedaco = os.read(0, 4096)
            except OSError:
                pedaco = b""
            if not pedaco:
                self._entregar(loop, None)   # EOF (Ctrl+D ou stdin fechado)
                return
            acumulado += pedaco
            while b"\n" in acumulado:
                linha, acumulado = acumulado.split(b"\n", 1)
                self._entregar(loop, linha.decode("utf-8", errors="replace"))

    def _entregar(self, loop: asyncio.AbstractEventLoop, linha: str | None) -> None:
        try:
            loop.call_soon_threadsafe(self._fila.put_nowait, linha)
        except RuntimeError:
            self._parar = True   # o laço já fechou: o programa está saindo

    async def run(self) -> None:
        log.info("Digite /help para ver os comandos")
        while True:
            linha = await self._fila.get()
            if linha is None:
                log.info("Entrada do teclado fechada (EOF): CLI parada. Use Ctrl+C para sair.")
                return
            linha = linha.strip()
            if not linha:
                continue
            try:
                await self.execute(linha)
            except Exception:   # um comando com bug não pode derrubar o peer
                log.exception("Erro executando %s", linha)

    # ----- execução ----------------------------------------------------------

    async def execute(self, linha: str) -> None:
        app = self.app
        comando, args = parse_command(linha)
        if not comando.startswith("/"):
            log.info("Comandos começam com /. Para conversar na partida use /say <texto>. Veja /help.")
            return

        if comando == "/help":
            for categoria, comandos in AJUDA:
                log.info("%s:", categoria)
                for nome, texto in comandos:
                    log.info("  %-26s %s", nome, texto)
        elif comando == "/peers":
            for texto in await app.cmd_peers(args[0] if args else None):
                log.info(texto)
        elif comando == "/conn":
            for texto in app.conn_lines():
                log.info(texto)
        elif comando == "/rtt":
            for texto in app.rtt_lines():
                log.info(texto)
        elif comando == "/reconnect":
            log.info(await app.cmd_reconnect())
        elif comando == "/games":
            for texto in await app.cmd_games():
                log.info(texto)
        elif comando == "/create":
            self._resposta(*app.cmd_create(args))
        elif comando == "/start":
            self._resposta(*app.host.start())
        elif comando == "/cancel":
            self._resposta(*app.host.cancel())
        elif comando == "/join":
            if len(args) != 1:
                log.info("Uso: /join <host_peer_id>   (ex.: /join alice@CIC)")
                return
            self._resposta(*await app.player.join(args[0]))
        elif comando == "/leave":
            self._resposta(*await app.player.leave())
        elif comando == "/guess":
            if len(args) != 1:
                log.info("Uso: /guess <letra>")
                return
            self._resposta(*await app.player.guess(letra=args[0]))
        elif comando == "/word":
            if len(args) != 1:
                log.info("Uso: /word <palavra>")
                return
            self._resposta(*await app.player.guess(palavra=args[0]))
        elif comando == "/status":
            for texto in app.status_lines():
                logging.getLogger("Game").info(texto)
        elif comando == "/log":
            self._resposta(*app.set_log_level(args[0] if args else ""))
        elif comando == "/say":
            self._resposta(*app.cmd_say(" ".join(args)))
        elif comando == "/nat":
            for texto in app.nat_lines():
                log.info(texto)
        elif comando == "/lan":
            for texto in app.lan_lines():
                log.info(texto)
        elif comando in ("/quit", "/exit"):
            log.info("Saindo...")
            app.request_quit()
        else:
            log.info("Comando desconhecido: %s (veja /help)", comando)

    def _resposta(self, ok: bool, texto: str) -> None:
        if texto:
            if ok:
                log.info(texto)
            else:
                log.warning(texto)
