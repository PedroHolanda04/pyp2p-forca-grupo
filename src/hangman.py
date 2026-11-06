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
hangman.py: regras do jogo da forca, sem nada de rede.

O que faz:
    Normaliza e valida palavras, guarda a palavra secreta, a máscara, as letras
    tentadas, as vidas, a pontuação e o rodízio de turnos. Decide se cada
    palpite é aceito, se acertou e se a partida acabou.

Onde entra no fluxo:
    Só o game_host.py usa a classe HangmanGame, porque o host é a única fonte
    do estado da partida. O game_player.py usa word_hash() para conferir o hash
    no GAME_OVER. A spec recomenda que este módulo não importe nada de rede,
    para dar para testar as regras sozinhas (tests/unit/test_hangman.py).

Conceitos:
    - estado autoritativo: só um nó (o host) decide o que vale;
    - compromisso (commitment) com SHA-256: o host publica o hash da palavra no
      GAME_START e revela a palavra no GAME_OVER; assim não consegue trocar a
      palavra no meio da partida sem os jogadores perceberem.

Categoria predominante: [REQUISITO] (spec: Regras do jogo, itens 1 a 10)
"""
from __future__ import annotations

import hashlib
import random
import re
import unicodedata
from dataclasses import dataclass

# [REQUISITO] (spec: Regras do jogo, item 2) só letras a-z, de 3 a 20.
WORD_RE = re.compile(r"[a-z]{3,20}")
LETTER_RE = re.compile(r"[a-z]")


def normalize(texto: str) -> str:
    """Minúsculas e sem acento: "Ação" vira "acao".

    [REQUISITO] (spec: Regras do jogo, item 2) o host normaliza a palavra do
    /create. Usamos a decomposição NFD do Unicode: "ã" vira "a" + til
    combinante, e o til é jogado fora.
    """
    decomposto = unicodedata.normalize("NFD", texto.strip().lower())
    return "".join(ch for ch in decomposto if not unicodedata.combining(ch))


def is_valid_word(palavra: str) -> bool:
    """Palavra válida: só a-z, de 3 a 20 letras, já normalizada."""
    return WORD_RE.fullmatch(palavra) is not None


def word_hash(palavra: str) -> str:
    """SHA-256 em hexadecimal minúsculo da palavra normalizada.

    [REQUISITO] (spec: GAME_START, campo word_hash) o jogador recalcula este
    hash no GAME_OVER para conferir que o host não trocou a palavra.
    """
    return hashlib.sha256(palavra.encode("utf-8")).hexdigest()


def load_words(caminho: str) -> list[str]:
    """Lê o words.txt (uma palavra por linha) e fica só com as válidas, sem repetir.

    Linhas vazias e linhas que começam com # são ignoradas.
    """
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
    """Sorteia uma palavra (usado no /create --random)."""
    return random.choice(palavras)


class TurnOrder:
    """Rodízio de turnos em round-robin.

    [REQUISITO] (spec: Regras do jogo, item 4) a ordem é a do GAME_START e o
    turno passa para o próximo depois de toda jogada aceita, acertando ou não.
    [REQUISITO] (spec: Regras do jogo, item 10) quem sai é removido do rodízio.
    """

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
        """Tira um jogador do rodízio sem bagunçar de quem é a vez.

        Se quem saiu era o da vez, a vez vai para o seguinte da lista.
        """
        if player not in self.players:
            return False
        posicao = self.players.index(player)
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
    reason: str | None = None   # motivo da recusa (spec: GUESS_RESULT, campo reason)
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
        # [REQUISITO] (spec: Regras do jogo, item 3) modo cooperativo: uma forca
        # só, com vidas compartilhadas por todos os jogadores.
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

    # ----- leitura do estado ------------------------------------------------

    @property
    def masked(self) -> str:
        """Palavra mascarada: letra revelada em minúscula, "_" no resto (spec: STATE)."""
        return "".join(ch if mostrada else "_" for ch, mostrada in zip(self.word, self._revealed))

    @property
    def hidden_count(self) -> int:
        """Quantas posições ainda estão escondidas."""
        return self._revealed.count(False)

    @property
    def running(self) -> bool:
        return self.result is None

    # ----- jogadas ----------------------------------------------------------

    def _checar_vez(self, player: str) -> str | None:
        """[DECISÃO 4] a vez é checada antes do formato do palpite.

        Assim quem joga fora da vez sempre recebe not_your_turn (cenário 4 da
        spec), mesmo mandando uma letra inválida.
        """
        if not self.running:
            return "game_not_running"
        if player != self.turns.current:
            return "not_your_turn"
        return None

    def guess_letter(self, player: str, letra_bruta: str) -> GuessOutcome:
        """Palpite de letra (spec: Regras do jogo, item 5).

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
            # [REQUISITO] (spec: Regras do jogo, item 9) 1 ponto por ocorrência revelada
            self.scores[player] = self.scores.get(player, 0) + len(posicoes)
            self.last_guess = {"player": player, "letter": letra, "correct": True}
            return self._depois_da_jogada(player, True)

        self.lives -= 1
        self.wrong_letters.append(letra)
        self.last_guess = {"player": player, "letter": letra, "correct": False}
        return self._depois_da_jogada(player, False)

    def guess_word(self, player: str, palavra_bruta: str) -> GuessOutcome:
        """Palpite da palavra inteira (spec: Regras do jogo, item 6).

        Certo: encerra com WON e soma as letras que ainda estavam escondidas.
        Errado: perde 1 vida e não revela nada.
        [DECISÃO 4] palavra com tamanho diferente é palpite errado (custa vida);
        invalid_word é só para formato inválido (fora de a-z ou de 3 a 20 letras).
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
        """Vê se a partida acabou; se não, passa a vez (spec: Regras do jogo, itens 4 e 8)."""
        if self.hidden_count == 0:
            self.result = "WON"
            self.winner = player   # quem completou a palavra
        elif self.lives <= 0:
            self.lives = 0
            self.result = "LOST"
        else:
            self.turns.advance()
        return GuessOutcome(True, correct=correct, finished=self.result is not None, result=self.result)

    def skip_turn_by_timeout(self) -> str | None:
        """Timeout de turno: passa a vez sem tirar vida (spec: Regras do jogo, item 7).

        Devolve quem perdeu a vez.
        """
        player = self.turns.current
        if player is None or not self.running:
            return None
        self.last_guess = {"player": player, "timeout": True}
        self.turns.advance()
        return player

    # ----- entrada e saída de jogadores -------------------------------------

    def remove_player(self, player: str) -> bool:
        """Tira do rodízio (saiu ou caiu). Os pontos continuam valendo no placar."""
        return self.turns.remove(player)

    def readd_player(self, player: str) -> None:
        """Volta ao rodízio, no fim (spec: Tratamento de falhas, "Jogador volta")."""
        if player not in self.ever_players:
            self.ever_players.append(player)
        self.scores.setdefault(player, 0)
        self.turns.append(player)

    def abort(self) -> None:
        self.result = "ABORTED"
