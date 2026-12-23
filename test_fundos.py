"""Papel de parede: galeria em pasta temporária, com o servidor de verdade."""
import base64
import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect
import fundos
import painel
import terminal

# GIF de 1x1 com dois quadros (vermelho e verde), 0,2 s cada, em repetição
GIF = (b'GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\x00\x00\x00\xff\x00!\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00'
       + b''.join(b'!\xf9\x04\x04\x14\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02' + code + b'\x01\x00' for code in (b'D', b'L')) + b';')
JPG = b'\xff\xd8\xff\xe0mini'
# vídeos de meio segundo, vermelho e depois azul
WEBM = base64.b64decode(
    'GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAKfEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHYTbuMU6uEElTDZ1OsggEeTbuMU6uEHFO7'
    'a1OsggJ37AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAV'
    'SalmsirXsYMPQkBNgI1MYXZmNjAuMTYuMTAwV0GNTGF2ZjYwLjE2LjEwMESJiEB/QAAAAAAAFlSua8GuAQAAAAAAADjXgQFzxYhOYISAY2/pIZyBACK1nIN1bmSIgQCGhVZfVlA4g4EB'
    'I+ODhAX14QDgibCBQLqBJJqBAhJUw2f8c3OgY8CAZ8iaRaOHRU5DT0RFUkSHjUxhdmY2MC4xNi4xMDBzc9ZjwItjxYhOYISAY2/pIWfIoUWjh0VOQ09ERVJEh5RMYXZjNjAuMzEuMTAy'
    'IGxpYnZweGfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDAuNTAwMDAwMDAwAB9DtnVA0ueBAKPCgQAAgJADAJ0BKkAAJAAARwiFhYiFhIgCAgJ1qgP4A/oCBzt54s8zHl4A/v1u8//jmTcw'
    'xP+Obf/xYTwOKMj/8VEAo5aBAGQA0QEAARAQABgAGFgv9AAIjAAAo5aBAMgA0QEAARAQABgAGFgv9AAIjAAAo8GBASyAUAMAnQEqQAAkAABHCIWFiIWEiAICAnWqA/gCBwjVZ5mPN9IA'
    '/v9NEv/8WFfxYV/FhX/xYV/8/M7txfzmAKOWgQGQANEBAAEQEAAYABhYL/QACIwAABxTu2uju4+zgQC3iveBAfGCAZ/wgQO7kLOCASy3iveBAfGCAZ/wgXc=')
