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
test_hangman.py: testes das regras do jogo (hangman.py), sem rede.

[BÔNUS] (spec: Critérios de Avaliação, bônus "testes unitários de hangman.py")
Cada teste cita o item das Regras do jogo da spec que ele confere.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apoio  # noqa: E402,F401  (trava a rede e coloca src/ no path)

from hangman import HangmanGame, TurnOrder, is_valid_word, normalize, word_hash  # noqa: E402


class TestNormalizacao(unittest.TestCase):
    def test_minusculas_e_sem_acento(self):
        # Regra 2: o host normaliza (minúsculas, sem acento)
        self.assertEqual(normalize("  Ação "), "acao")
        self.assertEqual(normalize("LATÊNCIA"), "latencia")
        self.assertEqual(normalize("pinguim"), "pinguim")

    def test_validade(self):
        # Regra 2: só a-z, de 3 a 20 letras
        self.assertTrue(is_valid_word("abc"))
        self.assertTrue(is_valid_word("a" * 20))
        self.assertFalse(is_valid_word("ab"))
        self.assertFalse(is_valid_word("a" * 21))
        self.assertFalse(is_valid_word("guarda-chuva"))
        self.assertFalse(is_valid_word("duas palavras"))
        self.assertFalse(is_valid_word("cao1"))

    def test_hash_do_exemplo_da_spec(self):
        # O GAME_START de exemplo da spec usa a palavra "banana"
        self.assertEqual(word_hash("banana"),
                         "b493d48364afe44d11c0165cf470a4164d1e2609911ef998be868d46ade3de4e")


class TestRodizio(unittest.TestCase):
    def test_round_robin(self):
        # Regra 4: round-robin na ordem do GAME_START
        t = TurnOrder(["a", "b", "c"])
        self.assertEqual(t.current, "a")
        t.advance()
        self.assertEqual(t.current, "b")
        t.advance()
        t.advance()
        self.assertEqual(t.current, "a")

    def test_remover_quem_esta_na_vez_passa_para_o_seguinte(self):
        t = TurnOrder(["a", "b", "c"])
        t.advance()  # vez do b
        t.remove("b")
        self.assertEqual(t.current, "c")

    def test_remover_o_ultimo_da_lista_na_vez_volta_ao_inicio(self):
        t = TurnOrder(["a", "b", "c"])
        t.advance()
        t.advance()  # vez do c
        t.remove("c")
        self.assertEqual(t.current, "a")

    def test_remover_alguem_antes_mantem_a_vez(self):
        t = TurnOrder(["a", "b", "c"])
        t.advance()
        t.advance()  # vez do c
        t.remove("a")
        self.assertEqual(t.current, "c")

    def test_remover_alguem_depois_mantem_a_vez(self):
        t = TurnOrder(["a", "b", "c"])
        t.remove("c")
        self.assertEqual(t.current, "a")

    def test_volta_no_fim(self):
        t = TurnOrder(["a", "b"])
        t.remove("a")
        t.append("a")
        self.assertEqual(t.players, ["b", "a"])


