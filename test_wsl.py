"""O Wallcode no Windows: a conexão chega como root, e quem libera é a chave do atalho. Pastas temporárias e Chrome falso."""
import base64
import http.client
import json
import os
import socket
import subprocess
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

import painel
import terminal
import wsl

PNG = b'\x89PNG\r\n\x1a\nresto'
CONTROL = ('/terminal', '/navegador', '/fundo')  # o que só a página do dono pode abrir
FAKE_CHROME = '#!/bin/bash\necho "$*" >> "$(dirname "$0")/abertos"\n'
FAKE_TMUX = '#!/bin/bash\n[ -e "$(dirname "$0")/terminal-aberto" ]\n'


def wait_for(check, seconds=10):
    end = time.monotonic() + seconds
    while not (value := check()):
        if time.monotonic() > end:
            raise AssertionError('não aconteceu a tempo')
        time.sleep(.02)
    return value


class WindowsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for target, name, value in ((wsl, 'ON', True), (wsl, 'KEY', self.root / 'dados' / 'chave'), (wsl, '_entries', {}),
                                    (painel, 'PRINTS', self.root / 'prints'), (painel, '_notices', [])):
            self.enterContext(patch.object(target, name, value))
        with painel._state_changed:
            painel._state, painel._terminals = {'agents': [], 'updated': 'teste-wsl'}, []
        self.start()

    def start(self):
        with socket.create_server(('127.0.0.1', 0)) as free:  # a origem aceita leva a porta: precisa saber antes
            self.port = free.getsockname()[1]
        server = painel.create_server(self.port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), thread.join(timeout=5)))
        self.origin = f'http://127.0.0.1:{self.port}'

    @staticmethod
    def as_user(uid):
        return patch.object(terminal, 'peer_uid', return_value=uid)

    def from_windows(self):
        return self.as_user(0)

    def get(self, path, headers=None):
        link = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        self.addCleanup(link.close)
        link.request('GET', path, headers=headers or {})
        answer = link.getresponse()
        return answer, answer.read().decode()

    def enter(self):
        """O caminho do atalho: a entrada sai para o seu usuário do Linux, e o Chrome do Windows a troca pelo cookie."""
        entry = self.get('/entrada')[1]
        with self.from_windows():
            return entry, self.get('/entrar?chave=' + entry)[0]

    def cookie(self):
        return self.enter()[1].headers['Set-Cookie'].split(';')[0]

    def connect(self, path, cookie=None, origin=True):
        return connect(f'ws://127.0.0.1:{self.port}{path}', origin=self.origin if origin is True else origin, proxy=None,
                       additional_headers={'Cookie': cookie} if cookie else None)

    def refused(self, path, cookie=None, origin=True):
        with self.assertRaises(InvalidStatus, msg=(path, cookie, origin)) as refusal:
            self.connect(path, cookie, origin)
        self.assertEqual(refusal.exception.response.status_code, 403)

    def allowed(self, cookie):
        with self.connect('/terminal', cookie) as term:  # aceito: agora quem recusa é o terminal, que não existe
            term.send(json.dumps({'name': 'nada', 'cols': 80, 'rows': 24}))
            with self.assertRaises(ConnectionClosed) as closed:
                term.recv(timeout=5)
        self.assertEqual(closed.exception.rcvd.code, 1008)

    def state(self, cookie=None):
        with self.connect('/ws', cookie) as page:
            return json.loads(page.recv(timeout=5))

    # acesso

    def test_the_shortcut_opens_the_terminals(self):
        entry, answer = self.enter()
        self.assertEqual((answer.status, answer.headers['Location'], answer.headers['Cache-Control']), (303, '/', 'no-store'))
        cookie, *flags = answer.headers['Set-Cookie'].split('; ')
        self.assertEqual(flags, ['Max-Age=31536000', 'Path=/', 'HttpOnly', 'SameSite=Strict'])
        self.assertEqual(wsl.KEY.stat().st_mode & 0o777, 0o600)
        with self.from_windows():
            self.allowed(cookie)
            self.assertEqual([self.state(cookie)[k] for k in ('wsl', 'control')], [True, True])
            self.assertEqual([self.state()[k] for k in ('wsl', 'control')], [True, False])
            again = self.get('/entrar?chave=' + entry)[0]
        self.assertEqual((again.status, again.headers['Set-Cookie']), (303, None), 'a entrada vale uma vez só')

    def test_without_the_key_windows_is_refused(self):
        cookie = self.cookie()
        with self.from_windows():
            for path in CONTROL:
                for wrong in (None, 'wallcode=', 'wallcode=' + 'x' * 43, 'outro=' + cookie.partition('=')[2], cookie + 'x'):
                    self.refused(path, wrong)
                for origin in (None, 'http://127.0.0.1:1', 'http://site.example'):
                    self.refused(path, cookie, origin)
            self.refused('/agente-navegador', cookie, None)  # é de programa do Linux: o cookie não serve
            with self.connect('/ws') as page:  # lê o estado, mas não mexe em terminal
                page.send(json.dumps({'type': 'terminal_open', 'agent': 'shell', 'dir': str(self.root)}))
                while 'terminal_result' not in (answer := json.loads(page.recv(timeout=5))):
                    pass
            self.assertIn('Só a página', answer['terminal_result']['error'])

    def test_entry_only_for_a_program_of_the_user(self):
        for uid in (0, os.getuid() + 1, None):
            with self.as_user(uid):
                self.assertEqual(self.get('/entrada')[0].status, 403, uid)
        for headers in ({'Origin': self.origin}, {'Sec-Fetch-Site': 'same-origin'}, {'Host': f'site.example:{self.port}'}):
            self.assertEqual(self.get('/entrada', headers)[0].status, 403, headers)
        self.assertRegex(self.get('/entrada')[1], r'^[\w-]{43}$')

    def test_old_or_invented_entry_does_not_count(self):
        with patch.object(wsl, 'ENTRY_TTL', -1):
            expired = self.get('/entrada')[1]
        for entry in (expired, '', 'inventada'):
            answer = self.get('/entrar?chave=' + entry)[0]
            self.assertEqual((answer.status, answer.headers['Set-Cookie']), (303, None), entry)
        self.get('/entrada')
        self.assertNotIn(expired, wsl._entries, 'entrada vencida não fica guardada')
        self.assertFalse(wsl.KEY.exists(), 'sem entrada válida, a chave nem nasce')

    def test_access_survives_a_restart_until_the_key_is_deleted(self):
        cookie = self.cookie()
        self.start()
        with self.from_windows():
            self.allowed(cookie)
            wsl.KEY.unlink()
            self.refused('/terminal', cookie)
        self.assertNotEqual(self.cookie(), cookie)

    def test_cookies_of_other_local_servers_do_not_get_in_the_way(self):
        cookie = self.cookie()
        with self.from_windows():
            self.allowed(f'sessao={{"a": 1, "b": "x;y"}}; nome=ção; {cookie}; tema="escuro')

    def test_on_linux_the_key_is_worth_nothing(self):
        cookie = self.cookie()
        with patch.object(wsl, 'ON', False):
            self.assertIn('<!doctype html>', self.get('/entrada')[1])
            with self.from_windows():
                self.refused('/terminal', cookie)
                self.assertEqual([self.state(cookie)[k] for k in ('wsl', 'control')], [False, False])
            self.allowed(None)
            self.assertEqual([self.state()[k] for k in ('wsl', 'control')], [False, True])

    # avisos

    AGENT = {'kind': 'Codex', 'status': 'parado', 'activity': 'waiting', 'title': 'Trocar o botão', 'dir': '/portal', 'reason': 'Fez uma pergunta', 'pid': 7}

    def announce_all(self):
        painel.notify(self.AGENT)
        painel.notify_plan({'project': 'portal'})
        painel.notify_docs([{'name': 'pr.md', 'project': 'portal'}])
        painel.notify_docs([{'name': 'a.md', 'project': 'portal'}, {'name': 'b.md', 'project': 'portal'}])
        painel.notify_step({'step': 2, 'total': 5, 'agent': 'Codex', 'project': 'portal'})

    def test_windows_shows_the_notices_through_the_page(self):
        with self.connect('/ws') as page, patch.object(painel.subprocess, 'run') as run:
            self.assertEqual(json.loads(page.recv(timeout=5))['notices'], [])
            painel.notify_plan({'project': 'portal'})
            notice = json.loads(page.recv(timeout=5))['notices'][0]
            self.assertEqual({k: v for k, v in notice.items() if k != 'id'},
                             {'title': 'Claude mandou um plano para aprovar', 'text': 'portal: aprove ou peça ajuste', 'to': '#planos'})
            self.announce_all()
            run.assert_not_called()
        kept = self.state()['notices']
        self.assertEqual([n['to'] for n in kept], ['#sessoes', '#planos', '#planos', '#planos', '#testes'], 'só os últimos')
        self.assertEqual([n['id'] for n in kept], sorted({n['id'] for n in kept}))
        self.assertLess(kept[-1]['id'], 2 ** 53, 'cabe num número do JavaScript')

    def test_notice_opens_the_place_of_the_session(self):
        painel._terminals = [{'name': 'portal'}]
        for agent, to in (({'terminal': 'portal'}, '#terminal/portal'), ({'terminal': 'encerrado'}, '#sessoes'), ({'pid': None}, '#historico')):
            painel.notify({**self.AGENT, **agent})
            self.assertEqual(painel._notices[-1]['to'], to)

    def test_linux_still_uses_the_desktop(self):
        with patch.object(wsl, 'ON', False), patch.object(painel.subprocess, 'run') as run:
            self.announce_all()
        self.assertEqual(painel._notices, [])
        self.assertEqual([call.args[0] for call in run.call_args_list], [['notify-send', '-a', 'Wallcode', *text] for text in (
            ('Codex aguardando você', 'Trocar o botão\nFez uma pergunta'),
            ('Claude mandou um plano para aprovar', 'portal: aprove ou peça ajuste em http://127.0.0.1:8787/#planos'),
            ('Claude escreveu pr.md', 'portal: leia e aprove em http://127.0.0.1:8787/#planos'),
            ('Claude escreveu 2 documentos', 'portal: leia e aprove em http://127.0.0.1:8787/#planos'),
            ('Passo 2 de 5 esperando você', 'Codex · portal: http://127.0.0.1:8787/#testes'))])

    # print e fontes

    def test_pasted_print_becomes_a_path_in_the_terminal(self):
        image = base64.b64encode(PNG).decode()

        def ask(page, images, name='portal'):
            page.send(json.dumps({'type': 'terminal_print', 'name': name, 'images': images}))
            while 'terminal_result' not in (answer := json.loads(page.recv(timeout=5))):
                pass
            return answer['terminal_result']

        with patch.object(terminal, 'check', self.check), patch.object(terminal, 'paste_text') as typed, patch.object(terminal, 'sessions', return_value=[]):
            with self.connect('/ws') as page:
                self.assertEqual(ask(page, [image, image]), {'type': 'terminal_print', 'name': 'portal'})
                name, text = typed.call_args.args
                paths = [Path(p) for p in text.split()]
                self.assertEqual((name, text[-1], [p.name for p in paths]), ('portal', ' ', ['1.png', '2.png']))
                self.assertEqual([(p.read_bytes(), p.stat().st_mode & 0o777) for p in paths], [(PNG, 0o600)] * 2)
                for images in ([], None, 'x', [image] * 5, ['!'], [base64.b64encode(b'<svg>').decode()], [3]):
                    self.assertIn('não foi aceita', ask(page, images)['error'], images)
                with patch.object(painel, 'PRINT_BYTES', 5):
                    self.assertIn('não foi aceita', ask(page, [image])['error'])
                self.assertIn('não está mais aberto', ask(page, [image], 'nada')['error'])
                with patch.object(painel, 'PRINTS', Path('/proc/nada')):
                    self.assertIn('gravar', ask(page, [image])['error'])
            typed.assert_called_once()
            with self.from_windows(), self.connect('/ws') as page:
                self.assertIn('Só a página', ask(page, [image])['error'])

    @staticmethod
    def check(name):
        if name != 'portal':
            raise terminal.TerminalError('Esse terminal não está mais aberto.')
        return name

    def test_fonts_come_from_windows(self):
        listed = '\ufeffSegoe UI\r\nArial\r\nWingdings 2\r\nSegoe MDL2 Assets\r\nSegoe UI Emoji\r\nMá"fonte\r\n\r\nConsolas\r\n'.encode()
        with patch.object(wsl.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, listed)):
            self.assertEqual(json.loads(self.get('/fontes')[1]), ['Arial', 'Consolas', 'Segoe UI'])
        with patch.object(wsl, 'POWERSHELL', '/nada'), patch.object(painel, 'sh', return_value='Ubuntu,Ubuntu Light\n'):
            self.assertEqual(painel.font_names(), ['Ubuntu'], 'sem resposta do Windows, valem as do Linux')
        with patch.object(wsl, 'ON', False), patch.object(wsl, 'font_names') as windows, patch.object(painel, 'sh', return_value='Ubuntu\n'):
            self.assertEqual(painel.font_names(), ['Ubuntu'])
            windows.assert_not_called()

    # o atalho

    def open(self, **env):
        for name, text in (('chrome', FAKE_CHROME), ('tmux', FAKE_TMUX)):
            (self.root / name).write_text(text)
            (self.root / name).chmod(0o755)
        process = subprocess.Popen([Path(__file__).with_name('windows') / 'abrir'], stdout=subprocess.DEVNULL, env={
            'PATH': f'{self.root}:/usr/bin:/bin', 'HOME': str(self.root), 'TMPDIR': str(self.root), 'PAINEL_CHROME': str(self.root / 'chrome'),
            'PAINEL_ENDERECO': self.origin, 'PAINEL_PAUSA': '.05', **env})
        self.addCleanup(lambda: (process.kill(), process.wait()))
        return process

    def opened(self):
        try:
            return (self.root / 'abertos').read_text().splitlines()
        except OSError:
            return []

    def test_shortcut_opens_chrome_and_holds_wsl_while_in_use(self):
        with self.connect('/ws'):
            process = self.open()
            page, = wait_for(self.opened)
            self.assertRegex(page, rf'^--app={self.origin}/entrar\?chave=[\w-]{{43}}$')
            with self.from_windows():
                self.assertIn('wallcode=', self.get(page.partition(self.origin)[2])[0].headers['Set-Cookie'])
            time.sleep(.8)
            self.assertIsNone(process.poll(), 'com a página aberta, segura o WSL')
            second = self.open(PAINEL_PAUSA='.6')
            wait_for(lambda: len(self.opened()) == 2)
            self.assertIsNone(second.poll(), 'sair logo depois de chamar o Chrome faz o Windows desistir de abrir')
            self.assertEqual(second.wait(timeout=5), 0, 'a segunda janela não segura de novo')
            (self.root / 'terminal-aberto').touch()
        time.sleep(.8)
        self.assertIsNone(process.poll(), 'com terminal aberto, segura mesmo sem página')
        (self.root / 'terminal-aberto').unlink()
        self.assertEqual(process.wait(timeout=5), 0, 'sem página e sem terminal, solta')

    def test_shortcut_opens_even_when_the_panel_is_strange(self):
        with patch.object(wsl, 'ON', False):  # painel de antes: responde a página no lugar da entrada
            self.open()
            self.assertEqual(wait_for(self.opened), [f'--app={self.origin}/'])


