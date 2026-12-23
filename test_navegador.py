"""Navegador do painel com Chrome de verdade, perfil temporário e um site falso nesta máquina."""
import base64
import http.server
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect
import navegador
import painel
import painel_mcp
import terminal

SITE = '''<!doctype html><meta charset="utf-8"><title>Loja</title><style>body{margin:0;font:16px sans-serif} body>*{position:absolute;left:10px;width:300px;height:30px}</style>
<h1 style="top:0">Usuários</h1><input id="nome" aria-label="Nome" style="top:50px"><button id="b" style="top:100px" onclick="document.title='Clicou '+nome.value">Salvar</button>
<select id="s" aria-label="Perfil" style="top:150px" onchange="document.title='Perfil '+value"><option>Comum<option>Admin<option disabled>Bloqueado</select>
<button style="top:200px" onclick="document.title=confirm('Apagar tudo?')?'Apagou':'Desistiu'">Apagar</button>
<a href="/outra" target="_blank" style="top:250px">Abrir outra</a><a href="http://fora.localhost:PORTA/fora" style="top:300px">Ir para fora</a>
<button style="top:350px" onclick="console.error('quebrou feio'); fetch('/erro500')">Quebrar</button><input type="file" style="top:400px"><a href="file:///etc/passwd" style="top:450px">Arquivo</a>
<script>nome.addEventListener('keydown', e => { window.teclas = (window.teclas || '') + e.key; }); document.cookie='entrou=sim; max-age=9999'</script>'''


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = {'/': SITE.replace('PORTA', str(self.server.server_port)), '/outra': '<title>Outra</title>outra página',
                '/fora': '<title>Segredo</title><button>Transferir</button>', '/cookie': f'<title>cookie {self.headers.get("Cookie")}</title>'}.get(self.path)
        self.send_response(500 if body is None else 200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write((body or 'erro').encode())

    def log_message(self, *args):
        pass


class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.site.shutdown)
        cls.url = f'http://localhost:{cls.site.server_port}'
        cls.outside = f'http://fora.localhost:{cls.site.server_port}'

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        with socket.create_server(('127.0.0.1', 0)) as free:
            self.port = free.getsockname()[1]
        self.chrome = navegador.Chrome(self.port)
        real = navegador.local_site
        for target, name, value in ((navegador, 'PROFILE', self.root / 'perfil'), (painel, '_browser', self.chrome), (painel, 'PRINTS', self.root / 'prints'),
                                    (navegador, 'local_site', lambda url: 'fora.' not in url and real(url)),
                                    (terminal, 'check', self.check), (painel_mcp, 'TERMINAL', 'portal'),
                                    (painel_mcp, 'BROWSER_URL', f'ws://127.0.0.1:{self.port}/agente-navegador')):
            self.enterContext(patch.object(target, name, value))
        self.addCleanup(self.quit)
        server = painel.create_server(self.port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), thread.join(timeout=5)))

    @staticmethod
    def check(name):
        if name not in ('portal', 'frota'):
            raise terminal.TerminalError('Esse terminal não está mais aberto.')
        return name

    def quit(self):
        for name in list(self.chrome.tabs):
            self.chrome.close(name)
        if self.chrome.process:
            self.chrome.process.wait(timeout=10)

    def page(self, name='geral', url=None):
        ws = self.enterContext(connect(f'ws://127.0.0.1:{self.port}/navegador', origin=f'http://127.0.0.1:{self.port}', proxy=None, max_size=None))
        ws.pictures = []
        ws.send(json.dumps({'name': name}))
        ws.send(json.dumps({'type': 'size', 'w': 800, 'h': 600}))
        self.until(ws, lambda s: 'url' in s)
        if url:
            self.do(ws, 'go', url=url)
            self.until(ws, lambda s: s.get('title') and not s['loading'] and s['url'].startswith(url))
        return ws

    def do(self, ws, action, **message):
        ws.send(json.dumps({'type': action, **message}))

    def until(self, ws, check, seconds=10):
        end, last = time.monotonic() + seconds, None
        while time.monotonic() < end:
            try:
                message = ws.recv(timeout=max(.01, end - time.monotonic()))
            except TimeoutError:
                break
            if isinstance(message, bytes):
                ws.pictures.append(message)
            elif check(last := json.loads(message)):
                return last
        self.fail(f'não aconteceu a tempo; último estado: {last}')

    def click(self, ws, y, x=60):
        for kind, buttons in (('move', 0), ('down', 1), ('up', 0)):
            self.do(ws, 'mouse', kind=kind, x=x, y=y, button='none' if kind == 'move' else 'left', buttons=buttons, clicks=1)

    def agent(self, tool, **args):
        reply = painel_mcp.handle({'id': 1, 'method': 'tools/call', 'params': {'name': 'navegador_' + tool, 'arguments': args}})['result']
        return reply['isError'], reply['content'][0]['text'], reply['content']

    def ref(self, label):
        failed, text, _ = self.agent('ver')
        self.assertFalse(failed, text)
        line = next((line for line in text.splitlines() if line.startswith('[') and label in line), None)
        self.assertIsNotNone(line, text)
        return int(line[1:line.index(']')])

    def test_page_sees_clicks_and_types(self):
        ws = self.page(url=self.url)
        while not ws.pictures:
            if isinstance(message := ws.recv(timeout=5), bytes):
                ws.pictures.append(message)
        self.assertTrue(ws.pictures[-1].startswith(b'\xff\xd8'))
        self.click(ws, 65)
        for char in 'oi':
            self.do(ws, 'key', kind='down', key=char, code='Key' + char.upper(), number=ord(char.upper()), text=char)
            self.do(ws, 'key', kind='up', key=char, code='Key' + char.upper(), number=ord(char.upper()))
        self.do(ws, 'text', text=' ação')
        self.click(ws, 115)
        self.until(ws, lambda s: s['title'] == 'Clicou oi ação')
        tab = self.chrome.tabs['geral']
        self.assertEqual(tab.call('Runtime.evaluate', expression='teclas')['result']['value'], 'oi')  # o site recebe a tecla, não só o texto
        # Ctrl+A e copiar
        self.click(ws, 65)
        self.do(ws, 'key', kind='down', key='a', code='KeyA', number=65, mods=2)
        self.do(ws, 'key', kind='up', key='a', code='KeyA', number=65, mods=2)
        self.do(ws, 'copy')
        self.assertEqual(self.until(ws, lambda s: 'copied' in s)['copied'], 'oi ação')
        # imagem acompanha o tamanho da divisão
        self.do(ws, 'size', w=500, h=400)
        time.sleep(.5)
        self.assertEqual(tab.call('Runtime.evaluate', expression='innerWidth')['result']['value'], 500)

    def test_picture_keeps_coming_when_the_page_is_slow(self):
        self.page('geral', self.url)
        tab = self.chrome.open('portal')  # olhando, mas sem ninguém recebendo os quadros: o mesmo que uma página travada
        tab.watch(True)
        tab.go(self.url)
        tab.settle()
        tab.call('Runtime.evaluate', expression="setInterval(() => { document.body.style.background = '#' + Math.random().toString(16).slice(2, 8); }, 30)")
        before, end = tab.frame_no, time.monotonic() + 5
        while tab.frame_no < before + 10 and time.monotonic() < end:
            time.sleep(.05)
        self.assertGreaterEqual(tab.frame_no, before + 10)

    def test_picture_keeps_coming_while_another_terminal_uses_its_browser(self):
        first, second = self.chrome.open('portal'), None
        first.watch(True)
        first.go(self.url)
        first.settle()

        def updates(tab, step):
            tab.call('Page.getLayoutMetrics')
            before, end = tab.frame_no, time.monotonic() + 4
            tab.call('Runtime.evaluate', expression="document.body.style.background = '#' + Math.random().toString(16).slice(2, 8)")
            while tab.frame_no == before and time.monotonic() < end:
                time.sleep(.02)
            self.assertGreater(tab.frame_no, before, step)
            self.assertEqual(tab.call('Runtime.evaluate', expression='document.visibilityState')['result']['value'], 'visible', step)

        updates(first, 'sozinho')
        second = self.chrome.open('padaria')
        updates(first, 'o outro abriu')
        second.agent('abrir', {'url': self.url})
        second.agent('print', {})
        updates(first, 'o agente usou o outro')
        second.watch(True)
        updates(second, 'os dois na tela')
        updates(first, 'os dois na tela')
        self.chrome.close('padaria')
        updates(first, 'o outro fechou')

    def test_list_dialog_popup_history_and_file(self):
        ws = self.page(url=self.url)
        self.click(ws, 165)  # a lista não sai na imagem: a página do painel recebe as opções
        select = self.until(ws, lambda s: s.get('select'))['select']
        self.assertEqual([(o['text'], o['off']) for o in select['options']], [('Comum', False), ('Admin', False), ('Bloqueado', True)])
        self.do(ws, 'choose', index=1)
        self.assertIsNone(self.until(ws, lambda s: s['title'] == 'Perfil Admin')['select'])
        for accept, title in ((False, 'Desistiu'), (True, 'Apagou')):
            self.click(ws, 215)
            self.assertEqual(self.until(ws, lambda s: s.get('dialog'))['dialog']['message'], 'Apagar tudo?')
            self.do(ws, 'dialog', accept=accept)
            self.assertIsNone(self.until(ws, lambda s: s['title'] == title)['dialog'])
        self.click(ws, 265)
        self.until(ws, lambda s: s['title'] == 'Outra' and s['popup'])
        self.do(ws, 'close_page')
        self.until(ws, lambda s: s['title'] == 'Apagou' and not s['popup'])
        self.do(ws, 'go', url=self.url + '/outra')
        self.until(ws, lambda s: s['title'] == 'Outra')
        self.do(ws, 'back')
        self.until(ws, lambda s: s['url'] == self.url + '/')
        self.do(ws, 'forward')
        self.until(ws, lambda s: s['url'].endswith('/outra'))
        self.do(ws, 'back')
        self.until(ws, lambda s: s['url'] == self.url + '/' and not s['loading'])
        time.sleep(.3)
        self.click(ws, 415)
        self.until(ws, lambda s: 'Enviar arquivo' in s['notice'])
        self.click(ws, 465)  # link para arquivo da máquina
        time.sleep(.5)
        self.assertEqual(self.chrome.tabs['geral'].page.url, self.url + '/')

    def test_refuses_what_is_not_a_site(self):
        ws = self.page()
        for url in ('file:///etc/passwd', 'chrome://settings', 'javascript:alert(1)', 'data:text/html,x', '', 'a b', None):
            self.do(ws, 'go', url=url)
            self.assertIn('Endereço inválido', self.until(ws, lambda s: s['notice'])['notice'], url)
            self.chrome.tabs['geral'].say('')
        self.do(ws, 'go', url=f'http://localhost:{self.port}/')
        self.assertIn('dentro dele mesmo', self.until(ws, lambda s: s['notice'])['notice'])
        for message in ({'type': 'Runtime.evaluate', 'expression': '1'}, {'type': 'mouse', 'kind': 'down', 'x': 'a', 'y': 1}, {'type': 'mouse', 'kind': 'x', 'x': 1, 'y': 1},
                        {'type': 'size', 'w': 1e9, 'h': 1}, {'type': 'key', 'kind': 'char', 'key': 'a'}, {'type': 'allow', 'on': True, 'site': 'https://banco.com'}):
            self.chrome.tabs['geral'].say('')
            ws.send(json.dumps(message))
            self.assertRegex(self.until(ws, lambda s: s['notice'])['notice'], 'Pedido inválido|A página mudou', message)

    def test_who_can_connect(self):
        for path, origin in (('/navegador', None), ('/navegador', 'http://localhost:1'), ('/agente-navegador', f'http://127.0.0.1:{self.port}')):
            with self.assertRaises(InvalidStatus, msg=(path, origin)):
                connect(f'ws://127.0.0.1:{self.port}{path}', origin=origin, proxy=None)
        with patch.object(terminal, 'peer_uid', return_value=os.getuid() + 1):
            for path, origin in (('/navegador', f'http://127.0.0.1:{self.port}'), ('/agente-navegador', None)):
                with self.assertRaises(InvalidStatus, msg=path):
                    connect(f'ws://127.0.0.1:{self.port}{path}', origin=origin, proxy=None)
        with connect(f'ws://127.0.0.1:{self.port}/navegador', origin=f'http://127.0.0.1:{self.port}', proxy=None) as ws:
            ws.send(json.dumps({'name': 'nada'}))
            with self.assertRaises(ConnectionClosed) as closed:
                ws.recv(timeout=5)
        self.assertEqual(closed.exception.rcvd.reason, 'Esse terminal não está mais aberto.')
        self.assertFalse(self.chrome.alive())  # nada disso chegou a abrir o Chrome

    def test_crash_close_and_login_kept(self):
        ws = self.page(url=self.url)
        self.chrome.process.kill()
        self.assertIn('fechou', self.until(ws, lambda s: s.get('gone'))['notice'])
        ws = self.page(url=self.url)
        self.do(ws, 'close')
        self.until(ws, lambda s: s.get('gone'))
        ws = self.page(url=self.url + '/cookie')  # logo em seguida: espera o Chrome anterior gravar e sair
        self.assertEqual(self.chrome.tabs['geral'].page.title, 'cookie entrou=sim')
        self.assertEqual((self.root / 'perfil').stat().st_mode & 0o777, 0o700)

    def test_closes_with_the_terminal_and_when_idle(self):
        ws = self.page('portal', self.url)
        self.page('geral', self.url)
        self.chrome.keep({'geral', 'portal'}, time.time() + 2 * navegador.IDLE)
        self.assertEqual(set(self.chrome.tabs), {'geral', 'portal'})  # tem gente olhando
        self.chrome.keep({'geral'})
        self.until(ws, lambda s: s.get('gone'))
        self.assertEqual(set(self.chrome.tabs), {'geral'})
        self.chrome.tabs['geral'].viewers = 0
        self.chrome.keep({'geral'}, time.time() + 2 * navegador.IDLE)
        self.assertEqual(self.chrome.tabs, {})

    def test_agent_uses_the_same_page(self):
        ws = self.page('portal')
        self.assertIn('vazio', self.agent('ver')[1])
        failed, text, _ = self.agent('abrir', url=self.url)
        self.assertEqual((failed, text), (False, f'Loja — {self.url}/'))
        self.assertGreater(self.until(ws, lambda s: s['title'] == 'Loja')['agent'], 0)  # o dev vê a mesma página
        failed, text, _ = self.agent('digitar', numero=self.ref('campo "Nome"'), texto='José')
        self.assertFalse(failed, text)
        self.assertIn('Clicou José', self.agent('clicar', numero=self.ref('botão "Salvar"'))[1])
        self.assertIn('Perfil Admin', self.agent('digitar', numero=self.ref('lista "Perfil"'), texto='Admin')[1])
        self.assertIn('Existem: Comum | Admin', self.agent('digitar', numero=self.ref('lista "Perfil"'), texto='Rei')[1])
        self.assertIn('Apagar tudo?', self.agent('clicar', numero=self.ref('botão "Apagar"'))[1])
        self.assertIn('Apagar tudo?', self.agent('ver')[1])
        self.assertIn('Desistiu', self.agent('clicar', aviso='cancelar')[1])
        self.agent('clicar', numero=self.ref('botão "Quebrar"'))
        text = self.agent('console')[1]
        self.assertIn('quebrou feio', text)
        self.assertRegex(text, r'500.*/erro500')
        content = self.agent('print')[2]
        self.assertTrue(base64.b64decode(content[1]['data']).startswith(b'\xff\xd8'))
        self.assertIn('não está mais na página', self.agent('clicar', numero=999999)[1])
        self.assertEqual(self.chrome.tabs.keys(), {'portal'})

    def test_agent_stays_in_allowed_sites(self):
        ws = self.page('portal', self.url)
        refused = self.agent('abrir', url=self.outside + '/fora')
        self.assertTrue(refused[0])
        self.assertIn('Recusado', refused[1])
        # chegou lá por um clique: nem o título aparece, e nenhuma outra ferramenta funciona
        text = self.agent('clicar', numero=self.ref('link "Ir para fora"'))[1]
        self.assertIn('não está liberado', text)
        self.assertNotIn('Segredo', text)
        for tool, args in (('ver', {}), ('print', {}), ('console', {}), ('clicar', {'numero': 1}), ('digitar', {'numero': 1, 'texto': 'x'})):
            failed, text, content = self.agent(tool, **args)
            self.assertTrue(failed and 'Recusado' in text and len(content) == 1, (tool, text))
        state = self.until(ws, lambda s: s['title'] == 'Segredo' and not s['open_to_agent'])
        self.do(ws, 'allow', on=True, site=state['site'])
        self.until(ws, lambda s: s['released'])
        self.assertIn('Transferir', self.agent('ver')[1])
        self.do(ws, 'allow', on=False, site=state['site'])
        self.until(ws, lambda s: not s['released'])
        self.assertTrue(self.agent('ver')[0])
        self.assertTrue(self.agent('abrir', url=f'http://127.0.0.1:{self.port}/')[0])  # o próprio painel
        self.assertTrue(self.agent('abrir', url='file:///etc/passwd')[0])
        # a aba de outro terminal é outra
        self.page('frota', self.url + '/outra')
        self.assertNotIn('Outra', self.agent('abrir', url=self.url)[1])
        with patch.object(painel_mcp, 'TERMINAL', 'nada'):
            self.assertIn('não está mais aberto', self.agent('ver')[1])

    def test_print_goes_to_the_terminal(self):
        ws, typed = self.page('portal', self.url), []
        with patch.object(terminal, 'type_text', lambda name, text: typed.append((name, text))):
            self.do(ws, 'print', terminal='portal')
            self.assertEqual(self.until(ws, lambda s: 'printed' in s)['printed'], 'portal')
        name, text = typed[0]
        self.assertEqual((name, text.split(' ', 1)[1]), ('portal', f'(print de {self.url}/) '))
        self.assertTrue(Path(text.split()[0]).read_bytes().startswith(b'\xff\xd8'))
        self.do(ws, 'print')
        self.assertTrue(base64.b64decode(self.until(ws, lambda s: 'print' in s)['print']).startswith(b'\xff\xd8'))


