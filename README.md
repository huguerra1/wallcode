<p align="center"><img src="docs/img/banner.svg" alt="Wallcode: todos os seus agentes de código numa parede só" width="100%"></p>

<p align="center">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-3776ab?logo=python&logoColor=white">
  <img alt="Linux e Windows com WSL" src="https://img.shields.io/badge/linux-%2B%20Windows%20%28WSL%29-fcc624?logo=linux&logoColor=black">
  <img alt="Uma dependência" src="https://img.shields.io/badge/depend%C3%AAncias%20Python-1-16a34a">
  <img alt="Zero frameworks" src="https://img.shields.io/badge/frameworks-0-7c3aed">
  <a href="LICENSE"><img alt="Licença MIT" src="https://img.shields.io/badge/licen%C3%A7a-MIT-0ea5e9"></a>
</p>

<p align="center">
  <a href="#-comece-em-1-minuto">Começar</a> ·
  <a href="docs/abas.md">Abas</a> ·
  <a href="docs/modulos.md">Módulos</a> ·
  <a href="docs/arquitetura.md">Arquitetura</a> ·
  <a href="docs/instalacao.md">Instalação completa</a> ·
  <a href="docs/seguranca.md">Segurança</a>
</p>

---

Você abriu sete agentes. Um terminou há 20 minutos. Outro está esperando um "sim". Um terceiro reescreveu metade do projeto
com muita confiança. **Nenhum te avisou.**

O **Wallcode** avisa. É um painel local que mostra o que cada agente está fazendo, traz os planos para você aprovar, conduz
testes passo a passo e abre os terminais, tudo na mesma página.

Funciona com **Claude Code**, **Codex**, **Gemini** (`agy`) e **Kiro**.

![Visão geral com cinco agentes e o consumo dos planos](docs/img/visao-geral.jpg)

## 🧱 O que ele resolve

| Antes | Com o Wallcode |
| --- | --- |
| "Qual das 14 janelas era a do bug?" | Um cartão por sessão, com pedido, status e tempo |
| O agente parou às 14h. Você viu às 15h40. | Aviso no desktop quando termina ou para |
| Ler um plano de 200 linhas no terminal | Plano formatado, com **Aprovar** e **Pedir ajuste** |
| "Testa aí e me fala" | Um passo por vez, com OK, Pular e **Deu errado**, que aceita print |
| Descobrir o limite do plano batendo nele | Barras de uso e a hora em que cada uma renova |
| `git reset --hard` às 23h, por iniciativa do agente | O comando espera você liberar |
| Abrir o GitHub só para ver se o teste passou | Os seus PRs na tela, com o que falhou em cima |
| Alt+Tab como atividade física | Terminal, navegador e testes lado a lado |

## 🚀 Comece em 1 minuto

Precisa de Linux ou Windows com WSL 2, Python 3.10 ou mais novo e pelo menos um agente para vigiar.

```bash
git clone https://github.com/huguerra1/wallcode.git ~/tools/wallcode
cd ~/tools/wallcode
./instalar
```

O `instalar` descobre se é Linux ou Windows com WSL e configura a parte certa: ambiente Python, serviço que abre com o login e ícone.

No Ubuntu e no Debian, se o `venv` reclamar, rode antes `sudo apt install python3-venv`.

Abra **http://127.0.0.1:8787**. As sessões que já estavam abertas aparecem sozinhas.

