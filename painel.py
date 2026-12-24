#!/usr/bin/env python3
"""Painel local dos agentes (Codex, Claude, Gemini/agy e Kiro): http://127.0.0.1:8787

Lê só o que já existe na máquina: processos (ps), logs do Codex, do Claude e do Kiro,
histórico do agy (~/.gemini/antigravity-cli), `ai-memory recent` e `git status` da pasta de cada agente.
Avisa no desktop quando um agente termina ou fica parado: pelo notify-send ou, no Windows, pela página aberta.

Uso: python3 painel.py            (servidor)
     python3 painel.py --once     (imprime o estado em JSON e sai)
"""

import base64
import contextlib
import hashlib
import json
import os
import queue
import re
import secrets
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from urllib.parse import unquote
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve
# O serviço usa -I; permite apenas os módulos locais desta pasta.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import desperdicio
import fundos
import github
import navegador
import revisao
import terminal
import wsl
from dashboard import History, clean_text, decorate, first_request, folder_name, short, text_of, timestamp
from fundos import image_type

PORT = 8787
INDEX = Path(__file__).with_name('index.html')
STATIC_DIR = Path(__file__).with_name('static')
STATIC = {'/static/xterm.js': 'text/javascript; charset=utf-8', '/static/addon-fit.js': 'text/javascript; charset=utf-8',
          '/static/xterm.css': 'text/css; charset=utf-8'}  # só estes arquivos saem da pasta
REFRESH = 5  # segundos entre coletas
STALL = 300  # rodando sem atividade há mais que isso = parado
WINDOW_H = 12  # agentes terminados aparecem por este tempo
HISTORY_DAYS = 7  # conversas do Windows que entram no histórico (o mesmo prazo do History)
HOME = Path.home()
CODEX_SESSIONS = HOME / '.codex' / 'sessions'
AGY_DIR = HOME / '.gemini' / 'antigravity-cli'
CLAUDE_DIR = HOME / '.claude'
KIRO_DIR = HOME / '.kiro'
MEMORY_PREFIX = os.environ.get('PAINEL_MEMORIA_PREFIXO', '')
AI_MEMORY = HOME / '.local' / 'lib' / 'ai-memory' / 'ai-memory'
AGY = HOME / '.local' / 'bin' / 'agy'  # caminho completo: o PATH do serviço systemd não tem ~/.local/bin
WIN_AGY = Path('AppData', 'Local', 'agy', 'bin', 'agy.exe')  # estes também, na pasta do usuário do Windows
WIN_AGY_DIR = Path('.gemini', 'antigravity-cli')
WIN_GEMINI = WIN_AGY_DIR / 'conversation_summaries.db'
WIN_CODEX = Path('.codex', 'sessions')
WIN_CODEX_EXE = Path('AppData', 'Local', 'OpenAI', 'Codex', 'bin')  # dentro, uma pasta por versão
WIN_QUIET = 1800  # segundos sem gravar nada até dar por encerrada uma sessão do Windows que ficou sem conclusão
CODEX_EVERY = 30  # segundos entre leituras de uma sessão do Codex do Windows: há arquivos de mais de 100 MB
WIN_MEMORY = Path('AppData', 'Local', 'Programs', 'ai-memory', 'ai-memory.exe')  # na pasta do usuário do Windows
MAIL_EVERY = 300  # segundos entre leituras dos recados: são duas consultas por projeto
MAIL_PROJECTS = 10
KIRO_CLI = HOME / '.local' / 'bin' / 'kiro-cli'
PROC_DIR = Path('/proc')
PLAN_MAX = 50_000  # caracteres de um plano do Claude
COMMENT_MAX = 20_000  # caracteres do comentário que volta para o Claude
DOCS_MAX = 10  # documentos de uma resposta do Claude (o mesmo limite do doc_hook.py)
DOCS_SEEN_MAX = 500  # versões de documento lembradas, para não mostrar a mesma duas vezes
PAGE_GRACE = 30  # segundos sem página aberta até devolver o plano para o terminal
RESUME_MODES = ('default', 'acceptEdits', 'auto', 'dontAsk', 'bypassPermissions')
STEP_AGENTS = ('Claude', 'Codex', 'Gemini')  # quem manda passo de teste guiado (Claude pelo hook, os outros pela MCP)
STEP_MAX = 4_000  # caracteres de um passo
STEP_LOG_MAX = 20  # passos respondidos guardados por sessão
STEP_LOG_TTL = 12 * 3600  # sessão sem passo novo há mais que isso sai da lista
PRINTS = HOME / '.cache' / 'wallcode' / 'prints'  # prints colados no "Deu errado"; o agente abre pelo caminho
PRINTS_MAX = 4  # imagens por resposta (o mesmo limite do index.html)
PRINT_BYTES = 4 * 1024 * 1024  # tamanho de cada imagem (o mesmo limite do index.html)
PRINTS_TTL = 24 * 3600  # print mais velho que isso é apagado quando chega um novo
SAID_MAX = 4_000  # caracteres do que o agente disse desde a sua última resposta
NOTICES_MAX = 5  # avisos guardados para a página mostrar no Windows

_cache: dict[str, tuple[float, dict, float]] = {}  # sessão do Codex -> (mtime, resumo, quando foi lida)
_state: dict = {'agents': [], 'updated': None}
_state_changed = threading.Condition()  # também protege _plans, _steps, _step_log, _notices, _plans_version e _pages
_plans: dict[str, dict] = {}  # id -> plano (plan_hook.py), comando (freio_hook.py, 'command') ou documento (doc_hook.py, 'doc') esperando a decisão na página
_docs_seen: dict[tuple[str, str], str] = {}  # (sessão, caminho) -> resumo da última versão de um .md mostrada na página
_docs_approved: dict[str, list[str]] = {}  # sessão -> documentos com "Aprovar e seguir", até o aviso entrar no terminal
_steps: dict[str, dict] = {}  # id -> passo de teste guiado esperando a resposta na página
_step_log: dict[str, dict] = {}  # sessão -> agente, projeto e passos já respondidos ("Passos desta sessão")
_notices: list[dict] = []  # últimos avisos; só no WSL, onde quem mostra é a página
_plans_version = 0  # muda quando planos, passos ou avisos mudam
_pages = 0  # páginas do painel conectadas
_browser = navegador.Chrome(PORT)
_wallpapers = fundos.gallery()
STARTED = time.time_ns()  # painel reiniciado também é página nova: os arquivos que ela carregou podem ser de antes
_terminals: list[dict] = []  # terminais abertos no tmux do painel, sem o número do processo
_last_status: dict[str, str] = {}
_last_agents: dict[str, dict] = {}


def sh(*args: str, cwd: str | None = None, timeout: int = 10) -> str:
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def processes() -> list[dict]:
    out = []
    for line in sh('ps', '-eo', 'pid=,ppid=,etimes=,comm=,args=').splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        pid, parent, etimes, comm, args = parts
        if comm not in ('codex', 'claude', 'agy', 'gemini', 'kiro-cli', 'node', 'nodejs', 'MainThread', 'bun'):
            continue
        proc = PROC_DIR / pid
        try:
            argv = proc.joinpath('cmdline').read_bytes().decode(errors='replace').strip('\0').split('\0')
        except OSError:
            try:
                argv = shlex.split(args)
            except ValueError:
                continue
        wrapper = comm in ('node', 'nodejs', 'MainThread', 'bun')
        command = argv[1] if wrapper and len(argv) > 1 else argv[0]
        name = Path(command).name
        if name in ('codex', 'codex.js') or (wrapper and '/@openai/codex/' in command):
            kind = 'codex'
        elif comm == 'claude' or name in ('claude', 'claude.js') or (wrapper and '/@anthropic-ai/claude-code/' in command):
            kind = 'claude'
        elif name in ('agy', 'gemini', 'gemini.js') or (wrapper and '/@google/gemini-cli/' in command):
            kind = 'agy' if name == 'agy' else 'gemini'
        elif name == 'kiro-cli':  # os filhos bun/node do Kiro caem no else
            kind = 'kiro'
        else:
            continue
        options = argv[2:] if wrapper else argv[1:]
        server = kind == 'codex' and 'app-server' in options
        if any(arg in ('mcp', 'mcp-server') for arg in options[:1]) or (server and 'daemon' in options):
            continue
        if kind in ('agy', 'gemini') and any(
            arg == '--prompt=/quota' or (arg in ('-p', '--prompt') and options[i + 1:i + 2] == ['/quota'])
            for i, arg in enumerate(options)
        ):  # a consulta do próprio painel não é agente
            continue
        try:
            cwd = str(proc.joinpath('cwd').readlink())
        except OSError:
            cwd = None
        session_id = None
        for i, arg in enumerate(options):
            if arg in ('-C', '--cd') and i + 1 < len(options):
                cwd = os.path.abspath(os.path.join(cwd or '.', options[i + 1]))
            elif arg.startswith('--cd='):
                cwd = os.path.abspath(os.path.join(cwd or '.', arg.partition('=')[2]))
            elif arg in ('resume', '--resume', '--session-id') and i + 1 < len(options):
                if re.fullmatch(r'[\da-fA-F-]{36}', options[i + 1]):
                    session_id = options[i + 1]
        logs = []
        if kind == 'codex':
            try:
                for fd in proc.joinpath('fd').iterdir():
                    try:
                        target = str(fd.readlink())
                        if target.startswith(str(CODEX_SESSIONS) + '/') and target.endswith('.jsonl'):
                            logs.append(target)
                    except OSError:
                        pass
            except OSError:
                pass
        out.append({'pid': int(pid), 'parent': int(parent), 'age': int(etimes), 'kind': kind,
                    'dir': cwd, 'server': server, 'shared': server and '--listen' in options, 'logs': logs, 'session_id': session_id, 'wrapper': wrapper})
    # Retira só o lançador Node do mesmo agente; duas sessões na mesma pasta ficam separadas.
    return [p for p in out if not p['wrapper'] or not any(
        child['parent'] == p['pid'] and child['kind'] == p['kind'] for child in out
    )]


def git_changes(path: str | None) -> list[str]:
    if not path or not os.path.isdir(path):
        return []
    lines = sh('git', 'status', '--porcelain', cwd=path).splitlines()
    return [l[3:] for l in lines if 'node_modules' not in l]


def last_step(call: dict) -> str:
    raw = call.get('input') or call.get('arguments') or ''
    edited = re.findall(r'\*\*\* (?:Update|Add|Delete) File: ([^\s\\"]+)', raw)
    if edited:
        return 'editando ' + ', '.join(Path(f).name for f in edited[:3])
    cmd = re.search(r'cmd:\s*"((?:[^"\\]|\\.)*)"', raw)
    if cmd:
        try:
            return json.loads(f'"{cmd.group(1)}"')[:160]
        except json.JSONDecodeError:
            return cmd.group(1)[:160]
    if 'write_stdin' in raw:
        return 'esperando a saída de um comando'
    return raw[:160]


def codex_session(path: Path, every: int = 0) -> dict | None:
    """Resumo de uma sessão do Codex. `every`: segundos em que a última leitura vale mesmo com o arquivo já mexido."""
    mtime = path.stat().st_mtime
    cached = _cache.get(str(path))
    if cached and (cached[0] == mtime or time.monotonic() - cached[2] < every):
        return cached[1]
    meta, prompt, first, step, final, steps, active = {}, '', '', '', '', 0, False
    task, completed = {'started_at': None, 'finished_at': None, 'waiting': False}, []
    try:
        with path.open() as f:
            for line in f:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                payload = item.get('payload', {})
                if item.get('type') == 'session_meta':
                    meta = payload
                elif item.get('type') == 'event_msg':
                    if payload.get('type') in ('task_started', 'turn_started'):
                        active, final = True, ''
                        task = {'started_at': timestamp(item.get('timestamp')), 'finished_at': None, 'waiting': False}
                    elif payload.get('type') in ('task_complete', 'turn_complete'):
                        active = False
                        final = payload.get('last_agent_message') or final
                        task['finished_at'] = timestamp(item.get('timestamp'))
                        task['waiting'] = False
                        if task['finished_at'] and final:
                            completed.append({**task, 'prompt': prompt, 'final': final[:4000]})
                    elif payload.get('type') in ('turn_aborted', 'task_aborted'):
                        active = False
                elif item.get('type') == 'response_item':
                    if payload.get('role') == 'user' and (text := clean_text(text_of(payload))):
                        prompt, first = text, first or text
                        active, final = True, ''
                        task = {'started_at': timestamp(item.get('timestamp')), 'finished_at': None, 'waiting': False}
                    elif payload.get('role') == 'assistant' and payload.get('phase') != 'commentary':
                        final = text_of(payload) or final
                        if payload.get('phase') in ('final', 'final_answer'):
                            active = False
                            task['finished_at'] = timestamp(item.get('timestamp'))
                    elif payload.get('type') in ('custom_tool_call', 'function_call', 'local_shell_call'):
                        step, steps = last_step(payload), steps + 1
                        task['waiting'] = payload.get('name', '').split('.')[-1] in ('request_user_input', 'request_user_input_async', 'AskUserQuestion')
                    elif payload.get('type') in ('function_call_output', 'custom_tool_call_output'):
                        task['waiting'] = False
    except OSError:
        return None
    if not meta.get('id') or not meta.get('timestamp'):
        return None
    started = datetime.fromisoformat(meta['timestamp'].replace('Z', '+00:00')).timestamp()
    info = {'dir': meta.get('cwd'), 'started': started, 'mtime': mtime, 'prompt': prompt, 'first': first,
            'step': step, 'final': final, 'steps': steps, 'id': meta.get('id'),
            'active': active, 'path': str(path), 'task': {**task, 'active': active}, 'completed': completed[-300:]}
    _cache[str(path)] = (mtime, info, time.monotonic())
    return info


