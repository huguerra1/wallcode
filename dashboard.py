"""Dados de apresentação e histórico local das tarefas do painel."""
import hashlib
import json
import re
import time
from pathlib import Path, PureWindowsPath


def timestamp(value):
    from datetime import datetime
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, AttributeError):
        return None


def clean_text(text):
    text = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', str(text or ''))
    if re.search(r'<(?:local-command|system-reminder|environment_context|INSTRUCTIONS)', text, re.I):
        return ''
    text = re.sub(r'</?image\b[^>]*>', '', text, flags=re.I)
    text = re.sub(r'\[Image\s*#?\d+\]', '', text, flags=re.I)
    return re.sub(r'\s+', ' ', text).strip()


def text_of(payload):
    content = payload.get('content')
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return ' '.join(c.get('text', '') for c in content if isinstance(c, dict)).strip()
    return ''


def short(text, size=95):
    return text[:size] + ('…' if len(text) > size else '')


def first_request(item, text):
    """Texto de uma mensagem do Claude que serve de título da sessão, ou '' se não foi você que pediu algo nela."""
    if item.get('isMeta') or item.get('isCompactSummary') or text.startswith('[Request interrupted'):
        return ''
    origin = item.get('origin')
    human = origin.get('kind') == 'human' if isinstance(origin, dict) else None
    if human is False:  # aviso de tarefa em segundo plano, por exemplo
        return ''
    command = re.search(r'<command-name>(.*?)</command-name>', text)
    if not command:
        return clean_text(text)
    args = re.search(r'<command-args>(.*?)</command-args>', text)
    args = args.group(1).strip() if args else ''
    if human:  # skill: "/deploy 124"
        return f'{command.group(1).strip()} {args}'.strip()
    return args if command.group(1).strip() == '/plan' else ''  # /clear e /model não dizem do que é a sessão


def action_text(raw):
    text = str(raw or '').lower()
    if 'exitplanmode' in text:
        return 'Aguardando aprovação do plano'
    if any(x in text for x in ('request_user_input', 'askuserquestion')):
        return 'Aguardando sua resposta'
    if any(x in text for x in ('pytest', 'unittest', 'npm test', 'ng test', 'pest', 'vitest')):
        return 'Executando testes'
    if any(x in text for x in ('apply_patch', 'editando', 'write_file', 'edit file', 'str_replace', 'fs_write', 'fs_append')):
        return 'Alterando arquivos'
    if any(x in text for x in ('git status', 'git diff', 'git log', 'git fetch')):
        return 'Conferindo o repositório'
    if any(x in text for x in ('read', 'cat ', 'sed ', 'rg ', 'ls ')):
        return 'Consultando arquivos'
    if any(x in text for x in ('write_stdin', 'cell_id', 'session_id')):
        return 'Acompanhando um comando'
    return 'Executando uma ferramenta' if text else 'Sem ação detalhada disponível'


def folder_name(path):
    """Última pasta do caminho. O de uma sessão do Windows (`C:\\...`) usa a outra barra."""
    path = str(path or '')
    return (PureWindowsPath(path) if re.match(r'[A-Za-z]:\\|\\\\', path) else Path(path)).name


def decorate(agent, now=None):
    now = now or time.time()
    result = dict(agent)
    task = agent.get('task') or {}
    prompt = clean_text(agent.get('prompt'))
    if prompt.startswith('(ainda sem sessão'):
        prompt = ''
    project = folder_name(agent.get('dir')) or 'Sem projeto'
    result['project'] = project
    result['title'] = (short(prompt) if prompt else 'Sessão sem tarefa identificada')
    result['action'] = action_text(agent.get('step'))
    result['has_task'] = bool(prompt)
    activity = 'working'
    reason = 'Há atividade recente no registro da sessão.'
    if agent['status'] in ('terminou', 'interrompido'):
        activity = 'completed' if agent['status'] == 'terminou' else 'interrupted'
        reason = 'Tarefa concluída.' if activity == 'completed' else 'O processo encerrou sem conclusão registrada.'
    elif task.get('waiting'):
        activity, reason = 'waiting', 'O agente pediu uma resposta ou aprovação sua.'
    elif task.get('finished_at') or (agent.get('final') and agent['status'] == 'parado'):
        activity, reason = 'waiting', 'Tarefa concluída; aguardando uma nova instrução.'
    elif not prompt:
        activity, reason = 'unknown', 'Processo aberto; não há registro de tarefa associado.'
    elif agent['status'] == 'parado' and task.get('active') is False:
        activity, reason = 'waiting', 'Sessão ociosa; aguardando uma nova instrução.'
    elif agent['status'] == 'parado':
        activity, reason = 'stalled', 'Sem atividade recente. Pode estar executando um comando longo; travamento não confirmado.'
    result.update(activity=activity, reason=reason, asking=activity == 'waiting' and bool(task.get('waiting')))
    start, end = task.get('started_at'), task.get('finished_at')
    result['task_started_at'] = start
    result['task_finished_at'] = end
    result['task_duration'] = max(0, int((end or now) - start)) if start else None
    return result


