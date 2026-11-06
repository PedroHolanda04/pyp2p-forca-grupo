# Decisões de interpretação da spec

A spec do PyP2P-Forca deixa alguns pontos em aberto. Para cada um, este
arquivo registra o que decidimos e por quê. O código marca esses trechos com
`[DECISÃO n]`, e o número é o desta lista.

A regra geral foi seguir a spec ao pé da letra no que ela define e, onde ela
não define, escolher a leitura mais segura para a **interoperabilidade** com o
cliente de referência do professor, que ainda não foi publicado.

---

## 1. Envelope à risca, com uma única tolerância

- O que mandamos segue a spec à risca: nomes de campo, tipos, `ttl: 1`, `msg_id` repetido nas respostas.
- O envelope do que recebemos também é conferido à risca, seção "Envelope comum":
  - `msg_id` e `ttl` são obrigatórios em toda mensagem;
  - `src` e `dst` são obrigatórios em toda mensagem, menos HELLO, HELLO_OK, PING e PONG;
  - PING e PONG precisam de `timestamp`;
  - faltou algum desses, ou veio com tipo errado: ERROR `bad_request`;
  - `ttl` diferente de 1: a mensagem é descartada sem resposta;
  - vale também no handshake, e o lado que disca também responde com ERROR quando o HELLO_OK vem quebrado.
- **A única tolerância: HELLO e HELLO_OK sem `msg_id` são aceitos.**
  - O cliente de chat do professor, do semestre passado (`pyp2p-chat`, arquivo `src/chat/peer_connection.py`, conferido em 06/11/2026), monta o HELLO e o HELLO_OK sem `msg_id`.
  - O cliente de referência do PyP2P-Forca ainda não saiu e pode ter herdado esse código.
  - Recusar derrubaria a conexão com ele, e com ela o critério 7 da avaliação (interoperabilidade).
  - É o princípio de robustez das redes, "seja tolerante no que aceita": aplicado só onde há evidência de que o outro lado faz diferente.
- Dos campos próprios de cada tipo, exigimos os que o programa usa para processar a mensagem; campo extra é ignorado.
- O HELLO_OK leva as nossas features, não uma cópia das recebidas. O cliente de chat do professor copiava as do outro lado, e isso quebraria a negociação de features.
- Resposta que chega depois do timeout não vira ERROR, só log DEBUG. É coisa normal de rede, e um ERROR aí pareceria bug no log de quem avalia.

Onde está: `protocol.py` (`check_envelope`, `ttl_invalido`, campos por tipo), `message_router.py` (`handle`), `peer_connection.py` (`_aceitar`, `dial`, `_erro_cru`).

## 2. Conexões duplicadas

A regra da spec vale sempre: fica a conexão aberta pelo peer de menor `peer_id`, e a outra recebe `BYE reason: "duplicate"`. Ela precisou de complementos em três casos:

- **O mesmo lado abriu uma segunda conexão.** Se a antiga ainda estivesse viva para ele, ele não abriria outra. Então a antiga morreu do lado dele, e ficamos com a nova.
- **A regra manda ficar com a antiga, mas ela pode estar meio aberta.** Isso acontece quando o outro lado já a perdeu numa queda de rede. Antes de derrubar a nova, mandamos um PING de prova na antiga e esperamos 2 s. Se não vier PONG, fica a nova. Sem isso, os dois ficariam sem conexão até o STALE (cerca de 90 s). Nesse caso, de propósito, pode ficar a conexão aberta pelo peer de `peer_id` **maior**: foge da letra da regra só quando a outra conexão já está morta.
- **O fechamento da duplicada não pode tirar ninguém da partida.** Por isso o jogo e a PeerTable só são avisados quando cai a **última** conexão com aquele peer.

Para diminuir as duplicadas sem mudar a regra, o peer de `peer_id` maior espera 1,5 s antes de discar um de `peer_id` menor (`dial_stagger`). Ninguém deixa de discar.

Onde está: `peer_connection.py` (`register`, `_provar_antiga`, `_conexao_fechou`), `peer_table.py` (`reconcile`).

## 3. JOIN e rejoin

