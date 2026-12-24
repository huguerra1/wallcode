import json
import re
import subprocess
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import github


def node(number, state=None, *checks, **extra):
    return {'number': number, 'title': f'PR {number}', 'url': f'https://github.com/ana/loja/pull/{number}', 'isDraft': False,
            'updatedAt': '2026-12-20T10:00:00Z', 'mergeable': 'MERGEABLE', 'reviewDecision': None, 'headRefOid': 'c1',
            'repository': {'nameWithOwner': 'ana/loja'},
            'commits': {'nodes': [{'commit': {'statusCheckRollup': state and {'state': state, 'contexts': {'nodes': list(checks)}}}}]}, **extra}


def answer(*nodes):
    return json.dumps({'data': {'viewer': {'pullRequests': {'nodes': list(nodes)}}}})


class GithubTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(github, '_read', {'at': 0.0, 'rows': None}))
        self.enterContext(patch.object(github, '_seen', {}))
        self.now = time.time()

    def test_partial_answer_counts_even_when_gh_fails(self):
        done = subprocess.CompletedProcess([], 1, answer(node(1, 'SUCCESS')), 'Resource protected by organization SAML enforcement')
        with patch.object(github, 'PROGRAMS', (Path(__file__),)), patch.object(subprocess, 'run', return_value=done):
            self.assertEqual([p['number'] for p in github.pull_requests(self.now)['items']], [1])

    def test_query_only_reads(self):
        self.assertTrue(github.QUERY.startswith('query {'))
        self.assertNotRegex(github.QUERY, re.compile('mutation', re.I))

    def test_failed_comes_first_and_names_the_check(self):
        good, bad = {'name': 'lint', 'status': 'COMPLETED', 'conclusion': 'SUCCESS'}, {'name': 'testes', 'status': 'COMPLETED', 'conclusion': 'FAILURE'}
        nodes = (node(1, 'SUCCESS', good), node(2, 'PENDING', good, {'name': 'build', 'status': 'IN_PROGRESS', 'conclusion': None}), node(3),
                 node(4, 'FAILURE', good, bad, mergeable='CONFLICTING', reviewDecision='CHANGES_REQUESTED'))
        with patch.object(github, 'ask', return_value=answer(*nodes)):
            items = github.pull_requests(self.now)['items']
        self.assertEqual([(i['number'], i['state']) for i in items], [(4, 'failed'), (2, 'running'), (1, 'passed'), (3, 'none')])
        self.assertEqual((items[0]['failed'], items[0]['conflict'], items[0]['review'], items[0]['checks']), (['testes'], True, 'changes', 2))

    def test_failure_keeps_the_last_reading_and_waits_a_minute(self):
        with patch.object(github, 'ask', return_value=answer(node(1, 'SUCCESS'))) as ask:
            rows = github.pull_requests(self.now)
            self.assertIs(github.pull_requests(self.now + 30), rows)
            self.assertEqual(ask.call_count, 1)
            for broken in ('', 'deslogado', '{"data": null}', answer(node(1, url='javascript:alert(1)'))):
                ask.return_value = broken
                github._read['at'] = 0.0
                self.assertIs(github.pull_requests(self.now + 90), rows)

    def test_notice_only_when_checks_finish_after_the_first_look(self):
        def look(state, commit='c1'):
            return [title for title, _ in github.news({'items': [github.pull_request(node(1, state, headRefOid=commit))]})]
        self.assertEqual(look('FAILURE'), [], 'já estava assim quando o painel abriu')
        self.assertEqual(look('FAILURE'), [])
        self.assertEqual(look('PENDING', 'c2'), [])
        self.assertEqual(look('SUCCESS', 'c2'), ['Testes do PR passaram'])
        self.assertEqual(look('SUCCESS', 'c2'), [])
        self.assertEqual(look('FAILURE', 'c3'), ['Testes do PR falharam'])
        self.assertEqual(github.news(None), [])
        github._seen.clear()
        self.assertEqual((look(None), look('SUCCESS')), ([], ['Testes do PR passaram']), 'PR que ainda não tinha teste')


if __name__ == '__main__':
    unittest.main()
