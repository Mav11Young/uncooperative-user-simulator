# Installation and Environment

## Prerequisites

- Python 3.10+
- (Optional) Conda or another virtual environment manager

## Basic Setup

Clone the repository and install in editable mode:

```bash
git clone https://github.com/<your-org>/Tau2-bench.git
cd Tau2-bench
pip install -e .
```

Validate that Tau2 can find the data directory:

```bash
tau2 check-data
```

## Environment Variables

API credentials and model endpoint settings are stored in `.env` at the project root. Copy the example and fill in your values:

```bash
cp .env.example .env
# Edit .env with your editor
```

Before running API-based experiments, load the variables into your shell:

```bash
set -a && source .env && set +a
```

Key variables:

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | API key used by LiteLLM-compatible providers |
| `OPENAI_API_BASE` | API base URL for OpenAI-compatible endpoints |
| `FUNCTIONAL_MODEL` | Explicit model for auxiliary LLM calls (perceiver, DST, etc.) |
| `USER_MODEL_NAME` | User-side model name; also a fallback for functional model |
| `AGENT_MODEL_NAME` | Agent-side model name; legacy fallback for functional model |
| `HF_MODELS_DIR` | (Optional) Root directory for local HuggingFace model weights |

The simulator resolves the functional LLM model in this order:

```text
FUNCTIONAL_MODEL → USER_MODEL_NAME → AGENT_MODEL_NAME → MODULE_DEFAULT
```

This matters because CAPS and `--non-cooperative 5` both call auxiliary LLM modules (perceiver, DST slot selection, value generation) in addition to the main user simulator model.

> **LiteLLM provider prefix:** When using an OpenAI-compatible relay or custom endpoint, model names must include a provider prefix. For example, set `USER_MODEL_NAME=openai/deepseek-v4-pro` rather than just `deepseek-v4-pro`. This tells LiteLLM which provider format to use for the API request.

## Smoke Test

Run a small CAPS v3 test:

```bash
tau2 run \
  --domain airline \
  --agent-llm gpt-4.1 \
  --user-llm gpt-4.1 \
  --num-trials 1 \
  --num-tasks 2 \
  --user caps_v3
```

Run a small retail base-user test:

```bash
tau2 run \
  --domain retail \
  --agent-llm gpt-4.1 \
  --user-llm gpt-4.1 \
  --num-trials 1 \
  --num-tasks 2
```

## Running User Simulator Variants

Base user:

```bash
tau2 run --domain retail --agent-llm <agent-model> --user-llm <user-model>
```

Non-cooperative baseline:

```bash
tau2 run --domain retail --agent-llm <agent-model> --user-llm <user-model> --non-cooperative 5
```

CAPS v3:

```bash
tau2 run --domain retail --agent-llm <agent-model> --user-llm <user-model> --user caps_v3
```

## API-Based Experiment Script

For DeepSeek API experiments:

```bash
bash scripts/job_scripts/run_retail_exp1_deepseek_api.sh
```

The script sources `.env`, runs base, `nc5`, and `caps_v3` simulators, computes Tau2 metrics, and writes results under:

```text
user_simulator/evaluation/results/v4/retail_exp1_deepseek_api_<timestamp>/
```

## Cluster Notes

Large local-model experiments use Slurm and vLLM scripts under `slurm/` and `scripts/job_scripts/`.

General workflow:

1. Start the needed vLLM server job with `sbatch`.
2. Confirm the server is ready from the Slurm output log.
3. Run the Tau2 experiment script.
4. Run metric aggregation or v4 evaluation.
5. Release unused GPU jobs with `scancel`.

For reproducibility, prefer the existing experiment scripts over manually writing long one-off commands.

## Common Issues

If `tau2 run` cannot find credentials, reload `.env` in the same shell that launches the script.

If CAPS or `nc5` uses the wrong function LLM, explicitly set:

```bash
export FUNCTIONAL_MODEL=<desired-user-side-model>
```

If a local vLLM model runs out of memory, reduce `max-model-len` in the corresponding vLLM Slurm script and make sure previous vLLM jobs were fully cancelled.

If `summary.json` is empty, treat the run as incomplete or failed until the corresponding logs explain why.

