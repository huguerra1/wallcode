import json
import tempfile
import unittest
from pathlib import Path
from dashboard import History, action_text, clean_text, decorate, first_request


class DashboardTest(unittest.TestCase):
    def agent(self, **changes):
        return {'key': 'sessao', 'kind': 'Codex', 'dir': '/projetos/portal', 'pid': 10,
                'status': 'trabalhando', 'prompt': 'Validar o painel', 'step': '{"cell_id":"12"}',
                'idle': 3, 'age': 86400, 'files': [], **changes}

    def test_task_time_is_separate_from_session(self):
        a = decorate(self.agent(task={'started_at': 980}), 1000)
        self.assertEqual(a['task_duration'], 20)
        self.assertEqual(a['age'], 86400)

    def test_unknown_time_is_not_invented(self):
        self.assertIsNone(decorate(self.agent(), 1000)['task_duration'])

    def test_waiting_and_suspected_stall_are_distinct(self):
        self.assertEqual(decorate(self.agent(status='parado', task={'active': True}))['activity'], 'stalled')
        self.assertEqual(decorate(self.agent(status='parado', task={'active': False}))['activity'], 'waiting')
        self.assertEqual(decorate(self.agent(task={'waiting': True}))['activity'], 'waiting')

    def test_open_question_reaches_the_state_that_the_panel_reads(self):
        agents = [decorate(self.agent(task={'started_at': 900, 'waiting': waiting}), 1000) for waiting in (True, False)]
        with tempfile.TemporaryDirectory() as folder:
            state = History(Path(folder) / 'h.json').update({'agents': agents}, 1000)
        self.assertEqual([a['asking'] for a in state['agents']], [True, False], 'é por aqui que o painel sabe que não pode digitar no terminal')

    def test_finished_task_keeps_session_waiting(self):
        a = decorate(self.agent(status='parado', final='Concluído', task={'started_at': 900, 'finished_at': 950}), 1000)
        self.assertEqual(a['activity'], 'waiting')
        self.assertEqual(a['task_duration'], 50)

    def test_no_task_is_not_treated_as_working(self):
        a = decorate(self.agent(prompt='(ainda sem sessão no log)'))
        self.assertEqual(a['activity'], 'unknown')
        self.assertFalse(a['has_task'])

    def test_image_attachment_metadata_is_not_a_title(self):
        self.assertEqual(clean_text('<image name=[Image #1] path="/tmp/image.png"></image>[Image #1]Melhorar a tela'), 'Melhorar a tela')

    def test_first_request_ignores_what_you_did_not_ask(self):
        human = {'origin': {'kind': 'human'}}
        command = lambda name, args='': f'<command-name>{name}</command-name> <command-message>x</command-message> <command-args>{args}</command-args>'
        for item, text, expected in (
            (human, 'arruma o login', 'arruma o login'), ({}, 'registro antigo', 'registro antigo'),
            (human, command('/deploy', '124'), '/deploy 124'), ({}, command('/plan', 'migrar o login'), 'migrar o login'),
            ({}, command('/clear'), ''), ({}, command('/model', 'opus'), ''), ({'isMeta': True}, 'Base directory for this skill', ''),
            ({'isCompactSummary': True}, 'This session is being continued', ''), ({}, '[Request interrupted by user]', ''),
            ({'origin': {'kind': 'task-notification'}}, '<task-notification>', ''),
        ):
            self.assertEqual(first_request(item, text), expected, text)

    def test_technical_messages_are_not_task_titles(self):
        self.assertEqual(clean_text('<local-command-stdout>Compacted</local-command-stdout>'), '')
        self.assertNotIn('cell_id', decorate(self.agent())['action'])
        self.assertEqual(action_text('python -m unittest'), 'Executando testes')
        self.assertEqual(action_text('ExitPlanMode'), 'Aguardando aprovação do plano')

    def test_session_plan_does_not_go_to_history(self):
        with tempfile.TemporaryDirectory() as folder:
            tracker = History(Path(folder) / 'history.json')
            a = decorate(self.agent(final='Pronto', plan={'text': '# Plano'}, task={'started_at': 900, 'finished_at': 950}), 1000)
            result = tracker.update({'agents': [a]}, 1000)
            self.assertNotIn('plan', result['history'][0])
            self.assertEqual(result['agents'][0]['plan'], {'text': '# Plano'})

    def test_history_survives_restart_and_has_no_duplicate(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'history.json'
            tracker = History(path)
            a = decorate(self.agent(final='Pronto', task={'started_at': 900, 'finished_at': 950}), 1000)
            for _ in range(2):
                result = tracker.update({'agents': [a]}, 1000)
            self.assertEqual(len(result['history']), 1)
            self.assertEqual(len(History(path).records), 1)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_each_completed_turn_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            tracker = History(Path(folder) / 'history.json')
            a = decorate(self.agent(completed=[
                {'prompt': 'Primeira', 'final': 'Feita', 'started_at': 800, 'finished_at': 850},
                {'prompt': 'Segunda', 'final': 'Feita', 'started_at': 900, 'finished_at': 950}]), 1000)
            history = tracker.update({'agents': [a]}, 1000)['history']
            self.assertEqual([item['title'] for item in history], ['Segunda', 'Primeira'])

    def test_closed_session_only_adds_completed_tasks(self):
        with tempfile.TemporaryDirectory() as folder:
            tracker = History(Path(folder) / 'history.json')
            closed = self.agent(session_key='claude:fechada', status='terminou', pid=None, dir='C:\\dev\\loja', completed=[
                {'prompt': 'Primeira', 'final': 'Feita', 'started_at': 800, 'finished_at': 850}])
            for now in (1000, 1010):
                result = tracker.update({'agents': []}, now, closed=[closed])
            self.assertEqual([(item['title'], item['project'], item['activity']) for item in result['history']], [('Primeira', 'loja', 'completed')])
            self.assertEqual(result['agents'], [])

    def test_disappeared_session_has_interrupted_history(self):
        with tempfile.TemporaryDirectory() as folder:
            tracker = History(Path(folder) / 'history.json')
            tracker.update({'agents': [decorate(self.agent(), 1000)]}, 1000)
            result = tracker.update({'agents': []}, 1010)
            self.assertEqual(result['history'][0]['activity'], 'interrupted')

    def test_interrupted_session_that_stays_listed_enters_history_once(self):
        with tempfile.TemporaryDirectory() as folder:
            tracker, now = History(Path(folder) / 'history.json'), 10_000.0
            for tick in range(12):  # `idle` é inteiro, e o fim calculado anda de fração a cada coleta
                at = now + tick * 5.37
                agent = decorate({'key': 'codex:a', 'session_key': 'codex:a', 'kind': 'Codex', 'status': 'interrompido', 'prompt': 'Faça', 'dir': '/x', 'pid': None,
                                  'idle': int(at - 9000.4), 'age': 5, 'final': '', 'task': {'started_at': 8000, 'finished_at': None, 'active': False}}, at)
                state = tracker.update({'agents': [agent]}, at)
            self.assertEqual(len(state['history']), 1)

    def test_history_expires_after_seven_days(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'history.json'
            path.write_text(json.dumps([{'key': 'old', 'recorded_at': 1}]))
            self.assertEqual(History(path).update({'agents': []}, 8*86400)['history'], [])


class TaskLogTest(unittest.TestCase):
    def test_codex_turns_have_separate_durations_and_history(self):
        import painel
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'session.jsonl'
            items = [
                {'type':'session_meta','payload':{'id':'task-time','timestamp':'2026-10-30T10:00:00Z','cwd':'/portal'}},
                {'type':'response_item','timestamp':'2026-10-30T10:00:00Z','payload':{'role':'user','content':[{'text':'Primeira tarefa'}]}},
                {'type':'event_msg','timestamp':'2026-10-30T10:02:00Z','payload':{'type':'task_complete','last_agent_message':'Pronta'}},
                {'type':'response_item','timestamp':'2026-10-30T10:03:00Z','payload':{'role':'user','content':[{'text':'Segunda tarefa'}]}},
            ]
            path.write_text('\n'.join(json.dumps(item) for item in items))
            info = painel.codex_session(path)
            self.assertEqual(info['prompt'], 'Segunda tarefa')
            self.assertIsNone(info['task']['finished_at'])
            self.assertEqual(len(info['completed']), 1)
            done = info['completed'][0]
            self.assertEqual(done['finished_at']-done['started_at'], 120)

    def test_claude_local_messages_do_not_reset_task(self):
        import painel
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'claude.jsonl'
            items = [
                {'type':'user','timestamp':'2026-10-30T10:00:00Z','message':{'content':'Validar catálogo'}},
                {'type':'assistant','timestamp':'2026-10-30T10:01:00Z','message':{'stop_reason':'end_turn','content':[{'type':'text','text':'Concluído'}]}},
                {'type':'system','timestamp':'2026-10-30T10:01:00Z','subtype':'turn_duration'},
                {'type':'user','timestamp':'2026-10-30T10:02:00Z','message':{'content':'<local-command-stdout>Compacted</local-command-stdout>'}},
            ]
            path.write_text('\n'.join(json.dumps(item) for item in items))
            info = painel.claude_session(path)
            self.assertEqual(info['prompt'], 'Validar catálogo')
            self.assertEqual(info['completed'][0]['finished_at']-info['completed'][0]['started_at'], 60)


if __name__ == '__main__':
    unittest.main()