class TestPartida(unittest.TestCase):
    def nova(self, palavra="banana", vidas=6, jogadores=("bob", "carol")):
        return HangmanGame(palavra, vidas, list(jogadores))

    def test_letra_certa_revela_todas_as_ocorrencias_e_pontua(self):
        # Regras 5 e 9
        g = self.nova()
        r = g.guess_letter("bob", "a")
        self.assertTrue(r.accepted)
        self.assertTrue(r.correct)
        self.assertEqual(g.masked, "_a_a_a")
        self.assertEqual(g.scores["bob"], 3)
        self.assertEqual(g.turns.current, "carol")  # regra 4: a vez passa mesmo acertando

    def test_letra_errada_custa_vida_e_vai_para_erradas(self):
        g = self.nova()
        r = g.guess_letter("bob", "e")
        self.assertTrue(r.accepted)
        self.assertFalse(r.correct)
        self.assertEqual(g.lives, 5)
        self.assertEqual(g.wrong_letters, ["e"])
        self.assertEqual(g.last_guess, {"player": "bob", "letter": "e", "correct": False})

    def test_letra_repetida_e_recusada_sem_gastar_turno(self):
        g = self.nova()
        g.guess_letter("bob", "a")
        r = g.guess_letter("carol", "a")
        self.assertFalse(r.accepted)
        self.assertEqual(r.reason, "letter_already_used")
        self.assertEqual(g.turns.current, "carol")

    def test_letra_errada_repetida_tambem_e_recusada(self):
        g = self.nova()
        g.guess_letter("bob", "x")
        g.guess_letter("carol", "a")
        r = g.guess_letter("bob", "x")
        self.assertEqual(r.reason, "letter_already_used")
        self.assertEqual(g.lives, 5)

    def test_fora_da_vez(self):
        g = self.nova()
        r = g.guess_letter("carol", "a")
        self.assertFalse(r.accepted)
        self.assertEqual(r.reason, "not_your_turn")

    def test_fora_da_vez_tem_prioridade_sobre_formato(self):
        g = self.nova()
        r = g.guess_letter("carol", "12")
        self.assertEqual(r.reason, "not_your_turn")

    def test_letra_invalida(self):
        g = self.nova()
        self.assertEqual(g.guess_letter("bob", "ab").reason, "invalid_letter")
        self.assertEqual(g.guess_letter("bob", "1").reason, "invalid_letter")
        self.assertEqual(g.guess_letter("bob", "").reason, "invalid_letter")

    def test_letra_com_acento_e_normalizada(self):
        g = self.nova()
        r = g.guess_letter("bob", "Á")
        self.assertTrue(r.correct)

    def test_palavra_certa_vence_e_soma_as_escondidas(self):
        # Regras 6 e 9
        g = self.nova()
        g.guess_letter("bob", "a")       # bob: 3
        r = g.guess_word("carol", "banana")
        self.assertTrue(r.accepted and r.correct and r.finished)
        self.assertEqual(r.result, "WON")
        self.assertEqual(g.winner, "carol")
        self.assertEqual(g.scores, {"bob": 3, "carol": 3})  # b, n, n escondidas

    def test_palavra_errada_custa_vida_e_nao_revela(self):
        g = self.nova()
        r = g.guess_word("bob", "bonono")
        self.assertTrue(r.accepted)
        self.assertFalse(r.correct)
        self.assertEqual(g.lives, 5)
        self.assertEqual(g.masked, "______")

    def test_palavra_de_tamanho_diferente_e_palpite_errado(self):
        g = self.nova()
        r = g.guess_word("bob", "casa")
        self.assertTrue(r.accepted)
        self.assertFalse(r.correct)
        self.assertEqual(g.lives, 5)

    def test_palavra_invalida(self):
        g = self.nova()
        self.assertEqual(g.guess_word("bob", "ab").reason, "invalid_word")
        self.assertEqual(g.guess_word("bob", "ba-na").reason, "invalid_word")

    def test_vitoria_pela_ultima_letra(self):
        # Regra 8: WON quando a máscara não tem "_"
        g = self.nova("casa", 6, ["bob"])
        g.guess_letter("bob", "c")
        g.guess_letter("bob", "a")
        r = g.guess_letter("bob", "s")
        self.assertEqual(r.result, "WON")
        self.assertEqual(g.winner, "bob")
        self.assertEqual(g.scores["bob"], 4)

    def test_derrota_quando_acabam_as_vidas(self):
        # Regra 8: LOST quando lives == 0
        g = self.nova("casa", 2, ["bob"])
        g.guess_letter("bob", "x")
        r = g.guess_letter("bob", "z")
        self.assertEqual(r.result, "LOST")
        self.assertEqual(g.lives, 0)
        self.assertIsNone(g.winner)

    def test_depois_do_fim_nao_aceita_jogada(self):
        g = self.nova("casa", 1, ["bob"])
        g.guess_letter("bob", "x")
        self.assertEqual(g.guess_letter("bob", "c").reason, "game_not_running")

    def test_timeout_passa_a_vez_sem_tirar_vida(self):
        # Regra 7
        g = self.nova()
        quem = g.skip_turn_by_timeout()
        self.assertEqual(quem, "bob")
        self.assertEqual(g.turns.current, "carol")
        self.assertEqual(g.lives, 6)
        self.assertEqual(g.last_guess, {"player": "bob", "timeout": True})

    def test_quem_sai_deixa_o_rodizio_e_a_partida_continua(self):
        # Regra 10
        g = self.nova(jogadores=("bob", "carol", "dave"))
        g.remove_player("carol")
        self.assertEqual(g.turns.players, ["bob", "dave"])
        g.guess_letter("bob", "a")
        self.assertEqual(g.turns.current, "dave")

    def test_quem_volta_vai_para_o_fim(self):
        g = self.nova(jogadores=("bob", "carol", "dave"))
        g.remove_player("bob")
        g.readd_player("bob")
        self.assertEqual(g.turns.players, ["carol", "dave", "bob"])


if __name__ == "__main__":
    unittest.main()
