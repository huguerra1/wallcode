import json
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import desperdicio

REPORT = {'summary': {'sessions': 3, 'periodCostUSD': 36.1, 'potentialSavingsCostUSD': 4.09, 'potentialSavingsPercent': 11.3},
          'findings': [{'id': 'redundant-rereads', 'title': 'x', 'tokensSaved': 10, 'basis': 'estimated'}, {'id': 'coisa-nova', 'title': 'Brand new', 'tokensSaved': 99, 'basis': 'measured'},
                       *({'id': 'unused-mcp', 'title': 'x', 'tokensSaved': n} for n in range(5))]}


class WasteTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cli = self.home / 'cli.js'
        cli.touch()
        for name, value in {'HOME': self.home, 'CLI': cli, '_read': {'at': 0.0, 'busy': False, 'places': {}}}.items():
            self.enterContext(patch.object(desperdicio, name, value))
        self.enterContext(patch.object(desperdicio.wsl, 'home', return_value=self.home / 'win'))
        self.enterContext(patch.object(desperdicio.wsl, 'ON', True))
        self.enterContext(patch.object(desperdicio, 'node', return_value=Path('/usr/bin/node')))
        self.run = self.enterContext(patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(REPORT), '')))
        self.now = time.time()

    def read(self, now):
        self.settle()
        places = desperdicio.waste(now)
        self.settle()
        return places

    def settle(self):
        for thread in threading.enumerate():
            if thread is not threading.current_thread() and getattr(thread, '_target', None) is desperdicio.update:
                thread.join(5)

    def test_reads_both_places_without_changing_anything(self):
        release = threading.Event()
        answer = self.run.return_value
        self.run.side_effect = lambda *args, **kwargs: release.wait(5) and answer
        self.assertEqual(desperdicio.waste(self.now), {}, 'a primeira volta não espera o CodeBurn')
        release.set()
        places = self.read(self.now + 60)
        self.assertEqual(list(places), ['WSL', 'Windows'])
        self.assertEqual([i['title'] for i in places['WSL']['items'][:2]], ['Brand new', 'Claude relendo os mesmos arquivos'])
        self.assertEqual(len(places['WSL']['items']), desperdicio.SHOWN)
        self.assertEqual(self.run.call_count, 2, 'só de 6 em 6 horas')
        for call in self.run.call_args_list:
            self.assertIn('optimize', call.args[0])
            self.assertFalse({'--apply', '--yes', '--auto-revert'} & set(call.args[0]))
        self.assertEqual(self.run.call_args.kwargs['env']['CLAUDE_CONFIG_DIR'], str(self.home / 'win' / '.claude'))

    def test_failure_keeps_the_last_reading_and_tries_again_soon(self):
        self.read(self.now)
        self.run.return_value = subprocess.CompletedProcess([], 1, 'erro', '')
        later = self.now + desperdicio.EVERY
        self.read(later)
        self.assertEqual(self.read(later + 60)['WSL']['as_of'], self.now)
        self.read(later + desperdicio.RETRY)
        self.assertEqual(self.run.call_count, 6)

    def test_without_codeburn_nothing_runs(self):
        desperdicio.CLI.unlink()
        self.assertEqual(self.read(self.now), {})
        self.run.assert_not_called()

    def test_newest_node_wins(self):
        for version in ('v20.1.0', 'v22.9.0', 'v22.15.1'):
            file = self.home / f'.nvm/versions/node/{version}/bin/node'
            file.parent.mkdir(parents=True)
            file.touch()
        self.assertEqual(REAL_NODE().parts[-3], 'v22.15.1')


REAL_NODE = desperdicio.node


if __name__ == '__main__':
    unittest.main()
