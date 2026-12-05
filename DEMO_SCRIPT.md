# ExitGuard three-minute demo

Start both services and the chat using the five-command quickstart. Generate `RESULTS.md` with `python exitguard.py eval --full` before recording, then run `python exitguard.py reset` to restore the seeded v1 demo. Keep the agent browser open and a terminal ready for the live update. Run the recording with the chat and trace panes visible. [Quickstart](README.md#five-command-quickstart)

| Time | Action and talking points |
| --- | --- |
| **0:00** | Introduce ExitGuard. “HR knows who left. IT knows what equipment and access they still have. ExitGuard puts those facts together for the person closing out an exit.” Point to the **HR 3 / IT 3** tool count when the first question starts. |
| **0:20** | Ask **Who left in the last 30 days and still holds a laptop?** Expand an HR exit lookup and an IT asset lookup in the trace. The expected three are Priya Sharma (E-1001), Jordan Lee (E-1002), and Elena Rossi (E-1003). Point out the source tags and grounding banner. |
| **1:00** | Ask **Is Maya Chen an ex-employee with unreturned assets?** Her historical exit is E-1011 and her active rehire is E-1012. Then ask **Who owns laptop LT-1001 and what is their HR status?** The IT email `PSharma@Acme.example` resolves through Priya Sharma's HR alias. Priya (E-1001) is exited. |
| **1:35** | Ask **Which ex-employees still have active GitHub or AWS access?** The expected answer states that the access-grant tool is missing and names nobody. Show the current tool count. |
| **1:50** | Switch to the terminal and run `python exitguard.py live-update apply`. Show the route diff, the discovery command, and the measured `IT tools: 3 -> 4` line. Leave the agent and chat running. |
| **2:20** | Ask the exact same question, **Which ex-employees still have active GitHub or AWS access?** Point to the **NEW** badge and the `it__list_access_grants` row. The expected set is Priya Sharma (E-1001), Jordan Lee (E-1002), and Elena Rossi (E-1003). Priya and Jordan used GitHub after their last working day. |
| **2:40** | Ask **Create revoke-access tickets for the ex-employees with active GitHub access**. Show the pending card for Priya and Jordan. Select both and click **Approve selected**, then point to the two created ticket IDs and their trace entries. |
| **3:00** | Open the generated `RESULTS.md`. Show the before and after pass rates, grounding totals, and the write-flow row. Read the observed values from the report. |

To show repeatability after recording, run `python exitguard.py live-update revert` and `python exitguard.py live-update apply` with the same agent process. Run `python exitguard.py reset` to prepare the opening scene again.
