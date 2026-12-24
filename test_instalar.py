"""O `instalar` da raiz: a mesma chamada configura Linux ou Windows com WSL. Nada aqui toca no serviço nem no ícone de verdade."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent


class InstallTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home, self.bin, self.calls = root / 'casa', root / 'bin', root / 'chamadas'
        self.panel = self.home / 'codigo' / 'wallcode'
        (self.panel / 'windows').mkdir(parents=True)
        self.bin.mkdir()
        self.calls.touch()
        for name in ('instalar', 'wallcode.service', 'requirements.txt'):
            shutil.copy(ROOT / name, self.panel / name)
        self.program(self.panel / 'windows' / 'instalar', 'echo "windows/instalar" >> "$CHAMADAS"')
        self.program(self.panel / '.venv' / 'bin' / 'python', 'cat >/dev/null; echo "python $*" >> "$CHAMADAS"')
        self.program(self.bin / 'systemctl', 'echo "systemctl $*" >> "$CHAMADAS"')
        self.program(self.bin / 'google-chrome', '')
        self.unit = self.home / '.config' / 'systemd' / 'user' / 'wallcode.service'
        self.icon = self.home / '.local' / 'share' / 'applications' / 'wallcode.desktop'

    def program(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'#!/bin/bash\n{text}\n')
        path.chmod(0o755)

    def install(self, kernel, folder=None):
        self.program(self.bin / 'uname', f'echo {kernel}')
        env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin', 'CHAMADAS': str(self.calls), 'LANG': os.environ.get('LANG', 'C.UTF-8')}
        return subprocess.run([(folder or self.panel) / 'instalar'], env=env, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)

    def test_linux_gets_the_menu_icon(self):
        result = self.install('6.8.0-generic')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Sistema: Linux', result.stdout)
        self.assertIn('Exec=google-chrome --app=http://127.0.0.1:8787\n', self.icon.read_text())
        self.assertNotIn('windows/instalar', self.calls.read_text())
        self.assertIn('systemctl --user restart wallcode', self.calls.read_text())

    def test_windows_gets_the_windows_icon(self):
        result = self.install('6.18.0-microsoft-standard-WSL2')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Sistema: Windows', result.stdout)
        self.assertIn('windows/instalar', self.calls.read_text())
        self.assertFalse(self.icon.exists())

    def test_service_points_to_the_real_folder(self):
        self.install('6.8.0-generic')
        self.assertIn('ExecStart=%h/codigo/wallcode/.venv/bin/python -I %h/codigo/wallcode/painel.py\n', self.unit.read_text())
        self.assertNotIn('tools/wallcode', self.unit.read_text())

    def test_running_again_keeps_what_you_changed(self):
        self.install('6.8.0-generic')
        self.icon.write_text('meu ícone')
        self.install('6.8.0-generic')
        self.assertEqual(self.icon.read_text(), 'meu ícone')
        old = self.unit.with_name('wallcode.service.anterior')
        self.assertFalse(old.exists(), 'nada mudou: não há o que guardar')
        self.unit.write_text('meu serviço\n')
        self.install('6.8.0-generic')
        self.assertEqual(old.read_text(), 'meu serviço\n')
        self.assertIn('painel.py', self.unit.read_text())

    def test_refuses_before_changing_anything(self):
        spaced = self.home / 'minha pasta'
        shutil.copytree(self.panel, spaced)
        result = self.install('6.8.0-generic', spaced)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Mude a pasta', result.stderr)
        self.program(self.bin / 'systemctl', 'exit 1')
        for kernel, reason in (('6.8.0-generic', 'abra o painel na mão'), ('microsoft-standard-WSL2', 'systemd=true')):
            result = self.install(kernel)
            self.assertEqual(result.returncode, 1)
            self.assertIn(reason, result.stderr)
        self.assertFalse(self.unit.exists() or self.icon.exists())


if __name__ == '__main__':
    unittest.main()
