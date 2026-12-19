"""Offline checks of optional, passive client configuration and package pins."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'MCP'))
import client_config


class ClientTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve() / '本地 Demo' / 'MCP'
        self.exe = self.home / '.venv' / 'Scripts' / 'python.exe'
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        self.server = self.home / 'server.py'
        self.server.touch()

    def check_launch(self, cfg):
        self.assertEqual(cfg['command'], str(self.exe))
        self.assertEqual(cfg['args'], ['-I', '-B', str(self.server)])

    def test_deepseek_local_only(self):
        cfg = json.loads(client_config.render('deepseek', self.home))
        self.check_launch(cfg)
        self.assertEqual(cfg['serverName'], 'rtthread_studio')
        self.assertEqual(cfg['transport'], 'stdio')
        self.assertEqual(cfg['cwd'], str(self.home))
        self.assertEqual((cfg['startupTimeoutMs'], cfg['toolCallTimeoutMs']), (45000, 300000))
        self.assertNotIn('env', cfg)
        self.assertNotIn('url', cfg)

    def test_cli_writes_only_to_stdout(self):
        before = sorted(self.home.rglob('*'))
        for host, key in [('claude', 'mcpServers'), ('vscode', 'servers')]:
            result = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'MCP/client_config.py'),
                                     host, '--home', str(self.home)], cwd=self.home,
                                    capture_output=True, timeout=12, check=True)
            self.assertFalse(result.stderr)
            envelope = json.loads(result.stdout)
            self.assertEqual(list(envelope), [key])
            cfg = envelope[key]['rtthread_studio']
            self.check_launch(cfg)
            self.assertEqual(cfg['type'], 'stdio')
        self.assertEqual(before, sorted(self.home.rglob('*')))

    def test_codex_timeouts(self):
        text = client_config.render('codex', self.home)
        self.assertEqual(text.splitlines()[0], '[mcp_servers.rtthread_studio]')
        if sys.version_info >= (3, 11):
            import tomllib
            cfg = tomllib.loads(text)['mcp_servers']['rtthread_studio']
        else:
            cfg = {k: json.loads(v) for k, v in (s.split(' = ', 1) for s in text.splitlines()[1:])}
        self.check_launch(cfg)
        self.assertEqual((cfg['startup_timeout_sec'], cfg['tool_timeout_sec']), (45, 300))

    def test_incomplete_or_relative_home(self):
        with self.assertRaises(ValueError):
            client_config.render('vscode', Path('MCP'))
        missing = self.home / 'empty'
        missing.mkdir()
        with self.assertRaises(ValueError):
            client_config.render('deepseek', missing)

    def test_example_locks(self):
        folder = ROOT / 'examples/clients'
        package = json.loads((folder / 'package.json').read_bytes())
        lock = json.loads((folder / 'package-lock.json').read_bytes())['packages']
        self.assertEqual(lock['']['dependencies'], package['dependencies'])
        self.assertTrue(package['private'])
        for module, version in package['dependencies'].items():
            row = lock['node_modules/' + module]
            self.assertEqual(row['version'], version)
            if module.startswith('@deepseek-ai/dsh-'):
                self.assertEqual(version, '0.3.0-rc.2')
        for name, row in lock.items():
            if name:
                self.assertTrue(row['resolved'].startswith('https://registry.npmjs.org/'))
                self.assertTrue(row['integrity'].startswith('sha512-'))


if __name__ == '__main__':
    unittest.main()
