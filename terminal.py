"""Terminais da aba Terminal: sessões do devtator dentro de um tmux só do painel."""
import fcntl
import json
import os
import pty
import re
import shlex
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

from dashboard import short

HOME = Path.home()
SOCKET = 'painel'
CONF = Path(__file__).with_name('tmux.conf')
MCP = Path(__file__).with_name('painel_mcp.py')
DEVTATOR = HOME / '.local' / 'bin' / 'devtator'  # caminho completo: o PATH do serviço não tem ~/.local/bin
# Escopo próprio do systemd: sem ele, reiniciar o painel mataria o tmux e todas as sessões.
SCOPE = ['systemd-run', '--user', '--scope', '--collect', '--quiet']
ROOTS = (Path('/var/www'), HOME / 'dev', HOME / 'tools')  # onde procurar projetos
DEPTH = 3  # níveis de pasta abaixo de cada raiz
PROJECTS_TTL = 60
UUID = re.compile(r'[\da-f]{8}(-[\da-f]{4}){3}-[\da-f]{12}', re.I)
NAME = re.compile(r'[a-z0-9-]{1,60}')

# A página manda só o identificador; o comando sai sempre daqui.
AGENTS = {
    'claude': {'label': 'Claude', 'command': 'claude', 'free': '--dangerously-skip-permissions', 'resume': '--resume {}'},
    'codex': {'label': 'Codex', 'command': 'codex', 'free': '--dangerously-bypass-approvals-and-sandbox', 'resume': 'resume {}'},
    'gemini': {'label': 'Gemini', 'command': 'agy', 'free': '--dangerously-skip-permissions'},
    'kiro': {'label': 'Kiro', 'command': 'kiro-cli chat', 'free': '--trust-all-tools'},
    'shell': {'label': 'Só o shell', 'command': 'bash'},
}
_projects: tuple[float, list[str]] = (0, [])


class TerminalError(Exception):
    """Pedido recusado; a mensagem aparece na página."""