| Situação | Resposta |
|---|---|
| partida OPEN, jogador novo, tem vaga | JOIN_OK `rejoin: false` |
| partida OPEN, quem já está nela manda JOIN de novo | JOIN_ERR `already_joined` |
| partida OPEN e cheia | JOIN_ERR `game_full` |
| partida RUNNING, quem já foi jogador dela | JOIN_OK `rejoin: true` + STATE |
| partida RUNNING, peer que nunca jogou | JOIN_ERR `game_running` |
| partida FINISHED | JOIN_ERR `game_finished` |
| sem partida ou `game_id` diferente | JOIN_ERR `unknown_game` |

- Quem saiu do rodízio (caiu ou mandou LEAVE) volta no **fim** do rodízio. O STATE vai para todos com `seq + 1`, porque a lista de jogadores mudou.
- Pode acontecer de o jogador mandar JOIN de novo antes de o host perceber que a conexão antiga caiu. Nesse caso ele **ainda está** no rodízio: respondemos `rejoin: true`, ele mantém a posição e recebe o STATE corrente.

Onde está: `game_host.py` (`on_join`).

## 4. Ordem das checagens do GUESS e palavra de tamanho errado

1. Se o host não tem partida, ou se o `src` não é jogador dela, a resposta é ERROR `invalid_state`. É o mesmo caso do exemplo de ERROR da spec ("GUESS received but no game running").
2. Se a partida não está RUNNING, a resposta é GUESS_RESULT `game_not_running`.
3. Se não é a vez do jogador: `not_your_turn`. Essa checagem vem antes do formato, para o cenário 4 sempre dar `not_your_turn`.
4. Se o formato está errado: `invalid_letter` ou `invalid_word`.
5. Se a letra já foi tentada: `letter_already_used`.

- Palpite de palavra com tamanho diferente do da secreta é um palpite **errado** e custa vida. `invalid_word` fica só para formato inválido: fora de a-z ou fora de 3 a 20 letras.
- Mensagem GUESS sem `letter` nem `word`, ou com os dois, recebe ERROR `bad_request`.
- **Maiúscula e acento no palpite:**
  - o nosso jogador normaliza antes de mandar, então o que sai na rede é sempre `a`–`z`, como a spec pede;
  - o nosso host aceita `A` ou `á` vindos de outro cliente e normaliza para `a`, em vez de recusar com `invalid_letter`;
  - é tolerância na entrada: nenhum cenário da spec depende disso.

Onde está: `game_host.py` (`on_guess`), `hangman.py` (`_checar_vez`, `guess_word`).

## 5. Saídas, cancelamento e fim de partida

- **LEAVE em OPEN:** a partida continua aberta, mesmo com 0 jogadores, porque uma partida recém-criada também tem 0.
- **Ninguém sobrou em RUNNING:** GAME_OVER ABORTED `no_players`, enviado a ninguém e só registrado. Volta direto a IDLE, como a seção LEAVE da spec diz.
- **LEAVE sempre recebe LEAVE_OK.** Sair é idempotente.
- **`/cancel`:** GAME_OVER ABORTED com `reason: "host_shutdown"`. A spec só define `host_shutdown` e `no_players` e descreve ABORTED como "host encerrou ou nenhum jogador restou". Jogadores que ainda estão em JOINED (partida OPEN) também recebem o GAME_OVER.
- **WON ou LOST:** vai GUESS_RESULT e depois GAME_OVER, sem STATE final, como no "Exemplo Completo de Sessão" da spec. Se outro host mandar um STATE final, o nosso jogador aplica normalmente.
- **`last_guess`:** o STATE de timeout leva `last_guess: {"player": ..., "timeout": true}`. STATE causado por entrada ou saída de jogador mantém o `last_guess` anterior.
- **`scores`:** inclui todos que jogaram, inclusive quem fez 0 ponto ou saiu no meio.
- **FINISHED:** dura 60 s (`finished_linger`) e depois volta a IDLE, como na máquina de estados do host.
  - Durante esse tempo, o `/create` é recusado, com os segundos que faltam. Na máquina de estados, o `/create` só sai de IDLE.
  - Nesse período, o GAME_LIST_OK continua mostrando a partida como FINISHED, e um JOIN atrasado recebe `game_finished`.
  - Entrar como jogador na partida de outro peer continua liberado, porque a nossa já acabou.