MP4 = base64.b64decode(
    'AAAAIGZ0eXBpc29tAAACAGlzb21pc28yYXZjMW1wNDEAAAAIZnJlZQAAAyFtZGF0AAACsAYF//+s3EXpvebZSLeWLNgg2SPu73gyNjQgLSBjb3JlIDE2NCByMzEwOCAzMWUxOWY5IC0g'
    'SC4yNjQvTVBFRy00IEFWQyBjb2RlYyAtIENvcHlsZWZ0IDIwMDMtMjAyMyAtIGh0dHA6Ly93d3cudmlkZW9sYW4ub3JnL3gyNjQuaHRtbCAtIG9wdGlvbnM6IGNhYmFjPTEgcmVmPTE2'
    'IGRlYmxvY2s9MTowOjAgYW5hbHlzZT0weDM6MHgxMzMgbWU9dW1oIHN1Ym1lPTEwIHBzeT0xIHBzeV9yZD0xLjAwOjAuMDAgbWl4ZWRfcmVmPTEgbWVfcmFuZ2U9MjQgY2hyb21hX21l'
    'PTEgdHJlbGxpcz0yIDh4OGRjdD0xIGNxbT0wIGRlYWR6b25lPTIxLDExIGZhc3RfcHNraXA9MSBjaHJvbWFfcXBfb2Zmc2V0PS0yIHRocmVhZHM9MSBsb29rYWhlYWRfdGhyZWFkcz0x'
    'IHNsaWNlZF90aHJlYWRzPTAgbnI9MCBkZWNpbWF0ZT0xIGludGVybGFjZWQ9MCBibHVyYXlfY29tcGF0PTAgY29uc3RyYWluZWRfaW50cmE9MCBiZnJhbWVzPTggYl9weXJhbWlkPTIg'
    'Yl9hZGFwdD0yIGJfYmlhcz0wIGRpcmVjdD0zIHdlaWdodGI9MSBvcGVuX2dvcD0wIHdlaWdodHA9MiBrZXlpbnQ9MjUwIGtleWludF9taW49MTAgc2NlbmVjdXQ9NDAgaW50cmFfcmVm'
    'cmVzaD0wIHJjX2xvb2thaGVhZD02MCByYz1jcmYgbWJ0cmVlPTEgY3JmPTQwLjAgcWNvbXA9MC42MCBxcG1pbj0wIHFwbWF4PTY5IHFwc3RlcD00IGlwX3JhdGlvPTEuNDAgYXE9MTox'
    'LjAwAIAAAAAdZYiBAAf//bSCqvgT7pah2knqNoadmGFhpOtONEsAAAATQZoIjGNB8BLgUAH8D4B7ob8F9AAAAA5BnhBHEN/y3o9oAABZwQAAAAkBnhguiG//WUAAAAAKAZ4YbUhv/+kV'
    '/wAAA3ltb292AAAAbG12aGQAAAAAAAAAAAAAAAAAAAPoAAAB9AABAAABAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAACAAACo3RyYWsAAABcdGtoZAAAAAMAAAAAAAAAAAAAAAEAAAAAAAAB9AAAAAAAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAA'
    'QAAAACQAAAAAACRlZHRzAAAAHGVsc3QAAAAAAAAAAQAAAfQAAAgAAAEAAAAAAhttZGlhAAAAIG1kaGQAAAAAAAAAAAAAAAAAACgAAAAUAFXEAAAAAAAtaGRscgAAAAAAAAAAdmlkZQAA'
    'AAAAAAAAAAAAAFZpZGVvSGFuZGxlcgAAAAHGbWluZgAAABR2bWhkAAAAAQAAAAAAAAAAAAAAJGRpbmYAAAAcZHJlZgAAAAAAAAABAAAADHVybCAAAAABAAABhnN0YmwAAADCc3RzZAAA'
    'AAAAAAABAAAAsmF2YzEAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAQAAkAEgAAABIAAAAAAAAAAEVTGF2YzYwLjMxLjEwMiBsaWJ4MjY0AAAAAAAAAAAAAAAY//8AAAA4YXZjQwFkAAr/'
    '4QAaZ2QACqxyBER/nwEQAAADABAAAAMBQPEiWEYBAAdo6EODksiw/fj4AAAAABBwYXNwAAAAAQAAAAEAAAAUYnRydAAAAAAAADGQAAAxkAAAABhzdHRzAAAAAAAAAAEAAAAFAAAEAAAA'
    'ABRzdHNzAAAAAAAAAAEAAAABAAAAOGN0dHMAAAAAAAAABQAAAAEAAAgAAAAAAQAAFAAAAAABAAAIAAAAAAEAAAAAAAAAAQAABAAAAAAcc3RzYwAAAAAAAAABAAAAAQAAAAUAAAABAAAA'
    'KHN0c3oAAAAAAAAAAAAAAAUAAALVAAAAFwAAABIAAAANAAAADgAAABRzdGNvAAAAAAAAAAEAAAAwAAAAYnVkdGEAAABabWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAbWRpcmFwcGwAAAAA'
    'AAAAAAAAAAAtaWxzdAAAACWpdG9vAAAAHWRhdGEAAAABAAAAAExhdmY2MC4xNi4xMDA=')
FILES = {'png': b'\x89PNG\r\n\x1a\nx', 'jpg': JPG, 'webp': b'RIFF0000WEBPx', 'gif': GIF, 'mp4': MP4, 'webm': WEBM}


class WallpaperTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'a' / 'fundos'
        self.enterContext(patch.object(fundos, 'FOLDER', self.folder))
        self.enterContext(patch.object(painel, '_wallpapers', []))
        with socket.create_server(('127.0.0.1', 0)) as free:
            self.port = free.getsockname()[1]
        self.origin = f'http://127.0.0.1:{self.port}'
        server = painel.create_server(self.port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), thread.join(timeout=5)))

    def ask(self, request, blob=None):
        with connect(f'ws://127.0.0.1:{self.port}/fundo', origin=self.origin, proxy=None) as ws:
            ws.send(json.dumps(request))
            if blob is not None:
                ws.send(blob)
            return json.loads(ws.recv(timeout=10))

    def send(self, blob, mini=JPG):
        return self.ask({'op': 'save', 'mini': base64.b64encode(mini).decode()}, blob)

    def get(self, path):
        with urllib.request.urlopen(self.origin + path) as answer:
            return answer.read(), answer.headers

    def test_save_list_open_and_delete_each_type(self):
        for kind, blob in FILES.items():
            ident = self.send(blob)['id']
            body, headers = self.get(f'/fundos/{ident}')
            self.assertEqual((body, headers.get_all('Content-Type'), headers['X-Content-Type-Options']), (blob, [fundos.TYPES[kind]], 'nosniff'))
            self.assertEqual(self.get(f'/fundos/{ident}.mini')[0], JPG)
            self.assertEqual((self.folder / f'{ident}.{kind}').stat().st_mode & 0o777, 0o600)
            self.assertEqual(painel._wallpapers[0], {'id': ident, 'video': kind in ('mp4', 'webm')})
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(len(painel._wallpapers), 6)
        for item in fundos.gallery():
            self.assertEqual(self.ask({'op': 'delete', 'id': item['id']}), {'id': item['id']})
        self.assertEqual((list(self.folder.iterdir()), painel._wallpapers), ([], []))
        self.assertIn('não existe mais', self.ask({'op': 'delete', 'id': ident})['error'])

    def test_state_carries_the_gallery(self):
        with connect(f'ws://127.0.0.1:{self.port}/ws', origin=self.origin, proxy=None) as page:
            self.assertEqual(json.loads(page.recv(timeout=5))['wallpapers'], [])
            ident = self.send(GIF)['id']
            self.assertEqual(json.loads(page.recv(timeout=5))['wallpapers'], [{'id': ident, 'video': False}])

    def test_refuses_what_is_not_a_wallpaper(self):
        for blob in (b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>', b'texto que virou .gif', b'', b'\x00\x00\x00\x18ftypavif'):
            self.assertIn('não serve', self.send(blob)['error'], blob)
        self.assertIn('miniatura', self.send(GIF, b'<svg>')['error'])
        with patch.object(fundos, 'FILE_MAX', 10):
            self.assertIn('passa de', self.send(GIF)['error'])
        with patch.object(fundos, 'COUNT_MAX', 1):
            self.assertIn('id', self.send(GIF))
            self.assertIn('já tem 1', self.send(GIF)['error'])
        for ident in ('../../painel', None, 3, 'A' * 16, '0' * 16):
            self.assertIn('não existe mais', self.ask({'op': 'delete', 'id': ident})['error'])
        self.assertEqual(len(fundos.gallery()), 1)

    def test_serves_only_the_gallery(self):
        self.send(GIF)
        for path in ('/fundos/../painel.py', '/fundos/', '/fundos/' + '0' * 16, '/fundos/%2e%2e/painel.py', '/fundos/0.gif'):
            with self.assertRaises(urllib.error.HTTPError, msg=path) as refused:
                self.get(path)
            self.assertEqual(refused.exception.code, 404)
            refused.exception.close()

    def test_who_can_send(self):
        for origin in (None, 'http://localhost:1'):
            with self.assertRaises(InvalidStatus):
                connect(f'ws://127.0.0.1:{self.port}/fundo', origin=origin, proxy=None)
        with patch.object(terminal, 'peer_uid', return_value=os.getuid() + 1), self.assertRaises(InvalidStatus):
            connect(f'ws://127.0.0.1:{self.port}/fundo', origin=self.origin, proxy=None)


if __name__ == '__main__':
    unittest.main()
