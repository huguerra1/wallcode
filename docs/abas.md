# As abas

O Wallcode tem nove abas no topo e o botão **Dividir**, que põe até quatro delas na mesma tela. A página se atualiza sozinha.

| Aba | Endereço | Precisa configurar? |
| --- | --- | --- |
| [Visão geral](#visão-geral) | `#visao-geral` | Não |
| [Aprovações](#aprovações) | `#planos` | Hooks do Claude Code |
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
- **Consumo:** janela de 5 horas e da semana, com a hora em que cada uma renova.

| Agente | De onde vem o consumo |
| --- | --- |
| Codex | Registros da sessão |
| Claude Code | Status line e transcripts |
| Gemini | `/quota`, a cada 5 minutos |
| Kiro | `kiro-cli acp`, a cada 5 minutos |

Nenhuma dessas consultas chama modelo.

No Windows, é aqui que aparece **Ligar avisos**. Clicar num aviso leva à aba certa. Eles funcionam com a janela aberta ou minimizada.

## Aprovações

![Um plano aberto para aprovar](img/aprovacoes.jpg)

Aqui chegam duas coisas: **planos** do Claude Code e **documentos** `.md` que ele escreveu, como texto de PR e relatório. O número
no menu mostra quantos estão esperando.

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

No WSL, aparecem também as sessões do Claude abertas no próprio Windows, só para leitura. As dos outros agentes, não.

## Histórico

Tarefas terminadas nos últimos 7 dias, com duração e resumo. É a prova de que alguém trabalhou hoje.

**Retomar no painel** reabre conversas do Claude e do Codex no Terminal.

No WSL, entram também as conversas do Claude do Windows. Para continuar uma delas, use `claude --resume` lá: ela não existe no WSL.

## Memória

Mostra as últimas conversas, anotações e revisões gravadas pelo ai-memory. Sem ele instalado, a aba avisa e o resto do Wallcode
funciona igual. No WSL, vale também o ai-memory instalado no Windows.

## Personalização

![Personalização](img/personalizacao.jpg)

- **Papel de parede:** PNG, JPEG, WebP, GIF, MP4 ou WebM, até 60 MB cada e 30 na galeria. A galeria mostra uma
  fileira, sempre com o fundo em uso; **Ver todos** abre o resto.
- **Vidro:** cartões translúcidos, com brilho na borda. Vem desligado. No Windows, com papel de parede, o vidro é fosco: o fundo aparece
  desfocado atrás do texto. Com vídeo, o desfoque usa o primeiro quadro e fica parado.
- **Suavizar fundo:** controla quanto da imagem aparece.
- **Transparência do painel:** controla os cartões. Muito alta, atrapalha a leitura.
- **Textos:** fonte, cor por tema e tamanho, de 50% a 150%.

A galeria é a mesma em qualquer janela, e a escolha é de cada navegador. O terminal e a página aberta no Navegador continuam opacos.

## Dividir

Arraste uma aba para a borda onde ela deve abrir, ou escolha uma combinação pronta em **Dividir**: Testes + Navegador, Terminal +
Navegador ou Terminal + Aprovações.

- São até 4 divisões, e a mesma aba pode aparecer em duas.
- A divisão com borda azul é a ativa: clicar numa aba do topo troca o conteúdo dela.
- A divisória arrasta, e o Wallcode lembra o arranjo.
- Em telas com menos de 900 px aparece uma divisão por vez.
