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
p2p_client.py: o orquestrador. Liga as peças e roda as tarefas periódicas.

O que faz:
    - cria os módulos (PeerServer, MessageRouter, PeerTable, KeepAlive,
      GameHost, GamePlayer, CLI) e liga uns aos outros;
    - ao iniciar: escuta na listen_port, faz REGISTER, diagnostica o NAT e liga
      o "Abrir para LAN";
    - tarefas periódicas (todas no mesmo laço de eventos do asyncio):
        * DISCOVER a cada discover_interval -> reconcilia a PeerTable;
        * REGISTER de novo a cada metade do TTL (refresh);
        * um "tique" por segundo -> PINGs e discagens com backoff;
    - recebe os eventos de conexão (subiu, caiu, BYE) e repassa ao jogo;
    - no /quit encerra na ordem da spec: GAME_OVER ou LEAVE, BYE/BYE_OK para
      todos e UNREGISTER.

Onde entra no fluxo:
    main.py cria o P2PForcaApp e chama run(). Todo o resto é chamado daqui ou
    a partir de eventos de rede.

Conceitos de Redes:
    - descoberta contínua e reconciliação: a rede muda o tempo todo (churn);
    - registro com prazo (TTL) e refresh antes de expirar;
    - "malha de descoberta": cada peer tenta conectar em TODOS os peers do
      namespace. Efeito interessante: entre um peer com IP público e um atrás
      de NAT, a discagem do público falha, mas a do outro funciona, e como a
      conexão TCP é de mão dupla, os dois conversam. A RFC 5128 chama isso de
      "connection reversal". Aqui acontece sem ninguém pedir, porque todo
      mundo disca todo mundo. Entre dois peers atrás de NAT, não tem jeito sem
      relay ou hole punching, que a spec deixa de fora.

Categoria predominante: [REQUISITO] (spec: Arquitetura de Módulos, linha do p2p_client.py;
Gerenciamento de Conexões; Cenário 10)
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import signal
import time

import nat
import visual
from cli import CLI
from game_host import GameHost
from game_player import IDLE as PLAYER_IDLE, GamePlayer
from keep_alive import KeepAlive
from lan_discovery import LanDiscovery
from message_router import MessageRouter
from peer_connection import PeerServer
from peer_table import CONNECTED, GONE, PeerTable
from protocol import ERR_INVALID_STATE, build
from rendezvous_connection import RdvError, RendezvousClient

log = logging.getLogger("P2P")
rdv_log = logging.getLogger("RDV")
nat_log = logging.getLogger("NAT")


