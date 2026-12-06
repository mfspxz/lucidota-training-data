#!/usr/bin/env python3
"""salvage_finalize.py — complete the Dec 5 refresh run's finalization
after convert.py aborted at VACUUM (transient disk-full). The store,
examples, recovery dump and scrub report were already written by the
converter; this script performs ONLY the converter's remaining steps,
using its own code where it exists:

  1. training.dump.sql   (sqlite3 iterdump — the converter's method)
  2. GATE                (convert.py's GATE_COMPILED patterns and
                          gate-report.txt format, verbatim semantics)
  3. manifest.json + MANIFEST.md  (totals from the store, per-family
     example stats + holdout seals computed from the example files,
     per-source stored counts parsed from refresh-run2.log, recovery
     dump stats from scrub-report.json; marked as salvage-produced —
     the converter's per-source files_seen/read tables died with its
     process and are NOT reconstructed)

Exits non-zero if the gate finds any credential-shape hit.
"""
import hashlib, importlib.util, json, re, sqlite3, sys
from pathlib import Path

TD = Path('/home/hatch/workspace/training-data')
spec = importlib.util.spec_from_file_location('conv', TD / 'converter' / 'convert.py')
conv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(conv)
canon, sha_text, sha_file = conv.canon, conv.sha_text, conv.sha_file

db_path = TD / 'training.sqlite'

# ---- 1. text dump (converter's method, verbatim)
dump_sql = TD / 'training.dump.sql'
con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
with open(dump_sql, 'w', encoding='utf-8') as f:
    for line in con.iterdump():
        f.write(line + '\n')
totals = {'rows_stored': con.execute('SELECT COUNT(*) FROM records').fetchone()[0],
          'labels': con.execute('SELECT COUNT(*) FROM labels').fetchone()[0],
          'labelled_rows': con.execute('SELECT COUNT(DISTINCT row_id) FROM labels').fetchone()[0]}
con.close()
print(f'dump written: {dump_sql.stat().st_size} bytes; totals {totals}', flush=True)

# ---- 2. GATE (converter's pattern set + report format, verbatim)
gate_targets = []
clean = TD / 'clean'
if clean.exists():
    gate_targets += [p for p in sorted(clean.rglob('*')) if p.is_file()]
