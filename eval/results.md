# Retrieval eval

Run 2026-11-28 on this repository at commit `b045021` (73 files, 455 chunks), embeddings `solar-embedding-1-large`, top 6.
Questions and gold labels (file + line range) were written with Claude Code and checked against the files at that commit: 24 answerable, 6 about things the repo does not contain. Retrieval only; no answers are generated or judged.

- Gold file in the top 6: 20/24
- A top-6 chunk overlaps the gold lines: 18/24

| threshold | answerable: gold lines kept | answerable: refused | unanswerable: refused |
|---|---|---|---|
| 0.20 | 18/24 | 0/24 | 0/6 |
| 0.25 | 18/24 | 0/24 | 0/6 |
| 0.30 | 15/24 | 2/24 | 4/6 |
| 0.35 (app) | 12/24 | 6/24 | 6/6 |
| 0.40 | 7/24 | 11/24 | 6/6 |
| 0.45 | 3/24 | 21/24 | 6/6 |
| 0.50 | 1/24 | 23/24 | 6/6 |

Misses (gold file not in top 6): a01, a03, a10, a19
Misses (gold lines not in top 6): a01, a03, a10, a11, a14, a19

Per-question retrievals: `eval/results.json`. Rerun: `uv run --extra dev python -m eval.run_eval`.
