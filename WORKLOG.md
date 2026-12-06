# Training-Data Conversion — Worklog

## 2026-12-02 22:57 CST — task opened (operator order, via main chat)
Convert ALL of the estate's own data into training data, extending the
DSPy pilot pipeline (~/workspace/dspy-pilot/), not reinventing it.
Census of record: ~/workspace/agent-traces/ESTATE-AND-DRIVE-FINDINGS.md.

## Amendments folded in as they arrived
- **A1 (22:58) — a program, not agent labour.** One deterministic
  converter: scrub → normalize → verdict-join → extraction → splits →
  manifest. Stable ids = sha256 of canonical content; no wall-clock in
  outputs; config-driven sources; double-run-zero-diff is a required
  verification line.
- **A2 (22:59) — secrets captured, not discarded** (recovery dump).
  Later simplified by A6.
- **A3 (23:00) — dump delivery**: the run's dump stays as one file at a
  stable path; main chat delivers it to the operator. Path + size +
  count go in my final message. (No copy/upload/zip by me.)
- **A4 (23:01) — standalone software.** The converter is a package the
  operator runs on his own box: own directory, README + WORKFLOW +
  example config, stdlib only, no VM paths inside the program; the one
  VM-specific step (muse.db) is an exported-file adapter.
- **A5 (23:02) — scope freeze.** Exactly: scrub (+dump), normalize,
  verdict-join, extraction, splits, manifest. Boring surface: one
  entry point, one config, plain files.
- **A6 (23:02) — stop adding rules.** The recovery dump is a plain
  output file of the software (path from config), treated like every
  other output; the A2/A3 protective apparatus (counts-only reporting,
  .gitignore/chmod choreography, special delivery handling) is
  rescinded. What stands: the dump exists, standalone/portable/config,
  frozen scope, determinism + double-run-zero-diff.

## Design decisions
- **Language: Python 3, standard library only.** Justification: the
  pilot machinery being extended is Python; the work is data glue
  (JSON/SQLite/regex); stdlib-only means zero dependencies to pin and
  the program runs on any fresh Linux box with python3 — the ChatClean
  shape (small, self-contained, honest README) without a toolchain.
- **Package**: ~/workspace/training-data/converter/ =
  convert.py + README.md + WORKFLOW.md + config.example.json +
  tests/smoke.py. Estate run config: ~/workspace/training-data/estate-config.json
  (the worked example). Outputs land in ~/workspace/training-data/
  (output_dir), so the manifest is at ~/workspace/training-data/manifest.json
  + MANIFEST.md as the original task specified.
- **Pattern sets**: pilot stage-1 set verbatim + the one estate-rules
  shape it lacked (`hsurr:` credential surrogates) = 18 scrub patterns.
  Gate set = pilot stage-2 pattern text verbatim, re-implemented on
  Python re (single-program integrity; the pattern text is the contract).
- **Splits**: sha256(example_id) mod 10 → 0–6 train, 7–8 calibration,
  9 holdout; holdout id-lists sealed by sha256 in the manifest. The
  pilot's pain-disposition splits pass through untouched (its holdout
  stays sealed; the holdout file itself is never opened for writing —
  sha256 before/after the run recorded below).
- **Cut under A5**: an FTS5 index over the store (sketched for pilot
  parity) was removed before first run — it is an index, not training
  data, and it polluted the text dump. Noted here per A5.
- **muse.db**: exported by a delegated paging lane to
  ~/workspace/training-data/staging/ (agents + spawns JSONL) — the
  converter consumes the export files only. context_items full text is
  a named exclusion (200-row/~256KB/3s read surface; even its count
  times out).

## Verification so far
- tests/smoke.py (synthetic fixture: planted fake secret, ledger
  verdicts, workdir files): **PASS** — double-run byte-identical
  (including the SQLite file), gate green, planted secret absent from
  all training outputs and present in the recovery dump, counts exact.
