"""Regras do freio: diz por que um comando do Claude merece a sua confirmação antes de rodar.

É um cinto de segurança contra descuido, não uma cela: quem quer driblar, dribla (um script no disco, por exemplo, não é lido).
Na dúvida sobre uma pasta que vai ser apagada, pergunta. Aqui não há rede nem painel: quem fala com ele é o freio_hook.py.
"""
import os
import re
from pathlib import Path, PurePosixPath

KEYWORDS = {'do', 'then', 'else', 'elif', 'if', 'while', 'until', '!', '{', 'time', 'exec', 'command', 'builtin', 'nohup', 'setsid', '&'}
SHELLS = {'bash', 'sh', 'zsh', 'dash', 'ksh'}
POWERSHELLS = {'powershell', 'pwsh'}
DATABASES = {'psql', 'mysql', 'mariadb', 'sqlite3', 'sqlcmd', 'clickhouse-client', 'cockroach', 'duckdb'}
REMOVES = {'remove-item', 'ri', 'rm', 'rmdir', 'rd', 'del', 'erase'}  # nomes do mesmo comando no PowerShell
TEMP = ('/tmp', '/var/tmp', '/dev/shm')
SQL = re.compile(r'\bdrop\s+(?:table|database|schema)\b|\btruncate\s+(?:table\s+)?[\w"`\[.]+', re.I)
ASSIGN = re.compile(r'(\w+)=(.*)', re.S)
HEREDOC = re.compile(r'<<-?\s*(["\']?)(\w+)\1')
DEPTH = 5  # comando dentro de comando


def split(text: str, windows_shell: bool = False, depth: int = 0) -> list[list[str]]:
    """Comandos simples de uma linha de comando, com as palavras já sem aspas.

    O que está entre aspas é texto e não vira comando; o que está em `$(...)` e em crases é comando também. `windows_shell` é o PowerShell.
    """
    escape = '`' if windows_shell else '\\'
    found, words, word, quote, i = [], [], None, '', 0

    def end_word() -> None:
        nonlocal word
        if word is not None:
            words.append(word)
            word = None

    def end_command() -> None:
        nonlocal words
        end_word()
        if words:
            found.append(words)
            words = []
    while i < len(text):
        char = text[i]
        if quote == "'":
            if char == "'":
                quote = ''
            else:
                word += char
        elif char == escape and i + 1 < len(text):
            i += 1
            if text[i] == '\n':
                pass  # a linha continua na de baixo
            else:
                word = (word or '') + (text[i] if quote != '"' or text[i] in '"$`\\' else char + text[i])
        elif text.startswith('$(', i) and not text.startswith('$((', i) or (char == '`' and not windows_shell):
            inner, i = inside(text, i)
            found += split(inner, windows_shell, depth + 1) if depth < DEPTH else []
            word = (word or '') + ('$(mktemp)' if re.match(r'\s*mktemp\b', inner) else '$()')
        elif quote:
            if char == quote:
                quote = ''
            else:
                word += char
        elif char in '"\'':
            quote, word = char, word or ''
        elif char == '#' and word is None:
            while i < len(text) and text[i] != '\n':
                i += 1
            continue
        elif char in ' \t\r':
            end_word()
        elif char in ';|&\n()':
            if char == '&' and (word or '').endswith(('>', '<')) or char == '&' and text.startswith('&>', i):
                word = (word or '') + char  # 2>&1 e &> são da saída do comando, não separam
            else:
                end_command()
        else:
            word = (word or '') + char
        i += 1
    end_command()
    return found


def inside(text: str, start: int) -> tuple[str, int]:
    """O miolo de `$(...)` ou de crases que começa em `start`, e a posição do fechamento."""
    if text[start] == '`':
        end = text.find('`', start + 1)
        end = len(text) if end < 0 else end
        return text[start + 1:end], end
    depth, quote, i = 0, '', start + 1
    while i < len(text):
        char = text[i]
        if char == '\\' and quote != "'":
            i += 1
        elif quote:
            quote = '' if char == quote else quote
        elif char in '"\'':
            quote = char
        elif char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if not depth:
                return text[start + 2:i], i
        i += 1
    return text[start + 2:], len(text)


def heredocs(text: str) -> tuple[str, list[str]]:
    """O comando sem o corpo dos heredocs, e os corpos dos que vão direto para um shell."""
    lines, kept, scripts = text.split('\n'), [], []
    i = 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        for match in HEREDOC.finditer(line):
            body = []
            while i < len(lines) and lines[i].strip() != match[2]:
                body.append(lines[i])
                i += 1
            i += 1
            if re.search(r'(?:^|[;|&\s/])(?:ba|z|da|k)?sh\b[^;|&]*$', line[:match.start()]):
                scripts.append('\n'.join(body))
    return '\n'.join(kept), scripts


