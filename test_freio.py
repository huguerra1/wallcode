import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.sync.client import connect

import freio
import freio_hook
import painel


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))  # fora de /tmp, que é sempre liberado
        self.project = self.home / 'loja'
        (self.project / '.git').mkdir(parents=True)
        (self.project / 'api').mkdir()

    def check(self, command, folder=None, **extra):
        return freio.check(command, str(folder or self.project), home=str(self.home), **extra)

    def asks(self, *commands, **extra):
        for command in commands:
            with self.subTest(command):
                self.assertTrue(self.check(command, **extra))

    def passes(self, *commands, **extra):
        for command in commands:
            with self.subTest(command):
                self.assertEqual(self.check(command, **extra), '')

    def test_git(self):
        self.asks('git reset --hard', 'git -C ../x -c a=b reset --hard HEAD~1', 'cd api && git reset --hard', 'FOO=1 sudo -u ana git reset --hard',
                  'git push --force', 'git push -f origin main', 'git push -uf origin x', 'git push --force-with-lease', 'git push origin +main',
                  'git push origin :velha', 'git push origin --delete velha', 'git clean -fd', 'git clean -xdf', 'git branch -D x', 'git branch -d -f x',
                  'git stash drop', 'git stash clear', 'echo $(git reset --hard)', 'x=`git reset --hard`', 'bash -c "git reset --hard"',
                  'if true; then git reset --hard; fi', 'npm test || git reset --hard', 'git status\ngit reset --hard', 'timeout 10 git push -f',
                  "bash <<'EOF'\ngit reset --hard\nEOF", 'git reset \\\n --hard', '/usr/bin/git reset --hard')
        self.passes('git status', 'git reset HEAD~1', 'git reset --soft HEAD~1', 'git push', 'git push -u origin feat/f', 'git push origin main:main', 'git clean -n', 'git clean -nfd',
                    'git branch -d x', 'git stash', 'git stash pop', 'git stash push -m "drop"', 'git commit -m "explica o git reset --hard"', "echo 'git push --force'",
                    'grep -rn "git reset --hard" .', "cat > nota.md <<'EOF'\ngit reset --hard\nrm -rf /\nEOF", '# git reset --hard', 'git log --oneline 2>&1 | head',
                    'git push -o force origin main', 'gh pr checks 12', "git commit -m \"it's fine\" && git push")

    def test_rm(self):
        self.asks('rm -rf /', 'rm -rf ~', 'rm -rf ~/outro', 'rm -r ../outro', 'rm -rf .', 'rm -rf *', 'rm -rf ./*', 'rm -fr "$HOME/x"', 'rm -rf $PASTA', 'rm -rf "${X}/dist"',
                  'rm --recursive --force /etc/x', 'cd .. && rm -rf loja', 'cd /srv/x && rm -rf dist', 'X=/srv/y; rm -rf $X', 'find . -name x | xargs rm -rf /srv/y',
                  'rm -rf .git', 'rm -rf /tmp', 'for d in dist ../b; do rm -rf "$d"; done', 'rm -rf dist ../b', 'sudo rm -rf /var/lib/x', str(f'rm -rf {self.project}'))
        self.passes('rm -rf dist node_modules', 'rm -rf ./api/build', 'rm arquivo.txt', 'rm -f ../um.txt', 'rm -rf /tmp/x', 'cd api && rm -rf build', 'cd api && rm -rf ../dist',
                    'D=$(mktemp -d); rm -rf "$D"', 'S=/tmp/abc; rm -rf $S/x "$S/y"', 'for d in dist build; do rm -rf "$d"; done', f'rm -rf {self.project}/dist', 'rm -rf "$PWD/dist"',
                    'echo "rm -rf /"', 'npm run rm -- -rf /')
        self.assertTrue(self.check('rm -rf qualquer', self.home), 'na pasta do usuário nada é do projeto')
        self.assertEqual(self.check('rm -rf build', self.project / 'api'), '')

    def test_docker_database_and_github(self):
        self.asks('docker compose down -v', 'docker compose -f a.yml down --volumes', 'docker-compose down -v', 'docker volume rm dados', 'docker volume prune -f',
                  'docker system prune -af --volumes', 'psql -c "DROP TABLE clientes"', 'echo "drop database x" | mysql -u root', 'docker exec -it banco psql -U a -c "TRUNCATE pedidos"',
                  'docker compose exec db sh -c "psql -c \'DROP SCHEMA public CASCADE\'"', "psql <<'SQL'\nDROP TABLE x;\nSQL", 'dropdb loja', 'gh repo delete ana/loja --yes')
        self.passes('docker compose down', 'docker run -v dados:/x imagem', 'docker compose up -d', 'docker volume ls', 'docker exec app rm -rf /cache', 'psql -c "select 1"',
                    'grep -rn "DROP TABLE" migrations', 'psql -c "ALTER TABLE x DROP COLUMN y"', 'truncate -s 0 log.txt', 'gh repo view')

    def test_windows_paths(self):
        def ask(command, folder='C:\\dev\\loja', tool='Bash'):
            return freio.check(command, folder, tool, windows=True)
        for command in ('rm -rf /c/dev/outra', 'rm -rf C:/dev/outra', 'rm -rf "C:\\dev\\outra"', 'rm -rf ../outra', 'rm -rf ~/x', 'powershell -Command "Remove-Item -Recurse -Force C:\\dev\\outra"',
                        'wsl.exe -e bash -c "rm -rf /home/ana/x"', 'wsl -d Ubuntu rm -rf /home/x', 'wsl.exe -d Ubuntu -u ana -- rm -rf /home/x', 'wsl rm -rf /home/x', 'cmd //c "rd /s /q C:\\dev\\outra"', 'rm -rf C:\\dev\\outra', 'rm -rf /c/DEV/LOJA', 'git.exe reset --hard'):
            with self.subTest(command):
                self.assertTrue(ask(command))
        for command in ('rm -rf dist', 'rm -rf /c/dev/loja/dist', 'rm -rf C:/DEV/Loja/dist', 'rm -rf /tmp/x', 'rm -rf /c/Users/ana/AppData/Local/Temp/x'):
            with self.subTest(command):
                self.assertEqual(ask(command), '')
        for command in ('Remove-Item -Recurse -Force C:\\dev\\outra', 'rm -r -fo ..\\outra', 'ri C:\\x -Rec', "$p = 'C:\\x'; Remove-Item $p -Recurse", 'Remove-Item $env:USERPROFILE\\x -Recurse',
                        'if (Test-Path x) { git reset --hard }', 'Remove-Item -Recurse:$true C:\\dev'):
            with self.subTest(command):
                self.assertTrue(ask(command, tool='PowerShell'))
        for command in ('Remove-Item -Recurse -Force .\\dist', 'Remove-Item C:\\x\\a.txt', 'Get-ChildItem -Recurse C:\\', "Write-Output 'git reset --hard'"):
            with self.subTest(command):
                self.assertEqual(ask(command, tool='PowerShell'), '')
        self.assertTrue(ask('rm -rf qualquer', 'C:\\Users\\ana'))
        self.assertEqual(ask('rm -rf dist', 'C:\\Users\\ana\\projetos\\loja'), '')

    def test_text_that_only_looks_like_a_heredoc(self):
        self.asks('cat <<< "x"\ngit push -f', 'N=$((1 << 20))\nrm -rf ~/x', 'git commit -m "a << b"\ngit push -f', "echo '<<EOF'\ngit push -f", 'cat <<EOF\nsem fim\ngit push -f',
                  'cat <<A <<B\num\nA\ndois\nB\ngit push -f', "cat <<'EOF' > x.md\ntexto\nEOF\ngit push -f", "git commit -m \"$(cat <<'EOF'\nit's\nEOF\n)\"\ngit push -f", "# it's <<EOF\ngit push -f")
        self.passes("git commit -m \"$(cat <<'EOF'\nExplica o git reset --hard\nEOF\n)\"", 'cat > a.md <<-FIM\n\tgit push -f\n\tFIM\ngit status',
                    'cat <<A <<B\ngit push -f\nA\ngit push -f\nB\ngit status')

    def test_folders_removed_by_other_means(self):
        self.asks('find ~/dev -name node_modules -exec rm -rf {} +', 'find / -name x -delete', 'find . -delete', 'find .. -type f | xargs rm', 'ls ~ | xargs rm -rf', 'ls | xargs rm -rf',
                  'cat lista.txt | xargs rm -rf', '(cd docs && ls); rm -rf *', 'X=$(cd docs && ls); rm -rf *', '2>/dev/null rm -rf ~/x', 'docker exec db dropdb x', 'git checkout -- .', 'git checkout .',
                  'git restore .', 'git checkout -f main', 'git switch --discard-changes main', "find ~/x -exec sh -c 'rm -rf $1' _ {} \\;")
        self.passes('find . -name "*.pyc" -delete', 'find . -name __pycache__ -exec rm -rf {} +', 'find . -name __pycache__ -type d | xargs rm -rf', 'find /tmp -name "x*" -delete', 'find ~ -name x',
                    'ls api | grep build | xargs rm -rf', 'git checkout -- a.txt', 'git restore a.txt', 'git restore --staged .', 'git checkout main', 'git checkout -b nova', 'cat x | xargs rm -f', 'find . | xargs grep x',
                    '(cd api && rm -rf build)', 'git diff --name-only | xargs cat')

    def test_redirections_are_not_folders(self):
        self.passes('rm -rf dist > /dev/null 2>&1', 'rm -rf dist 2> /dev/null', 'rm -rf dist &> /dev/null', 'rm -rf dist &>/dev/null', 'rm -rf dist >> /var/log/x', 'rm -rf dist 2>&1 | tee x', 'diff <(ls a) <(ls b)')
        self.asks('rm -rf dist ~/x > /dev/null', 'rm -rf 2>/dev/null ~/x', 'echo x > a.txt; rm -rf ~/x', 'echo x >a.txt && git push -f', 'echo a>b; git push -f', 'cat <(git push -f)')

    def test_folder_known_by_other_names(self):
        self.passes('T=$(mktemp -d); cd "$T"; rm -rf x', 'cd "$(git rev-parse --show-toplevel)" && rm -rf dist', 'rm -rf "$(git rev-parse --show-toplevel)/dist"', 'cd api && ls; cd - && rm -rf api/build',
                    'rm -rf "$TMPDIR/x"', 'export D=/tmp/x; rm -rf $D', 'local d=dist; rm -rf "$d"')
        self.asks('T=$(mktemp -d); rm -rf "$T/../.."', 'T=$(mktemp -d); cd "$T"; rm -rf ../../home', 'cd "$(git rev-parse --show-toplevel)" && rm -rf ../x', 'cd ~; cd api; cd -; rm -rf x', 'export D=~/x; rm -rf $D',
                  'rm -rf "$TMPDIR/../x"', 'rm -rf "$(git rev-parse --show-toplevel)"')

    def test_sql_only_counts_when_it_goes_to_the_database(self):
        self.passes('psql -c "select 1" && grep "drop table" x', 'psql -c "select 1"; echo "truncate pedidos"', "cat > a.md <<'X'\ndrop table y\nX\npsql -c 'select 1'")
        self.asks('psql <<< "drop table x"', "cat <<'X' | psql\ndrop table y\nX", 'echo "drop table x" | tee a | psql', 'echo "drop table x" | docker exec -i db psql', "docker exec -i db psql <<X\nDROP TABLE y;\nX")

    def test_powershell_pipes_and_blocks(self):
        def ask(command):
            return freio.check(command, 'C:\\Users\\ana\\dev\\loja', 'PowerShell', windows=True)
        for command in ('Get-ChildItem C:\\x | Remove-Item -Recurse -Force', 'if(Test-Path C:\\x){Remove-Item -Recurse -Force C:\\x}', 'gci .. -Recurse | ri -Force', 'Get-ChildItem | Remove-Item -Recurse',
                        'Get-Content l.txt | Remove-Item -Recurse', 'Remove-Item ..\\y -Recurse *> $null'):
            with self.subTest(command):
                self.assertTrue(ask(command))
        for command in ('Remove-Item dist -Recurse *> $null', 'Remove-Item dist -Recurse 2>$null', 'Remove-Item -Recurse "$env:TEMP\\x"', 'Get-ChildItem dist | Remove-Item -Recurse', 'if(Test-Path dist){Remove-Item -Recurse dist}',
                        'Get-ChildItem -Filter *.log | Remove-Item', 'Get-ChildItem -Recurse -Include *.tmp | Remove-Item -Force', 'Get-ChildItem C:\\x | Select-Object Name'):
            with self.subTest(command):
                self.assertEqual(ask(command), '')

    def test_strange_input_never_breaks(self):
        start = time.monotonic()
        for command in ('', '"', "'", '`', '$(', '((((', 'rm -rf', 'git', 'docker', 'a' * 100_000, '$(' * 2000, 'bash -c ' * 50, '\\', "echo 'a\nb", 'cd', 'for', 'for x in', '<<EOF',
                        ';'.join(f'V{i}=a$V{i - 1}' for i in range(2000)), 'V0=xx;' + ';'.join(f'V{i}=$V{i - 1}$V{i - 1}' for i in range(1, 60)) + ';rm -rf $V59'):
            with self.subTest(command[:20]):
                self.assertIsInstance(self.check(command), str)
        self.assertLess(time.monotonic() - start, 3)