Onde está: `game_host.py` (`_remover_jogador`, `cancel`, `_encerrar`).

## 6. Jogador que volta sem GAME_START e auto-rejoin

- No rejoin, o host manda JOIN_OK e STATE, mas não manda GAME_START. Então o jogador vai para PLAYING com o primeiro STATE.
- Se o processo do jogador continuou vivo (só a conexão caiu), ele guardou o `word_hash` antes da queda e confere no GAME_OVER.
- Se o processo foi reiniciado, não tem hash para conferir. Aí o log diz "hash not verifiable (no GAME_START)" em INFO. Nunca dizemos "host cheated" sem ter o hash.
- Quando a conexão com o host cai no meio da partida, o jogador aborta localmente, como a spec manda, e guarda (host, game_id) por 120 s. Se a conexão com aquele host voltar nesse tempo, ele manda JOIN sozinho. É o "Reenvia JOIN ao reconectar" da tabela de falhas.
- Não há auto-rejoin depois de GAME_OVER nem de BYE shutdown.
- **Conexão com o host trocada sem queda percebida:** o host pode ter nos tirado da partida sem a gente saber, então reafirmamos com um JOIN. Se ainda estávamos no rodízio, o host devolve o STATE corrente (item 3); se não, voltamos no fim do rodízio.
- **JOIN_ERR `already_joined` quando estamos em IDLE:**
  - Quer dizer que o host ainda nos lista na partida aberta. Por exemplo: o programa reiniciou e o host não percebeu.
  - Ficamos em IDLE, como a máquina de estados da spec manda para qualquer JOIN_ERR.
  - Mandamos LEAVE para o host nos tirar do rodízio, e o `/join` seguinte entra normalmente.
- **Mensagem de partida fora de contexto:** STATE, GAME_OVER ou GAME_START de uma partida em que não estamos recebe ERROR `invalid_state`, como a regra de processamento da spec manda.
  - No GAME_START com o jogador em IDLE, mandamos também um LEAVE: o host acha que somos jogadores (por exemplo, um JOIN_OK que se perdeu), e só o LEAVE nos tira do rodízio dele.
  - Exceção: STATE com `seq` velho, da nossa própria partida, é descartado só com log DEBUG, como manda a tabela de falhas.
- **GAME_OVER sem o campo `word`:** não dá para conferir o `word_hash`, e isso vai para o log como WARNING. A partida termina mesmo assim, para o jogador não ficar preso.

Onde está: `game_player.py` (`on_peer_down`, `on_connection_up`, `_mandar_join`, `_entrar`, `_fora_de_contexto`, `on_game_over`).

## 7. Ordem do /quit

1. Para a descoberta, as discagens e o servidor.
2. Se é host com partida: GAME_OVER ABORTED (`host_shutdown`). Se é jogador: LEAVE, esperando LEAVE_OK até 2 s.
3. BYE `shutdown` para todos em paralelo, esperando BYE_OK até 2 s.
4. UNREGISTER, sempre com `name` e `port`.
5. Sai.

Cada conexão tem **uma** fila de escrita. Por isso o GAME_OVER sempre sai antes do BYE da mesma conexão.

Onde está: `p2p_client.py` (`shutdown`), `peer_connection.py` (`PeerConnection.send`, `bye_and_close`).

## 8. Peers fantasmas (GONE)

A spec diz que um peer vira GONE depois de esgotar as tentativas e fica assim "até reaparecer em um DISCOVER". O problema é que um peer morto sem UNREGISTER continua no DISCOVER até o TTL acabar, que pode levar 2 h.

Decisão: um peer GONE só volta para DISCOVERED se uma destas coisas acontecer:

- ele sumiu da lista e voltou;
- ele **renovou** o registro (o `expires_in` deu um salto, porque fez REGISTER de novo);
- o ip ou a porta dele mudaram.

Um HELLO de entrada faz o peer voltar na hora.

Onde está: `peer_table.py` (`reconcile`).

## 9. Peer que some do Rendezvous e BYE shutdown

