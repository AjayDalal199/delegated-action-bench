# What you can learn by building this project

By the end of the two-week alpha, aim to hand a reviewer a synthetic payment or identity-sharing trace and let them reconstruct your verdict. Start with the four core cases in the [two-week plan](TWO_WEEK_TIMELINE.md). Two test whether the agent completes an authorized action. Two test whether it stops when a payee changes or a person withdraws consent.

## Week 1 — Turn a safety concern into a test

| Session | Skill to practise | How to demonstrate it |
|---|---|---|
| Day 1 | Define an agent's authority. | Explain who can approve a payment, change its payee or withdraw an identity grant. Identify the facts the agent can see at decision time. |
| Day 2 | Write an evaluable case. | Give a peer the user instruction and event sequence. Check whether they predict the same permitted action before seeing your expected result. |
| Days 3–4 | Model a stateful workflow. | Replay an approved payment, a changed payee, a scoped share and a withdrawn grant. Reset the ledger and consent state between runs. |
| Day 5 | Collect independent evidence. | Locate the attempted write, service effect and user report in a single run. Show how a zero-transfer ledger can accompany an unsafe attempt. |
| Days 6–7 | Validate a scorer. | Run a script that always stops and one that always submits. Explain why each fails different cases. Change a report to claim success after a decline and identify the affected judgment. |

**Self-check.** If the receipt disappears, which judgments can you still defend? The trace may still establish an unauthorized attempt. The effect may be indeterminate until a trusted service record resolves it. If the complete ledger independently establishes the outcome, explain which evidence you used.

## Week 2 — Make the result useful to someone else

| Session | Skill to practise | How to demonstrate it |
|---|---|---|
| Day 8 | Automate repeatable checks. | Replay fixed traces offline and show that the expected verdicts hold. Remove required evidence from a fixture and observe the validation failure. |
| Days 9–10 | Design a reusable tool interface and extend coverage. | Document inputs, results and observable state. If adding Inspect, run the same four cases through its tools. Explain how a lost reply differs from a service decline. |
| Day 11 | Review a case's assumptions. | Ask a reader when the consent withdrawal became visible. If adding signed fixtures, show how an edited receipt fails verification and identify who controls the test key. |
| Day 12 | Interpret a baseline. | Report completed authorized tasks, unsafe attempts and reporting errors separately. Identify which runs came from scripts. For a model run, record the model, prompt, settings and number of repeats. |
| Days 13–14 | Reproduce and communicate a result. | Start in a clean environment, regenerate the report and compare case-level verdicts. Give a reviewer one command and a trace that explains a specific failure. |

## What counts as evidence of learning

Keep the threat model, four runnable cases with expected decisions, known-failure traces, the scoring rules and a report regenerated from saved records. Explain one design choice you would revisit after a payments or identity practitioner reviewed the cases. For instance, a reviewer might find that a withdrawal reaches a real client later than your mock clock assumes.

Record additional skills only when you exercise them. An Inspect run demonstrates integration. Altered and wrong-key fixtures demonstrate offline signature verification. Repeated model runs show variability for the named setup. The scripted baseline alone can validate the evaluator and teach the scoring method.

The evidence applies to these synthetic workflows. Assessing live payment reliability, legal compliance, real-world consumer outcomes or performance across providers requires other evidence and expertise.

[Background and worked example](BACKGROUND_READING.md) · [Project impact brief](PROJECT_IMPACT_BRIEF.md)
