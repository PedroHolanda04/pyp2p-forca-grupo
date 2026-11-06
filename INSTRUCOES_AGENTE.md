# Instruções para o agente (Claude, Antigravity ou outro) que vai testar o PyP2P-Forca

Você está recebendo o projeto **PyP2P-Forca**, um trabalho de Redes de
Computadores da UnB. É um cliente P2P de jogo da forca em Python, que conversa
com um servidor Rendezvous. O código está no repositório **privado** do grupo
no GitHub.

O código foi escrito numa máquina **onde era proibido rodar qualquer
servidor**. Por isso, até agora só rodaram os testes sem rede. **O seu trabalho
é testar com rede de verdade, aqui no Linux (instalado ou WSL2), corrigir o que
for preciso registrando o motivo, e devolver as correções ao repositório por
Pull Request.**

Leia este arquivo inteiro antes de começar. Para entender o código, use o
`docs/GUIA_DO_CODIGO.md`. As decisões sobre a spec estão em
`docs/DECISOES.md`.

---

## 0. Regras de conduta (obrigatórias)

1. **Não mude regra do protocolo para um teste passar.**
   - A referência é a spec: `src/docs/RC202602 - PyP2P-Forca - Especificacao Trabalho.md`
     em https://github.com/mfcaetano/pyp2p-rdv, mais o `docs/DECISOES.md`.
   - Se um teste falhar porque o *teste* está errado (por exemplo, um regex de
     log), corrija o teste e diga isso no relatório.
   - Se for bug do programa, corrija o programa.
2. **Toda correção:**
   - segue o padrão de comentários do projeto: português, etiqueta
     `[REQUISITO]`, `[ROBUSTEZ]`, `[FLAVOUR]` etc. e a seção da spec;
   - ganha um teste em `tests/unit/`, quando der para testar sem rede;
   - é registrada em `docs/CORRECOES.md`, **com o motivo**;
   - é seguida de nova rodada de `python3 scripts/checar_py310.py` e dos testes;
   - vai numa branch com Pull Request, nunca direto na `main` (seção 6).
3. **Não use o servidor público do professor** (`pyp2p.mfcaetano.cc`) sem
   combinar antes com o Pedro. Os testes automáticos usam um Rendezvous local.
4. **O repositório continua PRIVADO.** Não crie outro repositório, cópia
   pública nem fork público: outros grupos poderiam copiar o trabalho.
5. **Python 3.10 ou mais novo, só biblioteca padrão.** Não acrescente
   dependências externas.
6. Não apague os cabeçalhos `>>> EQUIPE` / `<<< EQUIPE` dos arquivos: o script
   `scripts/preencher_equipe.py` depende deles.
7. **Tudo roda num Linux**, instalado ou WSL2. No Windows, nunca no PowerShell
   ou no CMD.
8. **Não mude configuração do sistema** (rede, firewall, Windows, WSL) sem o
   dono da máquina autorizar.

---

## 1. Preparar o ambiente

```bash
python3 --version          # precisa ser 3.10 ou mais novo
git --version
git clone https://github.com/<DONO_DO_REPOSITORIO>/pyp2p-forca-grupo.git
cd pyp2p-forca-grupo
```

- O endereço certo está na página do repositório, no botão **Code**.
- O repositório é privado. Antes de clonar, é preciso:
  - aceitar o convite do GitHub;
  - fazer login no terminal. O `gh auth login` resolve; escolha HTTPS.
- Versão do Python por distribuição:
  - o Ubuntu 22.04 traz o 3.10, a versão mínima, o que é ótimo para o teste;
  - o 24.04 traz o 3.12;
  - o 20.04 traz o 3.8, que **não serve**. Nesse caso, pare e avise o dono da
    máquina.
- Se o sistema tiver mais de uma versão do Python, teste também com a mais
  antiga disponível (de preferência a 3.10), passando `--python python3.10` no
  passo 3.

### Se o Linux é o WSL2 (Windows)

O WSL2 roda um kernel Linux de verdade numa máquina virtual leve do Windows.
Para o programa e para os testes daqui (tudo na mesma máquina), é igual a um
Linux instalado. Mudam três cuidados.

**a) Confira que os comandos rodam dentro do Linux.**

```bash
uname -sr        # no WSL2 aparece "microsoft-standard-WSL2"
```

- O jeito mais simples é trabalhar de dentro do terminal do Ubuntu. O Claude
  Code também roda dentro do WSL.
- Se você (agente) só consegue rodar comandos do lado do Windows, mande cada
  um assim: `wsl -- bash -lc "cd ~/pyp2p-forca-grupo && <comando>"`.
- No PowerShell, `wsl -l -v` mostra a versão do WSL, que tem que ser **2**.
  Se for 1, pare e avise o dono da máquina.

