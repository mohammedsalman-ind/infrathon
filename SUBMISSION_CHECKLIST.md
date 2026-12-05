# Submission checklist

| Judging criterion | Evidence to show |
| --- | --- |
| Cross-system answers are correct | Record the same question showing calls to HR and IT, source tags, and a grounding report. Use the SQLite-oracle evaluation to verify the exact leavers, assets, and tickets. Show the rehire and email alias cases separately. [Demo script](DEMO_SCRIPT.md) |
| The use case reflects real offboarding work | Show how a past end date, a device assignment, and an active account live in different systems. Use Maya's active rehire and Priya's raw IT email to show why a direct email join can mislead a reviewer. Show the approval card before creating follow-up tickets. [Endpoint inventory](ENDPOINTS.md) |
| A new capability appears during the live update | Record the v1 access answer, the route diff, `synapse build --discover`, the measured `IT tools: 3 -> 4` output, and the repeated question using the **NEW** tool. Keep the agent process running throughout. [Synapse build notes](SYNAPSE_NOTES.md) |

## Before submission

- [x] Verified setup, seed, services, build, and agent from a clean checkout on Windows. Confirm both generated servers start over stdio and return a read result with `python exitguard.py build-mcp --smoke`.
- [x] Passed all 57 offline tests, including policy, grounding, approval, duplicate prevention, staged/report batch merging, and the legacy imports check. Both official v1 MCP smoke reads passed after reset.
- [ ] Run `python exitguard.py eval --full`. Attach the generated report with per-question verdicts, model, date, call counts, latency, and grounding counts. The target is at least 90% in each phase and zero ungrounded identifiers.
- [x] Verified apply, revert, and apply again with the retained agent. Applies measured 4.58 s and 3.50 s, and the next questions discovered the new read tool. The recording script is ready.
- [x] Included the Synapse-generated servers, both surface caches, and the example MCP client config. Scan the staged files for secrets and confirm `.env`, `data/`, and `logs/` are ignored.

The evaluation checkbox remains open. The latest generated full report passed 8/15 cases (53.3%): 8/12 before the update and 0/3 after, with zero ungrounded identifiers. The live update took 8.73 seconds in that run. Later lean-path focused questions 10, 7 and 13 passed, but question 15 exposed a staged/report batching defect and encountered daily-token limits. The batching repair has offline regression coverage and still needs real-model verification, followed by a new full report. Work continues within available quota; acceptance is not established.
