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
import errno
import ipaddress
import socket
from dataclasses import dataclass

CGNAT = ipaddress.ip_network("100.64.0.0/10")

# Faixas das redes overlay populares para jogar em rede local pela internet
OVERLAYS = [
    ("Hamachi", ipaddress.ip_network("25.0.0.0/8")),
    ("Radmin VPN", ipaddress.ip_network("26.0.0.0/8")),
    ("Tailscale (faixa CGNAT 100.64/10)", CGNAT),
]


@dataclass
class NatVerdict:
    kind: str      # publico, nat, overlay, rdv_local, rdv_lan, desconhecido
    title: str     # resumo de uma linha
    detail: str    # explicação para o log e para o /nat


def local_ip_towards(host: str, port: int) -> str | None:
    """IP local usado para sair em direção a host:port.
    Um socket UDP com connect() não manda pacote nenhum (UDP não tem
    handshake), mas faz o sistema escolher a rota e o IP de saída. Depois é só
    perguntar o endereço local do socket.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, port))
            return s.getsockname()[0]
    except OSError:
        return None


def overlay_name(ip: str | None) -> str | None:
    """Nome da rede overlay se o IP estiver numa faixa conhecida."""
    if not ip:
        return None
    try:
        endereco = ipaddress.ip_address(ip)
    except ValueError:
        return None
    for nome, faixa in OVERLAYS:
        if endereco in faixa:
            return nome
    return None


def classify(local_ip: str | None, public_ip: str | None, listen_port: int) -> NatVerdict:
    """Compara o IP local com o IP público visto pelo Rendezvous."""
    # a ordem importa: primeiro os casos especiais, só depois a comparação de IPs
    if not public_ip:
        return NatVerdict("desconhecido", "ainda sem registro no Rendezvous", "")
    try:
        publico = ipaddress.ip_address(public_ip)
    except ValueError:
        return NatVerdict("desconhecido", f"IP público estranho: {public_ip}", "")
    try:
        local = ipaddress.ip_address(local_ip) if local_ip else None
    except ValueError:
        local = None

    if publico.is_loopback:
        return NatVerdict("rdv_local", "Rendezvous rodando nesta máquina (127.0.0.1)",
                          "o servidor vê o loopback: os peers desta máquina se acham sem passar por roteador")
    rede_virtual = overlay_name(public_ip)
    if rede_virtual and local is not None and local == publico:
        return NatVerdict("overlay", f"rede overlay: {rede_virtual}",
                          f"o Rendezvous está dentro da rede virtual e vê o seu IP virtual {public_ip}. "
                          "É o modo Hamachi: todo mundo se alcança mesmo atrás de NAT ou CGNAT")
    if publico.is_private or publico in CGNAT:
        return NatVerdict("rdv_lan", "Rendezvous na rede local",
                          f"o servidor vê o seu IP da LAN ({public_ip}); peers da mesma rede se conectam direto, "
                          "como no 'Abrir para LAN'")
    if local is not None and local == publico:
        return NatVerdict("publico", "IP público direto (sem NAT)",
                          f"outros peers conseguem abrir conexão com você na porta {listen_port}, "
                          "se nenhum firewall bloquear")
    if local is not None and (local.is_private or local in CGNAT):
        return NatVerdict("nat", "atrás de NAT",
                          f"IP local {local} é diferente do IP público {publico}. Conexões de entrada só chegam "
                          f"se a porta {listen_port} estiver encaminhada no roteador (o antigo 'abrir a porta "
                          "25565'). Sem isso, só funcionam as conexões que VOCÊ abrir: peers com IP público "
                          "conversam com você, mas outro peer atrás de NAT não. Era para isso que o Hamachi servia")
    return NatVerdict("nat", "provavelmente atrás de NAT",
                      f"o IP público {publico} não está em nenhuma interface desta máquina")


def classify_dial_error(erro: object) -> tuple[str, str]:
    """Traduz o erro da discagem em um tipo curto e uma explicação."""
    if isinstance(erro, ConnectionRefusedError):
        return "refused", ("RST: a máquina respondeu, mas ninguém escuta nessa porta "
                           "(o 'Connection refused' do Minecraft)")
    if isinstance(erro, (asyncio.TimeoutError, TimeoutError)) or (
            isinstance(erro, OSError) and erro.errno == errno.ETIMEDOUT):
        return "timeout", ("SYN sem resposta: em geral NAT ou firewall descartando o pacote "
                           "(o 'Connection timed out' do Minecraft); peer provavelmente atrás de NAT")
    if isinstance(erro, OSError) and erro.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH):
        return "unreachable", "sem rota até esse endereço (rede inalcançável)"
    if isinstance(erro, ConnectionResetError):
        return "reset", "a conexão foi derrubada pelo outro lado (RST)"
    if isinstance(erro, str):
        return "handshake", erro
    return "erro", repr(erro)

NOTA_WSL = {
    "WSL2": ("WSL2: este Linux roda numa máquina virtual do Windows. No modo de rede padrão (NAT) existe "
             "um NAT a mais entre ele e a rede de casa, e o IP local (em geral 172.x) é o da rede virtual "
             "do WSL. Na mesma máquina tudo funciona como num Linux instalado; conexões vindas de OUTRA "
             "máquina só chegam com o modo espelhado do WSL (networkingMode=mirrored) ou com a rede overlay "
             "instalada dentro do WSL (veja docs/MODO_HAMACHI.md)"),
    "WSL1": ("WSL1: a rede é a do próprio Windows, sem NAT a mais, mas o WSL1 não tem um kernel Linux de "
             "verdade (o Windows traduz as chamadas de sistema); para este trabalho, prefira o WSL2"),
}


def wsl_version(osrelease: str | None = None) -> str | None:
    """Diz se este Linux é o do WSL: "WSL2", "WSL1" ou None."""
    if osrelease is None:
        try:
            with open("/proc/sys/kernel/osrelease", encoding="utf-8") as fh:
                osrelease = fh.read()
        except OSError:
            return None   # macOS, ou um sistema sem /proc
    texto = osrelease.strip().lower()
    if "microsoft-standard" in texto or "wsl2" in texto:
        return "WSL2"
    if "microsoft" in texto:
        return "WSL1"
    return None


def wsl_note(versao: str | None) -> str | None:
    """Explicação para o log e para o /nat; None fora do WSL."""
    if versao is None:
        return None
    return NOTA_WSL.get(versao)
