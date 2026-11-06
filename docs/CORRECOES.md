# Correções depois dos testes no Linux

Toda correção feita depois do zip original entra aqui, **com o motivo**. Assim
o grupo sabe o que mudou e por quê, e consegue explicar na apresentação.

Modelo de cada entrada:

```
## AAAA-MM-DD: título curto
- Sintoma: o que falhou (cenário, linha de log)
- Causa: por que falhou
- Correção: o que mudou (arquivo:função)
- Teste: qual teste cobre agora
- Categoria: [REQUISITO] / [ROBUSTEZ] / [FLAVOUR] / [BÔNUS]
```

---

## 2026-11-05: JOIN_OK aplicado só depois do await (achado antes do zip, nos testes em memória)

- **Sintoma:** no rejoin, o jogador ficava em JOINED e não aplicava o STATE.
- **Causa:** o host manda JOIN_OK e o STATE colados. A corrotina do `/join` só
  voltava a rodar depois que a leitura já tinha entregado o STATE, e o STATE
  era descartado porque o jogador ainda estava em IDLE.
- **Correção:** `MessageRouter.request` ganhou o `on_reply`, que roda no
  instante em que a resposta chega. `GamePlayer._mandar_join` usa o `on_reply`
  para mudar o estado na hora.
- **Teste:** `tests/unit/test_cenarios_memoria.py`: `test_8_reconexao_volta_sozinha_com_rejoin`
  e `test_8_jogador_reiniciado_volta_com_join_manual`.
- **Categoria:** [ROBUSTEZ]

## 2026-11-05: correções da revisão adversarial (antes do zip)

Um revisor (somente leitura, sem rodar rede) leu o código procurando falhas
nos caminhos que os testes sem rede não cobrem.

**Corrigido:**

- **Jogador preso em PLAYING depois de uma troca de conexão "silenciosa"** (`GamePlayer.on_connection_up`).
  - Sintoma: o host tirava o jogador da partida e reconectava, e o jogador nunca percebia a queda.
  - Correção: o jogador reafirma a participação com JOIN.
  - Teste: `test_troca_silenciosa_de_conexao_reafirma_com_join`.
- **No rejoin, STATE e JOIN_OK podiam ir por conexões diferentes** (`GameHost.on_join`, `_difundir_state`).
  - Correção: o STATE de quem voltou vai pela mesma conexão do JOIN_OK.
  - Teste: `test_state_de_quem_volta_vai_pela_conexao_do_join`.
- **`already_joined` com o jogador em IDLE** agora vira JOINED (`_mandar_join`).
  - Teste: `test_already_joined_vira_joined`.
- **Discagem antiga em andamento deixava o peer preso em CONNECTING** (`PeerTable.retry_soon`).
- **Qualquer PONG zera a contagem de PINGs sem resposta** (`KeepAlive.on_pong`).
- **Ajustes de rede:**
  - Rendezvous só por IPv4;
  - REGISTER sem `ttl` usa o pedido;
  - handshake cancelado fecha o socket;
  - DNS do diagnóstico de NAT fora do laço de eventos;
  - `ref_msg_id` só vai quando existe.
- **Roteiro de integração:** o `esperar()` descartava as linhas que vinham depois da encontrada. O cenário de `kill -STOP` falharia sempre. Agora as linhas não consumidas ficam guardadas.
- **Textos:**
  - o tempo do Keep Alive do Minecraft varia por versão;
  - o Hamachi usava 5.0.0.0/8 até 2012;
  - o `observed_port` saiu no commit `f67cf80` do pyp2p-rdv;
  - a nota sobre threads no GUIA.

**Categoria:** [ROBUSTEZ], exceto o roteiro de integração, que é [TESTE].

## 2026-11-06: ajustes para testar no WSL2 (antes de qualquer teste)

- **Motivo:** o PC de teste é Windows, com o Linux pelo WSL2, e não um Linux
  instalado. Nenhum teste falhou ainda: são ajustes preventivos.
- **O que não mudou:** o protocolo e a lógica. O WSL2 roda um kernel Linux de
  verdade, e na mesma máquina tudo funciona como num Linux instalado.
- **O que mudou:**
  - `nat.py: wsl_version, wsl_note` e `p2p_client.py: _diagnosticar_nat, nat_lines`:
    o log e o `/nat` avisam do NAT a mais do WSL2. Sem o aviso, o IP local
    172.x e as conexões vindas de outra máquina que não chegam pareceriam
    defeito. `[FLAVOUR]`
  - `main.py`: com Python mais velho que o 3.10, o programa para logo no começo
    e diz o motivo. WSL antigo com Ubuntu 20.04 traz o 3.8. `[ROBUSTEZ]`
  - `tests/integracao/cenarios.py` `[TESTE]`:
    - recusa rodar no Windows puro;
    - imprime o sistema e o Python dos peers;
    - confere o Python dos peers antes de começar;
    - se 127.0.0.2 não servir (modo espelhado do WSL), usa 127.0.0.1 com aviso.
  - `.gitattributes`: fim de linha LF, porque o Git do Windows converte para
    CRLF e o bash quebra nos `.sh`. `[ROBUSTEZ]`
  - Documentação:
    - INSTRUCOES_AGENTE: preparo no WSL2 e Git de dentro do WSL;
    - MODO_HAMACHI: seção "Se o seu Linux é o WSL2";
    - GUIA: pergunta 16 e nota da demonstração;
    - README: tirada a frase "testado em Ubuntu e Debian, também roda em
      macOS", que ainda não era verdade;
    - os comandos dos scripts passaram a `bash scripts/...`, que funciona sem
      permissão de execução.