def codex_agents(procs: list[dict], now: float) -> list[dict]:
    days = {(datetime.now() - timedelta(days=d)).strftime('%Y/%m/%d') for d in (0, 1)}
    paths = {Path(log) for p in procs if p['kind'] == 'codex' for log in p.get('logs', [])}
    opened = {str(path) for path in paths}
    for day in days:
        folder = CODEX_SESSIONS / day
        if folder.is_dir():
            paths.update(folder.glob('*.jsonl'))
    sessions = []
    for path in paths:
        try:
            if (str(path) in opened or now - path.stat().st_mtime < WINDOW_H * 3600) and (s := codex_session(path)):
                sessions.append(s)
        except (OSError, ValueError):
            continue
    running = [p for p in procs if p['kind'] == 'codex']
    agents, used = [], set()

    def born_in_terminal(s: dict) -> bool:
        return any(not p.get('server') and not p.get('logs') and not p.get('session_id')
                   and p['dir'] == s['dir'] and now - p['age'] - 5 <= s['started'] for p in running)

    # Com duas conversas na mesma pasta, o terminal fica com a que começou nele, não com a última que gravou algo.
    for s in sorted(sessions, key=lambda s: (not born_in_terminal(s), -s['mtime'])):
        proc = next((p for p in running if s['path'] in p.get('logs', []) or p.get('session_id') == s['id']), None)
        # O Codex novo guarda as conversas do terminal num serviço compartilhado: o log aberto é dele, a tela é outro processo.
        shared = proc if proc and proc.get('shared') else None
        if not proc or shared:
            proc = next((p for p in running if p['pid'] not in used and not p.get('server')
                         and not p.get('logs') and not p.get('session_id')
                         and p['dir'] == s['dir'] and now - p['age'] - 60 <= s['mtime']), shared)
        if proc:
            used.add(proc['pid'])
        idle = max(0, now - s['mtime'])
        if proc:
            status = 'parado' if idle > STALL or not s['active'] else 'trabalhando'
        else:
            status = 'terminou' if s['final'] else 'interrompido'
        agents.append({'key': f"codex:{s['id']}", 'session_key': f"codex:{s['id']}", 'kind': 'Codex', 'dir': s['dir'], 'status': status, 'started': s['started'],
                       'age': int((now if proc else s['mtime']) - s['started']), 'idle': int(idle),
                       'prompt': s['prompt'][:400], 'first': s['first'][:400], 'step': s['step'], 'steps': s['steps'],
                       'final': s['final'][:4000], 'task': s['task'], 'completed': s['completed'], 'files': git_changes(s['dir']) if proc else [],
                       'pid': proc['pid'] if proc else None, 'detached': proc is not None and proc is shared})
    for p in running:  # processo sem sessão ainda: foi o caso do stdin aberto
        if p['pid'] in used or p.get('server'):
            continue
        status = 'parado' if p['age'] > STALL else 'trabalhando'
        agents.append({'key': f"codex:pid{p['pid']}", 'kind': 'Codex', 'dir': p['dir'], 'status': status,
                       'age': p['age'], 'idle': p['age'], 'prompt': '(ainda sem sessão no log)', 'step': '',
                       'steps': 0, 'final': '', 'files': git_changes(p['dir']), 'pid': p['pid']})
    return agents


_claude_sessions: dict[str, tuple[float, dict]] = {}
DELEGATE = re.compile(r'''\b(codex)(?:\.exe)?["']?\s[^|;&\n]*?\bexec\b|\b(agy)(?:\.exe)?["']?\s[^|;&\n]*?(?<!\S)(?:-p|--print|--prompt)\b''')  # Claude abrindo outro agente pelo terminal


def plan_file(path) -> str:
    """Texto do arquivo de plano: o Claude grava o plano em disco antes de chamar o ExitPlanMode."""
    if not str(path or '').endswith('.md'):
        return ''
    try:
        with open(path, errors='replace') as stream:
            return stream.read(PLAN_MAX)
    except OSError:
        return ''


def claude_session(path: Path) -> dict:
    mtime = path.stat().st_mtime
    cached = _claude_sessions.get(str(path))
    if cached and cached[0] == mtime:
        return cached[1]
    info = {'prompt': '', 'first': '', 'last': '', 'asked_at': None, 'step': '', 'steps': 0, 'active': False, 'mtime': mtime,
            'final': '', 'completed': [], 'task': {'started_at': None, 'finished_at': None, 'waiting': False}}
    said, asked = [], set()  # textos do agente desde a sua última resposta; ids das perguntas que ele fez
    with path.open(errors='replace') as lines:
        for line in lines:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            info['cwd'] = info.get('cwd') or item.get('cwd')
            message = item.get('message', {})
            if not isinstance(message, dict):
                continue
            if item.get('type') == 'user' and (text := clean_text(text_of(message))):
                info.update(prompt=text, active=True, final='')
                if asked_for := first_request(item, text)[:400]:
                    info.update(first=info['first'] or asked_for, last=asked_for, asked_at=timestamp(item.get('timestamp')))
                info['task'] = {'started_at': timestamp(item.get('timestamp')), 'finished_at': None, 'waiting': False}
                said.clear()
            elif item.get('type') == 'user' and isinstance(message.get('content'), list):
                if any(isinstance(part, dict) and part.get('type') == 'tool_result' for part in message['content']):
                    info['task']['waiting'] = False
                if any(isinstance(part, dict) and part.get('tool_use_id') in asked for part in message['content']):
                    said.clear()
                plan = info.get('plan')
                for part in message['content'] if plan else []:
                    if isinstance(part, dict) and part.get('type') == 'tool_result' and part.get('tool_use_id') == plan['id']:
                        plan['status'] = 'recusado' if part.get('is_error') else 'aprovado'
                        result = item.get('toolUseResult')
                        if isinstance(result, dict) and result.get('plan'):
                            plan['text'] = str(result['plan'])[:PLAN_MAX]
            elif item.get('type') == 'attachment' and isinstance(item.get('attachment'), dict):
                info['plan_path'] = item['attachment'].get('planFilePath') or info.get('plan_path')
            elif item.get('type') == 'assistant':
                content = message.get('content', [])
                if (text := text_of(message)):
                    said.append(text)
                for part in content if isinstance(content, list) else []:
                    if isinstance(part, dict) and part.get('type') == 'tool_use':
                        args = part.get('input') or {}
                        if part.get('name') == 'AskUserQuestion':
                            asked.add(part.get('id'))
                        info['step'] = str(args.get('command') or f"{part.get('name', '')} {args.get('file_path', '')}").strip()[:160]
                        info['steps'] += 1
                        info['active'] = True
                        if (call := DELEGATE.search(str(args.get('command') or ''))) and (when := timestamp(item.get('timestamp'))):
                            info['delegations'] = [*info.get('delegations', []), {'kind': 'Codex' if call.group(1) == 'codex' else 'Gemini', 'at': when,
                                                                                  'dir': item.get('cwd'), 'command': str(args['command'])[:2000]}][-50:]
                        info['task']['waiting'] = part.get('name') in ('AskUserQuestion', 'ExitPlanMode')
                        if part.get('name') == 'ExitPlanMode':
                            text = args.get('plan') or plan_file(args.get('planFilePath') or info.get('plan_path'))
                            info['plan'] = {'id': part.get('id'), 'status': 'aguardando', 'text': str(text)[:PLAN_MAX],
                                            'at': timestamp(item.get('timestamp'))}
                if message.get('stop_reason') == 'end_turn' and text_of(message):
                    info['active'] = False
                    info['final'] = text_of(message)[:4000]
                    info['task']['finished_at'] = timestamp(item.get('timestamp'))
            elif item.get('type') == 'system' and item.get('subtype') == 'turn_duration':
                info['active'] = False
                info['task']['finished_at'] = timestamp(item.get('timestamp'))
                info['task']['waiting'] = False
                if info['task']['finished_at'] and info['final']:
                    info['completed'].append({**info['task'], 'prompt': info['prompt'], 'final': info['final']})
    info['completed'] = info['completed'][-300:]
    info['said'] = '\n\n'.join(said)[-SAID_MAX:]
    _claude_sessions[str(path)] = (mtime, info)
    return info


def claude_row(pid: int, age: int, folder: str | None, session_id: str | None, registry: dict, info: dict, now: float) -> dict:
    """Linha de uma sessão aberta do Claude: `registry` é o sessions/<pid>.json dele, e `info`, o resumo da conversa."""
    idle = max(0, now - info.get('mtime', now - age))
    active = info.get('active', age <= STALL)
    if registry.get('status') == 'idle':
        active = False
    elif registry.get('status') in ('working', 'running', 'busy'):
        active = True
    return {'key': f'claude:{pid}', 'session_key': f'claude:{session_id}' if session_id else f'claude:{pid}', 'kind': 'Claude', 'dir': folder,
            'status': 'trabalhando' if active and idle <= STALL else 'parado',
            'age': age, 'idle': int(idle), 'prompt': info.get('prompt', '(ainda sem sessão no log)')[:400], 'first': info.get('first', ''), 'last': short(info.get('last', '')), 'asked_at': info.get('asked_at'),
            'step': info.get('step', ''), 'steps': info.get('steps', 0), 'final': info.get('final', ''),
            'task': {**info.get('task', {}), 'active': active, 'waiting': registry.get('status') in ('waiting', 'waiting_permission', 'permission', 'waiting_input') or info.get('task', {}).get('waiting', False)},
            'completed': info.get('completed', []), 'plan': info.get('plan'), 'said': info.get('said', ''), 'files': [], 'pid': pid, 'delegations': info.get('delegations', [])}


def claude_agents(procs: list[dict], now: float) -> list[dict]:
    agents, used = [], set()
    for p in procs:
        if p['kind'] != 'claude':
            continue
        try:
            registry = json.loads((CLAUDE_DIR / 'sessions' / f"{p['pid']}.json").read_text())
            if registry.get('pid') != p['pid']:
                registry = {}
        except (OSError, json.JSONDecodeError):
            registry = {}
        folder = registry.get('cwd') or p['dir']
        session_id = registry.get('sessionId') or p.get('session_id')
        project = CLAUDE_DIR / 'projects' / re.sub(r'[^a-zA-Z0-9]', '-', folder or '')
        candidates = list((CLAUDE_DIR / 'projects').glob(f'*/{session_id}.jsonl')) if session_id else list(project.glob('*.jsonl'))
        info = {}
        for path in sorted(candidates, key=lambda f: f.stat().st_mtime, reverse=True):
            if str(path) in used or (not session_id and path.stat().st_mtime < now - p['age'] - 60):
                continue
            try:
                info = claude_session(path)
            except (OSError, ValueError):
                continue
            used.add(str(path))
            break
        agents.append({**claude_row(p['pid'], p['age'], folder, session_id, registry, info, now), 'files': git_changes(folder)})
    return agents


def windows_claude_agents(now: float) -> list[dict]:
    """Sessões do Claude abertas no próprio Windows, fora do WSL. O `ps` não as vê: valem o registro delas e a lista de processos de lá."""
    home = wsl.home()
    if not home:
        return []
    folder, agents = home / '.claude', []
    try:
        files = list((folder / 'sessions').glob('*.json'))
    except OSError:
        return []
    for file in files:
        try:
            registry = json.loads(file.read_text(errors='replace'))
            pid, session_id = int(registry['pid']), str(registry['sessionId'])
            age = max(0, int(now - registry['startedAt'] / 1000))
            if pid not in wsl.agent_pids('claude.exe') or not re.fullmatch(r'[\w-]+', session_id):
                continue  # arquivo que sobrou de uma sessão já fechada
            log = next((folder / 'projects').glob(f'*/{session_id}.jsonl'), None)
            info = claude_session(log) if log else {}
        except (OSError, ValueError, KeyError, TypeError):
            continue
        # O número do processo é do Windows e pode repetir um do Linux: vira texto, para ninguém confundir os dois.
        agents.append({**claude_row(pid, age, registry.get('cwd'), session_id, registry, info, now),
                       'key': f'claude:win{pid}', 'pid': f'{pid} (Windows)', 'windows': True})
    return agents + claude_subagents(now, folder, {'windows': True})


def windows_claude_closed(now: float) -> list[dict]:
    """Conversas recentes do Claude do Windows, para o histórico: quase todas terminaram com o painel desligado."""
    home = wsl.home()
    sessions = []
    try:
        files = list((home / '.claude' / 'projects').glob('*/*.jsonl')) if home else []
    except OSError:
        return []
    for file in files:
        try:
            if now - file.stat().st_mtime >= HISTORY_DAYS * 86400:
                continue
            info = claude_session(file)
        except (OSError, ValueError):
            continue
        sessions.append({'key': f'claude:{file.stem}', 'session_key': f'claude:{file.stem}', 'kind': 'Claude', 'dir': info.get('cwd'),
                         'status': 'terminou', 'age': 0, 'idle': 0, 'steps': info['steps'], 'files': [], 'pid': None,
                         'completed': info['completed'], 'windows': True})
    return sessions


