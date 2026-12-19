"""Offline PF9 trace check. No project execution or file accesses inferred from JSON.

Example: python verify_trace.py --trace studio_trace.json --csv scope.csv
  --project RTT_DoubleFlash --elf-sha256 HEX_DIGEST --pattern 250,250,250,1250
Each duration is in guest ticks, beginning at the LOW (LED on) edge.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import sys

FIELDS = 'host_ms tick pf9 output_mode auto flips sent received gaps errors'.split()


def unwrap_trace(info):
    """Accept a raw MCP result or a successful response from either CLI."""
    if not isinstance(info, dict):
        raise ValueError('Expected a JSON object for the trace')
    if 'result' in info or 'results' in info:
        if info.get('ok') is not True or ('result' in info and 'results' in info):
            raise ValueError('Unsuccessful or ambiguous MCP response')
        if 'result' in info:
            if info.get('tool') != 'studio_trace':
                raise ValueError('Expected a studio_trace response')
            info = info['result']
        else:
            group = info['results']
            info = group.get('studio_trace') if isinstance(group, dict) else None
    if not isinstance(info, dict) or info.get('ok') is not True or info.get('simulation_only') is not True:
        raise ValueError('A successful QEMU studio_trace capture is required')
    return info


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def contents(path):
    with Path(path).open('rb') as f:
        data = f.read(1024 * 1024 + 1)
    require(len(data) <= 1024 * 1024, 'File exceeds the 1 MiB trace limit')
    return data


def parse_pattern(text):
    require(re.fullmatch(r'[1-9][0-9]{0,6}(?:,[1-9][0-9]{0,6}){1,31}', text),
            'Use 2 to 32 positive durations, comma-separated, in RT-Thread ticks')
    result = list(map(int, text.split(',')))
    require(len(result) % 2 == 0, 'The pattern must end with a HIGH interval')
    return result


def parse_rows(data, digest):
    reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
    require(reader.fieldnames == FIELDS + ['elf_sha256'], 'Unexpected CSV columns')
    rows = []
    for line, r in enumerate(reader, 2):
        require(len(rows) < 240 and None not in r, 'Unexpected trace width or length')
        require(r['elf_sha256'] == digest, 'ELF digest mismatch on CSV line %d' % line)
        require(all(re.fullmatch(r'[0-9]{1,10}', r[n] or '') for n in FIELDS),
                'Expected unsigned integer on CSV line %d' % line)
        row = {key: int(r[key]) for key in FIELDS}
        require(max(row.values()) < 2**32 and row['pf9'] in (0, 1), 'Bad counters or GPIO level')
        require(row['output_mode'] == row['auto'] == 1, 'PF9 left automatic output mode')
        require(row['errors'] == row['gaps'] == 0, 'Queue gap or error')
        rows.append(row)
    return rows


def bounds(a, b):
    low = b['after_tick'] - a['by_tick']
    high = b['by_tick'] - a['after_tick']
    return {'min': low, 'max': high, 'mid': (low + high) / 2}


def analyze(trace, data, project, digest, pattern, slack=4):
    digest = digest.lower()
    require(re.fullmatch('[a-f0-9]{64}', digest) and trace['elf_sha256'] == digest, 'Wrong ELF')
    require(trace['project'] == project and project, 'Wrong project')
    require(trace['ok'] is True and trace['simulation_only'] is True and
            trace['observations_passed'] is True, 'Expected a passing MCP QEMU trace')
    checks = trace.get('checks')
    require(isinstance(checks, dict) and all(checks.get(k) is True for k in
            ('clock_moves','configured','queue_advances','queue_ok','edges_observed'))
            and all(v is True for v in checks.values()), 'Incomplete or failed MCP trace checks')
    require(trace['csv_sha256'] == hashlib.sha256(data).hexdigest(), 'CSV SHA-256 mismatch')
    rows = parse_rows(data, digest)
    require(len(rows) == trace['samples'] and len(rows) >= 3, 'Wrong sample count')
    require(rows[0] == trace['first'] and rows[-1] == trace['last'], 'Metadata endpoints disagree')
    unit = trace['configured_half_period_ticks']
    require(type(unit) is int and unit > 0 and all(t % unit == 0 for t in pattern),
            'Timer period inconsistent with expected GPIO sequence')
    require(0 <= slack <= min(20, min(pattern) // 10), 'Excessive tick slack')
    queue = trace['queue_after']
    require(queue['errors'] == queue['gaps'] == 0 and queue['sent'] == queue['received']
            and queue['received'] >= rows[-1]['received'] > rows[0]['received']
            and queue['sent'] >= rows[-1]['sent'], 'Queue did not progress cleanly')

    edges, counted = [], []
    max_gap = 0
    for i, (a, b) in enumerate(zip(rows, rows[1:])):
        require(all(b[k] >= a[k] for k in ('host_ms', 'tick', 'sent', 'received', 'flips')),
                'Counters moved backward or wrapped')
        gap = b['tick'] - a['tick']
        max_gap = max(max_gap, gap)
        require(2 * gap < min(pattern), 'Undersampled trace, shorten --interval-ms and recapture')
        delta = b['flips'] - a['flips']
        require(delta <= 1, 'Missed GPIO transitions')
        if delta:
            counted.append(i)
        if b['pf9'] != a['pf9']:
            edges.append(dict(after_tick=a['tick'], by_tick=b['tick'], pf9=b['pf9'], index=i))
    require(trace['missed_flip_estimate'] == 0 and trace['changes_seen'] == len(edges)
            and len(counted) == len(edges), 'Transition counts disagree')
    # ODR and the software counter are read sequentially, sometimes across an edge.
    require(all(abs(e['index'] - i) <= 1 for e, i in zip(edges, counted)),
            'Software flips disagree with hardware edges')
    windows = [{k: v for k, v in e.items() if k != 'index'} for e in edges]
    require(windows[:15] == trace['transition_windows'], 'MCP edge windows disagree with CSV')
    n = len(pattern)
    require(len(edges) >= n + 1, 'Capture at least one complete cycle')
    # Search all possible phase rotations. The same origin, within timing uncertainty,
    # must explain every transition. Exclude partial intervals at the two trace ends.
    matches = []
    for offset in range(edges[0]['pf9'], n, 2):
        lo, hi, elapsed = -10**12, 10**12, 0
        for i, e in enumerate(edges):
            lo = max(lo, e['after_tick'] - elapsed - slack)
            hi = min(hi, e['by_tick'] - elapsed + slack)
            elapsed += pattern[(i + offset) % n]
        if lo <= hi:
            matches.append(offset)
    require(matches, 'No alignment fits all sampled transitions and expected durations')
    offset = matches[0]
    segments, periods = [], []
    for i, edge in enumerate(edges[:-1]):
        phase = (offset + i) % n
        span = bounds(edge, edges[i + 1])
        segments.append(dict(edge=i, phase=phase, pf9=edge['pf9'], target=pattern[phase], **span))
        if phase == 0 and i + n < len(edges):
            periods.append(dict(edge=i, **bounds(edge, edges[i+n])))
    require(periods, 'No complete pattern from a LOW start through the next LOW start')
    return dict(ok=True, project=project, simulation_only=True, elf_sha256=digest,
                csv_sha256=trace['csv_sha256'], samples=len(rows), span_ticks=rows[-1]['tick']-rows[0]['tick'],
                max_sample_gap=max_gap, edge_count=len(edges), pattern_ticks=pattern,
                target_period_ticks=sum(pattern), complete_cycles=len(periods), periods=periods,
                alignment_slack_ticks=slack, queue_after=queue, edges=windows, segments=segments,
                note='Guest tick estimates. Timing bounds use adjacent samples. The alignment test allows the indicated per-edge slack for sequential reads. Partial end segments are excluded.')


def main():
    ap = argparse.ArgumentParser(description='Verify a Studio MCP QEMU PF9 trace offline.', allow_abbrev=False)
    for name in ('trace', 'csv', 'project', 'elf-sha256', 'pattern'):
        ap.add_argument('--' + name, required=True)
    ap.add_argument('--slack-ticks', type=int, default=4)
    ap.add_argument('--min-cycles', type=int, default=1, help='require this many complete patterns in one capture')
    args = ap.parse_args()
    try:
        require(args.min_cycles >= 1, 'Use a positive --min-cycles')
        trace = unwrap_trace(json.loads(contents(args.trace).decode('utf-8-sig')))
        result = analyze(trace, contents(args.csv), args.project, args.elf_sha256,
                         parse_pattern(args.pattern), args.slack_ticks)
        require(result['complete_cycles'] >= args.min_cycles,
                'Only %d complete cycles observed over %d guest ticks, need %d. Capture longer.' %
                (result['complete_cycles'], result['span_ticks'], args.min_cycles))
    except (OSError, ValueError, TypeError, KeyError, IndexError, csv.Error, RecursionError) as exc:
        print(json.dumps(dict(ok=False, error=str(exc)[:400])))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