class P2PForcaApp:
    """O peer inteiro: rede, descoberta, jogo e CLI."""

    def __init__(self, cfg: dict, *, console_filter=None, server=None, rdv=None, lan=None,
                 start_cli: bool = True) -> None:
        self.cfg = cfg
        self.my_id = cfg["name"] + "@" + cfg["namespace"]
        self.console_filter = console_filter

        # Os testes passam versões falsas de server/rdv/lan; o programa usa as de verdade.
        self.server = server or PeerServer(self.my_id, listen_host=cfg["bind_ip"] or "0.0.0.0",
                                           listen_port=cfg["listen_port"], bind_ip=cfg["bind_ip"],
                                           connect_timeout=cfg["connect_timeout"])
        self.rdv = rdv or RendezvousClient(cfg["rdv_host"], cfg["rdv_port"], bind_ip=cfg["bind_ip"],
                                           timeout=cfg["connect_timeout"], max_per_minute=cfg["rdv_max_per_minute"])
        self.router = MessageRouter(self.my_id)
        self.table = PeerTable(cfg["name"], cfg["namespace"], base_backoff=cfg["base_backoff"],
                               max_backoff=cfg["max_backoff"], max_attempts=cfg["max_reconnect_attempts"],
                               dial_stagger=cfg["dial_stagger"])
        self.keepalive = KeepAlive(self.server, interval=cfg["ping_interval"], miss_limit=cfg["ping_miss_limit"],
                                   on_stale=self._ficou_stale)
        self.host = GameHost(self.my_id, self.server, lives=cfg["lives"], max_players=cfg["max_players"],
                             turn_timeout=cfg["turn_timeout"], finished_linger=cfg["finished_linger"],
                             words_file=cfg["words_file"])
        self.player = GamePlayer(self.my_id, self.server, self.router, default_turn_timeout=cfg["turn_timeout"])
        self.lan = lan
        self.cli = CLI(self) if start_cli else None

        # Ligações entre os módulos (quem chama quem)
        self.router.keepalive = self.keepalive
        self.router.host = self.host
        self.router.player = self.player
        self.router.app = self
        self.server.on_message = self.router.handle
        self.server.on_peer_up = self._peer_subiu
        self.server.on_peer_down = self._peer_caiu
        self.server.on_conn_closed = self.router.connection_closed
        self.server.request = self.router.request
        self.server.probe = self.keepalive.probe
        self.host.send_error = self.router.send_error
        self.player.is_hosting = self.host.is_active

        self.public_ip: str | None = None
        self.local_ip: str | None = None
        self.nat_verdict = None
        self.wsl = nat.wsl_version()   # [FLAVOUR] "WSL2", "WSL1" ou None (lê um arquivo do /proc)
        self.registered_ttl: int | None = None
        self._parar: asyncio.Event | None = None
        self._encerrando = False
        self._sinais = 0
        self._tarefas: set = set()
        self._saiu_de_vez: set[str] = set()   # peers que mandaram BYE shutdown
        self._duplicados_avisados: set[str] = set()

    # ----- ciclo de vida -----------------------------------------------------

    async def run(self) -> int:
        """Liga o peer e roda até o /quit (ou Ctrl+C)."""
        self._parar = asyncio.Event()
        loop = asyncio.get_running_loop()
        self._instalar_sinais(loop)
        try:
            await self.server.start()   # [REQUISITO] escuta ANTES de se registrar
        except OSError as exc:
            log.error("Não consegui escutar na porta %s: %s", self.cfg["listen_port"], exc)
            return 1
        self.host.listen_port = self.server.port

        await self._registrar()
        await self._diagnosticar_nat()

        if self.lan is None and self.cfg["lan_discovery"]:
            self.lan = LanDiscovery(self.my_id, group=self.cfg["lan_group"], port=self.cfg["lan_port"],
                                    interval=self.cfg["lan_interval"], interface_ip=self.cfg["lan_interface"],
                                    listen_port_fn=lambda: self.server.port, status_fn=self.host.lan_status)
            await self.lan.start()

        self._iniciar(self._loop_discover())
        self._iniciar(self._loop_refresh())
        self._iniciar(self._loop_tique())
        if self.cli is not None:
            self.cli.start(loop)
            self._iniciar(self.cli.run())
        log.info("Peer %s pronto (namespace %s, porta %d)", self.my_id, self.cfg["namespace"], self.server.port)

        await self._parar.wait()
        await self.shutdown()
        return 0

    def request_quit(self) -> None:
        """Pede o encerramento (vem do /quit ou de Ctrl+C/SIGTERM)."""
        if self._parar is not None:
            self._parar.set()

    def _instalar_sinais(self, loop: asyncio.AbstractEventLoop) -> None:
        """Ctrl+C e SIGTERM fazem o mesmo caminho do /quit (encerramento limpo)."""
        def ao_receber_sinal() -> None:
            self._sinais += 1
            if self._sinais >= 3:
                log.warning("Terceiro sinal: saindo sem esperar")
                raise SystemExit(130)
            self.request_quit()

        for sinal in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sinal, ao_receber_sinal)
            except (NotImplementedError, RuntimeError):
                pass   # Windows: fica o KeyboardInterrupt padrão

    def _iniciar(self, corrotina) -> asyncio.Task:
        """Cria uma tarefa e guarda a referência (senão o coletor de lixo pode matá-la)."""
        tarefa = asyncio.ensure_future(corrotina)
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefa_terminou)
        return tarefa

    def _tarefa_terminou(self, tarefa: asyncio.Task) -> None:
        self._tarefas.discard(tarefa)
        if not tarefa.cancelled() and tarefa.exception() is not None:
            log.error("Tarefa terminou com erro: %r", tarefa.exception())

    async def _dormir(self, segundos: float) -> bool:
        """Espera; devolve True se pediram para parar no meio."""
        try:
            await asyncio.wait_for(self._parar.wait(), segundos)
            return True
        except asyncio.TimeoutError:
            return self._parar.is_set()

    # ----- Rendezvous --------------------------------------------------------

    async def _registrar(self) -> bool:
        """REGISTER (também serve de refresh). [REQUISITO] (spec: REGISTER)."""
        try:
            resposta = await self.rdv.register(self.cfg["namespace"], self.cfg["name"], self.server.port,
                                               self.cfg["register_ttl"])
        except RdvError as exc:
            rdv_log.error("REGISTER falhou: %s", exc.message)
            return False
        self.public_ip = resposta["ip"]
        self.registered_ttl = resposta["ttl"]
        rdv_log.info("registered %s as %s:%s (ttl=%d)", self.my_id, resposta["ip"],
                     resposta.get("port", self.server.port), resposta["ttl"])
        return True

    async def _diagnosticar_nat(self) -> None:
        """[FLAVOUR] + [REQUISITO] (spec: REGISTER, "Importante") registrar a situação de NAT no log."""
        # local_ip_towards pode precisar de DNS (bloqueante): roda numa thread do
        # executor do asyncio para não travar o laço de eventos
        self.local_ip = await asyncio.get_running_loop().run_in_executor(
            None, nat.local_ip_towards, self.cfg["rdv_host"], self.cfg["rdv_port"])
        self.nat_verdict = nat.classify(self.local_ip, self.public_ip, self.server.port)
        nivel = logging.WARNING if self.nat_verdict.kind == "nat" else logging.INFO
        nat_log.log(nivel, "IP local %s | IP público (visto pelo Rendezvous) %s | %s",
                    self.local_ip or "?", self.public_ip or "?", self.nat_verdict.title)
        if self.nat_verdict.detail:
            nat_log.log(nivel, "%s", self.nat_verdict.detail)
        nota_wsl = nat.wsl_note(self.wsl)
        if nota_wsl:
            nat_log.info("%s", nota_wsl)

    async def _loop_discover(self) -> None:
        """[REQUISITO] (spec: Gerenciamento de Conexões) DISCOVER periódico."""
        while not self._parar.is_set():
            await self.discover_once()
            if await self._dormir(self.cfg["discover_interval"]):
                return

    async def discover_once(self) -> None:
        """Um DISCOVER seguido da reconciliação da PeerTable."""
        if self.public_ip is None and not await self._registrar():
            return
        inicio = time.monotonic()
        try:
            peers = await self.rdv.discover(self.cfg["namespace"])
        except RdvError as exc:
            if exc.message == "peer_not_registered":
                # [ROBUSTEZ] nosso registro sumiu (TTL expirou, ou alguém do mesmo IP
                # mandou UNREGISTER sem name): registra de novo na hora
                rdv_log.warning("DISCOVER: peer_not_registered; registrando de novo")
                await self._registrar()
            else:
                rdv_log.warning("DISCOVER falhou: %s", exc.message)
            return

        resultado = self.table.reconcile(peers)
        rdv_log.debug("DISCOVER %s -> %d registro(s)", self.cfg["namespace"], len(peers))
        for pid in resultado.new:
            log.info("Peer descoberto: %s", pid)
        for pid in resultado.duplicates:
            if pid not in self._duplicados_avisados:
                self._duplicados_avisados.add(pid)
                rdv_log.warning("%s aparece em mais de um registro no Rendezvous (IP mudou ou nome repetido); "
                                "usando o mais recente", pid)
        if resultado.self_record is None:
            # [ROBUSTEZ] o DISCOVER só dá peer_not_registered se NINGUÉM do nosso IP estiver
            # registrado. Atrás de NAT, outro peer do mesmo IP pode "esconder" isso.
            rdv_log.warning("Meu registro não está no DISCOVER (expirou ou foi apagado); registrando de novo")
            await self._registrar()
        elif resultado.self_record["port"] != self.server.port:
            rdv_log.warning("O Rendezvous tem %s na porta %d, mas eu escuto na %d (outro processo com o mesmo "
                            "nome e IP sobrescreveu o registro?)", self.my_id, resultado.self_record["port"],
                            self.server.port)

        for pid in resultado.absent:
            conn = self.server.get(pid)
            if conn is not None and conn.established_at >= inicio:
                # [DECISÃO 9] conectou depois que o DISCOVER saiu; o próximo DISCOVER decide
                continue
            # [REQUISITO] (spec: Gerenciamento de Conexões) ausente do Rendezvous: GONE, e
            # a conexão, se houver, é fechada com BYE
            self.table.mark_gone(pid, "ausente do Rendezvous")
            if conn is not None:
                log.info("%s sumiu do Rendezvous; fechando a conexão com BYE", pid)
                self._iniciar(self.server.bye_and_close(conn, "gone: ausente do Rendezvous"))

    async def _loop_refresh(self) -> None:
        """[REQUISITO] (spec: REGISTER) renova o registro antes do TTL expirar (na metade)."""
        while not self._parar.is_set():
            espera = max((self.registered_ttl or self.cfg["register_ttl"]) / 2, 1)
            if await self._dormir(espera):
                return
            if await self._registrar():
                rdv_log.debug("refresh do registro ok")

    async def _loop_tique(self) -> None:
        """Uma vez por segundo: PINGs vencidos e discagens com o backoff vencido."""
        intervalo = min(1.0, self.cfg["ping_interval"] / 4)
        while not self._parar.is_set():
            self.keepalive.tick()
            for rec in self.table.due_for_dial():
                if self.server.get(rec.peer_id) is not None:
                    self.table.mark_connected(rec.peer_id, self.server.get(rec.peer_id).direction)
                    continue
                self.table.mark_connecting(rec.peer_id)
                self._iniciar(self._discar(rec))
            if await self._dormir(intervalo):
                return

    async def _discar(self, rec) -> None:
        """[REQUISITO] (spec: Malha de descoberta) conecta em cada peer descoberto."""
        conn, erro = await self.server.dial(rec.peer_id, self._candidatos(rec))
        if conn is not None:
            return
        if erro == "discagem já em andamento":
            self.table.retry_soon(rec.peer_id)   # [ROBUSTEZ] senão ficaria preso em CONNECTING
            return
        tipo, explicacao = nat.classify_dial_error(erro)
        self.table.mark_dial_failed(rec.peer_id, tipo)
        nivel = logging.INFO if rec.attempts <= 1 else logging.DEBUG
        log.log(nivel, "Dial %s em %s:%s falhou: %s (%s)", rec.peer_id, rec.ip, rec.port, tipo, explicacao)

    def _candidatos(self, rec) -> list[tuple[str, int, str]]:
        """Endereços para tentar, em ordem. [DECISÃO 11]"""
        lista: list[tuple[str, int, str]] = []
        # [FLAVOUR] "Abrir para LAN": se o peer anunciou na rede local, tenta o IP da LAN primeiro
        if self.lan is not None:
            achado = self.lan.fresh(rec.peer_id)
            if achado is not None:
                lista.append((achado[0], achado[1], "lan"))
        # [ROBUSTEZ] mesmo IP público que o meu = mesmo NAT (mesma casa, mesma rede).
        # Conectar no IP público de dentro da rede exige port forwarding e "hairpin
        # NAT" no roteador. Antes, tentamos o loopback (pode ser a mesma máquina);
        # o HELLO_OK confere se quem respondeu é mesmo o peer certo.
        if self.public_ip and rec.ip == self.public_ip and not _eh_loopback(rec.ip):
            lista.append(("127.0.0.1", rec.port, "loopback"))
        lista.append((rec.ip, rec.port, "rdv"))
        vistos, unicos = set(), []
        for ip, porta, via in lista:
            if (ip, porta) not in vistos:
                vistos.add((ip, porta))
                unicos.append((ip, porta, via))
        return unicos

    # ----- eventos de conexão ------------------------------------------------

    def _peer_subiu(self, peer_id: str, conn) -> None:
        self.table.mark_connected(peer_id, conn.direction)
        self._saiu_de_vez.discard(peer_id)
        self.player.on_connection_up(peer_id)

    def _peer_caiu(self, peer_id: str, conn, motivo: str) -> None:
        """A última conexão com o peer caiu (STALE, socket fechado ou BYE)."""
        rec = self.table.get(peer_id)
        # [REQUISITO] (spec: Gerenciamento de Conexões, "Reconciliação") quem sumiu do
        # Rendezvous já está GONE e continua GONE: não vira STALE nem ganha reconexão
        de_vez = peer_id in self._saiu_de_vez or (rec is not None and rec.state == GONE)
        self.table.mark_disconnected(peer_id, motivo, graceful=de_vez)
        self.host.on_peer_down(peer_id, motivo)
        self.player.on_peer_down(peer_id, motivo, graceful=de_vez)

    def _ficou_stale(self, conn) -> None:
        """[REQUISITO] (spec: PING / PONG) STALE: fecha a conexão; a reconexão vem pela PeerTable."""
        limite = self.cfg["ping_miss_limit"]
        conn.close(f"STALE ({limite} PINGs sem PONG)", flush=False)

    def on_bye(self, conn, msg: dict) -> None:
        """[REQUISITO] (spec: BYE / BYE_OK) quem recebe BYE responde BYE_OK e fecha."""
        motivo = msg.get("reason") if isinstance(msg.get("reason"), str) else ""
        log.info("BYE de %s (reason=%s); respondendo BYE_OK", conn.peer_id, motivo or "-")
        conn.send(build("BYE_OK", src=self.my_id, dst=conn.peer_id, msg_id=msg.get("msg_id")))
        if motivo == "shutdown":
            # [DECISÃO 9] saiu de vez: vai para GONE, sem tentativas de reconexão
            self._saiu_de_vez.add(conn.peer_id)
        conn.close("BYE recebido (" + (motivo or "-") + ")", flush=True)

    def on_chat(self, conn, msg: dict) -> None:
        """[BÔNUS] CHAT: se eu hospedo a partida, repasso; se eu jogo nela, mostro."""
        if self.host.is_active() and msg["game_id"] == self.host.game_id:
            self.host.on_chat(conn, msg)
        elif (self.player.state != PLAYER_IDLE and conn.peer_id == self.player.host_id
              and msg["game_id"] == self.player.game_id):
            self.player.on_chat(conn, msg)
        else:
            self.router.send_error(conn, msg, ERR_INVALID_STATE, "CHAT fora de uma partida em comum")

    # ----- encerramento ------------------------------------------------------

    async def shutdown(self) -> None:
        """/quit: encerra na ordem da spec (Cenário 10).

        [REQUISITO] (spec: Interface, /quit; BYE / BYE_OK; Cenário 10) e [DECISÃO 7]:
          1. host com partida: GAME_OVER ABORTED (host_shutdown) para os jogadores;
             jogador em partida: LEAVE e espera LEAVE_OK;
          2. BYE para todos os vizinhos, esperando BYE_OK até 2 s;
          3. UNREGISTER no Rendezvous.
        A fila de saída de cada conexão garante que o GAME_OVER sai antes do BYE.
        """
        if self._encerrando:
            return
        self._encerrando = True
        log.info("Encerrando: GAME_OVER/LEAVE -> BYE/BYE_OK -> UNREGISTER")
        atual = asyncio.current_task()
        for tarefa in list(self._tarefas):
            if tarefa is not atual:
                tarefa.cancel()
        if self.lan is not None:
            self.lan.stop()
        self.server.stop_listening()

        if self.host.is_active():
            self.host.abort_for_shutdown()
        if self.player.state != PLAYER_IDLE:
            await self.player.leave()

        conexoes = self.server.all()
        if conexoes:
            log.info("Mandando BYE (shutdown) para %d peer(s)", len(conexoes))
            await asyncio.gather(*(self.server.bye_and_close(c, "shutdown") for c in conexoes),
                                 return_exceptions=True)
        self.server.abort_extras()

        try:
            await self.rdv.unregister(self.cfg["namespace"], self.cfg["name"], self.server.port)
            rdv_log.info("unregistered %s", self.my_id)
        except RdvError as exc:
            rdv_log.warning("UNREGISTER falhou: %s", exc.message)
        await self.server.wait_closed(1.0)
        if self.cli is not None:
            self.cli.stop()
        log.info("Application stopped.")

    # ----- comandos chamados pela CLI ----------------------------------------

    async def cmd_peers(self, escopo: str | None) -> list[str]:
        """/peers [* | #namespace]: faz um DISCOVER agora e lista."""
        meu_ns = self.cfg["namespace"]
        if escopo is None or escopo == "#" + meu_ns:
            await self.discover_once()
            linhas = [f"Peers no namespace #{meu_ns} (sem contar você):"]
            registros = [r for r in self.table.records() if r.in_rdv or r.state == CONNECTED]
            if not registros:
                linhas.append("  (ninguém por enquanto)")
            for rec in registros:
                linhas.append("  " + self._linha_peer(rec))
            linhas.append("  " + visual.legend())
            return linhas
        if escopo != "*" and not escopo.startswith("#"):
            return ["Uso: /peers, /peers * ou /peers #namespace"]
        namespace = None if escopo == "*" else escopo[1:]
        try:
            peers = await self.rdv.discover(namespace)
        except RdvError as exc:
            return ["DISCOVER falhou: " + exc.message]
        por_namespace: dict[str, list[dict]] = {}
        for p in peers:
            por_namespace.setdefault(str(p.get("namespace")), []).append(p)
        linhas = [f"{len(peers)} registro(s) no Rendezvous:"]
        for ns in sorted(por_namespace):
            linhas.append(f"  #{ns} ({len(por_namespace[ns])}):")
            for p in por_namespace[ns]:
                nome = str(p.get("name"))
                ip, porta, expira = p.get("ip"), p.get("port"), p.get("expires_in")
                marca = " (você)" if nome == self.cfg["name"] and ns == meu_ns else ""
                linhas.append(f"    - {nome} @ {ip}:{porta}  expira em {expira} s{marca}")
        return linhas

    def _linha_peer(self, rec) -> str:
        extra = ""
        if rec.state == GONE and rec.gone_reason:
            extra = "  (" + rec.gone_reason + ")"
        elif rec.state in ("DISCOVERED", "STALE") and rec.attempts:
            extra = f"  (tentativa {rec.attempts}/{self.table.max_attempts}, último erro: {rec.last_error})"
        endereco = f"{rec.ip}:{rec.port}" if rec.ip else "?"
        return f"{visual.dot(rec.state)} {rec.peer_id:<22} {endereco:<22} {rec.state:<10}{extra}"

    def conn_lines(self) -> list[str]:
        """/conn: [REQUISITO] (spec: Interface) conexões ativas com inbound/outbound, estado e RTT."""
        conexoes = sorted(self.server.all(), key=lambda c: c.peer_id)
        linhas = [f"Conexões ativas: {len(conexoes)}"]
        bolinha = visual.dot(CONNECTED)
        for c in conexoes:
            rtt = c.rtt_avg
            linhas.append(f"  {bolinha} {c.peer_id:<22} {c.direction:<8} CONNECTED  "
                          f"RTT {visual.format_rtt(rtt):>9} {visual.signal_bars(rtt)}  via {c.via} {c.describe_addr()}")
        if conexoes:
            linhas.append("  " + visual.legend())
        return linhas

    def rtt_lines(self) -> list[str]:
        """/rtt: [REQUISITO] (spec: Interface) RTT médio por peer (últimos 10 PING/PONG)."""
        conexoes = sorted(self.server.all(), key=lambda c: c.peer_id)
        if not conexoes:
            return ["Nenhuma conexão ativa"]
        linhas = ["RTT médio (últimos 10 PING/PONG):"]
        for c in conexoes:
            linhas.append(f"  {c.peer_id:<22} {visual.format_rtt(c.rtt_avg):>9} {visual.signal_bars(c.rtt_avg)} "
                          f"({len(c.rtt_samples)} amostra(s))")
        return linhas

    async def cmd_reconnect(self) -> str:
        """/reconnect: reconciliação imediata com o Rendezvous e nova tentativa em quem não está conectado."""
        await self.discover_once()
        agora = time.monotonic()
        quantos = 0
        for rec in self.table.records():
            if rec.state in ("DISCOVERED", "STALE") or (rec.state == GONE and rec.in_rdv):
                rec.state = "DISCOVERED" if rec.state == GONE else rec.state
                rec.attempts = 0
                rec.next_attempt_at = agora
                quantos += 1
        return f"Reconciliação feita; {quantos} peer(s) serão discados agora"

    async def cmd_games(self) -> list[str]:
        """/games: [REQUISITO] (spec: GAME_LIST) consolida as respostas de todos os vizinhos."""
        achados = await self.player.list_games()
        if self.host.is_active():
            achados.append((self.my_id, self.host._game_summary()))
        abertas = [(pid, j) for pid, j in achados if j.get("status") == "OPEN"]
        outras = [(pid, j) for pid, j in achados if j.get("status") != "OPEN"]
        linhas = ["Partidas abertas:" if abertas else "Nenhuma partida aberta nos vizinhos."]
        for pid, jogo in abertas + outras:
            conn = self.server.get(pid)
            rtt = conn.rtt_avg if conn is not None else None
            game_id = jogo.get("game_id")
            jogadores = len(jogo.get("players") or [])
            maximo = jogo.get("max_players")
            letras = jogo.get("word_length")
            vidas = jogo.get("lives")
            status = "" if jogo.get("status") == "OPEN" else "  [" + str(jogo.get("status")) + "]"
            # [FLAVOUR] como a lista de servidores do Minecraft: jogadores/máximo e a barra de ping
            linhas.append(f"  {game_id}  host={pid}  {jogadores}/{maximo} jogadores  {letras} letras  "
                          f"{vidas} vidas  {visual.signal_bars(rtt)}{status}")
        return linhas

    def cmd_create(self, args: list[str]) -> tuple[bool, str]:
        if not args:
            return False, "Uso: /create <palavra> [max_players] ou /create --random [max_players]"
        if self.player.state != PLAYER_IDLE:
            return False, "você está jogando outra partida; um peer participa de uma partida por vez"
        max_players = None
        if len(args) >= 2:
            if not args[1].isdigit():
                return False, "max_players precisa ser um número"
            max_players = int(args[1])
        if args[0] == "--random":
            return self.host.create_random(max_players)
        return self.host.create(args[0], max_players)

    def cmd_say(self, texto: str) -> tuple[bool, str]:
        """[BÔNUS] /say: host fala com todos; jogador manda para o host repassar."""
        if not texto.strip():
            return False, "Uso: /say <texto>"
        if self.host.is_active():
            return self.host.say(texto)
        return self.player.say(texto)

    def status_lines(self) -> list[str]:
        """[REQUISITO] (spec: Interface, /status) estado local da partida em que estamos.

        Ordem: a partida que hospedamos (OPEN/RUNNING), depois a partida em que
        jogamos e, por último, o resultado da que hospedamos e ainda está em
        FINISHED. Assim, quem terminou de hospedar e entrou em outra partida vê
        a partida em que está jogando.
        """
        if self.host.is_active():
            return self.host.status_lines()
        if self.player.state != PLAYER_IDLE:
            return self.player.status_lines()
        if self.host.status != "IDLE":
            return self.host.status_lines()
        return ["Nenhuma partida. Use /games para procurar, /join para entrar ou /create para hospedar."]

    def set_log_level(self, nivel: str) -> tuple[bool, str]:
        """/log <nível>: muda só o nível da TELA; o arquivo continua recebendo DEBUG."""
        nivel = nivel.upper()
        if nivel not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            return False, "Uso: /log DEBUG | INFO | WARNING | ERROR"
        if self.console_filter is not None:
            self.console_filter.level = getattr(logging, nivel)
        return True, "Nível do log na tela: " + nivel

    def nat_lines(self) -> list[str]:
        """[FLAVOUR] /nat: o painel "quem alcança quem"."""
        veredito = self.nat_verdict
        linhas = ["IP local: " + (self.local_ip or "?"),
                  "IP público (visto pelo Rendezvous): " + (self.public_ip or "?")]
        if veredito is not None:
            linhas.append("Diagnóstico: " + veredito.title)
            if veredito.detail:
                linhas.append("  " + veredito.detail)
        nota_wsl = nat.wsl_note(self.wsl)
        if nota_wsl:
            linhas.append(nota_wsl)
        conexoes = self.server.all()
        entrada = sum(1 for c in conexoes if c.direction == "inbound")
        saida = len(conexoes) - entrada
        linhas.append(f"Conexões: {saida} outbound (eu abri), {entrada} inbound (ele abriu)")
        if conexoes and entrada == 0:
            linhas.append("  Nenhuma conexão de entrada: é o sinal típico de quem está atrás de NAT")
        falhas = [r for r in self.table.records() if r.last_error]
        for rec in falhas:
            linhas.append(f"  {rec.peer_id}: discagem falhou ({rec.last_error}) {rec.attempts} vez(es)")
        linhas.append("Descoberta na LAN: " + ("ligada" if self.lan is not None and self.lan.active else "desligada"))
        return linhas

    def lan_lines(self) -> list[str]:
        """[FLAVOUR] /lan: o que o 'Abrir para LAN' viu."""
        if self.lan is None or not self.lan.active:
            return ["Descoberta na LAN desligada (--no-lan, ou a rede não aceitou multicast)"]
        linhas = [f"Anunciando {self.my_id} em {self.lan.group}:{self.lan.port} (formato 'Abrir para LAN' do Minecraft)"]
        agora = time.monotonic()
        if self.lan.peers:
            linhas.append("Peers PyP2P na rede local:")
            for pid, (ip, porta, visto) in sorted(self.lan.peers.items()):
                linhas.append(f"  {pid} em {ip}:{porta} (visto há {agora - visto:.0f} s)")
        else:
            linhas.append("Nenhum peer PyP2P anunciou na rede local")
        if self.lan.mc_worlds:
            linhas.append("Mundos do Minecraft abertos para LAN:")
            for (ip, porta), (nome, visto) in sorted(self.lan.mc_worlds.items()):
                linhas.append(f"  {nome} em {ip}:{porta}")
        return linhas


def _eh_loopback(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False
