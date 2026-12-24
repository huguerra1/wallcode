# As abas

O Wallcode tem dez abas no topo e o botão **Dividir**, que põe até quatro delas na mesma tela. A página se atualiza sozinha.

| Aba | Endereço | Precisa configurar? |
| --- | --- | --- |
| [Visão geral](#visão-geral) | `#visao-geral` | Não |
| [Aprovações](#aprovações) | `#planos` | Hooks do Claude Code |
| [Revisão](#revisão) | `#revisao` | Hunk |
| [Testes](#testes) | `#testes` | Hook do Claude Code ou MCP |
| [Terminal](#terminal) | `#terminal` | tmux e devtator |
| [Navegador](#navegador) | `#navegador` | Google Chrome |
| [Sessões](#sessões) | `#sessoes` | Não |
| [Histórico](#histórico) | `#historico` | Não |
| [Memória](#memória) | `#memoria` | ai-memory, opcional |
| [Personalização](#personalização) | `#personalizacao` | Não |

A configuração está em [instalacao.md](instalacao.md).

## Visão geral

![Visão geral](img/visao-geral.jpg)

É a tela para deixar aberta no segundo monitor e parecer muito ocupado.

- **Resumo:** quantas sessões estão trabalhando, aguardando você ou sem atividade recente.
- **CLI recomendada:** a que tem mais limite sobrando por dia até renovar.
- **Pull requests:** os seus que estão abertos no GitHub, com os testes que falharam em cima. Um aviso chega quando os testes de um deles
  acabam. Precisa do `gh` logado; sem ele, o cartão não aparece.
- **Consumo:** janela de 5 horas e da semana, com a hora em que cada uma renova.
- **Para onde vai o limite do Claude:** o que mais gastou à toa nos últimos 30 dias, com o que fazer. Precisa do CodeBurn. O valor em dólar é
  preço de API: serve para comparar, não é a sua fatura.

| Agente | De onde vem o consumo |
| --- | --- |
| Codex | `codex app-server`, a cada 5 minutos. Sem resposta, os registros da sessão |
| Claude Code | Status line e transcripts |
| Gemini | `/quota`, a cada 5 minutos |
| Kiro | `kiro-cli acp`, a cada 5 minutos |

Nenhuma dessas consultas chama modelo. No WSL, o Codex e o Gemini instalados só no Windows também são medidos.

No Windows, é aqui que aparece **Ligar avisos**. Clicar num aviso leva à aba certa. Eles funcionam com a janela aberta ou minimizada.

## Aprovações

![Um plano aberto para aprovar](img/aprovacoes.jpg)

Aqui chegam três coisas: **planos** do Claude Code, **documentos** `.md` que ele escreveu, como texto de PR e relatório, e **comandos
perigosos** que o freio segurou. O número no menu mostra quantos estão esperando.

**Plano**

| Botão | O que acontece |
| --- | --- |
| Aprovar e seguir | Aprova e volta ao modo de permissão de antes do plano |
| Aprovar, revisando cada edição | Aprova, mas o Claude pergunta antes de cada edição |
| Pedir ajuste | Manda o seu comentário, e o Claude continua planejando |
| Responder no terminal | Devolve a pergunta ao terminal |

A pergunta também aparece no terminal, e vale quem responder primeiro. Se você ficar 30 segundos sem nenhuma página do Wallcode
aberta, só o terminal vale.

**Documento**

| Botão | O que acontece |
| --- | --- |
| Aprovar e seguir | Escreve e envia a aprovação no terminal da sessão. Só em sessão aberta pelo Wallcode |
| Só aprovar | Tira da lista. O agente continua parado |
| Pedir ajuste | O Claude corrige, e a versão nova volta para a lista |

Entram os `.md` gravados desde o seu último pedido que estão fora de um repositório git ou são ignorados por ele. Documentação do
repositório fica de fora: essa você revisa no `git diff`. Também não entram `README`, `AGENTS` e parecidos.

Com vários documentos da mesma sessão, o agente recebe tudo depois que você decidir o último.

**Comando no freio**

O Claude para antes de rodar um destes, mesmo aberto sem pedir permissão:

- **Git:** `reset --hard`, `checkout .` e `restore .`, `clean -f`, `branch -D`, `stash drop` e `clear`, e `push` com força ou apagando branch.
- **Pastas:** `rm -r`, `Remove-Item -Recurse`, `find -delete` e listas mandadas para o `rm`, quando atingem algo fora do projeto e das pastas
  temporárias, o projeto inteiro ou uma pasta que não dá para saber qual é.
- **Dados:** `DROP` e `TRUNCATE` num banco, e volumes do Docker.
- **GitHub:** `gh repo delete`.

| Botão | O que acontece |
| --- | --- |
| Bloquear | O comando não roda, e o comentário, se houver, vai para o Claude |
| Liberar este comando | Roda, só desta vez |
| Responder no terminal | O Claude pergunta no terminal |

Sem página aberta, ou com o painel desligado, a pergunta aparece no terminal. Numa execução sem ninguém para responder (`claude -p`), ela vale
como recusa. O freio é contra descuido: ele não lê o que há dentro de um script.

## Revisão

Leia o diff de um projeto, comente nas linhas e mande tudo de volta ao agente.

1. Escolha o projeto e o que revisar: as mudanças sem commit, do último commit até agora ou a branch inteira.
2. Comente no diff. Quem o mostra é o [Hunk](https://hunk.dev). Até a versão 0.26 ele abre numa janela ao lado; a partir da 0.27, dentro da aba.
3. **Ver comentários** traz o que você escreveu, e **Mandar comentários ao agente** entrega à sessão escolhida, como mensagem sua. Só aparecem
   sessões desse projeto abertas num terminal do painel. Para as outras, use **Copiar comentários**.

**Encerrar revisão** apaga os comentários: eles moram no Hunk, e não em arquivo. No WSL, projetos do Windows também funcionam.

## Testes

![Passo de teste](img/testes.jpg)

O agente escreveu o código. Agora ele diz o que clicar, e você descobre se ele estava certo.

Cada passo mostra **Onde**, **Faça**, **Dado** e **Esperado**.

| Botão | O que acontece |
| --- | --- |
| OK, próximo | Marca o passo e pede o seguinte. O Enter faz o mesmo quando há um passo só |
| Pular | O passo fica como não testado |
| Deu errado | Abre uma caixa para contar o que apareceu, com texto, print ou os dois |
| Responder no terminal | Devolve a pergunta ao terminal |

Em **Deu errado**, o print entra com Ctrl+V, arrastando ou por **Escolher imagem**. São até 4 imagens de 4 MB. O agente recebe o
caminho dos arquivos, e a explicação dele aparece em cima do próximo passo.

A lista **Passos desta sessão** guarda os resultados até o painel reiniciar.

Para o seu agente mandar passos, veja [o formato do passo](instalacao.md#o-formato-do-passo).

## Terminal

![Terminal com abas](img/terminal-abas.jpg)

Escolha a pasta e o agente e clique em **Abrir**. A sessão inteira aparece na página, com cores, menus, mouse e teclado.

- **Em cópia separada (worktree):** cria uma cópia do repositório ao lado dele, como `loja-claude-1`, na branch `agente/claude/1`, a partir do
  último commit. Dois agentes no mesmo projeto deixam de se atropelar. O Wallcode nunca apaga a cópia: quando acabar, use
  `git worktree remove`.
- **Abas:** os outros terminais ficam em cima do atual. Um clique troca, sem voltar para a lista.
- **+**, ao lado das abas: abre outro terminal com a pasta, o agente e a permissão do que está aberto.
- **Sair da página não encerra a sessão.** Ela também sobrevive ao reinício do Wallcode.
- **Título:** é o primeiro pedido da sessão. **Renomear**, na lista de terminais, troca; deixar vazio volta ao original.
- **Abrir janela**, também na lista: mostra a mesma sessão numa janela só dela.
- **Copiar de dentro do agente** também chega à sua área de transferência.
- **×**, em cada aba: encerra aquele terminal na hora, sem confirmar. A conversa do Claude e do Codex continua no Histórico.
- **Encerrar**, na lista: pede um segundo clique, porque o primeiro às vezes é raiva.
- **Retomar no painel**, no Histórico, reabre uma conversa do Claude ou do Codex.
- **`dev`**, digitado em qualquer terminal, abre uma sessão que a página também controla.

Sessões abertas de outro jeito aparecem só para leitura, porque o Linux não deixa um programa digitar no terminal de outro. Feche lá
e use **Retomar**.

| Tecla | O que faz |
| --- | --- |
| Shift+Enter | Quebra a linha |
| Ctrl+C | Copia, se houver seleção. Senão, interrompe |
| Ctrl+V | Cola texto ou print. No Windows, o print vira um arquivo, e o caminho dele é colado: até 4 por vez, de 4 MB |
| F3 / F4 | Mostra o diff / um shell ao lado (devtator) |
| Shift + botão direito | Menu do navegador, em vez do menu do tmux |

> [!WARNING]
> **Sem pedir permissão** abre o agente com a opção dele que dispensa confirmações. Ele passa a editar arquivos e rodar comandos
> sem perguntar.

## Navegador

![Testes ao lado do Navegador](img/dividir.jpg)

Um Chrome sem janela roda na máquina, e a página mostra a imagem dele. Assim abrem até os sites que se recusam a aparecer dentro de
outra página.

- **Um por terminal, mais o Geral.** O login vale para todos e fica separado do seu Chrome.
- **Abrir ao lado:** nos Testes, abre o endereço do passo.
- **Print:** vai para o "Deu errado" do passo na tela. Sem passo, o caminho é escrito no terminal. Sem nenhum dos dois, é copiado.
- **O agente também usa.** Claude e Codex abertos pelo Wallcode podem abrir páginas, clicar, digitar, tirar print e ler o
  console, na mesma tela que você vê.
- **Limite do agente:** ele só entra em site da sua máquina. Para os outros, você precisa clicar em **Liberar este site para o
  agente**.

Não faz: DevTools, envio de arquivo, download, som e calendário de campo de data. Para isso, use **↗**, que abre no Chrome comum.

## Sessões

![Lista de sessões](img/sessoes.jpg)

Um cartão por agente aberto, com status, pedido, último passo, tempo e arquivos alterados. Subagentes aparecem com "↳ delegado por".
Dá para filtrar por projeto e por agente, ocultar cartões e abrir os detalhes técnicos.

| Status | Quer dizer |
| --- | --- |
| trabalhando | Há atividade recente |
| aguardando você | Terminou a resposta ou fez uma pergunta |
| sem atividade recente | A tarefa está aberta, mas nada acontece há mais de 5 minutos |

Uma sessão do Codex ou do Gemini aberta pelo Claude também aparece como delegada, se começou na mesma pasta e no mesmo minuto.

No WSL, aparecem também as sessões do Claude, do Codex e do Gemini abertas no próprio Windows, só para leitura. As do Kiro, não. O estado do Codex
e do Gemini de lá vem do registro deles, então pode atrasar alguns segundos.

## Histórico

Tarefas terminadas nos últimos 7 dias, com duração e resumo. É a prova de que alguém trabalhou hoje.

**Retomar no painel** reabre conversas do Claude e do Codex no Terminal.

No WSL, entram também as conversas do Windows. Para continuar uma do Claude, use `claude --resume` lá: ela não existe no WSL. O Codex compacta as
conversas antigas, e o Gemini não guarda o resumo da resposta: dessas, aparece o que houver.

## Memória

Mostra as últimas conversas, anotações e revisões gravadas pelo ai-memory. Sem ele instalado, a aba avisa e o resto do Wallcode
funciona igual. No WSL, vale também o ai-memory instalado no Windows.

- **Buscar:** acha páginas de qualquer projeto com todas as palavras. Clicar no título abre o texto inteiro.
- **Recados pendentes:** o que um agente deixou para outro e ninguém pegou. A aba só mostra: quem pega é o agente.

## Personalização

![Personalização](img/personalizacao.jpg)

- **Papel de parede:** PNG, JPEG, WebP, GIF, MP4 ou WebM, até 60 MB cada e 30 na galeria. A galeria mostra uma
  fileira, sempre com o fundo em uso; **Ver todos** abre o resto.
- **Vidro:** cartões translúcidos, com brilho na borda. Vem desligado. No Windows, com papel de parede, o vidro é fosco: o fundo aparece
  desfocado atrás do texto. Com vídeo, o desfoque usa o primeiro quadro e fica parado.
- **Suavizar fundo:** controla quanto da imagem aparece.
- **Transparência do painel:** controla os cartões. Muito alta, atrapalha a leitura.
- **Textos:** fonte, cor por tema e tamanho, de 50% a 150%.
- **Falar os avisos** (só no Windows): diz em voz alta quando um agente termina ou espera você. Vem desligado.

A galeria é a mesma em qualquer janela, e a escolha é de cada navegador. O terminal e a página aberta no Navegador continuam opacos.

## Dividir

Arraste uma aba para a borda onde ela deve abrir, ou escolha uma combinação pronta em **Dividir**: Testes + Navegador, Terminal +
Navegador ou Terminal + Aprovações.

- São até 4 divisões, e a mesma aba pode aparecer em duas.
- A divisão com borda azul é a ativa: clicar numa aba do topo troca o conteúdo dela.
- A divisória arrasta, e o Wallcode lembra o arranjo.
- Em telas com menos de 900 px aparece uma divisão por vez.