def windows_codex(now: float) -> list[dict]:
    """Sessões do Codex do Windows. Os arquivos antigos ele compacta (`.zst`), e o Python daqui não os abre: ficam de fora."""
    home = wsl.home()
    try:
        files = list((home / WIN_CODEX).glob('*/*/*/*.jsonl')) if home else []
    except OSError:
        files = []
    agents = []
    for file in files:
        try:
            s = codex_session(file, CODEX_EVERY) if now - file.stat().st_mtime < HISTORY_DAYS * 86400 else None
        except (OSError, ValueError):
            s = (_cache.get(str(file)) or (0, None))[1]  # o Windows negou a leitura agora: vale a anterior, ou a sessão sumiria e viraria aviso
        if not s or not s['prompt']:
            continue
        agents.append({'key': f"codex:{s['id']}", 'session_key': f"codex:{s['id']}", 'kind': 'Codex', 'dir': s['dir'],
                       **windows_status('codex.exe', s['active'], s['mtime'], bool(s['final']), now), 'age': int(s['mtime'] - s['started']),
                       'prompt': s['prompt'][:400], 'first': s['first'][:400], 'step': s['step'], 'steps': s['steps'], 'final': s['final'][:4000],
                       'started': s['started'], 'task': s['task'], 'completed': s['completed'], 'files': [], 'pid': None, 'windows': True})
    return agents


def windows_status(program: str, active: bool, changed: float, done: bool, now: float) -> dict:
    """Estado de uma sessão do Windows pelo registro dela: do WSL não dá para saber qual processo é de qual sessão."""
    idle = max(0, now - changed)
    if active and idle < WIN_QUIET and wsl.agent_pids(program):
        return {'status': 'trabalhando' if idle <= STALL else 'parado', 'idle': int(idle)}
    return {'status': 'terminou' if done else 'interrompido', 'idle': int(idle)}


_win_gemini: dict = {'sig': None, 'rows': []}


def gemini_rows(path: Path) -> list[tuple]:
    """Conversas do agy do Windows. O banco é dele e pode estar em uso: quem é aberta é uma cópia."""
    parts = [f for f in (path, path.with_name(path.name + '-wal')) if f.exists()]
    sig = [(f.stat().st_mtime, f.stat().st_size) for f in parts]
    if sig != _win_gemini['sig']:
        with tempfile.TemporaryDirectory(prefix='wallcode-') as folder:
            for file in parts:
                shutil.copyfile(file, Path(folder) / file.name)
            with contextlib.closing(sqlite3.connect(Path(folder) / path.name)) as base:
                rows = base.execute('SELECT conversation_id, title, preview, step_count, last_user_input_time, last_modified_time, workspace_uris, status, killed '
                                    'FROM conversation_summaries ORDER BY last_modified_time DESC LIMIT 100').fetchall()
        _win_gemini.update(sig=sig, rows=rows)
    return _win_gemini['rows']


def windows_gemini(now: float) -> list[dict]:
    """Conversas do Gemini (agy) do Windows. O banco guarda pedido, pasta e horário, mas não o resumo da resposta."""
    home = wsl.home()
    try:
        rows = gemini_rows(home / WIN_GEMINI) if home else []
    except (OSError, sqlite3.Error):
        rows = _win_gemini['rows']  # banco ocupado: vale a leitura anterior
    agents = []
    for key, title, preview, steps, asked, changed, places, state, killed in rows:
        changed, asked = timestamp(changed), timestamp(asked)
        if not changed or now - changed >= HISTORY_DAYS * 86400:
            continue
        try:
            place = unquote(str(json.loads(places)[0]))
        except (ValueError, TypeError, IndexError, KeyError):
            place = ''
        folder = re.sub(r'^file:///', '', place).replace('/', '\\') if re.match(r'file:///[A-Za-z]:', place) else None
        started = asked if asked and 0 <= changed - asked < 86400 else changed
        prompt = clean_text(title or preview)[:400]
        active = not killed and 'IDLE' not in str(state or 'IDLE')
        status = windows_status('agy.exe', active, changed, not killed, now)
        end = None if status['status'] in ('trabalhando', 'parado') else changed
        task = {'started_at': started, 'finished_at': end, 'waiting': False}
        agents.append({'key': f'gemini:{key}', 'session_key': f'gemini:{key}', 'kind': 'Gemini', 'dir': folder, **status, 'age': int(changed - started),
                       'prompt': prompt, 'step': '', 'steps': steps or 0, 'final': '', 'started': started, 'task': {**task, 'active': active},
                       'completed': [{**task, 'prompt': prompt, 'final': ''}] if end and not killed else [], 'files': [], 'pid': None, 'windows': True})
    return agents


def mark_delegated(agents: list[dict]) -> None:
    """Liga a sessão do Codex ou do Gemini ao Claude que a abriu por linha de comando, na mesma pasta e no mesmo minuto."""
    calls = [(call, a) for a in agents if a['kind'] == 'Claude' and a.get('session_key') for call in a.get('delegations') or []]
    for agent in agents:
        born, name = agent.get('started'), folder_name(agent.get('dir'))
        if agent['kind'] == 'Claude' or agent.get('parent') or not born or not name:
            continue
        near = [(abs(born - call['at']), a['session_key']) for call, a in calls if call['kind'] == agent['kind'] and -5 <= born - call['at'] <= 60
                and (call['dir'] == agent['dir'] or re.search(rf'(?<![\w.-]){re.escape(name)}(?![\w.-])', call['command']))]
        if near:
            agent['parent'] = min(near)[1]


_kiro_sessions: dict[str, tuple[float, dict]] = {}


def kiro_session(path: Path) -> dict:
    """messages.jsonl do Kiro CLI: user abre a tarefa, turn_end fecha, o último Say do turno é o resumo."""
    mtime = path.stat().st_mtime
    cached = _kiro_sessions.get(str(path))
    if cached and cached[0] == mtime:
        return cached[1]
    info = {'prompt': '', 'step': '', 'steps': 0, 'active': False, 'mtime': mtime, 'final': '', 'id': path.parent.name,
            'completed': [], 'task': {'started_at': None, 'finished_at': None, 'waiting': False}}
    said = ''
    with path.open(errors='replace') as lines:
        for line in lines:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            payload = item.get('payload')
            if not isinstance(payload, dict):
                continue
            kind, when = payload.get('type'), timestamp(item.get('timestamp'))
            raw = text_of(payload) if kind == 'user' else ''
            # mensagem enviada com o agente trabalhando chega embrulhada em [LIVE STEERING ...]
            if (steer := re.search(r'<user_message[^>]*>(.*?)</user_message>', raw, re.S)):
                raw = steer.group(1)
            if kind == 'user' and (text := clean_text(raw)):
                info.update(prompt=text, active=True, final='')
                info['task'] = {'started_at': when, 'finished_at': None, 'waiting': False}
                said = ''
            elif kind == 'tool_call':
                args = payload.get('args') if isinstance(payload.get('args'), dict) else {}
                info['step'] = str(args.get('command') or f"{payload.get('toolName', '')} {args.get('path', '')}").strip()[:160]
                info['steps'] += 1
            elif kind in ('pending_interaction', 'interaction_resolved'):
                info['task']['waiting'] = kind == 'pending_interaction'
            elif kind == 'assistant' and payload.get('operationType') == 'Say':
                said = text_of(payload) or said
            elif kind == 'turn_end':
                info['active'] = False
                info['final'] = said[:4000]
                info['task'].update(finished_at=when, waiting=False)
                if when and said and payload.get('stopReason') == 'end_turn':
                    info['completed'].append({**info['task'], 'prompt': info['prompt'], 'final': info['final']})
    info['completed'] = info['completed'][-300:]
    _kiro_sessions[str(path)] = (mtime, info)
    return info


def kiro_owner(session: Path) -> int | None:
    """`kiro-cli` dono da sessão: o `.lock` guarda o pid do filho bun (ou do próprio kiro-cli)."""
    try:
        pid = int(json.loads(session.joinpath('.lock').read_text())['pid'])
    except (OSError, ValueError, KeyError, TypeError):
        return None  # sem .lock: sessão fechada
    try:
        status = PROC_DIR.joinpath(str(pid), 'status').read_text()
        parent = int(re.search(r'^PPid:\s*(\d+)', status, re.M).group(1))
        bun = PROC_DIR.joinpath(str(pid), 'comm').read_text().strip() == 'bun'
    except (OSError, AttributeError, ValueError):
        return pid
    return parent if bun else pid


def kiro_lock_alive(session: Path) -> bool:
    """O pid do `.lock` ainda existe e é o mesmo processo (linux_start_ticks evita pid reutilizado)."""
    try:
        lock = json.loads(session.joinpath('.lock').read_text())
        proc = PROC_DIR / str(int(lock['pid']))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if not proc.is_dir():
        return False
    try:
        ticks = proc.joinpath('stat').read_text().rpartition(')')[2].split()[19]
    except (OSError, IndexError):
        return True
    return not lock.get('linux_start_ticks') or str(lock['linux_start_ticks']) == ticks


def kiro_agents(procs: list[dict], now: float) -> list[dict]:
    """Parte das sessões em disco, como o Codex: delegações em paralelo e já terminadas continuam visíveis."""
    running = [p for p in procs if p['kind'] == 'kiro']
    # O Kiro guarda as sessões em ~/.kiro/sessions/<sha256(pasta)[:16]>/sess_*/.
    paths = []
    for path in (KIRO_DIR / 'sessions').glob('*/sess_*/messages.jsonl'):
        try:
            if now - path.stat().st_mtime < WINDOW_H * 3600 or kiro_lock_alive(path.parent):
                paths.append(path)
        except OSError:
            continue
    paths.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    live = {f: kiro_lock_alive(f.parent) for f in paths}
    owners = {f: kiro_owner(f.parent) if live[f] else None for f in paths}
    attached: dict[Path, dict] = {}
    for p in running:
        folder = KIRO_DIR / 'sessions' / hashlib.sha256((p['dir'] or '').encode()).hexdigest()[:16]
        mine = [f for f in paths if owners[f] == p['pid'] and f not in attached]
        # sem .lock deste processo, cai na sessão mais recente da pasta que nenhum Kiro vivo segura
        mine = mine or [f for f in paths if f.parent.parent == folder and not live[f] and f not in attached
                        and f.stat().st_mtime >= now - p['age'] - 60]
        if mine:
            attached[mine[0]] = p
    agents, used = [], set()
    for path in paths:
        try:
            info = kiro_session(path)
        except (OSError, ValueError):
            continue
        p = attached.get(path)
        try:
            meta = json.loads(path.parent.joinpath('session.json').read_text())
        except (OSError, ValueError):
            meta = {}
        folder = (meta.get('workspacePaths') or [None])[0] or (p and p['dir'])
        started = timestamp(meta.get('createdAt')) or info['mtime']
        idle = max(0, now - info['mtime'])
        if p or live[path]:
            active = info['active'] or (p is not None and p['age'] <= STALL and not info['prompt'])
            status = 'trabalhando' if active and idle <= STALL else 'parado'
        else:
            active, status = False, 'terminou' if info['final'] else 'interrompido'
        if p:
            used.add(p['pid'])
        agents.append({'key': f"kiro:{info['id']}", 'session_key': f"kiro:{info['id']}", 'kind': 'Kiro', 'dir': folder,
                       'status': status, 'age': p['age'] if p else int(info['mtime'] - started), 'idle': int(idle),
                       'prompt': info['prompt'][:400], 'step': info['step'], 'steps': info['steps'], 'final': info['final'],
                       'task': {**info['task'], 'active': active}, 'completed': info['completed'],
                       'files': git_changes(folder) if p or live[path] else [],
                       'pid': p['pid'] if p else owners[path]})
    for p in running:  # processo sem sessão ainda
        if p['pid'] in used:
            continue
        active = p['age'] <= STALL
        agents.append({'key': f"kiro:pid{p['pid']}", 'session_key': f"kiro:pid{p['pid']}", 'kind': 'Kiro', 'dir': p['dir'],
                       'status': 'trabalhando' if active else 'parado', 'age': p['age'], 'idle': p['age'],
                       'prompt': '(ainda sem sessão no log)', 'step': '', 'steps': 0, 'final': '',
                       'task': {'active': active}, 'completed': [], 'files': git_changes(p['dir']), 'pid': p['pid']})
    return agents


