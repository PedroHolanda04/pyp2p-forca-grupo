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
peer_table.py: a tabela de peers conhecidos e o estado de cada um.

O que faz:
    Guarda, para cada peer do namespace, o endereço que o Rendezvous informou e
    o estado da conexão:
        DISCOVERED  visto no Rendezvous, ainda sem conexão
        CONNECTING  discando agora
        CONNECTED   conectado (depois do HELLO_OK)
        STALE       a conexão caiu; vai tentar de novo com backoff
        GONE        saiu do Rendezvous ou esgotou as tentativas
    Depois de cada DISCOVER, reconcilia a tabela com a lista do servidor e
    calcula quando tentar de novo cada peer (backoff exponencial).

Onde entra no fluxo:
    O p2p_client.py chama reconcile() depois de cada DISCOVER, pergunta
    due_for_dial() a cada segundo para saber quem discar, e avisa quando uma
    discagem falha ou uma conexão abre ou cai.

Conceitos de Redes:
    - churn: peers entram e saem o tempo todo, então a visão da rede precisa
      ser atualizada sempre (descoberta contínua);
    - backoff exponencial: espera 2, 4, 8, 16... segundos entre tentativas para
      não martelar um peer que não responde (a mesma ideia do Ethernet depois
      de colisão e do TCP depois de timeout);
    - registro com prazo (soft-state): um peer que morre sem UNREGISTER continua
      na lista do servidor até o TTL acabar (até 2 h no padrão).

Analogia Minecraft/Hamachi:
    É a lista de membros do Hamachi com as bolinhas de cada um (o /peers e o
    /conn desenham essas bolinhas).

Categoria predominante: [REQUISITO] (spec: Gerenciamento de Conexões e Reconexões)
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

log = logging.getLogger("PeerTable")

DISCOVERED = "DISCOVERED"
CONNECTING = "CONNECTING"
CONNECTED = "CONNECTED"
STALE = "STALE"
GONE = "GONE"

# Diferença mínima (em segundos) para considerar que um peer se registrou de novo.
# O expires_in vem em segundos inteiros, então dá ±1 s de ruído entre DISCOVERs.
RENOVACAO_MINIMA = 5.0


@dataclass
class PeerRecord:
    """O que sabemos de um peer."""
    peer_id: str
    name: str
    namespace: str
    ip: str | None = None
    port: int | None = None
    rdv_ttl: int | None = None
    registered_at: float | None = None   # estimativa local de quando ele fez o último REGISTER
    in_rdv: bool = False                 # apareceu no último DISCOVER?
    state: str = DISCOVERED
    attempts: int = 0
    next_attempt_at: float = 0.0
    last_error: str | None = None
    gone_reason: str | None = None
    ever_connected: bool = False
    direction: str | None = None


@dataclass
class ReconcileResult:
    """O que mudou num DISCOVER."""
    new: list[str] = field(default_factory=list)
    absent: list[str] = field(default_factory=list)       # sumiram do Rendezvous
    revived: list[str] = field(default_factory=list)      # eram GONE e se registraram de novo
    duplicates: list[str] = field(default_factory=list)   # peer_id com mais de um registro
    self_record: dict | None = None                       # o nosso próprio registro


