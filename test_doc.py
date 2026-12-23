"""Documento .md do Claude: doc_hook.py -> painel -> página -> ajuste pelo hook ou aprovação digitada no terminal."""
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

import doc_hook
import painel
import terminal

KEY = 'claude:sessao-1'


class DocTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.start = time.time() - 60
        for name in ('_plans', '_docs_seen', '_docs_approved'):
            getattr(painel, name).clear()
        self.enterContext(patch.object(painel, 'notify_docs'))
        self.enterContext(patch.object(doc_hook, 'CLAUDE_DIR', self.root / '.claude'))
        self.enterContext(patch.dict(os.environ, {'CLAUDE_PID': str(os.getpid()), 'CLAUDE_CODE_ENTRYPOINT': 'cli'}))
        self.typed = []
        self.enterContext(patch.object(terminal, 'send_line', lambda name, text: self.typed.append((name, text))))
        self.enterContext(patch.object(terminal, 'sessions', lambda: []))
        self.enterContext(patch.object(terminal, 'owners', lambda pids, current: {7: 'padaria'} if 7 in pids else {}))
        self.agent = {'session_key': KEY, 'pid': 7, 'task': {}}
        with painel._state_changed:
            painel._state = {'agents': [self.agent], 'updated': 'teste-doc'}
        self.serve()

    def serve(self, port=0):
        self.server = painel.create_server(port or self.free_port())
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        server = self.server
        self.addCleanup(lambda: (server.shutdown(), thread.join(timeout=5)))
        self.port = self.server.socket.getsockname()[1]
        self.enterContext(patch.object(doc_hook, 'URL', f'ws://127.0.0.1:{self.port}/documento'))

    def free_port(self):
        with socket.create_server(('127.0.0.1', 0)) as free:
            return free.getsockname()[1]

    def page(self, origin=True):
        return self.enterContext(connect(f'ws://127.0.0.1:{self.port}/ws', proxy=None, origin=f'http://127.0.0.1:{self.port}' if origin else None))

    def plans(self, page, check):
        """Espera a página receber uma lista que atenda `check`."""
        end = time.monotonic() + 5
        while time.monotonic() < end:
            state = json.loads(page.recv(timeout=5))
            if 'plans' in state and check(state['plans']):
                return state['plans']
        raise AssertionError('a lista esperada não chegou')

    def write(self, name, text='# Texto'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def event(self, *items, last=''):
        """Sessão com um pedido seu e as ferramentas usadas depois dele."""
        at = datetime.fromtimestamp(self.start, timezone.utc).isoformat()
        lines = [{'type': 'user', 'timestamp': at, 'cwd': str(self.root), 'origin': {'kind': 'human'}, 'message': {'content': 'escreve o PR'}}]
        lines += [{'type': 'assistant', 'cwd': str(self.root), 'message': {'content': [{'type': 'tool_use', 'name': name, 'input': args}]}} for name, args in items]
        log = self.root / 'sessao.jsonl'
        log.write_text('\n'.join(map(json.dumps, lines)) + '\nlinha quebrada\n')
        return {'session_id': 'sessao-1', 'cwd': str(self.root), 'transcript_path': str(log), 'last_assistant_message': last}

    def run_hook(self, event):
        """Roda o hook numa thread; o resultado é [código de saída, mensagem para o Claude]."""
        result = []

        def target():
            err = io.StringIO()
            with patch.object(sys, 'stdin', io.StringIO(json.dumps(event))), redirect_stderr(err):
                code = doc_hook.main()
            result.extend((code, err.getvalue()))
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread, result

    def finish(self, hook):
        thread, result = hook
        thread.join(timeout=6)
        self.assertFalse(thread.is_alive(), 'o hook não terminou')
        return result

    def show(self, page, *names):
        """Grava os arquivos, roda o hook e devolve o que a página mostra."""
        hook = self.run_hook(self.event(*(('Write', {'file_path': str(self.write(name))}) for name in names)))
        plans = self.plans(page, lambda plans: {p['name'] for p in plans} >= {Path(n).name for n in names})
        return hook, {p['name']: p for p in plans}

    def decide(self, page, plan, action, **extra):
        page.send(json.dumps({'type': 'plan_decision', 'id': plan['id'], 'action': action, **extra}))

    # O que entra na página

    def found(self, *items, last=''):
        return [Path(d['path']).relative_to(self.root).as_posix() for d in doc_hook.documents(self.event(*items, last=last))]

    def test_every_way_of_writing_a_file(self):
        for name in ('pr.md', 'guia final.md', 'cat.md', 'dito.md', 'nota.txt'):
            self.write(name)
        self.assertEqual(self.found(
            ('Write', {'file_path': str(self.root / 'pr.md')}), ('Edit', {'file_path': str(self.root / 'guia final.md')}),
            ('Bash', {'command': 'cat > cat.md <<E\nveja nao-existe.md\nE'}), ('Write', {'file_path': str(self.root / 'nota.txt')}),
            ('Write', {'file_path': str(self.root / 'pr.md')}), last='Está em `dito.md`.'), ['pr.md', 'guia final.md', 'cat.md', 'dito.md'])

    def test_old_and_empty_files_stay_out(self):
        self.write('vazio.md', ' \n')
        os.utime(self.write('antigo.md'), (self.start - 5, self.start - 5))
        self.assertEqual(self.found(('Bash', {'command': 'cat antigo.md vazio.md'})), [])

    def test_only_deliverables(self):
        subprocess.run(['git', 'init', '-q', str(self.root / 'repo')], check=True)
        (self.root / 'repo/.gitignore').write_text('_local/\n')
        names = ('repo/docs/modulo.md', 'repo/_local/relatorio.md', 'README.md', 'x/.claude/skills/a.md', 'x/prompts/400.md',
                 '.claude/plans/plano.md', '.claude/projects/p/memory/fato.md', '.claude/jobs/1/tmp/pr-533.md', 'solto/pr.md')
        items = [('Write', {'file_path': str(self.write(name))}) for name in names]
        self.assertEqual(self.found(*items), ['repo/_local/relatorio.md', '.claude/jobs/1/tmp/pr-533.md', 'solto/pr.md'])

    def test_quiet_without_document_painel_or_person(self):
        self.assertEqual(self.finish(self.run_hook(self.event())), [0, ''])
        event = self.event(('Write', {'file_path': str(self.write('pr.md'))}))
        with patch.dict(os.environ, {'CLAUDE_CODE_ENTRYPOINT': 'sdk-cli'}):
            self.assertEqual(self.finish(self.run_hook(event)), [0, ''])
        with patch.object(doc_hook, 'URL', 'ws://127.0.0.1:9/documento'):
            self.assertEqual(self.finish(self.run_hook(event)), [0, ''])
        for wrong in ({}, {'session_id': 's', 'transcript_path': '/nao/existe'}, ['lista']):
            self.assertEqual(self.finish(self.run_hook(wrong)), [0, ''])

    # O que você decide

    def test_adjustment_wakes_claude_and_the_new_version_comes_back(self):
        page = self.page()
        hook, docs = self.show(page, 'pr.md')
        self.assertEqual((docs['pr.md']['kind'], docs['pr.md']['session_key'], docs['pr.md']['plan']), ('doc', KEY, '# Texto'))
        self.decide(page, docs['pr.md'], 'reject', comment='  ')  # sem comentário não vale
        self.decide(page, docs['pr.md'], 'reject', comment='Falta o teste')
        code, text = self.finish(hook)
        self.assertEqual(code, 2)
        self.assertIn(f"{self.root / 'pr.md'}:\nFalta o teste", text)
        self.assertIn('não aprovação', text)
        self.assertEqual(self.typed, [])
        self.write('pr.md', '# Texto com teste')
        hook = self.run_hook(self.event(('Write', {'file_path': str(self.root / 'pr.md')})))
        plans = self.plans(page, lambda plans: [p['plan'] for p in plans] == ['# Texto com teste'])
        self.decide(page, plans[0], 'approve')
        self.finish(hook)  # hook esquecido reconectaria no servidor do próximo teste

    def test_approve_and_follow_types_in_the_terminal(self):
        page = self.page()
        hook, docs = self.show(page, 'pr.md')
        self.decide(page, docs['pr.md'], 'approve', follow=True)
        self.assertEqual(self.finish(hook), [0, ''])
        self.assertEqual(self.typed, [('padaria', f"Aprovei no painel: {self.root / 'pr.md'}. Pode seguir com o que dependia disso.")])
        self.plans(page, lambda plans: not plans)

    def test_only_approve_is_silent(self):
        page = self.page()
        hook, docs = self.show(page, 'pr.md')
        self.decide(page, docs['pr.md'], 'approve', follow=False)
        self.assertEqual((self.finish(hook), self.typed), ([0, ''], []))

    def test_answer_goes_after_the_last_document(self):
        page = self.page()
        hook, docs = self.show(page, 'a.md', 'b.md')
        self.decide(page, docs['a.md'], 'approve', follow=True)
        self.plans(page, lambda plans: [p['name'] for p in plans] == ['b.md'])
        self.assertTrue(hook[0].is_alive())
        self.assertEqual(self.typed, [])
        self.decide(page, docs['b.md'], 'approve', follow=True)
        self.assertEqual(self.finish(hook), [0, ''])
        self.assertEqual(len(self.typed), 1)
        self.assertRegex(self.typed[0][1], r'/a\.md, .*/b\.md\. Pode seguir')

    def test_approval_waits_for_the_adjustment(self):
        page = self.page()
        hook, docs = self.show(page, 'a.md', 'b.md')
        self.decide(page, docs['b.md'], 'reject', comment='Encurte')
        self.decide(page, docs['a.md'], 'approve', follow=True)
        code, text = self.finish(hook)
        self.assertEqual((code, 'a.md' in text, self.typed), (2, False, []))
        self.write('b.md', 'curto')
        hook = self.run_hook(self.event(('Edit', {'file_path': str(self.root / 'b.md')}), ('Bash', {'command': 'ls a.md'})))
        plans = self.plans(page, lambda plans: any(p['plan'] == 'curto' for p in plans))
        self.assertEqual([p['name'] for p in plans], ['b.md'], 'o já aprovado não volta')
        self.decide(page, plans[0], 'approve', follow=True)
        self.finish(hook)
        self.assertRegex(self.typed[0][1], r'/a\.md, .*/b\.md\. Pode seguir')

    def test_refused_approval_stays_on_the_page_with_the_reason(self):
        page = self.page()
        hook, docs = self.show(page, 'pr.md')
        for change, reason in (({'pid': 8}, 'não está num terminal'), ({'task': {'waiting': True}}, 'pergunta aberta')):
            painel._state = {'agents': [{**self.agent, **change}]}
            self.decide(page, docs['pr.md'], 'approve', follow=True)
            self.plans(page, lambda plans: plans and reason in plans[0].get('error', ''))
        self.assertTrue(hook[0].is_alive())
        painel._state = {'agents': [self.agent]}
        self.decide(page, docs['pr.md'], 'approve', follow=True)
        self.finish(hook)
        self.assertEqual(len(self.typed), 1)

    def test_only_the_page_can_type_in_the_terminal(self):
        page = self.page(origin=False)
        hook, docs = self.show(page, 'pr.md')
        self.decide(page, docs['pr.md'], 'approve', follow=True)
        time.sleep(.3)
        self.assertEqual((self.typed, hook[0].is_alive()), ([], True))
        self.decide(page, docs['pr.md'], 'approve')
        self.finish(hook)
        with self.assertRaises(InvalidStatus):
            connect(doc_hook.URL, origin='http://outro-site.example', proxy=None)

    def test_file_name_never_becomes_a_shell_command(self):
        text = painel.approval_text(['/tmp/a;rm -rf $(x)`y`|&"\'\n.md'])
        self.assertNotRegex(text, r'[;$()`|&"\'\n]')

    # O que muda enquanto o documento espera

    def test_new_version_replaces_and_the_same_does_not_repeat(self):
        page = self.page()
        first, docs = self.show(page, 'pr.md')
        same = self.run_hook(self.event(('Write', {'file_path': str(self.root / 'pr.md')})))
        self.write('pr.md', 'versão 2')
        second = self.run_hook(self.event(('Write', {'file_path': str(self.root / 'pr.md')})))
        plans = self.plans(page, lambda plans: [p['plan'] for p in plans] == ['versão 2'])
        self.decide(page, plans[0], 'approve')
        for hook in (first, same, second):
            self.assertEqual(self.finish(hook), [0, ''])

    def test_answer_in_the_terminal_withdraws(self):
        page = self.page()
        hook, docs = self.show(page, 'pr.md')
        painel.withdraw_docs([{**self.agent, 'asked_at': docs['pr.md']['at'] - 1}, {**self.agent, 'asked_at': None}])
        self.assertEqual(len(painel.pending_docs(KEY)), 1)
        painel.withdraw_docs([{**self.agent, 'asked_at': docs['pr.md']['at'] + 1}])
        self.assertEqual(self.finish(hook), [0, ''])
        self.plans(page, lambda plans: not plans)

    def test_survives_a_painel_restart(self):
        opened, request = [], painel.doc_request
        self.enterContext(patch.object(painel, 'doc_request', lambda connection: opened.append(connection) or request(connection)))
        page = self.page()
        hook, docs = self.show(page, 'pr.md')
        port = self.port
        with patch.object(doc_hook, 'RETRY', .1):
            page.close()
            self.server.shutdown()
            opened[0].close()
            painel._plans.clear()
            painel._docs_seen.clear()
            self.serve(port)
            page = self.page()
            plans = self.plans(page, lambda plans: plans)
            self.decide(page, plans[0], 'reject', comment='de novo')
            self.assertEqual(self.finish(hook)[0], 2)

    def test_closed_session_leaves_the_page(self):
        page = self.page()
        with connect(doc_hook.URL, proxy=None) as claude:
            claude.send(json.dumps({'session_id': 'sessao-1', 'cwd': '/x', 'docs': [{'path': '/x/a.md', 'text': 'oi'}]}))
            self.plans(page, lambda plans: plans)
        self.plans(page, lambda plans: not plans)
        self.assertEqual(painel._docs_seen, {}, 'não lido: aparece de novo se a sessão voltar')

    def test_hook_runs_isolated_like_in_settings(self):
        event = self.event(('Write', {'file_path': str(self.write('pr.md'))}))
        done = subprocess.run([sys.executable, '-I', str(Path(doc_hook.__file__))], input=json.dumps(event), cwd=self.root, capture_output=True,
                              text=True, timeout=10, env={**os.environ, 'PAINEL_DOCUMENTO_URL': 'ws://127.0.0.1:9/documento'})
        self.assertEqual((done.returncode, done.stderr), (0, ''))


if __name__ == '__main__':
    unittest.main()