**b) Clone no disco do Linux (`~`), não em `/mnt/c`.**

Em `/mnt/c`, o disco do Windows:

- ler e gravar é lento;
- as permissões do Linux não ficam gravadas, e o Git passa a ver todo arquivo
  como executável;
- programas do Windows podem trocar o fim de linha.

**c) Fim de linha tem que ser LF (o do Linux).**

Use o `git` de dentro do WSL nessa pasta, e não o Git do Windows. Para conferir:

```bash
grep -rlI $'\r' --exclude-dir=tools --exclude-dir=.git . || echo "OK: nenhum arquivo com CRLF"
```

- O `.gitattributes` do projeto já força LF.
- Se aparecer algum arquivo, volte para LF com `sed -i 's/\r$//' <arquivo>`
  antes de seguir.

## 2. Checagem estática e testes sem rede

```bash
python3 scripts/checar_py310.py
python3 -m unittest discover -s tests/unit
```

Resultado esperado: `OK: ... compatíveis com Python 3.10` e todos os testes
`OK`. Foram 172 testes na máquina de origem, com Python 3.14.

## 3. Cenários da spec com rede de verdade (o mais importante)

```bash
python3 tests/integracao/cenarios.py --manter
```

O roteiro:

1. Clona o Rendezvous do professor (commit `0fbdb32`) em `tools/pyp2p-rdv`. Precisa de internet só na primeira vez.
2. Sobe esse Rendezvous em `127.0.0.1`.
3. Sobe alice, bob e carol, cada um com um IP próprio: 127.0.0.2, .3 e .4.
4. Roda os cenários 1 a 10 da spec, mais um extra de `kill -STOP` e um de chat.

Leva de 3 a 5 minutos. No fim imprime uma tabela PASS/FAIL. Com `--manter`, os
logs de cada peer ficam numa pasta em `/tmp` (o caminho aparece no fim).

- No começo, o roteiro imprime o sistema (no WSL, o kernel mostra) e a versão
  do Python dos peers. Copie essas linhas para o relatório.
- No WSL2 em modo NAT, o padrão, a faixa 127.0.0.0/8 é a do Linux, e os IPs
  127.0.0.2 a .4 funcionam como num Linux instalado.
- Se o PC estiver no modo de rede espelhado (mirrored) do WSL e o 127.0.0.2
  não funcionar, o roteiro avisa e põe todos os peers em 127.0.0.1. Isso não é
  falha.

Para rodar um cenário só:

```bash
python3 tests/integracao/cenarios.py --cenario 7+8 --manter
```

Os códigos são `1`, `2`, ..., `7+8`, `9`, `10`, `extra` e `chat`.

### Se algum cenário falhar

| Cenário | Onde olhar primeiro |
|---|---|
| 1 (malha) | `peer_connection.py` (`dial`, `_aceitar`, `register`), `peer_table.py`, `p2p_client.py` (`_loop_tique`, `_discar`) |
| 2 a 6 (partida) | `game_host.py`, `game_player.py`, `hangman.py` |
| 7, 8 e extra (quedas) | `keep_alive.py`, `peer_connection.py` (`_ler`, `_conexao_fechou`), `game_host.py` (`on_peer_down`, `on_join`), `game_player.py` (`on_peer_down`, `on_connection_up`) |
| 9 (host cai) | `game_player.py` (`on_peer_down`) |
| 10 (`/quit`) | `p2p_client.py` (`shutdown`), `peer_connection.py` (`bye_and_close`) |
| chat | `game_host.py` (`on_chat`), `game_player.py` (`say`) |

- Os logs de cada peer (`*.log`) têm DEBUG, com o JSON bruto de cada mensagem
  que entra (`←`) e que sai (`→`).
- O `rendezvous.log` é o servidor do professor.
- Antes de mudar código, confirme se o erro é do programa ou do roteiro de
  teste. O roteiro também nunca foi executado antes: foi escrito sem poder
  rodar.

## 4. Teste manual em 3 terminais

Abra quatro terminais na pasta do repositório. No WSL, são abas do Ubuntu no
Windows Terminal.

```bash
bash scripts/rdv_local.sh 8080                                               # terminal 1
python3 src/main.py --rdv-host 127.0.0.1 --name alice --listen-port 8081     # terminal 2
python3 src/main.py --rdv-host 127.0.0.1 --name bob   --listen-port 8082     # terminal 3
python3 src/main.py --rdv-host 127.0.0.1 --name carol --listen-port 8083     # terminal 4
```

Se a porta 8080 estiver ocupada, use outra nos dois lados:
`bash scripts/rdv_local.sh 9080` e `--rdv-port 9080` nos peers.

Sequência a conferir:

1. `/conn` em cada um mostra 2 conexões.
2. Na alice: `/create banana`.
3. No bob e na carol: `/join alice@CIC`.
4. Na alice: `/start`.
5. Palpites com `/guess` e `/word`.
6. `/status` mostra a forca.
7. `/say oi` repassa a fala para os outros jogadores.
8. `/nat` responde. No WSL2, mostra também o aviso do NAT a mais.
9. `/lan` em cada peer lista os outros dois. É multicast dentro do mesmo Linux.
10. `/quit` na alice encerra limpo.

Anote qualquer saída estranha. Duas coisas **não** contam como falha no WSL2
em modo NAT:

- um Minecraft aberto no próprio Windows não ver os peers no "Abrir para LAN";
- outra máquina não conseguir conectar nos peers daqui.

Nos dois casos, o motivo é o NAT a mais do WSL2. A explicação está em
`docs/MODO_HAMACHI.md`, seção "Se o seu Linux é o WSL2". Teste entre máquinas
só com o dono da máquina de acordo, porque exige mudar configuração do Windows.

## 5. (Opcional, SÓ combinando antes com o Pedro) Servidor público e forca-bot

- O professor prometeu um cliente de referência (`pyp2p-forca`) e um bot
  (`forca-bot`) no namespace `FORCA`. Até 05/11/2026 nenhum dos dois estava
  publicado; confira em https://github.com/mfcaetano.
- Combinado com o Pedro, o teste é este:

  ```bash
  python3 src/main.py --namespace FORCA --name grupo_teste --listen-port 8081
  ```

  Depois: `/games`, `/join` no bot e uma partida.
- Atrás de NAT, o bot (IP público) conecta porque **nós** discamos para ele.
  No WSL2 são dois NATs, o do Windows e o do roteador. O `/nat` mostra isso, e
  a conexão continua funcionando, porque somos nós que discamos.
- Registre no relatório o que aconteceu. Esse é o cenário 11 da spec
  (interoperabilidade).

## 6. Devolver as correções ao repositório

O repositório já existe: **não crie outro e não rode `git init`**. Cada
correção vai numa branch própria, com Pull Request. Assim o grupo inteiro vê o
que mudou, e todo mundo precisa saber explicar o código na apresentação.

```bash
git config user.name; git config user.email   # se vier vazio, pergunte ao dono da máquina
gh pr list                                    # alguém já está corrigindo a mesma coisa?
git switch -c correcao/<assunto-curto>
git add <arquivos>
git commit -m "<o que mudou e por quê>"
git push -u origin correcao/<assunto-curto>
gh pr create --fill                           # ou abra o Pull Request pelo site
```

- O texto do PR resume a entrada nova do `docs/CORRECOES.md`.
- Se o teste passou sem nenhuma correção, não precisa de PR: mande só o
  relatório.
- O que fica de fora do Git, de propósito (o `.gitignore` cuida):
  - `tools/`: o clone do Rendezvous do professor e os dados dele;
  - logs (`*.log`, `*.stdout`);
  - zips e `__pycache__`.

## 7. Relatório (formato da sua resposta final)

Entregue para quem pediu o teste. Se abriu PR, cole também na descrição dele.

1. **Ambiente:**
   - Linux instalado ou WSL2, com a saída de `uname -r`;
   - distribuição, de `cat /etc/os-release`;
   - versão do Python;
   - no WSL: modo de rede, NAT (o padrão) ou espelhado, se o dono souber.

   As primeiras linhas do `cenarios.py` já trazem quase tudo isso. É o que vai
   para o relatório do trabalho em "requisitos mínimos" e "onde foi testado".
2. **Checagem e testes sem rede:** OK ou o que falhou.
3. **Tabela dos cenários:** a que o `cenarios.py` imprime, com PASS/FAIL e um
   trecho de log para cada FAIL.
4. **Teste manual:** o que funcionou e o que estranhou.
5. **Correções feitas:** resumo do que entrou em `docs/CORRECOES.md`, com
   arquivo, motivo e link do PR.
6. **Pendências:** o que ficou sem resolver e o que depende do grupo (por
   exemplo, os dados da equipe para o cabeçalho e o teste no servidor público).

## 8. Antes da entrega no Moodle (quando o grupo pedir)

1. Preencha `equipe.json` com o grupo, os nomes e as matrículas.
2. Rode `python3 scripts/preencher_equipe.py`, que escreve o cabeçalho em todos os arquivos.
3. Rode `bash scripts/empacotar_entrega.sh`, que gera `entrega-pyp2p-forca.zip` só com o código.
4. Rode de novo a checagem e os testes, e mande por Pull Request.
5. No WSL, para subir o zip no Moodle pelo navegador do Windows, copie o zip
   para o disco do Windows. Por exemplo:
   `cp entrega-pyp2p-forca.zip /mnt/c/Users/<USUARIO_WINDOWS>/Desktop/`.
