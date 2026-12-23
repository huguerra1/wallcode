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

O consumo entra a cada minuto, porque os registros são grandes. Um registro quebrado vira "sem medição", e o painel continua de pé.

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

## Conexões

| Endereço | Quem usa | Quem pode |
| --- | --- | --- |
| `/ws` | Página | Página do Wallcode e programas locais |
| `/plano`, `/passo`, `/documento` | Hooks e MCP | Página do Wallcode e programas locais |
| `/terminal`, `/navegador`, `/fundo` | Página | Só a página do Wallcode, aberta pelo mesmo usuário do Linux |
| `/agente-navegador` | `painel_mcp.py` | Só programa do mesmo usuário |

Os motivos estão em [seguranca.md](seguranca.md).

## Onde ficam os dados

| O quê | Onde |
| --- | --- |
| Histórico | `history.json`, na pasta do projeto |
| Uso do Claude | `claude-usage.json`, na pasta do projeto |
| Prints dos testes | `~/.cache/wallcode/prints/`, por 24 horas |
| Perfil do Navegador, com os logins | `~/.cache/wallcode/navegador/` |
| Papéis de parede | `~/.local/share/wallcode/fundos/` |
| Aparência, filtros e divisões | No seu navegador (`localStorage`) |
| Planos e passos esperando | Só na memória |

## Decisões que parecem estranhas

- **Um `index.html` gigante.** Sem build não há dependência para atualizar, e a mudança aparece ao salvar.
- **Sem `backdrop-filter` no Vidro.** O desfoque pesa o tempo todo com fundo animado e não atravessa as divisões, que são iframes.
- **Divisões são iframes.** Cada uma é uma página completa, então uma aba não precisa saber que existem outras.
- **Nomes em `painel`.** O projeto mudou de nome depois. Trocar o socket do tmux deixaria órfãos os terminais abertos.
