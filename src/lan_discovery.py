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
lan_discovery.py: "Abrir para LAN" de verdade, com o protocolo do Minecraft.

O que faz:
    A cada 1,5 s manda um datagrama UDP multicast para 224.0.2.60:4445 com o
    texto [MOTD]PyP2P-Forca <peer_id> | <status>[/MOTD][AD]<porta>[/AD], que é
    exatamente o formato que o Minecraft usa quando alguém clica em "Abrir para
    LAN". E escuta os anúncios dos outros.

Para que serve no nosso protocolo:
    Só para ESCOLHER O ENDEREÇO de conexão. Quem está na rede (membership)
    continua sendo decidido pelo Rendezvous, como a spec manda. Isso resolve um
    problema real: dois peers na mesma casa aparecem no Rendezvous com o MESMO
    IP público, e conectar no IP público de dentro da própria rede exige port
    forwarding e "hairpin NAT" no roteador, o que quase nunca funciona. Se o
    peer anunciou na LAN, conectamos pelo IP da LAN e nem passamos pelo
    roteador. Não muda nada no protocolo entre peers: a conexão TCP, o HELLO e
    o resto são iguais.

Conceitos de Redes:
    - multicast IP: um datagrama entregue a todos que entraram no grupo
      (IGMP); com TTL 1 ele não passa do roteador, fica na rede local;
    - o IP do anunciante vem do endereço de ORIGEM do datagrama, não de um
      campo do texto, igualzinho ao Rendezvous, que anota o IP de origem da
      conexão;
    - na linguagem do ICE (RFC 8445, usado no WebRTC): o anúncio da LAN dá o
      "host candidate", o Rendezvous dá o endereço público (algo como um
      "server reflexive") e o relay do Hamachi seria o "relayed".

Analogia Minecraft/Hamachi:
    É o mesmo pacote do Minecraft: abra o Minecraft na mesma rede, vá em
    Multijogador, e o nosso peer aparece na lista de mundos LAN (se clicar,
    não entra, claro: a porta fala JSON, não o protocolo do Minecraft). E se
    alguém abrir um mundo do Minecraft para LAN, o nosso log mostra.
    Na época do Hamachi, o mundo LAN às vezes não aparecia porque o Windows
    mandava o multicast pela placa de rede física, e não pela do Hamachi (o
    truque era mexer na ordem dos adaptadores). Aqui é a opção lan_interface.

