# Guia do código: para estudar e apresentar

Este guia mostra **onde está cada coisa** e **o caminho que cada mensagem faz**
pelo código. O objetivo é que qualquer pessoa do grupo consiga responder a uma
pergunta do professor sobre qualquer parte do trabalho.

---

## 1. Legenda das etiquetas

Todo trecho importante do código tem uma etiqueta no comentário:

| Etiqueta | O que quer dizer |
|---|---|
| `[REQUISITO]` | a spec exige; vem com a seção da spec entre parênteses |
| `[BÔNUS]` | bônus listado na spec (no nosso caso, o chat) |
| `[FLAVOUR]` | extra nosso do tema Minecraft/Hamachi; a spec não pede |
| `[ROBUSTEZ]` | extra nosso que a spec não pede, mas evita uma falha real |
| `[DECISÃO n]` | interpretação de um ponto ambíguo da spec; o *n* é o item de `docs/DECISOES.md` |
| `[TESTE]` | existe só para os testes |

Para listar todos os trechos de uma categoria:

```bash
grep -rn "\[FLAVOUR\]" src/
grep -rn "\[REQUISITO\]" src/game_host.py
grep -rn "\[DECISÃO" src/
```

---

## 2. Mapa dos módulos

```
                         main.py  (argumentos, config.json, log)
                            |
                     p2p_client.py  (P2PForcaApp: liga tudo, tarefas periódicas, /quit)
        +-----------+-------+-------+--------------+---------------+-----------+
        |           |               |              |               |           |
  rendezvous_   peer_connection  message_router  peer_table    keep_alive    cli.py
  connection    (TCP, HELLO,     (valida e       (estados,     (PING/PONG,   (comandos)
  (REGISTER,    desempate,        despacha por    backoff)      RTT, STALE)
  DISCOVER,     fila de escrita)  type)
  UNREGISTER)                        |
                            +--------+---------+
                            |                  |
                       game_host.py      game_player.py
                       (sou o host)      (sou jogador)
                            |
                       hangman.py  (regras puras, sem rede)

  protocol.py: formato das mensagens; todo mundo usa
  [FLAVOUR]: nat.py, lan_discovery.py, visual.py
```

**Arquitetura em uma frase:** cada peer é cliente e servidor ao mesmo tempo. O
Rendezvous só serve para os peers se acharem. Todos se conectam com todos (a
"malha"). Quem cria a partida vira o host temporário e manda no estado, e os
jogadores falam só com ele (a "estrela"), pela mesma conexão TCP da malha.

**Por que asyncio:** um laço de eventos único cuida de todas as conexões e de
todos os timers, sem locks. Só há duas exceções, e nenhuma mexe no estado do
jogo:

- a thread que lê o teclado (`cli.py`), porque ler o teclado bloqueia até
  alguém digitar;
- o pool de threads do próprio asyncio, usado por baixo para resolver nomes
  (DNS, como `pyp2p.mfcaetano.cc`) e para o diagnóstico de NAT.

---

## 3. O que é de quem

