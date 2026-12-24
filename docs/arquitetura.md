# Arquitetura

Um processo Python em `127.0.0.1:8787` lê o que os agentes já deixam na máquina e mostra numa página. Os hooks e o MCP fazem o
caminho de volta: levam a sua resposta até o agente.

```mermaid
flowchart LR
    subgraph Agentes
        CC[Claude Code]
        CX[Codex]
        GM[Gemini]
        KR[Kiro]
    end
    subgraph Wallcode
        P[painel.py]
        T[terminal.py]
        N[navegador.py]
    end
    CC & CX & GM & KR -->|processos e registros| P
    CC <-->|plan_hook.py e doc_hook.py| P
    CX & GM <-->|painel_mcp.py| P
    P <-->|WebSocket| W[index.html]
    P --- T & N
    T <--> TM[tmux + devtator]
    N <--> CH[Chrome sem janela]
```

## A coleta

A cada 5 segundos, o painel monta a lista de sessões e envia às páginas abertas.

```mermaid
sequenceDiagram
    participant L as Registros e /proc
    participant P as painel.py
    participant D as dashboard.py
    participant W as Página
    loop a cada 5 s
        P->>L: processos, registros e git status
        P->>D: decorate() calcula status e tempo
        D-->>P: sessões e histórico
        P->>W: estado novo
    end
```

O consumo, as cotas e os pull requests entram a cada minuto, numa thread à parte: um programa lento não segura os status. Um registro quebrado vira "sem medição", e o painel continua de pé.

## Um plano para aprovar

```mermaid
sequenceDiagram
    participant C as Claude Code
    participant H as plan_hook.py
    participant P as painel.py
    participant V as Você
    C->>H: ExitPlanMode
    H->>P: plano por /plano
    P->>V: aba Aprovações e aviso no desktop
    alt você decide na página
        V->>P: aprovar ou pedir ajuste
        P->>H: decisão
        H->>C: permitido, ou recusado com o comentário
    else página fechada ou painel fora do ar
        H-->>C: sem decisão
        C->>V: pergunta normal no terminal
    end
```

O princípio é o mesmo em toda parte: **se o Wallcode falhar, o agente pergunta no terminal**, como sempre fez.

O **freio** segue o mesmo caminho, com o `freio_hook.py` no lugar do `plan_hook.py`. As regras ficam no `freio.py`, e o hook só fala com o painel
quando uma delas casa: comando comum não espera nada. Sem resposta da página, ele devolve `ask`, e o Claude pergunta no terminal.

## Um passo de teste

```mermaid
sequenceDiagram
    participant A as Agente
    participant M as plan_hook.py ou painel_mcp.py
    participant P as painel.py
    participant V as Você
    A->>M: Passo 2 de 5
    M->>P: passo por /passo
    P->>V: aba Testes
    V->>P: Deu errado, com print
    P->>P: grava o print em ~/.cache/wallcode/prints
    P->>M: comentário e caminho do print
    M->>A: "Deu errado: …"
    A->>M: o mesmo passo, com a explicação
```

O Claude Code usa o hook. O Codex e o Gemini usam o MCP. Os dois chegam ao mesmo `/passo`.

## O terminal

```mermaid
flowchart LR
    X[xterm.js na página] <-->|/terminal| P[painel.py]
    P <-->|pty| T[tmux -L painel]
    T --> D[devtator]
    D --> A[agente]
```

O tmux roda num escopo próprio do systemd. Por isso, reiniciar o Wallcode não derruba os seus agentes.

## A janela no Windows

O painel e os agentes ficam no WSL. A janela é do Chrome do Windows, e quem apresenta um ao outro é o ícone.

```mermaid
sequenceDiagram
    participant I as Ícone do Windows
    participant A as windows/abrir, no WSL
    participant P as painel.py
    participant C as Chrome do Windows
    I->>A: abre com o seu usuário do Linux
    A->>P: /entrada
    P-->>A: entrada de uso único
    A->>C: abre a janela com a entrada
    C->>P: /entrar
    P-->>C: cookie com a chave
    C->>P: /terminal, com o cookie
    loop enquanto houver página ou terminal aberto
        A->>A: segura o WSL ligado
    end
```

Os avisos vão pela mesma conexão da página, que os mostra pelo Chrome. Um print colado no terminal vira arquivo, e o caminho dele é
colado no lugar.

## Conexões

| Endereço | Quem usa | Quem pode |
| --- | --- | --- |
| `/ws` | Página | Página do Wallcode e programas locais |
| `/plano`, `/comando`, `/passo`, `/documento` | Hooks e MCP | Página do Wallcode e programas locais |
| `/terminal`, `/navegador`, `/fundo` | Página | Só a página do Wallcode, aberta pelo mesmo usuário do Linux ou pelo ícone do Windows |
| `/agente-navegador` | `painel_mcp.py` | Só programa do mesmo usuário |
| `/entrada` | `windows/abrir` | Só programa do mesmo usuário, e só no WSL |
| `/entrar` | Chrome do Windows | Quem trouxer uma entrada ainda não usada |

Os motivos estão em [seguranca.md](seguranca.md).

## Onde ficam os dados

| O quê | Onde |
| --- | --- |
| Histórico | `history.json`, na pasta do projeto |
| Uso do Claude | `claude-usage.json`, na pasta do projeto |
| Prints dos testes e os colados no terminal pelo Windows | `~/.cache/wallcode/prints/`, por 24 horas |
| Perfil do Navegador, com os logins | `~/.cache/wallcode/navegador/` |
| Papéis de parede | `~/.local/share/wallcode/fundos/` |
| Chave do ícone do Windows | `~/.local/share/wallcode/chave` |
| Aparência, filtros e divisões | No seu navegador (`localStorage`) |
| Planos e passos esperando | Só na memória |

## Decisões que parecem estranhas

- **Um `index.html` gigante.** Sem build não há dependência para atualizar, e a mudança aparece ao salvar.
- **Sem `backdrop-filter` no Vidro.** O desfoque pesa o tempo todo com fundo animado e não atravessa as divisões, que são iframes.
  No Windows, o fosco vem de uma cópia pequena do fundo, desfocada uma vez só (`showFrost`).
- **Divisões são iframes.** Cada uma é uma página completa, então uma aba não precisa saber que existem outras.
- **No Windows, a janela não é a do Linux.** O Chrome do Ubuntu até abre lá, mas ganha uma moldura clara, não mostra avisos e, só de
  ficar aberto, impede o WSL de devolver memória.
- **O Hunk numa janela à parte.** Até a versão 0.26 a página dele recusa ser mostrada dentro de outra. O painel confere isso a cada revisão e usa a
  aba quando puder.
- **Projeto do Windows revisado com outra configuração do Git.** Visto do WSL, o fim de linha do Windows faria todo arquivo parecer alterado.
- **Nomes em `painel`.** O projeto mudou de nome depois. Trocar o socket do tmux deixaria órfãos os terminais abertos.
