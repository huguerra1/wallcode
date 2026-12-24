"""Para onde vai o limite do Claude: roda o CodeBurn (codeburn.app) a cada 6 h e resume, em português, o que mais gasta à toa.

Ele lê os registros do Claude nesta máquina, não chama modelo e não manda nada para fora; da internet, só baixa a tabela pública de preços.
O painel nunca usa o `--apply`, que mudaria a sua configuração.
"""
import json
import os
import subprocess
import threading
from pathlib import Path

import wsl

HOME = Path.home()
CLI = HOME / '.local/share/wallcode/programas/node_modules/codeburn/dist/cli.js'
EVERY = 6 * 3600
RETRY = 600  # segundos até tentar de novo, se não deu
SHOWN = 4  # avisos por lugar
# O que o CodeBurn aponta -> (o que é, o que fazer). O que ele inventar de novo aparece com o título dele, em inglês.
TIPS = {
    'one-hour-cache-unused': ('Memória de 1 hora paga e não usada', 'Acontece quando a sessão para e não volta dentro de uma hora. Agrupe os pedidos em vez de voltar horas depois.'),
    'build-folder-reads': ('Claude lendo pasta de build ou de dependências', 'Diga no CLAUDE.md do projeto para não ler node_modules, dist e afins.'),
    'redundant-rereads': ('Claude relendo os mesmos arquivos', 'Aponte o arquivo e o trecho no pedido.'),
    'mcp-low-coverage': ('Servidores MCP com quase nenhuma ferramenta usada', 'Desligue os que você não usa: cada um pesa em todo pedido.'),
    'mcp-project-scope': ('Servidor MCP ligado em tudo, usado em um projeto só', 'Ligue-o só naquele projeto.'),
    'retry-heavy-capabilities': ('Recursos que levam a muita edição refeita', 'Peça um plano antes de editar.'),
    'unused-mcp': ('Servidores MCP ligados e nunca usados', 'Remova com claude mcp remove.'),
    'mcp-deferral-off': ('Ferramentas de MCP carregadas inteiras em todo pedido', 'Religue o carregamento sob demanda.'),
    'mcp-alwaysload-hygiene': ('Servidor MCP sempre carregado e pouco usado', 'Tire-o do carregamento fixo.'),
    'claude-md-too-long': ('CLAUDE.md comprido demais', 'Ele vai junto em todo pedido: corte o que não muda a resposta.'),
    'read-edit-ratio': ('Claude edita mais do que lê', 'Peça para ler antes de mexer: evita refazer.'),
    'warmup-heavy': ('Abertura de sessão pesada', 'Menos MCPs, skills e regras fixas deixam o começo mais leve.'),
    'unused-agents': ('Subagentes que você nunca usa', 'Apague os que sobraram.'),
    'unused-skills': ('Skills que você nunca usa', 'Apague as que sobraram.'),
    'unused-commands': ('Comandos seus que nunca são usados', 'Apague os que sobraram.'),
    'bash-output-cap': ('Saída de comando grande demais entrando na conversa', 'Diminua o limite com BASH_MAX_OUTPUT_LENGTH=15000.'),
    'recurring-context': ('O mesmo texto colado no começo de várias sessões', 'Passe-o para o CLAUDE.md do projeto.'),
    'low-worth-sessions': ('Sessões caras que renderam pouco', 'Interrompa cedo quando o caminho estiver errado.'),
    'context-heavy-sessions': ('Conversas compridas demais', 'Comece outra ao trocar de assunto: a conversa inteira é relida a cada pedido.'),
    'cost-outliers': ('Sessões muito mais caras que as outras', 'Divida a tarefa em partes, uma sessão para cada.'),
    'low-cache-hit-sessions': ('Sessões que pouco aproveitaram o cache', 'Evite trocar de modelo ou de ferramentas no meio da conversa.'),
    'fast-mode-background': ('Modo rápido ligado em agentes de fundo', 'Desligue o /fast antes de disparar trabalho longo.'),
    'long-context-premium': ('Pedidos na faixa mais cara de contexto', 'Comece outra conversa antes de ela crescer tanto.'),
}

_read: dict = {'at': 0.0, 'busy': False, 'places': {}}


def node() -> Path | None:
    """O CodeBurn pede Node 22 ou mais novo. O PATH do serviço não tem o nvm."""
    found = [f for f in HOME.glob('.nvm/versions/node/v*/bin/node') if int(f.parts[-3][1:].split('.')[0]) >= 22]
    found.sort(key=lambda f: [int(n) for n in f.parts[-3][1:].split('.')], reverse=True)
    return next((f for f in [*found, Path('/usr/local/bin/node'), Path('/usr/bin/node')] if f.exists()), None)


def report(env: dict) -> dict | None:
    program = node()
    if not program or not CLI.is_file():
        return None
    try:
        done = subprocess.run(['nice', '-n', '15', str(program), str(CLI), 'optimize', '--format', 'json', '--provider', 'claude', '--period', '30days'],
                              cwd=HOME, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300, env={**os.environ, **env})
        return summary(json.loads(done.stdout))
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError):
        return None


def summary(data: dict) -> dict:
    items = []
    for finding in sorted(data['findings'], key=lambda f: -(f.get('tokensSaved') or 0))[:SHOWN]:
        title, tip = TIPS.get(finding['id'], (str(finding['title'])[:120], ''))
        items.append({'title': title, 'tip': tip, 'tokens': int(finding.get('tokensSaved') or 0), 'measured': finding.get('basis') == 'measured'})
    total = data['summary']
    return {'sessions': int(total['sessions']), 'cost': float(total['periodCostUSD']), 'waste': float(total['potentialSavingsCostUSD']),
            'percent': float(total['potentialSavingsPercent']), 'items': items}


def update(now: float) -> None:
    try:
        places = {'WSL' if wsl.ON else 'Este computador': report({})}
        if home := wsl.home():
            places['Windows'] = report({'CLAUDE_CONFIG_DIR': str(home / '.claude'), 'CODEBURN_CACHE_DIR': str(HOME / '.cache/codeburn-windows')})
        good = {name: {**place, 'as_of': now} for name, place in places.items() if place and place['sessions']}
        _read['places'] = {**_read['places'], **good}
        if not good:
            _read['at'] = now - EVERY + RETRY
    finally:
        _read['busy'] = False


def waste(now: float) -> dict:
    """Última leitura por lugar. A próxima roda numa thread à parte: leva alguns segundos e não pode segurar a coleta."""
    if CLI.is_file() and not _read['busy'] and now - _read['at'] >= EVERY:
        _read.update(at=now, busy=True)
        threading.Thread(target=update, args=(now,), daemon=True).start()
    return _read['places']
