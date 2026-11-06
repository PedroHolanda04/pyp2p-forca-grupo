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
test_words.py: confere que toda linha do words.txt é uma palavra válida pela
spec (a-z, 3 a 20 letras), sem rede.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402

from hangman import is_valid_word, load_words  # noqa: E402

WORDS = os.path.join(apoio.RAIZ, "words.txt")


class TestWords(unittest.TestCase):
    def test_toda_linha_e_valida_sem_normalizar(self):
        with open(WORDS, encoding="utf-8") as fh:
            for numero, linha in enumerate(fh, start=1):
                linha = linha.strip()
                if not linha or linha.startswith("#"):
                    continue
                self.assertTrue(is_valid_word(linha), f"linha {numero}: {linha!r} não é válida")

    def test_sem_repeticao_e_com_bastante_palavra(self):
        palavras = load_words(WORDS)
        self.assertEqual(len(palavras), len(set(palavras)))
        self.assertGreaterEqual(len(palavras), 100)


if __name__ == "__main__":
    unittest.main()
