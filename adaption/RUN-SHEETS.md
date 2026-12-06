# Adaption Run Sheets — Estate SFT + DPO (Dec 5, 2026)

Two training jobs, both on **Adaption models only**, methods **SFT and
DPO only**. Base model for both: **Adaption model (operator selects on
platform)**. Access state: **OPERATOR-ON-PLATFORM-ONLY** — no Adaption
API/CLI/connector/key exists in the estate (checked Dec 5: connector
search, both connector directories, skill search, key filenames,
config greps — all sponsor-context only). These sheets are written for
the operator working in the Adaption web UI.

Datasets are manufactured by the estate training converter
(`~/workspace/training-data/converter/convert.py`, refresh run Dec 5)
and emitted by `~/workspace/training-data/adaption/emit_adaption.py`.
Every example is verdict-joined (labels come only from ledger verdicts,
falsification outcomes, receipt completions, runtime statuses, and
challenge success artifacts — never from model agreement). All text
passed the converter's scrub gate (GATE PASSED: zero credential-shape
hits). Sealed holdouts are excluded from both files; their id-list
hashes were re-verified against the converter manifest at emit time.

---

## Sheet 1 — SFT

- **Dataset:** `sft.jsonl` — 7,064 examples (train 5,416 / calibration 1,648; sealed holdout excluded), 7,761,172 bytes, sha256 `1b83357aa01d8ec13e76ea863977d9c82fbd1893b3aac3729b7ed6c1ebe09cf8`
- **Format:** one JSON object per line, exactly
  `{"messages":[{"role":"user","content":...},{"role":"assistant","content":...}]}`.
  No system messages; no extra keys. Source families and their rules:
  - `agent-tasks` (subagent prompt → final response; **completed
    spawns only**; prompt/final previews are the muse.db export's
    500-char truncations — this family teaches task-shape and response
    shape, not long-form depth)
  - `cy-traces` (challenge prompt → final assistant message;
    **flag_captured trajectories only**)
  - `nim-calls` (design prompt → design doc; successful calls only)
  - `pain-disposition` (problem record → disposition; classification)
  - `fix-episodes` (session fix summary → pass/fail/mixed outcome;
    classification, candidate-grade heuristic labels)
  - `receipts` (lane identifier → completion evidence JSON)
- **Splits inside the file:** train + calibration(dev) only, assigned
  by the converter's fixed rule `sha256(example_id) mod 10` (0–6 train,
  7–8 dev, 9 holdout-excluded). Per-family split counts are in
  `MANIFEST.json` beside the dataset.
- **Recommended hyperparameters** (starting points unless marked):
  - Learning rate: **1e-5 – 2e-5** for full fine-tuning of a small
    model; the estate's one measured band is EMD-REA-08's recovery
    training (QAT recovery of a quantized MoE bank): **lr 4e-5 – 2e-4**
    worked, and the protocol's original 2e-3 **diverged** — treat
    2e-3 as a proven ceiling violation for recovery-style training,
    and start SFT at the low end.
  - Epochs: 2–3 over the train split; watch the dev split.
  - Batch: largest that fits; pack sequences if the platform offers it.
  - Max sequence length: 2,048 tokens covers the bulk of the set
    (agent-tasks pairs are ≤ ~1,100 chars by construction); raise to
    4,096 if the platform makes it free — nim-calls design docs are the
    long tail.
- **Upload/ingest steps (operator, on platform):**
  1. Download the package from Drive: folder **"Training Data —
     Adaption SFT+DPO, Dec 5"** (or take `sft.jsonl` from
     `~/workspace/training-data/adaption/` via Library → System files).
  2. In Adaption: create a new fine-tuning job → method **SFT** →
     base model: your selection → upload `sft.jsonl` as the training
     file.
  3. If the platform asks for a validation file: the dev split is
     interleaved in `sft.jsonl` by the fixed hash rule and cannot be
     separated by eye — regenerate a dev-only file locally with
     `python3 emit_adaption.py` variants or split on the `split`
     accounting in `MANIFEST.json`. (If the platform accepts a single
     file with an internal split, use that.)
  4. Set the hyperparameters above; start the run; record the job id
     and resulting model id in the estate ledger when it completes.

## Sheet 2 — DPO

- **Dataset:** `dpo.jsonl` — 40 preference pairs (train 26 / calibration 14; sealed holdout excluded), 38,116 bytes, sha256 `cbdf508ca242a08264df14613b16cb51f20fe47fb1a0af7e8d06aafec5ae6511`. Yield by family: agent-tasks 20 emitted (24 found, 4 holdout), cy-traces 19 (22 found, 3 holdout), SkidZ defect→fix commit 1, REA register supersede chains 0 (no chain met the strict same-target/one-claim-per-side rule — honest zero, not padded)
- **Format:** one JSON object per line, exactly
  `{"prompt":..., "chosen":..., "rejected":...}` (plain-text prompt
  form). Pairs exist **only** where both sides are real artifacts of
  the same record family — no synthetic negatives:
  - `agent-tasks`: same spawn prompt attempted more than once —
    chosen = a completed spawn's final text, rejected = a
    non-completed spawn's final text (both are 500-char export
    previews; the preference signal is completion-vs-not on identical
    instructions).
  - `cy-traces`: same challenge — chosen = flag-captured trajectory's
    final message, rejected = a no-flag trajectory's final message.
  - `rea-register`: register supersede chains (same target, one claim
    per side) — chosen = the superseding row's claim, rejected = the
    superseded row's claim.
  - `skidz-defect-fix`: files changed by the v19 defect-fix commit
    (0e9a9902, skidz-release-v16) — chosen = post-fix file content,
    rejected = pre-fix content, prompt = the documented defect
    (minimap not tracking; entity sizes off-canon).
  - Families with no real counterpart (falsification entries,
    pain-disposition, receipts, fix-episodes) contribute **zero**
    pairs by design — their records are one-sided evidence, and the
    rejected side was not fabricated.
- **Splits:** pair ids hashed with the same fixed rule; holdout pairs
  excluded (counts in `MANIFEST.json`).
- **Recommended hyperparameters** (starting points):
  - Run DPO **after** the SFT job, on the SFT'd model.
  - Learning rate: 5e-7 – 5e-6 (DPO is lr-sensitive; an order below
    SFT). Beta: 0.1 default.
  - Epochs: 1–2 — the pair set is small; more epochs overfit it.
- **Upload/ingest steps:** as Sheet 1, selecting method **DPO** and
  the SFT job's output model as the base.

## Provenance & limits (read before training)

- The corpus is the operator's own estate: agent task records, REA
  campaign findings, GTA2/SkidZ engineering records, ledger verdicts.
  It teaches estate behaviour and verdict discipline; it is not a
  general instruction corpus.
- Scrub-gate caveat (converter README, unchanged): a zero-hit gate is
  not proof of anonymization — names, addresses, and pasted proprietary
  text can survive. Keep the trained models inside the estate.
- Label caveat: fix-episodes labels are heuristic candidates (test
  pass/fail signals), marked as such in the converter manifest.

— Muse