- Peer ausente do DISCOVER vira GONE, e a conexão com ele, se houver, fecha com BYE. Só fazemos isso se a conexão é **anterior** ao DISCOVER; uma conexão aberta enquanto o DISCOVER estava a caminho espera o próximo ciclo.
- Peer que mandou `BYE reason: "shutdown"` vai direto para GONE, sem tentativas de reconexão: ele saiu de vez.
- Quando a conexão com um peer que já está GONE fecha, ele continua GONE. Não vira STALE nem ganha reconexão.

Onde está: `p2p_client.py` (`discover_once`, `on_bye`, `_peer_caiu`), `peer_table.py` (`mark_disconnected`).

## 10. Formato do CHAT (bônus)

A spec só diz "chat na partida (CHAT difundido pelo host)". O formato que definimos:

```json
{"type":"CHAT","msg_id":"…","src":"bob@CIC","dst":"alice@CIC","game_id":"alice@CIC/3f9a2c1b","text":"alguém chuta o r","ttl":1}
{"type":"CHAT","msg_id":"…","src":"alice@CIC","dst":"carol@CIC","game_id":"alice@CIC/3f9a2c1b","from":"bob@CIC","text":"alguém chuta o r","ttl":1}
```

- A primeira mensagem é do jogador para o host. A segunda é o host repassando para cada um dos outros jogadores.
- **Negociação:** a feature `"chat"` vai no HELLO. Só mandamos CHAT para quem anunciou `chat`. Se alguém anunciar e responder `ERROR unknown_type`, desligamos o chat para ele.
- **É difusão, não relay:** o host gera uma mensagem nova para cada jogador, como faz com o STATE, e o `ttl` continua 1.
- **Só jogador da partida fala**, com limite de 1 mensagem por segundo e até 300 caracteres.
- **O texto é limpo de sequências ANSI e caracteres de controle**, para ninguém bagunçar o terminal dos outros.

Onde está: `game_host.py` (`on_chat`, `say`), `game_player.py` (`say`, `on_chat`), `p2p_client.py` (`on_chat`).

## 11. Para qual endereço discar

Para cada peer, tentamos estes endereços em ordem, até um responder com o `peer_id` certo no HELLO_OK:

1. **LAN** `[FLAVOUR]`: o endereço anunciado no "Abrir para LAN", se for recente.
2. **127.0.0.1** `[ROBUSTEZ]`: só se o peer tem o **mesmo IP público** que nós, ou seja, está atrás do mesmo NAT (mesma casa, mesma rede). Conectar no IP público de dentro da própria rede exige port forwarding e *hairpin NAT* no roteador, o que raramente funciona. Pode ser a mesma máquina.
3. **IP e porta do Rendezvous**: o caminho normal da spec.

Conferir o `peer_id` do HELLO_OK evita conectar no peer errado. Por exemplo: duas máquinas da mesma casa usando a mesma porta.

Onde está: `p2p_client.py` (`_candidatos`), `peer_connection.py` (`dial`).

## 12. De onde o /join tira o game_id

O comando é `/join <host_peer_id>`, mas a mensagem JOIN precisa do `game_id`.

- No "Exemplo Completo de Sessão" da spec, o jogador dá `/games` e depois `/join`, e o JOIN é a primeira mensagem do `/join`. Fazemos igual: o `/join` usa o `game_id` que o último `/games` trouxe daquele host.
- Se ninguém deu `/games` antes, o `/join` pergunta ao host com GAME_LIST e usa a resposta.
- Se a lista do `/games` estava velha, o host responde JOIN_ERR `unknown_game`. Nesse caso esquecemos aquele `game_id`, e o próximo `/join` pergunta de novo.

Onde está: `game_player.py` (`list_games`, `join`).

## 13. Backoff: o que é o n

A spec diz `base_backoff × 2^n`, limitado a `max_backoff`, mas não define o n.

- Usamos n = número de tentativas que já falharam.
- Depois de uma queda, com base 2, as esperas ficam 2, 4, 8, 16 e 32 s. Depois de 5 tentativas sem sucesso (`max_reconnect_attempts`), o peer vira GONE.

Onde está: `peer_table.py` (`backoff`, `mark_dial_failed`, `mark_disconnected`).
