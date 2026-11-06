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
main.py: ponto de entrada do programa.

O que faz:
    1. lê os argumentos de linha de comando;
    2. carrega o config.json e aplica por cima o que veio na linha de comando;
    3. valida a configuração;
    4. configura o log (tela e arquivo);
    5. cria o P2PForcaApp (p2p_client.py) e roda até o /quit.

Como rodar (na raiz do projeto):
    python3 src/main.py --name bob --listen-port 8082
    python3 src/main.py --name carol --listen-port 8083 --log-file carol.log

Onde entra no fluxo:
    É o primeiro a rodar. Depois disso quem manda é o p2p_client.py.

Categoria predominante: [REQUISITO] (spec: Arquivo de configuração; Observabilidade e Logs;
Arquitetura de Módulos, linha do main.py)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys

# [ROBUSTEZ] Com Python antigo, o programa para aqui e diz o motivo. Sem isto o
# erro só apareceria no meio da execução, sem explicar a causa. O caso real é o
# WSL antigo com Ubuntu 20.04, que traz o Python 3.8.
if sys.version_info < (3, 10):
    sys.exit("PyP2P-Forca precisa do Python 3.10 ou mais novo, e este é o " + sys.version.split()[0]
             + ". O Ubuntu 22.04 ou mais novo já traz um que serve.")

import visual  # noqa: E402  (depois da checagem de versão, de propósito)

RAIZ =os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PADRAO = os.path.join(RAIZ, "config.json")

# -----------------------------------------------------------------------------
# Configuração
# -----------------------------------------------------------------------------

# [REQUISITO] (spec: Arquivo de configuração) chaves e valores padrão da spec.
SPEC_DEFAULTS = {
    "rdv_host": "pyp2p.mfcaetano.cc",
    "rdv_port": 8080,
    "namespace": "CIC",
    "name": "alice",
    "listen_port": 8081,
    "register_ttl": 7200,
    "discover_interval": 20,
    "ping_interval": 30,
    "ping_miss_limit": 3,
    "max_reconnect_attempts": 5,
    "base_backoff": 2,
    "max_backoff": 60,
    "lives": 6,
    "max_players": 4,
    "turn_timeout": 30,
    "words_file": "words.txt",
    "log_file": None,
}

# Chaves que não estão na spec. Cada uma diz a sua categoria.
EXTRA_DEFAULTS = {
    "log_level": "INFO",            # nível do log na tela (o arquivo é sempre DEBUG)
    "bind_ip": None,                # [FLAVOUR]/[TESTE] IP local fixo para escutar e para sair
    "connect_timeout": 5,           # [ROBUSTEZ] tempo máximo para abrir uma conexão TCP
    "dial_stagger": 1.5,            # [ROBUSTEZ] espera do peer de id maior antes de discar o menor
    "rdv_max_per_minute": 40,       # [ROBUSTEZ] limitador local, abaixo dos 50/min do servidor
    "lan_discovery": True,          # [FLAVOUR] "Abrir para LAN" por multicast
    "lan_group": "224.0.2.60",      # [FLAVOUR] mesmo grupo multicast do Minecraft
    "lan_port": 4445,               # [FLAVOUR] mesma porta do Minecraft
    "lan_interval": 1.5,            # [FLAVOUR] o Minecraft anuncia a cada 1,5 s
    "lan_interface": None,          # [FLAVOUR] IP da interface do anúncio (ex.: a do ZeroTier)
    "color": True,                  # [FLAVOUR] cores no terminal
    "finished_linger": 60,          # [TESTE] tempo em FINISHED antes de voltar a IDLE (spec: 60 s)
}

DEFAULTS = {**SPEC_DEFAULTS, **EXTRA_DEFAULTS}

