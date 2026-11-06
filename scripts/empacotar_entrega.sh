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
# empacotar_entrega.sh: gera o zip da entrega no Moodle.
#
# A entrega pede "somente os códigos-fonte" em zip (o relatório vai em PDF à
# parte). Entram: src/, tests/, scripts/, config.json, config.hamachi.json,
# words.txt, equipe.json e README.md. Ficam de fora: docs/ internos, o roteiro
# do agente, logs, caches e o clone do Rendezvous do professor (tools/).
#
# Uso: bash scripts/empacotar_entrega.sh [arquivo.zip]
# Antes: preencha equipe.json e rode python3 scripts/preencher_equipe.py
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
SAIDA="${1:-$RAIZ/entrega-pyp2p-forca.zip}"
cd "$RAIZ"

if grep -rq "<NOME_COMPLETO_1>" src/main.py; then
  echo "ATENÇÃO: o cabeçalho ainda tem os placeholders da equipe."
  echo "Preencha equipe.json e rode: python3 scripts/preencher_equipe.py"
fi

rm -f "$SAIDA"
zip -rq "$SAIDA" src tests scripts config.json config.hamachi.json words.txt equipe.json README.md \
  -x '*/__pycache__/*' '*.pyc' '*.log' '*.stdout'
echo "Gerado: $SAIDA"
unzip -l "$SAIDA" | tail -1
