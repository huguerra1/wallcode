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

from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

import painel
import plan_hook

PLAN = '# Plano\n- passo 1'


class PlanFlowTest(unittest.TestCase):
    """Plano do Claude: plan_hook.py -> painel -> página -> decisão de volta para o hook."""

    def setUp(self):
        painel._plans.clear()
        patcher = patch.object(painel, 'notify_plan')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = painel.create_server(0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        port = self.server.socket.getsockname()[1]
        self.page_url, self.plan_url = f'ws://127.0.0.1:{port}/ws', f'ws://127.0.0.1:{port}/plano'
        with painel._state_changed:
            painel._state = {'agents': [], 'updated': 'teste-plano'}

    def stop(self):
        self.server.shutdown()
        self.thread.join(timeout=5)

    def page(self):
        page = self.enterContext(connect(self.page_url, proxy=None))
        self.assertEqual(json.loads(page.recv(timeout=3))['plans'], [])
        return page

    def next_plans(self, page):
        return json.loads(page.recv(timeout=3))['plans']

    def run_hook(self, event, result):
        """Roda o hook numa thread, como o Claude Code faria, e guarda o que ele imprime."""
        def target():
            out = io.StringIO()
            with patch.object(plan_hook, 'URL', self.plan_url), patch.object(sys, 'stdin', io.StringIO(json.dumps(event))), \
                    redirect_stdout(out):
                plan_hook.main()
            result.append(out.getvalue())
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread

    def event(self, transcript=None):
        return {'tool_name': 'ExitPlanMode', 'session_id': 'sessao-1', 'cwd': '/projetos/portal',
                'transcript_path': str(transcript) if transcript else None,
                'tool_input': {'plan': PLAN, 'planFilePath': '/x/plano.md'}}

    def test_approval_on_page_allows_the_plan_and_sets_the_mode(self):
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        plan = self.next_plans(page)[0]
        self.assertEqual((plan['plan'], plan['project'], plan['session_key']), (PLAN, 'portal', 'claude:sessao-1'))
        page.send(json.dumps({'type': 'plan_decision', 'id': plan['id'], 'action': 'approve', 'mode': 'default'}))
        hook.join(timeout=5)
        decision = json.loads(result[0])['hookSpecificOutput']['decision']
        self.assertEqual(decision['behavior'], 'allow')
        self.assertEqual(decision['updatedInput'], self.event()['tool_input'])
        self.assertEqual(decision['updatedPermissions'], [{'type': 'setMode', 'mode': 'default', 'destination': 'session'}])
        self.assertEqual(self.next_plans(page), [])

    def test_request_for_changes_sends_the_comment_to_claude(self):
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        plan = self.next_plans(page)[0]
        page.send(json.dumps({'type': 'plan_decision', 'id': plan['id'], 'action': 'reject', 'comment': 'Faltou o teste.'}))
        hook.join(timeout=5)
        decision = json.loads(result[0])['hookSpecificOutput']['decision']
        self.assertEqual(decision['behavior'], 'deny')
        self.assertIn('Faltou o teste.', decision['message'])

    def test_answer_in_terminal_prints_nothing(self):
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        plan = self.next_plans(page)[0]
        page.send(json.dumps({'type': 'plan_decision', 'id': plan['id'], 'action': 'terminal'}))
        hook.join(timeout=5)
        self.assertEqual(result, [''])

    def test_without_open_page_the_terminal_asks(self):
        result = []
        self.run_hook(self.event(), result).join(timeout=5)
        self.assertEqual(result, [''])
        self.assertEqual(painel._plans, {})

    def test_painel_offline_lets_the_terminal_ask(self):
        self.stop()
        result = []
        self.run_hook(self.event(), result).join(timeout=5)
        self.assertEqual(result, [''])

    def test_page_closed_for_too_long_returns_the_plan_to_the_terminal(self):
        page, result = self.page(), []
        with patch.object(painel, 'PAGE_GRACE', 0):
            hook = self.run_hook(self.event(), result)
            self.next_plans(page)
            page.close()
            hook.join(timeout=5)
        self.assertEqual(result, [''])

    def test_hook_killed_removes_the_plan_from_the_page(self):
        page = self.page()
        with connect(self.plan_url, proxy=None) as claude:
            claude.send(json.dumps({'plan': PLAN, 'cwd': '/projetos/portal', 'session_id': 's'}))
            self.assertEqual(len(self.next_plans(page)), 1)
        self.assertEqual(self.next_plans(page), [])

    def test_invalid_decisions_are_ignored(self):
        page, result = self.page(), []
        hook = self.run_hook(self.event(), result)
        plan = self.next_plans(page)[0]
        for wrong in ({'type': 'plan_decision', 'id': 'outro', 'action': 'approve', 'mode': 'default'},
                      {'type': 'plan_decision', 'id': plan['id'], 'action': 'approve', 'mode': 'bypassPermissions'},
                      {'type': 'plan_decision', 'id': plan['id'], 'action': 'apagar'},
                      {'type': 'outra coisa'}):
            page.send(json.dumps(wrong))
        page.send('isso não é json')
        time.sleep(0.3)
        self.assertTrue(hook.is_alive())
        page.send(json.dumps({'type': 'plan_decision', 'id': plan['id'], 'action': 'terminal'}))
        hook.join(timeout=5)

    def test_previous_mode_comes_from_the_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            transcript = Path(folder) / 'sessao.jsonl'
            transcript.write_text('\n'.join(json.dumps(item) for item in (
                {'type': 'permission-mode', 'permissionMode': 'bypassPermissions'},
                {'type': 'permission-mode', 'permissionMode': 'plan'},
                {'type': 'user', 'permissionMode': 'plan'})) + '\nlinha quebrada\n')
            self.assertEqual(plan_hook.previous_mode(transcript), 'bypassPermissions')
            page, result = self.page(), []
            hook = self.run_hook(self.event(transcript), result)
            plan = self.next_plans(page)[0]
            self.assertEqual(plan['previous_mode'], 'bypassPermissions')
            page.send(json.dumps({'type': 'plan_decision', 'id': plan['id'], 'action': 'approve', 'mode': 'bypassPermissions'}))
            hook.join(timeout=5)
            decision = json.loads(result[0])['hookSpecificOutput']['decision']
            self.assertEqual(decision['updatedPermissions'][0]['mode'], 'bypassPermissions')
        self.assertEqual(plan_hook.previous_mode('/nao/existe.jsonl'), 'default')

    def test_external_site_cannot_open_the_page_connection(self):
        for url in (self.page_url, self.plan_url):
            with self.assertRaises(InvalidStatus):
                connect(url, origin='http://outro-site.example', proxy=None)

    def test_hook_ignores_other_tools_and_empty_input(self):
        for event in ({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}},
                      {'tool_name': 'ExitPlanMode', 'tool_input': {}}, ['lista']):
            out = io.StringIO()
            with patch.object(sys, 'stdin', io.StringIO(json.dumps(event))), redirect_stdout(out):
                plan_hook.main()
            self.assertEqual(out.getvalue(), '')

    def test_hook_runs_isolated_like_in_settings(self):
        """O settings chama o hook com `python -I`: o import do painel não pode depender da pasta atual."""
        script = Path(__file__).with_name('plan_hook.py')
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, '-I', str(script)], input=json.dumps(self.event()), cwd=folder,
                                  capture_output=True, text=True, timeout=10,
                                  env={**os.environ, 'PAINEL_PLANO_URL': 'ws://127.0.0.1:9/plano'})
        self.assertEqual((done.returncode, done.stdout), (0, ''), done.stderr)


if __name__ == '__main__':
    unittest.main()