class PeerTable:
    """Tabela de peers do namespace, sincronizada com o Rendezvous."""

    def __init__(self, my_name: str, my_namespace: str, *, base_backoff: float, max_backoff: float,
                 max_attempts: int, dial_stagger: float = 0.0, clock=time.monotonic) -> None:
        self.my_name = my_name
        self.my_namespace = my_namespace
        self.my_id = f"{my_name}@{my_namespace}"
        self.base_backoff = base_backoff
        self.max_backoff = max_backoff
        self.max_attempts = max_attempts
        self.dial_stagger = dial_stagger
        self._clock = clock
        self._peers: dict[str, PeerRecord] = {}

    # ----- consultas ---------------------------------------------------------

    def get(self, peer_id: str) -> PeerRecord | None:
        return self._peers.get(peer_id)

    def records(self) -> list[PeerRecord]:
        return [self._peers[k] for k in sorted(self._peers)]

    def backoff(self, falhas: int) -> float:
        """[REQUISITO] (spec: Gerenciamento de Conexões) base_backoff × 2^n, limitado a max_backoff.

        [DECISÃO 13] n = número de tentativas que já falharam. Depois de uma queda, com base 2:
        2 s até a 1ª reconexão (n = 0), 4 s depois da 1ª falha, 8 s, 16 s, 32 s, e
        o teto de 60 s.
        """
        return min(self.base_backoff * (2 ** max(falhas, 0)), self.max_backoff)

    def due_for_dial(self) -> list[PeerRecord]:
        """Peers que estão na hora de discar (DISCOVERED ou STALE, com o backoff vencido)."""
        agora = self._clock()
        return [r for r in self._peers.values()
                if r.state in (DISCOVERED, STALE) and r.in_rdv and r.ip and r.port and agora >= r.next_attempt_at]

    # ----- reconciliação com o Rendezvous ------------------------------------

    def reconcile(self, rdv_peers: list[dict]) -> ReconcileResult:
        """Atualiza a tabela com a lista de um DISCOVER bem-sucedido.

        [REQUISITO] (spec: Gerenciamento de Conexões, "Reconciliação") peers
        novos entram como DISCOVERED e recebem tentativa de conexão; peers que
        sumiram do Rendezvous viram GONE. Quem fecha a conexão com BYE é o
        p2p_client.py, que sabe a idade de cada conexão.
        """
        agora = self._clock()
        resultado = ReconcileResult()
        melhores: dict[str, dict] = {}

        for item in rdv_peers:
            try:
                nome = item["name"]
                namespace = item["namespace"]
                ip = item["ip"]
                porta = int(item["port"])
                ttl = int(item.get("ttl", 0))
                expira = int(item.get("expires_in", 0))
            except (KeyError, TypeError, ValueError):
                continue
            if not (isinstance(nome, str) and isinstance(namespace, str) and isinstance(ip, str)):
                continue
            idade = max(ttl - expira, 0)   # há quanto tempo foi o último REGISTER dele
            entrada = {"name": nome, "namespace": namespace, "ip": ip, "port": porta, "ttl": ttl,
                       "expires_in": expira, "age": idade}

            # [REQUISITO] (spec: DISCOVER, nota) a resposta inclui o próprio peer:
            # filtramos pelo par (name, namespace), não pelo IP, porque atrás de
            # NAT vários peers dividem o mesmo IP.
            if nome == self.my_name and namespace == self.my_namespace:
                if resultado.self_record is None or idade < resultado.self_record["age"]:
                    resultado.self_record = entrada
                continue
            if namespace != self.my_namespace:
                continue   # a malha é por namespace

            pid = f"{nome}@{namespace}"
            atual = melhores.get(pid)
            if atual is not None:
                # [ROBUSTEZ] o servidor guarda registros pela chave (ip, namespace, name).
                # Se o IP público de alguém mudou, ou se dois alunos usam o mesmo
                # nome, o mesmo peer_id aparece duas vezes. Ficamos com o registro
                # mais novo (menor idade = ttl - expires_in).
                if pid not in resultado.duplicates:
                    resultado.duplicates.append(pid)
                if idade >= atual["age"]:
                    continue
            melhores[pid] = entrada

        for pid, e in melhores.items():
            registrado_em = agora - e["age"]
            rec = self._peers.get(pid)
            if rec is None:
                rec = PeerRecord(pid, e["name"], e["namespace"])
                self._peers[pid] = rec
                # [ROBUSTEZ] o peer de id maior espera um pouco antes de discar o de
                # id menor, que é quem "vence" o desempate. Isso diminui as conexões
                # duplicadas sem mudar a regra da spec (todo mundo ainda disca).
                rec.next_attempt_at = agora + (self.dial_stagger if self.my_id > pid else 0.0)
                resultado.new.append(pid)
            elif rec.state == GONE:
                mudou_endereco = (rec.ip, rec.port) != (e["ip"], e["port"])
                renovou = rec.registered_at is not None and registrado_em > rec.registered_at + RENOVACAO_MINIMA
                if mudou_endereco or renovou or not rec.in_rdv:
                    # [DECISÃO 8] GONE "até reaparecer em um DISCOVER" (spec): como um peer
                    # morto sem UNREGISTER continua na lista até o TTL, só tentamos de
                    # novo se ele sumiu e voltou, se renovou o registro ou se mudou de endereço.
                    rec.state = DISCOVERED
                    rec.attempts = 0
                    rec.next_attempt_at = agora
                    rec.gone_reason = None
                    resultado.revived.append(pid)
            rec.ip, rec.port, rec.rdv_ttl = e["ip"], e["port"], e["ttl"]
            rec.registered_at = registrado_em
            rec.in_rdv = True

        for pid, rec in self._peers.items():
            if pid not in melhores and (rec.in_rdv or rec.state == CONNECTED):
                rec.in_rdv = False
                resultado.absent.append(pid)
        return resultado

    # ----- eventos -----------------------------------------------------------

    def ensure(self, peer_id: str) -> PeerRecord:
        """Garante um registro (ex.: alguém conectou em nós antes de aparecer no DISCOVER)."""
        rec = self._peers.get(peer_id)
        if rec is None:
            nome, _, namespace = peer_id.partition("@")
            rec = PeerRecord(peer_id, nome, namespace)
            self._peers[peer_id] = rec
        return rec

    def mark_connecting(self, peer_id: str) -> None:
        self.ensure(peer_id).state = CONNECTING

    def mark_dial_failed(self, peer_id: str, kind: str) -> None:
        """Discagem falhou: agenda nova tentativa com backoff ou desiste (GONE)."""
        rec = self.ensure(peer_id)
        if rec.state == CONNECTED:
            return   # ele conectou em nós enquanto discávamos
        rec.attempts += 1
        rec.last_error = kind
        if rec.attempts >= self.max_attempts:
            rec.state = GONE
            rec.gone_reason = f"{rec.attempts} tentativas sem sucesso ({kind})"
            log.info("%s GONE: %s; só tentamos de novo se ele reaparecer no Rendezvous", peer_id, rec.gone_reason)
            return
        rec.state = STALE if rec.ever_connected else DISCOVERED
        espera = self.backoff(rec.attempts)
        rec.next_attempt_at = self._clock() + espera
        log.debug("%s: tentativa %d/%d falhou (%s); próxima em %.1f s", peer_id, rec.attempts,
                  self.max_attempts, kind, espera)

    def retry_soon(self, peer_id: str, espera: float = 1.0) -> None:
        """Volta a ficar na fila de discagem daqui a pouco, sem contar como tentativa.

        [ROBUSTEZ] usado quando ainda havia uma discagem antiga em andamento:
        sem isso o peer ficaria preso em CONNECTING para sempre.
        """
        rec = self.ensure(peer_id)
        if rec.state in (CONNECTED, GONE):
            return
        rec.state = STALE if rec.ever_connected else DISCOVERED
        rec.next_attempt_at = self._clock() + espera

    def mark_connected(self, peer_id: str, direction: str) -> None:
        rec = self.ensure(peer_id)
        rec.state = CONNECTED
        rec.direction = direction
        rec.attempts = 0
        rec.ever_connected = True
        rec.last_error = None
        rec.gone_reason = None

    def mark_disconnected(self, peer_id: str, reason: str, graceful: bool = False) -> None:
        """A conexão caiu.

        graceful=True (o peer mandou BYE com reason "shutdown"): ele saiu de vez,
        então vai para GONE sem tentar reconectar [DECISÃO 9]. Senão: STALE, com
        reconexão por backoff (spec: Gerenciamento de Conexões).
        """
        rec = self.ensure(peer_id)
        rec.direction = None
        if graceful:
            if rec.state != GONE:   # se já estava GONE (sumiu do Rendezvous), mantém o motivo
                rec.gone_reason = "saiu (BYE shutdown)"
            rec.state = GONE
            return
        rec.state = STALE
        rec.attempts = 0
        espera = self.backoff(0)
        rec.next_attempt_at = self._clock() + espera
        log.info("%s STALE (%s); reconexão em %.1f s", peer_id, reason, espera)

    def mark_gone(self, peer_id: str, reason: str) -> None:
        rec = self.ensure(peer_id)
        rec.state = GONE
        rec.gone_reason = reason
