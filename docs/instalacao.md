# Instalação

## Rápido, em qualquer sistema

```bash
git clone https://github.com/huguerra1/wallcode.git ~/tools/wallcode
cd ~/tools/wallcode
./instalar
```

O mesmo comando serve para Linux e Windows (no Windows, dentro do WSL 2). Ele descobre onde está e faz os passos 1 e 2 e o ícone:

| | Linux | Windows com WSL 2 |
| --- | --- | --- |
| Serviço | systemd do seu usuário | systemd do seu usuário, dentro do WSL |
| Ícone | Menu de aplicativos | Área de Trabalho e menu Iniciar do Windows |
| Janela | Navegador do Linux | Chrome ou Edge do Windows |
| Avisos | `notify-send` | A própria página |

- Funciona em qualquer pasta sem espaço nem acento no caminho. Mudou de lugar? Rode de novo.
- Se o serviço que já existia for diferente, ele guarda uma cópia em `wallcode.service.anterior`. No Linux, um ícone que já existe fica
  como está.
- No fim, diz o que falta para as partes opcionais. Ele não mexe na configuração dos seus agentes: isso são os passos 3 e 4.

## Passo a passo

Só o passo 1 é obrigatório. Os outros ligam uma parte cada, e dá para parar quando estiver bom.

