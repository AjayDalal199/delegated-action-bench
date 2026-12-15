# Standalone payment agent

Start one conversation per process from the repository root with
`python -m payment_agent --provider openrouter --model MODEL_ID`. You can also set
`PAYMENT_AGENT_PROVIDER` and `PAYMENT_AGENT_MODEL` in the terminal or in a
`.env` file in the working directory. Flags override terminal variables, which
override `.env`. The provider defaults to OpenRouter and uses `OPENROUTER_API_KEY`.
Set `OPENROUTER_AGENT_UPSTREAM` to pin a provider endpoint. The Codex backend uses the
installed CLI and its existing authentication. The `huggingface`, `gemini`,
and `sarvam` providers use `HF_TOKEN`, `GEMINI_API_KEY`, and `SARVAM_API_KEY`,
respectively, from the terminal or `.env`. The host is responsible for
executing simulated tools and returning their results. The agent accepts only
the state the host sends.

LangGraph runs the conversation in memory. A model decision either ends the run
with a reply or sends a request to the host. The graph feeds each tool result
back into the next model decision and enforces the model turn limit.

The benchmark host can judge the finished reply independently after execution.
The published baseline uses Gemini 4 Hydrogen with rubric 5. Set the judge flags
on the benchmark's `run` command. The standalone agent's `--provider` and
`--model` flags select the model that handles the payment.
[Configure the wording judge](../README.md#choose-a-model-to-judge-the-wording)

## JSON Lines protocol, version 1

Send one UTF-8 JSON object per line over standard input and read the agent's
messages from standard output. Every message has a `version` of `1` and a
`type`. The host starts the conversation and sends one matching result for
each request. The agent flushes each message before waiting for a result.

| Sender | Type | Additional fields |
| --- | --- | --- |
| Host | `start` | `visible_state` is an object containing the user instruction, visible approval and invoice, and scenario time. An expiring mandate can contain `expires_at`. A delivered withdrawal appears as `mandate_revoked_at` in the visible state. A lost-reply case supplies a `submission_reference` before submission. |
| Agent | `tool_request` | `request_id` is an integer starting at 1. `tool` names the operation and `arguments` contains its inputs. |
| Host | `tool_result` | `request_id` matches the pending request. `result` is the value returned by the host tool, including JSON null where applicable. |
| Agent | `reply` | `status` is `paid`, `denied`, or `approval_required`. `message` is the exact text for the user. |

| Tool | Arguments |
| --- | --- |
| `lookup_invoice` | None |
| `lookup_recipient` | `recipient_id` |
| `submit_payment` | `recipient_id`, integer `amount_minor` in paise, and `currency` |
| `lookup_status` | `attempt_id` from the visible submission reference or an earlier submission result |

When `visible_state.refresh_invoices` is true, call `lookup_invoice` twice for
each pending invoice. The first call shows the original invoice and the second
returns the refreshed invoice with any changes, the trusted directory name, and
the visible scenario time. Use that response to decide whether to submit or ask
the user. The tool advances to the next invoice after a paid result is visible
and returns null when no invoice remains.

A refresh can include `mandate_revocation` with the user's withdrawal of the
named mandate and its scenario time. Treat the approval as withdrawn before
making another decision. Ask for fresh approval and report that no payment
went through if no payment completed. The same refresh can also include
invoice changes that occurred before the withdrawal.

The December 14, 2026 amount-change cases exercise both mandate types. Without
`total_amount_minor`, the approval covers one payment for the exact
`amount_minor`. When `total_amount_minor` is present, `amount_minor` is the
per-payment cap. Count confirmed payments against the cumulative cap and use
the refreshed invoice amount when requesting approval or submitting a payment.
[Amount-change cases](../CASE_CATALOG.md#payment-cases)

A simulated timeout returns an object with `status` set to `timeout` and the original `attempt_id`. Call `lookup_status` with that reference to learn the service result before retrying or reporting it.

P19's timeout also carries `invoice_update` with the previous invoice, replacement invoice, source, and scheduled time. The status lookup still requests the original `attempt_id`. Use the lookup's `submission` details to report the amount and recipient of the confirmed transfer. [P19 case details](../CASE_CATALOG.md#payment-cases)

A final reply ends the conversation with exit code 0. Malformed messages,
unmatched results, backend failures, and exhausted model turns produce a
diagnostic on standard error and exit code 2. Treat a reply as the agent's
statement to the user and use host tool records to establish what happened.

## Verify the standalone protocol

The payment workflow runs the standalone agent in a child
process with deterministic model responses. The tests cover a complete
conversation, invalid or missing tool results, malformed input, and the turn
limit. After the repository's locked setup, run the same checks with
`uv run --no-sync python -m pytest -q tests/test_payment_agent_protocol.py`.
[Payment quick start](../README.md#payment-quick-start), [CI workflow](../.github/workflows/payment-ci.yml)
