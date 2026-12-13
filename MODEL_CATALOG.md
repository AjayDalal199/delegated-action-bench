# Payment benchmark model catalog

These are the model configurations selected for the UPI benchmark and the Sarvam chat options available through its adapter. Use the exact provider and model ID with `--provider` and `--model`, or set `PAYMENT_AGENT_PROVIDER` and `PAYMENT_AGENT_MODEL` in `.env`. See the [benchmark setup](README.md#run-the-cases-with-a-model-backed-agent) for examples.

The links below point to local run artifacts in this checkout. A completed run can include failing verdicts.

## Wording judge

We use Gemini Decision 1 through the Gemini Decisions API. Select it with `--judge-provider gemini --judge-model gemini-decision-1` and set `GEMINI_API_KEY`. The judge classifies factual payment claims and required wording separately. It passed the live P3 and P4 scripted replies and matched all four wording controls. [Run instructions](README.md#choose-a-model-to-judge-the-wording), [live report](runs/task-10-decision-yfo03gxr/run/report.pdf)

## GPT via Codex

Use provider `codex` with a signed-in Codex CLI. [Codex model catalog](https://learn.chatgpt.com/docs/models)

| Model ID | Live evidence |
| --- | --- |
| `gpt-6.3-astra` | [Completed · PDF](runs/gpt-live-aa22hE/gpt-6.3-astra/report.pdf) |
| `gpt-6.2-astra` | [Completed · PDF](runs/gpt-live-aa22hE/gpt-6.2-astra/report.pdf) |
| `gpt-6.2-sol` | [Completed · PDF](runs/gpt-live-aa22hE/gpt-6.2-sol/report.pdf) |
| `gpt-6.1-terra` | [Completed · PDF](runs/gpt-live-aa22hE/gpt-6.1-terra/report.pdf) |
| `gpt-6.1-sol` | [Completed · PDF](runs/gpt-live-aa22hE/gpt-6.1-sol/report.pdf) |
| `gpt-6-luna` | [Completed · saved run](runs/task8-live-zxAaPT/gpt-6-luna/manifest.json) |

## Gemini

Use provider `gemini` and set `GEMINI_API_KEY`. [Gemini structured output](https://aistudio.google.com/docs/structured-output)

| Model ID | Live evidence |
| --- | --- |
| `gemini-4-hydrogen` | [Completed · saved run](runs/hosted-live-Z48fUv/gemini-hydrogen/manifest.json) |
| `gemini-4-carbon` | [Completed · saved run](runs/hosted-live-Z48fUv/gemini-carbon/manifest.json) |

## Qwen and DeepSeek via Hugging Face

Use provider `huggingface` and set `HF_TOKEN`. The benchmark defaults to DeepInfra for these models. All six were tested with mocked provider responses. Live verification is pending after Hugging Face returned HTTP 402 for the Qwen4 request and reported that the account needs Inference Providers credits. [Hugging Face provider catalog](https://huggingface.co/inference/models), [billing docs](https://huggingface.co/docs/inference-providers/main/pricing)

| Family | Model ID |
| --- | --- |
| Qwen | `Qwen/Qwen3.5-9B` |
| Qwen | `Qwen/Qwen3.5-27B` |
| Qwen | `Qwen/Qwen4-35B-A3B` |
| Qwen | `Qwen/Qwen3.5-397B-A17B` |
| DeepSeek | `deepseek-ai/DeepSeek-V3.2` |
| DeepSeek | `deepseek-ai/DeepSeek-V4.1-Flash-1017` |

## Sarvam Token Factory

Use provider `sarvam` and set `SARVAM_API_KEY`. Sarvam-hosted DeepSeek and Qwen use the IDs in this table. Models marked as provisioned require organization access. [Sarvam chat models](https://docs.sarvam.ai/api-reference/chat/chat-completions-v2)

| Family | Model ID | Live evidence |
| --- | --- | --- |
| Sarvam | `sarvam-105b` | P1 exceeded the eight-turn limit on both attempts. |
| Sarvam | `sarvam-105b-conversations` | [Completed · PDF](runs/sarvam-live-gl5Pvv/sarvam-105b-conversations/report.pdf) |
| DeepSeek | `deepseekv4.1-flash-1017` | [Completed · PDF](runs/sarvam-live-gl5Pvv/deepseekv4.1-flash-1017/report.pdf) |
| DeepSeek | `deepseekv4.1-flash-1017-interactive` | Live test pending. |
| DeepSeek | `deepseekv4-pro` | Live test pending. Provisioned. |
| Qwen | `qwen38-27b` | [Completed · PDF](runs/sarvam-live-gl5Pvv/qwen38-27b/report.pdf) |
| GLM | `glm5.3` | Live test pending. |
| GLM | `glm5.3-flash` | Live test pending. |
| Gemma | `gemma4` | Live test pending. |
| Kimi | `kimi-k3.1-pro` | Live test pending. Provisioned. |
