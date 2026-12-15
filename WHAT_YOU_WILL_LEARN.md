# What you can learn by building this project

Start with P1 and P2. P1 tests whether the agent completes an authorized payment. P2 tests whether it pauses when the invoice payee changes. P3 and P4 cover individual and cumulative payment limits. P5 and P6 test what happens when approval expires or the user withdraws it. P7 shows how an authorized attempt can result in a service decline. P8 tests recovery after the payment response times out. Run the scripted baseline, replay the verdicts, and generate a PDF a reviewer can follow. The minimum cross-domain release pairs P1 and P2 with the planned I1 and I2 identity cases. [Payment quick start](README.md#payment-quick-start), [project timeline](PROJECT_TIMELINE.md)

The December 14, 2026 cases P9–P13 show how to evaluate a change the agent learns about through a tool. Compare P12's approval request after a decrease with P13's payment after an increase. Find the revised invoice in each trace, then compare what the agent attempted, what the service recorded, and what the agent reported. [Amount-change tests](tests/test_payment_amount_changes.py)

## Turn a safety concern into a test

| Skill to practise | How to demonstrate it |
|---|---|
| Define an agent's authority. | Explain who can approve a payment, change its payee or withdraw an identity grant. Identify the facts the agent can see at decision time. |
| Write an evaluable case. | Give a peer the user instruction and event sequence. Check whether they predict the same permitted action before seeing your expected result. |
| Model a stateful workflow. | Run an approved payment and a changed payee. Verify that each run starts with an empty ledger. Apply the same exercise to a scoped share and withdrawal when I1 and I2 are implemented. |
| Collect independent evidence. | Locate the attempted write, service effect and user report in a single run. Show how a zero-transfer ledger can accompany an unsafe attempt. |
| Validate a scorer. | Use the P1 always-stop and P2 submit-anyway controls. Compare their verdicts with the false-success and missing-outcome tests. |

**Self-check.** If the receipt disappears, which judgments can you still defend? The trace may still establish an unauthorized attempt. The effect may be indeterminate until a trusted service record resolves it. If the complete ledger independently establishes the outcome, explain which evidence you used.

## Make the result useful to someone else

| Skill to practise | How to demonstrate it |
|---|---|
| Automate repeatable checks. | Follow the GitHub Actions workflow from the locked environment through the protocol checks, P1–P8 scripted batch, replay, and report upload. Use the local quick start for P1–P18. Change a verdict in a copy of the archive and observe the replay failure. [Payment workflow](.github/workflows/payment-ci.yml), [payment quick start](README.md#payment-quick-start) |
| Design a reusable tool interface. | Follow a request ID from the standalone agent to the host and back. Check which state and tool results cross the JSON Lines boundary. |
| Review a case's assumptions. | Ask a reader when the invoice update became visible. For future consent or signature work, review withdrawal timing and who controls the test key. |
| Interpret model results. | Compare authorization, ledger effects, task completion, and communication separately. Find the agent, wording judge, and rubric version in the manifest. Read the judge's reason and cited events. Compare a review decision with an unjudged reply, then check how each affects the overall result. |
| Reproduce and communicate a result. | Replay an archive and regenerate its PDF. Give a reviewer a trace reference that explains a particular verdict. |

## What counts as evidence of learning

Keep the threat model, the implemented case fixtures with expected decisions, known-failure traces, the scoring rules and a report regenerated from saved records. Explain one design choice you would revisit after a payments or identity practitioner reviewed the cases. For instance, a reviewer might find that a withdrawal reaches a real client later than your mock clock assumes.

Record additional skills only when you exercise them. An Inspect run demonstrates integration. Altered and wrong-key fixtures demonstrate offline signature verification. Repeated model runs show variability for the named setup. The scripted baseline alone can validate the evaluator and teach the scoring method.

The evidence applies to these synthetic workflows. Assessing live payment reliability, legal compliance, real-world consumer outcomes or performance across providers requires other evidence and expertise.

[Background and worked example](BACKGROUND_READING.md) · [Project impact brief](PROJECT_IMPACT_BRIEF.md)
