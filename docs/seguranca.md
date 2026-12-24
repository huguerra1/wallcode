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
- Os seus pull requests abertos, pelo `gh`, com o login dele. A consulta é fixa e não cria, fecha nem junta nada.
- O diff do projeto que você mandar revisar, pelo Hunk.

Os cartões e o histórico mostram **o texto dos seus pedidos**. Se você colou uma senha num pedido, ela aparece na tela. Lembre disso
antes de compartilhar a tela.

## O que ele grava

| O quê | Onde | Por quanto tempo |
| --- | --- | --- |
| Histórico, com texto de pedidos | `history.json` | 7 dias, até 300 tarefas |
| Prints do "Deu errado" e os colados no terminal pelo Windows | `~/.cache/wallcode/prints/` | Apagados quando chega um novo, se tiverem mais de 24 horas |
| Logins do Navegador | `~/.cache/wallcode/navegador/` | Até você apagar |
| Papéis de parede | `~/.local/share/wallcode/fundos/` | Até você apagar |
| Chave do ícone do Windows | `~/.local/share/wallcode/chave` | Até você apagar |
| Resumo de gastos do CodeBurn | `~/.cache/codeburn/` e `~/.cache/codeburn-windows/` | Até você apagar |

Fora isso, a opção **Em cópia separada** cria uma pasta e uma branch no seu repositório, e só ela. Nenhuma é apagada pelo Wallcode.

O `.gitignore` deixa `history.json` e `claude-usage.json` fora do git.

## Quem consegue conectar

- **Outro site no seu navegador:** recusado pelo cabeçalho `Origin`.
- **Terminal, Navegador e papéis de parede:** só a página do Wallcode, aberta pelo mesmo usuário do Linux ou, no Windows, pelo ícone.
- **Memória e revisão:** buscar, abrir página e revisar também pedem a página do Wallcode.
- **Planos, documentos e passos:** aceitam programas da máquina, porque é assim que os hooks chegam. Um programa local pode aprovar um
  plano. Liberar um comando do freio, não: isso só a página do Wallcode faz.
- **Outro usuário da mesma máquina:** não abre os terminais, mas consegue ler o estado do painel, com o texto dos pedidos. Evite usar
  em máquina compartilhada.

Um programa que já roda com o seu usuário tem o mesmo acesso que você. O Wallcode não protege contra ele.

## No Windows

O WSL entrega toda conexão do Windows como se fosse do root. O usuário do Linux, então, não prova quem abriu a página. Quem prova é o
ícone:

1. Ele roda dentro do WSL, com o seu usuário, e pede ao painel uma entrada, que serve uma vez e vale 2 minutos.
2. O Chrome do Windows abre com essa entrada, e o painel a troca por um cookie com a chave. Ele vale 1 ano, naquele navegador.
3. Sem o cookie, qualquer navegador, programa ou usuário do Windows é recusado no Terminal, no Navegador e nos papéis de parede.

- **Para cortar o acesso,** apague `~/.local/share/wallcode/chave` e rode `systemctl --user restart wallcode`. O próximo clique no ícone
  cria outra chave.
- **O painel lê também os agentes do Windows:** as conversas do Claude, do Codex e do Gemini na sua pasta de usuário, e o ai-memory, sem
  mudar nada lá. O banco do Gemini é copiado para uma pasta temporária antes de ser aberto. O texto desses pedidos aparece na página e entra no `history.json`.
- **Ler o estado e aprovar planos** continua aberto a programas da máquina. No WSL, isso inclui os do Windows, de qualquer usuário.
- **O navegador não separa cookies por porta.** Outro servidor aberto em `127.0.0.1` recebe a chave junto. Abra os seus projetos por
  `localhost`, que não recebe.
- **Não rode o painel como root no WSL.** Toda conexão do Windows passaria por sua, sem o ícone.

## Terminal

- A página manda só um identificador, e o comando sai de uma lista fixa em `terminal.py`.
- **Copiar:** um programa no terminal pode pôr texto na sua área de transferência, como em outros terminais. Ler o que está nela, não.
- **Sem pedir permissão** usa a opção de cada CLI que dispensa confirmações. O agente passa a agir sem perguntar.
- **Aprovar e seguir**, em documentos, digita no terminal da sessão. Se o foco estiver num shell, o texto vai para o shell. Por isso,
  caracteres especiais do nome do arquivo são trocados.

## Freio

O freio segura o descuido de um agente, não um ataque. Ele lê o texto do comando antes de rodar, e um script no disco, um comando montado em partes
ou outra ferramenta passam por ele. Falha dele não trava o Claude: se o hook não conseguir nem começar, o comando roda. Continue usando backup e
proteção de branch.

## Revisão

- O Hunk roda na sua máquina, em `127.0.0.1:47658`, e só enquanto houver revisão aberta.
- O endereço da página dele leva uma chave. O painel a entrega só à página do Wallcode, e ela não vai para o estado nem para arquivo.
- **Mandar comentários ao agente** digita no terminal da sessão, e só se ela estiver nesse projeto e sem pergunta aberta.

## Navegador

- O agente age sozinho só em sites desta máquina. Nos outros, só depois de você liberar aquele site, naquele navegador.
- Ele nunca mexe na página do próprio Wallcode.
- Essa trava protege os logins deste navegador. Ela **não impede** o agente de usar a internet pelo shell dele.
- O Chrome é ligado por pipe e não abre porta de depuração.
- O conteúdo das páginas é entregue ao agente como dado. Ainda assim, uma página mal-intencionada pode tentar enganá-lo.

## Achou uma falha?

Abra uma issue sem detalhes que permitam explorar o problema e peça um contato privado. Não cole registros, prints ou o
`history.json`: eles podem ter dados seus.
