# PyP2P-Forca: Jogo da Forca P2P

Trabalho de Redes de Computadores, UnB, 2026/2, Prof. Marcos F. Caetano.
Especificação: `src/docs/RC202602 - PyP2P-Forca - Especificacao Trabalho.md`
em [github.com/mfcaetano/pyp2p-rdv](https://github.com/mfcaetano/pyp2p-rdv).

<!-- >>> EQUIPE (preenchido por scripts/preencher_equipe.py a partir de equipe.json) -->
**Grupo:** `<NUMERO_DO_GRUPO>`

- `<NOME_COMPLETO_1>` (matrícula `<MATRICULA_1>`)
- `<NOME_COMPLETO_2>` (matrícula `<MATRICULA_2>`)
- `<NOME_COMPLETO_3>` (matrícula `<MATRICULA_3>`)
<!-- <<< EQUIPE -->

## O que é

Um cliente P2P de jogo da forca:

1. O peer se registra num servidor **Rendezvous** e descobre os outros peers do mesmo namespace.
2. Mantém uma **conexão TCP com cada um** (a malha), vigiada por PING/PONG.
3. Qualquer peer pode **criar uma partida** e virar o host. Os outros entram e jogam por turnos.
4. O host guarda o estado oficial e manda para todos.
5. Não existe servidor de jogo: o Rendezvous só apresenta os peers.

O tema do grupo é o que a gente fazia para jogar Minecraft com os amigos pelo
**Hamachi**. Este trabalho implementa a parte "ponto de encontro" do Hamachi; a
outra parte, atravessar NAT, a spec deixa de fora de propósito. O programa
mostra essa diferença com o diagnóstico de NAT, o "Abrir para LAN" e o modo
Hamachi. Veja [docs/GUIA_DO_CODIGO.md](docs/GUIA_DO_CODIGO.md).

## Requisitos mínimos (Linux)

- **Sistema:** Linux. No Windows, use o **WSL2** (por exemplo, com Ubuntu):
  - os comandos rodam no terminal do Linux;
  - o projeto fica no disco do Linux (`~`), não em `/mnt/c`.
- **Python 3.10 ou mais novo.** No Ubuntu 22.04 já vem o 3.10. Para conferir: `python3 --version`.
- **Bibliotecas:** nenhuma. Só a biblioteca padrão do Python, sem `pip install`.
- **Compilação:** não tem. Python é interpretado; basta rodar o `main.py`.
- **git:** só se for subir um Rendezvous local (o script clona o código do professor).

## Como executar

Na raiz do projeto:

```bash
# Peer no servidor público do professor (pyp2p.mfcaetano.cc:8080)
python3 src/main.py --name SEU_NOME --namespace CIC --listen-port 8081
```

Três peers na mesma máquina, com um Rendezvous local. É o jeito mais fácil de
testar sozinho, sem esbarrar em NAT:

```bash
# terminal 1: o Rendezvous do professor, sem modificação
bash scripts/rdv_local.sh 8080

# terminais 2, 3 e 4
python3 src/main.py --rdv-host 127.0.0.1 --name alice --listen-port 8081
python3 src/main.py --rdv-host 127.0.0.1 --name bob   --listen-port 8082
python3 src/main.py --rdv-host 127.0.0.1 --name carol --listen-port 8083
```

Uma partida, digitando nos terminais:

| Peer | Comando | Para que |
|---|---|---|
| alice | `/create banana` | cria a partida; alice vira o host (o host não joga) |
| bob | `/games` | lista as partidas abertas nos vizinhos |
| bob | `/join alice@CIC` | entra na partida da alice |
| carol | `/join alice@CIC` | entra na partida da alice |
| alice | `/start` | começa a partida |
| bob | `/guess a` | palpite de letra (um por turno) |
| carol | `/word banana` | palpite da palavra inteira |
| qualquer um | `/status` | estado da partida e a forca |

Para sair do jeito certo, use `/quit` (ou Ctrl+C): o peer encerra a partida,
manda BYE para todos e faz UNREGISTER.

Para guardar o log completo (DEBUG, com o JSON de cada mensagem), use
`--log-file alice.log`.

Para jogar entre computadores diferentes, veja
[docs/MODO_HAMACHI.md](docs/MODO_HAMACHI.md). No WSL2 há um passo a mais,
explicado lá.

## Comandos

| Categoria | Comandos |
|---|---|
| Requisitos da spec | `/peers [* \| #namespace]`, `/conn`, `/rtt`, `/reconnect`, `/games`, `/create <palavra> [max]`, `/create --random [max]`, `/start`, `/cancel`, `/join <host_peer_id>`, `/leave`, `/guess <letra>`, `/word <palavra>`, `/status`, `/log <nível>`, `/help`, `/quit` |
| Bônus | `/say <texto>`: chat na partida, que o host repassa |
| Flavour Minecraft/Hamachi | `/nat`: diagnóstico de NAT; `/lan`: o que o "Abrir para LAN" viu |

## Configuração (`config.json`)

Toda chave pode ser trocada pela linha de comando: `--nome-da-chave valor`,
por exemplo `--listen-port 8082`.

| Chave | Padrão | Categoria | Para que serve |
|---|---|---|---|
| `rdv_host`, `rdv_port` | `pyp2p.mfcaetano.cc`, `8080` | spec | servidor Rendezvous |
| `namespace`, `name` | `CIC`, `alice` | spec | identidade: `name@namespace` |
| `listen_port` | `8081` | spec | porta TCP onde o peer aceita conexões |
| `register_ttl` | `7200` | spec | validade do registro; o refresh acontece na metade |
| `discover_interval` | `20` | spec | intervalo do DISCOVER |
| `ping_interval`, `ping_miss_limit` | `30`, `3` | spec | keep-alive; 3 PINGs sem PONG levam a STALE |
| `max_reconnect_attempts`, `base_backoff`, `max_backoff` | `5`, `2`, `60` | spec | reconexão com backoff exponencial |
| `lives`, `max_players`, `turn_timeout` | `6`, `4`, `30` | spec | regras da partida |
| `words_file` | `words.txt` | spec | palavras do `/create --random` |
| `log_file` | `null` | spec | arquivo de log (sempre em DEBUG) |
| `log_level` | `INFO` | extra | nível do log na tela |
| `connect_timeout` | `5` | robustez | tempo máximo para abrir uma conexão TCP |
| `dial_stagger` | `1.5` | robustez | o peer de id maior espera antes de discar um de id menor (menos conexões duplicadas) |
| `rdv_max_per_minute` | `40` | robustez | limitador local, abaixo dos 50/min do servidor |
| `bind_ip` | `null` | flavour/teste | IP local fixo para escutar e para sair |
| `lan_discovery`, `lan_group`, `lan_port`, `lan_interval`, `lan_interface` | `true`, `224.0.2.60`, `4445`, `1.5`, `null` | flavour | "Abrir para LAN" (desliga com `--no-lan`) |
| `color` | `true` | flavour | cores no terminal (desliga com `--no-color`) |
| `finished_linger` | `60` | teste | segundos em FINISHED antes de voltar a IDLE |

## Estrutura

```
src/                 o programa (um módulo por responsabilidade; veja o GUIA)
tests/unit/          testes sem rede (regras, protocolo, cenários em memória)
tests/integracao/    cenários da spec com rede de verdade (Linux)
scripts/             checagem do Python 3.10, Rendezvous local, empacotamento da entrega
docs/                GUIA_DO_CODIGO, DECISOES, MODO_HAMACHI, CORRECOES
words.txt            palavras do /create --random
config.json          configuração padrão
config.hamachi.json  exemplo para o modo Hamachi
```

## Testes

```bash
python3 scripts/checar_py310.py                       # compatibilidade com Python 3.10
python3 -m unittest discover -s tests/unit            # testes sem rede
python3 tests/integracao/cenarios.py                  # cenários 1 a 10 da spec, com rede (Linux)
```

## Documentação

- [docs/GUIA_DO_CODIGO.md](docs/GUIA_DO_CODIGO.md): mapa do código, o caminho de cada mensagem e as perguntas prováveis do professor
- [docs/DECISOES.md](docs/DECISOES.md): como interpretamos os pontos ambíguos da spec
- [docs/MODO_HAMACHI.md](docs/MODO_HAMACHI.md): NAT, Hamachi e como jogar entre casas diferentes
- [docs/CORRECOES.md](docs/CORRECOES.md): correções feitas depois dos testes no Linux

## Entrega no Moodle

1. Preencha `equipe.json` (grupo, nomes e matrículas).
2. Rode `python3 scripts/preencher_equipe.py`. Ele escreve o cabeçalho em todos os arquivos.
3. Rode `bash scripts/empacotar_entrega.sh`. Ele gera `entrega-pyp2p-forca.zip` só com o código.
4. O relatório vai em PDF, separado.