def claude_subagents(now: float, folder: Path | None = None, extra: dict | None = None) -> list[dict]:
    """Subagentes da ferramenta Agent não têm processo: vêm de <sessão>/subagents/agent-*.jsonl."""
    agents = []
    for path in ((folder or CLAUDE_DIR) / 'projects').glob('*/*/subagents/agent-*.jsonl'):
        try:
            if now - path.stat().st_mtime >= WINDOW_H * 3600:
                continue
            info = claude_session(path)
        except (OSError, ValueError):
            continue
        try:
            meta = json.loads(path.with_name(path.stem + '.meta.json').read_text())
        except (OSError, ValueError):
            meta = {}
        idle = max(0, now - info['mtime'])
        if meta.get('finished') or (info['final'] and not info['active']):
            status = 'terminou' if info['final'] else 'interrompido'
        else:
            status = 'trabalhando' if idle <= STALL else 'parado'
        started = info['task'].get('started_at') or info['mtime']
        agents.append({'key': f"claude-sub:{path.stem.removeprefix('agent-')}", 'kind': 'Claude', 'dir': info.get('cwd'),
                       'parent': f'claude:{path.parent.parent.name}', 'delegate': meta.get('description', ''),
                       'status': status, 'age': int(info['mtime'] - started), 'idle': int(idle),
                       'prompt': info['prompt'][:400], 'step': info['step'], 'steps': info['steps'], 'final': info['final'],
                       'task': {**info['task'], 'active': status == 'trabalhando'}, 'completed': info['completed'],
                       'files': [], 'pid': None, **(extra or {})})
    return agents


def project_name(raw: str) -> str:
    """`v3-loja` vira `loja`; `_global` vira `todos os projetos`. PAINEL_MEMORIA_PREFIXO (regex) tira também o nome da organização."""
    if raw == '_global':
        return 'todos os projetos'
    return re.sub(rf'^v3-(?:{MEMORY_PREFIX})?', '', raw)


def ai_memory(*args: str):
    """Resposta em JSON do ai-memory, do Linux ou só do Windows. None com ele fora do ar ou sem o binário."""
    program, home = AI_MEMORY, None if AI_MEMORY.exists() else wsl.home()
    if home and (home / WIN_MEMORY).exists():  # instalado só no Windows
        program = home / WIN_MEMORY
    try:
        return json.loads(sh(str(program), *args, cwd='/mnt/c' if home else None))
    except json.JSONDecodeError:
        return None


def page_kind(path: str) -> dict:
    """Rótulo de uma página da memória pela pasta em que ela está."""
    kind = 'session' if path.startswith('sessions/') else 'profile' if path.startswith('profile/') else 'note'
    return {'type': kind, 'label': {'session': 'Conversa', 'profile': 'Preferência sua', 'note': 'Anotação'}[kind]}


def page_place(page: dict) -> dict:
    """O que a página do painel devolve para abrir o texto inteiro."""
    return {key: str(page.get(key) or '') for key in ('workspace', 'project', 'path')}


def memory_recent() -> list[dict] | None:
    """Últimas páginas gravadas no ai-memory, de todos os projetos, em português simples."""
    pages = ai_memory('recent', '--global', '--json', '-n', '30')
    if not isinstance(pages, list):
        return None
    items, reviews = [], []
    for p in pages:
        if not isinstance(p, dict):
            continue
        path, snippet = p.get('path') or '', clean_text(p.get('snippet'))
        item = {'project': project_name(p.get('project') or p.get('workspace') or ''),
                'title': clean_text(p.get('title'))[:160], 'detail': '', 'updated_at': timestamp(p.get('updated_at'))}
        if path.startswith('_lint/'):
            reviews.append((item, snippet))  # o ai-memory grava um relatório por projeto: vira uma linha só
            continue
        item.update(page_kind(path), place=page_place(p))
        if item['type'] == 'session':
            item['detail'] = re.sub(r'\bprompts?\b', lambda m: 'pedidos' if m.group(0) == 'prompts' else 'pedido', snippet)
            item['detail'] = item['detail'].replace(', over ', ' em ').rstrip('.')
            item['detail'] = re.sub(r'(\d+)([hms])\b', lambda m: f"{m.group(1)} {({'h': 'h', 'm': 'min', 's': 's'})[m.group(2)]}", item['detail'])
        items.append(item)
    if reviews:
        found = sum(int(m.group(1)) for _, s in reviews if (m := re.search(r'(\d+) finding', s)))
        rules = sum('durable project rule' in s for _, s in reviews)
        detail = f"{found} {'ponto' if found == 1 else 'pontos'} para conferir em {len(reviews)} {'projeto' if len(reviews) == 1 else 'projetos'}"
        if rules:
            detail += ('. 1 anotação parece regra que vale sempre e podia ir' if rules == 1 else
                       f'. {rules} anotações parecem regras que valem sempre e podiam ir') + ' para o AGENTS.md do projeto'
        items.append({'label': 'Revisão automática', 'type': 'review', 'title': '', 'project': '', 'detail': detail,
                      'updated_at': max((i['updated_at'] or 0) for i, _ in reviews) or None})
    return sorted(items, key=lambda i: -(i['updated_at'] or 0))[:10]


def memory_search(text: str) -> list[dict] | None:
    """Páginas que têm todas as palavras, em qualquer projeto. Entre aspas, nenhuma vira operador da busca."""
    words = re.findall(r'[^\s"]+', text)[:12]
    pages = ai_memory('search', '--global', '--json', '-n', '20', '--', ' '.join(f'"{word}"*' for word in words)) if words else []
    if not isinstance(pages, list):
        return None
    return [{'project': project_name(p.get('project') or ''), 'title': clean_text(p.get('title'))[:160], 'place': page_place(p),
             'detail': short(clean_text(re.sub(r'</?mark>|^#+ ', '', str(p.get('snippet') or ''), flags=re.M)), 240), **page_kind(str(p.get('path') or ''))}
            for p in pages if isinstance(p, dict)]


def memory_page(place) -> dict | None:
    """Texto inteiro de uma página."""
    if not isinstance(place, dict) or not all(isinstance(place.get(key), str) and place[key] for key in ('workspace', 'project', 'path')):
        return None
    page = ai_memory('read-page', '--json', *(f'--{key}={place[key]}' for key in ('workspace', 'project', 'path')))
    if not isinstance(page, dict) or not isinstance(page.get('body'), str):
        return None
    return {'title': clean_text(page.get('title'))[:160], 'project': project_name(place['project']), 'body': page['body'][:PLAN_MAX],
            'truncated': len(page['body']) > PLAN_MAX}


_mail: dict = {'at': 0.0, 'rows': []}


def memory_mail(now: float) -> list[dict]:
    """O que um agente deixou para outro e ninguém pegou. Só lista: pegar um recado (`message pop`) o apagaria da caixa."""
    if now - _mail['at'] < MAIL_EVERY:
        return _mail['rows']
    _mail['at'] = now
    projects = ai_memory('list-projects', '--json')
    if not isinstance(projects, list):
        return _mail['rows']  # fora do ar: vale a última lista
    recent = sorted((p for p in projects if isinstance(p, dict) and (timestamp(p.get('last_updated')) or 0) > now - HISTORY_DAYS * 86400),
                    key=lambda p: p['last_updated'], reverse=True)[:MAIL_PROJECTS]
    rows = []
    for project in recent:
        name = str(project.get('project_name') or '')
        scope = (f"--workspace={project.get('workspace_name')}", f'--project={name}', '--json')
        for kind, found in (('handoff', ai_memory('handoffs', *scope)), ('message', ai_memory('message', 'list', *scope))):
            for item in found if isinstance(found, list) else []:
                if isinstance(item, dict):
                    at = timestamp(item.get('created_at')) or (item.get('created_at_ms') or 0) / 1000 or None
                    rows.append({'kind': kind, 'project': project_name(name), 'from': str(item.get('from_agent') or ''), 'to': str(item.get('to_agent') or ''),
                                 'subject': clean_text(item.get('subject'))[:160], 'body': clean_text(item.get('body'))[:600], 'at': at})
    _mail['rows'] = sorted(rows, key=lambda row: -(row['at'] or 0))
    return _mail['rows']


def memory_action(connection, message: dict) -> dict:
    """Busca ou abre uma página da memória, a pedido da página do painel."""
    kind, reply = message['type'], {'type': message['type'], 'query': message.get('text'), 'place': message.get('place')}
    if not trusted(connection, connection.request):
        return {**reply, 'error': 'Abra o painel pelo ícone para ler a memória.'}
    if kind == 'memory_search' and isinstance(message.get('text'), str):
        found = memory_search(message['text'][:200])
    else:
        found = memory_page(message.get('place')) if kind == 'memory_page' else None
    return {**reply, 'found': found} if found is not None else {**reply, 'error': 'A memória não respondeu. Tente de novo.'}


def agy_agents(procs: list[dict], now: float) -> list[dict]:
    running = [p for p in procs if p['kind'] in ('agy', 'gemini')]
    if not running:
        return []
    last = {}
    try:
        entries = [json.loads(l) for l in (AGY_DIR / 'history.jsonl').read_text().splitlines() if l.strip()]
        tasks = [e for e in entries if e.get('type') != 'slash_command']  # /usage, /quota não são tarefa
        last = tasks[-1] if tasks else {}
    except (OSError, json.JSONDecodeError):
        pass
    prompt = last.get('display') or last.get('text') or last.get('prompt') or ''
    target = re.search(r'/var/www/[\w.-]+/[\w.-]+', prompt)
    folder = target.group(0) if target else last.get('workspace')
    mtimes = [f.stat().st_mtime for d in ('conversations', 'brain', 'implicit') if (AGY_DIR / d).is_dir()
              for f in (AGY_DIR / d).rglob('*') if f.is_file()]
    if folder and os.path.isdir(folder):
        mtimes += [os.path.getmtime(os.path.join(folder, f)) for f in git_changes(folder)
                   if os.path.exists(os.path.join(folder, f))]
    idle = now - max(mtimes) if mtimes else 0
    agents = []
    for p in running:
        current = p['dir'] or folder
        matching = p['kind'] == 'agy' and (not folder or current == folder)
        current_idle = idle if matching else p['age']
        agents.append({'key': f"{p['kind']}:{p['pid']}", 'kind': 'Gemini', 'dir': current,
                       'age': p['age'], 'idle': int(current_idle),
                       'status': 'parado' if current_idle > STALL else 'trabalhando',
                       'prompt': prompt[:400] if matching else '(ainda sem sessão no log)', 'step': '',
                       'steps': 0, 'final': '', 'files': git_changes(current), 'pid': p['pid']})
    return agents


def codex_limits() -> dict | None:
    """Último `rate_limits` que o Codex gravou, no Linux ou no Windows: é o % real do plano, como estava no último uso."""
    home, files = wsl.home(), list(CODEX_SESSIONS.glob('*/*/*/*.jsonl'))
    if home:
        files += (home / WIN_CODEX).glob('*/*/*/*.jsonl')
    for f in sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)[:5]:
        last = None
        with f.open(errors='replace') as lines:
            for line in lines:
                if '"rate_limits"' in line:
                    last = line
        if last:
            item = json.loads(last)
            limits = item['payload']['rate_limits']
            when = datetime.fromisoformat(item['timestamp'].replace('Z', '+00:00')).timestamp()
            return {'plan': limits.get('plan_type'), 'as_of': when,
                    'windows': [{'minutes': w['window_minutes'], 'used': w['used_percent'], 'resets_at': w['resets_at']}
                                for w in (limits.get('primary'), limits.get('secondary')) if w]}
    return None


def ask_program(command: list[str], calls: list[tuple], wait: float = 60, **popen):
    """Conversa em JSON-RPC com um programa que atende pela entrada padrão. Devolve a resposta da última chamada, ou None."""
    try:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, **popen)
    except OSError:
        return None
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        with proc.stdout as stream:
            for line in stream:
                lines.put(line)
        lines.put(None)
    threading.Thread(target=read, daemon=True).start()
    deadline = time.time() + wait

    def call(i: int, method: str, params: dict):
        proc.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params}) + '\n')
        proc.stdin.flush()
        while (left := deadline - time.time()) > 0:
            try:
                line = lines.get(timeout=left)
            except queue.Empty:
                return None
            if line is None:
                return None
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get('id') == i and 'method' not in message:
                return message.get('result')
        return None

    result = None
    try:
        for i, (method, params) in enumerate(calls, 1):
            result = call(i, method, params)
    except (OSError, ValueError):
        result = None
    finally:
        try:
            proc.stdin.close()  # programa do Windows: é a entrada fechada que o encerra de verdade
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()
    return result


def codex_program() -> tuple[str, dict] | None:
    """Codex que está logado: o do Linux ou, se for só no Windows, o de lá (a pasta muda a cada versão)."""
    if CODEX_SESSIONS.with_name('auth.json').exists():
        found = [HOME / '.local/bin/codex', *sorted(HOME.glob('.nvm/versions/node/*/bin/codex'), reverse=True), Path('/usr/local/bin/codex'), Path('/usr/bin/codex')]
        if program := next((f for f in found if f.exists()), None):
            return str(program), {'env': {**os.environ, 'PATH': f"{program.parent}:{os.environ.get('PATH', '')}"}}  # o do npm precisa do node ao lado
    home = wsl.home()
    try:
        found = sorted((home / WIN_CODEX_EXE).glob('*/codex.exe'), key=lambda f: f.stat().st_mtime) if home else []
    except OSError:
        found = []
    return (str(found[-1]), {'cwd': '/mnt/c'}) if found else None


def codex_account(now: float) -> dict | None:
    """Uso do plano perguntado à conta pelo `codex app-server`. Só consulta: não abre conversa nem chama modelo."""
    program = codex_program()
    if not program:
        return None
    result = ask_program([program[0], 'app-server'], [('initialize', {'clientInfo': {'name': 'wallcode', 'title': 'Wallcode', 'version': '1'}}),
                                                      ('account/rateLimits/read', {})], wait=30, **program[1])
    limits = result.get('rateLimits') if isinstance(result, dict) else None
    if not isinstance(limits, dict):
        return None
    windows = [{'minutes': w.get('windowDurationMins'), 'used': w['usedPercent'], 'resets_at': w.get('resetsAt')}
               for w in (limits.get('primary'), limits.get('secondary')) if isinstance(w, dict) and 'usedPercent' in w]
    return {'plan': limits.get('planType'), 'as_of': now, 'windows': windows} if windows else None