class WindowsAgentsTest(unittest.TestCase):
    """Quem usa o Claude no próprio Windows: sessões, histórico e memória saem da pasta de usuário de lá."""
    ID = '11111111-2222-3333-4444-555555555555'

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = time.time()
        self.enterContext(patch.object(wsl, 'ON', True))
        self.enterContext(patch.object(painel, 'CLAUDE_DIR', self.root / 'linux'))
        self.enterContext(patch.object(painel, '_claude_sessions', {}))
        self.enterContext(patch.object(wsl, '_home', (0.0, self.root)))
        self.enterContext(patch.object(wsl, '_pids', (time.monotonic() + 60, {'claude.exe': frozenset({500})})))
        self.log = self.root / '.claude' / 'projects' / 'C--dev-loja' / f'{self.ID}.jsonl'
        self.log.parent.mkdir(parents=True)
        (self.root / '.claude' / 'sessions').mkdir()
        self.write_log(self.log)
        self.register(500, self.ID)

    def write_log(self, path):
        def at(ago):
            return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self.now - ago))
        lines = [{'type': 'user', 'timestamp': at(90), 'cwd': 'C:\\dev\\loja', 'message': {'content': 'Corrija o frete'}},
                 {'type': 'assistant', 'timestamp': at(40), 'message': {'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'Pronto'}]}},
                 {'type': 'system', 'subtype': 'turn_duration', 'timestamp': at(39)}]
        path.write_text('\n'.join(map(json.dumps, lines)))

    def register(self, pid, session_id):
        (self.root / '.claude' / 'sessions' / f'{pid}.json').write_text(json.dumps({
            'pid': pid, 'sessionId': session_id, 'cwd': 'C:\\dev\\loja', 'startedAt': (self.now - 100) * 1000, 'status': 'idle'}))

    def test_open_session_appears_and_never_mixes_with_linux(self):
        self.register(501, self.ID)  # registro que sobrou de um processo já fechado
        (self.root / '.claude' / 'sessions' / '502.json').write_text('quebrado')
        agent, = painel.windows_claude_agents(self.now)
        shown = painel.decorate(agent, self.now)
        self.assertEqual((shown['title'], shown['project'], shown['activity'], shown['windows']), ('Corrija o frete', 'loja', 'waiting', True))
        self.assertEqual(agent['session_key'], f'claude:{self.ID}')
        self.assertNotIsInstance(agent['pid'], int, 'o número é do Windows e pode ser o de outro processo no Linux')
        with patch.object(painel, 'processes', return_value=[]), patch.object(painel, 'agy_agents', return_value=[]), \
                patch.object(painel, 'kiro_agents', return_value=[]), patch.object(painel, 'codex_agents', return_value=[]), \
                patch.object(painel, 'refresh_terminals', return_value=[]), patch.object(painel, 'notify'), \
                patch.object(terminal, 'owners', return_value={}) as owners:
            self.assertEqual([a['key'] for a in painel.collect()['agents']], ['claude:win500'])
            self.assertEqual(owners.call_args.args[0], set())

    def test_recent_conversations_go_to_history(self):
        old = self.log.with_name('velha.jsonl')
        self.write_log(old)
        os.utime(old, (self.now - 8 * 86400,) * 2)
        closed, = painel.windows_claude_closed(self.now)
        self.assertEqual([task['prompt'] for task in closed['completed']], ['Corrija o frete'])
        history = painel.History(self.root / 'history.json').update({'agents': []}, self.now, closed=[closed])['history']
        self.assertEqual([(h['title'], h['project'], h['windows']) for h in history], [('Corrija o frete', 'loja', True)])

    def test_memory_comes_from_windows_when_linux_has_none(self):
        program = self.root / painel.WIN_MEMORY
        program.parent.mkdir(parents=True)
        program.touch()
        with patch.object(painel, 'AI_MEMORY', self.root / 'nada'), patch.object(painel, 'sh', return_value='[]') as sh:
            self.assertEqual(painel.memory_recent(), [])
            self.assertEqual(sh.call_args.args[0], str(program))
        with patch.object(painel, 'AI_MEMORY', program.with_name('ai-memory.exe')), patch.object(painel, 'sh', return_value='') as sh:
            self.assertIsNone(painel.memory_recent())

    def codex_log(self, name, ago, *events):
        def at(seconds):
            return datetime.fromtimestamp(self.now - seconds, timezone.utc).isoformat()
        folder = self.root / painel.WIN_CODEX / '2026' / '12' / '20'
        folder.mkdir(parents=True, exist_ok=True)
        rows = [{'type': 'session_meta', 'payload': {'id': name, 'timestamp': at(ago + 50), 'cwd': 'C:\\dev\\loja'}},
                {'type': 'response_item', 'payload': {'role': 'user', 'content': 'Revise o frete'}, 'timestamp': at(ago + 50)},
                *({'type': 'event_msg', 'timestamp': at(ago), 'payload': event} for event in events)]
        path = folder / f'rollout-{name}.jsonl'
        path.write_text('\n'.join(map(json.dumps, rows)))
        os.utime(path, (self.now - ago,) * 2)
        return path

    def test_windows_codex_state_comes_from_its_log(self):
        done = {'type': 'task_complete', 'last_agent_message': 'Revisado'}
        for name, ago, events in (('viva', 10, ()), ('quieta', 600, ()), ('largada', 7200, ()), ('pronta', 60, (done,))):
            self.codex_log(name, ago, *events)
        self.codex_log('velha', 8 * 86400, done)
        (self.root / painel.WIN_CODEX / '2026' / '12' / '20' / 'rollout-compactada.jsonl.zst').write_bytes(b'\x28\xb5')
        with patch.object(painel, '_cache', {}), patch.object(wsl, '_pids', (time.monotonic() + 60, {'codex.exe': frozenset({9})})):
            agents = {a['key']: a for a in painel.windows_codex(self.now)}
        self.assertEqual({key: a['status'] for key, a in agents.items()},
                         {'codex:viva': 'trabalhando', 'codex:quieta': 'parado', 'codex:largada': 'interrompido', 'codex:pronta': 'terminou'})
        self.assertTrue(all(a['windows'] and a['pid'] is None for a in agents.values()))
        with patch.object(painel, '_cache', {}):  # programa fechado: nada pode estar trabalhando
            self.assertNotIn('trabalhando', {a['status'] for a in painel.windows_codex(self.now)})

    def test_big_codex_log_is_not_read_again_right_away(self):
        path = self.codex_log('grande', 10)
        with patch.object(painel, '_cache', {}):
            first = painel.codex_session(path, 30)
            os.utime(path, (self.now, self.now))
            self.assertIs(painel.codex_session(path, 30), first)
            self.assertIsNot(painel.codex_session(path), first, 'no Linux segue lendo a cada mudança')

    def test_windows_gemini_reads_a_copy_of_the_database(self):
        def at(ago):
            return datetime.fromtimestamp(self.now - ago, timezone.utc).isoformat(' ')
        path = self.root / painel.WIN_GEMINI
        path.parent.mkdir(parents=True)
        base = sqlite3.connect(path)
        base.execute('CREATE TABLE conversation_summaries (conversation_id, title, preview, step_count, last_user_input_time, last_modified_time, workspace_uris, status, killed)')
        for key, ago, state in (('a', 60, 'CASCADE_RUN_STATUS_IDLE'), ('b', 5, 'CASCADE_RUN_STATUS_RUNNING'), ('c', 9 * 86400, 'CASCADE_RUN_STATUS_IDLE')):
            base.execute('INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,0)',
                         (key, '', 'Revise o frete', 4, at(ago + 30), at(ago), '["file:///C:/dev/minha%20loja"]', state))
        base.commit()
        base.close()
        before = path.read_bytes()
        with patch.object(painel, '_win_gemini', {'sig': None, 'rows': []}), \
                patch.object(wsl, '_pids', (time.monotonic() + 60, {'agy.exe': frozenset({9})})):
            agents = {a['key']: painel.decorate(a, self.now) for a in painel.windows_gemini(self.now)}
        self.assertEqual({key: (a['activity'], a['project'], a['title']) for key, a in agents.items()},
                         {'gemini:a': ('completed', 'minha loja', 'Revise o frete'), 'gemini:b': ('working', 'minha loja', 'Revise o frete')})
        self.assertEqual((len(agents['gemini:a']['completed']), agents['gemini:b']['completed']), (1, []))
        self.assertEqual((path.read_bytes(), sorted(f.name for f in path.parent.iterdir())), (before, [path.name]))
        with patch.object(painel, '_win_gemini', {'sig': None, 'rows': []}), \
                patch.object(wsl, '_pids', (time.monotonic() + 60, {'agy.exe': frozenset({9})})):
            good = painel.windows_gemini(self.now)
            path.write_text('isto não é um banco')  # ou o Windows negou a leitura: a sessão não pode sumir e virar aviso
            self.assertEqual([a['key'] for a in painel.windows_gemini(self.now)], [a['key'] for a in good])
        with patch.object(painel, '_win_gemini', {'sig': None, 'rows': []}):
            self.assertEqual(painel.windows_gemini(self.now), [])

    def test_delegated_session_points_to_the_claude_that_opened_it(self):
        def claude(key, folder, command, at):
            self.write_log(self.log)
            with self.log.open('a') as stream:
                stream.write('\n' + json.dumps({'type': 'assistant', 'cwd': folder, 'timestamp': datetime.fromtimestamp(at, timezone.utc).isoformat(),
                                                'message': {'content': [{'type': 'tool_use', 'id': 'x', 'name': 'Bash', 'input': {'command': command}}]}}))
            painel._claude_sessions.clear()
            return {'kind': 'Claude', 'session_key': key, 'delegations': painel.claude_session(self.log).get('delegations', [])}
        at = self.now - 100
        same, inside = claude('claude:1', 'C:\\dev\\loja', 'codex exec "revise"', at), claude('claude:2', 'C:\\dev', 'cd ../_wt/orq-7e && agy.exe --model x -p "revise"', at)
        self.assertEqual(claude('claude:3', 'C:\\dev\\loja', 'codex --version; ls -p', at)['delegations'], [])
        codex = {'kind': 'Codex', 'dir': 'C:\\dev\\loja', 'started': at + 3}
        late = {**codex, 'started': at + 300}
        gemini = {'kind': 'Gemini', 'dir': 'C:\\dev\\_wt\\orq-7e', 'started': at + 8}
        other = {**gemini, 'dir': 'C:\\dev\\_wt\\orq-7'}
        painel.mark_delegated([same, inside, codex, late, gemini, other])
        self.assertEqual([a.get('parent') for a in (codex, late, gemini, other)], ['claude:1', None, 'claude:2', None])

    def test_quota_uses_the_windows_programs_when_linux_has_none(self):
        exe, agy = self.root / painel.WIN_CODEX_EXE / 'abc' / 'codex.exe', self.root / painel.WIN_AGY
        for file in (exe, agy):
            file.parent.mkdir(parents=True)
            file.touch()
        with patch.object(painel, 'CODEX_SESSIONS', self.root / 'nada' / 'sessions'), patch.object(painel, 'AGY', self.root / 'nada' / 'agy'):
            self.assertEqual(painel.codex_program(), (str(exe), {'cwd': '/mnt/c'}))
            self.assertEqual(painel.agy_place(), (str(agy), self.root / painel.WIN_AGY_DIR, {'cwd': '/mnt/c'}))
            answer = {'rateLimits': {'planType': 'plus', 'primary': {'usedPercent': 3, 'windowDurationMins': 300, 'resetsAt': 9}, 'secondary': None}}
            with patch.object(painel, '_codex_quota', {'at': 0.0, 'rows': None}), patch.object(painel, 'ask_program', return_value=answer) as ask:
                self.assertEqual(painel.codex_quota(self.now)['windows'], [{'minutes': 300, 'used': 3, 'resets_at': 9}])
                self.assertEqual([method for method, _ in ask.call_args.args[1]], ['initialize', 'account/rateLimits/read'], 'nada que abra conversa')
                ask.return_value = None
                self.assertEqual(painel.codex_quota(self.now + 301)['as_of'], self.now, 'sem resposta, fica a última boa')

    def test_windows_process_list_survives_a_failure(self):
        listing = '"claude.exe","700","Console","1","200.000 K"\r\n"claude.exe","701","Console","1","80.000 K"\r\n'
        for answer, expected in ((listing, {700, 701}), ('', {500}), ('INFO: nenhuma tarefa\r\n', set())):  # vazio é falha
            with patch.object(wsl, '_pids', (0.0, {'claude.exe': frozenset({500})})), patch.object(wsl, 'run', return_value=answer):
                self.assertEqual(wsl.agent_pids('claude.exe'), expected)

    def test_home_is_only_asked_inside_wsl(self):
        with patch.object(wsl, '_home', (0.0, None)), patch.object(wsl, 'run', side_effect=['C:\\Users\\ana\r\n', f'{self.root}\n']):
            self.assertEqual(wsl.home(), self.root)
        with patch.object(wsl, '_home', (0.0, None)), patch.object(wsl, 'run', return_value='') as run:
            self.assertIsNone(wsl.home())
            self.assertIsNone(wsl.home())
            self.assertEqual(run.call_count, 1, 'sem resposta, espera antes de perguntar de novo')
        with patch.object(wsl, 'ON', False):
            self.assertIsNone(wsl.home())
            self.assertEqual((painel.windows_claude_agents(self.now), painel.windows_claude_closed(self.now)), ([], []))


if __name__ == '__main__':
    unittest.main()