# Opções de linha de comando: uma por chave do config (spec: "Todos podem ser
# sobrescritos por linha de comando"). Cada item: (chave, tipo, ajuda).
OPCOES = [
    ("rdv_host", str, "endereço do servidor Rendezvous"),
    ("rdv_port", int, "porta TCP do Rendezvous"),
    ("namespace", str, "namespace (a 'sala')"),
    ("name", str, "nome do peer dentro do namespace"),
    ("listen_port", int, "porta TCP onde este peer aceita conexões (0 = qualquer livre)"),
    ("register_ttl", int, "TTL do registro no Rendezvous, em segundos"),
    ("discover_interval", float, "intervalo do DISCOVER periódico, em segundos"),
    ("ping_interval", float, "intervalo do PING, em segundos"),
    ("ping_miss_limit", int, "PINGs seguidos sem PONG para marcar STALE"),
    ("max_reconnect_attempts", int, "tentativas antes de marcar GONE"),
    ("base_backoff", float, "backoff inicial, em segundos"),
    ("max_backoff", float, "backoff máximo, em segundos"),
    ("lives", int, "vidas da forca"),
    ("max_players", int, "máximo de jogadores por partida"),
    ("turn_timeout", int, "segundos por turno"),
    ("words_file", str, "arquivo de palavras para o /create --random"),
    ("log_file", str, "arquivo de log (recebe tudo, inclusive DEBUG com o JSON bruto)"),
    ("log_level", str, "nível do log na tela: DEBUG, INFO, WARNING ou ERROR"),
    ("bind_ip", str, "[FLAVOUR/TESTE] IP local para escutar e para abrir conexões"),
    ("connect_timeout", float, "[ROBUSTEZ] timeout para abrir conexão TCP"),
    ("dial_stagger", float, "[ROBUSTEZ] espera antes de discar um peer de id menor"),
    ("rdv_max_per_minute", int, "[ROBUSTEZ] limite local de requisições ao Rendezvous"),
    ("lan_group", str, "[FLAVOUR] grupo multicast do 'Abrir para LAN'"),
    ("lan_port", int, "[FLAVOUR] porta UDP do 'Abrir para LAN'"),
    ("lan_interval", float, "[FLAVOUR] intervalo dos anúncios na LAN"),
    ("lan_interface", str, "[FLAVOUR] IP da interface para o multicast"),
    ("finished_linger", float, "[TESTE] segundos em FINISHED antes de voltar a IDLE"),
]


class ConfigError(Exception):
    """Configuração inválida (mensagem pronta para mostrar ao usuário)."""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="pyp2p-forca",
        description="PyP2P-Forca: jogo da forca P2P com servidor Rendezvous.",
    )
    parser.add_argument("--config", default=None, help="caminho do config.json (padrão: o da raiz do projeto)")
    for chave, tipo, ajuda in OPCOES:
        parser.add_argument("--" + chave.replace("_", "-"), dest=chave, type=tipo, default=None, help=ajuda)
    parser.add_argument("--no-lan", dest="lan_discovery", action="store_false", default=None,
                        help="[FLAVOUR] desliga o 'Abrir para LAN' (multicast)")
    parser.add_argument("--no-color", dest="color", action="store_false", default=None,
                        help="[FLAVOUR] desliga as cores")
    return parser.parse_args(argv)


def build_config(args: argparse.Namespace) -> dict:
    """Junta padrão + config.json + linha de comando, nessa ordem de prioridade."""
    caminho = args.config or CONFIG_PADRAO
    cfg = dict(DEFAULTS)
    if os.path.exists(caminho):
        try:
            with open(caminho, encoding="utf-8") as fh:
                do_arquivo = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ConfigError(f"não consegui ler {caminho}: {exc}") from exc
        if not isinstance(do_arquivo, dict):
            raise ConfigError(f"{caminho} precisa ser um objeto JSON")
        desconhecidas = sorted(set(do_arquivo) - set(DEFAULTS))
        if desconhecidas:
            print("Aviso: chaves desconhecidas no config ignoradas: " + ", ".join(desconhecidas), file=sys.stderr)
        cfg.update({k: v for k, v in do_arquivo.items() if k in DEFAULTS})
    elif args.config:
        raise ConfigError(f"arquivo de configuração não encontrado: {caminho}")

    for chave in DEFAULTS:
        valor = getattr(args, chave, None)
        if valor is not None:
            cfg[chave] = valor

    # words_file relativo vale a partir da pasta do config.json
    if cfg["words_file"] and not os.path.isabs(cfg["words_file"]):
        cfg["words_file"] = os.path.join(os.path.dirname(os.path.abspath(caminho)), cfg["words_file"])

    erros = validate(cfg)
    if erros:
        raise ConfigError("; ".join(erros))
    return cfg


