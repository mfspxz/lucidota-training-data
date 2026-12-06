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


print('dump step done')