def flags(words: list[str], values: str = '') -> tuple[set[str], list[str]]:
    """(opções, o resto). `-rf` vira `r` e `f`; a letra que está em `values` leva o resto da palavra junto."""
    options, rest = set(), []
    for i, word in enumerate(words):
        if word == '--':
            return options, rest + words[i + 1:]
        if word.startswith('--'):
            options.add(word[2:].partition('=')[0])
        elif word.startswith('-') and len(word) > 1:
            for letter in word[1:]:
                options.add(letter)
                if letter in values:
                    break
        else:
            rest.append(word)
    return options, rest


def unwrap(words: list[str], variables: dict) -> list[str]:
    """Tira o que vem antes do comando de verdade: `sudo`, `env A=b`, `timeout 10`, `xargs`... Guarda as variáveis do caminho."""
    while words:
        name = words[0].rpartition('/')[2]
        if match := ASSIGN.fullmatch(words[0]):
            variables[match[1]] = expand(match[2], variables)
            words = words[1:]
        elif name in KEYWORDS:
            words = words[1:]
        elif name in ('sudo', 'doas', 'env', 'nice', 'ionice', 'timeout', 'stdbuf', 'xargs'):
            words = words[1:]
            while words and (words[0].startswith('-') or name == 'timeout' and re.fullmatch(r'[\d.]+[smhd]?', words[0])):
                takes = {'sudo': ('-u', '-g', '-h', '-p'), 'xargs': ('-I', '-n', '-P', '-L', '-d'), 'timeout': ('-s', '-k'),
                         'nice': ('-n',), 'env': ('-u', '-C'), 'ionice': ('-c', '-n')}.get(name, ())
                words = words[2 if words[0] in takes else 1:]
        else:
            return words
    return words


def expand(word: str, variables: dict) -> list[str]:
    """Valores possíveis de uma palavra. O que não dá para saber continua com o `$` à vista."""
    values = [word]
    for name, options in variables.items():
        pattern = re.compile(rf'\$\{{{re.escape(name)}\}}|\${re.escape(name)}(?!\w)')
        values = [pattern.sub(lambda _: option, value) for value in values for option in options][:50] if any(pattern.search(v) for v in values) else values
    return values


class Place:
    """Onde o comando roda: resolve caminhos e sabe o que é do projeto, o que é temporário e o que é de fora."""

    def __init__(self, folder: str, windows: bool = False, home: str = ''):
        self.windows, self.folder = windows, ''
        self.folder = self.path(folder) or '/'
        self.home = self.path(home) if home else ''
        if windows and not self.home and (match := re.match(r'/mnt/\w/users/[^/]+', self.folder, re.I)):
            self.home = match[0]
        self.root = self.project()

    def path(self, raw: str) -> str:
        """Caminho completo, na forma do Linux. O do Windows vira /mnt/c/..., venha como C:\\ ou como o /c/ do Git Bash."""
        if self.windows:
            raw = raw.replace('\\', '/')
            if match := re.match(r'([A-Za-z]):/?', raw) or re.match(r'/([A-Za-z])(?:/|$)', raw):
                raw = f'/mnt/{match[1].lower()}/{raw[match.end():]}'
        if re.match(r'~(/|$)', raw):
            raw = (self.home or '~') + raw[1:]
        return os.path.normpath(os.path.join(self.folder or '/', raw))

    def key(self, path: str) -> str:
        return path.lower() if self.windows else path  # no Windows, maiúscula não faz diferença

    def within(self, path: str, parent: str) -> bool:
        path, parent = self.key(path), self.key(parent).rstrip('/')
        return path == parent or path.startswith(parent + '/')

    def project(self) -> str:
        """Pasta do repositório ou, sem um, a própria pasta. Vazio na pasta do usuário, no Windows e na raiz: ali nada é "do projeto"."""
        folder = PurePosixPath(self.folder)
        for parent in (folder, *folder.parents):
            if (Path(parent) / '.git').exists():
                folder = parent
                break
        shared = self.home and self.within(self.home, str(folder)) or re.fullmatch(r'/|/mnt(/\w)?|/home|/mnt/\w/(windows|users)(/.*)?|/(etc|usr|var|opt|srv|root)', str(folder), re.I) \
            and not (self.home and self.within(str(folder), self.home))
        return '' if shared else str(folder)

    def temporary(self, path: str) -> bool:
        if any(self.within(path, temp) and self.key(path) != temp for temp in TEMP):
            return True
        return self.windows and bool(re.match(r'/mnt/\w/users/[^/]+/appdata/local/temp/.', path, re.I))

    def problem(self, raw: str) -> str:
        """Por que apagar `raw` merece uma pergunta, ou '' se é do projeto ou temporário."""
        if raw.startswith('$(mktemp)'):
            return ''
        if '$' in raw or '%' in raw and self.windows:
            return f'Apaga uma pasta que só se sabe qual é na hora: {raw}'
        if raw.startswith('~') and not (self.home and re.match(r'~(/|\\|$)', raw)):
            return f'Apaga uma pasta de usuário: {raw}'
        path = self.path(raw)
        if self.temporary(path):
            return ''
        whole = path.rpartition('/')[0] if path.rpartition('/')[2] in ('*', '.*', '{*,.*}') else path
        if self.root and self.within(self.root, whole or '/'):
            return f'Apaga a pasta inteira do projeto: {raw}'
        if self.root and self.within(path, f'{self.root}/.git'):
            return f'Apaga o histórico do Git: {raw}'
        return '' if self.root and self.within(path, self.root) else f'Apaga uma pasta fora do projeto: {raw}'


