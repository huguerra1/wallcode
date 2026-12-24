"""Aba Terminal: tmux de verdade num socket só do teste, com devtator e agentes falsos. Nunca toca sessão real."""
import json
import os
import pty
import shlex
import socket
import subprocess
import tempfile
import threading
import time
import tomllib
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

import painel
import terminal
from dashboard import History, decorate

TALK = '11111111-2222-4333-8444-555555555555'
FAKE_DEVTATOR = '#!/bin/bash\n# --abrir <pasta> --com <comando>, com o agente como filho, igual ao de verdade\ncd "$2" && bash -c "$4"\n'
FAKE_AGENT = '#!/bin/bash\necho "agente em $PWD com [$*] pid=$$"\nwhile read -r line; do [ "$line" = sair ] && exit 0; echo "recebi: $line"; stty size; done\n'


def wait_for(check, seconds=10):
    end = time.monotonic() + seconds
    while not (value := check()):
        if time.monotonic() > end:
            raise AssertionError('não aconteceu a tempo')
        time.sleep(.05)
    return value


class TerminalTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "Minha loja's"
        self.folder.mkdir()
        for name, text in (('devtator', FAKE_DEVTATOR), ('agente', FAKE_AGENT)):
            (self.root / name).write_text(text)
            (self.root / name).chmod(0o755)
        agent = str(self.root / 'agente')
        # o tmux de teste é encerrado antes de o nome do socket voltar ao de verdade
        for name, value in {
            'SOCKET': f'painel-teste-{os.getpid()}', 'SCOPE': [], 'DEVTATOR': self.root / 'devtator',
            'AGENTS': {'claude': {'label': 'Claude', 'command': agent, 'free': '--livre', 'resume': '--resume {}'},
                       'shell': {'label': 'Só o shell', 'command': agent}},
        }.items():
            self.enterContext(patch.object(terminal, name, value))
        self.addCleanup(self.stop_tmux)
        with painel._state_changed:
            painel._state, painel._terminals = {'agents': [], 'updated': 'teste-terminal'}, []
        with socket.create_server(('127.0.0.1', 0)) as free:  # a origem aceita leva a porta: precisa saber antes
            port = free.getsockname()[1]
        self.server = painel.create_server(port)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (self.server.shutdown(), thread.join(timeout=5)))
        self.port = self.server.socket.getsockname()[1]
        self.origin = f'http://127.0.0.1:{self.port}'

    def stop_tmux(self):
        terminal.tmux('kill-server')
        Path(os.environ.get('TMUX_TMPDIR', '/tmp'), f'tmux-{os.getuid()}', terminal.SOCKET).unlink(missing_ok=True)

    def connect(self, path, origin=True):
        return connect(f'ws://127.0.0.1:{self.port}{path}', origin=self.origin if origin else None, proxy=None)

    def ask(self, page, **message):
        page.send(json.dumps(message))
        while 'terminal_result' not in (answer := json.loads(page.recv(timeout=15))):
            pass
        return answer['terminal_result']

    def read_until(self, term, text):
        seen = b''
        while text.encode() not in seen:
            seen += term.recv(timeout=10)
        return seen.decode(errors='replace')

    def screen(self, name):
        return terminal.tmux('capture-pane', '-p', '-J', '-t', f'={name}:').stdout

    def git(self, folder, *args):
        return subprocess.run(['git', '-C', str(folder), '-c', 'user.name=t', '-c', 'user.email=t@t', *args], check=True, capture_output=True, text=True).stdout.strip()

    def test_open_in_a_separate_copy(self):
        page = self.enterContext(self.connect('/ws'))
        before = sorted(self.root.iterdir())
        self.assertIn('repositório', self.ask(page, type='terminal_open', agent='claude', dir=str(self.folder), copy=True)['error'])
        self.git(self.folder, 'init', '-q')
        self.assertIn('um commit', self.ask(page, type='terminal_open', agent='claude', dir=str(self.folder), copy=True)['error'])
        (self.folder / 'api').mkdir()
        (self.folder / 'api' / 'a.txt').write_text('um')
        self.git(self.folder, 'add', '.')
        self.git(self.folder, 'commit', '-qm', 'um')
        (self.folder / 'api' / 'a.txt').write_text('sem commit')
        self.assertIn('desconhecido', self.ask(page, type='terminal_open', agent='nada', dir=str(self.folder), copy=True)['error'])
        self.assertEqual(sorted(self.root.iterdir()), before, 'pedido recusado não deixa cópia para trás')
        for number, inside in ((1, ''), (2, 'api')):
            name = self.ask(page, type='terminal_open', agent='claude', dir=str(self.folder / inside), copy=True)['name']
            copy = self.root / f"Minha loja's-claude-{number}"
            self.assertEqual(terminal.tmux('show-options', '-qv', '-t', name, '@pasta').stdout.strip(), str(copy / inside) if inside else str(copy))
            self.assertEqual((self.git(copy, 'branch', '--show-current'), (copy / 'api' / 'a.txt').read_text()), (f'agente/claude/{number}', 'um'))
            terminal.close_session(name)
            self.assertTrue(copy.is_dir(), 'encerrar o terminal não apaga a cópia')
        self.assertEqual((self.folder / 'api' / 'a.txt').read_text(), 'sem commit')

    def test_open_type_read_resize_and_close(self):
        with self.connect('/ws') as page:
            result = self.ask(page, type='terminal_open', agent='claude', dir=str(self.folder), free=True)
            self.assertEqual(result, {'type': 'terminal_open', 'name': 'minha-loja-s'})
            shown = wait_for(lambda: [t for t in json.loads(page.recv(timeout=5)).get('terminals', []) if t])
            self.assertEqual((shown[0]['dir'], shown[0]['agent']), (str(self.folder), 'Claude'))
            self.assertNotIn('pid', shown[0])
            with self.connect('/terminal') as term:
                term.send(json.dumps({'name': 'minha-loja-s', 'cols': 100, 'rows': 30}))
                self.read_until(term, 'com [--livre --mcp-config')
                term.send('olá\r'.encode())
                wait_for(lambda: '30 100' in self.screen('minha-loja-s'))
                self.assertIn('recebi: olá', self.screen('minha-loja-s'))
                term.send(json.dumps({'cols': 90, 'rows': 20}))
                wait_for(lambda: '90x20' in terminal.tmux('list-panes', '-a', '-F', '#{pane_width}x#{pane_height}').stdout)
                term.send(json.dumps({'cols': -1, 'rows': 'x'}))  # tamanho inválido não derruba nada
                # o tmux demora um pouco para avisar o programa: pergunta até o tamanho novo chegar
                wait_for(lambda: term.send(b'de novo\r') or time.sleep(.2) or '20 90' in self.screen('minha-loja-s'))
            # fechar a página solta só este lado
            wait_for(lambda: terminal.sessions()[0]['attached'] == 0)
            with self.connect('/terminal') as term:
                term.send(json.dumps({'name': 'minha-loja-s', 'cols': 100, 'rows': 30}))
                self.read_until(term, 'de novo')
                self.assertEqual(self.ask(page, type='terminal_close', name='minha-loja-s'), {'type': 'terminal_close', 'name': 'minha-loja-s'})
                with self.assertRaises(ConnectionClosed):
                    while True:
                        term.recv(timeout=5)
        self.assertEqual(terminal.sessions(), [])

    def test_another_one_like_this(self):
        with self.connect('/ws') as page:
            for free, base in ((True, 'minha-loja-s'), (False, 'minha-loja-s-3')):
                self.assertEqual(self.ask(page, type='terminal_open', agent='claude', dir=str(self.folder), free=free)['name'], base)
                copy = self.ask(page, type='terminal_open', like=base)['name']
                self.assertEqual(terminal.settings(copy), ('claude', str(self.folder), free))
                wait_for(lambda: 'com [' in self.screen(copy))
                self.assertEqual('--livre' in self.screen(copy), free)
            for name in ('nada', '../x', None):
                self.assertIn('não está mais aberto', self.ask(page, type='terminal_open', like=name)['error'])
            # aberto pelo `dev`: sem dados guardados, vale a pasta em que nasceu e o agente que roda nele
            terminal.tmux('new-session', '-d', '-s', 'dev-1', '-c', str(self.folder), 'sleep 60')
            self.assertEqual(terminal.settings('dev-1', 'Claude'), ('claude', str(self.folder), False))
            self.assertEqual(terminal.settings('dev-1'), ('shell', str(self.folder), False))

    def test_agent_that_ends_closes_the_terminal(self):
        name = terminal.open_session('shell', str(self.folder))
        wait_for(lambda: 'agente em' in self.screen(name))
        terminal.tmux('send-keys', '-t', f'={name}:', 'sair', 'Enter')
        wait_for(lambda: not terminal.sessions())

    def test_failure_stays_on_screen(self):
        with patch.dict(terminal.AGENTS, {'claude': {'label': 'Claude', 'command': 'nao-existe-esse-programa'}}):
            name = terminal.open_session('claude', str(self.folder))
        wait_for(lambda: 'Enter fecha' in self.screen(name))
        self.assertIn('(127)', self.screen(name))

    def test_requests_that_are_refused(self):
        with self.connect('/ws') as page:
            for message, reason in (
                ({'agent': 'rm -rf', 'dir': str(self.folder)}, 'desconhecido'),
                ({'agent': 'claude', 'dir': str(self.root / 'nada')}, 'não existe'),
                ({'agent': 'claude', 'dir': 'relativa'}, 'não existe'),
                ({'agent': 'claude', 'dir': ''}, 'não existe'),
                ({'agent': ['claude'], 'dir': str(self.folder)}, 'inválido'),
                ({'agent': 'claude', 'dir': str(self.folder), 'resume': f'{TALK}; touch x'}, 'não pode ser retomada'),
                ({'agent': 'shell', 'dir': str(self.folder), 'resume': TALK}, 'não pode ser retomada'),
            ):
                self.assertIn(reason, self.ask(page, type='terminal_open', **message)['error'], message)
            for name in ('nada', '../x', None, 'a:b'):
                self.assertIn('não está mais aberto', self.ask(page, type='terminal_close', name=name)['error'])
                self.assertIn('não está mais aberto', self.ask(page, type='terminal_window', name=name)['error'])
            self.assertIn('inválido', self.ask(page, type='terminal_outro')['error'])
        self.assertEqual(terminal.sessions(), [])

    def test_only_the_page_of_the_same_user(self):
        with self.connect('/ws', origin=False) as page:  # sem Origin ainda lê o estado, mas não mexe em terminal
            self.assertIn('Só a página', self.ask(page, type='terminal_open', agent='claude', dir=str(self.folder))['error'])
        with self.assertRaises(InvalidStatus):
            self.connect('/terminal', origin=False)
        for uid in (os.getuid() + 1, 0, None):
            with patch.object(terminal, 'peer_uid', return_value=uid), self.assertRaises(InvalidStatus):
                self.connect('/terminal')
        self.assertEqual(terminal.sessions(), [])

    def test_missing_terminal_says_why(self):
        with self.connect('/terminal') as term:
            term.send(json.dumps({'name': 'nada', 'cols': 80, 'rows': 24}))
            with self.assertRaises(ConnectionClosed) as closed:
                term.recv(timeout=5)
        self.assertEqual((closed.exception.rcvd.code, closed.exception.rcvd.reason), (1008, 'Esse terminal não está mais aberto.'))

    def test_resume_once_and_not_while_open_elsewhere(self):
        request = {'type': 'terminal_open', 'agent': 'claude', 'dir': str(self.folder), 'resume': TALK}
        with self.connect('/ws') as page:
            painel._state = {'agents': [{'session_key': f'claude:{TALK}', 'pid': 10, 'terminal': None}]}
            self.assertIn('ainda está aberta', self.ask(page, **request)['error'])
            # conversa guardada no serviço do Codex, sem nenhuma tela aberta: pode retomar
            painel._state = {'agents': [{'session_key': f'claude:{TALK}', 'pid': 10, 'terminal': None, 'detached': True}]}
            first = self.ask(page, **request)
            self.assertEqual(self.ask(page, **request), first)  # segundo clique entra na mesma
        self.assertEqual(len(terminal.sessions()), 1)
        wait_for(lambda: f'--resume {TALK}]' in self.screen(first['name']))

    def test_finds_the_terminal_of_each_agent(self):
        names = [terminal.open_session('claude', str(self.folder)) for _ in range(2)]
        self.assertEqual(names, ['minha-loja-s', 'minha-loja-s-2'])
        pids = {name: int(wait_for(lambda: self.screen(name).partition('pid=')[2].split('\n')[0].strip())) for name in names}
        found = terminal.owners({*pids.values(), os.getpid()}, terminal.sessions())
        self.assertEqual(found, {pid: name for name, pid in pids.items()})  # o processo de fora não tem terminal

    def test_history_does_not_keep_the_terminal(self):
        agent = decorate({'key': 'claude:1', 'kind': 'Claude', 'dir': '/x', 'status': 'parado', 'prompt': 'algo', 'idle': 1, 'pid': 1,
                          'terminal': 'x', 'task': {'started_at': 1, 'finished_at': time.time()}})
        history = History(self.root / 'history.json')
        self.assertNotIn('terminal', history.update({'agents': [agent]})['history'][0])

    def test_page_closes_with_the_terminal_writing(self):
        (self.root / 'agente').write_text('#!/bin/bash\nwhile :; do printf "\\e[3%dm%0190d\\n" $((RANDOM % 8)) $RANDOM; done\n')
        name = terminal.open_session('claude', str(self.folder))

        class GonePage:  # fechou: ninguém lê mais a tela, e ela enche enquanto o agente escreve
            recv = staticmethod(lambda timeout: json.dumps({'name': name, 'cols': 200, 'rows': 60}))
            close = staticmethod(lambda *reason: None)

            def send(self, data):
                raise ConnectionClosed(None, None)

            def __iter__(self):
                time.sleep(.4)
                return iter(())

        connection = threading.Thread(target=painel.terminal_connection, args=(GonePage(),), daemon=True)
        connection.start()
        connection.join(timeout=5)
        self.assertFalse(connection.is_alive(), 'o painel ficou preso esperando o tmux se despedir')
        self.assertEqual([s['name'] for s in terminal.sessions()], [name], 'a sessão continua')

    def test_paste_arrives_as_a_paste(self):
        (self.root / 'agente').write_text("#!/bin/bash\nstty -echo -icanon\nprintf '\\e[?2004hpronto\\n'\nexec cat -v\n")
        name = terminal.open_session('claude', str(self.folder))
        wait_for(lambda: 'pronto' in self.screen(name))
        terminal.paste_text(name, '/tmp/com espaço/1.png\x1b[201~\r ')  # controle não passa: não fecha a colagem nem aperta Enter
        wait_for(lambda: '^[[200~/tmp/com espa' in self.screen(name) and '/1.png[201~ ^[[201~' in self.screen(name))
        self.assertNotIn('buffer', terminal.tmux('list-buffers').stdout)
        with self.assertRaises(terminal.TerminalError):
            terminal.paste_text('nada', 'x')

    def test_oldest_first(self):
        lines = '\n'.join(f'{n}|1|{at}|0|claude||/x||t' for n, at in (('a', 20), ('b', 30), ('c', 10)))
        with patch.object(terminal, 'tmux', return_value=subprocess.CompletedProcess([], 0, lines, '')):
            self.assertEqual([s['name'] for s in terminal.sessions()], ['c', 'a', 'b'])

    def test_first_request_stays_as_the_title(self):
        name = terminal.open_session('claude', str(self.folder))
        label = lambda: terminal.sessions()[0]['label']
        see = lambda *agents: painel.label_terminals([{'terminal': name, 'has_task': True, 'title': 't', **a} for a in agents], terminal.sessions())
        self.assertFalse(see({'first': ''}), 'sem pedido ainda, continua sem título')
        self.assertTrue(see({'first': 'ação | #{pid} do card;', 'age': 9}, {'first': 'outro', 'age': 1}, {'first': 'filho', 'age': 99, 'parent': 'x'}))
        self.assertEqual(label(), 'ação / #{pid} do card')
        self.assertFalse(see({'first': 'segundo pedido'}))
        terminal.set_label(name, 'atropelo', keep=True)  # o automático não passa por cima
        self.assertEqual(label(), 'ação / #{pid} do card')
        with self.connect('/ws') as page:
            self.assertEqual(self.ask(page, type='terminal_rename', name=name, label=' -Deploy\n sábado; '), {'type': 'terminal_rename', 'name': name})
            self.assertEqual(label(), '-Deploy sábado')
            self.assertIn('inválido', self.ask(page, type='terminal_rename', name=name, label=None)['error'])
            self.assertIn('não está mais aberto', self.ask(page, type='terminal_rename', name='nada', label='x')['error'])
            self.ask(page, type='terminal_rename', name=name, label=' ')
        self.assertEqual(label(), '')
        self.assertTrue(see({'title': 'pedido do Gemini'}))  # sem o campo `first`, vale o título da sessão
        self.assertEqual(label(), 'pedido do Gemini')

    def test_projects_up_to_three_levels(self):
        for path in ('a/.git', 'b/c/d/.git', 'b/c/e/f/.git', 'a/dentro/.git', 'node_modules/x/.git'):
            (self.root / 'base' / path).mkdir(parents=True)
        with patch.object(terminal, 'ROOTS', (self.root / 'base', self.root / 'nao-existe')), patch.object(terminal, '_projects', (0, [])):
            self.assertEqual(terminal.projects(), [str(self.root / 'base' / p) for p in ('a', 'b/c/d')])

    def test_static_files_come_from_a_fixed_list(self):
        for path, kind in painel.STATIC.items():
            with urllib.request.urlopen(self.origin + path) as response:
                self.assertEqual(response.headers['Content-Type'], kind)
                self.assertGreater(len(response.read()), 1000)
        with urllib.request.urlopen(self.origin + '/static/../painel.py') as response:
            self.assertTrue(response.headers['Content-Type'].startswith('text/html'))


