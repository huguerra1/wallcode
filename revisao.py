"""Aba Revisão: o diff de um projeto na página do Hunk (hunk.dev), com os seus comentários de volta para o agente.

Um `hunk diff --web` por projeto, enquanto a revisão estiver aberta. Ele só lê o repositório. Os comentários moram na memória dele: encerrar
a revisão os apaga. O endereço da página leva uma chave de acesso, então só vai para quem passa por `trusted()`, e nunca para o log.
"""
import json
import os
import queue
import re
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HUNK = Path.home() / '.local/share/wallcode/programas/node_modules/hunkdiff-linux-x64/bin/hunk'
PORT = 47658  # um serviço só do painel: o Hunk que você abrir no terminal usa o 47657
START = 15  # segundos para o Hunk dizer o endereço
MAX = 5  # revisões abertas ao mesmo tempo
TEXT_MAX = 8_000  # caracteres dos comentários que vão para o terminal
MODES = {'work': 'mudanças sem commit', 'commit': 'último commit e o que veio depois', 'branch': 'branch inteira'}
URL = re.compile(r'http://127\.0\.0\.1:\d+/review/[\w-]+/#capability=[\w.~-]+')

_open: dict[str, dict] = {}  # raiz do repositório -> processo, endereço e o que está em revisão
_lock = threading.Lock()  # uma abertura ou encerramento por vez


class ReviewError(Exception):
    """Pedido recusado; a mensagem aparece na página."""


def environment(folder: str, panel: int) -> dict:
    env = {**os.environ, 'HUNK_MCP_PORT': str(PORT), 'DO_NOT_TRACK': '1', 'HUNK_DISABLE_ANALYTICS': '1',
           'HUNK_REVIEW_FRAME_ORIGINS': f'http://127.0.0.1:{panel},http://localhost:{panel}'}
    if folder.startswith('/mnt/'):  # projeto do Windows: sem isto, o fim de linha e a permissão de lá fazem todo arquivo parecer mudado
        env.update(GIT_CONFIG_COUNT='2', GIT_CONFIG_KEY_0='core.autocrlf', GIT_CONFIG_VALUE_0='true', GIT_CONFIG_KEY_1='core.filemode', GIT_CONFIG_VALUE_1='false')
    return env


def git(folder: str, *args: str) -> str:
    try:
        done = subprocess.run(['git', '-C', folder, *args], capture_output=True, text=True, timeout=20, env=environment(folder, 0))
    except (OSError, subprocess.TimeoutExpired):
        return ''
    return done.stdout.strip() if done.returncode == 0 else ''


def linux_path(folder: str) -> str:
    """Pasta como o WSL a vê: `C:\\dev\\loja` é /mnt/c/dev/loja."""
    match = re.match(r'([A-Za-z]):[\\/]', folder)
    return f'/mnt/{match[1].lower()}/' + folder[3:].replace('\\', '/') if match else folder


def repository(folder: str) -> str:
    path = linux_path(folder)
    root = git(path, 'rev-parse', '--show-toplevel') if os.path.isdir(path) else ''
    if not root:
        raise ReviewError('Essa pasta não é um repositório do Git.')
    return root


def target(root: str, mode: str) -> list[str]:
    """O que o Hunk compara com os arquivos de agora."""
    if mode == 'commit':
        base = git(root, 'rev-parse', '--verify', '-q', 'HEAD~1')
        if not base:
            raise ReviewError('Esse repositório só tem um commit.')
    elif mode == 'branch':
        main = next((ref for ref in ('origin/HEAD', 'origin/main', 'origin/master', 'main', 'master') if git(root, 'rev-parse', '--verify', '-q', ref)), '')
        base = git(root, 'merge-base', main, 'HEAD') if main else ''
        if not base:
            raise ReviewError('Não achei a branch principal desse repositório.')
    elif mode == 'work':
        base = ''
    else:
        raise ReviewError('Pedido inválido.')
    changed = git(root, 'status', '--porcelain') or base and git(root, 'diff', '--name-only', base)
    if not changed:
        raise ReviewError(f'Nada para revisar: não há {"diferença nesse trecho" if base else "mudança sem commit"}.')
    return [base] if base else []


def alive(root: str) -> dict | None:
    review = _open.get(root)
    if review and review['proc'].poll() is not None:
        _open.pop(root, None)
        return None
    return review


def current() -> list[dict]:
    """Revisões abertas, sem o endereço: isto vai no estado, que toda página recebe."""
    return [{'dir': root, 'mode': review['mode']} for root in list(_open) if (review := alive(root))]


