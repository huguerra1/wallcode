import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from websockets.sync.client import connect

import painel
import painel_mcp
import plan_hook

STEP = 'Passo 2 de 6 · Filtro por código\nOnde: http://localhost:4200\nFaça: Digite SKU-1234\nEsperado: "1 pedido"'


PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 32


class StepFlowTest(unittest.TestCase):
    """Passo de teste guiado: hook do Claude ou MCP do Codex/agy -> painel -> página -> resposta de volta."""

    def setUp(self):
        painel._steps.clear()
        painel._step_log.clear()
        self.prints = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'prints'
        self.enterContext(patch.object(painel, 'PRINTS', self.prints))
        patcher = patch.object(painel, 'notify_step')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = painel.create_server(0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        port = self.server.socket.getsockname()[1]
        self.page_url, self.step_url = f'ws://127.0.0.1:{port}/ws', f'ws://127.0.0.1:{port}/passo'
        with painel._state_changed:
            painel._state = {'agents': [], 'updated': 'teste-passo'}

    def stop(self):
        self.server.shutdown()
        self.thread.join(timeout=5)

    def page(self):
        page = self.enterContext(connect(self.page_url, proxy=None))
        self.assertEqual(json.loads(page.recv(timeout=3))['steps'], [])
        return page

    def next_state(self, page):
        return json.loads(page.recv(timeout=3))

    def event(self, header='Passo 2/6', questions=None):
        question = {'question': STEP, 'header': header, 'multiSelect': False,
                    'options': [{'label': 'OK', 'description': 'deu o esperado'}, {'label': 'Pular', 'description': 'não testado'},
                                {'label': 'Deu errado', 'description': 'conte o que apareceu'}]}
        return {'tool_name': 'AskUserQuestion', 'session_id': 'sessao-1', 'cwd': '/projetos/padaria',
                'tool_input': {'questions': questions if questions is not None else [question]}}

    def run_hook(self, event, result):
        def target():
            out = io.StringIO()
            with patch.object(plan_hook, 'STEP_URL', self.step_url), patch.object(sys, 'stdin', io.StringIO(json.dumps(event))), \
                    redirect_stdout(out):
                plan_hook.main()
            result.append(out.getvalue())
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread

    def run_mcp(self, arguments, result):
        def target():
            with patch.object(painel_mcp, 'URL', self.step_url):
                result.append(painel_mcp.handle({'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call',
                                                 'params': {'name': 'painel_passo', 'arguments': arguments}}))
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread

    def answer(self, page, step, action, comment='', *images):
        page.send(json.dumps({'type': 'step_answer', 'id': step['id'], 'action': action, 'comment': comment,
                              'images': [base64.b64encode(i).decode() for i in images]}))

    def test_ok_on_page_answers_the_claude_question(self):
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        step = self.next_state(page)['steps'][0]
        self.assertEqual((step['agent'], step['step'], step['total'], step['project'], step['text']), ('Claude', 2, 6, 'padaria', STEP))
        self.answer(page, step, 'ok')
        hook.join(timeout=5)
        decision = json.loads(result[0])['hookSpecificOutput']['decision']
        self.assertEqual(decision['behavior'], 'allow')
        self.assertEqual(decision['updatedInput'], {**self.event()['tool_input'], 'answers': {STEP: 'OK'}})
        state = self.next_state(page)
        self.assertEqual(state['steps'], [])
        log = state['step_log']['claude:sessao-1']
        self.assertEqual((log['agent'], log['project'], [(s['step'], s['result']) for s in log['steps']]), ('Claude', 'padaria', [(2, 'ok')]))

    def test_failure_sends_what_appeared_and_needs_a_comment(self):
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        step = self.next_state(page)['steps'][0]
        self.answer(page, step, 'fail', '   ')  # sem dizer o que apareceu: ignorado
        time.sleep(0.3)
        self.assertTrue(hook.is_alive())
        self.answer(page, step, 'fail', '  apareceu 0 pedidos  ')
        hook.join(timeout=5)
        answers = json.loads(result[0])['hookSpecificOutput']['decision']['updatedInput']['answers']
        self.assertEqual(answers, {STEP: 'Deu errado: apareceu 0 pedidos'})
        self.assertEqual(painel._step_log['claude:sessao-1']['steps'][0]['comment'], 'apareceu 0 pedidos')

    def test_prints_become_files_and_the_path_reaches_the_claude(self):
        old = self.prints / ('a' * 16)
        old.mkdir(parents=True)
        os.utime(old, (1, 1))
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        step = self.next_state(page)['steps'][0]
        big = b'\xff\xd8\xff' + b'0' * (painel.PRINT_BYTES - 3)  # no limite: precisa passar pelo max_size
        self.answer(page, step, 'fail', 'veio vazio', PNG, big)
        hook.join(timeout=10)
        first, second = self.prints / step['id'] / '1.png', self.prints / step['id'] / '2.jpg'
        answers = json.loads(result[0])['hookSpecificOutput']['decision']['updatedInput']['answers']
        self.assertEqual(answers, {STEP: f'Deu errado: veio vazio\n\nPrints (abra antes de responder):\n{first}\n{second}'})
        self.assertEqual((first.read_bytes(), second.stat().st_size), (PNG, painel.PRINT_BYTES))
        self.assertEqual([p.stat().st_mode & 0o777 for p in (self.prints, first.parent, first)], [0o700, 0o700, 0o600])
        self.assertFalse(old.exists(), 'print velho sai quando chega um novo')
        logged = painel._step_log['claude:sessao-1']['steps'][0]
        self.assertEqual((logged['comment'], logged['prints']), ('veio vazio', 2))

    def test_print_without_text_is_enough_also_for_the_mcp(self):
        page, result = self.page(), []
        mcp = self.run_mcp({'passo': 1, 'total': 1, 'titulo': 't', 'faca': 'f', 'esperado': 'e', 'retorno': 'Era a tela errada.'}, result)
        step = self.next_state(page)['steps'][0]
        self.assertTrue(step['text'].endswith('\nRetorno: Era a tela errada.'))
        self.answer(page, step, 'fail', '', PNG)
        mcp.join(timeout=5)
        self.assertEqual(result[0]['result']['content'][0]['text'],
                         f"Deu errado: veja o print\n\nPrints (abra antes de responder):\n{self.prints / step['id'] / '1.png'}")

    def test_bad_print_keeps_the_step_on_the_page_with_the_reason(self):
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        step = self.next_state(page)['steps'][0]
        for images in ([b'<svg onload=alert(1)>'], [PNG + b'0' * painel.PRINT_BYTES], [PNG] * (painel.PRINTS_MAX + 1)):
            self.answer(page, step, 'fail', 'x', *images)
            self.assertIn('não foi aceito', self.next_state(page)['steps'][0]['error'])
        for wrong in ('x', ['não é base64'], [5]):
            self.assertIsNone(painel.read_prints(wrong))
        self.assertTrue(hook.is_alive())
        self.assertFalse(self.prints.exists())
        self.answer(page, step, 'fail', 'sem print mesmo')
        hook.join(timeout=5)
        self.assertIn('Deu errado: sem print mesmo', result[0])

    def test_skip_and_terminal(self):
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        self.answer(page, self.next_state(page)['steps'][0], 'skip')
        hook.join(timeout=5)
        self.assertEqual(json.loads(result[0])['hookSpecificOutput']['decision']['updatedInput']['answers'], {STEP: 'Pular'})
        result.clear()
        hook = self.run_hook(self.event(), result)
        state = self.next_state(page)
        while not state['steps']:
            state = self.next_state(page)
        self.answer(page, state['steps'][0], 'terminal')
        hook.join(timeout=5)
        self.assertEqual(result, [''], '"Responder no terminal" deixa a pergunta no terminal')

    def test_repeated_step_replaces_the_old_result(self):
        page = self.page()
        for action, comment in (('fail', 'erro 500'), ('ok', '')):
            result = []
            hook = self.run_hook(self.event(), result)
            state = self.next_state(page)
            while not state['steps']:
                state = self.next_state(page)
            self.answer(page, state['steps'][0], action, comment)
            hook.join(timeout=5)
        self.assertEqual([(s['step'], s['result']) for s in painel._step_log['claude:sessao-1']['steps']], [(2, 'ok')])

    def test_without_open_page_or_offline_the_terminal_asks(self):
        result = []
        self.run_hook(self.event(), result).join(timeout=5)
        self.assertEqual(result, [''])
        self.assertEqual(painel._steps, {})
        self.stop()
        result = []
        self.run_hook(self.event(), result).join(timeout=5)
        self.assertEqual(result, [''])

    def test_other_questions_stay_in_the_terminal(self):
        other = {'question': 'Qual framework?', 'header': 'Framework', 'options': [{'label': 'A', 'description': 'a'}]}
        own_options = {**self.event()['tool_input']['questions'][0], 'options': [{'label': 'Virou etiqueta'}, {'label': 'Sumiu'}]}
        for event in (self.event(questions=[own_options]), self.event(questions=[{**own_options, 'options': None}]),
                      self.event(header='Framework'), self.event(header='Passo 2/6 extra'),
                      self.event(questions=[other, other]), self.event(questions=[]),
                      {**self.event(), 'tool_input': {'questions': 'x'}}):
            out = io.StringIO()
            with patch.object(plan_hook, 'STEP_URL', self.step_url), patch.object(sys, 'stdin', io.StringIO(json.dumps(event))), \
                    redirect_stdout(out):
                plan_hook.main()
            self.assertEqual(out.getvalue(), '')
        self.assertEqual(painel._steps, {})

    def test_invalid_steps_and_answers_are_ignored(self):
        for wrong in ({'agent': 'Claude', 'step': 3, 'total': 2, 'text': 'x'}, {'agent': 'Outro', 'step': 1, 'total': 2, 'text': 'x'},
                      {'agent': 'Codex', 'step': True, 'total': 2, 'text': 'x'}, {'agent': 'Codex', 'step': 1, 'total': 2, 'text': ' '}, ['x']):
            self.assertIsNone(painel.step_entry(wrong))
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        step = self.next_state(page)['steps'][0]
        for wrong in ({'type': 'step_answer', 'id': 'outro', 'action': 'ok'}, {'type': 'step_answer', 'id': step['id'], 'action': 'apagar'},
                      {'type': 'step_answer', 'id': step['id'], 'action': 'ok', 'comment': 5}):
            page.send(json.dumps(wrong))
        time.sleep(0.3)
        self.assertTrue(hook.is_alive())
        self.answer(page, step, 'terminal')
        hook.join(timeout=5)

    def test_hook_killed_removes_the_step_from_the_page(self):
        page = self.page()
        with connect(self.step_url, proxy=None) as claude:
            claude.send(json.dumps({'agent': 'Claude', 'session_id': 's', 'cwd': '/x', 'step': 1, 'total': 2, 'text': STEP}))
            self.assertEqual(len(self.next_state(page)['steps']), 1)
        self.assertEqual(self.next_state(page)['steps'], [])

    def test_mcp_tool_waits_for_the_click_and_returns_the_answer(self):
        page, result = self.page(), []
        args = {'passo': 1, 'total': 3, 'titulo': 'Abrir a tela', 'onde': 'http://localhost:4200', 'faca': 'Abra a tela',
                'dado': '', 'esperado': 'A lista aparece'}
        with patch.object(painel_mcp, 'AGENT', 'Gemini'):
            mcp = self.run_mcp(args, result)
            step = self.next_state(page)['steps'][0]
            self.assertEqual((step['agent'], step['step'], step['total']), ('Gemini', 1, 3))
            self.assertEqual(step['text'], 'Passo 1 de 3 · Abrir a tela\nOnde: http://localhost:4200\nFaça: Abra a tela\nEsperado: A lista aparece')
            self.answer(page, step, 'fail', 'lista vazia')
            mcp.join(timeout=5)
        self.assertEqual(result[0], {'jsonrpc': '2.0', 'id': 7, 'result': {
            'content': [{'type': 'text', 'text': 'Deu errado: lista vazia'}], 'isError': False}})

    def test_mcp_tool_without_page_or_offline_says_the_painel_is_closed(self):
        result = []
        self.run_mcp({'passo': 1, 'total': 1, 'titulo': 't', 'faca': 'f', 'esperado': 'e'}, result).join(timeout=5)
        self.assertEqual(result[0]['result']['content'][0]['text'], painel_mcp.CLOSED)
        self.stop()
        result = []
        self.run_mcp({'passo': 1, 'total': 1, 'titulo': 't', 'faca': 'f', 'esperado': 'e'}, result).join(timeout=5)
        self.assertEqual(result[0]['result']['content'][0]['text'], painel_mcp.CLOSED)

    def test_mcp_tool_asks_to_call_again_when_nobody_answers_in_time(self):
        page, result = self.page(), []
        with patch.object(painel_mcp, 'WAIT', 0.5):
            self.run_mcp({'passo': 1, 'total': 1, 'titulo': 't', 'faca': 'f', 'esperado': 'e'}, result).join(timeout=5)
        self.assertEqual(result[0]['result']['content'][0]['text'], painel_mcp.WAITING)
        state = self.next_state(page)
        while state['steps']:
            state = self.next_state(page)
        self.assertEqual(state['steps'], [], 'quem perguntou desistiu: o passo sai da página')


class McpServerTest(unittest.TestCase):
    def test_initialize_list_and_unknown_calls(self):
        init = painel_mcp.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-03-26'}})
        self.assertEqual(init['result']['protocolVersion'], '2025-03-26')
        self.assertEqual(init['result']['capabilities'], {'tools': {}})
        tools = painel_mcp.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})['result']['tools']
        self.assertEqual([t['name'] for t in tools], ['painel_passo'])
        self.assertIsNone(painel_mcp.handle({'jsonrpc': '2.0', 'method': 'notifications/initialized'}))
        self.assertEqual(painel_mcp.handle({'jsonrpc': '2.0', 'id': 3, 'method': 'resources/list'})['error']['code'], -32601)
        self.assertEqual(painel_mcp.handle({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'outra'}})['error']['code'], -32602)
        bad = painel_mcp.handle({'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {'name': 'painel_passo', 'arguments': {'passo': '1'}}})
        self.assertIn('inválidos', bad['result']['content'][0]['text'])

    def test_stdio_server_runs_isolated_like_in_the_cli_config(self):
        """As CLIs chamam com `python -I`: o servidor não pode depender da pasta atual."""
        script = Path(__file__).with_name('painel_mcp.py')
        lines = '\n'.join(json.dumps(m) for m in (
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}}, {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            'não é json', {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                           'params': {'name': 'painel_passo', 'arguments': {'passo': 1, 'total': 1, 'titulo': 't', 'faca': 'f', 'esperado': 'e'}}})) + '\n'
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, '-I', str(script)], input=lines, cwd=folder, capture_output=True, text=True,
                                  timeout=10, env={**os.environ, 'PAINEL_PASSO_URL': 'ws://127.0.0.1:9/passo'})
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([r['id'] for r in replies], [1, 2], done.stderr)
        self.assertEqual(replies[1]['result']['content'][0]['text'], painel_mcp.CLOSED)


if __name__ == '__main__':
    unittest.main()