- **Teste:** `tests/unit/test_flavour_cli.py`:
  - `test_reconhece_wsl2_wsl1_e_linux_instalado`;
  - `test_nota_do_wsl_so_aparece_no_wsl`;
  - `test_painel_nat_mostra_o_aviso_do_wsl`.

## 2026-11-06: conferência linha a linha com a especificação

- **Como foi feita:**
  - O Pedro baixou a spec do repositório do professor. É idêntica, byte a byte, à versão do commit `0fbdb32` (13/10/2026), a que usamos desde o começo.
  - Três revisores leram, cada um, um trecho da spec contra o código, sem rodar nada:
    - Rendezvous e sessão;
    - lobby, partida e regras;
    - CLI, configuração, logs e cenários.
  - Ao todo foram 272 requisitos conferidos.
  - **Nenhuma divergência grave**: nada quebrava cenário de teste nem a interoperabilidade.
- **Divergências corrigidas:**
  - **Envelope**:
    - `msg_id`, `ttl`, `src`/`dst` e o `timestamp` do PING/PONG passaram a ser exigidos, com `bad_request` se faltarem;
    - o handshake também descarta `ttl` diferente de 1;
    - a única tolerância que sobrou é o HELLO sem `msg_id`, com evidência no `pyp2p-chat` do professor.
    
    `protocol.py: check_envelope, ttl_invalido`, `message_router.py: handle`, `peer_connection.py: _aceitar, dial`. [REQUISITO], DECISÃO 1.
  - **Contexto inválido**: STATE, GAME_OVER e GAME_START de partida em que não estamos agora recebem ERROR `invalid_state` (`game_player.py: _fora_de_contexto`). [REQUISITO], DECISÃO 6.
  - **`already_joined`**: o jogador fica em IDLE, como manda a máquina de estados, e manda LEAVE para o host (`game_player.py: _mandar_join`). DECISÃO 6.
  - **`/create` em FINISHED**: agora é recusado; a partida terminada fica 60 s em FINISHED (`game_host.py: create`). [REQUISITO], DECISÃO 5.
  - **`/status`**: mostra a partida em que o peer está jogando, mesmo que a que ele hospedou ainda esteja em FINISHED (`p2p_client.py: status_lines`). O do host agora desenha a forca (`game_host.py: status_lines`). [REQUISITO]
  - **`/join` depois de `/games`**: usa o `game_id` da lista e manda o JOIN direto, como no Exemplo Completo de Sessão (`game_player.py: join`). DECISÃO 12.
  - **GONE**: peer que sumiu do Rendezvous continua GONE quando a conexão fecha (`p2p_client.py: _peer_caiu`). [REQUISITO], DECISÃO 9.
  - **Backoff**: com n = tentativas que já falharam, as esperas ficam 2, 4, 8, 16, 32 s. Antes eram 2, 2, 4, 8, 16 (`peer_table.py: backoff`). DECISÃO 13.
  - **Logs**:
    - a linha de RTT foi para INFO, como no exemplo da spec;
    - o ERROR mandado antes do handshake agora aparece no log DEBUG e leva `dst`;
    - GAME_OVER sem `word` gera WARNING.
- **Pontos que ficam como estão, com motivo:**
  - **Cenário 7.** A spec fala em "3 PINGs perdidos", mas no `kill -9` o sistema operacional fecha o socket e o programa percebe na hora. A tabela de falhas da spec aceita os dois jeitos ("PONG ausente ×3 ou socket fechado"). O caminho dos 3 PINGs é testado no cenário `extra`, com `kill -STOP`.
  - **Palpite com maiúscula ou acento** é aceito pelo host (DECISÃO 4).
- **Teste:** os novos estão em:
  - `tests/unit/test_router.py`;
  - `tests/unit/test_protocol.py`;
  - `tests/unit/test_peer_table.py`;
  - `tests/unit/test_cenarios_memoria.py` (classe `ConferenciaComASpec` e testes do `already_joined` e do `/join`).
  
  Total: 172 testes.
- **Categoria:** [REQUISITO] e [ROBUSTEZ].

## 2026-11-06: o teste passou para os PCs Linux de cada integrante

- **Motivo:**
  - O PC do Pedro só publica o repositório privado; os testes rodam no Linux
    de cada integrante.
  - O roteiro antigo mandava o agente criar o repositório. Se cada integrante
    seguisse esse roteiro, apareceria um repositório novo por pessoa.
- **O que mudou:** só o `INSTRUCOES_AGENTE.md`.
  - O ponto de partida agora é clonar o repositório.
  - O WSL2 virou uma subseção, e não mais o caso único.
  - Cada correção vai numa branch, com Pull Request.
  - O relatório vai para quem pediu o teste.
- **Categoria:** [TESTE]
