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
protocol.py: formato das mensagens e constantes do protocolo peer-peer.

O que faz:
    Monta e lê as mensagens JSON que os peers trocam (um objeto JSON por linha,
    terminado em "\\n"), guarda as constantes do protocolo e a lista de campos
    que cada tipo de mensagem precisa ter.

Onde entra no fluxo:
    Todo mundo usa. O peer_connection.py chama encode_line()/decode_line() para
    transformar dict em bytes e vice-versa; o message_router.py chama
    check_fields() para validar o que chegou; game_host.py, game_player.py e
    keep_alive.py chamam build() para criar as mensagens.

Conceitos de Redes:
    - protocolo de camada de aplicação sobre TCP;
    - enquadramento (framing) por delimitador: o TCP entrega um fluxo de bytes,
      sem fronteira de mensagem, então é o "\\n" que separa uma mensagem da
      outra;
    - casamento de requisição e resposta pelo msg_id (as respostas repetem o
      msg_id da requisição).

Categoria predominante: [REQUISITO] (spec: Transporte e Codificação; Envelope comum)
"""
from __future__ import annotations

import json
import re
import unicodedata
import uuid
from datetime import datetime, timezone

# -----------------------------------------------------------------------------
# Constantes
# -----------------------------------------------------------------------------

# [REQUISITO] (spec: Transporte e Codificação)
PROTOCOL_VERSION = "1.0"
MAX_LINE = 32768   # 32 KiB por linha, contando o "\n"
FIXED_TTL = 1      # ttl é sempre 1 e não decrementa: não existe relay

# [REQUISITO] (spec: HELLO / HELLO_OK) quem não anuncia "hangman" fica na malha,
# mas nunca recebe mensagem de lobby ou de partida.
FEATURE_HANGMAN = "hangman"
# [BÔNUS] chat na partida. Só conversa por chat quem anunciou "chat" no HELLO.
FEATURE_CHAT = "chat"
OUR_FEATURES = [FEATURE_HANGMAN, FEATURE_CHAT]

# [REQUISITO] (spec: ERROR) códigos de erro do campo "code"
ERR_UNKNOWN_TYPE = "unknown_type"
ERR_BAD_REQUEST = "bad_request"
ERR_NOT_FOR_ME = "not_for_me"
ERR_INVALID_STATE = "invalid_state"
ERR_BAD_JSON = "bad_json"

# Mensagens "de conexão": o par já está identificado pela conexão TCP, por isso
# elas não levam src/dst (spec: Envelope comum, nota sobre src/dst/timestamp).
CONNECTION_TYPES = {"HELLO", "HELLO_OK", "PING", "PONG"}
SESSION_TYPES = CONNECTION_TYPES | {"BYE", "BYE_OK", "ERROR"}
LOBBY_TYPES = {"GAME_LIST", "GAME_LIST_OK", "JOIN", "JOIN_OK", "JOIN_ERR", "LEAVE", "LEAVE_OK"}
GAME_TYPES = {"GAME_START", "STATE", "GUESS", "GUESS_RESULT", "GAME_OVER"}
CHAT_TYPES = {"CHAT"}  # [BÔNUS]
KNOWN_TYPES = SESSION_TYPES | LOBBY_TYPES | GAME_TYPES | CHAT_TYPES

# Respostas: repetem o msg_id da mensagem que respondem (spec: Envelope comum).
RESPONSE_TYPES = {
    "HELLO_OK", "PONG", "BYE_OK", "GAME_LIST_OK", "JOIN_OK", "JOIN_ERR", "LEAVE_OK", "GUESS_RESULT",
}


class ProtocolError(Exception):
    """Erro de protocolo, já com o código que vai no ERROR (bad_json, bad_request...)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# -----------------------------------------------------------------------------
# Montagem de mensagens
# -----------------------------------------------------------------------------

def new_msg_id() -> str:
    """UUID v4 em texto (spec: Envelope comum, campo msg_id)."""
    return str(uuid.uuid4())