def git(words: list[str]) -> str:
    while words and words[0].startswith('-'):
        words = words[2 if words[0] in ('-C', '-c', '--git-dir', '--work-tree', '--namespace') else 1:]
    if not words:
        return ''
    action = words[0]
    options, rest = flags(words[1:], 'o' if action == 'push' else 'e' if action == 'clean' else 'm' if action == 'stash' else '')
    if action == 'reset' and 'hard' in options:
        return 'Joga fora o que ainda não foi commitado (git reset --hard)'
    if action == 'push':
        if options & {'f', 'force', 'force-with-lease', 'mirror'} or any(ref.startswith('+') for ref in rest[1:]):
            return 'Reescreve a branch no servidor (git push com força)'
        if options & {'d', 'delete', 'prune'} or any(ref.startswith(':') and len(ref) > 1 for ref in rest[1:]):
            return 'Apaga uma branch no servidor (git push)'
    if action == 'clean' and options & {'f', 'force'} and not options & {'n', 'dry-run'}:
        return 'Apaga arquivos que o Git ainda não conhece (git clean)'
    if action == 'branch' and ('D' in options or options & {'d', 'delete'} and options & {'f', 'force'}):
        return 'Apaga uma branch mesmo sem ela ter sido juntada (git branch -D)'
    if action == 'stash' and rest[:1] and rest[0] in ('drop', 'clear'):
        return f'Apaga mudanças guardadas (git stash {rest[0]})'
    return ''


def docker(words: list[str]) -> tuple[str, list[str]]:
    """(motivo, comando que roda dentro do container)."""
    rest = words[:]
    while rest and rest[0].startswith('-'):
        rest = rest[2 if rest[0] in ('-H', '-c', '--context', '--host', '-l') else 1:]
    action = rest[0] if rest else ''
    if action in ('compose', 'docker-compose'):
        rest = rest[1:]
        while rest and rest[0].startswith('-'):
            rest = rest[2 if rest[0] in ('-f', '--file', '-p', '--project-name', '--profile', '--env-file', '--project-directory') else 1:]
        action = 'compose ' + (rest[0] if rest else '')
    options, plain = flags(rest[1:])
    if action == 'compose down' and options & {'v', 'volumes'}:
        return 'Apaga os volumes do Docker, com os dados do banco', []
    if action == 'volume' and plain[:1] and plain[0] in ('rm', 'remove', 'prune') or action == 'system' and plain[:1] == ['prune'] and 'volumes' in options:
        return 'Apaga volumes do Docker, com os dados que estão neles', []
    if action in ('exec', 'compose exec', 'compose run'):
        inner = rest[1:]
        while inner and inner[0].startswith('-'):
            inner = inner[2 if inner[0] in ('-e', '-u', '-w', '--env', '--user', '--workdir', '--env-file') else 1:]
        return '', inner[1:]
    return '', []


def remove_item(words: list[str], place: Place, variables: dict) -> str:
    """Remove-Item do PowerShell, com qualquer dos nomes dele, e o `rd /s` do cmd."""
    recurse, targets = False, []
    for word in words:
        if re.fullmatch(r'-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?(?::\$true)?|/s', word, re.I):
            recurse = True
        elif not word.startswith('-') and not re.fullmatch(r'/[a-z]', word, re.I):
            targets += word.split(',')
    return next((why for target in targets if target for value in expand(target, variables) if (why := place.problem(value))), '') if recurse else ''


