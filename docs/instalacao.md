# Instalação

Só o passo 1 é obrigatório. Os outros ligam uma parte cada, e dá para parar quando estiver bom.

| Passo | Liga | Precisa de |
| --- | --- | --- |
| [1. Painel](#1-painel) | Visão geral, Sessões, Histórico | Linux e Python 3.10+ |
| [2. Serviço](#2-serviço) | Abrir junto com o login | systemd |
| [3. Claude Code](#3-claude-code) | Aprovações, Testes, limite do plano | Claude Code |
| [4. Codex e Gemini](#4-codex-e-gemini) | Testes | Codex ou `agy` |
| [5. Terminal](#5-terminal) | Aba Terminal | tmux, Docker e devtator |
| [6. Navegador](#6-navegador) | Aba Navegador | Google Chrome |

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

Para receber avisos no desktop, tenha o `notify-send` instalado (pacote `libnotify-bin` no Ubuntu e no Debian).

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

Precisa do Google Chrome em `/usr/bin/google-chrome`. Não há o que configurar.

## Atalho na área de trabalho

Crie `~/.local/share/applications/wallcode.desktop`:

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

Para ver o que o painel enxerga, sem abrir a página:

```bash
.venv/bin/python painel.py --once
```

A saída inclui o texto dos seus pedidos. Leia antes de colar numa issue.