_codex_quota: dict = {'at': 0.0, 'rows': None}


def codex_quota(now: float) -> dict | None:
    """Consultado a cada 5 min. Sem resposta da conta, vale a leitura mais nova: a última boa ou a do registro."""
    if now - _codex_quota['at'] >= 300:
        _codex_quota['at'] = now
        rows = codex_account(now)
        if not rows:
            try:
                rows = codex_limits()
            except (OSError, ValueError, KeyError, TypeError):
                rows = None
        if rows and rows['as_of'] >= (_codex_quota['rows'] or rows)['as_of']:
            _codex_quota['rows'] = rows
    return _codex_quota['rows']


_claude_cache: dict[str, tuple[tuple[float, int], dict]] = {}


def claude_usage(now: float) -> list[dict]:
    """Tokens por modelo nos transcripts do Claude Code (o % do plano não fica gravado na máquina)."""
    records: dict[str, tuple] = {}
    for f in (HOME / '.claude' / 'projects').rglob('*.jsonl'):
        stat = f.stat()
        if now - stat.st_mtime > 7 * 86400:
            continue
        sig = (stat.st_mtime, stat.st_size)
        cached = _claude_cache.get(str(f))
        if not cached or cached[0] != sig:
            found = {}
            with f.open(errors='ignore') as lines:
                for line in lines:
                    if '"usage"' not in line or '"assistant"' not in line:
                        continue
                    try:
                        item = json.loads(line)
                        msg = item['message']
                        u = msg['usage']
                        ts = datetime.fromisoformat(item['timestamp'].replace('Z', '+00:00')).timestamp()
                    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                        continue
                    found[msg.get('id') or item.get('uuid')] = (
                        ts, msg.get('model', '?'),
                        u.get('input_tokens', 0) + u.get('cache_creation_input_tokens', 0) + u.get('cache_read_input_tokens', 0),
                        u.get('output_tokens', 0))
            cached = (sig, found)
            _claude_cache[str(f)] = cached
        records.update(cached[1])  # o mesmo id aparece em vários pedaços do streaming: fica um
    models: dict[str, dict] = {}
    for ts, model, tin, tout in records.values():
        if model.startswith('<'):
            continue
        m = models.setdefault(model, {'model': model, 'h5_in': 0, 'h5_out': 0, 'd7_in': 0, 'd7_out': 0})
        m['d7_in'] += tin
        m['d7_out'] += tout
        if now - ts <= 5 * 3600:
            m['h5_in'] += tin
            m['h5_out'] += tout
    return sorted(models.values(), key=lambda m: -m['d7_out'])


def agy_place() -> tuple[str, Path, dict]:
    """(programa, pasta de dados, opções do sh) do agy: o do Linux ou, se só houver o do Windows, o de lá."""
    home = None if AGY.exists() else wsl.home()
    if home and (home / WIN_AGY).exists():
        return str(home / WIN_AGY), home / WIN_AGY_DIR, {'cwd': '/mnt/c'}
    return str(AGY), AGY_DIR, {}


def agy_login() -> bool | None:
    logs = sorted((agy_place()[1] / 'log').glob('cli-*.log'))
    if not logs:
        return None
    # o agy loga "not logged" ao abrir e depois "applyAuthResult": vale o que veio por último
    text = logs[-1].read_text(errors='ignore')
    return text.rfind('applyAuthResult') >= text.rfind('not logged into Antigravity')


def claude_limits() -> dict | None:
    """Gravado pela status line do Claude Code (statusline.py) a cada atualização do rodapé."""
    try:
        return json.loads((Path(__file__).with_name('claude-usage.json')).read_text())
    except (OSError, json.JSONDecodeError):
        return None


_agy_quota: dict = {'at': 0.0, 'rows': None}


def agy_model() -> str | None:
    """Um Gemini `-low` da lista do agy: os IDs mudam de nome a cada geração (argon, neon...)."""
    program, _, options = agy_place()
    ids = [line.split('\t')[0] for line in sh(program, 'models', timeout=30, **options).splitlines() if '\t' in line]
    gemini = [i for i in ids if i.startswith('gemini')]
    return next((i for i in gemini if i.endswith('-low')), gemini[0] if gemini else None)


def agy_quota(now: float) -> dict | None:
    """`/quota` do agy em modo -p: tabela local (sem chamar modelo), consultada a cada 5 min."""
    if now - _agy_quota['at'] >= 300:
        _agy_quota['at'] = now
        model = agy_model()
        program, _, options = agy_place()
        out = sh(program, '--model', model, '--mode', 'plan', '-p', '/quota', timeout=60, **options) if model else ''
        rows = []
        for line in out.splitlines():
            parts = line.split('\t')
            if len(parts) == 4 and parts[2].endswith('%'):
                try:
                    reset = datetime.fromisoformat(parts[3].strip().replace('Z', '+00:00')).timestamp()
                except ValueError:
                    continue
                window = 'semana' if 'Weekly' in parts[1] else '5 h' if 'Five Hour' in parts[1] else parts[1]
                group = parts[0].replace('Gemini Models', 'Gemini').replace('Claude and GPT models', 'Claude/GPT')
                rows.append({'label': f'{group} · {window}', 'used': 100 - float(parts[2][:-1]), 'resets_at': reset})
        if rows:  # falha passageira mantém a última leitura boa
            _agy_quota['rows'] = {'as_of': now, 'windows': rows}
    return _agy_quota['rows']


def kiro_plan(wait: float = 60) -> dict | None:
    """Uso do plano do Kiro, o mesmo do `/usage`: `_kiro/account/getUsage` no `kiro-cli acp` (motor v3).

    Só consulta a conta, não chama modelo (não gasta crédito). O token vem do login do kiro-cli.
    KIRO_HOME próprio: cada execução cria uma pasta de log (o Kiro guarda só 10 em ~/.kiro/logs) e,
    sem ele, o servidor sobe os MCPs globais do usuário.
    """
    home = Path(__file__).with_name('.kiro-quota')
    result = ask_program([str(KIRO_CLI), 'acp', '--agent-engine', 'v3', '--workspace-trust', 'untrusted'],
                         [('initialize', {'protocolVersion': 1, 'clientCapabilities': {}}), ('_kiro/account/getUsage', {})],
                         wait, cwd=str(home.parent), env={**os.environ, 'KIRO_HOME': str(home)})
    return result.get('data') if isinstance(result, dict) and result.get('success') else None


_kiro_quota: dict = {'at': 0.0, 'rows': None}


def kiro_quota(now: float) -> dict | None:
    """Créditos do mês contra o limite do plano, consultado a cada 5 min; falha passageira mantém a última leitura."""
    if now - _kiro_quota['at'] >= 300:
        _kiro_quota['at'] = now
        plan = kiro_plan() or {}
        credits = next((b for b in plan.get('usageBreakdowns') or [] if b.get('hasLimit') and b.get('limit')), None)
        if credits:
            reset = timestamp(plan.get('billingCycleReset'))
            _kiro_quota['rows'] = {'as_of': now, 'plan': plan.get('planName'), 'credits_used': credits['used'],
                                   'credits_limit': credits['limit'],
                                   'windows': [{'label': 'Créditos do mês', 'used': credits['used'] / credits['limit'] * 100,
                                                'resets_at': reset}]}
    return _kiro_quota['rows']


_kiro_usage_cache: dict[str, tuple[tuple[float, int], list, str]] = {}


def kiro_usage(now: float) -> dict:
    """Créditos gastos por turno (`usage_summary`) nas sessões do Kiro; o limite do plano não fica na máquina."""
    total = {'h5': 0.0, 'd7': 0.0, 'turns_d7': 0, 'projects': {}}
    for f in (KIRO_DIR / 'sessions').glob('*/sess_*/messages.jsonl'):
        stat = f.stat()
        if now - stat.st_mtime > 7 * 86400:
            continue
        sig = (stat.st_mtime, stat.st_size)
        cached = _kiro_usage_cache.get(str(f))
        if not cached or cached[0] != sig:
            found = []
            try:
                paths = json.loads(f.with_name('session.json').read_text()).get('workspacePaths') or ['']
                folder = Path(str(paths[0])).name
            except (OSError, ValueError, AttributeError, TypeError, IndexError):
                folder = ''
            with f.open(errors='ignore') as lines:
                for line in lines:
                    if '"usage_summary"' not in line:
                        continue
                    try:
                        item = json.loads(line)
                        credits = sum(float(t.get('usage') or 0) for t in item['payload']['promptTurnSummaries'] if t.get('unit') == 'credit')
                    except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError):
                        continue
                    if (ts := timestamp(item.get('timestamp'))):
                        found.append((ts, credits))
            cached = (sig, found, folder or 'sem pasta')
            _kiro_usage_cache[str(f)] = cached
        for ts, credits in cached[1]:
            if now - ts <= 7 * 86400:
                total['d7'] += credits
                total['turns_d7'] += 1
                total['projects'][cached[2]] = total['projects'].get(cached[2], 0.0) + credits
                if now - ts <= 5 * 3600:
                    total['h5'] += credits
    return total


def usage(now: float) -> dict:
    return {'codex': codex_quota(now), 'claude_limits': claude_limits(), 'claude': claude_usage(now),
            'agy_logged_in': agy_login(), 'agy_quota': agy_quota(now), 'kiro': kiro_usage(now), 'kiro_quota': kiro_quota(now), 'memory': memory_recent(), 'mail': memory_mail(now), 'waste': desperdicio.waste(now)}


