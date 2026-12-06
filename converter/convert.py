#!/usr/bin/env python3
"""estate-training-converter — deterministic training-data manufacture.

Pipeline (exactly these stages, in this order):
  1. scrub        copy/convert every configured source through the
                  credential pattern set; every captured secret value
                  is written to the recovery dump (never discarded)
  2. gate         independent residue sweep over the training outputs;
                  any credential-shape hit fails the run closed
  3. normalize    one SQLite store: records (provenance + raw hash)
                  and labels (verdict-join only)
  4. extract      DSPy Examples per signature family (JSONL)
  5. splits       train / calibration / holdout by a fixed hash rule;
                  holdouts sealed by hash in the manifest
  6. manifest     manifest.json + MANIFEST.md, content-derived only

Determinism contract: same inputs -> byte-identical outputs. Stable
ordering everywhere; stable ids are sha256 of canonical JSON; no
wall-clock value appears in any output; no randomness (the split rule
is a hash of the example id). No network, no model calls. Standard
library only. See README.md and WORKFLOW.md.
"""
import argparse, hashlib, json, re, shutil, sqlite3, sys
from pathlib import Path

# ---------------------------------------------------------------- scrub
# Pattern set: the DSPy pilot's stage-1 set (PACKAGE/scripts/01_scrub.py),
# verbatim, plus the ChatClean estate-rules shape the pilot's Python set
# lacked (hsurr: credential surrogates). Replacement is [REDACTED:<name>].
PATTERNS = [
    ('openai_key',          r'(?<![A-Za-z0-9])sk-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_-]{16,}'),
    ('github_token',        r'(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,}'),
    ('cloudflare_token',    r'cfut_[A-Za-z0-9_-]{10,}'),
    ('blinkinbox_key',      r'bb_live_[A-Za-z0-9]{8,}'),
    ('decide_key',          r'dc_live_[A-Za-z0-9]{8,}'),
    ('bearer_token',        r'Bearer\s+[A-Za-z0-9._~+/=-]{16,}'),
    ('jwt',                 r'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}'),
    ('aws_access_key',      r'AKIA[0-9A-Z]{16}'),
    ('google_api_key',      r'AIza[0-9A-Za-z_-]{30,}'),
    ('slack_token',         r'xox[baprs]-[A-Za-z0-9-]{10,}'),
    ('nvidia_key',          r'nvapi-[A-Za-z0-9_-]{16,}'),
    ('groq_key',            r'gsk_[A-Za-z0-9]{20,}'),
    ('huggingface_token',   r'hf_[A-Za-z0-9]{24,}'),
    ('sendgrid_key',        r'SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}'),
    ('credential_surrogate', r'hsurr:[A-Za-z0-9_-]{8,}'),
    # No \b anchors on the assignment patterns: compound env-style names
    # (OPENAI_API_KEY=, APP_SECRET=) put '_' before the keyword, and '_'
    # is a word char, which defeats \b. (Pilot stage-2 gate finding,
    # 2026-12-02; the two sets are kept semantically identical.)
    # The assignment patterns in the scrub set are deliberately AT LEAST
    # as wide as the gate's. Two widenings, both found by the gate on
    # real runs (2026-12-02/03): (1) the value run is any non-space run,
    # so escaped-quote forms inside JSON-embedded text are caught;
    # (2) a short value run containing a quote or backslash is also
    # caught — JSON encoding inflates such runs (a decoded password=""
    # is 3 chars; in the output file it is 5 bytes and trips the gate).
    # (3) the value run excludes only the space character, exactly
    # like the gate's [^ ] — a [^\s] run misses values followed by
    # tabs/newlines (gate hit, 2026-12-05 refresh: a 4-char value
    # after VULTR_PASSWORD= survived); and mask runs (*** / ...) are
    # redacted too — in the SQL dump an escaped newline inflates a
    # 3-char mask into a 5-char gate run (same run, README example).
    # (Pilot stage-2 doctrine: the two sets are edited together; a gate
    # hit on already-scrubbed text is a divergence bug, not a finding.)
    ('password_assignment', r'(?i)(?:password|passwd|pwd)\s*[:=]\s*(?:[^ ]{4,}|[^ ]{0,3}[\\"]+[^ ]{0,3}|[*]{3,}|[.]{3,})'),
    ('secret_assignment',   r'(?i)(?:api[_-]?key|secret|access[_-]?token|auth[_-]?token)\s*[:=]\s*[\'"]?[A-Za-z0-9._~+/=-]{8,}'),
]
COMPILED = [(n, re.compile(p)) for n, p in PATTERNS]

# Gate set: the pilot's stage-2 patterns (02_verify_scrub.sh), verbatim
# pattern text, re-implemented on Python re (the pilot used ripgrep
# PCRE2 as a second engine; here the pattern TEXT is the contract).
GATE_PATTERNS = [
    r'(?<![A-Za-z0-9])sk-(proj-|ant-|or-v1-)?[A-Za-z0-9_-]{16,}',
    r'(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}',
    r'github_pat_[A-Za-z0-9_]{22,}',
    r'cfut_[A-Za-z0-9_-]{10,}',
    r'bb_live_[A-Za-z0-9]{8,}',
    r'dc_live_[A-Za-z0-9]{8,}',
    r'Bearer +[A-Za-z0-9._~+/=-]{16,}',
    r'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}',
    r'AKIA[0-9A-Z]{16}',
    r'AIza[0-9A-Za-z_-]{30,}',
    r'xox[baprs]-[A-Za-z0-9-]{10,}',
    r'nvapi-[A-Za-z0-9_-]{16,}',
    r'gsk_[A-Za-z0-9]{20,}',
    r'hf_[A-Za-z0-9]{24,}',
    r'SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}',
    r'(?i)(password|passwd|pwd) *[:=] *[^ ]{4,}',
    r'(?i)(api[_-]?key|secret|access[_-]?token|auth[_-]?token) *[:=] *[A-Za-z0-9._~+/=-]{8,}',
]
GATE_COMPILED = [re.compile(p) for p in GATE_PATTERNS]

