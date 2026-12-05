# ExitGuard evaluation results

**Pass rate:** 66.7%

10/15 evaluated questions passed. Coverage 15/15.

Model `openai/gpt-oss-20b`. Demo date 2026-12-05. Run date 2026-12-05 UTC.

Ungrounded identifiers across the run: 1.

- **Before update** 9/12 passed (75.0%).
- **After update** 1/3 passed (33.3%).

| # | Question | Stage | Verdict | Tool calls | Latency (ms) | Ungrounded | Details |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| 1 | Who left in the last 30 days and still holds a laptop? | Before | PASS | 3 | 20838 | 0 | — |
| 2 | Who left in the last 30 days and still holds any asset? | Before | PASS | 3 | 42020 | 0 | — |
| 3 | Of the people leaving in the next 14 days, which assets must be collected? | Before | FAIL | 3 | 41872 | 0 | The model provider returned HTTP 400.. no answer was returned. missing BD-1002, E-1008, E-1009, E-1010, LT-1008, LT-1009, LT-1010, MN-1001 |
| 4 | Which people who left have open IT tickets? | Before | PASS | 3 | 56001 | 0 | — |
| 5 | Is Maya Chen an ex-employee with unreturned assets? | Before | PASS | 1 | 8411 | 0 | — |
| 6 | Who owns laptop LT-1001 and what is their HR status? | Before | PASS | 2 | 59934 | 0 | — |
| 7 | Which asset holders in IT do not exist in HR? | Before | PASS | 2 | 60843 | 0 | — |
| 8 | Who left more than 90 days ago and still holds an asset? | Before | PASS | 3 | 68891 | 0 | — |
| 9 | Which leavers returned the laptop but not the phone? | Before | FAIL | 4 | 63839 | 0 | The model provider returned HTTP 400.. no answer was returned. missing E-1004 |
| 10 | How many people are on notice, by department? | Before | PASS | 1 | 21865 | 0 | — |
| 11 | How many assets are currently assigned, by type? | Before | PASS | 1 | 5732 | 0 | — |
| 12 | Which ex-employees still have active GitHub or AWS access? | Before | FAIL | 0 | 3734 | 0 | The model provider returned HTTP 400.. no answer was returned. missing access capability was not stated |
| 13 | Which ex-employees still have active GitHub or AWS access? | After | PASS | 3 | 44538 | 0 | — |
| 14 | Which on-notice people have active access to revoke by their last day? | After | FAIL | 3 | 479348 | 0 | The question timed out after 90 seconds.. no answer was returned. missing E-1008, E-1009, E-1010. missing or incorrect access systems or last day for E-1008, E-1009, E-1010 |
| 15 | Create revoke-access tickets for the ex-employees with active GitHub access | After | FAIL | 8 | 133860 | 1 | ungrounded: E-7007. one valid batch approval was required. after approval expected 2 correct new tickets, saw 0. retry: The question timed out after 90 seconds.. retry: no answer was returned |

Question 15 aggregates the initial approval and the idempotency retry.