class History:
    def __init__(self, path):
        self.path = Path(path)
        self.previous = {}
        try:
            saved = json.loads(self.path.read_text())
            self.records = {item['key']: item for item in saved if isinstance(item, dict) and item.get('key')}
        except (OSError, ValueError, TypeError):
            self.records = {}

    def add(self, agent, end, interrupted=False):
        if not agent.get('has_task') or not end:
            return
        token = f"{agent.get('session_key', agent['key'])}:{agent.get('task_started_at')}:{end}"
        key = 'history:' + hashlib.sha256(token.encode()).hexdigest()[:24]
        # O plano, o que o agente disse, o terminal e os pedidos que dão título a ele são da sessão aberta, não de cada turno.
        self.records[key] = {**{k: v for k, v in agent.items() if k not in ('plan', 'said', 'terminal', 'first', 'last', 'asked_at', 'asking')}, 'key': key, 'pid': None, 'completed': [],
                             'status': 'interrompido' if interrupted else 'terminou',
                             'activity': 'interrupted' if interrupted else 'completed',
                             'task_finished_at': end, 'recorded_at': end,
                             'reason': 'Processo encerrado sem conclusão registrada.' if interrupted else 'Tarefa concluída.'}

    def update(self, state, now=None, closed=()):
        """`closed` são sessões que não estão em `agents`: delas só entram as tarefas concluídas."""
        now = now or time.time()
        before = json.dumps(self.records, sort_keys=True)
        agents = state['agents']
        for agent in [*closed, *agents]:
            for task in agent.get('completed', []):
                entry = decorate({**agent, 'prompt': task['prompt'], 'final': task['final'],
                                  'task': task, 'status': 'terminou'}, now)
                self.add(entry, task['finished_at'])
        for agent in agents:
            if agent.get('task_finished_at'):
                self.add(agent, agent['task_finished_at'])
            elif agent['status'] in ('terminou', 'interrompido'):
                end = now - agent.get('idle', 0)  # muda de fração a cada coleta: a mesma tarefa não pode entrar de novo
                if not any(r.get('session_key') == agent.get('session_key', agent['key']) and r.get('task_started_at') == agent.get('task_started_at')
                           and abs(r['recorded_at'] - end) < 5 for r in self.records.values()):
                    self.add(agent, end, agent['status'] == 'interrompido')
        current = {a['key']: a for a in agents if a.get('pid')}
        pids = {a['pid'] for a in current.values()}
        for key, previous in self.previous.items():
            if key not in current and previous.get('pid') not in pids and not previous.get('task_finished_at'):
                self.add(previous, now, interrupted=True)
        self.previous = current
        self.records = dict(sorted(
            ((key, value) for key, value in self.records.items() if value.get('recorded_at', 0) >= now - 7 * 86400),
            key=lambda item: item[1]['recorded_at'], reverse=True)[:300])
        if json.dumps(self.records, sort_keys=True) != before:
            temporary = self.path.with_suffix('.tmp')
            try:
                with temporary.open('w') as stream:
                    temporary.chmod(0o600)
                    json.dump(list(self.records.values()), stream, ensure_ascii=False)
                temporary.replace(self.path)
            except OSError:
                state = {**state, 'history_error': 'Não foi possível salvar o histórico local.'}
        return {**state, 'agents': [{k: v for k, v in a.items() if k not in ('completed', 'task')} for a in agents], 'history': list(self.records.values())}