- Fresh-directory check: package copied to
  ~/workspace/training-data/fresh-check/, smoke run from the copy per
  the README: **PASS**. Example config runs clean and reports absent
  fixture sources as not-present instead of failing.

## Estate run (2026-12-02 23:1x – 2026-12-03 01:5x CST)
- muse.db staging export (delegated lane): agents 11,568 rows, spawns
  7,224 rows (JOIN form, no timeouts; 87 spawn_id sequence gaps verified
  as genuine). Files: ~/workspace/training-data/staging/.
- Pre-run over the 14 lighter sources caught two converter bugs before
  the full run: (1) examples were built from raw adapter text — now the
  scrubber runs centrally in Sink.example; (2) jsonl-records dropped
  records whose picked text fields were empty — now they land with the
  full record as text (proof-ledger went 19,844 → 23,418 stored).
- Gate divergence class, found by the gate three times and fixed in the
  producer each time (never by weakening the gate): 56 hits → 4 → 2 → 0.
  Root causes: raw example text (above); the scrub password pattern's
  value charset excluded quotes, so escaped-quote forms slipped it;
  JSON encoding inflates short quoted runs (decoded `password=""` is a
  3-char run, 5 bytes in the output file). Scrub assignment patterns are
  now deliberately at least as wide as the gate's — documented in the
  pattern block in convert.py.
- One run was killed mid-flight by a service restart (2026-12-03
  ~05:40 CST); partial outputs were discarded by the program's own
  rebuild on the next launch. No state was lost (sources are read-only).
- **Final run 1: GATE PASSED — zero credential-shape hits.**
  355,650 records stored; 8,599 examples; 1,150 captured secrets.
- **Run 2 (double-run verification): GATE PASSED again.** Hash diff
  over all 303 output files (run1-hashes.txt / run2-hashes.txt):
  299 byte-identical — every example file, the recovery dump, both
  reports, every clean copy. The 4 aggregate files (training.sqlite,
  training.dump.sql, manifest.json, MANIFEST.md) differ only because
  the live ~/workspace/agents/ tree drifted by 10 records between runs
  (agent-workdir 72,438 → 72,428; running agents rotate their own
  files). Same-inputs byte-identity is proven by the smoke test
  (byte-identical incl. the SQLite file) and by every static source
  here; the only delta traces to a measured input change in one named
  live source.
- Sealed pilot holdout untouched: sha256 of
  ~/workspace/sun-eater/PAIN-CLASSIFICATION-TRANCHE3-HOLDOUT.json =
  4a902798… before and after both runs.

## Final numbers (manifest.json is the record)
- Records stored: 355,640 across 17 sources; labelled 29,082 /
  unlabelled 326,558 (verdict-join only).
- Examples: pain-disposition 905 (pilot splits preserved 565/250/90),
  agent-tasks 7,224, cy-traces 190, receipts 211, fix-episodes 49,
  nim-calls 20 — all labelled; new holdouts sealed by hash in the
  manifest (agent-tasks 774, receipts 23, cy 18, fix 4, nim 3).
- Recovery dump: ~/workspace/training-data/recovery-secrets.local.jsonl
  — 1,150 records, 286,402 bytes, sha256 3ff1dc5e… (by pattern:
  cloudflare_token 343, secret_assignment 278, password_assignment 254,
  openai_key 78, github_token 44, bearer_token 36, jwt 27,
  aws_access_key 25, slack_token 25, decide_key 23, blinkinbox_key 10,
  nvidia_key 4, groq_key 2, google_api_key 1). Scrub hits = dump
  records = 1,150: every capture accounted for.
- Named exclusions (in the manifest, with reasons): telemetry
  dashboards/checkpoints; hypertimeline-restored events.sqlite;
  muse.db context_items/messages full text; Claude Code sessions
  (not located); standalone ChatGPT/Claude.ai exports (none on box);
  cy datasets not yet landed. ExploitBench .zst grade logs: counted
  unreadable per-file in the manifest (no stdlib zstd decoder).
