# Training-Data Manifest (Dec 5 refresh — salvage-finalized)

Converter run completed all 1,035 sources (488,846 records) and wrote the store,
examples, recovery dump and scrub report, then aborted at VACUUM on a transient
disk-full. Finalization (dump, GATE, manifest) was completed by salvage tooling
using the converter's own gate patterns and formats (gate counts sharded over
identical bytes and summed — same totals, parallel wall-clock). Per-source
files_seen/read tables died with the converter process and are not reconstructed;
per-source stored counts below are parsed from refresh-run3.log (run 4).

Config sha256: `c004c1d56bd6ea48eb0afa739f6d8778652c7b6556381a719f95e720a64d5bcd`

## Totals

- Records stored: 489039
- Label rows: 30853 (labelled records: 30853)
- Examples: 8830
- Captured secrets in recovery dump: 3016
- GATE: PASSED — zero credential-shape hits

## Examples by family

| family | total | labelled | train | calibration | holdout | holdout sha256 |
|---|---|---|---|---|---|---|
| agent-tasks | 7455 | 7455 | 5176 | 1478 | 801 | `82744bf4124cc52b…` |
| cy-traces | 190 | 190 | 126 | 46 | 18 | `b874f912e01629b9…` |
| fix-episodes | 49 | 49 | 36 | 9 | 4 | `3cee2e569524ce6a…` |
| nim-calls | 20 | 20 | 12 | 5 | 3 | `4726c97d825a486c…` |
| pain-disposition | 905 | 905 | 565 | 250 | 90 | `7ae6af59cc0f22ee…` |
| receipts | 211 | 211 | 144 | 44 | 23 | `273b3004e6688f06…` |

Sources in run: 1035 (full per-source stored counts in manifest.json under sources_from_run_log, and in refresh-run3.log (run 4)).

