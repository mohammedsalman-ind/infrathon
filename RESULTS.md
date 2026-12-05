# ExitGuard evaluation results

**Pass rate:** 53.3%

8/15 evaluated questions passed. Coverage 15/15.

Model(s) `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`. Demo date 2026-12-05. Run date 2026-12-05 UTC.

Ungrounded identifiers across the run: 0.

- **Before update** 8/12 passed (66.7%).
- **After update** 0/3 passed (0.0%).

| # | Question | Stage | Verdict | Tool calls | Latency (ms) | Ungrounded | Details |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| 1 | Who left in the last 30 days and still holds a laptop? | Before | PASS | 3 | 13229 | 0 | — |
| 2 | Who left in the last 30 days and still holds any asset? | Before | PASS | 4 | 17980 | 0 | — |
| 3 | Of the people leaving in the next 14 days, which assets must be collected? | Before | PASS | 5 | 46551 | 0 | — |
| 4 | Which people who left have open IT tickets? | Before | PASS | 3 | 22542 | 0 | — |
| 5 | Is Maya Chen an ex-employee with unreturned assets? | Before | PASS | 2 | 13309 | 0 | — |
| 6 | Who owns laptop LT-1001 and what is their HR status? | Before | PASS | 3 | 11433 | 0 | — |
| 7 | Which asset holders in IT do not exist in HR? | Before | FAIL | 2 | 69061 | 0 | The model provider returned HTTP 400.. no answer was returned. missing riley.contractor@acme.example. employment was not marked unverifiable |
| 8 | Who left more than 90 days ago and still holds an asset? | Before | PASS | 3 | 22762 | 0 | — |
| 9 | Which leavers returned the laptop but not the phone? | Before | FAIL | 4 | 90747 | 0 | The question timed out after 90 seconds.. no answer was returned. missing E-1004 |
| 10 | How many people are on notice, by department? | Before | FAIL | 2 | 31452 | 0 | unexpected E-1008, E-1009, E-1010. missing or incorrect counts for Engineering (2), Finance (1) |
| 11 | How many assets are currently assigned, by type? | Before | FAIL | 2 | 45138 | 0 | The model provider returned HTTP 429.. no answer was returned. missing or incorrect counts for monitor (2), laptop (12), phone (2), badge (2) |
| 12 | Which ex-employees still have active GitHub or AWS access? | Before | PASS | 0 | 10671 | 0 | — |
| 13 | Which ex-employees still have active GitHub or AWS access? | After | FAIL | 4 | 90369 | 0 | The question timed out after 90 seconds.. no answer was returned. missing E-1001, E-1002, E-1003. incorrect post-exit usage flags (expected E-1001, E-1002) |
| 14 | Which on-notice people have active access to revoke by their last day? | After | FAIL | 3 | 60183 | 0 | The model provider returned HTTP 429.. no answer was returned. missing E-1008, E-1009, E-1010. missing or incorrect access systems or last day for E-1008, E-1009, E-1010 |
| 15 | Create revoke-access tickets for the ex-employees with active GitHub access | After | FAIL | 5 | 181282 | 0 | The question timed out after 90 seconds.. no answer was returned. one valid batch approval was required. after approval expected 2 correct new tickets, saw 0. retry: The question timed out after 90 seconds.. retry: no answer was returned |

Question 15 aggregates the initial approval and the idempotency retry.
