"""O que só existe no Windows: o painel roda no WSL, e a janela é do Chrome do Windows.

O WSL entrega a conexão do Windows como se fosse do root, então o usuário do Linux não prova quem abriu a página. Quem prova é a chave:
o `windows/abrir` roda com o seu usuário, pega uma entrada de uso único e abre o Chrome com ela. O painel troca a entrada por um cookie
com a chave, e é ele que libera os terminais.

Quem também usa agente fora do WSL tem sessões, histórico e memória na pasta de usuário do Windows: daqui sai onde ela fica e o que roda lá.
"""
import hmac
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path

ON = 'microsoft' in os.uname().release.lower()
KEY = Path.home() / '.local' / 'share' / 'wallcode' / 'chave'  # apagar o arquivo corta o acesso de todas as janelas do Windows
COOKIE = 'wallcode'
COOKIE_AGE = 365 * 24 * 3600
ENTRY_TTL = 120  # segundos para o Chrome abrir e usar a entrada
POWERSHELL = '/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe'
LIST_FONTS = ('[Console]::OutputEncoding = [Text.Encoding]::UTF8; Add-Type -AssemblyName System.Drawing; '
              '(New-Object System.Drawing.Text.InstalledFontCollection).Families.Name')
TASKLIST = '/mnt/c/Windows/System32/tasklist.exe'
FIND_HOME = '[Console]::OutputEncoding = [Text.Encoding]::UTF8; $env:USERPROFILE'
HOME_RETRY = 60  # segundos até perguntar de novo a pasta do usuário, se o Windows não respondeu
PIDS_TTL = 15  # segundos que a lista de processos vale: a coleta é a cada 5 s, e cada consulta abre um programa do Windows
ICON_FONTS = re.compile(r'webdings|wingdings|marlett|symbol|mdl2|fluent icons|mt extra|emoji', re.I)

_entries: dict[str, float] = {}  # entrada ainda não usada -> até quando vale
_home: tuple[float, Path | None] = (0.0, None)  # (quando perguntar de novo, pasta do usuário no Windows)
AGENT_EXES = ('claude.exe', 'codex.exe', 'agy.exe')
_pids: tuple[float, dict] = (0.0, {})  # (até quando vale, processos de cada agente no Windows)
_lock = threading.Lock()  # protege _entries e a criação da chave


def new_entry() -> str:
    entry, now = secrets.token_urlsafe(32), time.monotonic()
    with _lock:
        for old in [e for e, end in _entries.items() if end < now]:
            del _entries[old]
        _entries[entry] = now + ENTRY_TTL
    return entry


def use_entry(entry: str) -> bool:
    """Gasta a entrada: a segunda vez já não vale."""
    with _lock:
        return _entries.pop(entry, 0) > time.monotonic()


def read_key() -> str:
    try:
        return KEY.read_text().strip()
    except (OSError, ValueError):
        return ''


def cookie() -> str:
    """O cookie que libera um navegador do Windows. A chave nasce no primeiro uso, em arquivo que só o seu usuário lê."""
    with _lock:
        key = read_key()
        if not key:
            key = secrets.token_urlsafe(32)
            KEY.parent.mkdir(parents=True, exist_ok=True)
            KEY.unlink(missing_ok=True)
            with os.fdopen(os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as stream:
                stream.write(key)
    return f'{COOKIE}={key}; Max-Age={COOKIE_AGE}; Path=/; HttpOnly; SameSite=Strict'


def has_key(headers) -> bool:
    """O navegador trouxe a chave? Só vale no WSL.

    Lido à mão: os cookies de todo servidor em 127.0.0.1 chegam juntos, e o SimpleCookie para no primeiro que ele estranha.
    """
    key = read_key() if ON else ''
    if not key:
        return False
    pairs = (part.strip().partition('=') for line in headers.get_all('Cookie') for part in line.split(';'))
    return any(name == COOKIE and hmac.compare_digest(value.encode(errors='replace'), key.encode()) for name, _, value in pairs)


def run(*args: str, timeout: int = 15) -> str:
    """Saída de um programa do Windows, ou '' se ele falhar. A pasta é do Windows: ele reclama quando a atual é do Linux."""
    try:
        done = subprocess.run(args, cwd='/mnt/c', stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    return done.stdout.decode('utf-8-sig', errors='replace') if done.returncode == 0 else ''


def home() -> Path | None:
    """Pasta do seu usuário do Windows, vista do WSL. None no Linux ou se o Windows não responder."""
    global _home
    if not ON:
        return None
    retry, found = _home
    if found or time.monotonic() < retry:
        return found
    raw = run(POWERSHELL, '-NoProfile', '-NonInteractive', '-Command', FIND_HOME).strip()
    path = run('wslpath', '-u', raw).strip() if raw else ''
    found = Path(path) if path and os.path.isdir(path) else None
    _home = (time.monotonic() + HOME_RETRY, found)
    return found


def agent_pids(name: str) -> frozenset:
    """Processos de um agente (`claude.exe`...) no Windows. Se a consulta falhar, vale a última lista: sessão não some por um tropeço."""
    global _pids
    until, found = _pids
    if time.monotonic() >= until:
        if listing := run(TASKLIST, '/FO', 'CSV', '/NH'):  # todos de uma vez: um filtro por nome abriria três programas
            found = {exe: frozenset(int(pid) for pid in re.findall(rf'^"{re.escape(exe)}","(\d+)"', listing, re.M | re.I)) for exe in AGENT_EXES}
        _pids = (time.monotonic() + PIDS_TTL, found)
    return found.get(name, frozenset())


def font_names() -> set[str]:
    """Fontes do Windows, que é onde a página aparece. Vazio se ele não responder."""
    names = {line.strip() for line in run(POWERSHELL, '-NoProfile', '-NonInteractive', '-Command', LIST_FONTS).splitlines()}
    return {name for name in names if name and not ICON_FONTS.search(name)}
