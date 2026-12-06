#!/usr/bin/env python3
"""emit_adaption.py — build the Adaption SFT + DPO dataset products from
the estate training converter's outputs. Deterministic: same converter
outputs -> byte-identical products. Standard library only. No network,
no model calls, no training.

Inputs (all produced by converter/convert.py):
  ../examples/<family>.jsonl   labelled DSPy Examples with splits
  ../manifest.json             converter manifest (holdout seals)
  ../training.sqlite           records + labels (register pair mining)

Products (this directory):
  sft.jsonl   {"messages":[...]} chat format, train+calibration splits
  dpo.jsonl   {"prompt","chosen","rejected"} verdict-joined pairs only
  MANIFEST.json  counts, hashes, split accounting, pair provenance

Rules:
  - Sealed holdout examples NEVER enter either product. Each family's
    holdout id-list hash is re-verified against the converter manifest
    before anything is emitted; a mismatch aborts the emit.
  - SFT behaviour families (agent-tasks, cy-traces, nim-calls) include
    only success-labelled examples; classification families
    (pain-disposition, fix-episodes, receipts) include every labelled
    example. The per-family rule + counts land in MANIFEST.json.
  - DPO pairs are built ONLY where both sides are real artifacts from
    the same record family: same-prompt agent-task spawns with opposite
    terminal verdicts, same-challenge cy trajectories with/without the
    flag, register supersede chains with exactly one claim per side,
    and git defect->fix file pairs from the SkidZ v19 fix commit.
    Nothing is synthesized; a family with no real pairs yields zero.
"""
import hashlib, json, sqlite3, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TD = HERE.parent

def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True)

