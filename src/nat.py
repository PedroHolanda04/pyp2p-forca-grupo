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
nat.py: diagnóstico de NAT ("o problema que o Hamachi resolvia").

O que faz:
    1. Descobre o IP local que este computador usa para sair para a internet.
    2. Compara com o IP que o Rendezvous observou (o IP público, que volta na
       resposta do REGISTER) e conclui se o peer está atrás de NAT, com IP
       público direto, dentro de uma rede overlay (Hamachi, Radmin, Tailscale)
       ou usando um Rendezvous local.
    3. Explica por que uma discagem falhou: "refused" ou "timeout".
    4. Avisa quando o Linux é o do WSL (Windows). No WSL2 existe um NAT a
       mais entre o Linux e a rede de casa.

Onde entra no fluxo:
    O p2p_client.py chama classify() depois do REGISTER e escreve o resultado
    no log (a spec pede: "Peers atrás de NAT [...] deve ser registrado nos
    logs"). classify_dial_error() é usado quando uma conexão com outro peer
    falha. O comando /nat mostra tudo junto.

Conceitos de Redes:
    - NAT: o roteador de casa troca o IP privado (192.168.x.x) pelo IP público
      dele ao sair e anota numa tabela para quem devolver a resposta. Conexão
      que você abre funciona; conexão que chega de fora sem ninguém ter pedido
      não tem para onde ir e é descartada, a não ser que exista port forwarding.
    - CGNAT (100.64.0.0/10, RFC 6598): a operadora põe um segundo NAT na frente
      do seu. Aí nem o port forwarding no seu roteador resolve.
    - IP privado (RFC 1918): 10/8, 172.16/12, 192.168/16.
    - "refused" é um RST: a máquina existe, mas ninguém escuta na porta.
      "timeout" é um SYN sem resposta: em geral NAT ou firewall descartando.
    - NAT em camadas: no WSL2 o Linux é uma máquina virtual atrás de um NAT do
      Windows, que por sua vez está atrás do roteador. É o mesmo desenho do
      CGNAT: um NAT na frente do outro.

Analogia Minecraft/Hamachi:
    Era exatamente o problema de abrir servidor de Minecraft em casa: o amigo
    via "Connection timed out" porque o roteador descartava a conexão, e a
    saída era abrir a porta 25565 no 192.168.0.1 ou usar o Hamachi.
    O Hamachi dava a cada um um IP virtual na faixa 25.0.0.0/8 (até novembro de
    2012 era a 5.0.0.0/8) e montava túneis
    diretos entre os membros (com ajuda do servidor dele para atravessar o NAT,
    parecido com UDP hole punching); quando não dava, passava pelo relay (a
    bolinha azul). O Radmin VPN usa a faixa 26.0.0.0/8. O Tailscale usa
    100.64.0.0/10, a mesma faixa reservada para CGNAT.
    O Hamachi e o Radmin "ocupam" blocos que pertencem a outras organizações
    (o 25/8 é do Ministério da Defesa britânico) para não colidir com o
    192.168.x.x da casa de ninguém.

Categoria: [FLAVOUR] (o arquivo inteiro). O registro do NAT no log atende à nota
do REGISTER na spec; o resto é extra.
"""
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

    Truque: um socket UDP com connect() não manda pacote nenhum (UDP não tem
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
    """Traduz a falha de uma discagem em (tipo, explicação).

    Os dois primeiros são os erros clássicos de quem tentava entrar no servidor
    de Minecraft de um amigo.
    """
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


# -----------------------------------------------------------------------------
# WSL: o Linux que roda dentro do Windows
# -----------------------------------------------------------------------------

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
    """Diz se este Linux é o do WSL: "WSL2", "WSL1" ou None.

    [FLAVOUR] O kernel se identifica no osrelease. O do WSL2 é um kernel Linux
    de verdade, compilado pela Microsoft: "5.15.167.4-microsoft-standard-WSL2"
    (os mais antigos terminam em "-microsoft-standard"). No WSL1 não existe
    kernel Linux, e o texto é do tipo "4.4.0-19041-Microsoft".
    O parâmetro só existe para o teste.
    """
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