Categoria: [FLAVOUR] (o arquivo inteiro). Ligado por padrão, desliga com --no-lan.
Se falhar (rede sem multicast, Wi-Fi que isola os clientes), só avisa no log e o
programa segue normal.
"""
from __future__ import annotations

import asyncio
import logging
import re
import socket
import time

from protocol import clean_text, is_peer_id

log = logging.getLogger("LAN")

PREFIXO = "PyP2P-Forca "
_RE_MOTD = re.compile(r"\[MOTD\](.*?)\[/MOTD\]", re.S)
_RE_AD = re.compile(r"\[AD\](.*?)\[/AD\]", re.S)
VALIDADE = 10.0   # segundos que um anúncio continua valendo


def build_announcement(peer_id: str, porta: int, status: str) -> bytes:
    """Monta o anúncio no formato do Minecraft: [MOTD]texto[/MOTD][AD]porta[/AD]."""
    return f"[MOTD]{PREFIXO}{peer_id} | {status}[/MOTD][AD]{porta}[/AD]".encode("utf-8")


def parse_announcement(dados: bytes) -> tuple[str, int | None] | None:
    """Lê (motd, porta) de um anúncio. Porta None se não for número válido."""
    texto = dados.decode("utf-8", errors="replace")
    motd = _RE_MOTD.search(texto)
    anuncio = _RE_AD.search(texto)
    if motd is None or anuncio is None:
        return None
    bruto = anuncio.group(1).strip()
    porta = int(bruto) if bruto.isdigit() and 1 <= int(bruto) <= 65535 else None
    return motd.group(1), porta


def peer_id_from_motd(motd: str) -> str | None:
    """Se o anúncio for de um peer nosso, devolve o peer_id; se for do Minecraft, None."""
    if not motd.startswith(PREFIXO):
        return None
    candidato = motd[len(PREFIXO):].split(" ", 1)[0]
    return candidato if is_peer_id(candidato) else None


class _ProtocoloUDP(asyncio.DatagramProtocol):
    def __init__(self, dono: LanDiscovery) -> None:
        self.dono = dono

    def datagram_received(self, data: bytes, addr) -> None:
        self.dono.on_datagram(data, addr)

    def error_received(self, exc: Exception) -> None:
        log.debug("Erro no socket UDP da LAN: %r", exc)


class LanDiscovery:
    """Anuncia este peer na rede local e anota quem mais anunciou."""

    def __init__(self, my_id: str, *, group: str, port: int, interval: float, interface_ip: str | None,
                 listen_port_fn, status_fn) -> None:
        self.my_id = my_id
        self.group = group
        self.port = port
        self.interval = interval
        self.interface_ip = interface_ip
        self._porta_tcp = listen_port_fn     # devolve a listen_port atual
        self._status = status_fn             # devolve o texto do status (ex.: "partida aberta 1/4")
        self.peers: dict[str, tuple[str, int, float]] = {}       # peer_id -> (ip, porta, visto_em)
        self.mc_worlds: dict[tuple[str, int], tuple[str, float]] = {}
        self.active = False
        self._transporte = None
        self._tarefa = None

    async def start(self) -> bool:
        try:
            sock = self._criar_socket()
        except OSError as exc:
            log.warning("Descoberta na LAN desligada (%s); o programa segue normal sem ela", exc)
            return False
        loop = asyncio.get_running_loop()
        self._transporte, _ = await loop.create_datagram_endpoint(lambda: _ProtocoloUDP(self), sock=sock)
        self._tarefa = asyncio.ensure_future(self._anunciar())
        self.active = True
        log.info("Abrir para LAN: anunciando %s em %s:%d a cada %.1f s (mesmo formato do Minecraft)",
                 self.my_id, self.group, self.port, self.interval)
        return True

    def _criar_socket(self) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            # vários processos na mesma máquina (alice, bob, carol) escutam a mesma porta UDP
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            s.bind(("", self.port))
            interface = self.interface_ip or "0.0.0.0"
            # entrar no grupo multicast (o kernel manda o IGMP join)
            pedido = socket.inet_aton(self.group) + socket.inet_aton(interface)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, pedido)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)    # não sai da rede local
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)   # peers da mesma máquina se ouvem
            if self.interface_ip:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(self.interface_ip))
            s.setblocking(False)
        except OSError:
            s.close()
            raise
        return s

    async def _anunciar(self) -> None:
        while True:
            try:
                anuncio = build_announcement(self.my_id, self._porta_tcp(), self._status())
                self._transporte.sendto(anuncio, (self.group, self.port))
            except OSError as exc:
                log.debug("Anúncio na LAN falhou: %r", exc)
            await asyncio.sleep(self.interval)

    def on_datagram(self, dados: bytes, endereco) -> None:
        lido = parse_announcement(dados)
        if lido is None:
            return
        motd, porta = lido
        ip = endereco[0]   # o IP vem da origem do datagrama, como no Minecraft e no Rendezvous
        peer_id = peer_id_from_motd(motd)
        if peer_id is not None:
            if peer_id == self.my_id or porta is None:
                return
            novo = peer_id not in self.peers
            self.peers[peer_id] = (ip, porta, time.monotonic())
            if novo:
                log.info("Peer na rede local: %s em %s:%d (anúncio 'Abrir para LAN')", peer_id, ip, porta)
            return
        # Não é nosso: é um mundo do Minecraft aberto para LAN de verdade
        chave = (ip, porta or 25565)
        nome = clean_text(motd, 60)
        if chave not in self.mc_worlds:
            log.info("Mundo do Minecraft aberto na rede: '%s' em %s:%d", nome, ip, chave[1])
        self.mc_worlds[chave] = (nome, time.monotonic())

    def fresh(self, peer_id: str, max_age: float = VALIDADE) -> tuple[str, int] | None:
        """Endereço da LAN de um peer, se ele anunciou há pouco tempo."""
        visto = self.peers.get(peer_id)
        if visto is None or time.monotonic() - visto[2] > max_age:
            return None
        return visto[0], visto[1]

    def stop(self) -> None:
        if self._tarefa is not None:
            self._tarefa.cancel()
        if self._transporte is not None:
            self._transporte.close()
        self.active = False
