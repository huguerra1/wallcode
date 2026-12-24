"""Pull requests abertos seus e o estado dos testes deles, pelo `gh` já logado. Só leitura: a consulta é fixa e não tem `mutation`."""
import json
import os
import re
import subprocess
from pathlib import Path

import wsl
from dashboard import clean_text, timestamp

EVERY = 60  # segundos entre consultas
PROGRAMS = (Path('/usr/bin/gh'), Path('/usr/local/bin/gh'), Path.home() / '.local/bin/gh', Path('/home/linuxbrew/.linuxbrew/bin/gh'))
WINDOWS = Path('/mnt/c/Program Files/GitHub CLI/gh.exe')
QUERY = '''query { viewer { pullRequests(states: OPEN, first: 30, orderBy: {field: UPDATED_AT, direction: DESC}) { nodes {
  number title url isDraft updatedAt mergeable reviewDecision headRefOid repository { nameWithOwner }
  commits(last: 1) { nodes { commit { statusCheckRollup { state contexts(first: 100) { nodes {
    ... on CheckRun { name status conclusion } ... on StatusContext { context state } } } } } } }
} } } }'''
FAILED = ('FAILURE', 'ERROR', 'TIMED_OUT', 'CANCELLED', 'ACTION_REQUIRED', 'STARTUP_FAILURE')
RUNNING = ('PENDING', 'EXPECTED', 'QUEUED', 'IN_PROGRESS', 'WAITING', 'REQUESTED')
ORDER = {'failed': 0, 'running': 1, 'passed': 2, 'none': 3}

_read: dict = {'at': 0.0, 'rows': None}
_seen: dict[str, tuple[str, str]] = {}  # endereço do PR -> (commit, último resultado que já virou aviso ou já estava lá)


def ask() -> str:
    """Resposta do `gh`, do Linux ou só do Windows. Vazio se ele falta, está deslogado ou sem rede."""
    command = ('api', 'graphql', '-f', f'query={QUERY}')
    if program := next((p for p in PROGRAMS if p.exists()), None):
        try:
            done = subprocess.run([str(program), *command], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
                                  env={**os.environ, 'GH_PROMPT_DISABLED': '1'})
        except (OSError, subprocess.TimeoutExpired):
            done = None
        if done and done.stdout.strip():  # com uma organização fechada, ele sai com erro e mesmo assim manda o resto
            return done.stdout
    return wsl.run(str(WINDOWS), *command, timeout=20) if wsl.ON and WINDOWS.exists() else ''


def pull_request(node: dict) -> dict:
    """Uma linha do cartão. O resultado sai dos testes um a um, para dizer qual falhou."""
    commits = node['commits']['nodes']
    rollup = (commits[0]['commit'].get('statusCheckRollup') if commits else None) or {}
    checks = [(str(c.get('name') or c.get('context') or ''), str(c.get('conclusion') or c.get('state') or c.get('status') or '').upper())
              for c in (rollup.get('contexts') or {}).get('nodes') or [] if c]
    failed = [name for name, result in checks if result in FAILED]
    running = sum(result in RUNNING for _, result in checks)
    if failed or rollup.get('state') in ('FAILURE', 'ERROR'):
        state = 'failed'
    else:
        state = 'running' if running or rollup.get('state') in RUNNING else 'passed' if rollup else 'none'
    url = str(node['url'])
    if not re.match(r'https://', url):
        raise ValueError('endereço estranho')
    return {'url': url, 'number': int(node['number']), 'title': clean_text(node['title'])[:200], 'repo': str(node['repository']['nameWithOwner']),
            'commit': str(node.get('headRefOid') or ''), 'draft': bool(node.get('isDraft')), 'conflict': node.get('mergeable') == 'CONFLICTING',
            'review': {'APPROVED': 'approved', 'CHANGES_REQUESTED': 'changes'}.get(node.get('reviewDecision'), ''),
            'state': state, 'failed': [clean_text(name)[:80] for name in failed[:5]], 'checks': len(checks), 'updated_at': timestamp(node.get('updatedAt'))}


def pull_requests(now: float) -> dict | None:
    """Última leitura boa, refeita a cada minuto. None enquanto nenhuma deu certo."""
    if now - _read['at'] >= EVERY:
        _read['at'] = now
        try:
            nodes = json.loads(ask())['data']['viewer']['pullRequests']['nodes']
            rows = [pull_request(node) for node in nodes if node]
            _read['rows'] = {'as_of': now, 'items': sorted(rows, key=lambda r: (ORDER[r['state']], -(r['updated_at'] or 0)))}
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            pass  # sem gh, sem login ou sem rede: vale a anterior
    return _read['rows']


def news(rows: dict | None) -> list[tuple[str, str]]:
    """(título, texto) de cada PR cujos testes acabaram desde a última olhada. Na primeira, ninguém é novidade."""
    found = []
    for pr in rows['items'] if rows else []:
        before, current = _seen.get(pr['url']), (pr['commit'], pr['state'])
        if before == current:
            continue
        _seen[pr['url']] = current
        if before and pr['state'] in ('failed', 'passed'):
            text = f"{pr['repo'].split('/')[-1]} #{pr['number']} · {pr['title']}"
            found.append(('Testes do PR falharam' if pr['state'] == 'failed' else 'Testes do PR passaram',
                          text + (f"\n{', '.join(pr['failed'])}" if pr['failed'] else '')))
    return found
