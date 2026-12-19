"""Validate a trusted local Windows Studio installation. Bind only this checkout to the IDE."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LOCAL = HERE / 'studio.local.json'


def require(flag, reason):
    if not flag:
        raise ValueError(reason)


def check_template():
    idx = HERE / 'templates/queue-5.2.1.json'
    source = ast.parse((HERE/'studio_project.py').read_text(encoding='utf-8'))
    expected = [n.value.value for n in source.body if isinstance(n, ast.Assign)
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == 'INDEX_HASH'
                and isinstance(n.value, ast.Constant)]
    require(expected == [hashlib.sha256(idx.read_bytes()).hexdigest()], 'Wrong template index SHA-256.')
    base = idx.with_suffix('').resolve(strict=True)
    indexed = json.loads(idx.read_text(encoding='utf-8'))
    for rel, digest in indexed.items():
        f = (base/rel).resolve(strict=True)
        require(f.is_relative_to(base) and hashlib.sha256(f.read_bytes()).hexdigest() == digest,
                'Template mismatch: '+rel+'. Restore exact file bytes from a clean checkout.')
    return len(indexed)


def check_ide(ide):
    spec = json.loads((HERE/'tools.json').read_text(encoding='utf-8-sig'))
    tools = {k: ide / Path(spec[k]).relative_to('IDE') for k in ('make','gcc','qemu')}
    required = [ide/'studio.exe', ide/'eclipsec.exe', ide/'studio.ini', ide/'configuration/config.ini',
                ide/'configuration/org.eclipse.equinox.simpleconfigurator/bundles.info', ide/'jre/bin/java.exe',
                *tools.values(), *(tools['gcc'].with_name('arm-none-eabi-'+n+'.exe')
                                  for n in ('gdb','nm','addr2line','objcopy','size','objdump'))]
    for exe in required:
        require(exe.is_file() and exe.resolve().is_relative_to(ide), 'Missing or external Studio file: '+str(exe))
    require(any((ide/'plugins').glob('org.eclipse.cdt.managedbuilder.core_*')), 'Missing Studio CDT plugin.')
    require(len(list((ide/'plugins').glob('org.rt-thread.studio.serial.putty_*/Firebird/DIAGNOSIS.FDB')))==1,
            'Expected one Studio serial plugin diagnostic database.')


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--ide', type=Path, required=True, help='absolute path containing studio.exe and eclipsec.exe')
    parser.add_argument('--check-only', action='store_true', help='inspect files without writing local settings')
    opt = parser.parse_args()
    require(os.name == 'nt' and sys.version_info >= (3, 12), 'Use Windows and Python 3.12+ (tested on 3.13).')
    require(opt.ide.is_absolute() and not opt.ide.drive.startswith('\\\\'), 'Use an absolute local IDE directory.')
    ide = opt.ide.resolve(strict=True)
    require(not ide.drive.startswith('\\\\'), 'Network IDE directories are not supported.')
    check_ide(ide)
    count = check_template()
    data = {'ide': str(ide)}
    if LOCAL.exists():
        require(not LOCAL.is_symlink() and json.loads(LOCAL.read_text(encoding='utf-8-sig')) == data,
                'This copy is already bound to a different path. Review MCP/studio.local.json.')
    dirs = (ROOT/'Projects', ROOT/'Workspace', HERE/'state', HERE/'logs', HERE/'exports')
    for folder in dirs:
        require(not (folder.is_symlink() or folder.is_junction()) and (not folder.exists() or folder.is_dir()),
                'Expected an ordinary directory: '+str(folder))
    if not opt.check_only:
        for folder in dirs:
            folder.mkdir(exist_ok=True)
        if not LOCAL.exists():
            with LOCAL.open('x',encoding='utf-8') as dest:
                json.dump(data,dest,indent=2)
                dest.write('\n')
    print(json.dumps({'ok':True,'check_only':opt.check_only,'template_files':count,
                      'configured':LOCAL.exists(),'projects':str(ROOT/'Projects')}))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'ok':False, 'error':str(exc)[:290]}))
        raise SystemExit(1)