def desktop() -> list[str]:
    """Variáveis da tela para o tmux: o serviço do painel não tem, e sem elas o agente não lê o print copiado."""
    try:
        lines = subprocess.run(['systemctl', '--user', 'show-environment'], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    wanted = re.findall(r'^(?:DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|DBUS_SESSION_BUS_ADDRESS|XDG_RUNTIME_DIR)=[\w:/.,=-]+$', lines, re.M)
    return [part for line in wanted for part in ('-e', line)]


def tmux(*args: str, scope: bool = False) -> subprocess.CompletedProcess:
    command = [*(SCOPE if scope else []), 'tmux', '-L', SOCKET, '-u', '-f', str(CONF), *args]
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(command, 1, '', str(error))


def browser_flags(agent: str, name: str) -> str:
    """Liga o navegador do painel ao agente que nasce aqui, sem mexer na configuração dele."""
    command, args = sys.executable, ['-I', str(MCP)]
    env = {'PAINEL_TERMINAL': name}
    if agent == 'claude':
        config = json.dumps({'mcpServers': {'navegador': {'command': command, 'args': args, 'env': env}}})
        return f'--mcp-config {shlex.quote(config)} --allowedTools mcp__navegador'
    if agent == 'codex':  # o valor é TOML; texto em JSON também é texto em TOML
        values = {'command': json.dumps(command), 'args': json.dumps(args), 'env': '{PAINEL_TERMINAL=%s}' % json.dumps(name), 'default_tools_approval_mode': '"approve"'}
        return ' '.join('-c ' + shlex.quote(f'mcp_servers.navegador.{key}={value}') for key, value in values.items())
    return ''


def agent_command(agent: str, free: bool = False, resume: str | None = None, name: str = '') -> str:
    spec = AGENTS.get(agent)
    if not spec:
        raise TerminalError('Agente desconhecido.')
    parts = [spec['command']]
    if free and spec.get('free'):
        parts.append(spec['free'])
    if name and (flags := browser_flags(agent, name)):
        parts.append(flags)
    if resume:
        if not spec.get('resume') or not UUID.fullmatch(resume):
            raise TerminalError('Esta conversa não pode ser retomada pelo painel.')
        parts.append(spec['resume'].format(resume))
    return ' '.join(parts)


def sessions() -> list[dict]:
    fields = '#{session_name}|#{pane_pid}|#{session_created}|#{session_attached}|#{@agente}|#{@retoma}|#{@pasta}|#{@titulo}|#{pane_title}'
    out = []
    for line in tmux('list-sessions', '-F', fields).stdout.splitlines():
        parts = line.split('|', 8)
        if len(parts) < 9 or not parts[1].isdigit():
            continue
        name, pid, created, attached, agent, resume, folder, label, title = parts
        out.append({'name': name, 'pid': int(pid), 'created_at': int(created or 0), 'attached': int(attached or 0),
                    'agent': AGENTS.get(agent, {}).get('label', ''), 'resume': resume, 'dir': folder, 'label': label, 'title': title})
    return sorted(out, key=lambda s: s['created_at'])  # a mais antiga em cima; o tmux devolve em ordem alfabética


def free_name(folder: Path, taken: set[str]) -> str:
    base = re.sub(r'[^a-z0-9]+', '-', folder.name.lower()).strip('-')[:40] or 'terminal'
    return next(name for n in range(1, 1000) if (name := base if n == 1 else f'{base}-{n}') not in {*taken, 'geral'})  # 'geral' é o navegador que não é de nenhum terminal


def worktree(folder: str, agent: str) -> str:
    """Cria uma cópia do repositório ao lado dele, numa branch própria, para dois agentes não mexerem nos mesmos arquivos. Devolve a pasta.

    Ela começa do último commit. Ninguém aqui a apaga: isso é com você, depois de juntar o que ela tem."""
    if agent not in AGENTS:
        raise TerminalError('Agente desconhecido.')

    def git(*args: str, timeout: int = 10) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(['git', '-C', folder, *args], capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            return subprocess.CompletedProcess(args, 1, '', str(error))
    if not folder.startswith('/') or not os.path.isdir(folder):
        raise TerminalError('Essa pasta não existe.')
    root = Path(git('rev-parse', '--show-toplevel').stdout.strip() or '/')
    if root == Path('/') or git('rev-parse', '--verify', '-q', 'HEAD').returncode:
        raise TerminalError('Para abrir em cópia separada, a pasta precisa ser um repositório do Git com pelo menos um commit.')
    for number in range(1, 100):
        copy, branch = root.with_name(f'{root.name}-{agent}-{number}'), f'agente/{agent}/{number}'
        if not copy.exists() and git('show-ref', '--verify', '-q', f'refs/heads/{branch}').returncode:
            break
    else:
        raise TerminalError('Há cópias demais desse projeto. Apague as que não usa com git worktree remove.')
    done = git('worktree', 'add', '-q', '-b', branch, str(copy), timeout=120)
    if done.returncode:
        raise TerminalError('O Git não criou a cópia: ' + (done.stderr.strip()[-300:] or 'sem detalhe'))
    inside = copy / os.path.relpath(os.path.realpath(folder), os.path.realpath(root))
    return os.path.normpath(inside) if inside.is_dir() else str(copy)


def open_session(agent: str, folder: str, free: bool = False, resume: str | None = None) -> str:
    """Abre o devtator na pasta, com o agente, e devolve o nome da sessão do tmux."""
    agent_command(agent, free, resume)  # recusa o pedido errado antes de olhar a pasta
    path = Path(folder).expanduser() if folder else None
    if not path or not path.is_absolute() or not path.is_dir():
        raise TerminalError('Essa pasta não existe.')
    if not DEVTATOR.is_file():
        raise TerminalError(f'O devtator não está em {DEVTATOR}. Veja "Aba Terminal" no README.')
    current = sessions()
    if resume and (same := next((s for s in current if s['resume'] == resume), None)):
        return same['name']  # já retomada: entra nela em vez de abrir duas vezes
    name = free_name(path, {s['name'] for s in current})
    command = agent_command(agent, free, resume, name)
    # `bash -i` dá o mesmo PATH do seu terminal (o Codex mora no nvm). Se sair com erro, a tela espera para você ler.
    script = (f'{shlex.quote(str(DEVTATOR))} --abrir {shlex.quote(str(path))} --com {shlex.quote(command)}'
              ' || read -rp "O programa saiu com erro ($?). Enter fecha. "')
    # Com `;`, o tmux cria a sessão e grava os dados dela num pedido só: a lista nunca a vê pela metade.
    result = tmux('new-session', '-d', '-s', name, '-x', '160', '-y', '45', '-c', str(path), *desktop(), 'bash', '-ic', script, ';',
                  'set-option', '-t', name, '@pasta', str(path), ';', 'set-option', '-t', name, '@agente', agent, ';',
                  'set-option', '-t', name, '@retoma', resume or '', scope=True)
    if result.returncode:
        raise TerminalError('O tmux não abriu a sessão: ' + (result.stderr.strip()[:300] or 'sem detalhe'))
    return name


def settings(name: str, running: str = '') -> tuple[str, str, bool]:
    """Agente, pasta e "sem pedir permissão" de um terminal aberto, para abrir outro igual.

    O aberto pelo `dev` não guarda agente nem pasta: vale o que está rodando nele (`running`) e onde ele nasceu, pedindo permissão."""
    lines = tmux('list-panes', '-s', '-t', '=' + check(name), '-F', '#{@agente}|#{@pasta}|#{session_path}|#{pane_start_command}').stdout.splitlines()
    panes = [parts for line in lines if len(parts := line.split('|', 3)) == 4]
    if not panes:
        raise TerminalError('Esse terminal não está mais aberto.')
    agent, folder, born = panes[0][:3]
    agent = agent or next((key for key, spec in AGENTS.items() if spec['label'] == running), 'shell')
    spec = AGENTS.get(agent, {})
    free = bool(spec.get('free')) and any(f"{spec['command']} {spec['free']}" in pane[3] for pane in panes)
    return agent, folder or born, free


def check(name) -> str:
    if not isinstance(name, str) or not NAME.fullmatch(name) or tmux('has-session', '-t', '=' + name).returncode:
        raise TerminalError('Esse terminal não está mais aberto.')
    return name


def set_label(name: str, text, keep: bool = False) -> None:
    """Título do terminal na página. Fica no tmux, então sobrevive ao reinício do painel. Vazio volta ao primeiro pedido.

    Com `keep`, não troca um título que já existe: o automático nunca passa por cima do que você escreveu."""
    if not isinstance(text, str):
        raise TerminalError('Pedido inválido.')
    # `|` separa os campos em `sessions`, e um `;` no fim seria outro comando do tmux
    label = short(' '.join(''.join(c if c.isprintable() else ' ' for c in text).replace('|', '/').split())).rstrip('; ')
    target = ('-t', '=' + check(name) + ':')
    if label:
        tmux('set-option', '-qo' if keep else '-q', *target, '--', '@titulo', label)
    elif not keep:
        tmux('set-option', '-qu', *target, '@titulo')


def close_session(name: str) -> None:
    tmux('kill-session', '-t', '=' + check(name))


def type_text(name: str, text: str) -> None:
    """Escreve no terminal como se você digitasse, sem Enter. Tecla de controle não passa."""
    tmux('send-keys', '-t', '=' + check(name) + ':', '-l', '--', ''.join(c for c in text if c.isprintable()))


def paste_text(name: str, text: str) -> None:
    """Cola no terminal, sem Enter. Diferente de digitar: o Claude troca o caminho de uma imagem colada pela própria imagem."""
    target, text = '=' + check(name) + ':', ''.join(c for c in text if c.isprintable())
    tmux('set-buffer', '-b', 'painel', '--', text, ';', 'paste-buffer', '-p', '-d', '-b', 'painel', '-t', target)


def send_line(name: str, text: str) -> None:
    """Escreve e aperta Enter. A pausa evita que o agente leia o Enter como parte de um texto colado."""
    type_text(name, text)
    time.sleep(.4)
    if tmux('send-keys', '-t', '=' + check(name) + ':', 'Enter').returncode:
        raise TerminalError('O texto foi escrito no terminal, mas não foi enviado. Aperte Enter lá.')


def open_window(name: str) -> None:
    """Abre a mesma sessão numa janela do sistema. É um serviço do usuário: não morre com o painel."""
    command = ['systemd-run', '--user', '--collect', '--quiet', 'x-terminal-emulator', '-x',
               'tmux', '-L', SOCKET, '-u', 'attach-session', '-t', '=' + check(name)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TerminalError(f'Não foi possível abrir a janela: {error}') from error
    if result.returncode:
        raise TerminalError('Não foi possível abrir a janela: ' + result.stderr.strip()[:300])


def projects(now: float | None = None) -> list[str]:
    """Repositórios git nas pastas de projeto, até DEPTH níveis."""
    global _projects
    now = now or time.time()
    if now - _projects[0] < PROJECTS_TTL:
        return _projects[1]
    found = []

    def visit(folder: Path, depth: int) -> None:
        try:
            if depth and (folder / '.git').exists():
                found.append(str(folder))
                return
            if depth < DEPTH:
                for child in folder.iterdir():
                    if not child.name.startswith('.') and child.name not in ('node_modules', 'vendor') \
                            and child.is_dir() and not child.is_symlink():
                        visit(child, depth + 1)
        except OSError:
            pass  # pasta sem permissão de leitura

    for root in ROOTS:
        visit(root, 0)
    _projects = (now, sorted(found))
    return _projects[1]


def owners(pids: set[int], current: list[dict]) -> dict[int, str]:
    """Em que terminal cada processo roda, subindo pelos pais (agente -> devtator -> tmux)."""
    if not current or not pids:
        return {}
    try:
        lines = subprocess.run(['ps', '-eo', 'pid=,ppid='], capture_output=True, text=True, timeout=10).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return {}
    parents = {int(pid): int(parent) for pid, parent in (line.split() for line in lines)}
    panes, out = {s['pid']: s['name'] for s in current}, {}
    for pid in pids:
        step = pid
        while step and step not in panes:
            step = parents.get(step, 0)
        if step:
            out[pid] = panes[step]
    return out


def resize(fd: int, cols, rows) -> None:
    if all(isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 1000 for n in (cols, rows)):
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))


def attach(name: str, cols, rows) -> tuple[subprocess.Popen, int]:
    """Liga um pseudo-terminal à sessão. Encerrar o processo devolvido só solta este lado; a sessão continua."""
    check(name)
    master, slave = pty.openpty()
    try:
        resize(master, cols, rows)
        process = subprocess.Popen(['setsid', '--ctty', 'tmux', '-L', SOCKET, '-u', 'attach-session', '-t', '=' + name],
                                   stdin=slave, stdout=slave, stderr=slave,
                                   env={**os.environ, 'TERM': 'xterm-256color', 'COLORTERM': 'truecolor'})
    except BaseException:
        os.close(master)
        raise
    finally:
        os.close(slave)
    return process, master


def peer_uid(port: int, server_port: int) -> int | None:
    """Usuário do Linux dono da outra ponta de uma conexão em 127.0.0.1."""
    local, remote = f'0100007F:{port:04X}', f'0100007F:{server_port:04X}'
    try:
        lines = Path('/proc/net/tcp').read_text().splitlines()[1:]
    except OSError:
        return None
    return next((int(f[7]) for f in map(str.split, lines) if f[1] == local and f[2] == remote), None)
