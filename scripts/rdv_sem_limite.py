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
rdv_sem_limite.py: sobe o Rendezvous do professor (código dele, sem alteração)
com um limite de taxa altíssimo. SÓ PARA OS TESTES AUTOMÁTICOS NESTA MÁQUINA.

Por que existe:
    O servidor do professor aceita 50 requisições por minuto POR IP. No roteiro
    de testes, alice, bob e carol rodam no mesmo computador e, com timers
    curtos, passariam disso rápido. O main.py do professor não deixa mudar o
    limite pela linha de comando, então criamos o RendezvousServer direto,
    passando max_attempts. O protocolo é exatamente o mesmo.

Uso: python3 scripts/rdv_sem_limite.py --rdv-dir tools/pyp2p-rdv --host 127.0.0.1 --port 8080

Categoria: [TESTE]
"""
from __future__ import annotations

import argparse
import logging
import os
import sys


def main() -> None:
    parser = argparse.ArgumentParser(description="Rendezvous do professor sem limite de taxa (só para teste)")
    parser.add_argument("--rdv-dir", required=True, help="pasta do clone de github.com/mfcaetano/pyp2p-rdv")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--max-attempts", type=int, default=10**6)
    args = parser.parse_args()

    sys.path.insert(0, os.path.join(os.path.abspath(args.rdv_dir), "src", "rendezvous"))
    from rendezvous import RendezvousServer  # código do professor

    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s")
    try:
        # no commit 0fbdb32: RendezvousServer(host, port, max_attempts=50, window_seconds=60, block_time=60)
        servidor = RendezvousServer(args.host, args.port, max_attempts=args.max_attempts)
    except TypeError as exc:
        print(f"O RendezvousServer do professor mudou de assinatura ({exc}). Confira o commit em {args.rdv_dir}.")
        sys.exit(2)
    servidor.start()   # bloqueia: aceita conexões até ser encerrado


if __name__ == "__main__":
    main()