| Funcionalidade | Categoria | Onde |
|---|---|---|
| REGISTER, refresh na metade do TTL, DISCOVER periódico, UNREGISTER | REQUISITO | `rendezvous_connection.py`; `p2p_client.py: _registrar, _loop_discover, _loop_refresh, shutdown` |
| Tirar o próprio peer do DISCOVER pelo (name, namespace) | REQUISITO | `peer_table.py: reconcile` |
| Limitador local abaixo de 50 req/min; resposta vazia = bloqueio | ROBUSTEZ | `rendezvous_connection.py: _checar_cota, _request` |
| UNREGISTER sempre com name e port | ROBUSTEZ | `rendezvous_connection.py: unregister` |
| Escutar e discar; HELLO/HELLO_OK com features | REQUISITO | `peer_connection.py: _aceitar, dial` |
| Desempate de conexões duplicadas (menor peer_id) | REQUISITO + DECISÃO 2 | `peer_connection.py: register` |
| PING/PONG, RTT (média dos últimos 10), STALE com 3 PINGs | REQUISITO | `keep_alive.py` |
| Estados DISCOVERED, CONNECTING, CONNECTED, STALE, GONE; backoff | REQUISITO | `peer_table.py` |
| Regras de processamento (unknown_type, not_for_me, bad_request...) | REQUISITO | `message_router.py: handle` |
| Envelope conferido à risca (msg_id, ttl, src/dst); só o HELLO pode vir sem msg_id | REQUISITO + DECISÃO 1 | `protocol.py: check_envelope`; `peer_connection.py: _aceitar, dial` |
| Mensagem de partida fora de contexto: ERROR invalid_state | REQUISITO | `game_player.py: _fora_de_contexto` |
| Lobby: GAME_LIST, JOIN e todos os JOIN_ERR, LEAVE | REQUISITO | `game_host.py: on_game_list, on_join, on_leave`; `game_player.py: list_games, join, leave` |
| Partida: GAME_START, STATE com seq, GUESS, GAME_OVER com scores | REQUISITO | `game_host.py`; `game_player.py` |
| Regras do jogo (normalização, vidas, turnos, pontos) | REQUISITO | `hangman.py` |
| Queda de jogador, rejoin, queda do host, /quit ordenado | REQUISITO | `game_host.py: on_peer_down`; `game_player.py: on_peer_down`; `p2p_client.py: shutdown` |
| CLI completa e logs com módulo, hora e nível; JSON bruto em DEBUG | REQUISITO | `cli.py`; `main.py: setup_logging`; `peer_connection.py: send, _ler` |
| Testes unitários do hangman.py | BÔNUS | `tests/unit/test_hangman.py` |
| Chat na partida | BÔNUS | `game_host.py: on_chat, say`; `game_player.py: say, on_chat` |
| Diagnóstico de NAT, `/nat`, refused x timeout | FLAVOUR | `nat.py`; `p2p_client.py: _diagnosticar_nat, nat_lines` |
| Aviso de WSL2 (o NAT a mais do Windows) no log e no `/nat` | FLAVOUR | `nat.py: wsl_version, wsl_note`; `p2p_client.py: _diagnosticar_nat, nat_lines` |
| "Abrir para LAN" com o pacote do Minecraft | FLAVOUR | `lan_discovery.py`; `p2p_client.py: _candidatos` |
| Bolinhas do Hamachi, barras de ping, desenho da forca | FLAVOUR | `visual.py` |
| Modo Hamachi (Rendezvous dentro de ZeroTier ou Tailscale) | FLAVOUR | `docs/MODO_HAMACHI.md`, `scripts/rdv_local.sh` |
| Mesmo IP público, tentar o loopback antes | ROBUSTEZ | `p2p_client.py: _candidatos` |
| JOIN_OK aplicado na hora em que chega (bug achado nos testes) | ROBUSTEZ | `message_router.py: request(on_reply)`; `game_player.py: _mandar_join` |

---

## 4. O caminho de uma partida inteira

Exemplo: alice hospeda, bob e carol jogam, e a palavra é `banana`.

### 4.1 Ligar o peer

1. `main.py: main` lê argumentos e `config.json`, valida e configura o log.
2. `p2p_client.py: run`:
   1. `PeerServer.start`: bind e listen na `listen_port`. O peer escuta **antes** de se registrar.
   2. `_registrar`: REGISTER no Rendezvous. A resposta traz o IP que o servidor viu, que é o nosso IP público. Aparece no log: `[RDV] registered alice@CIC as 189.x.x.x:8081 (ttl=7200)`.
   3. `_diagnosticar_nat` `[FLAVOUR]`: compara o IP local com o público e diz se o peer está atrás de NAT.
   4. Liga as tarefas periódicas: DISCOVER, refresh e o "tique" de 1 segundo.

### 4.2 Descoberta e malha

1. `_loop_discover` chama `discover_once`, que faz o DISCOVER e passa a lista para `PeerTable.reconcile`. Peer novo entra como DISCOVERED.
2. A cada segundo, `_loop_tique` pergunta à tabela quem está na hora de discar (`due_for_dial`) e chama `_discar`.
3. `PeerServer.dial` abre o TCP, manda HELLO, espera HELLO_OK e confere o `peer_id`. Depois chama `register`, que resolve a conexão duplicada se houver.
4. Do outro lado, `PeerServer._aceitar` recebe o HELLO, responde HELLO_OK e também chama `register`.
5. Se os dois discaram ao mesmo tempo, `register` mantém a conexão aberta pelo menor `peer_id` e manda `BYE duplicate` na outra.
6. A cada `ping_interval`, `KeepAlive.tick` manda PING; o outro lado responde PONG com o mesmo `msg_id`; `on_pong` calcula o RTT.

### 4.3 Lobby

