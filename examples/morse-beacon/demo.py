"""Replay the recorded Morse beacon offline, or create and verify a new Studio QEMU project."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPTS = ROOT / 'skills/rt-thread-studio/scripts'
BRIDGE = SCRIPTS / 'studio_mcp.py'
CHECKER = SCRIPTS / 'verify_trace.py'
PATTERN = '600,200,200,200,600,1400'
DRIVER = 'applications/led_pf9.c'
TEMPLATE = 'c603a85c22f4380caf66faf8c9cfcf99a96fa74c3a4f758121c9fd93ad5e8a12'


def require(value, reason):
    if not value:
        raise ValueError(reason)


def invoke(script, args, payload=None, timeout=90):
    command = [sys.executable, '-I', '-B', str(script), *args]
    data = json.dumps(payload, ensure_ascii=True).encode('ascii') if payload is not None else None
    proc = subprocess.run(command, input=data, capture_output=True, timeout=timeout)
    if not proc.stdout:
        raise RuntimeError('No response from '+script.name+': '+proc.stderr.decode('utf-8','replace')[:220])
    result = json.loads(proc.stdout)
    if proc.returncode or not result.get('ok'):
        row = result.get('result') or {}
        detail = result.get('error') or result.get('errors') or row.get('next_step') or row.get('reason')
        raise RuntimeError(str(detail or 'Check the tool status and build log.')[:600])
    return result


def check(path, csv, name, digest, cycles):
    result = invoke(CHECKER, ['--trace',str(path),'--csv',str(csv),'--project',name,
                      '--elf-sha256',digest,'--pattern',PATTERN,'--slack-ticks','0',
                      '--min-cycles',str(cycles)])
    keys = ['samples','span_ticks','max_sample_gap','edge_count','complete_cycles','target_period_ticks']
    return {k:result[k] for k in keys}


def replay(cycles):
    meta = json.loads((HERE/'expected.json').read_bytes())
    require(hashlib.sha256((HERE/'led_pf9.c').read_bytes()).hexdigest()==meta['driver_sha256'],
            'Check the driver SHA-256 and line endings.')
    timing = check(HERE/'trace.json', HERE/'scope.csv', meta['project'], meta['elf_sha256'], cycles)
    for field in ('samples','span_ticks','max_sample_gap','edge_count','complete_cycles'):
        require(timing[field]==meta['capture'][field], 'Fixture mismatch in '+field)
    return dict(ok=True, mode='offline', project=meta['project'], simulation_only=True, timing=timing)


def create(name, apply, cycles):
    """Always target the MCP in this checkout. Existing projects are deliberately refused."""
    require(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{1,39}',name), 'Choose a new ASCII project name.')
    home = ROOT / 'MCP'
    def bridge(args, payload=None):
        return invoke(BRIDGE, ['--home',str(home),'--timeout','420',*args], payload, timeout=445)
    def call(tool, **params):
        args = ['call',tool,'--json-file','-']
        if tool != 'studio_create_project':
            args.extend(['--project',name])
        out = bridge(args, params)['result']
        require(out.get('project')==name, 'Wrong response project for '+tool)
        return out
    def source(expected):
        return bridge(['read','--project',name,'--path',DRIVER,'--expect-sha256',expected])['result']
    def status(msg):
        print(msg, file=sys.stderr, flush=True)

    status('Checking Studio and listing projects.')
    probe = bridge(['discover','studio_create_project','studio_edit_source','studio_verify',
                    'studio_read_source','studio_trace','studio_report','studio_results'])
    studio = probe['results']['studio_status']
    ready = studio.get('ready', {}).get('qemu') is True
    projects = probe['results']['studio_projects']
    dest = ROOT/'Projects'/name
    require(Path(projects['projects_root']).resolve()==dest.parent.resolve(), 'Unexpected project root.')
    require(not dest.exists() and all(r['name'].casefold()!=name.casefold() for r in projects['projects']),
            'Use a fresh name. This script never overwrites projects.')
    planned = call('studio_create_project',name=name,apply=False)
    require(planned['simulation_only'] and not planned['applied'] and Path(planned['path'])==dest,
            'Unexpected project preview.')
    if not apply:
        return dict(ok=True,mode='preview',project=name,applied=False,path=str(dest),
                    qemu_ready=ready,build_workspace_active=studio.get('build_workspace_active'))
    require(ready, 'QEMU is not ready. Check studio_environment for STM32F407ZG, target=qemu, with_sdk=false.')
    require(studio.get('build_workspace_active') is False, 'Check the build workspace before creating this demo.')
    status('Creating the new simulation project '+name+'.')
    created = call('studio_create_project',name=name,apply=True)
    require(created['applied'] and created['simulation_only'] and Path(created['path'])==dest, 'Creation failed.')
    old = source(TEMPLATE)
    new = (HERE/'led_pf9.c').read_text(encoding='utf-8')
    patch = dict(path=DRIVER,expected_sha256=old['sha256'],old_text=old['text'],new_text=new)
    proposed = call('studio_edit_source',**patch,apply=False)
    require(not proposed['applied'] and proposed['diff'] and not proposed['diff_truncated']
            and proposed['before']==TEMPLATE, 'Review the source preview manually.')
    written = call('studio_edit_source',**patch,apply=True)
    require(written['applied'] and written['sha256']==proposed['sha256'], 'Unexpected saved revision.')
    require(source(proposed['sha256'])['text']==new, 'Saved text differs from requested text.')
    status('Running a clean build, link audit and two QEMU tests. This can take several minutes.')
    verify = call('studio_verify',rebuild=True,report=False)
    proof = call('studio_results')
    digest = verify['elf_sha256']
    require(verify['stage']=='complete' and verify['same_binary'] and verify['build_audit']['clean']
            and verify['passed']==verify['total'] and proof['current_build'] and proof['all_passed']
            and proof['elf_sha256']==digest, 'The built image and the two tests do not agree.')
    status('Sampling PF9 in a fresh QEMU instance. No GUI or physical board is used.')
    trace = call('studio_trace',duration_ms=11980,interval_ms=50)
    report = call('studio_report',capture=False)
    require(trace['elf_sha256']==report['elf_sha256']==digest and trace['csv_sha256']==report['sha256']['scope.csv']
            and not report['fresh_trace'], 'The report does not match the capture.')
    trace_path = home/'logs/projects'/name/'scope.json'
    require(json.loads(trace_path.read_bytes())==trace, 'Unexpected trace metadata in the log folder.')
    html = Path(report['html']).resolve(strict=True)
    csv = Path(report['csv']).resolve(strict=True)
    exports = (home/'exports/reports'/name).resolve(strict=True)
    require(exports in html.parents and csv.parent==html.parent
            and hashlib.sha256(html.read_bytes()).hexdigest()==report['sha256']['report.html'],
            'Unexpected report output.')
    timing = check(trace_path,csv,name,digest,cycles)
    return dict(ok=True, mode='built', simulation_only=True, project=name, path=str(dest),
                build=verify['build']['summary'], passed=verify['passed'], total=verify['total'],
                elf_sha256=digest, timing=timing, report=str(html), trace=str(trace_path), csv=str(csv))


def main():
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('--create',metavar='NEW_NAME',help='preview a new project, or execute with --apply')
    parser.add_argument('--apply',action='store_true',help='create, edit, build, test and sample the new project')
    parser.add_argument('--min-cycles',type=int,default=1,help='minimum complete K cycles in one capture')
    args=parser.parse_args()
    if args.apply and not args.create:
        parser.error('Use --apply only with --create NEW_NAME.')
    if args.min_cycles<1:parser.error('Use a positive cycle count.')
    try:
        result=create(args.create,args.apply,args.min_cycles) if args.create else replay(args.min_cycles)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
        result=dict(ok=False,error=str(exc)[:640])
        if args.apply:
            result['recovery']='Inspect studio_projects and studio_results for this name before retrying. A created project is preserved.'
    print(json.dumps(result,indent=2))
    return 0 if result['ok'] else 1


if __name__=='__main__':
    sys.exit(main())