class RulesTest(unittest.TestCase):
    def test_which_addresses_are_ours(self):
        for url, ours in (('http://localhost:4200', True), ('http://127.0.0.9', True), ('http://[::1]:80/', True), ('http://192.0.2.1', False), ('http://0.0.0.0', False),
                          ('http://nao-existe.invalid', False), ('http://', False), ('http://[', False)):
            self.assertEqual(navegador.local_site(url), ours, url)

    def test_typed_address(self):
        self.assertEqual(navegador.clean_url(' localhost:4200/a '), 'http://localhost:4200/a')
        self.assertEqual(navegador.clean_url('192.0.2.1/x'), 'https://192.0.2.1/x')
        self.assertEqual(navegador.site('https://eu:senha@x.com:8443/a?b'), 'https://x.com:8443')

    def test_tools_depend_on_the_terminal(self):
        names = lambda: [t['name'] for t in painel_mcp.handle({'id': 1, 'method': 'tools/list'})['result']['tools']]
        with patch.object(painel_mcp, 'TERMINAL', ''):
            self.assertEqual(names(), ['painel_passo'])
            self.assertIn('error', painel_mcp.handle({'id': 1, 'method': 'tools/call', 'params': {'name': 'navegador_ver'}}))
        with patch.object(painel_mcp, 'TERMINAL', 'portal'):
            self.assertEqual(names(), ['navegador_' + n for n in ('abrir', 'ver', 'clicar', 'digitar', 'print', 'console')])
            self.assertIn('error', painel_mcp.handle({'id': 1, 'method': 'tools/call', 'params': {'name': 'painel_passo'}}))


if __name__ == '__main__':
    unittest.main()