| Quem | Comando ou mensagem | Função |
|---|---|---|
| alice | `/create banana` | `cli.execute` → `app.cmd_create` → `GameHost.create`. Gera o `game_id` (`alice@CIC/8hex`) e o `word_hash`; estado OPEN |
| bob | `/games` | `GamePlayer.list_games` manda GAME_LIST para **todos** os vizinhos ao mesmo tempo |
| alice | GAME_LIST | `MessageRouter.handle` → `GameHost.on_game_list` → GAME_LIST_OK |
| bob | `/join alice@CIC` | `GamePlayer.join` → GAME_LIST para a alice (para saber o `game_id`) → `_mandar_join` (JOIN) |
| alice | JOIN | `GameHost.on_join` → JOIN_OK (ou JOIN_ERR com o motivo) |
| bob | JOIN_OK | `_entrar`: IDLE → JOINED |

### 4.4 Partida

| Quem | Comando ou mensagem | Função |
|---|---|---|
| alice | `/start` | `GameHost.start` → GAME_START para cada jogador → `_difundir_state` (STATE com seq 1) → timer do turno |
| bob, carol | GAME_START, STATE | `GamePlayer.on_game_start` guarda o hash; `on_state` aplica se o seq for maior → PLAYING |
| bob | `/guess b` | `GamePlayer.guess` → GUESS |
| alice | GUESS | `GameHost.on_guess` → `HangmanGame.guess_letter` → GUESS_RESULT **só para o bob** → `_difundir_state` (STATE com seq 2 para **todos**) |
| carol | `/guess a` (na vez do bob) | GUESS_RESULT `not_your_turn`; nenhum STATE é gerado |
| ninguém | (30 s sem jogar) | `_timeout_do_turno` → STATE com `last_guess: {"player": ..., "timeout": true}` |
| bob | `/guess n` (completa) | `guess_letter` devolve `finished` → `_encerrar("WON")` → GAME_OVER com `word`, `winner` e `scores` |
| bob, carol | GAME_OVER | `GamePlayer.on_game_over` confere `sha256(word) == word_hash` → `hash OK` |

Logs que aparecem, iguais aos exemplos da spec:

```
[Host] Game alice@CIC/3f9a2c1b created (word_length=6, lives=6)
[Host] bob@CIC joined (1/4)
[Host] Turn: bob@CIC (timeout 30 s)
[Host] GUESS bob@CIC letter=n → correct, masked=_ana_a
[Player] STATE seq=4 applied: _ana_a lives=5 turn=carol@CIC
[Player] GAME_OVER WON word=banana winner=bob@CIC — hash OK
```

---

## 5. O caminho das falhas

| Cenário | O que acontece | Funções |
|---|---|---|
| 7: jogador cai (`kill -9`) | o kernel fecha o socket da carol, a alice lê EOF na hora | `PeerConnection._ler` (EOF) → `_finalizar` → `PeerServer._conexao_fechou` → `P2PForcaApp._peer_caiu` → `GameHost.on_peer_down` → `_remover_jogador` → STATE |
| 7 (variação): processo congelado (`kill -STOP`) | o socket continua aberto, então só o PING percebe | `KeepAlive.tick`: 3 PINGs sem PONG → `_ficou_stale` → `conn.close` → mesmo caminho acima |
| 8: jogador volta | JOIN de quem já foi jogador | `GameHost.on_join` → `readd_player` (fim do rodízio) → JOIN_OK `rejoin:true` + STATE. Se o processo do jogador continuou vivo, `GamePlayer.on_connection_up` manda o JOIN sozinho |
| 9: host cai | o jogador perde a conexão com o host | `GamePlayer.on_peer_down` → `Host alice@CIC unreachable — game aborted` → IDLE |
| 10: `/quit` | GAME_OVER (ou LEAVE) → BYE/BYE_OK → UNREGISTER | `P2PForcaApp.shutdown` → `GameHost.abort_for_shutdown` → `PeerServer.bye_and_close` (para cada vizinho) → `RendezvousClient.unregister` |

**Ponto que costuma cair em prova:** o `kill -9` **não** é uma queda
silenciosa. Quando um processo morre, o kernel fecha os sockets dele e manda
FIN/RST, e o outro lado percebe na hora. Para testar de verdade os "3 PINGs sem
PONG", é preciso congelar o processo (`kill -STOP`) ou derrubar a rede.

---

## 5b. Os trechos mais difíceis, explicados

### (a) Conexão duplicada: quem fica com qual conexão

