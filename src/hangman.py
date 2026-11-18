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

import hashlib
import random
import re
import unicodedata
from dataclasses import dataclass

WORD_RE = re.compile(r"[a-z]{3,20}")
LETTER_RE = re.compile(r"[a-z]")


def normalize(texto: str) -> str:
    """Minúsculas e sem acento: "Ação" vira "acao" """
    decomposto = unicodedata.normalize("NFD", texto.strip().lower())
    return "".join(ch for ch in decomposto if not unicodedata.combining(ch))


def is_valid_word(palavra: str) -> bool:
    """Palavra válida: só a-z, de 3 a 20 letras, já normalizada."""
    return WORD_RE.fullmatch(palavra) is not None


def word_hash(palavra: str) -> str:
    """O host manda esse hash no GAME_START para provar a palavra sem revelá-la"""
    return hashlib.sha256(palavra.encode("utf-8")).hexdigest()


def load_words(caminho: str) -> list[str]:
    """Lê o words.txt (uma palavra por linha) e fica só com as válidas, sem repetir."""
    palavras: list[str] = []
    vistas: set[str] = set()
    with open(caminho, encoding="utf-8") as fh:
        for linha in fh:
            linha = linha.strip()
            if not linha or linha.startswith("#"):
                continue
            palavra = normalize(linha)
            if is_valid_word(palavra) and palavra not in vistas:
                vistas.add(palavra)
                palavras.append(palavra)
    return palavras


def pick_random(palavras: list[str]) -> str:
    return random.choice(palavras)


class TurnOrder:
    """Rodízio de turnos em round-robin."""

    def __init__(self, players: list[str]) -> None:
        self.players: list[str] = list(players)
        self.index = 0

    @property
    def current(self) -> str | None:
        """Quem joga agora (None se não sobrou ninguém)."""
        if not self.players:
            return None
        return self.players[self.index]

    def advance(self) -> None:
        """Passa a vez para o próximo da lista, voltando ao início no fim."""
        if self.players:
            self.index = (self.index + 1) % len(self.players)

    def remove(self, player: str) -> bool:
        """Tira um jogador do rodízio sem bagunçar de quem é a vez."""
        if player not in self.players:
            return False
        posicao = self.players.index(player)
        # ajusta o índice para ele continuar apontando para o mesmo jogador
        self.players.pop(posicao)
        if not self.players:
            self.index = 0
        elif posicao < self.index:
            self.index -= 1          # a lista andou uma casa para trás
        elif posicao == self.index:
            self.index %= len(self.players)  # o seguinte herda a vez
        return True

    def append(self, player: str) -> None:
        """Coloca no fim do rodízio (quem volta por rejoin vai para o fim)."""
        if player not in self.players:
            self.players.append(player)


@dataclass
class GuessOutcome:
    """Resultado de um palpite, do jeito que o host precisa para responder."""
    accepted: bool
    reason: str | None = None   # motivo da recusa, quando a jogada não foi aceita
    correct: bool | None = None
    finished: bool = False
    result: str | None = None   # "WON" ou "LOST" quando a jogada encerra a partida


class HangmanGame:
    """Estado de uma partida em andamento. Só o host tem um objeto destes."""

    def __init__(self, word: str, lives: int, players: list[str]) -> None:
        if not is_valid_word(word):
            raise ValueError("palavra inválida: use 3 a 20 letras a-z")
        if lives < 1:
            raise ValueError("a partida precisa de pelo menos 1 vida")
        self.word = word
        self.initial_lives = lives
        self.lives = lives
        self._revealed = [False] * len(word)
        self.tried_letters: set[str] = set()
        self.wrong_letters: list[str] = []
        self.turns = TurnOrder(players)
        self.ever_players: list[str] = list(players)
        self.scores: dict[str, int] = {p: 0 for p in players}
        self.result: str | None = None   # None enquanto a partida corre
        self.winner: str | None = None
        self.last_guess: dict | None = None

    @property
    def masked(self) -> str:
        """Palavra mascarada: letra revelada em minúscula, "_" no resto."""
        return "".join(ch if mostrada else "_" for ch, mostrada in zip(self.word, self._revealed))

    @property
    def hidden_count(self) -> int:
        return self._revealed.count(False)

    @property
    def running(self) -> bool:
        return self.result is None

    def _checar_vez(self, player: str) -> str | None:
        if not self.running:
            return "game_not_running"
        if player != self.turns.current:
            return "not_your_turn"
        return None

    def guess_letter(self, player: str, letra_bruta: str) -> GuessOutcome:
        """Palpite de letra
        Acertou: revela todas as ocorrências e soma 1 ponto por ocorrência.
        Errou: perde 1 vida e a letra vai para wrong_letters.
        Letra repetida (certa ou errada) é recusada e não gasta o turno.
        """
        motivo = self._checar_vez(player)
        if motivo:
            return GuessOutcome(False, motivo)
        letra = normalize(letra_bruta)
        if LETTER_RE.fullmatch(letra) is None:
            return GuessOutcome(False, "invalid_letter")
        if letra in self.tried_letters:
            return GuessOutcome(False, "letter_already_used")

        self.tried_letters.add(letra)
        posicoes = [i for i, ch in enumerate(self.word) if ch == letra and not self._revealed[i]]
        if posicoes:
            for i in posicoes:
                self._revealed[i] = True
            self.scores[player] = self.scores.get(player, 0) + len(posicoes)
            self.last_guess = {"player": player, "letter": letra, "correct": True}
            return self._depois_da_jogada(player, True)

        self.lives -= 1
        self.wrong_letters.append(letra)
        self.last_guess = {"player": player, "letter": letra, "correct": False}
        return self._depois_da_jogada(player, False)

    def guess_word(self, player: str, palavra_bruta: str) -> GuessOutcome:
        """Palpite da palavra inteira
        Certo: encerra com WON e soma as letras que ainda estavam escondidas.
        Errado: perde 1 vida e não revela nada.
        """
        motivo = self._checar_vez(player)
        if motivo:
            return GuessOutcome(False, motivo)
        palavra = normalize(palavra_bruta)
        if not is_valid_word(palavra):
            return GuessOutcome(False, "invalid_word")

        if palavra == self.word:
            self.scores[player] = self.scores.get(player, 0) + self.hidden_count
            self._revealed = [True] * len(self.word)
            self.last_guess = {"player": player, "word": palavra, "correct": True}
            return self._depois_da_jogada(player, True)

        self.lives -= 1
        self.last_guess = {"player": player, "word": palavra, "correct": False}
        return self._depois_da_jogada(player, False)

    def _depois_da_jogada(self, player: str, correct: bool) -> GuessOutcome:
        """Vê se a partida acabou; se não, passa a vez."""
        if self.hidden_count == 0:
            self.result = "WON"
            self.winner = player
        elif self.lives <= 0:
            self.lives = 0
            self.result = "LOST"
        else:
            self.turns.advance()
        return GuessOutcome(True, correct=correct, finished=self.result is not None, result=self.result)

    def skip_turn_by_timeout(self) -> str | None:
        """Timeout de turno: passa a vez sem tirar vida"""
        player = self.turns.current
        if player is None or not self.running:
            return None
        self.last_guess = {"player": player, "timeout": True}
        self.turns.advance()
        return player

    def remove_player(self, player: str) -> bool:
        return self.turns.remove(player)

    def readd_player(self, player: str) -> None:
        """Volta ao rodízio, no fim."""
        if player not in self.ever_players:
            self.ever_players.append(player)
        self.scores.setdefault(player, 0)
        self.turns.append(player)

    def abort(self) -> None:
        self.result = "ABORTED"
