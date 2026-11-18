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

import os
import sys

_usar_cor = False

_CODIGOS = {
    "verde": "32", "vermelho": "31", "amarelo": "33", "azul": "34", "magenta": "35",
    "ciano": "36", "cinza": "90", "negrito": "1", "piscando": "5",
}


def configure(color: bool) -> None:
    """Liga as cores só se pedirem, se a saída for um terminal e se NO_COLOR não estiver definido."""
    global _usar_cor
    _usar_cor = bool(color) and sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def paint(texto: str, *estilos: str) -> str:
    """Aplica cor ANSI (ex.: paint("ok", "verde", "negrito"))."""
    if not _usar_cor or not estilos:
        return texto
    codigos = ";".join(_CODIGOS[e] for e in estilos if e in _CODIGOS)
    return "\x1b[" + codigos + "m" + texto + "\x1b[0m"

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
    """Põe espaço entre as letras: _a_a vira _ a _ a."""
    return " ".join(masked)