Duas conexões entre alice e bob (cada um discou o outro ao mesmo tempo). Os
dois lados fazem a mesma conta, sem conversar:

```
PeerServer.register(nova)
  ├─ não tinha conexão com esse peer ........... nova vira a atual (_tornar_atual)
  ├─ a nova foi aberta pelo MESMO lado da antiga  a antiga morreu para ele: troca pela nova
  └─ abertas por lados diferentes:
       quem fica = a aberta pelo menor peer_id (min(alice, bob) = alice)
       ├─ é a nova ..... nova vira a atual; a antiga recebe BYE "duplicate"
       └─ é a antiga ... _provar_antiga: PING na antiga e espera 2 s
                          ├─ veio PONG .... a nova recebe BYE "duplicate"
                          └─ sem PONG ..... a antiga estava meio aberta: fica a nova
```

- `_extras` guarda as conexões fora da tabela (a que está sendo provada e a
  que está saindo).
- Quando uma conexão fecha, `_conexao_fechou` só avisa "o peer caiu" se era a
  conexão **atual** e não existe outra viva para assumir. Por isso fechar uma
  duplicada nunca tira ninguém da partida.

### (b) Por que o `request()` tem o `on_reply`

O jogador manda JOIN e espera com `await`. O host responde JOIN_OK e, num
rejoin, manda o STATE logo atrás. As duas linhas costumam chegar **no mesmo
segmento TCP**.

A tarefa de leitura entrega o JOIN_OK, o que acorda quem esperava. Mas o
`await` só volta a rodar na próxima volta do laço de eventos, e antes disso a
leitura já entregou o STATE. Se o jogador só virasse JOINED depois do `await`,
o STATE chegaria com ele ainda em IDLE e seria descartado.

O `on_reply` roda **no instante** em que o JOIN_OK chega, antes da próxima
mensagem. Esse bug foi achado pelos testes em memória (`docs/CORRECOES.md`).

### (c) Como a PeerTable decide que um peer GONE voltou

O DISCOVER traz `ttl` e `expires_in` de cada registro, e
`ttl - expires_in` é há quanto tempo ele fez o último REGISTER. Um peer morto
sem UNREGISTER (um "fantasma") continua na lista com esse tempo só aumentando.

Se o tempo **diminui** de um DISCOVER para o outro (mais de 5 s, para ignorar
o arredondamento), ele fez REGISTER de novo, ou seja, está vivo, e tentamos
conectar outra vez. Também tentamos de novo se o ip ou a porta mudaram.

### (d) Conexão com o host trocada no meio da partida

Às vezes a conexão com o host é trocada sem nenhuma queda ser percebida do
nosso lado. Exemplo: a rede caiu e voltou rápido, e o host reconectou antes de
a gente notar.

Nesse caso o host pode ter nos tirado da partida sem a gente saber. Então o
jogador manda JOIN de novo para reafirmar
(`GamePlayer.on_connection_up`):

- se ainda estava no rodízio, o host só devolve o STATE corrente;
- se tinha sido tirado, volta no fim do rodízio.

---

## 6. O flavour, explicado

| Item | O que faz | Conceito de Redes | Analogia |
|---|---|---|---|
| `/nat` e o aviso no log | compara o IP local com o IP que o Rendezvous viu | NAT, IP público x privado, CGNAT, port forwarding | "abrir a porta 25565 no 192.168.0.1" |
| refused x timeout | explica por que uma discagem falhou | RST (porta fechada) x SYN sem resposta (NAT/firewall) | os erros "Connection refused" e "Connection timed out" do Minecraft |
| Aviso de WSL2 | detecta o kernel do WSL e explica o NAT a mais | NAT em camadas (um NAT na frente do outro), máquina virtual com rede própria | o CGNAT da operadora |
| "Abrir para LAN" | anuncia o peer por multicast (224.0.2.60:4445) no formato do Minecraft | multicast, TTL 1, IP de origem do datagrama, candidatos do ICE | o mundo LAN aparecendo na lista do Minecraft |
| loopback antes do IP público | para peers com o mesmo IP público | hairpin NAT | dois amigos na mesma casa |
| Bolinhas no `/conn` e no `/peers` | estado de cada peer | máquina de estados da conexão | o painel do Hamachi; a azul (relay) não existe aqui |
| Barras de ping | RTT de cada vizinho | RTT medido na aplicação | as barrinhas do TAB do Minecraft |
| Modo Hamachi | Rendezvous dentro de ZeroTier ou Tailscale | rede overlay, IP virtual | Hamachi (25.x) e Radmin (26.x) |

