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
apoio.py: preparação comum dos testes unitários.

Todo arquivo de teste importa este módulo antes de qualquer coisa. Ele:
  1. coloca a pasta src/ no sys.path, para importar os módulos do programa;
  2. TRAVA A REDE: qualquer bind, connect, listen ou sendto em socket IPv4/IPv6,
     e qualquer consulta de DNS, levanta RedeProibida antes de chegar no
     sistema operacional.

Por que a trava existe:
    Os testes unitários testam a lógica (regras do jogo, validação, máquina de
    estados, desempate) sem rede nenhuma. A rede de verdade é testada pelo
    roteiro de integração (tests/integracao/cenarios.py), que só roda no Linux.
    A trava garante que nenhum teste unitário abra porta ou fale com servidor
    por engano.

    O asyncio cria internamente um par de sockets locais (socketpair, família
    AF_UNIX) para acordar o laço de eventos. Isso não é rede e continua
    liberado.
"""
from __future__ import annotations

import logging
import os
import socket
import sys

# Os testes provocam erros de propósito (ERROR bad_request, STALE...). Sem isto,
# o Python imprimiria esses avisos no meio do resultado dos testes.
logging.getLogger().addHandler(logging.NullHandler())

RAIZ =os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(RAIZ, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)


class RedeProibida(RuntimeError):
    """Um teste unitário tentou usar a rede."""


_FAMILIAS_DE_REDE = {socket.AF_INET, socket.AF_INET6}


def _metodo_travado(nome: str):
    original = getattr(socket.socket, nome)

    def guarda(self, *args, **kwargs):
        if self.family in _FAMILIAS_DE_REDE:
            raise RedeProibida(f"teste unitário tentou usar a rede ({nome})")
        return original(self, *args, **kwargs)

    return guarda


def _funcao_travada(nome: str):
    def guarda(*args, **kwargs):
        raise RedeProibida(f"teste unitário tentou usar a rede ({nome})")

    return guarda


if not getattr(socket, "_trava_de_rede_instalada", False):
    for _nome in ("bind", "connect", "connect_ex", "listen", "sendto"):
        setattr(socket.socket, _nome, _metodo_travado(_nome))
    for _nome in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "create_connection"):
        setattr(socket, _nome, _funcao_travada(_nome))
    socket._trava_de_rede_instalada = True
