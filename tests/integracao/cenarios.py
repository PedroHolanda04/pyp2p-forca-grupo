#!/usr/bin/env python3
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
cenarios.py: roteiro automático dos "Cenários de Teste Mínimos" da spec, com
rede de verdade. FEITO PARA RODAR NO LINUX.

O que faz:
    1. clona o Rendezvous do professor (github.com/mfcaetano/pyp2p-rdv) no
       commit 0fbdb32, em tools/pyp2p-rdv (só na primeira vez);
    2. sobe esse Rendezvous em 127.0.0.1 numa pasta temporária, sem limite de
       taxa prático (todos os peers daqui saem do mesmo computador);
    3. sobe alice, bob e carol como processos separados, cada um com o seu IP
       de loopback (127.0.0.2, .3, .4: no Linux toda a faixa 127/8 funciona),
       timers curtos e log DEBUG em arquivo;
    4. manda comandos pela entrada padrão de cada peer e confere as linhas de
       log que a spec descreve;
    5. imprime uma tabela PASS/FAIL.

Uso (na raiz do projeto):
    python3 tests/integracao/cenarios.py              # todos
    python3 tests/integracao/cenarios.py --cenario 7  # um só
    python3 tests/integracao/cenarios.py --manter     # não apaga a pasta com os logs
    python3 tests/integracao/cenarios.py --python python3.10

Precisa de: Linux, Python 3.10 ou mais novo, git (só para o primeiro clone).
Não usa a internet além do clone e não fala com o servidor público.