def now_iso() -> str:
    """Instante atual em ISO 8601 UTC com "Z", ex.: 2026-10-27T10:00:00.120Z."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    return stamp.replace("+00:00", "Z")


def build(msg_type: str, *, src: str | None = None, dst: str | None = None,
          msg_id: str | None = None, timestamp: bool = True, **fields) -> dict:
    """Monta uma mensagem com o envelope comum (type, msg_id, src, dst, ttl, timestamp).

    - src/dst ficam de fora quando vêm None (caso das mensagens de conexão);
    - msg_id: passe o da requisição quando for resposta, senão é gerado um novo;
    - o ttl é sempre 1;
    - timestamp é opcional nas mensagens de jogo, mas a spec recomenda para os
      logs, então colocamos por padrão.

    Campos com nome reservado do Python (ex.: "from" no CHAT) entram assim:
    build("CHAT", **{"from": quem}).
    """
    msg: dict = {"type": msg_type, "msg_id": msg_id or new_msg_id()}
    if src is not None:
        msg["src"] = src
    if dst is not None:
        msg["dst"] = dst
    msg.update(fields)
    msg["ttl"] = FIXED_TTL
    if timestamp and "timestamp" not in msg:
        msg["timestamp"] = now_iso()
    return msg


def hello(msg_type: str, peer_id: str, msg_id: str | None = None) -> dict:
    """HELLO (quem abre a conexão) ou HELLO_OK (quem aceita), com as NOSSAS features.

    [REQUISITO] (spec: HELLO / HELLO_OK) não leva src/dst nem timestamp.
    [DECISÃO 1] o HELLO_OK leva as features de quem responde, não uma cópia das
    recebidas (o cliente de chat do semestre passado copiava as do outro lado).
    """
    return build(msg_type, msg_id=msg_id, timestamp=False, peer_id=peer_id,
                 version=PROTOCOL_VERSION, features=list(OUR_FEATURES))


# -----------------------------------------------------------------------------
# Enquadramento: dict <-> bytes de uma linha
# -----------------------------------------------------------------------------

def encode_line(msg: dict) -> bytes:
    """Serializa em JSON numa linha só, terminada em "\\n".

    [REQUISITO] (spec: Transporte e Codificação) um objeto por linha, UTF-8,
    no máximo 32 KiB.
    """
    data = json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(data) > MAX_LINE:
        raise ValueError(f"mensagem com {len(data)} bytes passa do limite de {MAX_LINE}")
    return data


def decode_line(raw: bytes) -> dict:
    """Converte a linha recebida em dict.

    [REQUISITO] (spec: Transporte e Codificação) linha que não é JSON válido é
    respondida com ERROR bad_json e a conexão é fechada. Quem fecha é o
    peer_connection.py; aqui só levantamos o erro.
    """
    try:
        obj = json.loads(raw.decode("utf-8").strip())
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProtocolError(ERR_BAD_JSON, f"linha não é JSON válido: {exc}") from exc
    if not isinstance(obj, dict):
        raise ProtocolError(ERR_BAD_JSON, "a linha precisa ser um objeto JSON {...}")
    return obj


# -----------------------------------------------------------------------------
# Validação de campos por tipo
# -----------------------------------------------------------------------------

def _tem_tipo(valor, tipo: str) -> bool:
    """Confere o tipo de um campo. Cuidado: em Python, True é int, então int não aceita bool."""
    if tipo == "str":
        return isinstance(valor, str)
    if tipo == "int":
        return isinstance(valor, int) and not isinstance(valor, bool)
    if tipo == "bool":
        return isinstance(valor, bool)
    if tipo == "list":
        return isinstance(valor, list)
    if tipo == "dict":
        return isinstance(valor, dict)
    if tipo == "str?":
        return valor is None or isinstance(valor, str)
    if tipo == "dict?":
        return valor is None or isinstance(valor, dict)
    return False


def ttl_invalido(msg: dict) -> bool:
    """[REQUISITO] (spec: Envelope comum) ttl presente e diferente de 1: a mensagem é descartada, sem resposta."""
    return "ttl" in msg and (msg["ttl"] != FIXED_TTL or isinstance(msg["ttl"], bool))


def check_envelope(msg: dict) -> str | None:
    """Confere os campos do envelope comum. Devolve a descrição do problema, ou None.

    [REQUISITO] (spec: Envelope comum) msg_id e ttl são obrigatórios em toda
    mensagem; src e dst, em todas menos HELLO, HELLO_OK, PING e PONG; PING e
    PONG carregam timestamp. Campo obrigatório ausente ou com tipo errado leva
    ERROR bad_request (quem responde é o message_router.py ou o handshake).
    [DECISÃO 1] única tolerância: HELLO e HELLO_OK sem msg_id são aceitos. O
    cliente de chat do professor (pyp2p-chat) manda o handshake assim, e o
    cliente de referência do PyP2P-Forca pode ter herdado esse código; recusar
    derrubaria a interoperabilidade (critério 7 da avaliação).
    """
    tipo = msg.get("type")
    if "ttl" not in msg:
        return "campo obrigatório ausente: ttl"
    if not _tem_tipo(msg["ttl"], "int"):
        return "campo ttl com tipo errado (esperado int)"
    if "msg_id" in msg:
        if not _tem_tipo(msg["msg_id"], "str") or not msg["msg_id"]:
            return "campo msg_id com tipo errado (esperado str)"
    elif tipo not in ("HELLO", "HELLO_OK"):
        return "campo obrigatório ausente: msg_id"
    if tipo in ("PING", "PONG") and "timestamp" not in msg:
        return "campo obrigatório ausente: timestamp"
    if tipo not in CONNECTION_TYPES:
        for campo in ("src", "dst"):
            if campo not in msg:
                return f"campo obrigatório ausente: {campo}"
            if not _tem_tipo(msg[campo], "str"):
                return f"campo {campo} com tipo errado (esperado str)"
    if "timestamp" in msg and not _tem_tipo(msg["timestamp"], "str"):
        return "campo timestamp com tipo errado (esperado str)"
    return None


# [REQUISITO] (spec: Protocolo Peer–Peer, tabelas de cada mensagem)
# [DECISÃO 1] dos campos próprios de cada tipo, exigimos os que o programa usa
# para processar a mensagem. Campo extra é ignorado. O envelope é conferido à
# parte, à risca, em check_envelope().
REQUIRED_FIELDS: dict[str, list[tuple[str, str]]] = {
    "HELLO": [("peer_id", "str")],
    "HELLO_OK": [("peer_id", "str")],
    "GAME_LIST_OK": [("games", "list")],
    "JOIN": [("game_id", "str")],
    "JOIN_OK": [("game_id", "str"), ("players", "list")],
    "JOIN_ERR": [("reason", "str")],
    "LEAVE": [("game_id", "str")],
    "GAME_START": [("game_id", "str"), ("players", "list"), ("lives", "int"),
                   ("word_length", "int"), ("word_hash", "str")],
    "STATE": [("game_id", "str"), ("seq", "int"), ("masked", "str"), ("wrong_letters", "list"),
              ("lives", "int"), ("turn", "str?"), ("players", "list")],
    "GUESS": [("game_id", "str")],
    "GUESS_RESULT": [("accepted", "bool")],
    "GAME_OVER": [("game_id", "str"), ("result", "str")],
    "CHAT": [("game_id", "str"), ("text", "str")],
}

# Campos opcionais: se vierem, precisam ter o tipo certo.
OPTIONAL_FIELDS: dict[str, list[tuple[str, str]]] = {
    "HELLO": [("features", "list"), ("version", "str")],
    "HELLO_OK": [("features", "list"), ("version", "str")],
    "BYE": [("reason", "str")],
    "JOIN_OK": [("rejoin", "bool")],
    "GAME_START": [("turn_timeout", "int")],
    "STATE": [("last_guess", "dict?")],
    "GUESS": [("letter", "str?"), ("word", "str?")],
    "GUESS_RESULT": [("correct", "bool"), ("reason", "str")],
    "GAME_OVER": [("word", "str"), ("winner", "str?"), ("scores", "dict"), ("reason", "str")],
    "CHAT": [("from", "str")],
}


def check_fields(msg: dict) -> str | None:
    """Confere os campos do tipo da mensagem. Devolve a descrição do problema, ou None se estiver ok."""
    msg_type = msg.get("type")
    for nome, tipo in REQUIRED_FIELDS.get(msg_type, []):
        if nome not in msg:
            return f"campo obrigatório ausente: {nome}"
        if not _tem_tipo(msg[nome], tipo):
            return f"campo {nome} com tipo errado (esperado {tipo})"
    for nome, tipo in OPTIONAL_FIELDS.get(msg_type, []):
        if nome in msg and not _tem_tipo(msg[nome], tipo):
            return f"campo {nome} com tipo errado (esperado {tipo})"
    return None


def features_of(msg: dict) -> set[str]:
    """Lista de features do HELLO/HELLO_OK como conjunto (ignora o que não for texto)."""
    valor = msg.get("features")
    if not isinstance(valor, list):
        return set()
    return {f for f in valor if isinstance(f, str)}


def is_peer_id(texto: object) -> bool:
    """peer_id tem o formato name@namespace (spec: Identidade e Escopo)."""
    if not isinstance(texto, str) or texto.count("@") != 1:
        return False
    nome, namespace = texto.split("@")
    return 1 <= len(nome) <= 64 and 1 <= len(namespace) <= 64


# -----------------------------------------------------------------------------
# Texto que vem de outro peer
# -----------------------------------------------------------------------------

# [BÔNUS] + [ROBUSTEZ] texto de chat (ou nome de peer) vindo de outra máquina pode
# trazer sequências ANSI (ESC [ ... m) que mudam cor, apagam a tela ou movem o
# cursor no terminal de quem lê. Tiramos isso e qualquer caractere de controle
# antes de mostrar.
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
CHAT_MAX_LEN = 300


def clean_text(texto: str, max_len: int | None = None) -> str:
    """Remove sequências ANSI e caracteres de controle e junta espaços repetidos."""
    texto = _ANSI_RE.sub("", texto)
    texto = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in texto)
    texto = " ".join(texto.split())
    if max_len is not None and len(texto) > max_len:
        texto = texto[:max_len]
    return texto