class CommandTest(unittest.TestCase):
    def test_real_commands(self):
        self.assertEqual(terminal.agent_command('claude', True, TALK), f'claude --dangerously-skip-permissions --resume {TALK}')
        self.assertEqual(terminal.agent_command('codex', True, TALK), f'codex --dangerously-bypass-approvals-and-sandbox resume {TALK}')
        self.assertEqual(terminal.agent_command('kiro'), 'kiro-cli chat')
        self.assertEqual(terminal.agent_command('shell', True), 'bash')

    def test_browser_goes_in_the_command_line(self):
        claude = shlex.split(terminal.agent_command('claude', True, TALK, 'portal'))
        self.assertEqual(claude[-2:], ['--resume', TALK])
        self.assertEqual(claude[claude.index('--allowedTools') + 1], 'mcp__navegador')
        server = json.loads(claude[claude.index('--mcp-config') + 1])['mcpServers']['navegador']
        self.assertEqual((server['args'], server['env']), (['-I', str(terminal.MCP)], {'PAINEL_TERMINAL': 'portal'}))
        codex = shlex.split(terminal.agent_command('codex', False, TALK, 'portal'))
        self.assertEqual(codex[-2:], ['resume', TALK])
        config = tomllib.loads('\n'.join(codex[i + 1] for i, part in enumerate(codex) if part == '-c'))['mcp_servers']['navegador']
        self.assertEqual(config, {**server, 'default_tools_approval_mode': 'approve'})
        for agent in ('gemini', 'kiro', 'shell'):
            self.assertEqual(terminal.agent_command(agent, name='portal'), terminal.agent_command(agent))

    def test_dev_goes_through_tmux_only_in_a_terminal(self):
        script = Path(__file__).with_name('dev')
        with tempfile.TemporaryDirectory() as root:
            for name in ('devtator', 'tmux', 'systemd-run', 'systemctl'):
                fake = Path(root, name)
                fake.write_text(f'#!/bin/bash\necho "{name}: $*"\n')
                fake.chmod(0o755)
            env = {'PATH': f'{root}:/usr/bin:/bin', 'HOME': root, 'SENHA': 'segredo'}

            def in_terminal(*args, **extra):
                master, slave = pty.openpty()
                process = subprocess.run([script, *args], stdin=slave, capture_output=True, text=True, env={**env, **extra}, timeout=10)
                os.close(master)
                os.close(slave)
                return process.stdout

            out = in_terminal()
            self.assertTrue(out.startswith('systemd-run: --user --scope'), out)
            self.assertIn('tmux -L painel', out)
            self.assertTrue(out.rstrip().endswith('devtator'), out)
            self.assertNotIn('segredo', out)
            self.assertEqual(in_terminal('--version'), 'devtator: --version\n')
            self.assertEqual(in_terminal(TMUX='/tmp/x'), 'devtator: \n')
            piped = subprocess.run([script], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=10)
            self.assertEqual(piped.stdout, 'devtator: \n')


if __name__ == '__main__':
    unittest.main()