Categoria: [TESTE]
"""
from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAIN = os.path.join(RAIZ, "src", "main.py")
LANCADOR_RDV = os.path.join(RAIZ, "scripts", "rdv_sem_limite.py")
RDV_DIR_PADRAO = os.path.join(RAIZ, "tools", "pyp2p-rdv")
RDV_URL = "https://github.com/mfcaetano/pyp2p-rdv.git"
RDV_COMMIT = "0fbdb32"

# Timers curtos para o teste não demorar (os valores reais da spec são bem maiores)
TIMERS = ["--ping-interval", "1", "--ping-miss-limit", "3", "--discover-interval", "2",
          "--turn-timeout", "5", "--base-backoff", "1", "--max-backoff", "4",
          "--max-reconnect-attempts", "3", "--register-ttl", "60", "--finished-linger", "3",
          "--dial-stagger", "0", "--connect-timeout", "2", "--no-lan", "--no-color"]


class Falha(Exception):
    """Um cenário não aconteceu como a spec descreve."""


class Peer:
    """Um processo do nosso cliente, controlado pela entrada padrão."""

    def __init__(self, h: Harness, nome: str, namespace: str, ip: str, porta: int, extras: list[str]) -> None:
        self.h = h
        self.nome = nome
        self.namespace = namespace
        self.peer_id = nome + "@" + namespace
        self.ip = ip
        self.porta = porta
        self.extras = extras
        self.log = os.path.join(h.pasta, self.peer_id.replace("@", "_") + ".log")
        self.saida = os.path.join(h.pasta, self.peer_id.replace("@", "_") + ".stdout")
        self.proc: subprocess.Popen | None = None
        self.cursor = 0                  # até onde o arquivo de log já foi lido
        self.pendentes: list[str] = []   # linhas lidas que nenhum esperar() consumiu ainda

    def iniciar(self) -> None:
        cmd = [self.h.python, "-u", MAIN, "--rdv-host", "127.0.0.1", "--rdv-port", str(self.h.rdv_porta),
               "--namespace", self.namespace, "--name", self.nome, "--listen-port", str(self.porta),
               "--log-file", self.log, "--log-level", "DEBUG"] + TIMERS + self.extras
        if self.h.ip_por_peer:
            cmd += ["--bind-ip", self.ip]
        self.cursor = os.path.getsize(self.log) if os.path.exists(self.log) else 0
        self.pendentes = []
        saida = open(self.saida, "ab")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=saida, stderr=subprocess.STDOUT,
                                     cwd=self.h.pasta, start_new_session=True,
                                     env=dict(os.environ, PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1"))
        saida.close()
        self.h.processos.append(self)

    def cmd(self, texto: str) -> None:
        """Digita um comando na CLI do peer."""
        self.proc.stdin.write((texto + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _ler_novo(self) -> None:
        """Lê as linhas completas novas do log e guarda em self.pendentes."""
        if not os.path.exists(self.log):
            return
        with open(self.log, "rb") as fh:
            fh.seek(self.cursor)
            dados = fh.read()
        ultimo = dados.rfind(b"\n")
        if ultimo < 0:
            return   # só um pedaço de linha: espera o resto
        self.cursor += ultimo + 1
        self.pendentes += dados[: ultimo + 1].decode("utf-8", errors="replace").splitlines()

    def _consumir(self, regex: re.Pattern) -> str | None:
        """Procura nas linhas pendentes; consome até a linha que casou (as seguintes ficam)."""
        for i, linha in enumerate(self.pendentes):
            if regex.search(linha):
                del self.pendentes[: i + 1]
                return linha
        return None

    def esperar(self, padrao: str, timeout: float = 10.0) -> str:
        """Espera aparecer no log uma linha que case com o regex, depois das já consumidas.

        Duas linhas escritas juntas (ex.: "missed 3 PINGs" e "STALE — removed")
        chegam na mesma leitura; a segunda fica guardada para o próximo esperar().
        """
        regex = re.compile(padrao)
        limite = time.monotonic() + timeout
        while True:
            self._ler_novo()
            achada = self._consumir(regex)
            if achada is not None:
                return achada
            if self.proc is not None and self.proc.poll() is not None:
                self._ler_novo()   # o processo pode ter escrito a linha bem antes de sair
                achada = self._consumir(regex)
                if achada is not None:
                    return achada
                raise Falha(f"{self.peer_id} terminou esperando {padrao!r}\n{self.cauda()}")
            if time.monotonic() >= limite:
                raise Falha(f"{self.peer_id}: não apareceu {padrao!r} em {timeout:.0f} s\n{self.cauda()}")
            time.sleep(0.05)

    def contem(self, padrao: str) -> bool:
        """O log inteiro tem alguma linha que casa com o regex? (não mexe no cursor)"""
        return any(re.search(padrao, linha) for linha in self.linhas())

    def linhas(self) -> list[str]:
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()

    def cauda(self, n: int = 25) -> str:
        return "\n".join("    | " + l for l in self.linhas()[-n:])

    def conexoes(self, timeout: float = 5.0) -> int:
        """Manda /conn e lê o número de conexões ativas."""
        self.cmd("/conn")
        linha = self.esperar(r"\[CLI\] Conexões ativas: \d+", timeout)
        return int(re.search(r"Conexões ativas: (\d+)", linha).group(1))

    def vivo(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def matar(self) -> None:
        """kill -9: o processo morre na hora; o kernel fecha os sockets dele (manda FIN/RST)."""
        os.killpg(self.proc.pid, signal.SIGKILL)
        self.proc.wait(5)

    def congelar(self) -> None:
        """kill -STOP: o processo para, mas as conexões continuam abertas (só o PING percebe)."""
        os.killpg(self.proc.pid, signal.SIGSTOP)

    def descongelar(self) -> None:
        os.killpg(self.proc.pid, signal.SIGCONT)

    def encerrar(self) -> None:
        """Teardown: tenta /quit, depois SIGTERM, por fim SIGKILL."""
        if not self.vivo():
            return
        try:
            os.killpg(self.proc.pid, signal.SIGCONT)
            self.cmd("/quit")
            self.proc.wait(8)
            return
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                pass


class Harness:
    def __init__(self, args: argparse.Namespace) -> None:
        self.python = args.python
        self.pasta = tempfile.mkdtemp(prefix="pyp2p-forca-cenarios-")
        self.manter = args.manter
        self.rdv_dir = args.rdv_dir
        self.rdv_porta = 0
        self.rdv_proc: subprocess.Popen | None = None
        self.processos: list[Peer] = []
        # No Linux cada peer ganha um IP de loopback próprio (127.0.0.2, .3, .4):
        # assim o Rendezvous vê três IPs diferentes, como se fossem três máquinas.
        self.ip_por_peer = sys.platform.startswith("linux") and _loopback_extra_funciona()

    # ----- Rendezvous --------------------------------------------------------

    def preparar_rdv(self) -> None:
        if not os.path.isdir(os.path.join(self.rdv_dir, "src", "rendezvous")):
            print(f"Clonando o Rendezvous do professor em {self.rdv_dir} (commit {RDV_COMMIT})...")
            os.makedirs(os.path.dirname(self.rdv_dir), exist_ok=True)
            subprocess.run(["git", "clone", "--quiet", RDV_URL, self.rdv_dir], check=True)
            subprocess.run(["git", "-C", self.rdv_dir, "checkout", "--quiet", RDV_COMMIT], check=True)
        self.rdv_porta = _porta_livre()
        log_rdv = open(os.path.join(self.pasta, "rendezvous.log"), "ab")
        pasta_rdv = os.path.join(self.pasta, "rdv")   # o servidor grava peers.json na pasta atual
        os.makedirs(pasta_rdv, exist_ok=True)
        self.rdv_proc = subprocess.Popen(
            [self.python, "-u", LANCADOR_RDV, "--rdv-dir", self.rdv_dir, "--host", "127.0.0.1",
             "--port", str(self.rdv_porta)],
            stdout=log_rdv, stderr=subprocess.STDOUT, cwd=pasta_rdv, start_new_session=True,
            env=dict(os.environ, PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1"))
        log_rdv.close()
        limite = time.monotonic() + 10
        inicio = time.monotonic()
        while time.monotonic() < limite:
            # Pronto quando o servidor escreve "listening" no log. Se o log demorar,
            # depois de 2 s também vale conseguir abrir uma conexão TCP na porta.
            with open(os.path.join(self.pasta, "rendezvous.log"), encoding="utf-8", errors="replace") as fh:
                if "listening" in fh.read():
                    return
            if time.monotonic() - inicio > 2 and _porta_aberta(self.rdv_porta):
                return
            if self.rdv_proc.poll() is not None:
                break
            time.sleep(0.1)
        raise Falha("o Rendezvous não subiu; veja " + os.path.join(self.pasta, "rendezvous.log"))

    # ----- peers -------------------------------------------------------------

    def peer(self, nome: str, namespace: str, indice: int, porta: int, extras: list[str] | None = None) -> Peer:
        ip = f"127.0.0.{indice + 2}" if self.ip_por_peer else "127.0.0.1"
        p = Peer(self, nome, namespace, ip, porta, extras or [])
        p.iniciar()
        return p

    def tres(self, namespace: str, base: int, extras: list[str] | None = None) -> tuple[Peer, Peer, Peer]:
        a = self.peer("alice", namespace, 0, base + 1, extras)
        b = self.peer("bob", namespace, 1, base + 2, extras)
        c = self.peer("carol", namespace, 2, base + 3, extras)
        for p in (a, b, c):
            p.esperar(r"\[RDV\] registered " + re.escape(p.peer_id) + " as ", 10)
        self.malha(a, b, c)
        return a, b, c

    def malha(self, *peers: Peer, timeout: float = 25.0) -> None:
        """Espera cada peer ter conexão com todos os outros."""
        esperado = len(peers) - 1
        limite = time.monotonic() + timeout
        while time.monotonic() < limite:
            if all(p.conexoes() == esperado for p in peers):
                return
            time.sleep(1)
        raise Falha("a malha não fechou: " + ", ".join(f"{p.peer_id}={p.conexoes()}" for p in peers))

    def finalizar(self) -> None:
        for p in self.processos:
            p.encerrar()
        if self.rdv_proc is not None and self.rdv_proc.poll() is None:
            os.killpg(self.rdv_proc.pid, signal.SIGTERM)
            try:
                self.rdv_proc.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(self.rdv_proc.pid, signal.SIGKILL)
        if self.manter:
            print("Logs mantidos em", self.pasta)
        else:
            shutil.rmtree(self.pasta, ignore_errors=True)


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_LOOPBACK_EXTRA: bool | None = None


def _loopback_extra_funciona() -> bool:
    """Confere uma vez se dá para usar 127.0.0.2. Se não der, avisa e todos usam 127.0.0.1.

    No Linux toda a faixa 127/8 é loopback, inclusive no WSL2 em modo NAT (o
    padrão). A conferência é por garantia no modo espelhado do WSL, em que o
    loopback também alcança o Windows.
    """
    global _LOOPBACK_EXTRA
    if _LOOPBACK_EXTRA is None:
        try:
            with socket.socket() as s:
                s.bind(("127.0.0.2", 0))
            _LOOPBACK_EXTRA = True
        except OSError as exc:
            print(f"Aviso: não deu para usar 127.0.0.2 ({exc}); todos os peers vão usar 127.0.0.1.")
            _LOOPBACK_EXTRA = False
    return _LOOPBACK_EXTRA


def _ambiente_ok(python: str) -> bool:
    """Mostra o ambiente (vai para o relatório) e confere o Python dos peers."""
    print(f"Sistema: {platform.system()} {platform.release()}")
    if "microsoft" in platform.release().lower():
        print("WSL detectado: os cenários usam o loopback do Linux da máquina virtual, "
              "que funciona como num Linux instalado.")
    elif not sys.platform.startswith("linux"):
        print("Aviso: este roteiro foi feito para Linux. Em outro sistema todos os peers usam 127.0.0.1.")
    codigo = "import sys; print(sys.version.split()[0]); print(sys.version_info >= (3, 10))"
    try:
        saida = subprocess.run([python, "-c", codigo], capture_output=True, text=True,
                               timeout=20, check=True).stdout.split()
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Não consegui rodar o interpretador {python}: {exc}")
        return False
    print(f"Python dos peers: {python} ({saida[0]})")
    if saida[1] != "True":
        print("Os peers precisam do Python 3.10 ou mais novo. Use --python com um interpretador que sirva.")
        return False
    return True


def _porta_aberta(porta: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", porta), timeout=0.5):
            return True
    except OSError:
        return False


# =============================================================================
# Cenários (spec: "Cenários de Teste Mínimos")
# =============================================================================

def iniciar_partida(a: Peer, b: Peer, c: Peer, palavra: str = "banana") -> None:
    """alice cria; bob e carol entram nessa ordem; alice dá /start."""
    a.cmd("/create " + palavra)
    a.esperar(r"\[Host\] Game " + re.escape(a.peer_id) + r"/[0-9a-f]{8} created")
    b.cmd("/join " + a.peer_id)
    b.esperar(r"\[Player\] JOIN_OK .* rejoin=false")
    c.cmd("/join " + a.peer_id)
    c.esperar(r"\[Player\] JOIN_OK .* rejoin=false")
    a.cmd("/start")
    b.esperar(r"\[Player\] STATE seq=1 applied: _+ lives=\d+ turn=" + re.escape(b.peer_id))
    c.esperar(r"\[Player\] STATE seq=1 applied")


def cenario_1(h: Harness) -> str:
    """Descoberta e malha: cada /conn mostra exatamente duas conexões (sem duplicadas)."""
    a, b, c = h.tres("T1", 31000)
    time.sleep(3)   # mais um DISCOVER e alguns PINGs: nada de conexão duplicada sobrando
    for p in (a, b, c):
        n = p.conexoes()
        if n != 2:
            raise Falha(f"{p.peer_id} mostra {n} conexões, esperava 2")
    return "3 peers, cada /conn com 2 conexões"


def cenario_2(h: Harness) -> str:
    """Partida completa com vitória: WON, winner, scores e hash conferido."""
    a, b, c = h.tres("T2", 31010)
    iniciar_partida(a, b, c, "banana")
    b.cmd("/guess b")
    c.esperar(r"STATE seq=2 applied: b_____ lives=6 turn=carol@T2")
    c.cmd("/guess a")
    b.esperar(r"STATE seq=3 applied: ba_a_a lives=6 turn=bob@T2")
    b.cmd("/guess n")
    for p in (b, c):
        p.esperar(r"\[Player\] GAME_OVER WON word=banana winner=bob@T2 — hash OK")
    a.esperar(r"\[Host\] Game alice@T2/[0-9a-f]{8} finished: WON by bob@T2")
    if not b.contem(r'"type":"GAME_OVER".*"scores":\{"bob@T2":3,"carol@T2":3\}'):
        raise Falha("scores do GAME_OVER diferentes de bob=3, carol=3")
    return "WON por bob, scores bob=3 carol=3, hash OK nos dois"


def cenario_3(h: Harness) -> str:
    """Partida com derrota: LOST, winner null, palavra revelada."""
    a, b, c = h.tres("T3", 31020, ["--lives", "2"])
    iniciar_partida(a, b, c, "casa")
    b.cmd("/guess x")
    c.esperar(r"STATE seq=2 applied: ____ lives=1 turn=carol@T3")
    c.cmd("/guess z")
    for p in (b, c):
        p.esperar(r"\[Player\] GAME_OVER LOST word=casa winner=null — hash OK")
    return "LOST com winner null"


def cenario_4(h: Harness) -> str:
    """Jogada fora do turno: not_your_turn e nenhum STATE gerado."""
    a, b, c = h.tres("T4", 31030)
    iniciar_partida(a, b, c)
    c.cmd("/guess a")   # é a vez do bob
    c.esperar(r"\[Player\] GUESS_RESULT rejected reason=not_your_turn")
    time.sleep(1)
    if c.contem(r"STATE seq=2 applied"):
        raise Falha("apareceu STATE depois de uma jogada recusada")
    b.cmd("/guess a")
    c.esperar(r"STATE seq=2 applied")   # o próximo STATE é exatamente o seq seguinte
    return "not_your_turn sem STATE; o próximo STATE foi o seq 2"


def cenario_5(h: Harness) -> str:
    """Letra repetida e palpite de palavra."""
    a, b, c = h.tres("T5", 31040)
    iniciar_partida(a, b, c, "banana")
    b.cmd("/guess a")
    c.esperar(r"STATE seq=2 applied: _a_a_a")
    c.cmd("/guess a")
    c.esperar(r"GUESS_RESULT rejected reason=letter_already_used")
    c.cmd("/word bonono")
    b.esperar(r"STATE seq=3 applied: _a_a_a lives=5 turn=bob@T5")
    b.cmd("/word banana")
    c.esperar(r"GAME_OVER WON word=banana winner=bob@T5")
    return "letter_already_used; palavra errada custou 1 vida; palavra certa venceu"


def cenario_6(h: Harness) -> str:
    """Timeout de turno: o turno passa e o STATE indica timeout: true."""
    a, b, c = h.tres("T6", 31050)
    iniciar_partida(a, b, c)
    a.esperar(r"\[Host\] Turn timeout for bob@T6 — skipping", 12)
    c.esperar(r"STATE seq=2 applied: ______ lives=6 turn=carol@T6", 5)
    if not c.contem(r'"last_guess":\{"player":"bob@T6","timeout":true\}'):
        raise Falha("o STATE do timeout não trouxe last_guess com timeout: true")
    return "timeout passou a vez sem custar vida"


def cenario_7_e_8(h: Harness) -> str:
    """Queda de jogador (kill -9) e reconexão com rejoin."""
    a, b, c = h.tres("T7", 31060)
    iniciar_partida(a, b, c)
    c.matar()
    a.esperar(r"\[Host\] Player carol@T7 STALE — removed from game", 10)
    b.esperar(r"STATE seq=2 applied: ______ lives=6 turn=bob@T7")
    if not b.contem(r'"type":"STATE".*"players":\["bob@T7"\]'):
        raise Falha("o STATE depois da queda ainda lista a carol")
    b.cmd("/guess a")
    b.esperar(r"GUESS_RESULT accepted")
    # Cenário 8: carol volta (processo novo) e manda JOIN
    c.iniciar()
    c.esperar(r"\[RDV\] registered carol@T7", 10)
    h.malha(a, b, c)
    c.cmd("/join alice@T7")
    c.esperar(r"\[Player\] JOIN_OK .* rejoin=true")
    c.esperar(r"\[Player\] STATE seq=\d+ applied")
    a.esperar(r"carol@T7 rejoined")
    return "carol removida após kill -9 e partida seguiu; voltou com rejoin=true e STATE corrente"


def cenario_9(h: Harness) -> str:
    """Queda do host: os jogadores abortam localmente e voltam a IDLE."""
    a, b, c = h.tres("T9", 31080)
    iniciar_partida(a, b, c)
    a.matar()
    for p in (b, c):
        p.esperar(r"\[Player\] Host alice@T9 unreachable — game aborted", 10)
    return "bob e carol abortaram localmente"


def cenario_10(h: Harness) -> str:
    """Encerramento limpo: /quit no host gera GAME_OVER ABORTED -> BYE/BYE_OK -> UNREGISTER, nessa ordem."""
    a, b, c = h.tres("T10", 31090)
    iniciar_partida(a, b, c)
    a.cmd("/quit")
    a.esperar(r"\[RDV\] unregistered alice@T10", 15)
    linhas = a.linhas()

    def primeira(padrao: str) -> int:
        for i, linha in enumerate(linhas):
            if re.search(padrao, linha):
                return i
        raise Falha(f"não achei {padrao!r} no log da alice")

    i_over = primeira(r'→ bob@T10 .*"type":"GAME_OVER".*"result":"ABORTED"')
    i_bye = primeira(r'→ bob@T10 .*"type":"BYE".*"reason":"shutdown"')
    i_bye_ok = primeira(r"BYE_OK de bob@T10")
    i_unreg = primeira(r"\[RDV\] unregistered alice@T10")
    if not i_over < i_bye < i_bye_ok < i_unreg:
        raise Falha(f"ordem errada: GAME_OVER={i_over} BYE={i_bye} BYE_OK={i_bye_ok} UNREGISTER={i_unreg}")
    b.esperar(r"\[Player\] GAME_OVER ABORTED")
    return "GAME_OVER ABORTED -> BYE -> BYE_OK -> UNREGISTER, na ordem"


def cenario_stale(h: Harness) -> str:
    """Extra: kill -STOP (processo congelado) exercita os '3 PINGs sem PONG'."""
    a, b, c = h.tres("T11", 31100)
    iniciar_partida(a, b, c)
    c.congelar()
    a.esperar(r"\[KeepAlive\] carol@T11 missed 3 PINGs — marking STALE", 10)
    a.esperar(r"Player carol@T11 STALE — removed from game", 5)
    c.descongelar()
    c.esperar(r"\[Player\] Host alice@T11 unreachable — game aborted", 15)
    c.esperar(r"\[Player\] JOIN_OK .* rejoin=true", 20)   # voltou sozinho (auto-rejoin)
    return "STALE por PING com o processo congelado; ao descongelar, voltou sozinho com rejoin"


def cenario_chat(h: Harness) -> str:
    """Bônus: chat na partida, repassado pelo host."""
    a, b, c = h.tres("T12", 31110)
    iniciar_partida(a, b, c)
    b.cmd("/say oi pessoal")
    c.esperar(r"\[Chat\] <bob@T12> oi pessoal")
    a.esperar(r"\[Chat\] <bob@T12> oi pessoal")
    return "chat repassado pelo host"


CENARIOS = [
    ("1", "Descoberta e malha", cenario_1),
    ("2", "Partida completa com vitória", cenario_2),
    ("3", "Partida com derrota", cenario_3),
    ("4", "Jogada fora do turno", cenario_4),
    ("5", "Letra repetida e palpite de palavra", cenario_5),
    ("6", "Timeout de turno", cenario_6),
    ("7+8", "Queda de jogador e reconexão", cenario_7_e_8),
    ("9", "Queda do host", cenario_9),
    ("10", "Encerramento limpo", cenario_10),
    ("extra", "STALE por PING (kill -STOP)", cenario_stale),
    ("chat", "Bônus: chat na partida", cenario_chat),
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Cenários de teste da spec com rede de verdade (Linux)")
    parser.add_argument("--cenario", help="roda só um (ex.: 7+8, 10, extra, chat)")
    parser.add_argument("--manter", action="store_true", help="não apaga a pasta temporária com os logs")
    parser.add_argument("--python", default=sys.executable, help="interpretador dos peers (ex.: python3.10)")
    parser.add_argument("--rdv-dir", default=RDV_DIR_PADRAO, help="onde está (ou vai ficar) o clone do Rendezvous")
    args = parser.parse_args()

    if os.name == "nt":
        # No Windows puro faltam os sinais do Linux que os cenários usam (kill -9,
        # kill -STOP). O certo é rodar dentro do WSL2, no terminal do Ubuntu.
        print("Este roteiro precisa de Linux. No Windows, rode dentro do WSL2 (terminal do Ubuntu); "
              "veja o passo 1 do INSTRUCOES_AGENTE.md.")
        return 2
    if not _ambiente_ok(args.python):
        return 2

    escolhidos =[c for c in CENARIOS if args.cenario is None or c[0] == args.cenario]
    if not escolhidos:
        print("Cenário desconhecido. Opções: " + ", ".join(c[0] for c in CENARIOS))
        return 2

    resultados = []
    for codigo, nome, funcao in escolhidos:
        h = Harness(args)
        inicio = time.monotonic()
        try:
            h.preparar_rdv()
            detalhe = funcao(h)
            resultados.append((codigo, nome, "PASS", detalhe))
        except Falha as exc:
            resultados.append((codigo, nome, "FAIL", str(exc)))
            h.manter = True
        except Exception:
            resultados.append((codigo, nome, "ERRO", traceback.format_exc()))
            h.manter = True
        finally:
            h.finalizar()
        print(f"[{resultados[-1][2]}] cenário {codigo} ({nome}) em {time.monotonic() - inicio:.1f} s")

    print("\n| Cenário | Descrição | Resultado | Detalhe |")
    print("|---|---|---|---|")
    for codigo, nome, status, detalhe in resultados:
        primeira = detalhe.splitlines()[0] if detalhe else ""
        print(f"| {codigo} | {nome} | {status} | {primeira} |")
    falhas = [r for r in resultados if r[2] != "PASS"]
    for codigo, nome, status, detalhe in falhas:
        print(f"\n--- {status} no cenário {codigo} ({nome}) ---\n{detalhe}")
    print("\nCenário 11 (interoperabilidade com o cliente de referência e o forca-bot) não está aqui: "
          "o professor ainda não publicou o pyp2p-forca. Veja INSTRUCOES_AGENTE.md.")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
