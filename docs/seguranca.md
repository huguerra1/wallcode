# Segurança

O Wallcode mostra o que os seus agentes fazem e pode abrir um shell com o seu usuário. Esta página fica sem piada: vale ler inteira.

## Em resumo

- Escuta só em `127.0.0.1`. Não há senha.
- Não envia seus dados a um servidor do projeto. Não existe servidor do projeto.
- **Não exponha a porta 8787** na rede, por túnel ou por proxy. Quem chegar à página controla os seus terminais.

## O que ele lê

- Processos da máquina e registros do Claude Code, Codex, Gemini e Kiro na sua pasta pessoal.
- `git status` das pastas onde há agente.
- Cotas, pelas próprias CLIs, com o login que elas já têm.

Os cartões e o histórico mostram **o texto dos seus pedidos**. Se você colou uma senha num pedido, ela aparece na tela. Lembre disso
antes de compartilhar a tela.

## O que ele grava

| O quê | Onde | Por quanto tempo |
| --- | --- | --- |
| Histórico, com texto de pedidos | `history.json` | 7 dias, até 300 tarefas |
| Prints do "Deu errado" | `~/.cache/wallcode/prints/` | Apagados quando chega um novo, se tiverem mais de 24 horas |
| Logins do Navegador | `~/.cache/wallcode/navegador/` | Até você apagar |
| Papéis de parede | `~/.local/share/wallcode/fundos/` | Até você apagar |

O `.gitignore` deixa `history.json` e `claude-usage.json` fora do git.

## Quem consegue conectar

- **Outro site no seu navegador:** recusado pelo cabeçalho `Origin`.
- **Terminal, Navegador e papéis de parede:** só a página do Wallcode, aberta pelo mesmo usuário do Linux.
- **Planos, documentos e passos:** aceitam programas da máquina, porque é assim que os hooks chegam. Um programa local pode aprovar um
  plano.
- **Outro usuário da mesma máquina:** não abre os terminais, mas consegue ler o estado do painel, com o texto dos pedidos. Evite usar
  em máquina compartilhada.

Um programa que já roda com o seu usuário tem o mesmo acesso que você. O Wallcode não protege contra ele.

## Terminal

- A página manda só um identificador, e o comando sai de uma lista fixa em `terminal.py`.
- **Sem pedir permissão** usa a opção de cada CLI que dispensa confirmações. O agente passa a agir sem perguntar.
- **Aprovar e seguir**, em documentos, digita no terminal da sessão. Se o foco estiver num shell, o texto vai para o shell. Por isso,
  caracteres especiais do nome do arquivo são trocados.

## Navegador

- O agente age sozinho só em sites desta máquina. Nos outros, só depois de você liberar aquele site, naquele navegador.
- Ele nunca mexe na página do próprio Wallcode.
- Essa trava protege os logins deste navegador. Ela **não impede** o agente de usar a internet pelo shell dele.
- O Chrome é ligado por pipe e não abre porta de depuração.
- O conteúdo das páginas é entregue ao agente como dado. Ainda assim, uma página mal-intencionada pode tentar enganá-lo.

## Achou uma falha?

Abra uma issue sem detalhes que permitam explorar o problema e peça um contato privado. Não cole registros, prints ou o
`history.json`: eles podem ter dados seus.