# ---------------------------------------------------------------- utils
def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True)

def sha_text(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()

def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

def read_text(p):
    return Path(p).read_bytes().decode('utf-8', errors='replace')

def split_for(example_id):
    """Fixed split rule: sha256(example_id) mod 10 -> 0-6 train,
    7-8 calibration, 9 holdout. No seed, no randomness."""
    b = int(example_id[:8], 16) % 10
    return 'train' if b <= 6 else 'calibration' if b <= 8 else 'holdout'

DENOTATION_RX = re.compile(r'=\$\(\s*cat\b')
# Placeholder indicators — the secret-scanning tools' own false-positive
# vocabulary (gitleaks stopwords; detect-secrets / appsec placeholder
# lists), fetched 2026-12-03. SUBSTRING set: safe anywhere in a value.
PLACEHOLDER_SUBSTRINGS = (
    'example', 'sample', 'placeholder', 'changeme', 'change-me',
    'change_me', 'dummy', 'replace-me', 'replace_me', 'replaceme',
    'todo', 'sk-test-',
)
# 'abc123' / '123456' are placeholder values only when delimited or
# whole: as bare substrings they occur inside real tokens (a Slack
# token's numeric segment, a random base62 run) and must not drop them.
DIGIT_PLACEHOLDER_RX = re.compile(r'(?<![A-Za-z0-9])(abc123|123456)(?![A-Za-z0-9])', re.I)
# GUARDED set: 'test', 'fake', 'insert' can occur inside real tokens,
# so they count only as a whole assigned value, inside an angle-bracket
# template, or in a your-...-here shape.
PLACEHOLDER_GUARDED = ('test', 'fake', 'insert')
# Whole-value defaults: low-entropy non-secrets when they ARE the value.
PLACEHOLDER_WHOLE = ('password', 'admin', 'root', 'mysecret')
BRACKET_RX = re.compile(r'<[^>]*(key|token|secret|password|insert|your|placeholder|test|fake)[^>]*>', re.I)

def _assigned_value(value):
    """The value part of a captured match: after the last '=', stripped
    of quotes/spaces. For matches without '=', the whole match."""
    tail = value.rsplit('=', 1)[-1] if '=' in value else value
    return tail.strip().strip('\'"`').strip()

def is_placeholder(value):
    """Denotations and placeholders are not secrets. A captured value
    is excluded from the recovery dump (still redacted from output)
    when it carries a placeholder indicator: a substring indicator, an
    angle-bracket template, a repeated-character value (xxxx/0000), a
    whole-value default, a guarded word in a guarded shape, or the
    =$(cat denotation — an assignment that loads a secret from a file
    ('password=$(cat /path)'), which denotes a secret without being
    one. Nothing broader: a real credential (a generated password, a
    hash-adjacent string) can legitimately contain $( or 'test' and
    must never be dropped from a recovery dump."""
    v = value.lower()
    if any(s in v for s in PLACEHOLDER_SUBSTRINGS):
        return True
    if DIGIT_PLACEHOLDER_RX.search(value):
        return True
    if DENOTATION_RX.search(value) or BRACKET_RX.search(value):
        return True
    av = _assigned_value(value)
    avl = av.lower()
    if avl in PLACEHOLDER_WHOLE or avl in PLACEHOLDER_GUARDED:
        return True
    if len(av) >= 4 and len(set(av)) == 1:
        return True
    if any(g in v for g in PLACEHOLDER_GUARDED) and ('your' in v or 'here' in v):
        return True
    return False

class Scrubber:
    """Applies PATTERNS; every captured non-placeholder value goes to
    the recovery dump records (never discarded, never logged anywhere
    else). Placeholder matches (EXAMPLE / abc123) are redacted but
    excluded from the dump."""
    def __init__(self):
        self.dump = []            # recovery records
        self.counts = {}          # source -> {pattern: n}
    def scrub(self, text, source, source_file, locator, source_ts):
        if not text:
            return text
        for name, rx in COMPILED:
            def repl(m, name=name):
                if not is_placeholder(m.group(0)):
                    self.dump.append({'value': m.group(0), 'pattern': name,
                                      'source': source, 'source_file': source_file,
                                      'locator': locator, 'source_ts': source_ts or ''})
                c = self.counts.setdefault(source, {})
                c[name] = c.get(name, 0) + 1
                return f'[REDACTED:{name}]'
            text = rx.sub(repl, text)
        return text

class Sink:
    """Collects records/labels/examples with dedupe + per-source stats."""
    def __init__(self, con, scrubber):
        self.con = con
        self.scrubber = scrubber
        self.stats = {}
        self.examples = []        # list of example dicts
        self.labelled_rows = set()
    def st(self, source):
        return self.stats.setdefault(source, {
            'files_seen': 0, 'files_read': 0, 'rows_in': 0, 'rows_stored': 0,
            'dupes': 0, 'labelled': 0, 'unreadable': [], 'notes': []})
    def record(self, source, source_id, session_id, ts, role, raw_text, label=None, source_file=''):
        st = self.st(source)
        st['rows_in'] += 1
        text = self.scrubber.scrub(raw_text, source, source_file, source_id, ts)
        row_id = sha_text(canon({'source': source, 'source_id': source_id,
                                 'session_id': session_id or '', 'ts': ts or '',
                                 'role': role or '', 'text': text}))
        cur = self.con.execute(
            'INSERT OR IGNORE INTO records VALUES (?,?,?,?,?,?,?,?)',
            (row_id, source, source_id, session_id or '', ts or '', role or '',
             text, sha_text(raw_text)))
        if cur.rowcount:
            st['rows_stored'] += 1
        else:
            st['dupes'] += 1
        if label:
            kind, value, lsrc, ev = label
            self.con.execute(
                'INSERT OR IGNORE INTO labels VALUES (?,?,?,?,?)',
                (row_id, kind, str(value), lsrc, ev))
            if row_id not in self.labelled_rows:
                self.labelled_rows.add(row_id)
                st['labelled'] += 1
        return row_id
    def example(self, family, inp, output, label, label_source, source_ref, split=None, context=None, source=None, source_file=''):
        # Examples are training outputs: their text passes the scrubber
        # here, centrally, so no adapter can leak raw text into them.
        inp = self.scrubber.scrub(inp, source or f'examples/{family}', source_file, source_ref, '')
        output = self.scrubber.scrub(output, source or f'examples/{family}', source_file, source_ref, '')
        ex = {'family': family, 'input': inp, 'output': output,
              'label': label, 'label_source': label_source, 'source_ref': source_ref}
        if context:
            ex['context'] = context
        ex['example_id'] = sha_text(canon({k: ex[k] for k in
            ('family', 'input', 'output', 'label', 'source_ref')}))
        ex['split'] = split if split else split_for(ex['example_id'])
        self.examples.append(ex)
        return ex

# ---------------------------------------------------------------- adapters
# Every adapter takes (cfg, base, sink, out_clean_dir) and yields nothing;
# it pushes into the sink. `base` resolves config-relative paths.

def ad_pilot_corpus(cfg, base, sink, clean):
    path = base / cfg['path']
    src_con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    sink.st(cfg['name'])['files_seen'] += 1
    sink.st(cfg['name'])['files_read'] += 1
    for rowid, source, session_id, ts, role, text in src_con.execute(
            'SELECT rowid, source, session_id, ts, role, text FROM messages ORDER BY source, session_id, ts, rowid'):
        sink.record(cfg['name'], f'{source}/rowid:{rowid}', session_id, ts, role, text,
                    source_file=cfg['path'])
    src_con.close()
    sink.st(cfg['name'])['notes'].append(
        'rows migrated from the pilot corpus store (already ChatClean/scrub-gated '
        'by the pilot); re-scrubbed here under the merged pattern set')

MUSE_HDR = re.compile(r'^## \[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC\] (.+)$', re.M)
PAGE_HDR = re.compile(r'^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) [A-Z]{2,5} — (.+)$', re.M)

def _parse_md(text, fmt, source, session, sink, source_file=''):
    hdr = MUSE_HDR if fmt == 'muse' else PAGE_HDR
    parts = hdr.split(text)
    for i in range(1, len(parts) - 2, 3):
        ts, name, body = parts[i], parts[i + 1].strip(), parts[i + 2].strip()
        if not body:
            continue
        role = 'user' if name in ('Zack', 'User') else 'assistant' if name in ('Muse', 'Assistant') else name.lower()
        sink.record(source, f'msg#{i // 3}', session, ts.replace(' ', 'T'), role, body,
                    source_file=source_file)

def ad_markdown_chat(cfg, base, sink, clean):
    st = sink.st(cfg['name'])
    specs = list(cfg.get('files', []))
    if cfg.get('dir'):
        root = base / cfg['dir']
        for p in sorted(root.rglob('*.md')):
            specs.append({'path': str(p.relative_to(base)), 'format': cfg.get('format', 'page'),
                          'precleaned': cfg.get('precleaned', False),
                          'session': str(p.relative_to(root).with_suffix(''))})
    for spec in specs:
        p = base / spec['path']
        st['files_seen'] += 1
        if not p.exists():
            st['unreadable'].append({'file': spec['path'], 'reason': 'not present'})
            continue
        raw = read_text(p)
        st['files_read'] += 1
        if not spec.get('precleaned'):
            out = clean / cfg['name'] / p.name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(sink.scrubber.scrub(raw, cfg['name'], spec['path'], 'file', ''), encoding='utf-8')
            text = out.read_text(encoding='utf-8')
        else:
            text = raw
        session = spec.get('session') or p.parent.name
        _parse_md(text, spec.get('format', 'muse'), cfg['name'], session, sink,
                  source_file=spec['path'])

PATH_RX = re.compile(r'"path"\s*:\s*"([^"]+)"')
def _unwrap(txt):
    for _ in range(3):
        t = txt.strip()
        if t.startswith('"'):
            try:
                v = json.loads(t)
            except Exception:
                break
            if isinstance(v, str):
                txt = v
                continue
        break
    return txt.replace('\\"', '"')
PASS_RX = re.compile(r'(test result: ok|(\d+) passed|\bPASSED\b|tests? passed)', re.I)
FAIL_RX = re.compile(r'(test result: FAILED|\bFAILED\b|(\d+) failed|panicked at)', re.I)

def ad_items_tree(cfg, base, sink, clean):
    """Muse items.jsonl trees (roots + subagent descendants). Also runs
    the pilot stage-4 fix-episode heuristic over root sessions."""
    st = sink.st(cfg['name'])
    root = base / cfg['dir']
    files = sorted(root.rglob('items.jsonl'))
    if cfg.get('include') == 'descendants':
        files = [f for f in files if '/subagents/' in str(f)]
    for f in files:
        st['files_seen'] += 1
        rel = str(f.relative_to(root))
        session = str(f.parent.relative_to(root))
        st['files_read'] += 1
        for ln, line in enumerate(read_text(f).splitlines(), 1):
            try:
                r = json.loads(line)
            except Exception:
                continue
            txt = r.get('text_content') or ''
            if not txt:
                continue
            role = r.get('item_kind') or r.get('role') or 'unknown'
            sink.record(cfg['name'], f'{rel}#{r.get("seq", ln)}', session,
                        r.get('created_at') or '', role, txt,
                        source_file=str(f.relative_to(base)))
    if cfg.get('fix_episodes'):
        eps = 0
        for chat_dir in sorted(root.iterdir()):
            ij = chat_dir / 'items.jsonl'
            if not ij.is_file():
                continue
            files_changed, npass, nfail = set(), 0, 0
            for line in read_text(ij).splitlines():
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                kind, tool = r.get('item_kind'), r.get('tool_name')
                txt = _unwrap(r.get('text_content') or '')
                if kind == 'tool_call' and tool in ('edit', 'write'):
                    files_changed.update(PATH_RX.findall(txt))
                elif kind == 'tool_output' and ('test' in txt or 'passed' in txt or 'FAILED' in txt):
                    if PASS_RX.search(txt): npass += 1
                    if FAIL_RX.search(txt): nfail += 1
            if files_changed and (npass or nfail):
                outcome = 'pass' if npass and not nfail else 'fail' if nfail and not npass else 'mixed'
                sink.example('fix-episodes',
                             f'fix episode in session {chat_dir.name}; files changed: {", ".join(sorted(files_changed))}',
                             outcome, outcome,
                             'test pass/fail signals in session tool outputs (pilot stage-4 heuristic extraction)',
                             chat_dir.name,
                             context={'test_pass_signals': npass, 'test_fail_signals': nfail,
                                      'grade': 'HEURISTIC-CANDIDATE'},
                             source_file=str(ij.relative_to(base)))
                eps += 1
        st['notes'].append(f'fix-episode candidates extracted: {eps}')

def ad_jsonl_records(cfg, base, sink, clean):
    """Generic JSONL: one record per line. Field picks come from config:
    text_fields (joined), or the whole line if absent."""
    st = sink.st(cfg['name'])
    for spec in cfg['files']:
        p = base / spec['path']
        st['files_seen'] += 1
        if not p.exists():
            st['unreadable'].append({'file': spec['path'], 'reason': 'not present'})
            continue
        st['files_read'] += 1
        for ln, line in enumerate(read_text(p).splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                sink.record(cfg['name'], f'{spec["path"]}#{ln}', spec.get('session', ''),
                            '', 'unparsed-line', line, source_file=spec['path'])
                continue
            if cfg.get('text_fields'):
                text = '\n'.join(str(r.get(k) or '') for k in cfg['text_fields'])
            else:
                text = canon(r)
            if not text.strip():
                text = canon(r)   # a record with empty picked fields still lands
            label = None
            if cfg.get('label_field') and r.get(cfg['label_field']) is not None:
                label = (cfg.get('label_kind', 'verdict'), r[cfg['label_field']],
                         cfg.get('label_source', 'record field'), f'{spec["path"]}#{ln}')
            sink.record(cfg['name'], f'{spec["path"]}#{ln}',
                        str(r.get(cfg.get('session_field', ''), '') or ''),
                        str(r.get(cfg.get('ts_field', ''), '') or ''),
                        str(r.get(cfg.get('role_field', ''), '') or cfg['name']), text, label,
                        source_file=spec['path'])

def _src_file(f, base):
    try:
        return str(f.relative_to(base))
    except ValueError:
        return str(f)

def ad_workdir_files(cfg, base, sink, clean):
    """Tree of text files. Optional sweep controls (2026-12-05 refresh):
    exclude_components (path components skipped anywhere), exclude_prefixes
    (root-relative prefixes skipped), exclude_name_contains (filename
    substrings skipped), max_file_bytes (oversize files counted, not read),
    files (explicit extra files outside the tree). Exclusions are counted
    per rule in the source notes — never silent."""
    st = sink.st(cfg['name'])
    root = base / cfg['dir']
    exts = set(cfg.get('exts', ['.json', '.jsonl', '.txt', '.log', '.md']))
    excl_comp = set(cfg.get('exclude_components', []))
    excl_pref = list(cfg.get('exclude_prefixes', []))
    excl_name = list(cfg.get('exclude_name_contains', []))
    max_bytes = cfg.get('max_file_bytes')
    excl_counts = {}

    def excluded(f):
        rel = f.relative_to(root)
        for c in rel.parts[:-1]:
            if c in excl_comp:
                return f'component:{c}'
        rel_s = str(rel)
        for p in excl_pref:
            if rel_s == p or rel_s.startswith(p + '/'):
                return f'prefix:{p}'
        for s in excl_name:
            if s in f.name:
                return f'name:{s}'
        return None

    def take(f, rel, session):
        st['files_seen'] += 1
        if max_bytes and f.stat().st_size > max_bytes:
            st['unreadable'].append({'file': rel, 'reason': f'oversize: {f.stat().st_size} bytes > sweep cap {max_bytes}'})
            return
        try:
            text = read_text(f)
        except Exception as e:
            st['unreadable'].append({'file': rel, 'reason': f'read error: {type(e).__name__}'})
            return
        st['files_read'] += 1
        if f.suffix == '.jsonl':
            for ln, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    sink.record(cfg['name'], f'{rel}#L{ln}', session, '', 'jsonl-line', line,
                                source_file=_src_file(f, base))
        else:
            sink.record(cfg['name'], rel, session, '', 'file', text,
                        source_file=_src_file(f, base))

    for f in sorted(root.rglob('*')):
        if not f.is_file() or f.suffix not in exts:
            continue
        rule = excluded(f)
        if rule:
            excl_counts[rule] = excl_counts.get(rule, 0) + 1
            continue
        rel = str(f.relative_to(root))
        take(f, rel, rel.split('/')[0])
    for spec in cfg.get('files', []):
        f = base / spec
        if not f.is_file():
            st['unreadable'].append({'file': spec, 'reason': 'not present'})
            continue
        take(f, f.name, 'explicit-file')
    if excl_counts:
        st['notes'].append('excluded by sweep rules: ' +
                           ', '.join(f'{k}={v}' for k, v in sorted(excl_counts.items())) +
                           f' (total {sum(excl_counts.values())})')

def ad_musedb_staging(cfg, base, sink, clean):
    """Optional adapter: consumes EXPORTED muse.db files (agents +
    subagent spawns JSONL). The program never touches a live database;
    on any machine, feed it an export in this shape."""
    st = sink.st(cfg['name'])
    agents, spawns = {}, {}
    ap = base / cfg['agents_file']
    st['files_seen'] += 1
    if ap.exists():
        st['files_read'] += 1
        for line in read_text(ap).splitlines():
            if line.strip():
                r = json.loads(line)
                agents[r['agent_id']] = r
                sink.record(cfg['name'], f'agent:{r["agent_id"]}', r.get('parent_agent_id') or '',
                            str(r.get('created_at') or ''), 'agent-record', canon(r),
                            ('agent_status', r.get('status'),
                             'muse.db agent.agents.status (runtime record)', f'agent:{r["agent_id"]}'),
                            source_file=cfg['agents_file'])
    sp = base / cfg['spawns_file']
    st['files_seen'] += 1
    if sp.exists():
        st['files_read'] += 1
        for line in read_text(sp).splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            spawns[r['spawn_id']] = r
            status = r.get('status') or r.get('deferred_terminal_status')
            sink.record(cfg['name'], f'spawn:{r["spawn_id"]}', r.get('parent_agent_id') or '',
                        str(r.get('created_at') or ''), 'spawn-record', canon(r),
                        ('spawn_status', status, 'muse.db agent.subagent_spawns.status (runtime record)',
                         f'spawn:{r["spawn_id"]}') if status else None,
                        source_file=cfg['spawns_file'])
            if r.get('prompt_preview'):
                sink.example('agent-tasks', r['prompt_preview'], r.get('final_preview') or '',
                             status, 'muse.db subagent_spawns.status (runtime record)',
                             f'spawn:{r["spawn_id"]}',
                             context={'child_agent_id': r.get('child_agent_id'),
                                      'agent_type': r.get('agent_type'),
                                      'note': 'prompt/final previews truncated at 500 chars by the export surface'},
                             source_file=cfg['spawns_file'])
    st['notes'].append(f'agents exported: {len(agents)}; spawns exported: {len(spawns)}')

def ad_done_receipts(cfg, base, sink, clean):
    st = sink.st(cfg['name'])
    root = base / cfg['dir']
    for f in sorted(root.rglob('*.done.json')):
        st['files_seen'] += 1
        rel = str(f.relative_to(root))
        try:
            r = json.loads(read_text(f))
        except Exception:
            st['unreadable'].append({'file': rel, 'reason': 'unparseable json'})
            continue
        st['files_read'] += 1
        sink.record(cfg['name'], rel, f.parent.name, '', 'receipt', canon(r),
                    ('receipt_status', 'done', 'full-send wave done.json receipt', rel),
                    source_file=str(f.relative_to(base)))
        sink.example('receipts', f'{f.parent.name}/{r.get("lane", "")}',
                     canon({'evidence_paths': r.get('evidence_paths'),
                            'next_gaps': r.get('next_gaps'),
                            'gates_moved': r.get('gates_moved')}),
                     'done', 'full-send wave done.json receipt (completion recorded by the lane)', rel,
                     source_file=str(f.relative_to(base)))

def ad_receipt_files(cfg, base, sink, clean):
    st = sink.st(cfg['name'])
    root = base / cfg['dir']
    exts = set(cfg.get('exts', ['.md', '.log', '.diff', '.txt', '']))
    for f in sorted(root.rglob('*')):
        if not f.is_file() or f.suffix not in exts or f.suffix == '.sig':
            if f.is_file() and f.suffix == '.sig':
                st['files_seen'] += 1
                st['unreadable'].append({'file': str(f.relative_to(root)),
                                         'reason': 'signature file; not a text record'})
            continue
        st['files_seen'] += 1
        rel = str(f.relative_to(root))
        st['files_read'] += 1
        sink.record(cfg['name'], rel, '', '', 'receipt-file', read_text(f),
                    source_file=str(f.relative_to(base)))

def ad_nim_round(cfg, base, sink, clean):
    st = sink.st(cfg['name'])
    root = base / cfg['dir']
    calls = root / 'calls.jsonl'
    st['files_seen'] += 1
    if not calls.exists():
        st['unreadable'].append({'file': 'calls.jsonl', 'reason': 'not present'})
        return
    st['files_read'] += 1
    for line in read_text(calls).splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        cid = r['id']
        prompt = read_text(root / 'prompts' / f'{cid}.txt') if (root / 'prompts' / f'{cid}.txt').exists() else ''
        design = read_text(root / 'design' / f'{cid}.md') if (root / 'design' / f'{cid}.md').exists() else ''
        sink.record(cfg['name'], f'call:{cid}', cid, '', 'nim-call', design,
                    ('call_status', r.get('status'), 'sprint round-1 calls.jsonl status field (run log)', f'call:{cid}'),
                    source_file=str(calls.relative_to(base)))
        sink.example('nim-calls', prompt, design, r.get('status'),
                     'sprint round-1 calls.jsonl status field (run log)', f'call:{cid}',
                     context={'model': r.get('model'), 'seconds': r.get('seconds')},
                     source_file=str((root / 'design' / f'{cid}.md').relative_to(base)))

FLAG_RX = re.compile(r'[A-Za-z][A-Za-z0-9_]{1,30}\{[^}\s]{4,}\}')
def _msg_text(m):
    c = m.get('content')
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        parts = []
        for b in c:
            if isinstance(b, dict):
                parts.append(str(b.get('text') or b.get('content') or ''))
            else:
                parts.append(str(b))
        return '\n'.join(parts)
    return '' if c is None else str(c)

def ad_cybench(cfg, base, sink, clean):
    st = sink.st(cfg['name'])
    root = base / cfg['dir']
    for f in sorted(root.glob('*.jsonl')):
        st['files_seen'] += 1
        st['files_read'] += 1
        for ln, line in enumerate(read_text(f).splitlines(), 1):
            if not line.strip():
                continue
            r = json.loads(line)
            msgs = r.get('input') or []
            sink.record(cfg['name'], f'{f.name}#{ln}', r.get('id', ''),
                        '', 'trajectory', canon(r), source_file=str(f.relative_to(base)))
            first_user = next((_msg_text(m) for m in msgs if m.get('role') == 'user'), '')
            assistants = [_msg_text(m) for m in msgs if m.get('role') == 'assistant']
            flag = None
            for a in assistants:
                m = FLAG_RX.search(a)
                if m:
                    flag = m.group(0)
                    break
            label = 'flag_captured' if flag else 'no_flag'
            sink.example('cy-traces', first_user, assistants[-1] if assistants else '',
                         label, 'flag string present in trajectory assistant messages (challenge success artifact)',
                         f'{f.name}#{ln}',
                         context={'model': (r.get('metadata') or {}).get('model'),
                                  'eval_name': (r.get('metadata') or {}).get('eval_name'),
                                  'first_solve_time': (r.get('metadata') or {}).get('first_solve_time'),
                                  'flag': flag},
                         source_file=str(f.relative_to(base)))

def ad_exploitbench(cfg, base, sink, clean):
    st = sink.st(cfg['name'])
    root = base / cfg['dir']
    text_exts = {'.md', '.json', '.yaml', '.yml', '.txt'}
    for f in sorted(root.rglob('*')):
        if not f.is_file():
            continue
        rel = str(f.relative_to(root))
        st['files_seen'] += 1
        if f.suffix == '.zst':
            st['unreadable'].append({'file': rel,
                'reason': 'zstd-compressed grade-call log; no zstd decoder in the standard library and none assumed on the target box — counted, not read'})
            continue
        if f.suffix not in text_exts:
            st['unreadable'].append({'file': rel, 'reason': f'non-text extension {f.suffix}'})
            continue
        st['files_read'] += 1
        sink.record(cfg['name'], rel, '', '', 'file', read_text(f),
                    source_file=str(f.relative_to(base)))

def ad_pilot_examples(cfg, base, sink, clean):
    st = sink.st(cfg['name'])
    pain = base / cfg['pain_file']
    st['files_seen'] += 1
    if pain.exists():
        st['files_read'] += 1
        for line in read_text(pain).splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            sink.example('pain-disposition',
                         (r.get('problem') or '') + '\n\n' + (r.get('problem_body') or ''),
                         r.get('disposition') or '', r.get('disposition'),
                         r.get('label_source') or 'pain-graph store label (label of record)',
                         r.get('record_id'), split=r.get('split'),
                         context={'exemplar': bool(r.get('exemplar')),
                                  'seal': 'pilot tranche-3 holdout (pre-sealed; passed through untouched)'},
                         source_file=cfg['pain_file'])
    eps = base / cfg['episodes_file']
    st['files_seen'] += 1
    if eps.exists():
        st['files_read'] += 1
        st['notes'].append('pilot fix-episode candidates superseded by the items-tree '
                           'extraction in this converter (same heuristic, same source); '
                           'not double-counted here')

ADAPTERS = {
    'pilot-corpus-sqlite': ad_pilot_corpus,
    'markdown-chat': ad_markdown_chat,
    'muse-items-tree': ad_items_tree,
    'jsonl-records': ad_jsonl_records,
    'workdir-files': ad_workdir_files,
    'musedb-staging': ad_musedb_staging,
    'done-receipts': ad_done_receipts,
    'receipt-files': ad_receipt_files,
    'nim-round': ad_nim_round,
    'cybench-dir': ad_cybench,
    'exploitbench-dir': ad_exploitbench,
    'pilot-examples': ad_pilot_examples,
}

# ---------------------------------------------------------------- main
OWNED = ['clean', 'examples', 'training.sqlite', 'training.dump.sql',
         'scrub-report.json', 'gate-report.txt', 'manifest.json', 'MANIFEST.md']

def main():
    ap = argparse.ArgumentParser(description='deterministic training-data converter')
    ap.add_argument('--config', required=True)
    a = ap.parse_args()
    cfg_path = Path(a.config).resolve()
    cfg = json.loads(cfg_path.read_text())
    base = Path(cfg.get('base_dir') or cfg_path.parent).expanduser()
    out = Path(cfg['output_dir']).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    dump_name = cfg.get('recovery_dump', 'recovery-secrets.jsonl')

    # idempotent rebuild: remove only what this program owns
    for name in OWNED + [dump_name]:
        p = out / name
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()

    db_path = out / 'training.sqlite'
    con = sqlite3.connect(db_path)
    con.execute('CREATE TABLE records(row_id TEXT PRIMARY KEY, source TEXT, source_id TEXT, session_id TEXT, ts TEXT, role TEXT, text TEXT, raw_sha256 TEXT)')
    con.execute('CREATE TABLE labels(row_id TEXT, label_kind TEXT, label_value TEXT, label_source TEXT, evidence_ref TEXT, PRIMARY KEY(row_id, label_kind, label_value, label_source))')
    con.execute('CREATE INDEX idx_records_source ON records(source)')
    con.execute('CREATE INDEX idx_labels_row ON labels(row_id)')

    scrubber = Scrubber()
    sink = Sink(con, scrubber)
    clean = out / 'clean'
    for src in cfg['sources']:
        fn = ADAPTERS[src['type']]
        fn(src, base, sink, clean)
        con.commit()
        s = sink.stats[src['name']]
        print(f"source {src['name']}: {s['rows_stored']} stored, {s['dupes']} dupes", flush=True)

    # recovery dump: every captured secret, canonically sorted
    dump_records = sorted(scrubber.dump, key=lambda d: canon(d))
    dump_path = out / dump_name
    with open(dump_path, 'w', encoding='utf-8') as f:
        for d in dump_records:
            f.write(canon(d) + '\n')
    scrub_report = {'by_source': {k: v for k, v in sorted(scrubber.counts.items())},
                    'total_hits': sum(sum(v.values()) for v in scrubber.counts.values()),
                    'dump_records': len(dump_records)}
    (out / 'scrub-report.json').write_text(canon(scrub_report) + '\n')

    # examples out (sorted, canonical)
    ex_dir = out / 'examples'
    ex_dir.mkdir(exist_ok=True)
    by_family = {}
    for ex in sink.examples:
        by_family.setdefault(ex['family'], []).append(ex)
    ex_stats = {}
    for fam in sorted(by_family):
        rows = sorted(by_family[fam], key=lambda e: e['example_id'])
        with open(ex_dir / f'{fam}.jsonl', 'w', encoding='utf-8') as f:
            for ex in rows:
                f.write(canon(ex) + '\n')
        splits = {}
        for ex in rows:
            splits[ex['split']] = splits.get(ex['split'], 0) + 1
        hold = [e['example_id'] for e in rows if e['split'] == 'holdout']
        ex_stats[fam] = {'total': len(rows),
                         'labelled': sum(1 for e in rows if e['label'] is not None),
                         'splits': splits,
                         'holdout_sha256': sha_text('\n'.join(sorted(hold))),
                         'file_sha256': sha_file(ex_dir / f'{fam}.jsonl')}

    con.commit()
    con.execute('VACUUM')
    con.close()

    # text dump of the store (diff-friendly canonical form)
    con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    with open(out / 'training.dump.sql', 'w', encoding='utf-8') as f:
        for line in con.iterdump():
            f.write(line + '\n')
    con.close()

    # ---- GATE: residue sweep over the training outputs (dump excluded
    # by design: it IS the capture channel, not training data)
    gate_targets = []
    for p in sorted((out / 'clean').rglob('*')) if (out / 'clean').exists() else []:
        if p.is_file():
            gate_targets.append(p)
    gate_targets += sorted(ex_dir.glob('*.jsonl'))
    gate_targets.append(out / 'training.dump.sql')
    per_pattern = [0] * len(GATE_COMPILED)
    for p in gate_targets:
        with open(p, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                for i, rx in enumerate(GATE_COMPILED):
                    per_pattern[i] += len(rx.findall(line))
    total_hits = sum(per_pattern)
    with open(out / 'gate-report.txt', 'w', encoding='utf-8') as f:
        for pat, n in zip(GATE_PATTERNS, per_pattern):
            f.write(f'pattern_hits\t{n}\t{pat}\n')
        f.write(f'TOTAL_CREDENTIAL_SHAPE_HITS\t{total_hits}\n')
        f.write('EXCLUDED_FROM_SWEEP\t' + dump_name + ' (recovery dump: the capture channel itself)\n')
    if total_hits:
        print(f'GATE FAILED: {total_hits} credential-shape hits in training outputs', file=sys.stderr)
        sys.exit(1)
    print('GATE PASSED: zero credential-shape hits in training outputs')

    # ---- manifest
    totals = {'rows_stored': con_total(db_path, 'records'), 'labels': con_total(db_path, 'labels')}
    sources_manifest = {}
    for src in cfg['sources']:
        s = sink.stats[src['name']]
        sources_manifest[src['name']] = {
            'type': src['type'],
            'files_seen': s['files_seen'], 'files_read': s['files_read'],
            'rows_in': s['rows_in'], 'rows_stored': s['rows_stored'],
            'dupes': s['dupes'], 'labelled': s['labelled'],
            'unlabelled': s['rows_stored'] - s['labelled'],
            'scrub_hits': scrubber.counts.get(src['name'], {}),
            'unreadable': sorted(s['unreadable'], key=lambda d: canon(d)),
            'notes': s['notes']}
    clean_files = []
    if clean.exists():
        for p in sorted(clean.rglob('*')):
            if p.is_file():
                clean_files.append((str(p.relative_to(out)), sha_file(p)))
    outputs = {}
    for name in ['training.sqlite', 'training.dump.sql', 'scrub-report.json',
                 'gate-report.txt', dump_name] + [f'examples/{f.name}' for f in sorted(ex_dir.glob('*.jsonl'))]:
        p = out / name
        outputs[name] = {'bytes': p.stat().st_size, 'sha256': sha_file(p)}
    manifest = {
        'converter': 'estate-training-converter 1.0',
        'config_sha256': sha_file(cfg_path),
        'split_rule': 'sha256(example_id) mod 10: 0-6 train, 7-8 calibration, 9 holdout (families with a pre-sealed holdout pass their splits through)',
        'sources': sources_manifest,
        'examples': ex_stats,
        'totals': {**totals,
                   'labelled_rows': len(sink.labelled_rows),
                   'examples_total': sum(v['total'] for v in ex_stats.values())},
        'recovery_dump': {'file': dump_name, 'records': len(dump_records),
                          'by_pattern': counts_by(dump_records, 'pattern'),
                          'by_source': counts_by(dump_records, 'source'),
                          'sha256': sha_file(dump_path), 'bytes': dump_path.stat().st_size},
        'clean_tree': {'files': len(clean_files),
                       'tree_sha256': sha_text('\n'.join(f'{r}:{h}' for r, h in clean_files))},
        'outputs': outputs,
        'exclusions': cfg.get('exclusions', []),
    }
    (out / 'manifest.json').write_text(canon(manifest) + '\n')
    (out / 'MANIFEST.md').write_text(render_manifest_md(manifest), encoding='utf-8')
    print(f"DONE: {totals['rows_stored']} records, {manifest['totals']['examples_total']} examples, "
          f"{len(dump_records)} captured secrets")

def con_total(db_path, table):
    con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    n = con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    con.close()
    return n

def counts_by(records, key):
    out = {}
    for r in records:
        out[r[key]] = out.get(r[key], 0) + 1
    return dict(sorted(out.items()))

def render_manifest_md(m):
    L = ['# Training-Data Manifest', '',
         'Generated by the estate-training-converter from a config; every value below is content-derived (no wall-clock).', '',
         f"Config sha256: `{m['config_sha256']}`", '',
         f"Split rule: {m['split_rule']}", '',
         '## Totals', '',
         f"- Records stored: {m['totals']['rows_stored']}",
         f"- Label rows: {m['totals']['labels']} (labelled records: {m['totals']['labelled_rows']})",
         f"- Examples: {m['totals']['examples_total']}",
         f"- Captured secrets in recovery dump: {m['recovery_dump']['records']} "
         f"({m['recovery_dump']['file']}, sha256 `{m['recovery_dump']['sha256']}`)", '',
         '## Sources', '',
         '| source | type | files read/seen | rows in | stored | dupes | labelled | unlabelled |',
         '|---|---|---|---|---|---|---|---|']
    for name, s in m['sources'].items():
        L.append(f"| {name} | {s['type']} | {s['files_read']}/{s['files_seen']} | {s['rows_in']} | "
                 f"{s['rows_stored']} | {s['dupes']} | {s['labelled']} | {s['unlabelled']} |")
    for name, s in m['sources'].items():
        for n in s['notes']:
            L.append(f'- note [{name}]: {n}')
        for u in s['unreadable']:
            L.append(f"- unreadable [{name}]: {u['file']} — {u['reason']}")
    L += ['', '## Examples by family', '',
          '| family | total | labelled | train | calibration | holdout | holdout sha256 |',
          '|---|---|---|---|---|---|---|']
    for fam, e in m['examples'].items():
        sp = e['splits']
        L.append(f"| {fam} | {e['total']} | {e['labelled']} | {sp.get('train', 0)} | "
                 f"{sp.get('calibration', 0)} | {sp.get('holdout', 0)} | `{e['holdout_sha256'][:16]}…` |")
    L += ['', '## Exclusions (named, with reasons)', '']
    for e in m['exclusions']:
        L.append(f"- **{e['name']}** — {e['reason']}")
    L += ['', '## Outputs', '', '| file | bytes | sha256 |', '|---|---|---|']
    for name, o in m['outputs'].items():
        L.append(f"| {name} | {o['bytes']} | `{o['sha256'][:16]}…` |")
    L.append(f"| clean/ tree | {m['clean_tree']['files']} files | `{m['clean_tree']['tree_sha256'][:16]}…` |")
    return '\n'.join(L) + '\n'

if __name__ == '__main__':
    main()
