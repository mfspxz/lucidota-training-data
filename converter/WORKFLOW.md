# Workflow — estate-training-converter

One program, one config, one run. Stages execute in this order and the
run fails closed at the gate.

## Stage map

| Stage | Input | Output | Failure behaviour |
|---|---|---|---|
| scrub | every configured source | scrubbed records in memory/SQLite; captured values → recovery dump | unreadable files are counted with reasons in the manifest; the run continues |
| gate | clean copies, example files, `training.dump.sql` | `gate-report.txt` | any hit → exit 1, no manifest written |
| normalize | scrubbed records + verdict labels | `training.sqlite`, `training.dump.sql` | — |
| extract | records + label sources | `examples/<family>.jsonl` | families with no qualifying records are absent, and the manifest shows their sources' counts |
| splits | examples | `split` field per example; holdout seals in manifest | pre-sealed families pass through |
| manifest | all of the above | `manifest.json`, `MANIFEST.md` | written only after the gate passes |

## Operating rules

- **Originals are never modified.** Sources are read; outputs live in
  `output_dir`. The program deletes and rebuilds only its own outputs
  (the fixed list in `convert.py: OWNED`, plus the configured dump).
- **Copies before conclusions.** Anything the scrubber touches is a
  copy or a derived record; the raw hash of every stored record is
  kept in `records.raw_sha256` so any row can be traced to its source
  bytes.
- **Labels are verdicts or nothing.** If no verdict-carrying record
  speaks for a row, the row is unlabelled. There is no inference pass.
- **Re-run freely.** A second run over the same inputs must produce a
  zero diff. If it doesn't, that's a bug in the converter, not drift
  in the data — the diff is the test.
- **New sources are config, not code.** A source type that doesn't
  exist yet is the only reason to change the program; a new instance
  of an existing type is a config line. (Worked example: when a new
  trace store lands, add a `jsonl-records` or `workdir-files` entry.)

## The estate run (2026-12-02)

`~/workspace/training-data/estate-config.json` is the worked example
for this estate's sources: the pilot corpus, chat exports (roots +
descendants), agent working dirs, the event stream, the proof ledger,
falsifications, receipt stores, the sprint's NIM run log, the landed
cy trace sets, and an exported muse.db staging pair (the one
VM-specific step — an export, done outside the program, because the
program itself never opens a live database). Telemetry dashboards and
the restored hypertimeline events DB are named exclusions in that
config, with reasons, and appear in its manifest.
