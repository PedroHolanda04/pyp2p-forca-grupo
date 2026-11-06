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
peer_connection.py: as conexões TCP entre peers.

O que faz:
    - PeerServer escuta na listen_port (lado servidor do peer) e também abre
      conexões para os outros (lado cliente). Todo peer é cliente e servidor
      ao mesmo tempo, que é a definição de P2P.
    - Faz o handshake HELLO/HELLO_OK: quem abre a conexão manda HELLO, quem
      aceita responde HELLO_OK. Antes disso nenhuma outra mensagem vale.
    - Mantém UMA conexão atual por vizinho e resolve conexões duplicadas.
    - PeerConnection é uma conexão já aberta: lê linhas JSON, entrega cada
      mensagem para o message_router.py e escreve as mensagens em ordem.

Onde entra no fluxo:
    O p2p_client.py manda discar (dial) os peers que a PeerTable aponta; as
    mensagens que chegam vão para MessageRouter.handle(); quem quer mandar
    mensagem chama PeerServer.send_to(peer_id, msg).

Conceitos de Redes:
    - socket TCP servidor (bind/listen/accept) e cliente (connect);
    - enquadramento por "\\n" sobre o fluxo de bytes do TCP;
    - a mesma conexão TCP carrega as duas camadas lógicas: a malha de
      descoberta e, depois do JOIN, a estrela da partida. Não se abre uma
      segunda conexão para o jogo (spec: Duas camadas de conexão);
    - desempate determinístico: os dois lados aplicam a mesma regra e chegam
      à mesma decisão sem conversar.

Analogia Minecraft/Hamachi:
    "Connection refused" e "Connection timed out", os erros clássicos de
    entrar em servidor de Minecraft, aparecem aqui quando a discagem falha.
    Refused é RST: a máquina existe, mas não tem ninguém na porta. Timed out é
    SYN sem resposta: em geral NAT ou firewall descartando, que era o caso de
    quem não abria a porta no roteador. A classificação fica no nat.py.

Categoria predominante: [REQUISITO] (spec: HELLO / HELLO_OK; Transporte e Codificação)
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict, deque

from protocol import (
    ERR_BAD_JSON, ERR_BAD_REQUEST, ERR_INVALID_STATE, MAX_LINE, PROTOCOL_VERSION, ProtocolError, build,
    check_envelope, check_fields, decode_line, encode_line, features_of, hello, is_peer_id, ttl_invalido,
)

log = logging.getLogger("PeerServer")

HANDSHAKE_TIMEOUT = 5.0   # [ROBUSTEZ] espera máxima por HELLO/HELLO_OK
DRAIN_TIMEOUT = 5.0       # [ROBUSTEZ] espera máxima para o SO aceitar os bytes que escrevemos
PROBE_TIMEOUT = 2.0       # [ROBUSTEZ] prova da conexão antiga no desempate
BYE_TIMEOUT = 2.0         # [REQUISITO] (spec: BYE/BYE_OK) espera até 2 s pelo BYE_OK


