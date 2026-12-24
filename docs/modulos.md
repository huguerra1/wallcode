# Os módulos

Python com biblioteca padrão e `websockets`, mais uma página em HTML, CSS e JavaScript puros. Para ver como as peças conversam, leia
[arquitetura.md](arquitetura.md).

## Mapa rápido

| Quero mexer em… | Arquivo |
| --- | --- |
| Como um agente é encontrado e lido | `painel.py` |
| O que conta como trabalhando ou parado | `dashboard.py` |
| Qualquer coisa que aparece na tela | `index.html` |
| Abrir, listar ou encerrar terminal | `terminal.py` |
| O navegador e o que o agente pode fazer nele | `navegador.py` |
| Pull requests | `github.py` |
| Aba Revisão | `revisao.py` |
| Cartão de desperdício | `desperdicio.py` |
| O que o freio segura | `freio.py` |
| Planos e testes do Claude Code | `plan_hook.py` |
| Documentos `.md` para aprovar | `doc_hook.py` |
| Testes do Codex e do Gemini | `painel_mcp.py` |
| Papéis de parede | `fundos.py` |
| Limite do plano do Claude | `statusline.py` |
| O que só existe no Windows | `wsl.py` e `windows/` |

## Servidor

### `painel.py`
O coração, e também o fígado. Coleta os dados, serve a página e recebe as conexões.

- `collect()` roda a cada 5 segundos e junta os agentes. Cada um tem a sua função: `codex_agents`, `claude_agents`, `kiro_agents` e
  `agy_agents`.
- `usage()` roda a cada minuto e calcula consumo e limites.
- `http_response()` decide o que cada endereço entrega e quem pode conectar.
- `websocket()` leva cada conexão à função dela.
- `decide()` recebe a sua resposta para planos, documentos e passos.

**Para acrescentar um agente:** escreva uma função `<agente>_agents(procs, now)` que devolva uma linha por sessão, chame-a em
`collect()` e crie um teste em `test_painel.py`.

### `dashboard.py`
Regras puras, sem ler processo nem abrir conexão. `decorate()` calcula status, tempo e motivo. A classe `History` guarda as tarefas
terminadas em `history.json`.

### `terminal.py`
Abre o devtator dentro de um tmux separado (`-L painel`), lista as sessões, renomeia, encerra e liga cada uma à página. Os comandos
que podem ser abertos saem da lista `AGENTS`. A página manda só o identificador.

### `navegador.py`
Controla o Chrome sem janela por pipe, sem abrir porta.

- `Chrome` cuida do processo, e `Tab` é o navegador de um terminal.
- `Tab.guard()` decide se o agente pode agir no site aberto. Toda ação dele passa por aqui.
- A thread que lê o Chrome nunca espera resposta: usa `post`, não `call`. Trocar isso trava o navegador.

### `fundos.py`
Salva, lista, entrega e apaga papéis de parede. Confere o tipo pelos bytes do arquivo, porque extensão qualquer um escreve.

