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

import json
import re
import unicodedata
import uuid
from datetime import datetime, timezone

PROTOCOL_VERSION = "1.0"
MAX_LINE = 32768   # 32 KiB por linha, contando o "\n"
FIXED_TTL = 1      # ttl é sempre 1 e não decrementa: não existe relay

FEATURE_HANGMAN = "hangman"
FEATURE_CHAT = "chat"
OUR_FEATURES = [FEATURE_HANGMAN, FEATURE_CHAT]

ERR_UNKNOWN_TYPE = "unknown_type"
ERR_BAD_REQUEST = "bad_request"
ERR_NOT_FOR_ME = "not_for_me"
ERR_INVALID_STATE = "invalid_state"
ERR_BAD_JSON = "bad_json"

# Mensagens "de conexão": o par já está identificado pela conexão TCP, por isso
# elas não levam src/dst.
CONNECTION_TYPES = {"HELLO", "HELLO_OK", "PING", "PONG"}
SESSION_TYPES = CONNECTION_TYPES | {"BYE", "BYE_OK", "ERROR"}
LOBBY_TYPES = {"GAME_LIST", "GAME_LIST_OK", "JOIN", "JOIN_OK", "JOIN_ERR", "LEAVE", "LEAVE_OK"}
GAME_TYPES = {"GAME_START", "STATE", "GUESS", "GUESS_RESULT", "GAME_OVER"}
CHAT_TYPES = {"CHAT"}  # chat dentro da partida
KNOWN_TYPES = SESSION_TYPES | LOBBY_TYPES | GAME_TYPES | CHAT_TYPES

# Respostas: repetem o msg_id da mensagem que respondem.
RESPONSE_TYPES = {
    "HELLO_OK", "PONG", "BYE_OK", "GAME_LIST_OK", "JOIN_OK", "JOIN_ERR", "LEAVE_OK", "GUESS_RESULT",
}


class ProtocolError(Exception):
    """Erro de protocolo, já com o código que vai no ERROR (bad_json, bad_request...)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

def new_msg_id() -> str:
    return str(uuid.uuid4())


def now_iso() -> str:
    """Instante atual em ISO 8601 UTC com "Z", ex.: 2026-10-27T10:00:00.120Z."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    return stamp.replace("+00:00", "Z")


def build(msg_type: str, *, src: str | None = None, dst: str | None = None,
          msg_id: str | None = None, timestamp: bool = True, **fields) -> dict:
    """Monta uma mensagem com o envelope comum (type, msg_id, src, dst, ttl, timestamp)."""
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
    """HELLO (quem abre a conexão) ou HELLO_OK (quem aceita), com as NOSSAS features."""
    return build(msg_type, msg_id=msg_id, timestamp=False, peer_id=peer_id,
                 version=PROTOCOL_VERSION, features=list(OUR_FEATURES))

def encode_line(msg: dict) -> bytes:
    """Serializa em JSON numa linha só, terminada em "\\n"."""
    data = json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(data) > MAX_LINE:
        raise ValueError(f"mensagem com {len(data)} bytes passa do limite de {MAX_LINE}")
    return data


def decode_line(raw: bytes) -> dict:
    """Converte a linha recebida em dict."""
    try:
        obj = json.loads(raw.decode("utf-8").strip())
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProtocolError(ERR_BAD_JSON, f"linha não é JSON válido: {exc}") from exc
    if not isinstance(obj, dict):
        raise ProtocolError(ERR_BAD_JSON, "a linha precisa ser um objeto JSON {...}")
    return obj

def _tem_tipo(valor, tipo: str) -> bool:
    """Confere o tipo de um campo."""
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
    # ttl diferente de 1 quer dizer que alguém tentou encaminhar; não aceitamos relay
    return "ttl" in msg and (msg["ttl"] != FIXED_TTL or isinstance(msg["ttl"], bool))


def check_envelope(msg: dict) -> str | None:
    """Confere os campos do envelope comum. Devolve a descrição do problema, ou None."""
    tipo = msg.get("type")
    if "ttl" not in msg:
        return "campo obrigatório ausente: ttl"
    if not _tem_tipo(msg["ttl"], "int"):
        return "campo ttl com tipo errado (esperado int)"
    if "msg_id" in msg:
        if not _tem_tipo(msg["msg_id"], "str") or not msg["msg_id"]:
            return "campo msg_id com tipo errado (esperado str)"
    elif tipo not in ("HELLO", "HELLO_OK"):
        # HELLO/HELLO_OK abrem a conversa e não precisam de msg_id
        return "campo obrigatório ausente: msg_id"
    if tipo in ("PING", "PONG") and "timestamp" not in msg:
        # PING/PONG precisam do instante para medir o RTT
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
    """peer_id tem o formato name@namespace."""
    if not isinstance(texto, str) or texto.count("@") != 1:
        return False
    nome, namespace = texto.split("@")
    return 1 <= len(nome) <= 64 and 1 <= len(namespace) <= 64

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