def validate(cfg: dict) -> list[str]:
    """Confere faixas e formatos. Devolve a lista de problemas (vazia se ok)."""
    erros = []
    for chave in ("name", "namespace"):
        valor = cfg.get(chave)
        # mesmos limites do servidor Rendezvous (spec: REGISTER, 1 a 64 caracteres)
        if not isinstance(valor, str) or not 1 <= len(valor) <= 64:
            erros.append(f"{chave} precisa ter de 1 a 64 caracteres")
        elif "@" in valor or "/" in valor or valor != valor.strip():
            # o peer_id é name@namespace e o game_id é peer_id/hex
            erros.append(f"{chave} não pode ter @, / ou espaço nas pontas")
    if not isinstance(cfg.get("rdv_host"), str) or not cfg["rdv_host"]:
        erros.append("rdv_host vazio")
    if not _inteiro_entre(cfg.get("rdv_port"), 1, 65535):
        erros.append("rdv_port precisa estar entre 1 e 65535")
    if not _inteiro_entre(cfg.get("listen_port"), 0, 65535):
        erros.append("listen_port precisa estar entre 0 e 65535")
    if not _inteiro_entre(cfg.get("register_ttl"), 1, 86400):
        erros.append("register_ttl precisa estar entre 1 e 86400")
    for chave in ("discover_interval", "ping_interval", "base_backoff", "max_backoff", "connect_timeout"):
        if not _numero_positivo(cfg.get(chave)):
            erros.append(f"{chave} precisa ser um número maior que zero")
    for chave in ("ping_miss_limit", "max_reconnect_attempts", "lives", "max_players", "turn_timeout",
                  "rdv_max_per_minute"):
        if not _inteiro_entre(cfg.get(chave), 1, 10**6):
            erros.append(f"{chave} precisa ser um inteiro maior que zero")
    for chave in ("dial_stagger", "finished_linger", "lan_interval"):
        valor = cfg.get(chave)
        if not isinstance(valor, (int, float)) or isinstance(valor, bool) or valor < 0:
            erros.append(f"{chave} não pode ser negativo")
    nivel = str(cfg.get("log_level", "")).upper()
    if nivel not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        erros.append("log_level precisa ser DEBUG, INFO, WARNING ou ERROR")
    return erros


def _inteiro_entre(valor, minimo: int, maximo: int) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool) and minimo <= valor <= maximo


def _numero_positivo(valor) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and valor > 0


# -----------------------------------------------------------------------------
# Log
# -----------------------------------------------------------------------------

class ConsoleFilter(logging.Filter):
    """Decide o que aparece na tela.

    [REQUISITO] (spec: Observabilidade e Logs) na tela: mensagens [CLI], [Game]
    e INFO; no arquivo: tudo. O /log muda só o nível da tela; [CLI], [Game] e
    [Chat] aparecem sempre, senão o próprio jogo sumiria da tela.
    """

    SEMPRE = {"CLI", "Game", "Chat"}

    def __init__(self, level: int) -> None:
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.name in self.SEMPRE or record.levelno >= self.level


class ConsoleFormatter(logging.Formatter):
    """Formato curto para a tela: hora, nível, [módulo] e mensagem. Cor só no nível."""

    _COR = {"DEBUG": "cinza", "INFO": "verde", "WARNING": "amarelo", "ERROR": "vermelho", "CRITICAL": "vermelho"}

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s [%(name)s] %(message)s", datefmt="%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        texto = super().format(record)
        nivel = record.levelname
        return texto.replace(" " + nivel + " ", " " + visual.paint(nivel, self._COR.get(nivel, "")) + " ", 1)


def setup_logging(cfg: dict) -> ConsoleFilter:
    """Tela com o nível escolhido; arquivo (se houver) sempre em DEBUG e sem cor.

    [REQUISITO] (spec: Observabilidade e Logs) todo evento tem timestamp, nível
    e módulo de origem; no arquivo vai inclusive o JSON bruto de cada mensagem.
    """
    raiz = logging.getLogger()
    for handler in list(raiz.handlers):
        raiz.removeHandler(handler)
    raiz.setLevel(logging.DEBUG)

    # Caracteres como "—" e "→" não podem derrubar o programa num terminal sem UTF-8.
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            try:
                fluxo.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass

    filtro = ConsoleFilter(getattr(logging, str(cfg["log_level"]).upper()))
    tela = logging.StreamHandler(sys.stdout)
    tela.setLevel(logging.DEBUG)
    tela.addFilter(filtro)
    tela.setFormatter(ConsoleFormatter())
    raiz.addHandler(tela)

    if cfg.get("log_file"):
        arquivo = logging.FileHandler(cfg["log_file"], mode="a", encoding="utf-8")
        arquivo.setLevel(logging.DEBUG)
        arquivo.setFormatter(logging.Formatter(
            "%(asctime)s.%(msecs)03d %(levelname)s [%(name)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        raiz.addHandler(arquivo)
    return filtro


# -----------------------------------------------------------------------------
# Início
# -----------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        cfg = build_config(args)
    except ConfigError as exc:
        print(f"Erro de configuração: {exc}", file=sys.stderr)
        return 2

    visual.configure(cfg["color"])
    filtro = setup_logging(cfg)
    if cfg.get("log_file"):
        logging.getLogger("P2P").info("Logging started → %s", cfg["log_file"])

    from p2p_client import P2PForcaApp  # importado aqui para o --help funcionar mais rápido

    app = P2PForcaApp(cfg, console_filter=filtro)
    try:
        return asyncio.run(app.run())
    except KeyboardInterrupt:
        # Ctrl+C antes do laço de eventos instalar o tratamento de sinal
        return 130


if __name__ == "__main__":
    sys.exit(main())