def framed(url: str) -> bool:
    """A página do Hunk aceita aparecer dentro do painel? Só a partir do 0.27; antes, ela abre em janela própria."""
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url.partition('#')[0], timeout=5) as answer:
            policy = answer.headers.get('Content-Security-Policy') or ''
            return not answer.headers.get('X-Frame-Options') and "frame-ancestors 'none'" not in policy
    except (OSError, ValueError, urllib.error.URLError):
        return False


def start(folder: str, mode: str, panel: int) -> dict:
    """Abre a revisão de um projeto, ou devolve a que já está aberta."""
    if not HUNK.is_file():
        raise ReviewError('O Hunk não está instalado. Veja "Aba Revisão" no README.')
    with _lock:
        root = repository(folder)
        if review := alive(root):
            if review['mode'] != mode:
                raise ReviewError(f'Já há uma revisão desse projeto aberta ({MODES[review["mode"]]}). Encerre-a antes de abrir outra.')
            return shown(root, review)
        if len(current()) >= MAX:
            raise ReviewError(f'Já há {MAX} revisões abertas. Encerre uma antes.')
        proc = subprocess.Popen([str(HUNK), 'diff', *target(root, mode), '--web', '--no-open', '--no-extensions'], cwd=root, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=environment(root, panel), start_new_session=True)
        lines: queue.Queue = queue.Queue()

        def read() -> None:
            with proc.stdout as stream:
                for line in stream:
                    lines.put(line)
            lines.put('')
        threading.Thread(target=read, daemon=True).start()
        end, url = time.monotonic() + START, None
        while not url and (left := end - time.monotonic()) > 0:
            try:
                line = lines.get(timeout=left)
            except queue.Empty:
                break
            if not line:
                break
            url = URL.search(line)
        if not url:
            proc.kill()
            proc.wait()
            raise ReviewError('O Hunk não abriu a revisão.')
        _open[root] = {'proc': proc, 'url': url[0], 'mode': mode, 'embed': framed(url[0])}
        return shown(root, _open[root])


def shown(root: str, review: dict) -> dict:
    return {'dir': root, 'mode': review['mode'], 'url': review['url'], 'embed': review['embed']}


def comments(root: str) -> list[dict]:
    """Os seus comentários, na ordem dos arquivos. O que um agente escreveu no Hunk não entra."""
    if not alive(root):
        raise ReviewError('Essa revisão não está mais aberta.')
    try:
        done = subprocess.run([str(HUNK), 'session', 'comment', 'list', '--repo', root, '--type', 'user', '--json'],
                              cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, env=environment(root, 0))
        notes = json.loads(done.stdout)['comments']
        out = []
        for note in notes:
            new = isinstance(note.get('newRange'), list)
            out.append({'file': str(note['filePath']), 'line': int((note.get('newRange') or note.get('oldRange') or [0])[0]), 'old': not new,
                        'text': str(note['body']).strip()})
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        raise ReviewError('O Hunk não devolveu os comentários. Tente de novo.') from error
    return sorted((note for note in out if note['text']), key=lambda note: (note['file'], note['line']))


def message(notes: list[dict]) -> str:
    """Os comentários numa linha só: no terminal, uma quebra de linha enviaria pela metade."""
    if not notes:
        raise ReviewError('Você ainda não comentou nada nesta revisão.')
    parts = [f"({i}) {note['file']}{':%d' % note['line'] if note['line'] else ''}{' (linha removida)' if note['old'] else ''}: {' '.join(note['text'].split())}"
             for i, note in enumerate(notes, 1)]
    text = 'Revisei o diff e deixei estes comentários: ' + ' '.join(parts)
    if len(text) > TEXT_MAX:
        raise ReviewError('Os comentários passaram do tamanho que o terminal aceita. Use "Copiar comentários" e mande em partes.')
    return text


def services() -> list[int]:
    """O serviço que o Hunk deixa rodando para as revisões do painel, e só para elas."""
    found = []
    for folder in Path('/proc').glob('[0-9]*'):
        try:
            words = (folder / 'cmdline').read_bytes().split(b'\0')
            if words[1:3] == [b'daemon', b'serve'] and Path(os.fsdecode(words[0])).name == HUNK.name \
                    and f'HUNK_MCP_PORT={PORT}'.encode() in (folder / 'environ').read_bytes().split(b'\0'):
                found.append(int(folder.name))
        except (OSError, ValueError):
            continue
    return found


def stop(root: str) -> None:
    with _lock:
        review = _open.pop(root, None)
        if not review:
            raise ReviewError('Essa revisão não está mais aberta.')
        review['proc'].terminate()
        try:
            review['proc'].wait(timeout=5)
        except subprocess.TimeoutExpired:
            review['proc'].kill()
            review['proc'].wait()
        for pid in [] if current() else services():  # era a última: o serviço vai junto
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