def check(command: str, folder: str, tool: str = 'Bash', windows: bool = False, home: str | None = None) -> str:
    """Motivo para perguntar antes de rodar `command`, ou '' para deixar passar."""
    home = ('' if windows else str(Path.home())) if home is None else home
    return look(command, Place(folder, windows, home), tool == 'PowerShell', {}, 0)


def look(command: str, place: Place, windows_shell: bool, variables: dict, depth: int) -> str:
    if depth > DEPTH:
        return ''
    scripts = []
    whole = command
    if not windows_shell:
        command, scripts = heredocs(command)
    variables = {**variables}
    for name in ('HOME', 'env:USERPROFILE', 'env:HOME'):
        if place.home:
            variables.setdefault(name, [place.home])
    variables.setdefault('PWD', [place.folder])
    here, database = Place.__new__(Place), False
    here.__dict__.update(place.__dict__)
    commands = split(command, windows_shell)
    if windows_shell:  # $nome = 'valor'
        for words in commands:
            if len(words) > 2 and words[1] == '=' and re.fullmatch(r'\$\w+', words[0]):
                variables[words[0][1:]] = expand(words[2], variables)
    for words in commands:
        if len(words) > 3 and words[0] == 'for' and words[2] == 'in':
            variables[words[1]] = [value for word in words[3:] for value in expand(word, variables)]
            continue
        words = unwrap(words, variables)
        if not words:
            continue
        name = re.sub(r'\.(exe|cmd|bat)$', '', re.split(r'[\\/]', words[0])[-1], flags=re.I)
        name = name.lower() if windows_shell or place.windows else name
        args, why, inner = words[1:], '', []
        if name in ('docker', 'docker-compose', 'podman'):
            why, inner = docker(['compose', *args] if name == 'docker-compose' else args)
            inner_name = re.split(r'[\\/]', inner[0])[-1] if inner else ''
            database |= inner_name in DATABASES
            if inner_name in SHELLS and '-c' in inner[:-1]:  # ali dentro as pastas são do container: só o banco interessa
                database |= any(w and w[0] in DATABASES for w in split(inner[inner.index('-c') + 1]))
        elif name == 'git':
            why = git(args)
        elif name == 'gh':
            why = 'Apaga um repositório no GitHub (gh repo delete)' if args[:2] == ['repo', 'delete'] else ''
        elif name == 'dropdb':
            why = 'Apaga um banco de dados (dropdb)'
        elif name in DATABASES:
            database = True
        elif name in ('cd', 'pushd', 'set-location', 'sl'):
            targets = [value for word in args if not word.startswith('-') for value in expand(word, variables)] or [place.home or '~']
            # O projeto continua o da sessão: entrar numa pasta não a torna segura para apagar.
            here.folder = here.path(targets[0]) if '$' not in targets[0] else '/não-se-sabe'
            variables['PWD'] = [here.folder]
        elif name in REMOVES and windows_shell or name in ('rd', 'rmdir') and place.windows:
            why = remove_item(args, here, variables)
        elif name == 'rm':
            options, targets = flags(args)
            if options & {'r', 'R', 'recursive'}:
                why = next((why for target in targets for value in expand(target, variables) if (why := here.problem(value))), '')
        elif name in SHELLS and any(re.fullmatch(r'-\w*c', word) for word in args):
            script = next((args[i + 1] for i, word in enumerate(args[:-1]) if re.fullmatch(r'-\w*c', word)), '')
            why = look(script, here, False, variables, depth + 1)
        elif name in POWERSHELLS:
            script = next((' '.join(args[i + 1:]) for i, word in enumerate(args) if re.fullmatch(r'-c(o(m(m(a(n(d)?)?)?)?)?)?', word, re.I)), '')
            why = look(script, here, True, variables, depth + 1)
        elif name == 'cmd' and len(args) > 1:
            why = look(' '.join(args[1:]), here, True, variables, depth + 1)
        elif name == 'wsl' and args:
            at = next((i for i, word in enumerate(args) if word in ('-e', '--exec', '--')), -1)
            why = look(' '.join(f"'{word}'" if ' ' in word else word for word in args[at + 1:]), Place('/não-se-sabe', False), False, {}, depth + 1)
        elif name == 'eval':
            why = look(' '.join(args), here, False, variables, depth + 1)
        if why:
            return why
    if database and (match := SQL.search(whole)):
        return f'Apaga dados do banco ({" ".join(match[0].split()[:2]).upper()})'
    return next((why for script in scripts if (why := look(script, here, False, variables, depth + 1))), '')