def announce(title: str, text: str, to: str = '', link: str = '') -> None:
    """Aviso na área de trabalho. `to` é a aba que ele abre; `link`, o que vem antes do endereço dela no texto do Linux.

    Dentro do WSL não há quem mostre um notify-send: a página mostra, pelo Chrome do Windows, e o clique leva à aba.
    """
    if wsl.ON:
        with _state_changed:
            _notices.append({'id': time.time_ns() // 1000, 'title': title, 'text': text, 'to': to})
            del _notices[:-NOTICES_MAX]
            plans_changed()
        return
    if link:
        text += f'{link}http://127.0.0.1:{PORT}/{to}'
    try:
        subprocess.run(['notify-send', '-a', 'Wallcode', title, text], check=False, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass  # uma falha no desktop não pode interromper a atualização do painel


def notify(agent: dict) -> None:
    title = {'terminou': 'terminou', 'interrompido': 'parou sem resumo', 'parado': 'está parado'}[agent['status']]
    if agent.get('activity') == 'waiting':
        title = 'aguardando você'
    elif agent.get('activity') == 'stalled':
        title = 'sem atividade recente'
    where = agent.get('title') or Path(agent['dir'] or '').name or 'sem pasta'
    if agent.get('reason'):
        where += '\n' + agent['reason']
    name = agent.get('terminal')
    to = f'#terminal/{name}' if any(t['name'] == name for t in _terminals) else '#sessoes' if agent.get('pid') else '#historico'
    announce(f"{agent['kind']} {title}", where, to)


def refresh_terminals() -> list[dict]:
    """Relê os terminais abertos e avisa as páginas se a lista mudou."""
    global _terminals
    current = terminal.sessions()
    shown = [{k: v for k, v in s.items() if k != 'pid'} for s in current]
    _browser.keep({navegador.GENERAL, *(s['name'] for s in current)})
    with _state_changed:
        if shown != _terminals:
            _terminals = shown
            plans_changed()
    return current


def label_terminals(agents: list[dict], current: list[dict]) -> bool:
    """Dá a cada terminal sem título o primeiro pedido feito nele. Depois disso, só o Renomear muda."""
    changed = False
    for s in current:
        inside = [a for a in agents if a.get('terminal') == s['name'] and not a.get('parent')]
        if s['label'] or not inside:
            continue
        agent = max(inside, key=lambda a: a.get('age') or 0)
        # Gemini e Kiro não guardam o primeiro pedido: vale o que estiver no registro quando o painel vê a sessão
        if text := agent['first'] if 'first' in agent else agent['has_task'] and agent['title']:
            try:
                terminal.set_label(s['name'], text, keep=True)
                changed = True
            except terminal.TerminalError:
                pass  # fechou neste instante
    return changed


def collect() -> dict:
    global _last_agents
    now = time.time()
    procs = processes()
    agents = codex_agents(procs, now) + claude_agents(procs, now) + claude_subagents(now) + windows_claude_agents(now) + agy_agents(procs, now) + kiro_agents(procs, now)
    agents += [a for a in windows_codex(now) + windows_gemini(now) if a['idle'] < WINDOW_H * 3600]
    mark_delegated(agents)
    with _state_changed:
        held = {e['session_key'] for e in _plans.values() if e.get('kind') == 'command'}
    for a in agents:
        if a.get('session_key') in held:  # comando no freio: para o Claude ele está rodando, mas quem falta é você
            a['task'] = {**(a.get('task') or {}), 'waiting': True}
    agents = [decorate({k: v for k, v in a.items() if k not in ('started', 'delegations')}, now) for a in agents]
    current = refresh_terminals()
    where = terminal.owners({a['pid'] for a in agents if a.get('pid') and not a.get('windows')}, current)
    for a in agents:
        a['terminal'] = where.get(a.get('pid'))
    withdraw_docs(agents)
    if label_terminals(agents, current):
        refresh_terminals()
    for a in agents:
        before = _last_status.get(a['key'])
        if before and before != a['status'] and a['status'] in ('terminou', 'interrompido', 'parado'):
            notify(a)
        _last_status[a['key']] = a['status']
    keys = {a['key'] for a in agents}
    pids = {a.get('pid') for a in agents if a.get('pid') is not None}
    for key, previous in _last_agents.items():
        if key not in keys and previous.get('pid') not in pids:
            notify(decorate({**previous, 'status': 'interrompido'}, now))
    _last_agents = {a['key']: dict(a) for a in agents if a['status'] in ('trabalhando', 'parado')}
    _last_status_keys = set(_last_status) - keys
    for key in _last_status_keys:
        del _last_status[key]
    order = {'working': 0, 'waiting': 1, 'stalled': 2, 'unknown': 3, 'interrupted': 4, 'completed': 5}
    agents.sort(key=lambda a: (order[a['activity']], a['idle']))
    return {'agents': agents, 'updated': datetime.now().strftime('%H:%M:%S')}


_measured: dict = {'usage': None, 'pulls': None, 'error': '', 'busy': False}  # última medição de uso, cotas e pull requests


def measure() -> None:
    """Uso, cotas, memória e pull requests. Roda numa thread à parte: são programas de fora, e um lento não pode parar os status."""
    try:
        _measured['usage'] = usage(time.time())
        _measured['pulls'] = github.pull_requests(time.time())
        for title, text in github.news(_measured['pulls']):
            announce(title, text)
        _measured['error'] = ''
    except Exception as error:  # vale a última medição boa
        _measured['error'] = str(error)
    finally:
        _measured['busy'] = False


def loop() -> None:
    global _state
    closed, tick = [], 0
    history = History(Path(__file__).with_name('history.json'))
    while True:
        try:
            if tick % 12 == 0:  # uso a cada minuto: os transcripts do Claude são grandes
                if not _measured['busy']:
                    _measured['busy'] = True
                    threading.Thread(target=measure, daemon=True).start()
                closed = windows_claude_closed(time.time()) + windows_codex(time.time()) + windows_gemini(time.time())
            _state = history.update({**collect(), 'usage': _measured['usage'], 'pulls': _measured['pulls'], 'reviews': revisao.current(), 'projects': terminal.projects(),
                                     **({'error': _measured['error']} if _measured['error'] else {})}, closed=closed)
        except Exception as error:  # o painel não pode cair por um log estranho
            _state = {**_state, 'error': str(error)}
        with _state_changed:
            _state_changed.notify_all()
        tick += 1
        time.sleep(REFRESH)


def http_response(connection, request):
    if request.path in ('/ws', '/plano', '/comando', '/passo', '/documento'):
        return None
    if request.path == '/agente-navegador':  # o painel_mcp.py, que não é navegador: sem Origin, mas do mesmo usuário
        return None if 'Origin' not in request.headers and same_user(connection) else connection.respond(HTTPStatus.FORBIDDEN, 'Recusado.\n')
    if request.path in ('/terminal', '/navegador', '/fundo'):
        return None if trusted(connection, request) else connection.respond(HTTPStatus.FORBIDDEN, 'Recusado.\n')
    if request.path.startswith('/fundos/'):
        return wallpaper_response(connection, request.path)
    if wsl.ON and request.path == '/entrada':
        return entry_response(connection, request)
    if wsl.ON and request.path.startswith('/entrar?'):
        return enter_response(connection, request)
    if request.path == '/api/state':
        body, kind = json.dumps(_state), 'application/json'
    elif request.path == '/fontes':
        body, kind = json.dumps(font_names()), 'application/json'
    elif request.path in STATIC:
        body, kind = (STATIC_DIR / request.path.rpartition('/')[2]).read_text(), STATIC[request.path]
    else:
        body, kind = INDEX.read_text(), 'text/html; charset=utf-8'
    response = connection.respond(HTTPStatus.OK, body)
    del response.headers['Content-Type']
    response.headers['Content-Type'] = kind
    response.headers['Cache-Control'] = 'no-store'
    return response


def entry_response(connection, request):
    """Entrada de uso único para o windows/abrir. Só para programa do seu usuário: navegador manda Origin ou Sec-Fetch-Site, e o Host
    barra site de fora que aponte o próprio nome para cá."""
    browser = any(name in request.headers for name in ('Origin', 'Sec-Fetch-Site'))
    if browser or request.headers.get('Host') != f'127.0.0.1:{connection.local_address[1]}' or not same_user(connection):
        return connection.respond(HTTPStatus.FORBIDDEN, 'Recusado.\n')
    response = connection.respond(HTTPStatus.OK, wsl.new_entry())
    response.headers['Cache-Control'] = 'no-store'
    return response


def enter_response(connection, request):
    """Troca a entrada pelo cookie que libera os terminais. Vencida ou já usada, a página abre do mesmo jeito, mas só mostra."""
    response = connection.respond(HTTPStatus.SEE_OTHER, '')
    response.headers['Location'] = '/'  # o navegador mantém o #terminal/x do endereço
    response.headers['Cache-Control'] = 'no-store'
    if wsl.use_entry(request.path.partition('chave=')[2]):
        try:
            response.headers['Set-Cookie'] = wsl.cookie()
        except OSError:
            pass  # sem onde gravar a chave, a página só mostra
    return response


def font_names() -> list[str]:
    """Fontes para a aba Personalização: as do Windows, se a página estiver nele, ou as instaladas que cobrem português."""
    names = wsl.font_names() if wsl.ON else set()
    names = names or {line.split(',')[0].replace('\\', '').strip() for line in sh('fc-list', ':lang=pt', 'family').splitlines()}
    return sorted((n for n in names if n and not re.search(r'["\\;{}<>]', n)), key=str.casefold)


def wallpaper_response(connection, path: str):
    found = fundos.read(path)
    if not found:
        return connection.respond(HTTPStatus.NOT_FOUND, 'Não existe.\n')
    response = connection.respond(HTTPStatus.OK, '')
    response.body, kind = found  # o respond() só aceita texto
    for name, value in (('Content-Type', kind), ('Content-Length', str(len(response.body))), ('X-Content-Type-Options', 'nosniff'),
                        ('Cache-Control', 'private, max-age=31536000, immutable')):  # o id nunca muda de conteúdo
        if name in response.headers:
            del response.headers[name]
        response.headers[name] = value
    return response


def trusted(connection, request) -> bool:
    """Quem pode abrir e usar terminal: a página do painel, aberta pelo mesmo usuário do Linux ou, no Windows, pelo atalho dele.

    Mais rígido que o `origins` do servidor, que aceita programa local sem Origin: aqui sai um shell.
    """
    port = connection.local_address[1]
    ours = request.headers.get('Origin') in (f'http://127.0.0.1:{port}', f'http://localhost:{port}')
    return ours and (same_user(connection) or wsl.has_key(request.headers))


def same_user(connection) -> bool:
    return terminal.peer_uid(connection.remote_address[1], connection.local_address[1]) == os.getuid()


def plans_changed() -> None:
    """Avisa as páginas que a lista de planos mudou. Chamar com _state_changed travado."""
    global _plans_version
    _plans_version += 1
    _state_changed.notify_all()


def plan_entry(request) -> dict | None:
    """Confere o plano que o plan_hook.py mandou e monta o que a página mostra."""
    if not isinstance(request, dict) or not isinstance(request.get('plan'), str):
        return None
    folder = str(request.get('cwd') or '')
    mode = request.get('previous_mode')
    return {'id': secrets.token_hex(8), 'session_key': f"claude:{request.get('session_id')}",
            'dir': folder, 'project': Path(folder).name or 'Sem projeto',
            'plan': request['plan'][:PLAN_MAX], 'truncated': bool(request.get('truncated')) or len(request['plan']) > PLAN_MAX,
            'previous_mode': mode if mode in RESUME_MODES else 'default', 'at': time.time()}


def decide(message, trust: bool = False) -> bool:
    """Guarda a decisão que a página mandou para um plano, um documento ou um passo de teste pendente."""
    if isinstance(message, dict) and message.get('type') == 'step_answer':
        return answer_step(message)
    if not isinstance(message, dict) or message.get('type') != 'plan_decision':
        return False
    action, mode, comment = message.get('action'), message.get('mode'), message.get('comment') or ''
    if action not in ('approve', 'reject', 'terminal') or not isinstance(comment, str):
        return False
    with _state_changed:
        entry = _plans.get(message.get('id'))
    if entry and entry.get('kind') == 'doc':
        return decide_doc(entry, action, message.get('follow') is True, comment.strip()[:COMMENT_MAX], trust)
    with _state_changed:
        if not entry or entry.get('decision'):
            return False
        if entry.get('kind') == 'command':
            if action == 'approve' and not trust:
                entry['error'] = 'Abra o painel pelo ícone para liberar comando.'
                plans_changed()
                return False
            mode = None
        elif action == 'approve' and mode not in ('default', entry['previous_mode']):
            return False  # a página só oferece seguir no modo de antes do plano ou revisar cada edição
        entry['decision'] = {'action': action, 'mode': mode if action == 'approve' else None,
                             'comment': comment.strip()[:COMMENT_MAX]}
        _state_changed.notify_all()
    return True


def notify_plan(entry: dict) -> None:
    announce('Claude mandou um plano para aprovar', f"{entry['project']}: aprove ou peça ajuste", '#planos', ' em ')


def wait_decision(connection, entry: dict, pending: dict) -> None:
    """Espera a página decidir `entry` e devolve a decisão pela conexão do hook (ou da MCP).

    Manda `decision: None` (o agente pergunta no terminal) quando a página fica fechada por mais de
    PAGE_GRACE segundos. Se quem perguntou for encerrado, o pedido sai da página.
    """
    try:
        alone_since = None
        while True:
            with _state_changed:
                _state_changed.wait_for(lambda: entry.get('decision'), timeout=1)
                decision, pages = entry.get('decision'), _pages
            if decision:
                connection.send(json.dumps({'decision': decision}))
                return
            alone_since = None if pages else alone_since or time.monotonic()
            if alone_since and time.monotonic() - alone_since > PAGE_GRACE:
                connection.send(json.dumps({'decision': None}))
                return
            try:
                connection.recv(timeout=0)  # só para notar que o hook foi encerrado
            except TimeoutError:
                pass
    except ConnectionClosed:
        pass
    finally:
        with _state_changed:
            entry['hooks'] = entry.get('hooks', 1) - 1  # dois hooks podem esperar a mesma resposta: o cartão sai com o último
            if entry['hooks'] <= 0 and pending.pop(entry['id'], None):
                plans_changed()


def accept(connection, entry: dict, pending: dict) -> bool:
    """Põe o pedido na página se houver alguma aberta; sem página, responde na hora que o terminal decide."""
    with _state_changed:
        accepted = _pages > 0
        if accepted:
            pending[entry['id']] = entry
            plans_changed()
    if not accepted:
        try:
            connection.send(json.dumps({'decision': None}))
        except ConnectionClosed:
            pass
    return accepted


def plan_request(connection) -> None:
    """Conexão do plan_hook.py: mostra o plano na página e devolve a decisão quando ela chegar."""
    try:
        entry = plan_entry(json.loads(connection.recv(timeout=5)))
    except (TimeoutError, ValueError, ConnectionClosed):
        return
    if not entry or not accept(connection, entry, _plans):
        return
    notify_plan(entry)
    wait_decision(connection, entry, _plans)


def command_entry(request) -> dict | None:
    """Confere o comando que o freio_hook.py segurou e monta o que a página mostra."""
    if not isinstance(request, dict) or not all(isinstance(request.get(key), str) and request[key].strip() for key in ('command', 'why')):
        return None
    folder = str(request.get('cwd') or '')
    return {'id': secrets.token_hex(8), 'kind': 'command', 'session_key': f"claude:{request.get('session_id')}", 'dir': folder,
            'project': folder_name(folder) or 'Sem projeto', 'command': request['command'][:COMMENT_MAX], 'why': clean_text(request['why'])[:400],
            'truncated': bool(request.get('truncated')), 'windows': bool(request.get('windows')), 'at': time.time()}


def command_request(connection) -> None:
    """Conexão do freio_hook.py: mostra o comando na página e devolve a decisão quando ela chegar."""
    try:
        entry = command_entry(json.loads(connection.recv(timeout=5)))
    except (TimeoutError, ValueError, ConnectionClosed):
        return
    if not entry:
        return
    with _state_changed:  # no Windows, um comando que casa com dois filtros chama o hook duas vezes: é uma pergunta só
        same = next((e for e in _plans.values() if e.get('kind') == 'command' and not e.get('decision')
                     and all(e[k] == entry[k] for k in ('session_key', 'command', 'dir'))), None)
        if same:
            same['hooks'] = same.get('hooks', 1) + 1
    if same:
        wait_decision(connection, same, _plans)
    elif accept(connection, entry, _plans):
        announce('Claude quer rodar um comando perigoso', f"{entry['project']}: {entry['why']}", '#planos', ' em ')
        wait_decision(connection, entry, _plans)


def pending_docs(session_key: str) -> list[dict]:
    """Documentos da sessão que você ainda não decidiu. Chamar com _state_changed travado."""
    return [p for p in _plans.values() if p.get('kind') == 'doc' and p['session_key'] == session_key and not p.get('decision')]


def doc_entries(request) -> list[dict] | None:
    """Confere os documentos que o doc_hook.py mandou e monta o que a página mostra."""
    docs = request.get('docs') if isinstance(request, dict) else None
    if not isinstance(docs, list) or not isinstance(request.get('session_id'), str):
        return None
    if not all(isinstance(d, dict) and isinstance(d.get('path'), str) and isinstance(d.get('text'), str) for d in docs):
        return None
    folder = str(request.get('cwd') or '')
    return [{'id': secrets.token_hex(8), 'kind': 'doc', 'session_key': f"claude:{request['session_id']}", 'dir': folder,
             'project': Path(folder).name or 'Sem projeto', 'path': d['path'], 'name': Path(d['path']).name,
             'plan': d['text'][:PLAN_MAX], 'truncated': bool(d.get('truncated')) or len(d['text']) > PLAN_MAX, 'at': time.time()}
            for d in docs[:DOCS_MAX]]


def add_docs(entries: list[dict]) -> list[dict]:
    """Põe na página as versões que ela ainda não mostrou. A versão nova toma o lugar da que estava esperando."""
    added = []
    with _state_changed:
        for entry in entries:
            key, digest = (entry['session_key'], entry['path']), hashlib.sha256(entry['plan'].encode()).hexdigest()
            if _docs_seen.pop(key, None) != digest:
                for old in pending_docs(entry['session_key']):
                    if old['path'] == entry['path']:
                        old['decision'] = {'action': 'replaced'}
                approved = _docs_approved.get(entry['session_key'], [])
                if entry['path'] in approved:
                    approved.remove(entry['path'])
                _plans[entry['id']] = entry
                added.append(entry)
            _docs_seen[key] = digest  # sai e entra de novo: fica no fim da fila, longe da limpeza
        while len(_docs_seen) > DOCS_SEEN_MAX:
            del _docs_seen[next(iter(_docs_seen))]
        if added:
            plans_changed()
    return added


def withdraw_docs(agents: list[dict]) -> None:
    """Você escreveu no terminal depois de o documento chegar: a resposta já foi por lá, e ele sai da página."""
    with _state_changed:
        for agent in agents:
            for entry in pending_docs(agent.get('session_key')) if agent.get('asked_at') and not agent.get('parent') else []:
                if agent['asked_at'] > entry['at'] and not entry.get('sending'):
                    entry['decision'] = {'action': 'terminal'}
                    _docs_approved.pop(entry['session_key'], None)
                    plans_changed()


def session_terminal(session_key: str) -> str:
    """Terminal do painel em que a sessão roda agora, pronto para receber uma mensagem sua."""
    agent = next((a for a in _state.get('agents', []) if a.get('session_key') == session_key and a.get('pid') and not a.get('parent') and not a.get('windows')), None)
    name = terminal.owners({agent['pid']}, terminal.sessions()).get(agent['pid']) if agent else None
    if not name:
        raise terminal.TerminalError('Esta sessão não está num terminal do painel. Use "Só aprovar" e responda nela.')
    if agent.get('asking'):
        raise terminal.TerminalError('A sessão está com uma pergunta aberta no terminal. Responda lá e tente de novo.')
    return name


def approval_text(paths: list[str]) -> str:
    """Se o foco do terminal estiver num shell, isto vira um comando: nome de arquivo não pode levar nada que o shell execute."""
    return 'Aprovei no painel: ' + ', '.join(re.sub(r'[^\w./~ -]', '_', path) for path in paths) + '. Pode seguir com o que dependia disso.'


def decide_doc(entry: dict, action: str, follow: bool, comment: str, trust: bool) -> bool:
    """Decisão sobre um documento. "Aprovar e seguir" entra no terminal como mensagem sua, depois do último da sessão.

    O ajuste vai pelo doc_hook.py. Com ajuste na mesma leva, a aprovação espera: o agente ainda vai mexer no texto."""
    key, follow = entry['session_key'], follow and action == 'approve'
    if action not in ('approve', 'reject') or (action == 'reject' and not comment):
        return False
    with _state_changed:
        if entry.get('decision') or entry.get('sending') or entry['id'] not in _plans:
            return False
        approved = _docs_approved.get(key, []) + ([entry['path']] if follow else [])
        adjust = action == 'reject' or any(p.get('kind') == 'doc' and p['session_key'] == key and (p.get('decision') or {}).get('action') == 'reject'
                                           for p in _plans.values())
        send = approved and not adjust and pending_docs(key) == [entry]
        if (follow or send) and not trust:
            return False  # digita no seu terminal: só a página do painel, como em terminal_action
        entry['sending'] = True
        entry.pop('error', None)
    error = None
    try:
        if follow or send:
            name = session_terminal(key)
            if send:
                terminal.send_line(name, approval_text(approved))
    except terminal.TerminalError as problem:
        error = str(problem)
    with _state_changed:
        del entry['sending']
        if error:  # o documento continua na página, com o motivo
            entry['error'] = error
        else:
            entry['decision'] = {'action': action, 'comment': comment}
            _docs_approved.pop(key, None)
            if approved and not send:
                _docs_approved[key] = approved
        plans_changed()
    return not error


def notify_docs(entries: list[dict]) -> None:
    what = entries[0]['name'] if len(entries) == 1 else f'{len(entries)} documentos'
    announce(f'Claude escreveu {what}', f"{entries[0]['project']}: leia e aprove", '#planos', ' em ')


def doc_request(connection) -> None:
    """Conexão do doc_hook.py: mostra os documentos e, com todos os da sessão decididos, devolve os ajustes pedidos.

    Não desiste com a página fechada, como o plano faz: aqui não há pergunta esperando no terminal."""
    try:
        entries = doc_entries(json.loads(connection.recv(timeout=5)))
    except (TimeoutError, ValueError, ConnectionClosed):
        return
    if entries is None:
        return
    entries = add_docs(entries)
    if entries:
        notify_docs(entries)
    try:
        while True:
            with _state_changed:
                done = lambda: all(e.get('decision') for e in entries) and not (entries and pending_docs(entries[0]['session_key']))
                if _state_changed.wait_for(done, timeout=1):
                    adjust = [{'path': e['path'], 'comment': e['decision']['comment']} for e in entries if e['decision']['action'] == 'reject']
                    break
            try:
                connection.recv(timeout=0)  # só para notar que o hook foi encerrado
            except TimeoutError:
                pass
        connection.send(json.dumps({'adjust': adjust}))
    except ConnectionClosed:
        pass
    finally:
        with _state_changed:
            for entry in entries:
                _plans.pop(entry['id'], None)
                if not entry.get('decision'):  # não chegou a ser lido: se voltar, aparece de novo
                    _docs_seen.pop((entry['session_key'], entry['path']), None)
            if entries:
                plans_changed()


def step_entry(request) -> dict | None:
    """Confere o passo de teste guiado que o hook ou a MCP mandou e monta o que a página mostra."""
    if not isinstance(request, dict):
        return None
    text, agent = request.get('text'), request.get('agent')
    number, total = request.get('step'), request.get('total')
    if not isinstance(text, str) or not text.strip() or agent not in STEP_AGENTS:
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) and 0 < n <= 99 for n in (number, total)) or number > total:
        return None
    folder = str(request.get('cwd') or '')
    session = str(request.get('session_id') or '')[:200]
    session_key = f'{agent.lower()}:{session}' if session else None
    return {'id': secrets.token_hex(8), 'agent': agent, 'session_key': session_key, 'log_key': session_key or f'{agent}:{folder}',
            'dir': folder, 'project': Path(folder).name or 'Sem projeto', 'step': number, 'total': total,
            'text': text.strip()[:STEP_MAX], 'at': time.time()}


def log_step(entry: dict, comment: str, prints: int) -> None:
    """Guarda o passo respondido para a lista "Passos desta sessão". Chamar com _state_changed travado."""
    now = time.time()
    log = _step_log.setdefault(entry['log_key'], {'agent': entry['agent'], 'project': entry['project'], 'dir': entry['dir'], 'steps': []})
    # o mesmo passo respondido de novo (repetido depois de corrigir) troca o resultado anterior
    steps = [s for s in log['steps'] if (s['step'], s['total']) != (entry['step'], entry['total'])]
    steps.append({'step': entry['step'], 'total': entry['total'], 'title': entry['text'].splitlines()[0][:200], 'at': now,
                  'result': entry['decision']['action'], 'comment': comment[:500], 'prints': prints})
    log['steps'], log['at'] = sorted(steps, key=lambda s: s['step'])[-STEP_LOG_MAX:], now
    for old in [k for k, v in _step_log.items() if now - v['at'] > STEP_LOG_TTL]:
        del _step_log[old]


def read_prints(images) -> list[tuple[str, bytes]] | None:
    """Imagens (base64) que a página mandou, como (extensão, bytes); None se alguma não servir."""
    if not isinstance(images, list) or len(images) > PRINTS_MAX:
        return None
    prints = []
    for image in images:
        try:
            blob = base64.b64decode(image, validate=True)
        except (TypeError, ValueError):
            return None
        kind = image_type(blob)
        if not kind or len(blob) > PRINT_BYTES:
            return None
        prints.append((kind, blob))
    return prints


def save_prints(step_id: str, prints: list[tuple[str, bytes]]) -> list[str]:
    """Grava os prints só para o seu usuário e apaga os de mais de PRINTS_TTL. Podem ter dado sensível."""
    PRINTS.mkdir(parents=True, exist_ok=True)
    PRINTS.chmod(0o700)
    for old in PRINTS.iterdir():
        if re.fullmatch(r'[0-9a-f]{16}', old.name) and not old.is_symlink() and time.time() - old.stat().st_mtime > PRINTS_TTL:
            shutil.rmtree(old, ignore_errors=True)
    folder, paths = PRINTS / step_id, []
    folder.mkdir(mode=0o700, exist_ok=True)
    for number, (kind, blob) in enumerate(prints, 1):
        path = folder / f'{number}.{kind}'
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'wb') as stream:
            stream.write(blob)
        paths.append(str(path))
    return paths