### `wsl.py`
Sabe se o painel está dentro do WSL e guarda a chave que libera o Chrome do Windows. Também lista as fontes do Windows e acha a pasta do
seu usuário e os processos do Claude, do Codex e do Gemini de lá, para o painel mostrar as sessões, o histórico e a memória. No Linux, fica quieto. O porquê da chave está em [seguranca.md](seguranca.md#no-windows).

### `github.py`
Uma consulta por minuto pelo `gh`, com o texto fixo no código. `news()` diz quais testes acabaram desde a última olhada, para o aviso.

### `revisao.py`
Abre um Hunk por projeto, lê os comentários e monta a mensagem do agente. A pasta já chega conferida por `review_folder()`, do `painel.py`.

### `desperdicio.py`
Roda o CodeBurn a cada 6 horas numa thread à parte e traduz os avisos dele. Aviso novo aparece com o título em inglês até entrar em `TIPS`.

### `freio.py`
Regras puras: `check()` recebe um comando e devolve o motivo para perguntar, ou nada. Regra nova entra em `git()`, `docker()` ou `look()`, com um
caso que segura e um que passa em `test_freio.py`.

## Ligação com os agentes

### `plan_hook.py`
Hook `PermissionRequest` do Claude Code. Manda ao painel o plano (`ExitPlanMode`) e o passo de teste (`AskUserQuestion`) e devolve a
sua resposta. Qualquer falha deixa a pergunta no terminal.

### `freio_hook.py`
Hook `PreToolUse` do Claude Code. Se `freio.py` der um motivo, espera a sua resposta na aba Aprovações. Com `--windows`, atende o Claude do
Windows.

### `doc_hook.py`
Hook `Stop` do Claude Code. Encontra os `.md` que a sessão gerou e espera em segundo plano. No **Pedir ajuste**, acorda o Claude com
o comentário.

### `painel_mcp.py`
Servidor MCP por stdio, com dois papéis:

- **Normal:** oferece `painel_passo`, para o Codex e o Gemini mandarem passos de teste.
- **Com `PAINEL_TERMINAL`:** oferece as ferramentas `navegador_*` ao agente aberto pelo Wallcode, e só elas.

### `statusline.py`
Status line do Claude Code. Recebe o uso do plano e grava em `claude-usage.json`, que o painel lê.

## Página

### `index.html`
A interface inteira: HTML, CSS e JavaScript num arquivo só. Sim, de propósito. Não há build: salvou, a página recarrega.

- `receive()` recebe o estado, e `render()` desenha.
- `showTab()` troca de aba pelo endereço (`#terminal`, `#testes`).
- `setLayout()` e `placePanes()` cuidam das divisões. Cada divisão é a própria página num iframe.
- `esc()` limpa todo texto que vem de fora. Texto de agente nunca vira HTML direto.

### `static/`
O xterm.js, que desenha o terminal, com versão fixa e a licença dele.

## Apoio

| Arquivo | Para que serve |
| --- | --- |
| `dev` | Comando que abre o devtator no mesmo tmux do Wallcode |
| `tmux.conf` | Configuração desse tmux, sem afetar os seus outros |
| `wallcode.service` | Serviço do systemd |
| `instalar` | Configura Linux ou WSL: ambiente Python, serviço e ícone |
| `windows/instalar` | Cria o ícone do Windows, na Área de Trabalho e no menu Iniciar |
| `windows/abrir` | O que o ícone executa: abre o Chrome do Windows e segura o WSL ligado enquanto houver página ou terminal |
| `extras/freio` | Liga e desliga o freio nas configurações do Claude Code |
| `extras/devtator-wallcode.patch` | O que o devtator precisa para abrir direto numa pasta |
| `AGENTS.md` | Regras de código para pessoas e agentes |

## Testes

| Arquivo | O que cobre |
| --- | --- |
| `test_painel.py`, `test_dashboard.py` | Coleta, consumo, status e histórico |
| `test_websocket.py` | Conexão com a página |
| `test_plan.py`, `test_steps.py`, `test_doc.py` | Planos, passos e documentos |
| `test_terminal.py`, `test_navegador.py`, `test_fundos.py` | Terminal, navegador e papéis de parede |
| `test_instalar.py` | O `instalar` nos dois sistemas, sem tocar no serviço nem no ícone de verdade |
| `test_wsl.py` | O acesso pelo Windows, os avisos, o print colado e o ícone |
| `test_freio.py` | O que o freio segura e o que deixa passar, o caminho até a página e o `extras/freio` |
| `test_github.py`, `test_revisao.py`, `test_desperdicio.py` | Pull requests, revisão e desperdício, com programas falsos |
| `test_client.cjs` | O JavaScript da página, sem navegador |
| `test_browser.py` | A interface no Chrome, com dados falsos |

Os testes usam pastas temporárias, nunca os seus registros reais.

## Variáveis de ambiente

| Variável | Para que serve |
| --- | --- |
| `PAINEL_AGENTE` | Nome do agente no MCP: `Codex` ou `Gemini` |
| `PAINEL_ESPERA` | Segundos que `painel_passo` espera. Padrão: 3000 |
| `PAINEL_MEMORIA_PREFIXO` | Regex do prefixo a esconder no nome dos projetos da aba Memória |
| `PAINEL_PLANO_URL`, `PAINEL_PASSO_URL`, `PAINEL_COMANDO_URL`, `PAINEL_DOCUMENTO_URL`, `PAINEL_NAVEGADOR_URL` | Endereços do painel, para testes |
| `PAINEL_TERMINAL` | Preenchida pelo próprio Wallcode |
| `PAINEL_ENDERECO`, `PAINEL_CHROME`, `PAINEL_PAUSA` | Endereço, navegador e intervalo do `windows/abrir`, para testes |
