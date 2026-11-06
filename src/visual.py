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
visual.py: aparência do terminal (cores, bolinhas de status, barras de sinal e
o desenho da forca).

O que faz:
    Só formatação de texto. Não muda nada no protocolo nem no estado do jogo.

Onde entra no fluxo:
    O cli.py usa para montar as tabelas do /conn, /peers, /games, /rtt e
    /status; o main.py usa para colorir o nível do log no console.

Analogia Minecraft/Hamachi:
    - As bolinhas imitam o painel do Hamachi, que mostrava cada membro da rede
      com uma cor: cinza (offline), verde piscando (tentando conectar), verde
      (conexão direta), vermelho (tráfego bloqueado) e azul (conexão por
      relay, passando pelos servidores da LogMeIn).
      A nossa PeerTable tem quase os mesmos estados. A azul não existe aqui
      porque a spec diz "não há relay nem múltiplos saltos": ou a conexão TCP
      é direta, ou não existe.
    - As barras de sinal imitam as barrinhas de ping da lista do TAB do
      Minecraft, que mostram a latência de cada jogador. Aqui a latência é o
      RTT medido pelo PING/PONG (keep_alive.py).

Categoria: [FLAVOUR] (o arquivo inteiro). Nada aqui é exigido pela spec, a não
ser o desenho da forca, que atende à "exibição da forca" do critério 5.
"""
from __future__ import annotations

import os
import sys

_usar_cor = False

_CODIGOS = {
    "verde": "32", "vermelho": "31", "amarelo": "33", "azul": "34", "magenta": "35",
    "ciano": "36", "cinza": "90", "negrito": "1", "piscando": "5",
}


def configure(color: bool) -> None:
    """Liga as cores só se pedirem, se a saída for um terminal e se NO_COLOR não estiver definido.

    Em arquivo de log e em saída redirecionada não vai cor nenhuma.
    """
    global _usar_cor
    _usar_cor = bool(color) and sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def paint(texto: str, *estilos: str) -> str:
    """Aplica cor ANSI (ex.: paint("ok", "verde", "negrito"))."""
    if not _usar_cor or not estilos:
        return texto
    codigos = ";".join(_CODIGOS[e] for e in estilos if e in _CODIGOS)
    return "\x1b[" + codigos + "m" + texto + "\x1b[0m"


# [FLAVOUR] bolinhas de status no estilo do Hamachi
_BOLINHAS = {
    "CONNECTED": ("●", ("verde",)),
    "CONNECTING": ("●", ("verde", "piscando")),
    "DISCOVERED": ("○", ("verde",)),
    "STALE": ("●", ("vermelho",)),
    "GONE": ("○", ("cinza",)),
}


def dot(state: str) -> str:
    simbolo, estilos = _BOLINHAS.get(state, ("?", ()))
    return paint(simbolo, *estilos)


def legend() -> str:
    """Legenda das bolinhas, com a observação sobre a azul do Hamachi."""
    return ("legenda: " + dot("CONNECTED") + " conectado  " + dot("CONNECTING") + " conectando  "
            + dot("DISCOVERED") + " descoberto  " + dot("STALE") + " caiu (STALE)  "
            + dot("GONE") + " fora (GONE)  | a bolinha azul do Hamachi (relay) não existe aqui: a spec não tem relay")


# [FLAVOUR] barras de sinal no estilo da lista do TAB do Minecraft.
# Os cortes (150, 300, 600 e 1000 ms) são os que o Minecraft Java usa nas
# barrinhas de ping, até onde conseguimos apurar.
_CORTES_MS = [(150, 5), (300, 4), (600, 3), (1000, 2)]


def signal_bars(rtt_ms: float | None) -> str:
    """Cinco barrinhas: quanto menor o RTT, mais barras cheias."""
    if rtt_ms is None:
        return paint("·····", "cinza")
    barras = 1
    for limite, quantidade in _CORTES_MS:
        if rtt_ms < limite:
            barras = quantidade
            break
    cor = "verde" if barras >= 4 else ("amarelo" if barras == 3 else "vermelho")
    return paint("▮" * barras, cor) + paint("▯" * (5 - barras), "cinza")


def format_rtt(rtt_ms: float | None) -> str:
    return "--" if rtt_ms is None else f"{rtt_ms:.1f} ms"


# Desenho da forca: 7 estágios, de 0 a 6 erros.
def gallows(vidas: int, vidas_iniciais: int) -> list[str]:
    """Desenha a forca de acordo com as vidas perdidas.

    Se a partida tiver mais ou menos de 6 vidas, os erros são convertidos para
    os 6 estágios do boneco.
    """
    perdidas = max(vidas_iniciais - vidas, 0)
    estagio = 0 if vidas_iniciais <= 0 else round(perdidas * 6 / vidas_iniciais)
    estagio = max(0, min(6, estagio))
    cabeca = "  O   |" if estagio >= 1 else "      |"
    if estagio >= 4:
        tronco = " /|\\  |"
    elif estagio == 3:
        tronco = " /|   |"
    elif estagio == 2:
        tronco = "  |   |"
    else:
        tronco = "      |"
    if estagio >= 6:
        pernas = " / \\  |"
    elif estagio == 5:
        pernas = " /    |"
    else:
        pernas = "      |"
    return ["  +---+", "  |   |", cabeca, tronco, pernas, "      |", "========="]


def spaced(masked: str) -> str:
    """Põe espaço entre as letras: _a_a vira _ a _ a (igual ao exemplo do /status da spec)."""
    return " ".join(masked)
