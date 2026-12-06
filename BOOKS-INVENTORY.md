# Books Inventory — estate-held book material on the named subjects

Compiled 2026-12-05 for the Adaption SFT+DPO refresh run. Scope per
operator order: ML / model compression / quantization / MoE,
LoRA / adapters, Rust / systems, game dev. Estate-held material ONLY —
nothing downloaded, nothing fabricated. Absence is reported as absence.

## Census (measured)

- Local: 920 files matched *.pdf / *.epub / *.mobi / *.azw3 / *.djvu
  under ~/workspace (excluding node_modules and .git): **920 PDF,
  0 EPUB, 0 MOBI, 0 AZW3, 0 DJVU** (full list:
  ~/workspace/training-data/books-census-raw.txt).
- Drive inventories (full-take drive-census.jsonl, inbox-zero
  drive-inventory-raw.jsonl, lucidota-ecosystem-map drive-inventory.json):
  subject-keyword grep over PDF/EPUB names returned only unrelated
  material (OSINT reports, a 2011 dinner memo, a compressed regulatory
  filing). **No subject books on Drive.**

## Verdict

**The estate holds NO textbooks or books on the named subjects** — no
quantization, compression, MoE, LoRA, Rust, or game-dev book is present
locally or on Drive. What exists is long-form papers / reports /
project documents. Those found on-subject:

## Found and ingested (source family `books`, via pdftotext extraction)

Extracted to ~/workspace/training-data/books-text/ and ingested through
the converter's scrub gate as records (unlabelled; books carry no
verdicts, so they form no examples and no DPO pairs):

| Title (pdfinfo) | Subject | Pages | Extracted chars |
|---|---|---|---|
| HVM2: A Parallel Evaluator for Interaction Combinators | systems / Rust-adjacent research paper | 25 | 58,048 |
| HVM2 — Extended Abstract | systems | — | 17,364 |
| RustKernels – GPU-Accelerated Kernel Library for Financial Services | Rust / GPU systems | 12 | 21,428 |
| RingKernel – GPU-Native Persistent Actor Model | Rust / GPU systems | 11 | 19,032 |
| CUDA Wishlist — Persistent Actors (RustCompute) | GPU systems | — | 65,477 |

## Found on-subject, ingested via their Markdown twins (md sweep)

The cross-ai-report library-extraction set exists as PDF + Markdown
twins; the .md twins are ingested by the estate-wide markdown sweep
(source md-sweep-workspace), so the PDF text is not double-ingested:

- Local-8B-LLM-Inference (26 pp) — local LLM inference
- LLM-Model-Comparisons (18 pp) — model comparison
- Bonsai-8B-Termux-Setup — the Bonsai ternary model on-device
  (compression-adjacent; the same Bonsai line the EAT ME campaign
  evaluated in EMD-REA-05)
- Largest-Knowledge-Base-8B, Successful-Offline-Model-Setup,
  ETL-Engineering-Review, Red-Team-ETL-Specification

## Absent (named, not filled)

- Model compression / quantization textbooks or handbooks: ABSENT.
- MoE texts: ABSENT.
- LoRA / adapter books or papers as standalone files: ABSENT (LoRA
  material exists as estate planning/research docs — see the report's
  LoRA family — not as books).
- Rust language / systems textbooks: ABSENT.
- Game-dev books: ABSENT (the large PDFs under skidz-art*-scratch are
  City of Vancouver heritage-building conservation plans — SkidZ art
  research, not game-dev texts).

— Muse