def sha_text(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()

def split_for(example_id):
    b = int(example_id[:8], 16) % 10
    return 'train' if b <= 6 else 'calibration' if b <= 8 else 'holdout'

def load_examples():
    fams = {}
    for p in sorted((TD / 'examples').glob('*.jsonl')):
        rows = [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]
        fams[p.stem] = rows
    return fams

def verify_holdout_seals(fams, manifest):
    """Recompute each family's holdout seal; abort on mismatch."""
    for fam, rows in fams.items():
        hold = sorted(e['example_id'] for e in rows if e['split'] == 'holdout')
        seal = sha_text('\n'.join(hold))
        want = manifest['examples'].get(fam, {}).get('holdout_sha256')
        if want is not None and seal != want:
            print(f'HOLDOUT SEAL MISMATCH for {fam}: {seal} != {want}', file=sys.stderr)
            sys.exit(1)
    return True

# ---------------------------------------------------------------- SFT
SFT_POSITIVE = {   # behaviour families: success labels only
    'agent-tasks': {'completed'},
    'cy-traces': {'flag_captured'},
    'nim-calls': {'success', 'completed', 'ok', 'done'},
}
SFT_ALL_LABELLED = {'pain-disposition', 'fix-episodes', 'receipts'}

def build_sft(fams):
    out, stats = [], {}
    for fam in sorted(fams):
        st = {'in': len(fams[fam]), 'emitted': 0, 'holdout_excluded': 0,
              'label_excluded': 0, 'empty_excluded': 0, 'by_split': {}}
        for e in fams[fam]:
            if e['split'] == 'holdout':
                st['holdout_excluded'] += 1
                continue
            if fam in SFT_POSITIVE and e.get('label') not in SFT_POSITIVE[fam]:
                st['label_excluded'] += 1
                continue
            if fam not in SFT_POSITIVE and fam not in SFT_ALL_LABELLED:
                st['label_excluded'] += 1
                continue
            inp, outp = (e.get('input') or '').strip(), (e.get('output') or '').strip()
            if not inp or not outp:
                st['empty_excluded'] += 1
                continue
            out.append({'messages': [{'role': 'user', 'content': e['input']},
                                     {'role': 'assistant', 'content': e['output']}],
                        '_id': e['example_id'], '_split': e['split'], '_family': fam})
            st['emitted'] += 1
            st['by_split'][e['split']] = st['by_split'].get(e['split'], 0) + 1
        stats[fam] = st
    out.sort(key=lambda r: r['_id'])
    return out, stats

# ---------------------------------------------------------------- DPO
def pair(prompt, chosen, rejected, family, key):
    pid = sha_text(canon({'family': family, 'key': key, 'prompt': prompt,
                          'chosen': chosen, 'rejected': rejected}))
    return {'prompt': prompt, 'chosen': chosen, 'rejected': rejected,
            '_id': pid, '_split': split_for(pid), '_family': family}

def pairs_agent_tasks(fams):
    """Same prompt attempted more than once: a completed spawn's final
    text is chosen, a non-completed spawn's final text is rejected.
    Both sides are real runtime records (500-char export previews)."""
    from collections import defaultdict
    by_prompt = defaultdict(list)
    for e in fams.get('agent-tasks', []):
        by_prompt[e['input']].append(e)
    out = []
    for prompt, rows in by_prompt.items():
        good = [r for r in rows if r.get('label') == 'completed' and (r.get('output') or '').strip()]
        bad = [r for r in rows if r.get('label') not in ('completed', None) and (r.get('output') or '').strip()]
        for g in good:
            for b in bad:
                if g['output'] != b['output']:
                    out.append(pair(prompt, g['output'], b['output'],
                                    'agent-tasks', g['source_ref'] + '|' + b['source_ref']))
    return out

def pairs_cy(fams):
    """Same challenge (same input): flag-captured trajectory's final
    assistant text chosen, no-flag trajectory's rejected."""
    from collections import defaultdict
    by_input = defaultdict(list)
    for e in fams.get('cy-traces', []):
        by_input[e['input']].append(e)
    out = []
    for inp, rows in by_input.items():
        good = [r for r in rows if r.get('label') == 'flag_captured' and (r.get('output') or '').strip()]
        bad = [r for r in rows if r.get('label') == 'no_flag' and (r.get('output') or '').strip()]
        for g in good:
            for b in bad:
                if g['output'] != b['output']:
                    out.append(pair(inp, g['output'], b['output'],
                                    'cy-traces', g['source_ref'] + '|' + b['source_ref']))
    return out

def pairs_register():
    """Supersede chains in the REA register: a superseded row and its
    superseding row on the same target, exactly one claim each ->
    chosen = superseding row's claim, rejected = superseded row's."""
    db = TD / 'training.sqlite'
    if not db.exists():
        return []
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    rows = {}
    for (text,) in con.execute("SELECT text FROM records WHERE source='rea-register'"):
        try:
            r = json.loads(text)
        except Exception:
            continue
        f = r.get('fields') or {}
        if f.get('id'):
            rows[f['id']] = f
    con.close()
    out = []
    for fid, f in rows.items():
        for old_id in (f.get('supersedes') or []):
            old = rows.get(old_id)
            if not old or old.get('target') != f.get('target'):
                continue
            nc, oc = f.get('claims') or [], old.get('claims') or []
            if len(nc) != 1 or len(oc) != 1:
                continue
            chosen, rejected = nc[0].get('claim', ''), oc[0].get('claim', '')
            if chosen and rejected and chosen != rejected:
                out.append(pair(f"State the current verified finding on: {f.get('target')}",
                                chosen, rejected, 'rea-register', f'{old_id}->{fid}'))
    return out

def pairs_skidz_fix():
    """Git defect->fix pairs: files changed by the SkidZ v19 minimap/scale
    fix commit in the release worktree. chosen = post-fix content,
    rejected = pre-fix content, prompt names the defect report."""
    repo = Path.home() / 'workspace' / 'skidz-release-v16'
    fix = '0e9a9902'
    try:
        files = subprocess.run(['git', '-C', str(repo), 'diff', '--name-only', f'{fix}^', fix],
                               capture_output=True, text=True, timeout=60).stdout.split()
    except Exception:
        return []
    out = []
    for rel in files:
        if not rel.endswith(('.js', '.css', '.html')):
            continue
        before = subprocess.run(['git', '-C', str(repo), 'show', f'{fix}^:{rel}'],
                                capture_output=True, text=True, timeout=60).stdout
        after = subprocess.run(['git', '-C', str(repo), 'show', f'{fix}:{rel}'],
                               capture_output=True, text=True, timeout=60).stdout
        if before and after and before != after and len(after) < 60000:
            out.append(pair(
                f'Fix the defects documented in release/DEFECT-FIX-MINIMAP-SCALE.md '
                f'(minimap did not track the player; entity sizes off-canon) in {rel}. '
                f'State the corrected file content.',
                after, before, 'skidz-defect-fix', f'{fix}:{rel}'))
    return out

def build_dpo(fams):
    all_pairs, stats = [], {}
    for name, rows in [('agent-tasks', pairs_agent_tasks(fams)),
                       ('cy-traces', pairs_cy(fams)),
                       ('rea-register', pairs_register()),
                       ('skidz-defect-fix', pairs_skidz_fix())]:
        kept = [p for p in rows if p['_split'] != 'holdout']
        stats[name] = {'pairs_found': len(rows), 'emitted': len(kept),
                       'holdout_excluded': len(rows) - len(kept),
                       'by_split': {}}
        for p in kept:
            stats[name]['by_split'][p['_split']] = stats[name]['by_split'].get(p['_split'], 0) + 1
        all_pairs += kept
    all_pairs.sort(key=lambda r: r['_id'])
    return all_pairs, stats

# ---------------------------------------------------------------- main
def write_jsonl(path, rows, keys):
    with open(path, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(canon({k: r[k] for k in keys}) + '\n')

def file_stat(p):
    data = p.read_bytes()
    return {'file': p.name, 'lines': data.count(b'\n'), 'bytes': len(data),
            'sha256': hashlib.sha256(data).hexdigest()}

def main():
    manifest = json.loads((TD / 'manifest.json').read_text(encoding='utf-8'))
    fams = load_examples()
    verify_holdout_seals(fams, manifest)
    sft, sft_stats = build_sft(fams)
    dpo, dpo_stats = build_dpo(fams)
    write_jsonl(HERE / 'sft.jsonl', sft, ['messages'])
    write_jsonl(HERE / 'dpo.jsonl', dpo, ['prompt', 'chosen', 'rejected'])
    out_manifest = {
        'emitter': 'emit_adaption.py 1.0',
        'converter_config_sha256': manifest['config_sha256'],
        'converter_totals': manifest['totals'],
        'holdout_seals_verified': True,
        'sft': {**file_stat(HERE / 'sft.jsonl'), 'families': sft_stats},
        'dpo': {**file_stat(HERE / 'dpo.jsonl'), 'families': dpo_stats},
        'split_rule': 'converter rule: sha256(example_id) mod 10 -> 0-6 train, 7-8 calibration(dev), 9 holdout (excluded here, seals verified)',
    }
    (HERE / 'MANIFEST.json').write_text(canon(out_manifest) + '\n', encoding='utf-8')
    print(f"SFT {out_manifest['sft']['lines']} lines; DPO {out_manifest['dpo']['lines']} pairs")

if __name__ == '__main__':
    main()
