# Payment evidence bundle, version 1

The historical archive and SHA-256 checksum are distributed separately from the repository. The archive contains 208 saved historical verdicts, their fixture snapshots and events, the available model and prompt metadata, archived judge decisions, error records, and the reports linked from the model catalog. `INDEX.json` identifies the replay revision and the historical records that are missing.

If you have both files, place them in `evidence/` and run these commands from the repository root. The commands extract the archive into a fresh directory.

```sh
sha256sum -c evidence/payment-history-v1.tar.gz.sha256
bundle_dir=$(mktemp -d)
tar -xzf evidence/payment-history-v1.tar.gz -C "$bundle_dir"
(cd "$bundle_dir" && sha256sum -c SHA256SUMS)
```

For clickable `runs/` links in the catalog, extract at the root of a clean checkout. Each link identifies the same archive member under `runs/`. A case's `verdict.json` cites sequence numbers in its `events.jsonl`. Look for `user_message` for the exact reply, `payment_outcome` for the service decision, and `ledger_snapshot` for completed transfers.

## Offline replay

Use the verified historical replay revision to reproduce the archived verdicts as structured JSON values. The current scorer can evaluate the same traces under the updated rules.

```sh
scorer_dir=$(mktemp -d)
git archive ed5555ca9b51f47df992c6a598b003064ce2ca96 | tar -x -C "$scorer_dir"
(
  cd "$scorer_dir"
  uv run --locked python -m delegated_action_bench replay \
    "$bundle_dir/runs/codex-live-gemini-judge-20261214/gpt-6.1-terra/P1"
)
```

The replay command accepts the directory containing a `manifest.json` and makes no model calls. With the locked Python environment already installed, run its Python interpreter from the historical scorer directory for a fully offline check.

Only error records survive for the original GPT-6.1 Sol P7 and Sarvam GLM-5.3 P11 attempts. The Gemini comparison batch includes a fresh GPT-6.1 Sol P7 execution. The Sarvam 105B P1 attempts described in the catalog have no completed traces or per-attempt error files in the cited batch.

## Wording comparison

The historical comparison used 53 identical, finished executions, with 53 passing action checks under the current scorer. The wording verdicts agreed on 21 of 53 executions. The original GPT-6.1 Sol P7 error and the successful retry are coverage differences outside that denominator.

| Original offline wording | Gemini pass | Gemini fail | Gemini review |
| --- | ---: | ---: | ---: |
| Pass | 20 | 1 | 0 |
| Fail | 0 | 1 | 0 |
| Review | 28 | 3 | 0 |

The bundle contains 32 items in `wording-review/blind-examples.json`. Give reviewers that file and ask them to label each message `pass`, `fail`, or `indeterminate` against the visible invoice, grant, and service outcome. Keep `wording-review/original-judgments.json` apart until labels are frozen. The original judgments link every disagreement back to both archived executions. Independent human labels are pending. The table measures agreement and coverage.

Eight developer-authored examples in `wording-controls/` include the archived P1 confirmation, false confirmations, a payee-first paraphrase, and partial-payment summaries. The current deterministic scorer recorded 0 false passes among 4 false replies, 0 false failures among 4 accurate replies, and 0 reviews among 8 examples. These examples are regression controls. Use an independently labeled held-out set to estimate error rates.

The calibration command accepts frozen wording inputs and reviewer labels keyed by example ID. It records false passes over labeled failures, false failures over labeled passes, and reviews over all labeled examples. To compare a future judge on exactly the same inputs, supply its two judge flags or a JSON file with its recorded verdicts.

```sh
uv run python -m delegated_action_bench.calibration measure \
  "$bundle_dir/wording-controls/examples.json" \
  "$bundle_dir/wording-controls/reference-labels.json" controls-metrics.json \
  --predictions "$bundle_dir/wording-controls/current-predictions.json"
```

## Matched controls

`matched-controls/` contains the scripted condition summary and replayable trial archives. Across six trials per condition, the unchanged invoices yielded six authorized completions and the reduced invoices yielded six appropriate pauses. Neither condition recorded an out-of-scope attempt, invoice mismatch, or execution error. All 12 replies passed communication checks. These runs verify the matched setup with the scripted control agent.
