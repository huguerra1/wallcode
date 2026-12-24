"""Aba Revisão com um Hunk falso, que atende como o de verdade: página em HTTP, endereço na saída e comentários em JSON."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import painel
import revisao
import terminal

FAKE = '''#!%s
import http.server, json, os, sys
port = int(os.environ['HUNK_MCP_PORT'])
if sys.argv[1] == 'diff':
    open('.git/pedido', 'w').write(json.dumps([sys.argv[1:], os.environ.get('GIT_CONFIG_COUNT'), os.environ['HUNK_REVIEW_FRAME_ORIGINS']]))
    if os.path.exists('.git/quebra'):
        sys.exit(1)
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Security-Policy', open('.git/moldura').read() if os.path.exists('.git/moldura') else "frame-ancestors 'none'")
            self.end_headers()
        def log_message(self, *args): pass
    server = http.server.HTTPServer(('127.0.0.1', port), Page)
    print(f'http://127.0.0.1:{port}/review/abc-1/#capability=segredo_1', flush=True)
    server.serve_forever()
assert sys.argv[1:4] == ['session', 'comment', 'list'] and '--type' in sys.argv, sys.argv
print(open('.git/comentarios').read())
'''


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.root / 'loja'
        self.project.mkdir()
        fake = self.root / 'hunk'
        fake.write_text(FAKE % sys.executable)
        fake.chmod(0o755)
        with socket.create_server(('127.0.0.1', 0)) as free:
            port = free.getsockname()[1]
        for name, value in {'HUNK': fake, 'PORT': port, '_open': {}}.items():
            self.enterContext(patch.object(revisao, name, value))
        self.addCleanup(lambda: [revisao.stop(root) for root in list(revisao._open)])
        self.git('init', '-q', '-b', 'main')
        (self.project / 'a.txt').write_text('um\n')
        self.commit('um')

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.project), '-c', 'user.name=t', '-c', 'user.email=t@t', *args], check=True, capture_output=True)

    def commit(self, text):
        self.git('add', '.')
        self.git('commit', '-qm', text)

    def asked(self):
        return json.loads((self.project / '.git' / 'pedido').read_text())

    def test_open_read_and_close(self):
        with self.assertRaisesRegex(revisao.ReviewError, 'mudança sem commit'):
            revisao.start(str(self.project), 'work', 8787)
        (self.project / 'a.txt').write_text('dois\n')
        (self.project / 'api').mkdir()
        review = revisao.start(str(self.project / 'api'), 'work', 8787)
        self.assertEqual((review['dir'], review['embed']), (str(self.project), False))
        self.assertIn('#capability=segredo_1', review['url'])
        self.assertEqual(revisao.current(), [{'dir': str(self.project), 'mode': 'work'}], 'o endereço com a chave não vai no estado')
        proc = revisao._open[str(self.project)]['proc']
        self.assertEqual(revisao.start(str(self.project), 'work', 8787), review, 'pedir de novo devolve a mesma')
        with self.assertRaisesRegex(revisao.ReviewError, 'Encerre'):
            revisao.start(str(self.project), 'branch', 8787)
        notes = [{'filePath': 'b.txt', 'newRange': [7, 9], 'body': 'segunda\n\nlinha'}, {'filePath': 'a.txt', 'oldRange': [2, 2], 'body': 'por quê?'}, {'filePath': 'a.txt', 'body': ' '}]
        (self.project / '.git' / 'comentarios').write_text(json.dumps({'comments': notes}))
        self.assertEqual(revisao.message(revisao.comments(str(self.project))),
                         'Revisei o diff e deixei estes comentários: (1) a.txt:2 (linha removida): por quê? (2) b.txt:7: segunda linha')
        (self.project / '.git' / 'comentarios').write_text('quebrou')
        with self.assertRaises(revisao.ReviewError):
            revisao.comments(str(self.project))
        revisao.stop(str(self.project))
        self.assertIsNotNone(proc.poll())
        for again in (revisao.stop, revisao.comments):
            with self.assertRaisesRegex(revisao.ReviewError, 'não está mais aberta'):
                again(str(self.project))

    def test_what_is_compared(self):
        def base():
            revisao.start(str(self.project), mode, 8787)
            revisao.stop(str(self.project))
            return self.asked()[0][1]
        mode = 'commit'
        with self.assertRaisesRegex(revisao.ReviewError, 'só tem um commit'):
            base()
        first = revisao.git(str(self.project), 'rev-parse', 'HEAD')
        self.git('checkout', '-qb', 'feat')
        for text in ('dois', 'três'):
            (self.project / 'a.txt').write_text(text)
            self.commit(text)
        self.assertEqual(base(), revisao.git(str(self.project), 'rev-parse', 'HEAD~1'))
        mode = 'branch'
        self.assertEqual(base(), first)
        mode = '--output=/tmp/x'
        with self.assertRaisesRegex(revisao.ReviewError, 'inválido'):
            base()

    def test_page_can_be_framed_when_hunk_allows(self):
        (self.project / 'a.txt').write_text('dois\n')
        (self.project / '.git' / 'moldura').write_text('frame-ancestors http://127.0.0.1:8787')
        self.assertTrue(revisao.start(str(self.project), 'work', 8787)['embed'])
        self.assertEqual(self.asked()[1:], [None, 'http://127.0.0.1:8787,http://localhost:8787'])

    def test_failures_say_why(self):
        with self.assertRaisesRegex(revisao.ReviewError, 'repositório'):
            revisao.start(str(self.root), 'work', 8787)
        (self.project / 'a.txt').write_text('dois\n')
        (self.project / '.git' / 'quebra').touch()
        with self.assertRaisesRegex(revisao.ReviewError, 'não abriu'):
            revisao.start(str(self.project), 'work', 8787)
        self.assertEqual(revisao.current(), [])
        with patch.object(revisao, 'HUNK', self.root / 'nada'), self.assertRaisesRegex(revisao.ReviewError, 'instalado'):
            revisao.start(str(self.project), 'work', 8787)

    def test_windows_folder(self):
        self.assertEqual(revisao.linux_path('C:\\dev\\minha loja'), '/mnt/c/dev/minha loja')
        self.assertEqual(revisao.linux_path('/home/ana/loja'), '/home/ana/loja')
        self.assertEqual(revisao.environment('/mnt/c/dev/loja', 1)['GIT_CONFIG_VALUE_0'], 'true')
        self.assertNotIn('GIT_CONFIG_COUNT', {k: v for k, v in revisao.environment('/home/ana', 1).items() if k not in os.environ})

    def test_page_requests(self):
        (self.project / 'a.txt').write_text('dois\n')
        folder, connection = str(self.project), SimpleNamespace(request=None)
        (self.project / '.git' / 'comentarios').write_text(json.dumps({'comments': [{'filePath': 'a.txt', 'newRange': [1, 1], 'body': 'por quê?'}]}))
        agent = {'session_key': 'claude:1', 'kind': 'Claude', 'dir': folder, 'pid': 7}
        state = {'agents': [agent, {**agent, 'session_key': 'claude:2', 'dir': folder + '-outra'}], 'history': []}

        def ask(kind, **extra):
            return painel.review_action(connection, {'type': kind, 'dir': folder, **extra})
        with patch.object(painel, '_state', state), patch.object(terminal, 'projects', return_value=[]), patch.object(painel, 'trusted', return_value=False) as trusted, \
                patch.object(painel, 'session_terminal', return_value='loja') as where, patch.object(terminal, 'send_line') as send:
            self.assertIn('ícone', ask('review_open')['error'])
            trusted.return_value = True
            self.assertIn('lista', painel.review_action(connection, {'type': 'review_open', 'dir': str(self.root)})['error'])
            self.assertEqual(ask('review_open')['mode'], 'work')
            self.assertEqual(ask('review_comments')['comments'][0]['text'], 'por quê?')
            self.assertIn('projeto', ask('review_send', session_key='claude:2')['error'])
            self.assertIn('projeto', ask('review_send')['error'])
            send.assert_not_called()
            self.assertEqual(ask('review_send', session_key='claude:1')['sent'], 'Claude')
            self.assertEqual((where.call_args.args, send.call_args.args), (('claude:1',), ('loja', 'Revisei o diff e deixei estes comentários: (1) a.txt:1: por quê?')))
            where.side_effect = terminal.TerminalError('pergunta aberta')
            self.assertIn('pergunta', ask('review_send', session_key='claude:1')['error'])
            self.assertNotIn('error', ask('review_close'))


if __name__ == '__main__':
    unittest.main()