class PeerConnection:
    """Uma conexão TCP com outro peer, já depois do HELLO/HELLO_OK."""

    def __init__(self, *, my_id: str, peer_id: str, direction: str, opened_by: str, features: set[str],
                 reader: asyncio.StreamReader, writer: asyncio.StreamWriter, via: str,
                 on_message, on_closed) -> None:
        self.my_id = my_id
        self.peer_id = peer_id
        self.direction = direction          # "inbound" (ele abriu) ou "outbound" (eu abri), visão local
        self.opened_by = opened_by          # peer_id de quem abriu o TCP: é o que o desempate compara
        self.features = set(features)
        self.via = via                      # por onde conectamos: inbound, rdv, lan ou loopback
        self.remote_addr = writer.get_extra_info("peername")
        self.established_at = time.monotonic()
        self.closed = False
        self.close_reason: str | None = None

        # usados pelo keep_alive.py
        self.unanswered_pings = 0
        self.next_ping_at = 0.0
        self.ping_sent_at: dict[str, float] = {}
        self.rtt_samples: deque[float] = deque(maxlen=10)   # média móvel dos últimos 10 (spec)
        self.probes: dict[str, asyncio.Future] = {}

        # [BÔNUS] chat: desliga se o outro lado anunciou "chat" mas respondeu unknown_type
        self.chat_disabled = False
        # msg_id -> type das últimas mensagens que mandamos, para entender um ERROR que volte
        self.recent_sent: OrderedDict[str, str] = OrderedDict()

        self._reader = reader
        self._writer = writer
        self._on_message = on_message
        self._on_closed = on_closed
        self._fila: asyncio.Queue = asyncio.Queue()
        self._fechando = False
        self._fim = asyncio.Event()
        self._tarefas: list[asyncio.Task] = []

    # ----- informações -------------------------------------------------------

    def has_feature(self, nome: str) -> bool:
        return nome in self.features

    @property
    def rtt_avg(self) -> float | None:
        if not self.rtt_samples:
            return None
        return sum(self.rtt_samples) / len(self.rtt_samples)

    def describe_addr(self) -> str:
        if isinstance(self.remote_addr, tuple) and len(self.remote_addr) >= 2:
            return f"{self.remote_addr[0]}:{self.remote_addr[1]}"
        return "?"

    # ----- ciclo de vida -----------------------------------------------------

    def start(self) -> None:
        """Liga as duas tarefas da conexão: uma só lê, a outra só escreve."""
        self._tarefas = [asyncio.ensure_future(self._ler()), asyncio.ensure_future(self._escrever())]

    def send(self, msg: dict) -> bool:
        """Coloca a mensagem na fila de saída. Devolve False se a conexão já estiver fechando.

        [ROBUSTEZ] uma fila e uma tarefa só para escrever garantem a ordem: o que
        foi enviado primeiro sai primeiro. É isso que faz o GAME_OVER chegar antes
        do BYE no /quit (spec: Cenário 10).
        """
        if self.closed or self._fechando:
            return False
        try:
            dados = encode_line(msg)
        except ValueError as exc:
            log.error("Mensagem para %s não enviada: %s", self.peer_id, exc)
            return False
        msg_id = msg.get("msg_id")
        if isinstance(msg_id, str):
            self.recent_sent[msg_id] = str(msg.get("type"))
            while len(self.recent_sent) > 200:
                self.recent_sent.popitem(last=False)
        # [REQUISITO] (spec: Observabilidade e Logs) JSON bruto de tudo que sai, em DEBUG
        log.debug("→ %s %s", self.peer_id, dados.decode("utf-8").rstrip())
        self._fila.put_nowait(dados)
        return True

    def close(self, reason: str, *, flush: bool = True) -> None:
        """Fecha a conexão.

        flush=True: espera sair o que já está na fila (ex.: BYE_OK) e fecha com FIN.
        flush=False: derruba na hora (usado quando o outro lado já não responde).
        """
        if self.closed or self._fechando:
            return
        self._fechando = True
        self.close_reason = reason
        if flush:
            self._fila.put_nowait(None)   # marcador de fim para a tarefa de escrita
        else:
            transporte = self._writer.transport
            if transporte is not None:
                transporte.abort()
            self._finalizar(reason)

    async def wait_closed(self, timeout: float | None = None) -> None:
        try:
            await asyncio.wait_for(self._fim.wait(), timeout)
        except asyncio.TimeoutError:
            pass

    def _finalizar(self, reason: str) -> None:
        """Limpeza final, roda uma vez só: cancela as tarefas e avisa o PeerServer."""
        if self.closed:
            return
        self.closed = True
        if self.close_reason is None:
            self.close_reason = reason
        atual = asyncio.current_task() if _tem_laco_rodando() else None
        for tarefa in self._tarefas:
            if tarefa is not atual and not tarefa.done():
                tarefa.cancel()
        try:
            self._writer.close()
        except (OSError, RuntimeError):
            pass
        for futuro in self.probes.values():
            if not futuro.done():
                futuro.set_result(False)
        self._fim.set()
        if self._on_closed is not None:
            self._on_closed(self)

    # ----- tarefas de leitura e escrita --------------------------------------

    async def _escrever(self) -> None:
        motivo = self.close_reason or "fechada"
        try:
            while True:
                dados = await self._fila.get()
                if dados is None:
                    motivo = self.close_reason or "fechada por nós"
                    break
                self._writer.write(dados)
                await asyncio.wait_for(self._writer.drain(), DRAIN_TIMEOUT)
        except asyncio.CancelledError:
            return
        except (OSError, asyncio.TimeoutError) as exc:
            # [REQUISITO] (spec: Transporte e Codificação) erro de escrita fecha a conexão
            motivo = f"erro de escrita: {exc!r}"
        self._finalizar(motivo)

    async def _ler(self) -> None:
        motivo = "socket fechado pelo outro lado"
        try:
            while True:
                try:
                    linha = await self._reader.readuntil(b"\n")
                except asyncio.IncompleteReadError:
                    # EOF: o outro lado fechou (FIN). Acontece no kill -9, porque o
                    # kernel fecha os sockets de um processo que morre.
                    break
                except asyncio.LimitOverrunError:
                    # [REQUISITO] (spec: Transporte e Codificação) linha acima de 32 KiB
                    self._erro_e_fecha(ERR_BAD_REQUEST, f"linha passou do limite de {MAX_LINE} bytes")
                    return
                try:
                    msg = decode_line(linha)
                except ProtocolError as exc:
                    log.debug("← %s %r", self.peer_id, linha[:200])
                    # [REQUISITO] (spec: Transporte e Codificação) não é JSON: ERROR e fecha
                    self._erro_e_fecha(exc.code, exc.message)
                    return
                log.debug("← %s %s", self.peer_id, linha.decode("utf-8", errors="replace").rstrip())
                if self._fechando:
                    continue
                try:
                    self._on_message(self, msg)
                except Exception:  # um bug no tratamento não pode derrubar a conexão inteira
                    log.exception("Erro tratando mensagem de %s", self.peer_id)
        except asyncio.CancelledError:
            return
        except OSError as exc:
            # [REQUISITO] (spec: Transporte e Codificação) erro de leitura fecha a conexão
            motivo = f"erro de leitura: {exc!r}"
        if self._fechando:
            # já estávamos fechando (ex.: mandamos BYE_OK): deixa a escrita terminar
            return
        self._fechando = True
        self.close_reason = motivo
        self._finalizar(motivo)

    def _erro_e_fecha(self, codigo: str, texto: str) -> None:
        erro = build("ERROR", src=self.my_id, dst=self.peer_id, code=codigo, message=texto)
        self.send(erro)
        log.warning("ERROR %s para %s: %s (fechando a conexão)", codigo, self.peer_id, texto)
        self.close(f"protocolo violado: {codigo}", flush=True)


