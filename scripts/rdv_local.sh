#!/usr/bin/env bash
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
# rdv_local.sh: sobe o Rendezvous do professor, SEM MODIFICAÇÃO, nesta máquina.
#
# Para que serve:
#   - testar na LAN (todo mundo na mesma rede usa o IP desta máquina como rdv_host);
#   - o "modo Hamachi" [FLAVOUR]: rodar dentro de uma rede ZeroTier ou Tailscale
#     e usar o IP virtual desta máquina como rdv_host (veja docs/MODO_HAMACHI.md).
#
# Uso: bash scripts/rdv_local.sh [porta]     (padrão: 8080)
# Na primeira vez clona github.com/mfcaetano/pyp2p-rdv no commit 0fbdb32 em tools/.
# Categoria: [FLAVOUR] / [TESTE]
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
RDV="$RAIZ/tools/pyp2p-rdv"
PORTA="${1:-8080}"

if [ ! -d "$RDV/src/rendezvous" ]; then
  echo "Clonando o Rendezvous do professor em $RDV ..."
  git clone --quiet https://github.com/mfcaetano/pyp2p-rdv.git "$RDV"
  git -C "$RDV" checkout --quiet 0fbdb32
fi

# O servidor grava peers.json na pasta atual; deixamos isso dentro de tools/.
mkdir -p "$RAIZ/tools/rdv-dados"
cd "$RAIZ/tools/rdv-dados"
echo "Rendezvous escutando em 0.0.0.0:$PORTA (Ctrl+C para parar)"
exec python3 "$RDV/src/rendezvous/main.py" --host 0.0.0.0 --port "$PORTA" --log-mode console
