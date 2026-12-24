# Regras do projeto Wallcode

Instruções para agentes de código (Claude Code e Codex CLI). `CLAUDE.md` aponta para este arquivo.

## O projeto

Painel local (http://127.0.0.1:8787) que mostra as sessões do Codex, Claude Code, Gemini (`agy`) e
Kiro rodando na máquina, com status, delegações, limites dos planos e histórico. Visão geral no
`README.md`.

## Comandos

- `.venv/bin/python painel.py` — sobe o painel
- `.venv/bin/python painel.py --once` — estado em JSON
- `.venv/bin/python -m unittest test_painel test_dashboard test_websocket test_plan test_steps test_terminal test_navegador test_fundos test_doc test_wsl test_freio test_github test_revisao test_desperdicio test_instalar` — testes (sem `-I`)
- `node test_client.cjs` — testes da página
- `systemctl --user restart wallcode` — recarrega o serviço depois de mudar o código

Antes de dar uma tarefa como pronta: os testes Python e o `test_client.cjs` precisam passar.

## Arquitetura

- `painel.py` — coleta a cada 5 s (`collect`) e uso/cotas/PRs a cada 60 s numa thread à parte (`measure`); uma função
  `<agente>_agents` por agente devolve uma linha por sessão. Servidor HTTP + WebSocket no fim do arquivo.
- `dashboard.py` — regras puras de status, tempo da tarefa e histórico (`History`).
- `terminal.py` — aba Terminal: abre o devtator num tmux próprio (`-L painel`), lista, encerra e liga a página a ele.
  A conexão `/terminal` e as mensagens `terminal_*` ficam em `painel.py` e passam por `trusted()`.
- `navegador.py` — Navegador: um Chrome sem janela ligado por pipe, com uma aba por terminal e a Geral. A página usa `/navegador`
  (`trusted()`), e o agente, `/agente-navegador` (`same_user()`). A thread que lê o Chrome nunca espera resposta: usa `post`, não `call`.
- `fundos.py` — papel de parede (aba Personalização): galeria em disco, servida em `/fundos/<id>` e alterada por `/fundo` (`trusted()`).
  Só a página de cima desenha o fundo; as divisões ficam transparentes. Não use `backdrop-filter`: com fundo animado, ele custa o tempo todo.
  Com a opção Vidro (`.glass`), o `.shell` não cobre o fundo: texto novo fora de cartão precisa de placa própria (`var(--card)`).
  No Windows, `showFrost` liga também o `.frost`: ali `--card` é um fundo inteiro, com imagem, e só serve em `background`, nunca em `color-mix`.
- `wsl.py` e `windows/` — o que só existe no Windows, com o painel no WSL e a janela no Chrome do Windows. A conexão do Windows chega
  como root, então `trusted()` aceita também o cookie com a chave, que só o ícone consegue (`/entrada` → `/entrar`). As sessões, o
  histórico e a memória do Claude do Windows vêm da pasta de usuário de lá (`wsl.home()`), marcados com `windows`: o `pid` deles não é do
  Linux, então nunca passa por `terminal.owners`. `windows/abrir` é o
  que o ícone executa e o que segura o WSL ligado; `windows/instalar` cria o ícone. No Linux (`wsl.ON` falso), nada disso vale.
- `instalar` — configura a máquina: ambiente Python, serviço com a pasta de verdade e ícone. É o mesmo comando no Linux e no Windows,
  e faz a mesma pergunta que `wsl.ON`. O código é um só para os dois: o que muda de um para o outro fica atrás de `wsl.ON`, nunca em
  arquivo trocado ou branch separada.
- `github.py` — os seus PRs abertos, por uma consulta fixa do `gh` a cada minuto. Nunca ponha `mutation` nela.
- `revisao.py` — aba Revisão: um `hunk diff --web` por projeto, em porta própria. O endereço dele leva uma chave: só vai para quem passa por
  `trusted()`, e nunca para o estado. O texto que volta ao agente passa por `session_terminal`, que recusa sessão com pergunta aberta.
- `desperdicio.py` — CodeBurn a cada 6 h, numa thread à parte. Nunca com `--apply`.
- `freio.py` e `freio_hook.py` — hook `PreToolUse`: comando perigoso espera em Aprovações (`/comando`), e só página com `trusted()` libera.
  O `freio.py` são regras puras, sem rede: regra nova ganha um caso que segura e um que passa. Sem resposta, o hook devolve `ask`.
- Codex e Gemini do Windows (`windows_codex`, `windows_gemini`): sem `pid`, porque do WSL não se sabe qual processo é de qual sessão. O estado vem do
  registro deles. O banco do Gemini é lido de uma cópia.
- Aviso novo passa por `announce()`: `notify-send` no Linux, `Notification` da página no Windows.
- Divisões: cada uma é o próprio `index.html` num iframe (`/?divisao=1#testes`). A página de cima guarda o arranjo (`layout`) e fala
  com as outras por `window.painel`. Não mova um iframe de lugar no DOM: isso o recarrega.
- `index.html` — a página inteira, sem build. A única biblioteca é o xterm.js, em `static/`.
- `statusline.py` — roda dentro do Claude Code e grava `claude-usage.json`.
- `plan_hook.py` — hook `PermissionRequest` do Claude Code: manda o plano para `/plano` e o passo de teste
  guiado (`AskUserQuestion` com `header` "Passo N/M") para `/passo`, e devolve a resposta da página.
  Qualquer falha deixa a pergunta no terminal.
- `doc_hook.py` — hook `Stop` (com `asyncRewake`): manda a `/documento` os `.md` de entrega que a sessão gravou e, no "Pedir ajuste",
  acorda o Claude com o comentário. O "Aprovar e seguir" não passa por ele: o Claude Code marca mensagem de hook como "não é do
  usuário". Ele é digitado no terminal da sessão por `decide_doc`, só com a página do painel (`trusted()`).
- `painel_mcp.py` — servidor MCP (stdio) do Codex e do agy, com a ferramenta `painel_passo`: o mesmo
  `/passo`, para quem não tem hook que responda pergunta. Com `PAINEL_TERMINAL`, que `terminal.py` põe na linha de comando do
  Claude e do Codex abertos pelo painel, oferece só as ferramentas `navegador_*`.

## Regras

1. **Só leitura.** O painel nunca altera sessão, log ou configuração dos agentes. Consulta de cota
   não pode chamar modelo nem gastar crédito. As exceções são a aprovação de plano, a resposta de
   passo de teste guiado e o comando no freio (`plan_hook.py`, `painel_mcp.py` e `freio_hook.py`), que só agem quando você clica na página, e os
   comentários da aba Revisão, que o seu clique escreve no terminal da sessão. O `gh` e o ai-memory são só consultados: nada de criar, fechar,
   juntar ou pegar recado (`message pop`).
   Fora os dados dele (histórico e cotas), o painel só grava os prints que você manda no "Deu errado" ou cola no terminal pelo
   Windows, em `~/.cache/wallcode/prints/`, e apaga os de mais de 24 h,
   os papéis de parede que você envia, em `~/.local/share/wallcode/fundos/`, e a chave do ícone do Windows, em
   `~/.local/share/wallcode/chave`. O documento aprovado com "Aprovar e seguir" escreve no
   terminal da sessão. A aba Terminal também é exceção: abre, digita, cola e
   encerra sessão, sempre por clique ou tecla sua. O comando sai da lista `AGENTS`, nunca da página.
   Com "Em cópia separada", ela cria um worktree e uma branch, e nunca os apaga.
   O Navegador é a única parte em que o agente age sem clique seu, e só em site desta máquina ou liberado por você: toda ação dele
   passa por `Tab.guard()`.
2. **O serviço do systemd não tem `~/.local/bin` nem o nvm no PATH.** Binário de agente entra por
   caminho absoluto (veja `AGY`, `KIRO_CLI`).
3. **Falha não derruba o painel.** CLI fora do ar ou log quebrado vira "sem medição"; cota guarda a
   última leitura boa.
4. **Sem dependência nova.** Só biblioteca padrão e `websockets`. A aba Terminal usa também tmux, o fork do devtator
   (`~/tools/devtator`) e o xterm.js copiado em `static/`, com versão fixa. O Navegador usa o Google Chrome instalado. O `gh`, o Hunk e o
   CodeBurn são opcionais, com versão fixa em `~/.local/share/wallcode/programas`: sem eles, a parte deles some ou avisa, e o resto funciona.
5. Toda regra nova de coleta ganha teste em `test_painel.py` ou `test_dashboard.py`, com arquivos
   falsos em pasta temporária, nunca os logs reais.
6. Código e comentários em português, nomes de variáveis/funções em inglês.
7. Commits pequenos, mensagem em português no imperativo (ex.: "Adiciona cota do Codex").