def answer_step(message: dict) -> bool:
    action, comment = message.get('action'), message.get('comment') or ''
    if action not in ('ok', 'skip', 'fail', 'terminal') or not isinstance(comment, str):
        return False
    comment = comment.strip()[:COMMENT_MAX] if action == 'fail' else ''
    images = (message.get('images') or []) if action == 'fail' else []
    if action == 'fail' and not comment and not images:
        return False  # "Deu errado" sem dizer o que apareceu não ajuda o agente
    prints = read_prints(images)
    with _state_changed:
        entry = _steps.get(message.get('id'))
        if not entry or entry.get('decision'):
            return False
        try:
            paths = save_prints(entry['id'], prints) if prints else []
        except OSError:
            prints = None
        if prints is None:  # o passo continua na página, com o motivo e o rascunho
            entry['error'] = 'O print não foi aceito. Mande até 4 imagens PNG, JPEG, WebP ou GIF, de até 4 MB cada.'
            plans_changed()
            return False
        text = comment or ('veja o print' if paths else '')
        if paths:  # o caminho vai no texto: chega igual pelo hook do Claude e pela MCP do Codex/agy
            text += '\n\nPrints (abra antes de responder):\n' + '\n'.join(paths)
        entry['decision'] = {'action': action, 'comment': text}
        if action != 'terminal':
            log_step(entry, comment, len(paths))
        _state_changed.notify_all()
    return True


def notify_step(entry: dict) -> None:
    announce(f"Passo {entry['step']} de {entry['total']} esperando você", f"{entry['agent']} · {entry['project']}", '#testes', ': ')


def step_request(connection) -> None:
    """Conexão do plan_hook.py (Claude) ou do painel_mcp.py (Codex, agy): um passo de teste guiado."""
    try:
        entry = step_entry(json.loads(connection.recv(timeout=5)))
    except (TimeoutError, ValueError, ConnectionClosed):
        return
    if not entry or not accept(connection, entry, _steps):
        return
    notify_step(entry)
    wait_decision(connection, entry, _steps)


