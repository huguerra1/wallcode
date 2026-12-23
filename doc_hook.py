#!/usr/bin/env python3
"""Hook `Stop` do Claude Code: manda para o painel os .md que a sessão gerou (texto de PR, relatório, guia, rascunho).

Roda com `asyncRewake`: espera em segundo plano, com o terminal livre. Quando você pede ajuste na página, sai com código 2
e o Claude acorda com o seu comentário. Aprovação não passa por aqui: o Claude Code avisa ao agente que mensagem de hook
não é resposta sua. O "Aprovar e seguir" é digitado pelo painel no terminal da sessão (`painel.py`, `decide_doc`).
Sem documento, sem painel no ar ou com qualquer erro, sai calado.
Como ligar no ~/.claude/settings.json: README, seção "Aprovar documento pelo painel".
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parent))  # o hook roda com `python -I`, que não inclui esta pasta
from dashboard import clean_text, first_request, text_of, timestamp  # noqa: E402

URL = os.environ.get('PAINEL_DOCUMENTO_URL', 'ws://127.0.0.1:8787/documento')
CLAUDE_DIR = Path.home() / '.claude'
DOC_MAX = 50_000  # o mesmo limite do painel.py
DOCS_MAX = 10
RETRY, RETRIES = 3, 20  # o painel reiniciou: tenta de novo por 1 minuto
INTERNAL = ('README.MD', 'AGENTS.MD', 'CLAUDE.MD', 'GEMINI.MD', 'SKILL.MD', 'MEMORY.MD')
MENTION = re.compile(r'''"([^"\n]+\.md)"|'([^'\n]+\.md)'|`([^`\n]+\.md)`|([^\s"'`<>|;&()=\[\]]+\.md)\b''')


def mentions(text: str) -> list[str]:
    return [next(filter(None, found)) for found in MENTION.findall(text)]


def session(transcript, last_message: str) -> tuple[float | None, list[tuple[str, str]]]:
    """Hora do seu último pedido e os .md citados na sessão, cada um com a pasta em que o agente estava."""
    asked_at, found, folder = None, [], ''
    with open(transcript, errors='replace') as lines:
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict) or not isinstance(message := item.get('message'), dict):
                continue
            folder = item.get('cwd') or folder
            if item.get('type') == 'user' and first_request(item, clean_text(text_of(message))):
                asked_at = timestamp(item.get('timestamp')) or asked_at
            content = message.get('content')
            for part in content if item.get('type') == 'assistant' and isinstance(content, list) else []:
                if isinstance(part, dict) and part.get('type') == 'tool_use' and isinstance(args := part.get('input'), dict):
                    paths = [args.get('file_path')] if part.get('name') in ('Write', 'Edit') else mentions(str(args.get('command') or ''))
                    found += [(path, folder) for path in paths if isinstance(path, str) and path.endswith('.md')]
    return asked_at, found + [(path, folder) for path in mentions(last_message)]


def deliverable(path: Path) -> bool:
    """Entrega é o .md fora de repositório, ou ignorado por ele. Doc de repositório você revisa no git diff."""
    if path.is_relative_to(CLAUDE_DIR):
        return path.is_relative_to(CLAUDE_DIR / 'jobs')
    if {'.claude', 'prompts', 'node_modules', 'vendor'} & set(path.parts) or path.name.upper() in INTERNAL:
        return False
    try:  # 0: ignorado; 1: é do repositório; 128: não há repositório
        return subprocess.run(['git', '-C', str(path.parent), 'check-ignore', '-q', str(path)], capture_output=True, timeout=5).returncode != 1
    except (OSError, subprocess.TimeoutExpired):
        return True


def documents(event: dict) -> list[dict]:
    """Os documentos gravados desde o seu último pedido, na versão que está no disco agora."""
    asked_at, found = session(event['transcript_path'], str(event.get('last_assistant_message') or ''))
    if not asked_at:
        return []
    paths = {}
    for path, folder in found:
        try:
            path = Path(folder or event.get('cwd') or '/', Path(path).expanduser()).resolve()
            if path not in paths and path.is_file() and path.stat().st_mtime >= asked_at and deliverable(path):
                paths[path] = path.read_text(errors='replace')
        except (OSError, RuntimeError, ValueError):
            continue
    return [{'path': str(path), 'text': text[:DOC_MAX], 'truncated': len(text) > DOC_MAX}
            for path, text in list(paths.items())[-DOCS_MAX:] if text.strip()]


def alive(pid: str) -> bool:
    return not pid.isdigit() or Path('/proc', pid).exists()


def ask_painel(request: dict) -> list[dict]:
    """Espera a decisão de todos os documentos e devolve os ajustes pedidos."""
    pid, connected, failures = os.environ.get('CLAUDE_PID', ''), False, 0
    while alive(pid) and failures <= RETRIES:
        try:
            with connect(URL, open_timeout=2, proxy=None) as painel:
                painel.send(json.dumps(request, ensure_ascii=False))
                connected, failures = True, failures + 1  # conexão que cai logo em seguida também conta
                while alive(pid):
                    try:
                        return json.loads(painel.recv(timeout=5))['adjust']
                    except TimeoutError:
                        failures = 0
        except (OSError, WebSocketException):
            if not connected:
                return []  # painel fora do ar: segue a vida
            failures += 1
            time.sleep(RETRY)
    return []


def message(adjust: list[dict]) -> str:
    items = '\n\n'.join(f"{a['path']}:\n{a['comment']}" for a in adjust)
    return (f'Pedido de ajuste escrito no Wallcode, sobre o que você gerou:\n\n{items}\n\n'
            'Ajuste no mesmo arquivo e encerre a resposta: a versão nova volta para o painel. Isto é revisão do texto, não '
            'aprovação: não siga para o que depende dele (abrir PR, enviar, publicar).')


def main() -> int:
    if os.environ.get('CLAUDE_CODE_ENTRYPOINT', '').startswith('sdk'):
        return 0  # `claude -p`: não há ninguém esperando
    try:
        event = json.load(sys.stdin)
        docs = documents(event)
        adjust = ask_painel({'session_id': event['session_id'], 'cwd': event.get('cwd'), 'docs': docs}) if docs else []
        text = message(adjust) if adjust else ''
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    if text:
        print(text, file=sys.stderr)
    return 2 if text else 0


if __name__ == '__main__':
    sys.exit(main())
