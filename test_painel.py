import json
import os
import shlex
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import painel
import terminal
import wsl


class AgentDetectionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = time.time()
        self.project = self.root / 'projeto com espaços'
        self.project.mkdir()
        for name, folder in (
            ('CODEX_SESSIONS', 'codex'), ('CLAUDE_DIR', 'claude'),
            ('AGY_DIR', 'agy'), ('PROC_DIR', 'proc'), ('KIRO_DIR', 'kiro'),
        ):
            path = self.root / folder
            path.mkdir()
            patcher = patch.object(painel, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.enterContext(patch.object(painel.wsl, 'home', return_value=None))  # nem as sessões de verdade do Windows
        self.ps = []
        patcher = patch.object(painel, 'sh', side_effect=lambda *args, **kwargs: '\n'.join(self.ps))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(painel, 'git_changes', return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        painel._last_status.clear()
        painel._last_agents.clear()
        painel._cache.clear()
        painel._claude_sessions.clear()
        painel._kiro_sessions.clear()
        painel._kiro_usage_cache.clear()

    def process(self, pid, argv, comm=None, parent=1, cwd=None, age=60, logs=()):
        cwd = Path(cwd or self.project)
        cwd.mkdir(exist_ok=True)
        proc = painel.PROC_DIR / str(pid)
        proc.mkdir()
        (proc / 'cmdline').write_bytes('\0'.join(argv).encode() + b'\0')
        (proc / 'cwd').symlink_to(cwd, target_is_directory=True)
        (proc / 'fd').mkdir()
        for i, path in enumerate(logs):
            (proc / 'fd' / str(i)).symlink_to(path)
        self.ps.append(f"{pid} {parent} {age} {comm or Path(argv[0]).name} {shlex.join(argv)}")
        return pid

    def test_agent_opened_with_the_panel_browser_is_still_recognized(self):
        talk = '11111111-2222-4333-8444-555555555555'
        for pid, agent in ((10, 'claude'), (11, 'codex')):
            self.process(pid, shlex.split(terminal.agent_command(agent, True, talk, 'portal')))
        self.assertEqual([(p['kind'], p['session_id'], p['server']) for p in painel.processes()], [('claude', talk, False), ('codex', talk, False)])

    def test_font_names_are_unique_and_safe(self):
        with patch.object(wsl, 'ON', False), patch.object(painel, 'sh', return_value='Noto Sans,Noto Sans Black\nNoto Sans\nfira Code\nSource Code Pro\\-X\nRuim";}\n\n'):
            self.assertEqual(painel.font_names(), ['fira Code', 'Noto Sans', 'Source Code Pro-X'])
        with patch.object(wsl, 'ON', False), patch.object(painel, 'sh', return_value=''):  # sem fontconfig: só o padrão do sistema
            self.assertEqual(painel.font_names(), [])

    def codex_log(self, name, origin='codex-tui', events=(), age=30, project=None, day=None):
        folder = painel.CODEX_SESSIONS / (day or datetime.now().strftime('%Y/%m/%d'))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'{name}.jsonl'
        meta = {'id': name, 'cwd': str(project or self.project), 'originator': origin,
                'timestamp': datetime.fromtimestamp(self.now - age, timezone.utc).isoformat()}
        items = [{'type': 'session_meta', 'payload': meta}]
        items += [{'type': 'response_item', 'payload': {
            'role': 'user', 'content': [{'text': f'tarefa {name}'}]}}]
        items += list(events)
        path.write_text('\n'.join(json.dumps(item) for item in items) + '\n')
        os.utime(path, (self.now, self.now))
        return path

    def claude_log(self, name, events=()):
        project = painel.CLAUDE_DIR / 'projects' / 'projeto'
        project.mkdir(parents=True, exist_ok=True)
        path = project / f'{name}.jsonl'
        items = [{'type': 'user', 'message': {'content': f'tarefa {name}'}}] + list(events)
        path.write_text('\n'.join(json.dumps(item) for item in items) + '\n')
        os.utime(path, (self.now, self.now))
        return path

    def registry(self, pid, session_id, status):
        folder = painel.CLAUDE_DIR / 'sessions'
        folder.mkdir(exist_ok=True)
        (folder / f'{pid}.json').write_text(json.dumps({
            'pid': pid, 'sessionId': session_id, 'cwd': str(self.project), 'status': status,
        }))

    def test_interactive_codex_is_detected(self):
        self.process(100, ['/usr/bin/codex'])
        procs = painel.processes()
        self.assertEqual([(p['kind'], p['dir']) for p in procs], [('codex', str(self.project))])

    def test_exec_codex_remains_detected(self):
        self.process(100, ['/usr/bin/codex', 'exec', '-C', str(self.project), 'tarefa'])
        self.assertEqual(painel.processes()[0]['kind'], 'codex')

    def test_two_native_agents_in_same_folder_are_preserved(self):
        self.process(100, ['/usr/bin/codex'])
        self.process(101, ['/usr/bin/codex'])
        self.assertEqual([p['pid'] for p in painel.processes()], [100, 101])

    def test_node_launcher_is_not_a_second_agent(self):
        self.process(100, ['/usr/bin/node', '/usr/bin/codex'], comm='MainThread')
        self.process(101, ['/usr/bin/codex'], parent=100)
        self.assertEqual([p['pid'] for p in painel.processes()], [101])

    def test_claude_parent_and_codex_child_are_both_preserved(self):
        self.process(100, ['/usr/bin/claude'])
        self.process(101, ['/usr/bin/codex', 'exec', 'tarefa'], parent=100)
        self.assertEqual([p['kind'] for p in painel.processes()], ['claude', 'codex'])

    def test_shell_mentioning_codex_is_not_an_agent(self):
        self.process(100, ['/bin/bash', '-c', 'echo codex exec'], comm='bash')
        self.assertEqual(painel.processes(), [])

    def test_quota_probe_is_not_an_agent(self):
        self.process(100, ['/usr/bin/agy', '-p', '/quota'])
        self.process(101, ['/usr/bin/agy', '--prompt=/quota'])
        self.assertEqual(painel.processes(), [])

    def test_prompt_mentioning_quota_is_still_a_task(self):
        self.process(100, ['/usr/bin/agy', '-p', 'explique /quota'])
        self.assertEqual(len(painel.processes()), 1)

    def test_native_gemini_and_claude_node_clients_are_detected(self):
        self.process(100, ['/usr/bin/node', '/pkg/@google/gemini-cli/dist/index.js'], comm='node')
        self.process(101, ['/usr/bin/node', '/pkg/@anthropic-ai/claude-code/cli.js'], comm='node')
        self.assertEqual([p['kind'] for p in painel.processes()], ['gemini', 'claude'])

    def test_cd_option_supports_spaces(self):
        target = self.root / 'outra pasta'
        self.process(100, ['/usr/bin/codex', '--cd=' + str(target)])
        self.assertEqual(painel.processes()[0]['dir'], str(target))

    def test_app_server_daemon_and_mcp_are_excluded(self):
        self.process(100, ['/usr/bin/codex', 'app-server', 'daemon'])
        self.process(101, ['/usr/bin/codex', 'mcp-server'])
        self.process(102, ['/usr/bin/codex', 'app-server'])
        self.assertEqual([p['pid'] for p in painel.processes()], [102])

    def test_all_codex_session_origins_are_accepted(self):
        for origin in ('codex_exec', 'codex-tui', 'codex_vscode'):
            with self.subTest(origin=origin):
                path = self.codex_log(origin, origin=origin)
                self.assertEqual(painel.codex_session(path)['id'], origin)

    def test_commentary_is_not_a_completed_task(self):
        path = self.codex_log('ativa', events=[{'type': 'response_item', 'payload': {
            'role': 'assistant', 'phase': 'commentary', 'content': [{'text': 'vou verificar'}]}}])
        info = painel.codex_session(path)
        self.assertTrue(info['active'])
        self.assertEqual(info['final'], '')

    def test_new_turn_clears_previous_final_message(self):
        path = self.codex_log('retomada', events=[
            {'type': 'event_msg', 'payload': {'type': 'task_complete', 'last_agent_message': 'pronto'}},
            {'type': 'response_item', 'payload': {'role': 'user', 'content': [{'text': 'outra tarefa'}]}},
        ])
        info = painel.codex_session(path)
        self.assertTrue(info['active'])
        self.assertEqual(info['final'], '')

    def test_idle_interactive_session_stays_in_running_list(self):
        path = self.codex_log('ociosa', events=[{
            'type': 'event_msg', 'payload': {'type': 'task_complete', 'last_agent_message': 'pronto'}}])
        self.process(100, ['/usr/bin/codex'], logs=[path])
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual([(a['pid'], a['status']) for a in agents], [(100, 'parado')])

    def test_server_open_log_matches_even_with_different_working_directory(self):
        path = self.codex_log('editor')
        self.process(100, ['/usr/bin/codex', 'app-server'], cwd=self.root, logs=[path])
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual([(a['pid'], a['dir']) for a in agents], [(100, str(self.project))])

    def test_shared_server_gives_the_session_to_its_terminal(self):
        recent, closed = self.codex_log('recente'), self.codex_log('fechada')
        os.utime(closed, (self.now - 5, self.now - 5))
        self.process(100, ['/usr/bin/codex', 'app-server', '--listen', 'unix://'], cwd=self.root, logs=[recent, closed])
        self.process(101, ['/usr/bin/codex'])
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual({a['key']: (a['pid'], a['detached']) for a in agents},
                         {'codex:recente': (101, False), 'codex:fechada': (100, True)})

    def test_terminal_gets_the_session_that_started_in_it(self):
        new, old = self.codex_log('nova', age=30), self.codex_log('velha', age=600)
        os.utime(new, (self.now - 20, self.now - 20))  # a velha gravou por último, ao fechar
        self.process(100, ['/usr/bin/codex', 'app-server', '--listen', 'unix://'], logs=[new, old])
        self.process(101, ['/usr/bin/codex'], age=60)
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual({a['key']: a['pid'] for a in agents}, {'codex:nova': 101, 'codex:velha': 100})

    def test_editor_server_keeps_its_own_session(self):
        path = self.codex_log('editor')
        self.process(100, ['/usr/bin/codex', 'app-server'], logs=[path])
        self.process(101, ['/usr/bin/codex'])
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual({a['key']: a['pid'] for a in agents}, {'codex:editor': 100, 'codex:pid101': 101})

    def test_one_server_can_have_multiple_sessions(self):
        paths = [self.codex_log(name) for name in ('primeira', 'segunda')]
        self.process(100, ['/usr/bin/codex', 'app-server'], logs=paths)
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual({a['key'] for a in agents}, {'codex:primeira', 'codex:segunda'})
        self.assertEqual([a['pid'] for a in agents], [100, 100])

    def test_old_resumed_session_is_found_through_open_file(self):
        path = self.codex_log('antiga', day='2020/01/01', age=100000)
        os.utime(path, (self.now - 100000, self.now - 100000))
        self.process(100, ['/usr/bin/codex', 'app-server'], logs=[path])
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual(agents[0]['pid'], 100)

    def test_server_without_sessions_is_not_shown_as_a_task(self):
        self.process(100, ['/usr/bin/codex', 'app-server'])
        self.assertEqual(painel.codex_agents(painel.processes(), self.now), [])

    def test_terminal_without_session_still_appears(self):
        self.process(100, ['/usr/bin/codex'])
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual(agents[0]['key'], 'codex:pid100')

    def test_two_terminals_are_not_collapsed_by_folder(self):
        self.codex_log('primeira')
        self.codex_log('segunda')
        self.process(100, ['/usr/bin/codex'])
        self.process(101, ['/usr/bin/codex'])
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual({a['pid'] for a in agents}, {100, 101})
        self.assertEqual(len(agents), 2)

    def test_resumed_session_cannot_be_claimed_by_another_terminal(self):
        session_id = '11111111-1111-1111-1111-111111111111'
        older = self.codex_log(session_id)
        os.utime(older, (self.now - 5, self.now - 5))
        self.codex_log('nova')
        self.process(100, ['/usr/bin/codex', 'resume', session_id])
        self.process(101, ['/usr/bin/codex'])
        agents = painel.codex_agents(painel.processes(), self.now)
        self.assertEqual({a['key']: a['pid'] for a in agents},
                         {f'codex:{session_id}': 100, 'codex:nova': 101})

    def test_incomplete_log_line_is_ignored(self):
        path = self.codex_log('parcial')
        with path.open('a') as stream:
            stream.write('{"type":')
        self.assertEqual(painel.codex_session(path)['id'], 'parcial')

    def test_claude_registry_associates_each_process_with_its_session(self):
        for pid, session, status in ((100, 'primeira', 'busy'), (101, 'segunda', 'idle')):
            self.process(pid, ['/usr/bin/claude'])
            self.claude_log(session)
            self.registry(pid, session, status)
        agents = painel.claude_agents(painel.processes(), self.now)
        self.assertEqual([(a['prompt'], a['status']) for a in agents],
                         [('tarefa primeira', 'trabalhando'), ('tarefa segunda', 'parado')])

    def test_claude_without_registry_or_transcript_is_still_visible(self):
        self.process(100, ['/usr/bin/claude'])
        agents = painel.claude_agents(painel.processes(), self.now)
        self.assertEqual([(a['kind'], a['pid']) for a in agents], [('Claude', 100)])

    def test_claude_tool_result_does_not_replace_user_prompt(self):
        path = self.claude_log('ferramenta', events=[
            {'type': 'assistant', 'message': {'content': [{
                'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'git status'}}]}},
            {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': 'ok'}]}},
        ])
        info = painel.claude_session(path)
        self.assertEqual(info['prompt'], 'tarefa ferramenta')
        self.assertEqual(info['steps'], 1)
        self.assertEqual(info['step'], 'git status')

    def test_first_request_is_kept_when_you_ask_again(self):
        ask = lambda text, **extra: {'type': 'user', 'message': {'content': text}, **extra}
        info = painel.claude_session(self.claude_log('titulo', events=[
            ask('e agora?'), ask('<task-notification>fim</task-notification>', origin={'kind': 'task-notification'})]))
        self.assertEqual((info['first'], info['last']), ('tarefa titulo', 'e agora?'))
        first = painel.codex_session(self.codex_log('titulo'))['prompt']
        info = painel.codex_session(self.codex_log('titulo-2', events=[
            {'type': 'response_item', 'payload': {'role': 'user', 'content': [{'text': 'outra tarefa'}]}}]))
        self.assertEqual((info['first'], info['prompt']), (first.replace('titulo', 'titulo-2'), 'outra tarefa'))

    def test_claude_said_restarts_at_each_answer_of_yours(self):
        say = lambda text: {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': text}]}}
        ask = {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'p1', 'name': 'AskUserQuestion', 'input': {}}]}}
        result = lambda call_id: {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': call_id, 'content': 'ok'}]}}
        events = [say('antes'), ask]
        self.assertEqual(painel.claude_session(self.claude_log('dito-1', events=events))['said'], 'antes')
        events += [result('p1'), say('Erro meu no passo.'), result('outra-ferramenta'), say('Corrigi a tela.')]
        self.assertEqual(painel.claude_session(self.claude_log('dito-2', events=events))['said'], 'Erro meu no passo.\n\nCorrigi a tela.')
        events += [{'type': 'user', 'message': {'content': 'agora foi'}}]
        self.assertEqual(painel.claude_session(self.claude_log('dito-3', events=events))['said'], '')

    def test_claude_completed_turn_is_idle(self):
        path = self.claude_log('concluida', events=[{'type': 'system', 'subtype': 'turn_duration'}])
        self.assertFalse(painel.claude_session(path)['active'])

    def exit_plan(self, call_id='plano-1', **args):
        return {'type': 'assistant', 'timestamp': '2026-12-21T10:00:00Z', 'message': {'content': [{
            'type': 'tool_use', 'id': call_id, 'name': 'ExitPlanMode', 'input': args}]}}

    def plan_result(self, call_id='plano-1', error=False, plan=None):
        return {'type': 'user', 'toolUseResult': {'plan': plan, 'filePath': 'x.md'} if plan else 'User rejected tool use',
                'message': {'content': [{'type': 'tool_result', 'tool_use_id': call_id, 'is_error': error, 'content': 'ok'}]}}

    def test_claude_plan_waiting_for_approval_reads_the_plan_file(self):
        plan = self.root / 'plano.md'
        plan.write_text('# Plano\n- passo 1')
        path = self.claude_log('plano', events=[
            {'type': 'attachment', 'attachment': {'type': 'plan_mode', 'planFilePath': str(plan)}},
            self.exit_plan()])
        info = painel.claude_session(path)
        self.assertEqual((info['plan']['status'], info['plan']['text']), ('aguardando', '# Plano\n- passo 1'))
        self.assertTrue(info['task']['waiting'])

    def test_claude_plan_status_follows_the_tool_result(self):
        path = self.claude_log('aprovado', events=[self.exit_plan(plan='rascunho'), self.plan_result(plan='# Final')])
        info = painel.claude_session(path)
        self.assertEqual((info['plan']['status'], info['plan']['text']), ('aprovado', '# Final'))
        self.assertFalse(info['task']['waiting'])
        path = self.claude_log('recusado', events=[self.exit_plan(plan='# Plano'), self.plan_result(error=True)])
        self.assertEqual(painel.claude_session(path)['plan']['status'], 'recusado')

    def test_claude_plan_reaches_the_session_card(self):
        self.process(100, ['/usr/bin/claude'])
        self.claude_log('cartao', events=[self.exit_plan(plan='# Plano do cartão')])
        self.registry(100, 'cartao', 'busy')
        agent = painel.claude_agents(painel.processes(), self.now)[0]
        self.assertEqual(agent['plan']['text'], '# Plano do cartão')

    def test_plan_file_outside_markdown_is_not_read(self):
        secret = self.root / 'segredo.txt'
        secret.write_text('não pode aparecer')
        self.assertEqual(painel.plan_file(secret), '')
        self.assertEqual(painel.plan_file(self.root / 'nao-existe.md'), '')
        self.assertEqual(painel.plan_file(None), '')

    def test_gemini_uses_actual_process_directory(self):
        self.process(100, ['/usr/bin/agy'])
        (painel.AGY_DIR / 'history.jsonl').write_text(json.dumps({
            'workspace': '/outro/projeto', 'display': 'tarefa de outra sessão'}))
        agent = painel.agy_agents(painel.processes(), self.now)[0]
        self.assertEqual(agent['dir'], str(self.project))
        self.assertNotEqual(agent['prompt'], 'tarefa de outra sessão')

    def test_native_gemini_is_visible_without_agy_history(self):
        self.process(100, ['/usr/bin/gemini'])
        agent = painel.agy_agents(painel.processes(), self.now)[0]
        self.assertEqual((agent['kind'], agent['pid'], agent['dir']), ('Gemini', 100, str(self.project)))

    def test_collect_includes_all_three_providers(self):
        self.process(100, ['/usr/bin/codex'])
        self.process(101, ['/usr/bin/claude'])
        self.process(102, ['/usr/bin/agy'])
        with patch.object(painel, 'notify'):
            state = painel.collect()
        self.assertEqual({a['kind'] for a in state['agents']}, {'Codex', 'Claude', 'Gemini'})

    def kiro_log(self, events, name='sess_1', owner=None):
        folder = painel.KIRO_DIR / 'sessions' / painel.hashlib.sha256(str(self.project).encode()).hexdigest()[:16] / name
        folder.mkdir(parents=True)
        if owner:
            (folder / '.lock').write_text(json.dumps({'pid': owner}))
        path = folder / 'messages.jsonl'
        path.write_text('\n'.join(json.dumps({'timestamp': '2026-11-06T18:00:00Z', 'payload': e}) for e in events) + '\n')
        os.utime(path, (self.now, self.now))
        return path

    def test_kiro_cli_is_detected_without_its_bun_and_node_children(self):
        self.process(100, ['kiro-cli', '--resume'])
        self.process(101, ['/k/bun', '--no-env-file', '/k/tui.js'], comm='bun', parent=100)
        self.process(102, ['/k/node', '--experimental-wasm-modules', '/k/kas/x.js'], comm='node', parent=101)
        self.assertEqual([(p['pid'], p['kind']) for p in painel.processes()], [(100, 'kiro')])

    def test_kiro_session_uses_last_say_of_the_turn_as_summary(self):
        self.process(100, ['kiro-cli'])
        self.kiro_log([
            {'type': 'user', 'content': 'ajusta o painel'},
            {'type': 'assistant', 'operationType': 'Say', 'content': 'Vou ler o arquivo.'},
            {'type': 'tool_call', 'toolName': 'execute_bash', 'args': {'command': 'git status'}},
            {'type': 'pending_interaction'},
            {'type': 'assistant', 'operationType': 'Reasoning', 'content': 'pensando'},
            {'type': 'assistant', 'operationType': 'Say', 'content': 'Pronto.'},
            {'type': 'turn_end', 'stopReason': 'end_turn'},
        ])
        agent = painel.kiro_agents(painel.processes(), self.now)[0]
        self.assertEqual((agent['kind'], agent['prompt'], agent['final'], agent['step']),
                         ('Kiro', 'ajusta o painel', 'Pronto.', 'git status'))
        self.assertFalse(agent['task']['waiting'] or agent['task']['active'])
        self.assertEqual([t['final'] for t in agent['completed']], ['Pronto.'])

    def test_kiro_live_steering_shows_only_the_user_message(self):
        self.process(100, ['kiro-cli'])
        self.kiro_log([{'type': 'user', 'content': '[LIVE STEERING - New message from user]\n\n<user_message id="steer-1">\naumenta tudo\n</user_message>\n\nIMPORTANT: ...'}])
        self.assertEqual(painel.kiro_agents(painel.processes(), self.now)[0]['prompt'], 'aumenta tudo')

    def test_kiro_waiting_for_approval_and_without_session(self):
        self.process(100, ['kiro-cli'])
        agent = painel.kiro_agents(painel.processes(), self.now)[0]
        self.assertEqual(agent['prompt'], '(ainda sem sessão no log)')
        self.kiro_log([{'type': 'user', 'content': 'roda'}, {'type': 'pending_interaction'}])
        agent = painel.kiro_agents(painel.processes(), self.now)[0]
        self.assertTrue(agent['task']['waiting'] and agent['task']['active'])

    def test_two_kiro_in_same_folder_follow_the_lock_of_their_bun_child(self):
        self.process(100, ['kiro-cli'])
        self.process(200, ['kiro-cli'])
        bun = self.process(201, ['/k/bun', '--no-env-file', '/k/tui.js'], comm='bun', parent=200)
        (painel.PROC_DIR / str(bun) / 'status').write_text('Name:\tbun\nPPid:\t200\n')
        (painel.PROC_DIR / str(bun) / 'comm').write_text('bun\n')
        self.kiro_log([{'type': 'user', 'content': 'tarefa do 100'}], 'sess_a', owner=100)
        self.kiro_log([{'type': 'user', 'content': 'tarefa do 200'}], 'sess_b', owner=bun)
        agents = painel.kiro_agents(painel.processes(), self.now)
        self.assertEqual({(a['pid'], a['prompt']) for a in agents}, {(100, 'tarefa do 100'), (200, 'tarefa do 200')})

    def test_kiro_session_with_orphan_lock_is_still_shown(self):
        self.process(100, ['kiro-cli'])
        self.kiro_log([{'type': 'user', 'content': 'sessão retomada'}], owner=99999)
        self.assertEqual(painel.kiro_agents(painel.processes(), self.now)[0]['prompt'], 'sessão retomada')

    def test_three_parallel_kiro_in_same_folder_keep_their_own_sessions(self):
        for pid, name in ((100, 'sess_a'), (200, 'sess_b'), (300, 'sess_c')):
            self.process(pid, ['kiro-cli', 'chat', '--no-interactive'])
            self.kiro_log([{'type': 'user', 'content': f'revisão {name}'}], name, owner=pid)
        first = {(a['key'], a['pid'], a['prompt']) for a in painel.kiro_agents(painel.processes(), self.now)}
        second = {(a['key'], a['pid'], a['prompt']) for a in painel.kiro_agents(painel.processes(), self.now)}
        self.assertEqual(first, {('kiro:sess_a', 100, 'revisão sess_a'), ('kiro:sess_b', 200, 'revisão sess_b'),
                                 ('kiro:sess_c', 300, 'revisão sess_c')})
        self.assertEqual(first, second)

    def test_three_parallel_kiro_without_lock_get_one_session_each(self):
        for pid, name in ((100, 'sess_a'), (200, 'sess_b'), (300, 'sess_c')):
            self.process(pid, ['kiro-cli', 'chat', '--no-interactive'])
            self.kiro_log([{'type': 'user', 'content': f'revisão {name}'}], name)
        agents = painel.kiro_agents(painel.processes(), self.now)
        self.assertEqual(len(agents), 3)
        self.assertEqual({a['pid'] for a in agents}, {100, 200, 300})
        self.assertEqual({a['status'] for a in agents}, {'trabalhando'})

    def test_kiro_session_with_live_lock_but_unknown_process_is_running(self):
        owner = self.process(400, ['/k/outro-binario'], comm='outro')
        self.kiro_log([{'type': 'user', 'content': 'delegada'}], owner=owner)
        agent = painel.kiro_agents(painel.processes(), self.now)[0]
        self.assertEqual((agent['prompt'], agent['status'], agent['pid']), ('delegada', 'trabalhando', 400))

    def test_finished_kiro_session_stays_visible_without_process(self):
        self.kiro_log([{'type': 'user', 'content': 'revisa'},
                       {'type': 'assistant', 'operationType': 'Say', 'content': 'Feito.'},
                       {'type': 'turn_end', 'stopReason': 'end_turn'}])
        agent = painel.kiro_agents(painel.processes(), self.now)[0]
        self.assertEqual((agent['status'], agent['final'], agent['pid']), ('terminou', 'Feito.', None))

    def test_kiro_lock_with_reused_pid_is_not_alive(self):
        self.process(100, ['/k/outro'], comm='outro')
        (painel.PROC_DIR / '100' / 'stat').write_text('100 (outro) S ' + ' '.join(['0'] * 18) + ' 999 0\n')
        path = self.kiro_log([{'type': 'user', 'content': 'velha'}])
        (path.parent / '.lock').write_text(json.dumps({'pid': 100, 'linux_start_ticks': '20126'}))
        self.assertFalse(painel.kiro_lock_alive(path.parent))
        (path.parent / '.lock').write_text(json.dumps({'pid': 100, 'linux_start_ticks': '999'}))
        self.assertTrue(painel.kiro_lock_alive(path.parent))

    def test_claude_subagent_is_listed_under_its_parent_session(self):
        folder = painel.CLAUDE_DIR / 'projects' / 'projeto' / 'sessao-mae' / 'subagents'
        folder.mkdir(parents=True)
        path = folder / 'agent-abc.jsonl'
        path.write_text('\n'.join(json.dumps(item) for item in [
            {'type': 'user', 'cwd': str(self.project), 'message': {'content': 'lê o módulo'}},
            {'type': 'assistant', 'message': {'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'Li.'}]}},
        ]) + '\n')
        os.utime(path, (self.now, self.now))
        (folder / 'agent-abc.meta.json').write_text(json.dumps({'description': 'Ler módulo', 'finished': True}))
        agent = painel.claude_subagents(self.now)[0]
        self.assertEqual((agent['key'], agent['parent'], agent['dir'], agent['status'], agent['final'], agent['delegate']),
                         ('claude-sub:abc', 'claude:sessao-mae', str(self.project), 'terminou', 'Li.', 'Ler módulo'))

    def test_kiro_quota_reads_monthly_credits_and_keeps_last_good_reading(self):
        painel._kiro_quota.update(at=0.0, rows=None)
        plan = {'planName': 'KIRO POWER', 'billingCycleReset': '2026-12-01', 'usageBreakdowns': [
            {'displayName': 'Credits', 'used': 2548.7, 'limit': 10000, 'hasLimit': True}]}
        with patch.object(painel, 'kiro_plan', return_value=plan):
            quota = painel.kiro_quota(self.now)
        self.assertEqual((quota['credits_used'], quota['credits_limit'], quota['plan']), (2548.7, 10000, 'KIRO POWER'))
        self.assertAlmostEqual(quota['windows'][0]['used'], 25.487)
        self.assertEqual(quota['windows'][0]['resets_at'], datetime(2026, 12, 1).timestamp())
        with patch.object(painel, 'kiro_plan', return_value=None) as failed:
            self.assertIs(painel.kiro_quota(self.now + 60), quota)  # dentro dos 5 min: nem consulta
            failed.assert_not_called()
            self.assertIs(painel.kiro_quota(self.now + 301), quota)  # falhou: mantém a última leitura
            failed.assert_called_once()

    def test_kiro_plan_asks_kiro_cli_acp_for_usage_without_a_session(self):
        # kiro-cli falso: confere os argumentos, responde initialize e getUsage e falha em qualquer outro método.
        fake = self.root / 'kiro-cli'
        fake.write_text(f'''#!{sys.executable}
import json, os, sys
assert sys.argv[1:] == ['acp', '--agent-engine', 'v3', '--workspace-trust', 'untrusted'], sys.argv
assert os.environ['KIRO_HOME'].endswith('.kiro-quota')
for line in sys.stdin:
    m = json.loads(line)
    data = {{'planName': 'KIRO POWER', 'usageBreakdowns': []}} if m['method'] == '_kiro/account/getUsage' else None
    result = {{'protocolVersion': 1}} if m['method'] == 'initialize' else {{'success': True, 'data': data}} if data else None
    print(json.dumps({{'jsonrpc': '2.0', 'id': m['id'], 'result': result}}), flush=True)
''')
        fake.chmod(0o700)
        with patch.object(painel, 'KIRO_CLI', fake):
            self.assertEqual(painel.kiro_plan(wait=10), {'planName': 'KIRO POWER', 'usageBreakdowns': []})
        with patch.object(painel, 'KIRO_CLI', self.root / 'nao-existe'):
            self.assertIsNone(painel.kiro_plan(wait=1))

    def test_agy_quota_uses_a_gemini_model_listed_by_agy(self):
        painel._agy_quota.update(at=0.0, rows=None)
        calls = []

        def agy(*args, **kwargs):
            calls.append(args[1:])
            if args[1] == 'models':
                return 'gemini-4-neon-high\tGemini Neon (High)\ngemini-4-neon-low\tGemini Neon (Low)\nclaude-opus-5-5-low\tClaude Opus 5.5 (Low)\n'
            return ('Gemini Models\tWeekly Limit Remaining\t70%\t2026-12-29T13:09:12Z\n'
                    'Claude and GPT models\tFive Hour Limit Remaining\t100%\t\n')
        with patch.object(painel, 'sh', side_effect=agy):
            quota = painel.agy_quota(self.now)
        self.assertEqual(calls[1], ('--model', 'gemini-4-neon-low', '--mode', 'plan', '-p', '/quota'))
        self.assertEqual([(w['label'], w['used']) for w in quota['windows']], [('Gemini · semana', 30.0)])
        painel._agy_quota.update(at=0.0, rows=None)
        with patch.object(painel, 'sh', return_value='') as failed:  # agy sem modelos: nem tenta o /quota
            self.assertIsNone(painel.agy_quota(self.now))
            failed.assert_called_once()

    def test_kiro_usage_sums_credits_by_window(self):
        def turn(hours_ago, credits):
            when = datetime.fromtimestamp(self.now - hours_ago * 3600, timezone.utc).isoformat()
            return json.dumps({'timestamp': when, 'payload': {'type': 'usage_summary', 'promptTurnSummaries': [{'unit': 'credit', 'usage': credits}]}})
        path = self.kiro_log([])
        path.write_text('\n'.join([turn(1, 0.5), turn(10, 2.0), turn(200, 9.0), 'quebrado "usage_summary"']) + '\n')
        self.assertEqual(painel.kiro_usage(self.now), {'h5': 0.5, 'd7': 2.5, 'turns_d7': 2, 'projects': {'sem pasta': 2.5}})

    def test_memory_recent_reads_json_and_survives_failure(self):
        pages = [
            {'project': 'v3-frota', 'path': 'sessions/x.md', 'title': 'card 73',
             'snippet': '2 prompts, over 29m.', 'updated_at': '2026-11-06T18:10:27Z'},
            {'project': '_global', 'path': '_lint/report.md', 'title': 'Lint report', 'updated_at': '2026-11-06T18:16:00Z',
             'snippet': '2 finding(s). Page a.md looks like a durable project rule. Consider copying'},
            {'project': 'v3-padaria', 'path': '_lint/report.md', 'title': 'Lint report',
             'snippet': '3 finding(s).', 'updated_at': '2026-11-06T18:15:00Z'},
        ]
        with patch.object(painel, 'sh', return_value=json.dumps(pages)):
            review, session = painel.memory_recent()
        self.assertEqual((session['label'], session['project'], session['detail']), ('Conversa', 'frota', '2 pedidos em 29 min'))
        self.assertEqual(review['label'], 'Revisão automática')
        self.assertTrue(review['detail'].startswith('5 pontos para conferir em 2 projetos. 1 anotação parece'))
        self.assertEqual(painel.project_name('v3-acme-loja'), 'acme-loja')
        with patch.object(painel, 'MEMORY_PREFIX', 'acme-'):
            self.assertEqual(painel.project_name('v3-acme-loja'), 'loja')
        with patch.object(painel, 'sh', return_value=''):
            self.assertIsNone(painel.memory_recent())

    def test_official_waiting_status_means_your_turn(self):
        row = painel.claude_row(1, 10, '/tmp/x', 's', {'status': 'waiting', 'waitingFor': 'permission prompt'}, {}, self.now)
        self.assertTrue(row['task']['waiting'])

    def test_memory_search_quotes_words_and_opens_the_page(self):
        page = {'workspace': 'default', 'project': 'v3-frota', 'path': 'sessions/x.md', 'title': 'Frete', 'snippet': '# Pedido\n<mark>frete</mark> errado'}
        with patch.object(painel, 'sh', return_value=json.dumps([page])) as sh:
            found, = painel.memory_search('frete "OR -x')
        self.assertEqual(sh.call_args.args[-2:], ('--', '"frete"* "OR"* "-x"*'), 'nada do que você digita vira opção ou operador')
        self.assertEqual((found['project'], found['label'], found['detail']), ('frota', 'Conversa', 'Pedido frete errado'))
        self.assertEqual(found['place'], {'workspace': 'default', 'project': 'v3-frota', 'path': 'sessions/x.md'})
        with patch.object(painel, 'sh', return_value=json.dumps({**page, 'body': 'a' * (painel.PLAN_MAX + 1)})) as sh:
            opened = painel.memory_page(found['place'])
            self.assertEqual((len(opened['body']), opened['truncated']), (painel.PLAN_MAX, True))
            self.assertIn('--path=sessions/x.md', sh.call_args.args)
            self.assertIsNone(painel.memory_page({'workspace': 'default', 'project': '', 'path': 'x'}))
        with patch.object(painel, 'sh', return_value='') as sh:
            self.assertIsNone(painel.memory_search('frete'))
            self.assertIsNone(painel.memory_page(found['place']))
            sh.reset_mock()
            self.assertEqual(painel.memory_search('  '), [])
            sh.assert_not_called()

    def test_memory_mail_only_lists_recent_projects(self):
        def iso(days):
            return datetime.fromtimestamp(self.now - days * 86400, timezone.utc).isoformat()
        calls = []

        def answer(*args):
            calls.append(args)
            if args[0] == 'list-projects':
                return [{'workspace_name': 'default', 'project_name': 'v3-loja', 'last_updated': iso(1)},
                        {'workspace_name': 'default', 'project_name': 'velho', 'last_updated': iso(30)}]
            if args[0] == 'handoffs':
                return [{'id': '1', 'from_agent': 'claude-code', 'to_agent': None, 'created_at_ms': (self.now - 60) * 1000}]
            return [{'from_agent': 'codex', 'to_agent': 'claude-code', 'subject': 'API mudou', 'body': 'Use a v2', 'created_at': iso(2)}]
        with patch.object(painel, '_mail', {'at': 0.0, 'rows': []}), patch.object(painel, 'ai_memory', side_effect=answer):
            handoff, note = painel.memory_mail(self.now)
            self.assertEqual((handoff['kind'], handoff['project'], handoff['from']), ('handoff', 'loja', 'claude-code'))
            self.assertEqual((note['subject'], note['to'], round(self.now - note['at'])), ('API mudou', 'claude-code', 2 * 86400))
            self.assertEqual(len(calls), 3)
            painel.memory_mail(self.now + 10)
            self.assertEqual(len(calls), 3, 'entre leituras vale a última')
        self.assertFalse([c for c in calls if 'pop' in c], 'pegar o recado o tiraria da caixa')
        with patch.object(painel, '_mail', {'at': 0.0, 'rows': [1]}), patch.object(painel, 'ai_memory', return_value=None):
            self.assertEqual(painel.memory_mail(self.now), [1])

    def test_memory_request_needs_the_panel_page(self):
        connection = SimpleNamespace(request=None)
        with patch.object(painel, 'trusted', return_value=False), patch.object(painel, 'ai_memory') as ask:
            self.assertIn('ícone', painel.memory_action(connection, {'type': 'memory_search', 'text': 'x'})['error'])
            ask.assert_not_called()
        with patch.object(painel, 'trusted', return_value=True), patch.object(painel, 'ai_memory', return_value=[]):
            self.assertEqual(painel.memory_action(connection, {'type': 'memory_search', 'text': 'x'})['found'], [])
            self.assertIn('error', painel.memory_action(connection, {'type': 'memory_page', 'place': 'x'}))


class LoopTest(unittest.TestCase):
    def test_slow_program_does_not_hold_the_sessions(self):
        class Stop(BaseException):
            pass
        release, ticks = threading.Event(), []
        self.addCleanup(release.set)
        def nap(_):
            ticks.append(painel._state)
            if len(ticks) == 3:
                raise Stop
        history = Mock(update=lambda state, closed: state)
        with patch.object(painel, 'usage', side_effect=lambda now: release.wait(5) and {}), patch.object(painel, 'collect', return_value={'agents': ['a']}), \
                patch.object(painel, 'History', return_value=history), patch.object(painel, '_state', {}), patch.object(painel, '_measured', {'usage': 'antes', 'pulls': None, 'error': '', 'busy': False}), \
                patch.object(painel.github, 'pull_requests', return_value=None), patch.object(painel.terminal, 'projects', return_value=[]), patch.object(painel.wsl, 'home', return_value=None), \
                patch.object(painel.time, 'sleep', side_effect=nap):
            with self.assertRaises(Stop):
                painel.loop()
            self.assertEqual([(s['agents'], s['usage']) for s in ticks], [(['a'], 'antes')] * 3)
            release.set()
            while painel._measured['busy']:
                threading.Event().wait(.01)
            self.assertEqual(painel._measured['usage'], {})


class NotificationTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(painel.wsl, 'home', return_value=None))
        painel._last_status.clear()
        painel._last_agents.clear()
        self.agent = {'key': 'claude:100', 'kind': 'Claude', 'dir': '/projeto',
                      'pid': 100, 'status': 'trabalhando', 'idle': 0}

    def collect(self, agents):
        with patch.object(painel, 'processes', return_value=[]), \
                patch.object(painel, 'codex_agents', return_value=agents), \
                patch.object(painel, 'claude_agents', return_value=[]), \
                patch.object(painel, 'agy_agents', return_value=[]):
            return painel.collect()

    def test_startup_does_not_notify(self):
        with patch.object(painel, 'notify') as notify:
            self.collect([{**self.agent, 'status': 'parado'}])
            notify.assert_not_called()

    def test_each_stop_transition_notifies_once(self):
        for status in ('parado', 'terminou', 'interrompido'):
            with self.subTest(status=status), patch.object(painel, 'notify') as notify:
                self.collect([self.agent])
                self.collect([{**self.agent, 'status': status}])
                self.collect([{**self.agent, 'status': status}])
                notify.assert_called_once()

    def test_disappearing_process_notifies_once(self):
        with patch.object(painel, 'notify') as notify:
            self.collect([self.agent])
            self.collect([])
            self.collect([])
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[0]['status'], 'interrompido')
            self.assertEqual(notify.call_args.args[0]['activity'], 'interrupted')

    def test_agent_that_was_idle_also_notifies_when_closed(self):
        agent = {**self.agent, 'status': 'parado'}
        with patch.object(painel, 'notify') as notify:
            self.collect([agent])
            self.collect([])
            notify.assert_called_once()

    def test_changed_session_key_does_not_mean_process_closed(self):
        with patch.object(painel, 'notify') as notify:
            self.collect([self.agent])
            self.collect([{**self.agent, 'key': 'claude:session'}])
            notify.assert_not_called()

    def test_second_work_cycle_notifies_again(self):
        with patch.object(painel, 'notify') as notify:
            for _ in range(2):
                self.collect([self.agent])
                self.collect([{**self.agent, 'status': 'parado'}])
            self.assertEqual(notify.call_count, 2)

    def test_missing_desktop_command_does_not_break_collection(self):
        with patch.object(wsl, 'ON', False), patch.object(painel.subprocess, 'run', side_effect=FileNotFoundError):
            painel.notify({**self.agent, 'status': 'parado'})

    def test_notification_timeout_does_not_break_collection(self):
        with patch.object(wsl, 'ON', False), patch.object(painel.subprocess, 'run',
                                                          side_effect=painel.subprocess.TimeoutExpired('notify-send', 5)):
            painel.notify({**self.agent, 'status': 'parado'})


if __name__ == '__main__':
    unittest.main()