def _tem_laco_rodando() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


class PeerServer:
    """Lado servidor e lado cliente das conexões entre peers, mais a tabela de conexões atuais."""

    def __init__(self, my_id: str, *, listen_host: str, listen_port: int, bind_ip: str | None = None,
                 connect_timeout: float = 5.0) -> None:
        self.my_id = my_id
        self.listen_host = listen_host
        self.listen_port = listen_port
        self.port = listen_port
        self.bind_ip = bind_ip
        self.connect_timeout = connect_timeout
        self.current: dict[str, PeerConnection] = {}   # peer_id -> conexão atual (uma por vizinho)
        self._extras: set = set()                      # conexões fora da tabela (em desempate ou saindo)
        self._discando: set[str] = set()
        self._servidor: asyncio.base_events.Server | None = None
        self._tarefas: set[asyncio.Task] = set()
        # Ligações feitas pelo p2p_client.py:
        self.on_message = None    # (conn, msg) -> None     MessageRouter.handle
        self.on_peer_up = None    # (peer_id, conn) -> None
        self.on_peer_down = None  # (peer_id, conn, motivo) -> None
        self.on_conn_closed = None  # (conn) -> None        MessageRouter.connection_closed
        self.request = None       # async (conn, msg, tipos, timeout) -> dict | None
        self.probe = None         # async (conn, timeout) -> bool   KeepAlive.probe

    # ----- consultas ---------------------------------------------------------

    def get(self, peer_id: str):
        conn = self.current.get(peer_id)
        return conn if conn is not None and not conn.closed else None

    def all(self) -> list:
        return [c for c in self.current.values() if not c.closed]

    def send_to(self, peer_id: str, msg: dict) -> bool:
        """Manda pela conexão atual com aquele peer. False se não houver conexão."""
        conn = self.get(peer_id)
        if conn is None:
            log.debug("Sem conexão com %s; %s não enviada", peer_id, msg.get("type"))
            return False
        return conn.send(msg)

    # ----- lado servidor -----------------------------------------------------

    async def start(self) -> None:
        """bind + listen na listen_port. Com porta 0, o SO escolhe uma livre."""
        self._servidor = await asyncio.start_server(
            self._aceitar, host=self.listen_host, port=self.listen_port, limit=MAX_LINE)
        socket_ = self._servidor.sockets[0]
        self.port = socket_.getsockname()[1]
        log.info("Listening on %s:%d (aceitando conexões de outros peers)", self.listen_host, self.port)

    def stop_listening(self) -> None:
        if self._servidor is not None:
            self._servidor.close()

    async def wait_closed(self, timeout: float = 1.0) -> None:
        if self._servidor is None:
            return
        try:
            await asyncio.wait_for(self._servidor.wait_closed(), timeout)
        except (asyncio.TimeoutError, OSError):
            pass

    async def _aceitar(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Conexão chegando: espera o HELLO, responde HELLO_OK e registra.

        [REQUISITO] (spec: HELLO / HELLO_OK) quem aceita responde HELLO_OK;
        até lá nenhuma outra mensagem é aceita.
        """
        endereco = writer.get_extra_info("peername")
        try:
            linha = await asyncio.wait_for(reader.readuntil(b"\n"), HANDSHAKE_TIMEOUT)
        except asyncio.TimeoutError:
            log.info("Conexão de %s sem HELLO em %.0f s; fechando", endereco, HANDSHAKE_TIMEOUT)
            writer.close()
            return
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
            writer.close()
            return

        try:
            msg = decode_line(linha)
        except ProtocolError as exc:
            # Ex.: um cliente do Minecraft que viu o nosso anúncio na LAN e tentou entrar
            log.info("Conexão de %s mandou algo que não é JSON; ERROR bad_json e fecha", endereco)
            await self._erro_cru(writer, None, ERR_BAD_JSON, exc.message)
            return
        log.debug("← %s %s", endereco, linha.decode("utf-8", errors="replace").rstrip())

        if ttl_invalido(msg):
            # [REQUISITO] (spec: Envelope comum) ttl diferente de 1: descartada, sem resposta.
            # Sem um HELLO válido não há conexão, então fechamos.
            log.info("Conexão de %s mandou ttl=%r; mensagem descartada e conexão fechada", endereco, msg.get("ttl"))
            writer.close()
            return
        if msg.get("type") != "HELLO":
            await self._erro_cru(writer, msg, ERR_INVALID_STATE, "a primeira mensagem precisa ser HELLO")
            return
        # [REQUISITO] (spec: Envelope comum) envelope e campos do HELLO; [DECISÃO 1] msg_id pode faltar
        problema = check_envelope(msg) or check_fields(msg)
        peer_id = msg.get("peer_id")
        if problema or not is_peer_id(peer_id):
            await self._erro_cru(writer, msg, ERR_BAD_REQUEST, problema or "peer_id fora do formato name@namespace")
            return
        if peer_id == self.my_id:
            log.warning("Recebi HELLO com o meu próprio peer_id (%s) de %s; fechando", peer_id, endereco)
            writer.close()
            return
        versao = msg.get("version")
        if versao is not None and versao != PROTOCOL_VERSION:
            log.warning("%s usa a versão %s do protocolo (a nossa é %s)", peer_id, versao, PROTOCOL_VERSION)

        # [DECISÃO 1] se o HELLO veio sem msg_id, o HELLO_OK leva um novo
        resposta = hello("HELLO_OK", self.my_id, msg_id=msg.get("msg_id") if isinstance(msg.get("msg_id"), str) else None)
        try:
            writer.write(encode_line(resposta))
            await asyncio.wait_for(writer.drain(), DRAIN_TIMEOUT)
        except (OSError, asyncio.TimeoutError):
            writer.close()
            return
        log.debug("→ %s %s", peer_id, encode_line(resposta).decode("utf-8").rstrip())

        features = features_of(msg)
        conn = PeerConnection(my_id=self.my_id, peer_id=peer_id, direction="inbound", opened_by=peer_id,
                              features=features, reader=reader, writer=writer, via="inbound",
                              on_message=self._entregar, on_closed=self._conexao_fechou)
        conn.start()
        lista = msg.get("features") if isinstance(msg.get("features"), list) else []
        log.info("Inbound connected: %s (features=%s)", peer_id, ",".join(str(f) for f in lista) or "-")
        self.register(conn)

    async def _erro_cru(self, writer: asyncio.StreamWriter, msg: dict | None, codigo: str, texto: str,
                        dst: str | None = None) -> None:
        """ERROR antes do handshake (ainda não existe PeerConnection) e fecha.

        [REQUISITO] (spec: Envelope comum) o ERROR leva src e, quando dá para saber
        quem é o outro lado (peer_id do HELLO ou o peer que discamos), também dst.
        [REQUISITO] (spec: Observabilidade e Logs) o JSON bruto vai para o log DEBUG.
        """
        extra = {}
        if isinstance(msg, dict) and isinstance(msg.get("msg_id"), str):
            extra["ref_msg_id"] = msg["msg_id"]   # só quando dá para identificar (spec: ERROR)
        if dst is None and isinstance(msg, dict) and is_peer_id(msg.get("peer_id")):
            dst = msg["peer_id"]
        erro = build("ERROR", src=self.my_id, dst=dst, code=codigo, message=texto, **extra)
        linha = encode_line(erro)
        log.debug("→ %s %s", dst or writer.get_extra_info("peername"), linha.decode("utf-8").rstrip())
        try:
            writer.write(linha)
            await asyncio.wait_for(writer.drain(), DRAIN_TIMEOUT)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()   # fecha mesmo se a tarefa for cancelada no meio (ex.: /quit)

    # ----- lado cliente ------------------------------------------------------

    async def dial(self, peer_id: str, candidatos: list[tuple[str, int, str]]):
        """Tenta conectar no peer, testando os endereços na ordem.

        candidatos: lista de (ip, porta, via). via diz de onde veio o endereço
        (lan, loopback ou rdv) e aparece no /conn.
        Devolve (conexão, None) ou (None, último erro).
        """
        if peer_id in self._discando:
            return None, "discagem já em andamento"
        self._discando.add(peer_id)
        ultimo_erro: object = "nenhum endereço para tentar"
        try:
            for ip, porta, via in candidatos:
                existente = self.get(peer_id)
                if existente is not None:
                    return existente, None   # ele conectou em nós enquanto isso
                local = (self.bind_ip, 0) if self.bind_ip else None
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(ip, porta, limit=MAX_LINE, local_addr=local), self.connect_timeout)
                except (OSError, asyncio.TimeoutError) as exc:
                    ultimo_erro = exc
                    log.debug("Dial %s em %s:%d (%s) falhou: %r", peer_id, ip, porta, via, exc)
                    continue

                try:
                    pedido = hello("HELLO", self.my_id)
                    writer.write(encode_line(pedido))
                    await asyncio.wait_for(writer.drain(), DRAIN_TIMEOUT)
                    log.debug("→ %s %s", peer_id, encode_line(pedido).decode("utf-8").rstrip())
                    linha = await asyncio.wait_for(reader.readuntil(b"\n"), HANDSHAKE_TIMEOUT)
                    resposta = decode_line(linha)
                    log.debug("← %s %s", peer_id, linha.decode("utf-8", errors="replace").rstrip())
                except ProtocolError as exc:
                    # [REQUISITO] (spec: Transporte e Codificação) linha que não é JSON:
                    # ERROR bad_json e a conexão é fechada (vale para os dois lados)
                    await self._erro_cru(writer, None, ERR_BAD_JSON, exc.message, dst=peer_id)
                    ultimo_erro = f"handshake falhou: {exc!r}"
                    continue
                except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
                    writer.close()
                    ultimo_erro = f"handshake falhou: {exc!r}"
                    continue
                except BaseException:
                    writer.close()   # cancelado no meio (ex.: /quit): não deixa o socket aberto
                    raise

                if ttl_invalido(resposta):
                    # [REQUISITO] (spec: Envelope comum) ttl diferente de 1: descartada, sem resposta
                    writer.close()
                    ttl_recebido = resposta.get("ttl")
                    ultimo_erro = f"resposta ao HELLO com ttl={ttl_recebido!r} (descartada)"
                    continue
                if resposta.get("type") != "HELLO_OK":
                    await self._erro_cru(writer, resposta, ERR_INVALID_STATE,
                                         "a resposta ao HELLO precisa ser HELLO_OK", dst=peer_id)
                    ultimo_erro = "resposta ao HELLO não foi um HELLO_OK"
                    continue
                # [REQUISITO] (spec: Envelope comum) campo faltando ou com tipo errado: ERROR bad_request
                problema = check_envelope(resposta) or check_fields(resposta)
                if problema:
                    await self._erro_cru(writer, resposta, ERR_BAD_REQUEST, problema, dst=peer_id)
                    ultimo_erro = "HELLO_OK inválido: " + problema
                    continue
                remoto = resposta.get("peer_id")
                if remoto != peer_id:
                    # [ROBUSTEZ] endereço errado: ex.: tentamos 127.0.0.1:porta e quem
                    # responde é outro peer desta máquina que usa a mesma porta.
                    log.warning("%s:%d respondeu como %s, mas queríamos %s; tentando o próximo endereço",
                                ip, porta, remoto, peer_id)
                    writer.close()
                    ultimo_erro = "peer_id diferente do esperado"
                    continue

                conn = PeerConnection(my_id=self.my_id, peer_id=peer_id, direction="outbound",
                                      opened_by=self.my_id, features=features_of(resposta), reader=reader,
                                      writer=writer, via=via, on_message=self._entregar,
                                      on_closed=self._conexao_fechou)
                conn.start()
                lista = resposta.get("features") if isinstance(resposta.get("features"), list) else []
                log.info("Outbound connected: %s via %s:%d [%s] (features=%s)", peer_id, ip, porta, via,
                         ",".join(str(f) for f in lista) or "-")
                self.register(conn)
                return conn, None
            return None, ultimo_erro
        finally:
            self._discando.discard(peer_id)

    def _entregar(self, conn: PeerConnection, msg: dict) -> None:
        if self.on_message is not None:
            self.on_message(conn, msg)

    # ----- tabela de conexões e desempate ------------------------------------

    def register(self, conn) -> None:
        """Coloca a conexão nova na tabela, resolvendo duplicadas.

        [REQUISITO] (spec: HELLO / HELLO_OK, "Conexões duplicadas") como todos
        tentam conectar em todos, é comum dois peers abrirem conexões ao mesmo
        tempo um para o outro. Fica a conexão aberta pelo peer de MENOR peer_id
        (ordem lexicográfica); a outra é fechada com BYE reason "duplicate".
        Os dois lados aplicam a mesma regra e chegam ao mesmo resultado sem
        precisar combinar nada. É a mesma ideia (ordem total pelos ids) que a
        spec sugere para eleger o novo host no bônus de migração.
        """
        pid = conn.peer_id
        antiga = self.get(pid)
        if antiga is None:
            self._tornar_atual(conn)
            return

        if conn.opened_by == antiga.opened_by:
            # [DECISÃO 2] o mesmo lado abriu outra conexão: para ele a antiga
            # morreu (senão não teria aberto outra). Ficamos com a nova.
            log.info("Nova conexão com %s aberta pelo mesmo lado; substituindo a antiga", pid)
            self._tornar_atual(conn, saindo=antiga)
            antiga.close("substituída por conexão nova do mesmo lado", flush=False)
            return

        abridor_que_fica = min(self.my_id, pid)
        if conn.opened_by == abridor_que_fica:
            log.info("Duplicate connection with %s — keeping %s (lower peer_id)", pid, conn.direction)
            self._tornar_atual(conn, saindo=antiga)
            self._agendar(self.bye_and_close(antiga, "duplicate"))
        else:
            log.info("Duplicate connection with %s — keeping %s (lower peer_id)", pid, antiga.direction)
            # [ROBUSTEZ] a regra manda ficar com a antiga. Se ela estiver meio
            # aberta (o outro lado já a perdeu numa queda de rede), derrubar a nova
            # deixaria os dois sem conexão até o STALE (90 s). Então provamos a
            # antiga com um PING antes de decidir.
            self._extras.add(conn)
            self._agendar(self._provar_antiga(antiga, conn))

    def _tornar_atual(self, conn, saindo=None) -> None:
        self.current[conn.peer_id] = conn
        self._extras.discard(conn)
        if saindo is not None:
            self._extras.add(saindo)
        if self.on_peer_up is not None:
            self.on_peer_up(conn.peer_id, conn)

    async def _provar_antiga(self, antiga, nova) -> None:
        viva = await self.probe(antiga, PROBE_TIMEOUT) if self.probe is not None else True
        if nova.closed:
            return
        if viva and not antiga.closed and self.current.get(antiga.peer_id) is antiga:
            await self.bye_and_close(nova, "duplicate")
            return
        if self.current.get(nova.peer_id) is not nova:
            log.info("Conexão antiga com %s não respondeu à prova; ficando com a nova", nova.peer_id)
            self._tornar_atual(nova, saindo=antiga)
            antiga.close("sem PONG na prova do desempate", flush=False)

    async def bye_and_close(self, conn, motivo: str) -> None:
        """[REQUISITO] (spec: BYE / BYE_OK) manda BYE, espera BYE_OK por até 2 s e fecha."""
        if conn.closed:
            return
        msg = build("BYE", src=self.my_id, dst=conn.peer_id, reason=motivo)
        resposta = None
        if self.request is not None:
            resposta = await self.request(conn, msg, {"BYE_OK"}, BYE_TIMEOUT)
        else:
            conn.send(msg)
        if resposta is not None and resposta.get("type") == "BYE_OK":
            log.info("BYE_OK de %s (reason=%s)", conn.peer_id, motivo)
        conn.close(f"BYE enviado ({motivo})", flush=True)
        await conn.wait_closed(1.0)

    def _conexao_fechou(self, conn) -> None:
        """Chamado por toda conexão que fecha, atual ou não."""
        self._extras.discard(conn)
        if self.on_conn_closed is not None:
            self.on_conn_closed(conn)
        if self.current.get(conn.peer_id) is not conn:
            return   # era uma duplicada ou já substituída: ninguém precisa saber
        # Se existe outra conexão viva com o mesmo peer (a nova esperando o
        # desempate), ela assume em vez de avisarmos que o peer caiu.
        alternativa = next((c for c in self._extras if c.peer_id == conn.peer_id and not c.closed), None)
        if alternativa is not None:
            self._tornar_atual(alternativa)
            return
        del self.current[conn.peer_id]
        log.info("Conexão com %s encerrada: %s", conn.peer_id, conn.close_reason)
        # [ROBUSTEZ] o jogo e a PeerTable só ficam sabendo quando cai a ÚLTIMA
        # conexão com o peer; fechar uma duplicada não tira ninguém da partida.
        if self.on_peer_down is not None:
            self.on_peer_down(conn.peer_id, conn, conn.close_reason or "fechada")

    def _agendar(self, corrotina) -> None:
        tarefa = asyncio.ensure_future(corrotina)
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)

    def abort_extras(self) -> None:
        """No encerramento: derruba conexões que ficaram fora da tabela."""
        for conn in list(self._extras):
            conn.close("encerrando", flush=False)
