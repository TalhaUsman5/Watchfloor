# Run m4_all8_l2_s7_sonnet

- date: 2026-12-03  |  split: test  |  incidents: incident_5, incident_38, incident_34, incident_39, incident_55, incident_134, incident_166, incident_322
- subset: limit=2 per incident, seed=7, questions=16
- agent model alias: sonnet  |  judge model alias: haiku
- judge model ids (as reported by the CLI): claude-haiku-5-5
- watchfloor commit: 8df597b9945c  |  SecRL commit: a1b234f7a846
- status: complete

Evaluator caveat: the paper grades with GPT-4o. These numbers use a free substitute judge (labelled) and/or normalised exact match; they are not directly comparable to the paper's table.

Scored n excludes errored questions; `errors` counts them and `refused` is the subset refused by the model's safety classifier (not retried).

| agent | models | evaluator | n | mean reward | accuracy (reward=1) | n/a | contained | avg steps | errors | refused |
|---|---|---|---|---|---|---|---|---|---|---|
| watchfloor | claude-sonnet-5-5 | free-judge[haiku; SecRL fuzzy+reflection+step-check] | 15 | 0.7333 | 0.7333 | 0 | - | 4.6 | 1 | 1 |
| watchfloor | claude-sonnet-5-5 | exact-norm[entity answers only] | 12 | 0.6667 | 0.6667 | 3 | 0.75 | 4.6 | 1 | 1 |
| baseline | claude-sonnet-5-5 | free-judge[haiku; SecRL fuzzy+reflection+step-check] | 16 | 0.6875 | 0.6875 | 0 | - | 9.38 | 0 | 0 |
| baseline | claude-sonnet-5-5 | exact-norm[entity answers only] | 13 | 0.6923 | 0.6923 | 3 | 0.6923 | 9.38 | 0 | 0 |

Watchfloor: uncited/unsupported answers flagged: 0 of 15; SQL statements blocked by sql_guard: 0.
