# Estate Training Converter

A standalone, offline, deterministic converter. It turns raw agent-era
material — chat exports, JSONL dumps, receipt stores, trace files — into
training data: one SQLite store of scrubbed, provenance-carrying records
with verdict labels, plus DSPy-ready Example files with disciplined
splits and a content-derived manifest. It does not train, call a model,
send data anywhere, or modify its inputs.

```sh
python3 convert.py --config config.example.json
python3 tests/smoke.py            # synthetic end-to-end check, incl. re-run diff
```

## Requirements

- Python 3.11+ (standard library only — no third-party dependencies,
  nothing to pin, nothing to install).
- Disk space roughly 2–3× the size of the text you feed it (the SQLite
  store plus a plain-text dump of it).

## What it does (exactly this, nothing else)

1. **Scrub** — every configured source is read through a fixed
   credential pattern set (token shapes, key assignments, JWTs, …).
   Matches are replaced with `[REDACTED:<pattern>]` in the training
   outputs. **Captured secret values are not discarded**: each one is
   written to the recovery dump (see below) with its pattern name,
   source, file/record locator, and source timestamp.
2. **Gate** — an independent second sweep (separately written pattern
   text) over the training outputs. Any credential-shape hit fails the
   run closed (exit 1, no manifest). The recovery dump is excluded from
   the sweep by design: it is the capture channel, not training data.
3. **Normalize** — one SQLite store, `training.sqlite`:
   `records(row_id, source, source_id, session_id, ts, role, text,
   raw_sha256)` and `labels(row_id, label_kind, label_value,
   label_source, evidence_ref)`. `row_id` is the sha256 of the record's
   canonical JSON. A plain-text `training.dump.sql` is written alongside
   for diffing and inspection.
4. **Verdict-join** — labels come only from verdict-carrying records:
   ledger verdict fields, falsification outcomes, receipt completions,
   runtime status fields, test-signal outcomes, challenge success
   artifacts. Model agreement is never a label. Records with no verdict
   land as unlabelled rows; labelled is a subset property, never an
   admission filter.
5. **Extract** — Examples per signature family into
   `examples/<family>.jsonl` (DSPy `Example` shape: family, input,
   output, label, label_source, source_ref, context, example_id, split).
6. **Splits** — train / calibration / holdout by a fixed rule:
   `sha256(example_id) mod 10` → 0–6 train, 7–8 calibration, 9 holdout.
   Holdout id-lists are sealed by sha256 in the manifest before any
   training use. A family that arrives with a pre-sealed holdout (the
   pilot's pain-disposition set) passes its splits through untouched.
7. **Manifest** — `manifest.json` + `MANIFEST.md`: per-source counts
   (files, rows in/stored/dupes, labelled/unlabelled, scrub hits,
   unreadable files with reasons), per-family example and split counts,
   holdout seals, output hashes, and named exclusions.

## The recovery dump

An ordinary output file (name from config, default
`recovery-secrets.jsonl`): one JSON record per captured secret —
`{value, pattern, source, source_file, locator, source_ts}`. It is
written wherever the program runs, listed in the manifest like every
other output, and regenerated identically on every run. It contains
real captured credentials by design; where you keep it is your call.

## Determinism

Same inputs → byte-identical outputs, verified by running the whole
conversion twice and diffing (the smoke test does this on synthetic
data; do it on your own config before trusting a run). Stable ordering
everywhere; stable ids are sha256 of canonical JSON (never a salted
hash); no wall-clock value appears in any output — timestamps come from
the source data or not at all; no randomness (the split rule is a
hash). Re-running over the same sources changes nothing; the program
deletes and rebuilds only the outputs it owns.

## Config

One JSON file names everything (see `config.example.json`):

- `base_dir` — where relative source paths resolve (default: the
  config's own directory).
- `output_dir` — where outputs land.
- `recovery_dump` — dump filename inside `output_dir`.
- `sources` — a list of `{name, type, ...}` entries. Types:
  `pilot-corpus-sqlite` (a store built by the DSPy pilot),
  `markdown-chat` (transcripts with `## [ts] Name` or dated-page
  headers), `muse-items-tree` (items.jsonl trees, roots + subagent
  descendants, optional fix-episode extraction), `jsonl-records`
  (generic JSONL with configurable text/label/ts/session fields),
  `workdir-files` (a tree of text files; JSONL files become one record
  per line), `musedb-staging` (an *exported file* pair — agents +
  spawns JSONL; the program never opens a live database),
  `done-receipts` (`*.done.json` receipt trees), `receipt-files`
  (a directory of receipt text files), `nim-round` (a calls.jsonl +
  prompts/ + design/ run log), `cybench-dir` (Cybench trajectory
  JSONLs), `exploitbench-dir` (ExploitBench tree; `.zst` grade logs
  are counted, not read — see Limitations), `pilot-examples`
  (pass-through of the pilot's extracted example files).
- `exclusions` — named sources deliberately not converted, with
  reasons; they are printed in the manifest, never silently skipped.

## Limitations (honest)

- The scrub set covers known credential *shapes*. A zero-hit gate is
  not proof of anonymization: names, addresses, pasted proprietary
  text, and novel token shapes can survive. That is what the recovery
  dump and the gate are for; neither makes the corpus "clean" in any
  stronger sense.
- `.zst` files are counted as unreadable: Python's standard library
  has no zstd decoder, and this program takes no dependencies.
- The `musedb-staging` adapter consumes an export, not a database; the
  export surface that produced the estate's copy truncated prompt /
  final-response previews at 500 chars, and the manifest says so.
- Fix-episode extraction is a heuristic over test pass/fail signals in
  tool outputs (candidate grade), inherited from the pilot's stage 4.
- Cybench labels are `flag_captured` iff a flag-shaped string appears
  in the trajectory's assistant messages — the challenge's own success
  artifact, not an external grade.

## Provenance

The pipeline shape, pattern sets, split discipline, and fix-episode
heuristic come from the estate's DSPy pilot (2026-12-02), consolidated
into this single program. The pilot's stage-2 gate finding — `\b`
anchors miss compound env names like `OPENAI_API_KEY=` because `_` is
a word char — is preserved in both pattern sets.