def terminal_action(connection, message: dict) -> dict:
    """Abre, encerra, renomeia, mostra numa janela ou cola print num terminal, a pedido da página. Devolve o que ela mostra."""
    kind = message.get('type')
    try:
        if not trusted(connection, connection.request):
            raise terminal.TerminalError('Só a página do painel pode mexer nos terminais.')
        if kind == 'terminal_open' and 'like' in message:  # o + da barra: outro igual ao que está aberto
            like = terminal.check(message['like'])
            running = next((a.get('kind', '') for a in _state.get('agents', []) if a.get('terminal') == like and not a.get('parent')), '')
            name = terminal.open_session(*terminal.settings(like, running))
        elif kind == 'terminal_open':
            agent, folder, resume = message.get('agent'), message.get('dir'), message.get('resume') or None
            if not isinstance(agent, str) or not isinstance(folder, str) or not isinstance(resume, (str, type(None))):
                raise terminal.TerminalError('Pedido inválido.')
            if resume and any(a.get('session_key') == f'{agent}:{resume}' and a.get('pid') and not a.get('terminal') and not a.get('detached')
                              for a in _state.get('agents', [])):
                raise terminal.TerminalError('Essa conversa ainda está aberta em outro terminal. Feche lá e tente de novo.')
            folder = folder.strip()
            if message.get('copy') is True and not resume:
                terminal.agent_command(agent)  # agente errado não pode deixar uma cópia para trás
                folder = terminal.worktree(os.path.expanduser(folder), agent)
            name = terminal.open_session(agent, folder, message.get('free') is True, resume)
        elif kind == 'terminal_close':
            name = message.get('name')
            terminal.close_session(name)
        elif kind == 'terminal_window':
            name = message.get('name')
            terminal.open_window(name)
        elif kind == 'terminal_rename':
            name = message.get('name')
            terminal.set_label(name, message.get('label'))
        elif kind == 'terminal_print':  # no WSL o agente não lê a área de transferência do Windows: recebe o caminho do arquivo
            name, prints = terminal.check(message.get('name')), read_prints(message.get('images'))
            if not prints:
                raise terminal.TerminalError('A imagem não foi aceita. Cole até 4, em PNG, JPEG, WebP ou GIF, de até 4 MB cada.')
            try:
                paths = save_prints(secrets.token_hex(8), prints)
            except OSError as error:
                raise terminal.TerminalError('Não foi possível gravar a imagem.') from error
            terminal.paste_text(name, ' '.join(paths) + ' ')
        else:
            raise terminal.TerminalError('Pedido inválido.')
    except terminal.TerminalError as error:
        return {'type': kind, 'error': str(error)}
    refresh_terminals()
    return {'type': kind, 'name': name}


def review_folder(folder) -> str:
    """Só pasta que o painel já conhece: projeto listado ou sessão que passou por aqui."""
    known = {*terminal.projects(), *(a.get('dir') for a in [*_state.get('agents', []), *_state.get('history', [])]), *(r['dir'] for r in revisao.current())}
    if not isinstance(folder, str) or not folder or folder not in known:
        raise revisao.ReviewError('Escolha um projeto da lista.')
    return folder


def review_action(connection, message: dict) -> dict:
    """Abre, encerra ou lê uma revisão, ou manda os comentários dela para o terminal de uma sessão, a pedido da página."""
    kind, folder = message['type'], message.get('dir')
    reply = {'type': kind, 'dir': folder}
    try:
        if not trusted(connection, connection.request):
            raise revisao.ReviewError('Abra o painel pelo ícone para revisar.')
        folder = review_folder(folder)
        if kind == 'review_open':
            reply.update(revisao.start(folder, message.get('mode') or 'work', PORT), asked=folder)
        elif kind == 'review_close':
            revisao.stop(folder)
        elif kind == 'review_comments':
            reply['comments'] = revisao.comments(folder)
            reply['text'] = revisao.message(reply['comments']) if reply['comments'] else ''
        elif kind == 'review_send':
            text, key = revisao.message(revisao.comments(folder)), message.get('session_key')
            agent = next((a for a in _state.get('agents', []) if key and a.get('session_key') == key and not a.get('parent')), {})
            if not Path(agent.get('dir') or '/').is_relative_to(folder):
                raise revisao.ReviewError('Essa sessão não está neste projeto.')
            terminal.send_line(session_terminal(key), text)
            reply['sent'] = agent['kind']
        else:
            raise revisao.ReviewError('Pedido inválido.')
    except (revisao.ReviewError, terminal.TerminalError) as error:
        reply['error'] = str(error)
    except OSError as error:
        reply['error'] = f'Não foi possível abrir a revisão: {error.strerror}'
    return reply


def terminal_connection(connection) -> None:
    """Conexão da página com um terminal: bytes nos dois sentidos e, em texto, o tamanho da tela."""
    try:
        first = json.loads(connection.recv(timeout=5))
        process, master = terminal.attach(first.get('name'), first.get('cols'), first.get('rows'))
    except (TimeoutError, ValueError, AttributeError, ConnectionClosed):
        return
    except (terminal.TerminalError, OSError) as error:
        connection.close(1008, str(error)[:100])
        return

    def output() -> None:
        try:
            while data := os.read(master, 65536):
                connection.send(data)
        except (OSError, ConnectionClosed):
            pass  # a sessão acabou ou a página fechou
        connection.close()

    reader = threading.Thread(target=output, daemon=True)
    reader.start()
    try:
        for message in connection:
            if isinstance(message, bytes):
                while message:
                    message = message[os.write(master, message):]
                continue
            try:
                size = json.loads(message)
                terminal.resize(master, size.get('cols'), size.get('rows'))
            except (ValueError, AttributeError):
                pass
    except (OSError, ConnectionClosed):
        pass
    finally:
        process.kill()  # solta só este lado: a sessão continua no tmux. Com terminate, ele trava ao se despedir se a tela estiver cheia
        process.wait()
        reader.join()
        os.close(master)


def wallpaper_request(connection) -> None:
    """Um envio ou uma exclusão de papel de parede, a pedido da página."""
    global _wallpapers
    try:
        request = json.loads(connection.recv(timeout=5))
        if request.get('op') == 'delete':
            ident = request.get('id')
            fundos.delete(ident)
        else:
            mini, blob = base64.b64decode(request.get('mini') or '', validate=True), connection.recv(timeout=60)
            if not isinstance(blob, bytes):
                return
            ident = fundos.save(blob, mini)
        reply = {'id': ident}
    except fundos.WallpaperError as error:
        reply = {'error': str(error)}
    except (TimeoutError, ValueError, TypeError, AttributeError, ConnectionClosed):
        return
    with _state_changed:
        _wallpapers = fundos.gallery()
        plans_changed()
    try:
        connection.send(json.dumps(reply))
    except ConnectionClosed:
        pass


def browser_name(name) -> str:
    """Nome de navegador que a página ou o agente pediu: o Geral ou o de um terminal aberto."""
    return name if name == navegador.GENERAL else terminal.check(name)


def browser_print(tab, message: dict) -> dict:
    """Print da página: vai para um terminal (caminho e endereço escritos nele, sem Enter) ou volta para a página do painel."""
    blob = tab.shot()
    target = message.get('terminal')
    if not target:
        return {'print': base64.b64encode(blob).decode()}
    name = terminal.check(target)
    path = save_prints(secrets.token_hex(8), [('jpg', blob)])[0]
    terminal.type_text(name, f'{path} (print de {tab.state().get("url", "")}) ')
    return {'printed': name}


def browser_connection(connection) -> None:
    """Conexão da página com um navegador: imagem em binário para cá, clique e tecla em JSON para lá."""
    try:
        first = json.loads(connection.recv(timeout=5))
        tab = _browser.open(browser_name(first.get('name')))
    except (TimeoutError, ValueError, AttributeError, ConnectionClosed):
        return
    except (navegador.BrowserError, terminal.TerminalError, OSError) as error:
        connection.close(1008, str(error).encode()[:120].decode(errors='ignore'))
        return
    gone = threading.Event()

    def output() -> None:
        version, frame_no = -1, -1
        try:
            while not gone.is_set():
                with _browser.lock:
                    _browser.lock.wait_for(lambda: gone.is_set() or tab.version != version or tab.frame_no != frame_no, timeout=20)
                    news, picture = tab.version != version, tab.frame if tab.frame_no != frame_no else None
                    version, frame_no, ack = tab.version, tab.frame_no, tab.ack
                    if picture:
                        tab.ack = None
                if gone.is_set():
                    return
                if news:
                    connection.send(json.dumps(tab.state()))
                if picture:
                    connection.send(picture)
                    if ack:  # só depois de enviar: rede ou página lenta pula quadro em vez de atrasar
                        _browser.post('Page.screencastFrameAck', {'sessionId': ack[1]}, ack[0])
        except ConnectionClosed:
            pass

    tab.watch(True)
    writer = threading.Thread(target=output, daemon=True)
    writer.start()
    try:
        for message in connection:
            try:
                message = json.loads(message)
                if not isinstance(message, dict):
                    continue
                reply = browser_print(tab, message) if message.get('type') == 'print' else tab.act(message)
                if reply:
                    connection.send(json.dumps(reply))
            except ValueError:
                continue
            except (navegador.BrowserError, terminal.TerminalError, OSError) as error:
                tab.say(str(error))
    except ConnectionClosed:
        pass
    finally:
        tab.watch(False)
        with _browser.lock:
            gone.set()
            _browser.lock.notify_all()
        writer.join()


def agent_browser(connection) -> None:
    """Uma ação do agente (painel_mcp.py) no navegador do terminal dele."""
    try:
        request = json.loads(connection.recv(timeout=5))
        name, args = terminal.check(request.get('terminal')), request.get('args')
        reply = _browser.open(name).agent(str(request.get('op')), args if isinstance(args, dict) else {})
    except (TimeoutError, ValueError, AttributeError, ConnectionClosed):
        return
    except (navegador.BrowserError, terminal.TerminalError, OSError) as error:
        reply = {'error': str(error)}
    try:
        connection.send(json.dumps(reply))
    except ConnectionClosed:
        pass


def slow_requests(connection, waiting: queue.SimpleQueue) -> None:
    """Pedidos da página que chamam outro programa, um de cada vez: enquanto respondem, as suas decisões continuam valendo na hora."""
    while message := waiting.get():
        name, action = ('review_result', review_action) if message['type'].startswith('review_') else ('memory_result', memory_action)
        try:
            connection.send(json.dumps({name: action(connection, message)}))
        except ConnectionClosed:
            return


def read_decisions(connection, closed: threading.Event) -> None:
    waiting = queue.SimpleQueue()
    threading.Thread(target=slow_requests, args=(connection, waiting), daemon=True).start()
    try:
        for message in connection:
            try:
                message = json.loads(message)
            except ValueError:
                continue
            if isinstance(message, dict) and str(message.get('type')).startswith('terminal_'):
                connection.send(json.dumps({'terminal_result': terminal_action(connection, message)}))
            elif isinstance(message, dict) and (str(message.get('type')).startswith('review_') or message.get('type') in ('memory_search', 'memory_page')):
                waiting.put(message)
            else:
                decide(message, trusted(connection, connection.request))
    except ConnectionClosed:
        pass
    finally:
        waiting.put(None)
        closed.set()  # a página fechou: o laço de envio para na hora, sem esperar o próximo ping
        with _state_changed:
            _state_changed.notify_all()


def page(connection) -> None:
    """Conexão da página: manda o estado a cada coleta e os planos e passos de teste assim que mudam.

    A página também manda as decisões de plano e as respostas dos passos. Site de fora não chega aqui: o `serve` recusa
    navegador com Origin diferente do painel, e processo local já tem o mesmo acesso que o usuário.
    """
    global _pages
    closed = threading.Event()
    about = {'wsl': wsl.ON, 'control': trusted(connection, connection.request)}  # sem controle, a página só mostra
    with _state_changed:
        _pages += 1
    threading.Thread(target=read_decisions, args=(connection, closed), daemon=True).start()
    previous = version = None
    try:
        while not closed.is_set():
            with _state_changed:
                _state_changed.wait_for(lambda: closed.is_set() or _state is not previous or _plans_version != version, timeout=20)
                current, current_version = _state, _plans_version
                plans = [{k: v for k, v in p.items() if k != 'decision'} for p in _plans.values() if not p.get('decision')]
                steps = [{k: v for k, v in p.items() if k != 'decision'} for p in _steps.values() if not p.get('decision')]
                step_log = {k: {**v, 'steps': list(v['steps'])} for k, v in _step_log.items()}
                terminals, wallpapers, notices = _terminals, _wallpapers, list(_notices)
            if closed.is_set():
                break
            if current is not previous or current_version != version:
                connection.send(json.dumps({**current, **about, 'plans': plans, 'steps': steps, 'step_log': step_log, 'notices': notices,
                                            'terminals': terminals, 'wallpapers': wallpapers,
                                            'page': max(STARTED, INDEX.stat().st_mtime_ns) // 1_000_000}))  # versão da página
                previous, version = current, current_version
            else:
                connection.ping()
    except ConnectionClosed:
        pass
    finally:
        with _state_changed:
            _pages -= 1


def websocket(connection) -> None:
    {'/plano': plan_request, '/comando': command_request, '/documento': doc_request, '/passo': step_request, '/terminal': terminal_connection,
     '/navegador': browser_connection, '/agente-navegador': agent_browser,
     '/fundo': wallpaper_request}.get(connection.request.path, page)(connection)


def create_server(port=PORT):
    return serve(websocket, '127.0.0.1', port, process_request=http_response,
                 origins=[f'http://127.0.0.1:{port}', f'http://localhost:{port}', None],
                 max_size=64 * 1024 * 1024)  # cabem um papel de parede (fundos.FILE_MAX) e PRINTS_MAX prints em base64


if __name__ == '__main__':
    if '--once' in sys.argv:
        print(json.dumps({**collect(), 'usage': usage(time.time()), 'pulls': github.pull_requests(time.time())}, ensure_ascii=False, indent=2))
        sys.exit(0)
    threading.Thread(target=loop, daemon=True).start()
    print(f'Painel em http://127.0.0.1:{PORT}')
    with create_server() as server:
        server.serve_forever()
