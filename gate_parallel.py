#!/usr/bin/env python3
"""gate_parallel.py — the converter's GATE, parallelized without
changing its semantics. The converter's gate is a per-line, per-pattern
findall count summed over a fixed file list; counts are additive over
files and lines, so sharding the identical patterns over the identical
bytes and summing yields the identical totals. The single-process gate
measured ~0.6 MB/s on the 2.65 GB dump under load (ETA >1 h); this runs
6 worker processes. Writes gate-report.txt in the converter's format,
then the salvage manifest (same code as salvage_finalize.py step 3).
Exits non-zero on any hit.
"""
import importlib.util, json, re, sqlite3, subprocess, sys
from multiprocessing import Pool
from pathlib import Path

TD = Path('/home/hatch/workspace/training-data')
spec = importlib.util.spec_from_file_location('conv', TD / 'converter' / 'convert.py')
conv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(conv)
canon, sha_text, sha_file = conv.canon, conv.sha_text, conv.sha_file

def count_file(path):
    per = [0] * len(conv.GATE_COMPILED)
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            for i, rx in enumerate(conv.GATE_COMPILED):
                per[i] += len(rx.findall(line))
    return per

def main():
    db_path = TD / 'training.sqlite'
    dump_sql = TD / 'training.dump.sql'
    # shard the dump by lines (split -n l/6 preserves whole lines)
    shard_dir = TD / 'gate-shards'
    shard_dir.mkdir(exist_ok=True)
    for old in shard_dir.glob('dump-*'):
        old.unlink()
    subprocess.run(['split', '-n', 'l/6', str(dump_sql), str(shard_dir / 'dump-')],
                   check=True)
    targets = []
    clean = TD / 'clean'
    if clean.exists():
        targets += [str(p) for p in sorted(clean.rglob('*')) if p.is_file()]
    ex_dir = TD / 'examples'
    targets += [str(p) for p in sorted(ex_dir.glob('*.jsonl'))]
    targets += [str(p) for p in sorted(shard_dir.glob('dump-*'))]
    print(f'gate targets: {len(targets)} files/shards', flush=True)
    per_pattern = [0] * len(conv.GATE_COMPILED)
    with Pool(6) as pool:
        for per in pool.imap_unordered(count_file, targets, chunksize=1):
            for i, n in enumerate(per):
                per_pattern[i] += n
    total_hits = sum(per_pattern)
    with open(TD / 'gate-report.txt', 'w', encoding='utf-8') as f:
        for pat, n in zip(conv.GATE_PATTERNS, per_pattern):
            f.write(f'pattern_hits\t{n}\t{pat}\n')
        f.write(f'TOTAL_CREDENTIAL_SHAPE_HITS\t{total_hits}\n')
        f.write('EXCLUDED_FROM_SWEEP\trecovery-secrets.local.jsonl (recovery dump: the capture channel itself)\n')
    print(f'GATE: {total_hits} hits', flush=True)
    if total_hits:
        print('GATE FAILED', file=sys.stderr)
        sys.exit(1)

    # ---- manifest (identical to salvage_finalize.py step 3)
    con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    totals = {'rows_stored': con.execute('SELECT COUNT(*) FROM records').fetchone()[0],
              'labels': con.execute('SELECT COUNT(*) FROM labels').fetchone()[0],
              'labelled_rows': con.execute('SELECT COUNT(DISTINCT row_id) FROM labels').fetchone()[0]}
    con.close()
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
        'converter': 'estate-training-converter 1.0 (finalization salvaged after VACUUM abort: transient disk-full; gate executed by gate_parallel.py — converter patterns and report format, counts sharded over identical bytes and summed; per-source files_seen/read tables not reconstructed)',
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
         'disk-full. Finalization (dump, GATE, manifest) was completed by salvage tooling',
         'using the converter\'s own gate patterns and formats (gate counts sharded over',
         'identical bytes and summed — same totals, parallel wall-clock). Per-source',
         'files_seen/read tables died with the converter process and are not reconstructed;',
         'per-source stored counts below are parsed from refresh-run2.log.', '',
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
    print(f"MANIFEST written: {manifest['totals']['examples_total']} examples, {len(src_stored)} sources")

if __name__ == '__main__':
    main()