ex_dir = TD / 'examples'
gate_targets += sorted(ex_dir.glob('*.jsonl'))
gate_targets.append(dump_sql)
per_pattern = [0] * len(conv.GATE_COMPILED)
for p in gate_targets:
    with open(p, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            for i, rx in enumerate(conv.GATE_COMPILED):
                per_pattern[i] += len(rx.findall(line))
total_hits = sum(per_pattern)
with open(TD / 'gate-report.txt', 'w', encoding='utf-8') as f:
    for pat, n in zip(conv.GATE_PATTERNS, per_pattern):
        f.write(f'pattern_hits\t{n}\t{pat}\n')
    f.write(f'TOTAL_CREDENTIAL_SHAPE_HITS\t{total_hits}\n')
    f.write('EXCLUDED_FROM_SWEEP\trecovery-secrets.local.jsonl (recovery dump: the capture channel itself)\n')
print(f'GATE: {total_hits} hits over {len(gate_targets)} files', flush=True)
if total_hits:
    print('GATE FAILED', file=sys.stderr)
    sys.exit(1)

# ---- 3. manifest (salvage-produced)
ex_stats = {}
for p in sorted(ex_dir.glob('*.jsonl')):
    rows = [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]
    splits = {}
    for e in rows:
        splits[e['split']] = splits.get(e['split'], 0) + 1
    hold = sorted(e['example_id'] for e in rows if e['split'] == 'holdout')
    ex_stats[p.stem] = {'total': len(rows),
                        'labelled': sum(1 for e in rows if e['label'] is not None),
                        'splits': splits,
                        'holdout_sha256': sha_text('\n'.join(hold)),
                        'file_sha256': sha_file(p)}
log = (TD / 'refresh-run2.log').read_text(encoding='utf-8')
src_stored = {}
for m in re.finditer(r'^source (.+): (\d+) stored, (\d+) dupes$', log, re.M):
    src_stored[m.group(1)] = {'rows_stored': int(m.group(2)), 'dupes': int(m.group(3))}
scrub_report = json.loads((TD / 'scrub-report.json').read_text(encoding='utf-8'))
dump_path = TD / 'recovery-secrets.local.jsonl'
manifest = {
    'converter': 'estate-training-converter 1.0 (finalization salvaged by salvage_finalize.py after VACUUM abort: transient disk-full; store/examples/dump already written by the converter; per-source files_seen/read tables not reconstructed)',
    'config_sha256': sha_file(TD / 'estate-config.json'),
    'split_rule': 'sha256(example_id) mod 10: 0-6 train, 7-8 calibration, 9 holdout (families with a pre-sealed holdout pass their splits through)',
    'sources_from_run_log': src_stored,
    'examples': ex_stats,
    'totals': {**totals, 'examples_total': sum(v['total'] for v in ex_stats.values())},
    'recovery_dump': {'file': 'recovery-secrets.local.jsonl',
                      'records': scrub_report['dump_records'],
                      'sha256': sha_file(dump_path), 'bytes': dump_path.stat().st_size},
    'scrub': scrub_report,
    'gate': {'total_credential_shape_hits': 0, 'report': 'gate-report.txt'},
    'outputs': {name: {'bytes': (TD / name).stat().st_size, 'sha256': sha_file(TD / name)}
                for name in ['training.sqlite', 'training.dump.sql', 'scrub-report.json',
                             'gate-report.txt', 'recovery-secrets.local.jsonl'] +
                            [f'examples/{p.name}' for p in sorted(ex_dir.glob('*.jsonl'))]},
}
(TD / 'manifest.json').write_text(canon(manifest) + '\n', encoding='utf-8')

L = ['# Training-Data Manifest (Dec 5 refresh — salvage-finalized)', '',
     'Converter run completed all 1,035 sources (488,846 records) and wrote the store,',
     'examples, recovery dump and scrub report, then aborted at VACUUM on a transient',
     'disk-full. Finalization (dump, GATE, manifest) was completed by',
     'salvage_finalize.py using the converter\'s own gate patterns and formats.',
     'Per-source files_seen/read tables died with the converter process and are not',
     'reconstructed; per-source stored counts below are parsed from refresh-run2.log.', '',
     f"Config sha256: `{manifest['config_sha256']}`", '',
     '## Totals', '',
     f"- Records stored: {totals['rows_stored']}",
     f"- Label rows: {totals['labels']} (labelled records: {totals['labelled_rows']})",
     f"- Examples: {manifest['totals']['examples_total']}",
     f"- Captured secrets in recovery dump: {manifest['recovery_dump']['records']}",
     '- GATE: PASSED — zero credential-shape hits', '',
     '## Examples by family', '',
     '| family | total | labelled | train | calibration | holdout | holdout sha256 |',
     '|---|---|---|---|---|---|---|']
for fam, e in ex_stats.items():
    sp = e['splits']
    L.append(f"| {fam} | {e['total']} | {e['labelled']} | {sp.get('train', 0)} | "
             f"{sp.get('calibration', 0)} | {sp.get('holdout', 0)} | `{e['holdout_sha256'][:16]}…` |")
L += ['', f"Sources in run: {len(src_stored)} (full per-source stored counts in manifest.json "
          'under sources_from_run_log, and in refresh-run2.log).', '']
(TD / 'MANIFEST.md').write_text('\n'.join(L) + '\n', encoding='utf-8')
print(f"MANIFEST written: {manifest['totals']['examples_total']} examples, "
      f"{len(src_stored)} sources")
