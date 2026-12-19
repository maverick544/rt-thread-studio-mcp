"""Print a local stdio entry for an MCP host. No settings are read or changed."""
import argparse
import json
from pathlib import Path
import sys


def render(host, home, *, planned=False):
    if not home.is_absolute():
        raise ValueError('Use an absolute, trusted MCP directory.')
    home = home.resolve(strict=not planned)
    python = home / '.venv' / 'Scripts' / 'python.exe'
    server = home / 'server.py'
    if not planned and not (python.is_file() and server.is_file()):
        raise ValueError('Expected server.py and .venv/Scripts/python.exe under the MCP directory.')
    args = ['-I', '-B', str(server)]
    if host == 'codex':
        # A JSON string is also a TOML basic string for these Windows paths.
        return '\n'.join([
            '[mcp_servers.rtthread_studio]',
            'command = ' + json.dumps(str(python), ensure_ascii=False),
            'args = ' + json.dumps(args, ensure_ascii=False),
            'startup_timeout_sec = 45',
            'tool_timeout_sec = 300',
        ])
    if host == 'deepseek':
        # Input for the official McpClientHost, not a desktop profile.
        config = {'serverName': 'rtthread_studio', 'transport': 'stdio',
                  'command': str(python), 'args': args, 'cwd': str(home),
                  'startupTimeoutMs': 45000, 'toolCallTimeoutMs': 300000}
        return json.dumps(config, indent=2, ensure_ascii=False)
    keys = {'claude': 'mcpServers', 'cursor': 'mcpServers', 'copilot': 'mcpServers', 'vscode': 'servers'}
    launch = {'type': 'stdio', 'command': str(python), 'args': args}
    if host == 'copilot':
        launch['tools'] = ['*']
    return json.dumps({keys[host]: {'rtthread_studio': launch}}, indent=2, ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('host', choices=['codex', 'claude', 'cursor', 'copilot', 'vscode', 'deepseek'])
    parser.add_argument('--home', type=Path, default=Path(__file__).resolve().parent,
                        help='absolute folder containing this server and its virtual environment')
    opts = parser.parse_args()
    try:
        snippet = render(opts.host, opts.home)
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    print(snippet)


if __name__ == '__main__':
    main()
