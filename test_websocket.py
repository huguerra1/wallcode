import json
import threading
import unittest
import urllib.request
from unittest.mock import patch

from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect
import painel


class WebSocketTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = painel.create_server(0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.socket.getsockname()[1]
        cls.url = f'ws://127.0.0.1:{cls.port}/ws'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join(timeout=5)

    def test_http_page_and_api_remain_available(self):
        for path, expected in (('/', 'text/html; charset=utf-8'), ('/api/state', 'application/json')):
            with urllib.request.urlopen(f'http://127.0.0.1:{self.port}{path}') as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get_all('Content-Type'), [expected])
                self.assertTrue(response.read())

    def test_initial_state_push_broadcast_and_reconnection(self):
        with connect(self.url, proxy=None) as first, connect(self.url, proxy=None) as second:
            self.assertIn('agents', json.loads(first.recv(timeout=3)))
            self.assertIn('agents', json.loads(second.recv(timeout=3)))
            with painel._state_changed:
                painel._state = {'agents': [], 'updated': 'teste-websocket'}
                painel._state_changed.notify_all()
            self.assertEqual(json.loads(first.recv(timeout=3))['updated'], 'teste-websocket')
            self.assertEqual(json.loads(second.recv(timeout=3))['updated'], 'teste-websocket')
        with connect(self.url, proxy=None) as reconnected:
            self.assertEqual(json.loads(reconnected.recv(timeout=3))['updated'], 'teste-websocket')

    def test_restart_counts_as_a_new_page(self):
        def version():
            with connect(self.url, proxy=None) as page:
                return json.loads(page.recv(timeout=3))['page']
        before = version()
        with patch.object(painel, 'STARTED', painel.STARTED + 5_000_000_000):  # o painel subiu de novo 5 s depois
            self.assertGreater(version(), before)

    def test_external_origin_is_refused(self):
        with self.assertRaises(InvalidStatus):
            connect(self.url, origin='http://outro-site.example', proxy=None)


if __name__ == '__main__':
    unittest.main()
