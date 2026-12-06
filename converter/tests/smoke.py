#!/usr/bin/env python3
"""Smoke test: synthetic sources -> convert twice -> zero diff, gate
passes, the planted secret is absent from every training output and
present in the recovery dump. Run: python3 tests/smoke.py"""
import json, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
FAKE = 'sk-proj-SMOKEFIXTURE0000000000'

def build_fixture(root: Path):
    root.mkdir(parents=True)
    (root / 'chat.md').write_text(
        '# Export header\n\n'
        '## [2026-01-01 00:00:01 UTC] Zack\n\n'
        f'my key is {FAKE} do not lose it\n\n'
        '## [2026-01-01 00:01:01 UTC] Muse\n\n'
        'noted, redacted in outputs\n')
    (root / 'ledger.jsonl').write_text(
        json.dumps({'seq': 1, 'ts': '2026-01-01T00:00:02Z', 'chat': 'main',
                    'summary': 'did a thing', 'detail': 'it worked', 'verdict': 'proven'}) + '\n' +
        json.dumps({'seq': 2, 'ts': '2026-01-01T00:02:02Z', 'chat': 'main',
                    'summary': 'unverdicted note', 'detail': 'no verdict here', 'verdict': None}) + '\n')
    d = root / 'agent-files' / 'agent-1'
    d.mkdir(parents=True)
    (d / 'notes.txt').write_text('plain working note\n')
    (d / 'items.jsonl').write_text('{"a": 1}\n{"a": 2}\n')

def run(cfg: Path):
    r = subprocess.run([sys.executable, str(HERE / 'convert.py'), '--config', str(cfg)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    assert 'GATE PASSED' in r.stdout, r.stdout

def tree_bytes(root: Path):
    out = {}
    for p in sorted(root.rglob('*')):
        if p.is_file():
            out[str(p.relative_to(root))] = p.read_bytes()
    return out

def main():
    tmp = Path(tempfile.mkdtemp(prefix='converter-smoke-'))
    src = tmp / 'src'
    build_fixture(src)
    out = tmp / 'out'
    cfg = {'base_dir': str(src), 'output_dir': str(out),
           'recovery_dump': 'recovery-secrets.jsonl',
           'sources': [
               {'name': 'chat', 'type': 'markdown-chat',
                'files': [{'path': 'chat.md', 'format': 'muse', 'precleaned': False, 'session': 'main'}]},
               {'name': 'ledger', 'type': 'jsonl-records', 'files': [{'path': 'ledger.jsonl'}],
                'text_fields': ['summary', 'detail'], 'label_field': 'verdict',
                'label_kind': 'ledger_verdict', 'label_source': 'ledger entry verdict field',
                'ts_field': 'ts', 'session_field': 'chat'},
               {'name': 'workdir', 'type': 'workdir-files', 'dir': 'agent-files',
                'exts': ['.json', '.jsonl', '.txt', '.log', '.md']}],
           'exclusions': []}
    cp = tmp / 'cfg.json'
    cp.write_text(json.dumps(cfg))
    trees = []
    for _ in (1, 2):                       # same config, same output dir: idempotency + determinism
        run(cp)
        trees.append(tree_bytes(out))
    assert trees[0].keys() == trees[1].keys(), 'output file sets differ between runs'
    diffs = [k for k in trees[0] if trees[0][k] != trees[1][k]]
    assert not diffs, f'non-deterministic outputs: {diffs}'
    blob = b'\n'.join(v for k, v in trees[0].items() if k != 'recovery-secrets.jsonl')
    assert FAKE.encode() not in blob, 'secret leaked into training outputs'
    assert FAKE.encode() in trees[0]['recovery-secrets.jsonl'], 'secret missing from recovery dump'
    man = json.loads(trees[0]['manifest.json'])
    assert man['totals']['rows_stored'] == 7, man['totals']          # 2 chat + 2 ledger + 1 file record + 2 jsonl lines
    print('SMOKE PASS: deterministic double-run, gate green, secret captured to dump only')

if __name__ == '__main__':
    main()