No Windows, rode isso dentro do WSL e abra sempre [pelo ícone](docs/instalacao.md#7-windows): a janela é do Chrome do próprio Windows.

Isso liga o acompanhamento. Aprovações, testes guiados e terminal precisam de mais alguns passos, em
[Instalação completa](docs/instalacao.md).

## 🗂️ As abas

| Aba | Em uma frase |
| --- | --- |
| **Visão geral** | Quem trabalha, quem espera e quanto sobrou do seu plano |
| **Aprovações** | Planos, documentos e comandos perigosos esperando a sua assinatura, chefe |
| **Revisão** | O diff do projeto. Você comenta na linha, e o agente recebe |
| **Testes** | O agente diz o que clicar. Você clica e julga |
| **Terminal** | A sessão inteira na página, com abas para trocar entre elas |
| **Navegador** | Um Chrome que você e o agente enxergam juntos |
| **Sessões** | Todos os agentes abertos, com detalhes |
| **Histórico** | O que terminou nos últimos 7 dias |
| **Memória** | Busca e recados do ai-memory, se você usar |
| **Personalização** | Papel de parede, fontes e o modo **Vidro** |

O guia de cada uma, com botões e detalhes, está em [docs/abas.md](docs/abas.md).

### Aprove sem caçar o terminal

![Plano aberto na aba Aprovações](docs/img/aprovacoes.jpg)

### Teste um passo por vez

![Três passos de teste sendo respondidos](docs/img/testes.gif)

### Troque de terminal pelas abas

![Terminal aberto com quatro abas](docs/img/terminal-abas.jpg)

### Ponha tudo lado a lado

![Testes e Navegador na mesma tela](docs/img/dividir.jpg)

## 🔧 Por baixo do capô

- **Servidor:** Python puro e uma biblioteca, `websockets`.
- **Página:** um `index.html`. Sem React, sem build e sem `node_modules` com o peso de um planeta.
- **Terminal:** `tmux`, [devtator](https://github.com/mateusgomst/devtator) e [xterm.js](https://xtermjs.org/).
- **Navegador:** o Google Chrome que você já tem, sem janela.
- **Banco de dados:** não. Um arquivo JSON, e ele está bem com isso.

Quer mexer? Comece por [Módulos](docs/modulos.md) e [Arquitetura](docs/arquitetura.md).

## ❓ Perguntas que você ia fazer

**Meu código vai para algum servidor?**
Não pelo Wallcode. Ele escuta só em `127.0.0.1` e lê os registros que os agentes já gravam na máquina. O que cada agente envia
ao próprio fornecedor continua igual. Veja [Segurança](docs/seguranca.md).

**Ele gasta meus créditos?**
Não. As consultas de limite não chamam modelo.

**Funciona no Windows ou no Mac?**
No Windows, sim, com WSL: o painel fica no Linux, e a janela, no Windows. No Mac, não. Ele lê `/proc`, usa systemd e tem opiniões
fortes sobre isso.

**Dá para usar com um agente só?**
Dá. Fica com menos cara de central da NASA, mas dá.

**Por que os arquivos se chamam `painel`?**
O projeto nasceu "Painel de agentes". O nome novo ficou na fachada, e o encanamento continua com o antigo.

**Os agentes ficam mais inteligentes?**
Infelizmente não. Mas agora você vê na hora.

## 🧪 Testes

```bash
.venv/bin/python -m unittest test_painel test_dashboard test_websocket test_plan test_steps test_terminal test_navegador test_fundos test_doc test_wsl test_freio test_github test_revisao test_desperdicio test_instalar
node test_client.cjs
.venv/bin/python test_browser.py
```

O último abre um Chrome de verdade e precisa também de `tmux` e do devtator com o patch.

## 📜 Licença e créditos

[MIT](LICENSE). Use, mude e quebre à vontade.

A revisão usa o [Hunk](https://hunk.dev), e o cartão de desperdício, o [CodeBurn](https://codeburn.app), se você os instalar. Os dois são MIT.

O terminal usa o [devtator](https://github.com/mateusgomst/devtator), de Mateus Gomes, com um
[patch pequeno](extras/devtator-wallcode.patch), e o xterm.js, com a [licença dele](static/LICENSE-xterm.txt). Os dois são MIT.

Projeto independente, sem ligação com OpenAI, Anthropic, Google ou Amazon. Ele lê formatos internos das CLIs, que podem mudar a
qualquer versão. Quando isso acontecer, o cartão fica estranho antes de você ficar.
