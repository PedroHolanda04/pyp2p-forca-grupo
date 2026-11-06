# Modo Hamachi: jogar entre casas diferentes, mesmo atrás de NAT `[FLAVOUR]`

## O problema

Cada peer precisa **aceitar** conexões dos outros. Em casa, quase todo mundo
está atrás de NAT: o roteador tem o IP público e os computadores têm IP privado
(192.168.x.x). Conexão que *sai* funciona. Conexão que *chega* sem ninguém ter
pedido é descartada pelo roteador.

| Situação | Funciona pelo servidor público? |
|---|---|
| Os dois com IP público ou porta encaminhada | sim |
| Eu atrás de NAT, o outro com IP público | sim, porque eu abro a conexão |
| Os dois atrás de NAT, em casas diferentes | **não** |
| Os dois na mesma casa | em geral não (precisaria de hairpin NAT); o nosso "Abrir para LAN" resolve |

A spec deixa isso de fora de propósito ("não há relay nem múltiplos saltos";
"conexões de entrada só funcionarão se a porta estiver encaminhada"). O nosso
programa avisa no log quando está atrás de NAT; veja o comando `/nat`.

## Como a gente resolvia isso jogando Minecraft

Com o **Hamachi** (ou o **Radmin VPN**). Ele dava a cada um um IP virtual:
25.x.x.x no Hamachi (até novembro de 2012 era 5.x.x.x), 26.x.x.x no Radmin. Com isso, os computadores se
enxergavam como se estivessem na mesma LAN.

- O servidor central do Hamachi ajudava a montar um túnel direto entre cada
  par de membros. A técnica é parecida com UDP hole punching.
- Quando não dava, o tráfego passava pelos servidores deles: a bolinha azul,
  "relay".
- O amigo entrava no servidor pelo IP 25.x.x.x.

## O mesmo truque com o nosso trabalho

A ideia é rodar o **Rendezvous do professor, sem mudar nada**, dentro de uma
rede virtual. Assim o servidor vê os IPs virtuais de todo mundo, e qualquer um
alcança qualquer um.

> Por que não dá com o servidor público? O `pyp2p.mfcaetano.cc` vê o seu IP
> público de verdade, não o IP virtual. Ele divulgaria um endereço que os
> outros não conseguem alcançar. Por isso, no modo Hamachi, o Rendezvous
> também precisa estar dentro da rede virtual.

### Qual rede virtual usar

| Ferramenta | Linux | Observação |
|---|---|---|
| **ZeroTier** | sim | Rede virtual de camada 2 (Ethernet); o multicast do nosso "Abrir para LAN" também passa |
| **Tailscale** | sim | Mais simples de instalar; usa a faixa 100.64.0.0/10 (a do CGNAT); não leva multicast |
| Hamachi | sim (cliente para Linux) | O original; o plano gratuito tem limite de 5 máquinas |
| Radmin VPN | **não** (só Windows) | Fica só na história: o trabalho precisa rodar em Linux |

### Passo a passo (exemplo com ZeroTier)

1. Uma pessoa cria a rede em my.zerotier.com e passa o Network ID para o grupo.
2. Cada um instala e entra na rede:
   ```bash
   curl -s https://install.zerotier.com | sudo bash
   sudo zerotier-cli join <NETWORK_ID>
   ```
   Quem criou a rede autoriza os membros no painel.
3. Cada um vê o seu IP virtual com `ip addr` (interface `zt...`).
4. **Uma** pessoa sobe o Rendezvous:
   ```bash
   bash scripts/rdv_local.sh 8080
   ```
5. Todo mundo copia `config.hamachi.json`, troca `rdv_host` pelo IP virtual de
   quem subiu o Rendezvous e põe o próprio `name`. Depois roda:
   ```bash
   python3 src/main.py --config config.hamachi.json
   ```
6. No log aparece:
   ```
   [NAT] ... | rede overlay: ...
   ```
   ou "Rendezvous na rede local". O `/conn` mostra todo mundo conectado, mesmo
   que cada um esteja atrás do NAT da própria casa.

Com o Tailscale é igual: `sudo tailscale up` e use o IP 100.x.y.z de quem roda
o Rendezvous.

### "Abrir para LAN" pela rede virtual

No ZeroTier, o anúncio multicast passa. Mas o sistema pode mandar o anúncio
pela placa de rede física, e não pela virtual. É o velho problema do mundo
LAN que não aparecia no Hamachi, que se resolvia mudando a ordem dos
adaptadores. Para escolher a placa, informe o IP virtual:

