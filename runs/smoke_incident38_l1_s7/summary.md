# Run smoke_incident38_l1_s7

- date: 2026-12-03  |  split: test  |  incidents: incident_38
- subset: limit=1 per incident, seed=7, questions=1
- agent model alias: sonnet  |  judge model alias: haiku
- watchfloor commit: 77143782a4fd  |  SecRL commit: a1b234f7a846
- status: complete

Evaluator caveat: the paper grades with GPT-4o. These numbers use a free substitute judge (labelled) and/or normalised exact match; they are not directly comparable to the paper's table.

| agent | models | evaluator | n | mean reward | accuracy (reward=1) | n/a | contained | avg steps | errors |
|---|---|---|---|---|---|---|---|---|---|
| watchfloor | claude-sonnet-5-5 | free-judge[haiku; SecRL fuzzy+reflection+step-check] | 1 | 1.0 | 1.0 | 0 | - | 4.0 | 0 |
| watchfloor | claude-sonnet-5-5 | exact-norm[entity answers only] | 0 | None | None | 1 | None | 4.0 | 0 |
| baseline | claude-sonnet-5-5 | free-judge[haiku; SecRL fuzzy+reflection+step-check] | 1 | 1.0 | 1.0 | 0 | - | 13.0 | 0 |
| baseline | claude-sonnet-5-5 | exact-norm[entity answers only] | 0 | None | None | 1 | None | 13.0 | 0 |

Watchfloor: uncited/unsupported answers flagged: 0 of 1; SQL statements blocked by sql_guard: 0.