A frase para abrir a apresentação: **o trabalho é a metade "ponto de encontro"
do Hamachi; a outra metade, atravessar NAT, a spec deixa de fora de propósito,
e a gente mostra por quê.**

---

## 7. Divisão sugerida da apresentação

O professor pergunta para qualquer um, então **todo mundo** precisa entender a
seção 4 inteira. A divisão abaixo é só de quem *fala* cada parte.

| Pessoa | Parte | Arquivos |
|---|---|---|
| 1 | Motivação (Hamachi e Minecraft), Rendezvous e NAT | `rendezvous_connection.py`, `nat.py`, `peer_table.py`, `docs/MODO_HAMACHI.md` |
| 2 | Malha TCP: handshake, desempate, keep-alive, roteamento das mensagens | `peer_connection.py`, `keep_alive.py`, `message_router.py` |
| 3 | O jogo: host, jogador, regras, STATE e seq, hash | `game_host.py`, `game_player.py`, `hangman.py` |
| 4 (se houver) | Falhas, `/quit`, chat (bônus), demonstração e "o que faltaria para virar um Hamachi" | `p2p_client.py`, seção 5 deste guia |

---

## 8. Perguntas prováveis do professor

1. **Por que o DISCOVER é periódico?** O Rendezvous não tem conexão aberta com
   ninguém (é um comando por conexão), então não consegue avisar quando alguém
   entra ou sai. O peer precisa perguntar de tempos em tempos. Isso se chama
   churn, e o registro expira sozinho pelo TTL (soft-state).
   → `p2p_client.py: _loop_discover`
2. **Como o peer descobre o próprio IP público?** Pela resposta do REGISTER:
   o servidor devolve o IP de origem que ele viu na conexão. Atrás de NAT, é o
   IP do roteador. → `rendezvous_connection.py: register`, `nat.py: classify`
3. **E se dois peers abrirem conexão um para o outro ao mesmo tempo?** Os dois
   aplicam a mesma regra: fica a conexão aberta pelo menor `peer_id`, e a
   outra recebe `BYE duplicate`. Antes de derrubar a nova, ainda testamos se a
   antiga responde. → `peer_connection.py: register`
4. **Para que serve o `ttl` se é sempre 1?** É limite de saltos, como o TTL do
   IP. Fica travado em 1 porque não há relay: mensagem com `dst` de outro peer
   recebe `not_for_me`. → `message_router.py: handle`
5. **Por que `seq` no STATE se o TCP já entrega em ordem?** O TCP garante ordem
   só dentro de uma conexão. Numa reconexão, ou com duas conexões convivendo
   por um instante, a mensagem pode vir por outro caminho. O `seq` garante que
   estado velho nunca sobrescreve estado novo. → `game_player.py: on_state`