```bash
python3 src/main.py --config config.hamachi.json --lan-interface <SEU_IP_ZEROTIER>
```

## Se o seu Linux é o WSL2 (Windows)

Na mesma máquina, nada muda: o Rendezvous local e os três peers conversam como
num Linux instalado. A diferença aparece quando **outra máquina** precisa abrir
conexão com um peer que está dentro do WSL2.

No modo de rede padrão (NAT), o WSL2 é uma máquina virtual com IP próprio, em
geral 172.x, atrás de um NAT do Windows:

```
peer no WSL2 (172.x) → NAT do Windows → roteador (192.168.x → IP público) → internet
```

- É um NAT na frente do outro, o mesmo desenho do CGNAT.
- A conexão que sai funciona.
- A que chega de outra máquina para no Windows, mesmo com a porta aberta no
  roteador.

O `/nat` avisa quando detecta o WSL.

Há três saídas, da mais simples para a mais trabalhosa. **Todas mexem no
Windows, então só com o dono da máquina de acordo.**

1. **Modo espelhado (mirrored)**, no Windows 11 22H2 ou mais novo.
   - O WSL passa a espelhar as placas de rede do Windows. A documentação da
     Microsoft lista, entre os recursos desse modo, o multicast e as conexões
     vindas da LAN.
   - No arquivo `%UserProfile%\.wslconfig`:
     ```ini
     [wsl2]
     networkingMode=mirrored
     ```
   - Depois, `wsl --shutdown` no PowerShell e abra o Ubuntu de novo.
   - Para liberar a entrada no firewall do Hyper-V, rode o comando abaixo no
     PowerShell como administrador. Ele vem da documentação da Microsoft; a
     porta 8080 é a do Rendezvous e a 8081, a do peer.
     ```powershell
     New-NetFirewallHyperVRule -Name "PyP2PForca" -DisplayName "PyP2P-Forca" -Direction Inbound -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -Protocol TCP -LocalPorts 8080,8081
     ```
   - Em tese, com isso o Linux usa também a placa do Hamachi, do Radmin, do
     ZeroTier ou do Tailscale instalados no Windows. Não testamos.
2. **Rede overlay instalada dentro do WSL**, e não no Windows.
   - O IP virtual passa a ser do próprio Linux, e o túnel atravessa os dois
     NATs, como o Hamachi fazia.
   - Os passos são os da seção anterior, no terminal do Ubuntu. Não testamos.
   - Se o serviço não subir, confira se o systemd está ligado: `/etc/wsl.conf`
     com `[boot]` e `systemd=true`, depois `wsl --shutdown`.
3. **Encaminhar a porta no próprio Windows** (`netsh interface portproxy`),
   como se o Windows fosse mais um roteador.
   - Funciona, mas o IP do WSL muda a cada reinício.
   - O comando está na página "Accessing network applications with WSL", da
     Microsoft.

**"Abrir para LAN" no WSL2.**

- No modo NAT, os peers do mesmo WSL se acham pelo multicast.
- O anúncio provavelmente não chega a um Minecraft aberto no Windows ou em
  outra máquina, porque o multicast não atravessa esse NAT.
- No modo espelhado, a Microsoft diz que o multicast funciona.
- Nada disso foi testado ainda.

## O que faltaria para virar um Hamachi de verdade (para o relatório)

- **Atravessar NAT sem servidor no meio (hole punching).** Precisaria saber a
  porta que o NAT abriu para cada peer. O servidor do professor devolvia isso
  no campo `observed_port`, que foi removido no commit `f67cf80` do
  repositório pyp2p-rdv, em 14/11/2025. A spec atual não tem esse campo.
  Também falha em NAT simétrico, comum em rede móvel.
  Referências: RFC 5128; Ford, Srisuresh e Kegel, "Peer-to-Peer Communication
  Across Network Address Translators" (USENIX 2005); o post "How NAT traversal
  works", da Tailscale.
- **Relay (a bolinha azul).** Um peer com IP público repassaria mensagens
  entre dois peers atrás de NAT. A spec deixa de fora ("não há relay"); por
  isso o `ttl` é sempre 1.
- **Autenticação.** Hoje o `peer_id` do HELLO não é conferido por ninguém,
  igual ao servidor de Minecraft em modo offline (`online-mode=false`), em que
  o UUID do jogador sai do próprio nick. O Hamachi autenticava cada cliente no
  servidor dele.
- **Criptografia.** As mensagens trafegam em texto puro; o Hamachi cifrava os
  túneis.