class HookTest(unittest.TestCase):
    """freio_hook.py -> painel -> página -> resposta do hook, com o hook rodando de verdade."""

    def setUp(self):
        painel._plans.clear()
        self.announce = self.enterContext(patch.object(painel, 'announce'))
        self.trusted = self.enterContext(patch.object(painel, 'trusted', return_value=True))
        self.server = painel.create_server(0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)
        self.base = f'ws://127.0.0.1:{self.server.socket.getsockname()[1]}'
        with painel._state_changed:
            painel._state = {'agents': [], 'updated': 'teste-freio'}

    def start(self, command='git reset --hard', tool='Bash', url=None, args=(), **event):
        body = {'session_id': 's1', 'cwd': '/srv/loja', 'tool_name': tool, 'tool_input': {'command': command}, **event}
        hook = subprocess.Popen([sys.executable, '-I', str(Path(freio_hook.__file__)), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                env={**os.environ, 'PAINEL_COMANDO_URL': url or self.base + '/comando'})
        hook.stdin.write(json.dumps(body).encode())
        hook.stdin.close()
        self.addCleanup(hook.stdout.close)
        self.addCleanup(hook.wait, 5)
        return hook

    def result(self, hook):
        out = hook.stdout.read()
        return json.loads(out)['hookSpecificOutput'] if out else None

    def page(self):
        page = self.enterContext(connect(self.base + '/ws', proxy=None))
        page.recv(timeout=3)
        return page

    def held(self, page):
        # com a máquina cheia, só abrir o hook passa de 3 s; um aviso perdido só voltaria aos 20 s, e ainda reprova aqui
        while not (plans := json.loads(page.recv(timeout=15)).get('plans')):
            pass
        return plans[0]

    def decide(self, page, entry, action, comment=''):
        page.send(json.dumps({'type': 'plan_decision', 'id': entry['id'], 'action': action, 'mode': None, 'comment': comment}))

    def test_page_releases_or_blocks(self):
        page = self.page()
        for action, comment, expected, text in (('approve', '', 'allow', 'Liberado'), ('reject', 'Use git stash', 'deny', 'Use git stash'),
                                                ('reject', '', 'deny', 'pergunte'), ('terminal', '', 'ask', 'Joga fora')):
            with self.subTest(action=action, comment=comment):
                hook = self.start()
                entry = self.held(page)
                self.assertEqual((entry['command'], entry['project'], entry['kind']), ('git reset --hard', 'loja', 'command'))
                self.decide(page, entry, action, comment)
                result = self.result(hook)
                self.assertEqual((result['hookEventName'], result['permissionDecision']), ('PreToolUse', expected))
                self.assertIn(text, result['permissionDecisionReason'])
                while json.loads(page.recv(timeout=3)).get('plans') != []:
                    pass
        self.assertEqual(self.announce.call_count, 4)

    def test_without_page_or_panel_the_terminal_asks(self):
        for url in (None, 'ws://127.0.0.1:9/comando'):
            self.assertEqual(self.result(self.start(url=url))['permissionDecision'], 'ask')
        self.announce.assert_not_called()

    def test_safe_command_says_nothing_and_never_calls_the_panel(self):
        self.page()
        for extra in ({'command': 'git status'}, {'command': 'git reset --hard', 'tool': 'Read'}, {'tool_input': 'x'}):
            self.assertIsNone(self.result(self.start(**extra)))
        self.announce.assert_not_called()

    def test_same_command_twice_is_one_question(self):
        page = self.page()
        first = self.start('Remove-Item -Recurse ~\\x', 'PowerShell', args=('--windows',), cwd='C:\\dev\\loja', transcript_path='C:\\Users\\ana\\.claude\\projects\\p\\s.jsonl')
        entry = self.held(page)
        self.assertEqual((entry['project'], entry['windows'], '~' in entry['why']), ('loja', True, True))
        second = self.start('Remove-Item -Recurse ~\\x', 'PowerShell', args=('--windows',), cwd='C:\\dev\\loja')
        time.sleep(.6)
        self.assertEqual(len(painel._plans), 1)
        self.decide(page, entry, 'reject')
        self.assertEqual([self.result(h)['permissionDecision'] for h in (first, second)], ['deny', 'deny'])

    def test_same_command_in_another_folder_is_another_question(self):
        page = self.page()
        hooks = [self.start(cwd=folder) for folder in ('/srv/loja', '/srv/loja-2')]
        for _ in range(60):
            if len(painel._plans) == 2:
                break
            time.sleep(.05)
        entries = {e['dir']: e for e in painel._plans.values()}
        self.assertEqual({*entries}, {'/srv/loja', '/srv/loja-2'})
        self.decide(page, entries['/srv/loja'], 'approve')
        self.assertEqual(self.result(hooks[0])['permissionDecision'], 'allow')
        self.assertIsNone(hooks[1].poll())
        self.decide(page, entries['/srv/loja-2'], 'reject')
        self.assertEqual(self.result(hooks[1])['permissionDecision'], 'deny')

    def test_card_stays_while_a_second_hook_waits(self):
        page = self.page()
        first = self.start()
        entry = self.held(page)
        second = self.start()
        for _ in range(60):
            if painel._plans[entry['id']].get('hooks') == 2:
                break
            time.sleep(.05)
        first.kill()
        time.sleep(1.3)  # o painel nota a saída do hook a cada segundo
        self.assertIn(entry['id'], painel._plans)
        self.decide(page, entry, 'reject')
        self.assertEqual(self.result(second)['permissionDecision'], 'deny')

    def test_slow_request_does_not_hold_your_decision(self):
        started, release = threading.Event(), threading.Event()
        def slow(connection, message):
            started.set()
            release.wait(5)
            return {'type': message['type']}
        self.addCleanup(release.set)
        with patch.object(painel, 'review_action', side_effect=slow):
            page = self.page()
            hook = self.start()
            entry = self.held(page)
            page.send(json.dumps({'type': 'review_open', 'dir': '/x'}))
            self.assertTrue(started.wait(3))
            self.decide(page, entry, 'reject')
            self.assertEqual(self.result(hook)['permissionDecision'], 'deny')
            self.assertFalse(release.is_set())
            release.set()
            while 'review_result' not in json.loads(page.recv(timeout=3)):
                pass

    def test_only_the_trusted_page_releases(self):
        self.trusted.return_value = False
        page = self.page()
        hook = self.start()
        entry = self.held(page)
        self.decide(page, entry, 'approve')
        self.assertIn('ícone', self.held(page)['error'])
        self.assertIsNone(hook.poll())
        self.decide(page, entry, 'reject')
        self.assertEqual(self.result(hook)['permissionDecision'], 'deny')


class SettingsTest(unittest.TestCase):
    """extras/freio: acrescenta o hook sem tirar nada do que já estava lá, e desfaz."""

    def test_adds_and_removes_only_our_hook(self):
        root = Path(__file__).parent
        spec = importlib.util.spec_from_loader('freio_config', importlib.machinery.SourceFileLoader('freio_config', str(root / 'extras' / 'freio')))
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        other = {'matcher': '', 'hooks': [{'type': 'command', 'command': 'ai-memory.exe'}]}
        with tempfile.TemporaryDirectory() as folder:
            for windows, newline in ((False, '\n'), (True, '\r\n')):
                path = Path(folder) / f'{windows}' / 'settings.json'
                path.parent.mkdir()
                original = json.dumps({'theme': 'dark', 'nome': 'ção', 'hooks': {'PreToolUse': [other], 'Stop': [other]}}, ensure_ascii=False, indent=2).replace('\n', newline).encode()
                path.write_bytes(original)
                self.assertEqual([config.change(path, windows, False) for _ in range(2)], ['ligado', 'já estava assim'])
                data = json.loads(path.read_bytes())
                self.assertEqual((data['theme'], data['nome'], data['hooks']['Stop'], data['hooks']['PreToolUse'][0]), ('dark', 'ção', [other], other))
                self.assertEqual(path.with_name('settings.json.antes-do-freio').read_bytes(), original)
                self.assertEqual(b'\r\n' in path.read_bytes(), windows)
                hooks = data['hooks']['PreToolUse'][1]['hooks']
                self.assertEqual(all('if' in h and '--windows' in h['args'] for h in hooks), windows)
                self.assertEqual(config.change(path, windows, True), 'desligado')
                self.assertEqual(path.read_bytes().strip(), original.strip())
                self.assertIn(b'freio_hook', path.with_name('settings.json.antes-do-freio').read_bytes())
            # Hook seu no mesmo grupo do freio: tirar o freio não o leva junto, e a cópia é sempre a da última mudança.
            path = Path(folder) / 'mesmo-grupo.json'
            config.change(path, False, False)
            data = json.loads(path.read_text())
            data['hooks']['PreToolUse'][0]['hooks'].append({'type': 'command', 'command': 'meu.sh'})
            path.write_text(json.dumps(data))
            config.change(path, False, True)
            self.assertEqual(json.loads(path.read_text())['hooks']['PreToolUse'], [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'meu.sh'}]}])
            self.assertIn('meu.sh', path.with_name('mesmo-grupo.json.antes-do-freio').read_text())
            link = Path(folder) / 'atalho.json'
            link.symlink_to(path)
            config.change(link, False, False)
            self.assertTrue(link.is_symlink() and 'freio_hook' in path.read_text())
            self.assertFalse([f.name for f in Path(folder).iterdir() if f.name.endswith('.novo')])
            broken = Path(folder) / 'x.json'
            broken.write_text('{quebrado')
            with self.assertRaises(ValueError):
                config.change(broken, False, False)
            self.assertEqual(broken.read_text(), '{quebrado')


if __name__ == '__main__':
    unittest.main()