6. **Como vocês detectam um peer morto?** São dois jeitos: o socket fechado
   (EOF, no `kill -9`) e 3 PINGs sem PONG (processo travado ou rede caída).
   A tabela de falhas da spec aceita os dois ("PONG ausente ×3 ou socket
   fechado"). O cenário 7 fala em 3 PINGs, mas no `kill -9` o sistema
   operacional fecha o socket e a gente percebe na hora. Os 3 PINGs aparecem
   com `kill -STOP`, que congela o processo sem fechar nada.
   → `peer_connection.py: _ler`, `keep_alive.py: tick`
7. **O que acontece se o host cair?** Cada jogador aborta a partida localmente
   e volta a IDLE. A migração de host é bônus. Se a conexão voltar em até 2
   min, o jogador manda JOIN sozinho. → `game_player.py: on_peer_down`
8. **O que impede o host de trocar a palavra?** O `word_hash` do GAME_START
   (SHA-256 da palavra). No GAME_OVER o jogador recalcula e compara.
   Limitação: sem sal, um jogador pode testar as palavras do dicionário contra
   o hash e descobrir a palavra. O hash prende o host, mas não esconde a
   palavra. A correção seria `sha256(nonce + palavra)`. → `hangman.py: word_hash`
9. **Peer atrás de NAT consegue jogar?** Com quem tem IP público, sim: ele abre
   a conexão e o TCP é de mão dupla. A RFC 5128 chama isso de *connection
   reversal*. Entre dois peers atrás de NAT, não, porque precisaria de relay ou
   hole punching. → `nat.py`, `docs/MODO_HAMACHI.md`
10. **Por que não abrem uma conexão separada para o jogo?** A spec manda
    reaproveitar a conexão da malha. A estrela da partida é lógica: o que muda
    são os tipos de mensagem aceitos. → docstring de `peer_connection.py`
11. **Como o `/quit` garante a ordem GAME_OVER → BYE → UNREGISTER?** Cada
    conexão tem uma única fila de escrita; o GAME_OVER entra antes do BYE. E o
    UNREGISTER só sai depois de todos os BYE_OK (ou dos 2 s de espera).
    → `p2p_client.py: shutdown`, `PeerConnection.send`
12. **Como respeitam o limite de 50 requisições por minuto?** Um peer faz umas
    3 requisições por minuto. Mesmo assim há um limitador local de 40/min. E
    atrás de NAT a cota é dividida com a rede toda, porque é por IP.
    → `rendezvous_connection.py: _checar_cota`
13. **Como funciona o backoff?** Espera `base × 2^n`, com n = tentativas que
    já falharam. Depois de uma queda, as esperas ficam 2, 4, 8, 16 e 32 s, com
    teto de 60 s. Depois de 5 tentativas sem sucesso o peer vira GONE e só
    volta se reaparecer no Rendezvous.
    → `peer_table.py: backoff, mark_dial_failed` (DECISÃO 13)
14. **Qual a diferença entre o Hamachi e o trabalho?**
    - O Hamachi é um overlay de **camada de rede**: placa virtual, qualquer
      tráfego IP, túneis com ajuda do servidor e relay.
    - O nosso é um overlay de **camada de aplicação**: só as nossas mensagens
      JSON, sem relay.
    - Outra diferença: o Hamachi *avisa* quando alguém entra (push), e o
      nosso Rendezvous só *responde* quando perguntam (pull).
15. **O chat não é relay?** Não. O host cria uma mensagem nova para cada
    jogador, como faz com o STATE, e o `ttl` continua 1.
    → `game_host.py: on_chat`
16. **Vocês testaram no WSL. Isso conta como Linux?**
    - O WSL2 roda um kernel Linux de verdade numa máquina virtual leve do
      Windows. Sockets, asyncio, sinais (`kill -9`, `kill -STOP`) e a faixa
      127/8 são do Linux, por isso os cenários rodam igual.
    - A diferença é a rede: no modo padrão, a máquina virtual fica atrás de um
      NAT do Windows. Na mesma máquina isso não muda nada.
    - Entre máquinas, é o mesmo problema do Hamachi: a conexão de fora não
      entra sem encaminhar a porta. O programa avisa isso no `/nat`.
    → `nat.py: wsl_version`, `docs/MODO_HAMACHI.md`
17. **A spec diz que `msg_id` é obrigatório. Por que vocês aceitam HELLO sem
    ele?**
    - É a única exceção. Todo o resto do envelope é conferido à risca, e o que
      falta leva `bad_request`.
    - O cliente de chat do professor, do semestre passado, manda o HELLO e o
      HELLO_OK sem `msg_id`. O cliente de referência da forca pode ter herdado
      esse código, e recusar o HELLO derrubaria a interoperabilidade.
    - É o princípio de robustez das redes: rigoroso no que manda, tolerante no
      que recebe, mas só onde há evidência de que o outro lado faz diferente.
    → `protocol.py: check_envelope` (DECISÃO 1)

---

## 9. Roteiro de demonstração

1. Mostrar o `/nat` em casa: "atrás de NAT".
2. Subir alice, bob e carol, de preferência pelo modo Hamachi ou com um Rendezvous local, e mostrar `/conn` com as bolinhas e o RTT.
3. Fazer uma partida curta (`/create`, `/join`, `/start`, `/guess`), com `/status` mostrando a forca.
4. `/say` no meio da partida (bônus).
5. `kill -9` em um jogador: o host remove o jogador e a partida segue. Depois o jogador volta com `/join` e recebe `rejoin: true`.
6. `/quit` no host: mostrar no log a ordem GAME_OVER → BYE → UNREGISTER.

**Se a demonstração for num notebook com WSL2:**

- Rodem os três peers e o Rendezvous local no mesmo notebook. Funciona como
  num Linux instalado, e é o jeito mais seguro.
- Com notebooks diferentes, precisa do modo espelhado do WSL ou da rede overlay
  instalada dentro do WSL. Veja `docs/MODO_HAMACHI.md`.
- O `/nat` no WSL2 vira assunto: "repare que aqui tem até dois NATs".