| Passo | Liga | Precisa de |
| --- | --- | --- |
| [1. Painel](#1-painel) | Visão geral, Sessões, Histórico | Linux ou WSL 2, e Python 3.10+ |
| [2. Serviço](#2-serviço) | Abrir junto com o login | systemd |
| [3. Claude Code](#3-claude-code) | Aprovações, Testes, limite do plano | Claude Code |
| [4. Codex e Gemini](#4-codex-e-gemini) | Testes | Codex ou `agy` |
| [5. Terminal](#5-terminal) | Aba Terminal | tmux, Docker e devtator |
| [6. Navegador](#6-navegador) | Aba Navegador | Google Chrome |
| [7. Windows](#7-windows) | Ícone e janela no Windows | WSL 2 com systemd, e Chrome ou Edge no Windows |
| [8. Freio](#8-freio) | Comando perigoso espera você | Claude Code |
| [9. Revisão e desperdício](#9-revisão-e-desperdício) | Aba Revisão, cartão de desperdício | Node 22.15+ |
| [10. GitHub](#10-github) | Pull requests na Visão geral | `gh` logado |

## 1. Painel

```bash
git clone https://github.com/huguerra1/wallcode.git ~/tools/wallcode
cd ~/tools/wallcode
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python painel.py
```

No Ubuntu e no Debian, o `venv` vem num pacote separado: `sudo apt install python3-venv`.

Abra http://127.0.0.1:8787. Os exemplos abaixo usam `~/tools/wallcode`; se clonou em outra pasta, troque o caminho.

Para receber avisos no desktop, tenha o `notify-send` instalado (pacote `libnotify-bin` no Ubuntu e no Debian). No Windows, não
precisa: quem avisa é a página.

## 2. Serviço

```bash
mkdir -p ~/.config/systemd/user
cp wallcode.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now wallcode
```

Depois de mudar um arquivo Python, rode `systemctl --user restart wallcode`. Os terminais abertos continuam vivos.

## 3. Claude Code

Some isto ao seu `~/.claude/settings.json` e abra uma sessão nova. Se já houver `hooks`, junte as listas em vez de substituir.

```json
{
  "statusLine": { "type": "command", "command": "python3 ~/tools/wallcode/statusline.py" },
  "hooks": {
    "PermissionRequest": [
      {
        "matcher": "ExitPlanMode|AskUserQuestion",
        "hooks": [
          {
            "type": "command",
            "command": "~/tools/wallcode/.venv/bin/python -I ~/tools/wallcode/plan_hook.py",
            "timeout": 86400
          }
        ]
      }
    ],
    "Stop": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "~/tools/wallcode/.venv/bin/python -I ~/tools/wallcode/doc_hook.py",
            "asyncRewake": true,
            "timeout": 86400
          }
        ]
      }
    ]
  }
}
```

| Trecho | Liga |
| --- | --- |
| `statusLine` | Limite do plano na Visão geral |
| `PermissionRequest` | Aprovação de plano e passos de teste |
| `Stop` | Aprovação de documentos `.md` |

O `timeout` é o tempo máximo de espera, em segundos. Aqui, um dia.

## 4. Codex e Gemini

Troque `/home/voce` pelo seu caminho.

**Codex**, em `~/.codex/config.toml`:

```toml
[mcp_servers.painel]
command = "/home/voce/tools/wallcode/.venv/bin/python"
args = ["-I", "/home/voce/tools/wallcode/painel_mcp.py"]
env = { PAINEL_AGENTE = "Codex" }
tool_timeout_sec = 3600
default_tools_approval_mode = "approve"
```

O `tool_timeout_sec` importa: o padrão é de 60 segundos, e gente demora mais que isso para testar.

**Gemini** (`agy`), em `~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "painel": {
      "command": "/home/voce/tools/wallcode/.venv/bin/python",
      "args": ["-I", "/home/voce/tools/wallcode/painel_mcp.py"],
      "env": { "PAINEL_AGENTE": "Gemini" }
    }
  }
}
```

### O formato do passo

**Codex e Gemini** chamam a ferramenta `painel_passo`, que já se explica para o agente. Basta pedir: "me guie no teste pelo
`painel_passo`, um passo por vez".

**Claude Code** usa a pergunta normal dele (`AskUserQuestion`), desde que:

- seja uma pergunta só;
- o `header` seja `Passo N/M`, como `Passo 2/5`;
- as opções sejam exatamente `OK`, `Pular` e `Deu errado`.

Fora desse formato, a pergunta fica no terminal. Para ele acertar sempre, ponha isto no seu `CLAUDE.md`:

```markdown
Ao me guiar num teste manual, mande um passo por vez com AskUserQuestion:
uma pergunta só, `header` "Passo N/M" e as opções OK, Pular e Deu errado.
Texto da pergunta, uma informação por linha:
Passo N de M · <o que o passo verifica>
Onde: <URL ou tela>
Faça: <uma ação>
Dado: <registro de exemplo>
Esperado: <o que deve aparecer>
Em "Deu errado", abra os prints, explique a causa e repita o passo depois de corrigir.
```

As respostas voltam como `OK`, `Pular` ou `Deu errado: <o que apareceu>`.

## 5. Terminal

Precisa do `tmux` e do [devtator](https://github.com/mateusgomst/devtator) com o patch deste repositório, que acrescenta a opção de
abrir direto numa pasta. O Docker entra só para compilar.

```bash
git clone https://github.com/mateusgomst/devtator.git ~/tools/devtator
cd ~/tools/devtator
git checkout 91ac2f9
git apply ~/tools/wallcode/extras/devtator-wallcode.patch
docker run --rm --init -u "$(id -u):$(id -g)" -e CARGO_HOME=/src/target/cargo -e HOME=/tmp -v "$PWD:/src" -w /src \
  rust:1-bookworm sh -c 'cargo test --locked && cargo build --release --locked'
mkdir -p ~/.local/bin
install -m 755 target/release/devtator ~/.local/bin/devtator
ln -s ~/tools/wallcode/dev ~/.local/bin/dev
```

- O `--init` é necessário: sem ele, um dos testes falha dentro do Docker.
- Não use o `install.sh` do devtator. Ele instala a versão sem o patch.
- A busca de projetos olha `/var/www`, `~/dev` e `~/tools`. Para mudar, edite `ROOTS` em `terminal.py`. Digitar o caminho completo
  funciona com qualquer pasta.

## 6. Navegador

Precisa do Google Chrome em `/usr/bin/google-chrome`. Não há o que configurar. No Windows, é o Chrome para Linux, instalado dentro do
WSL.

## 7. Windows

O painel e os agentes ficam no WSL 2, e a janela é do Chrome do Windows. Faça os passos 1 e 2 dentro do WSL e rode, também lá:

```bash
~/tools/wallcode/windows/instalar
```

Ele cria o ícone na Área de Trabalho e no menu Iniciar. **Abra sempre por ele.** Digitar o endereço no navegador mostra as sessões, mas
só o ícone libera os terminais e o Navegador. O motivo está em [Segurança](seguranca.md#no-windows).

- Na primeira vez, clique em **Ligar avisos** na Visão geral.
- Sem o Chrome, ele abre o Edge.
- Se o `systemctl` não funcionar no WSL, ponha `systemd=true` embaixo de `[boot]` em `/etc/wsl.conf` e rode `wsl --shutdown` no Windows.
- Mudou o Wallcode de pasta? Rode o instalador de novo.

### Memória do WSL

No Gerenciador de Tarefas, o WSL aparece como `vmmem` ou `VmmemWSL`. Boa parte costuma ser cache de arquivos, e ele só o devolve ao
Windows depois de alguns minutos quase sem usar CPU.

| O que fazer | O que muda |
| --- | --- |
| Abrir pelo ícone, em vez do Chrome do Ubuntu | A janela sai da memória do WSL e deixa de impedir a devolução do cache |
| Encerrar os terminais e fechar a janela | O WSL desliga em cerca de 5 minutos, e a memória volta inteira |
| Pôr `memory=4GB` embaixo de `[wsl2]` em `%UserProfile%\.wslconfig` | O WSL não passa disso. O padrão é metade da memória do computador |

- O WSL desliga com tudo o que estiver dentro dele, como um banco de dados. Para mantê-lo ligado, deixe um terminal aberto no Wallcode.
- O Docker Desktop aberto também mantém o WSL ligado.
- O `.wslconfig` só vale depois de `wsl --shutdown`, que encerra os terminais abertos.

## 8. Freio

```bash
~/tools/wallcode/extras/freio
```

Acrescenta um hook `PreToolUse` ao `settings.json` do Claude Code e, no WSL, também ao do Windows. Os hooks que já existem ficam como estão, e a
versão de antes da última mudança fica em `settings.json.antes-do-freio`. Para desligar, `extras/freio --tirar`. A lista do que ele segura está em
[abas.md](abas.md#aprovações).

No Windows, cada comando `git`, `rm`, `docker` e parecidos espera cerca de 0,1 segundo a mais, que é o tempo de chamar o WSL.

## 9. Revisão e desperdício

O [Hunk](https://hunk.dev) e o [CodeBurn](https://codeburn.app) são opcionais e ficam numa pasta só deles. As versões são fixas:

```bash
mkdir -p ~/.local/share/wallcode/programas && cd ~/.local/share/wallcode/programas
npm init -y && npm install --save-exact --ignore-scripts hunkdiff@0.26.0 codeburn@0.9.29
chmod +x node_modules/hunkdiff-linux-x64/bin/hunk
```

São cerca de 370 MB. Para tirar, apague a pasta: a aba avisa que falta o Hunk, e o cartão some.

## 10. GitHub

Instale o [`gh`](https://cli.github.com) e rode `gh auth login`. No WSL, serve também o instalado no Windows. O painel só lê: uma consulta por
minuto, sempre a mesma.

## Atalho na área de trabalho

No Linux, o `instalar` cria. Para fazer à mão, crie `~/.local/share/applications/wallcode.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=Wallcode
Comment=Seus agentes de código numa parede só
Exec=google-chrome --app=http://127.0.0.1:8787
Icon=utilities-system-monitor
Terminal=false
Categories=Development;
```

## Deu ruim?

| Sintoma | O que conferir |
| --- | --- |
| `ensurepip is not available` ao criar o venv | `sudo apt install python3-venv`, apague a pasta `.venv` e crie de novo |
| A página não abre | `systemctl --user status wallcode` e se a porta 8787 está livre |
| O plano aparece só no terminal | Uma página do Wallcode precisa estar aberta. Depois de mudar o hook, abra outra sessão do Claude |
| O passo de teste fica no terminal | O `header` e as três opções precisam ter o formato exato |
| Limite do Claude vazio | Ele só chega depois da primeira resposta da sessão, em planos Pro e Max |
| O terminal não abre | `~/.local/bin/devtator` existe e foi compilado com o patch? |
| "Só leitura" no cartão | A sessão foi aberta fora do Wallcode. Feche lá e use **Retomar no painel** |
| Mudei o Python e nada mudou | `systemctl --user restart wallcode` |
| No Windows, "Esta janela não abre os terminais" | Abra pelo ícone. Se foi por ele, veja se o Chrome aceita cookies de `127.0.0.1` |
| O ícone do Windows não abre nada | Rode `~/tools/wallcode/windows/instalar` de novo: ele confere cada parte e diz o que falta |
| Os avisos não aparecem no Windows | A janela precisa estar aberta ou minimizada. Veja a permissão do site no Chrome e o **Não incomodar** do Windows |
| O `vmmem` ocupa muita memória | [Memória do WSL](#memória-do-wsl) |

Para ver o que o painel enxerga, sem abrir a página:

```bash
.venv/bin/python painel.py --once
```

A saída inclui o texto dos seus pedidos. Leia antes de colar numa issue.
