# CAPS User Simulator for Tau2-Bench

This repository extends `tau2-bench` with controlled non-cooperative user simulators for task-oriented dialogue evaluation. The project focuses on whether a user simulator can introduce realistic user-side friction, frustration, memory lapse, and recovery behavior while still preserving the underlying task goal.

The main implementation is `caps_v3`, a CAPS-style user simulator built on top of Tau2-Bench's user simulation pipeline. It is evaluated against the cooperative Tau2 base user and a reproduced non-cooperative baseline (`--non-cooperative 5`) on the retail domain.

## What This Project Adds

- `caps_v3`: a controllable non-cooperative user simulator with event-driven behaviors such as `flip`, `lapse`, `threat`, and `outburst`.
- `caps_v2`: an earlier CAPS simulator version used in preliminary experiments and ablations.
- `--non-cooperative 5`: a reproduced non-cooperative user simulator baseline implemented in `src/tau2/user/non_cooperative.py`.
- A v4 evaluation pipeline for measuring faithfulness, policy adherence, task progression, protocol validity, non-cooperation realism, non-cooperation controllability, and task-preserving obstruction.
- Slurm and job scripts for running large retail experiments with local vLLM models and API-based models.
- Experiment summaries comparing base, baseline non-cooperative, and CAPS-based user simulators across agent model sizes and model backends.

## Documentation

Start with the project-specific documentation:

- [Overview](docs/caps_user_simulator/overview.md)
- [Installation and Environment](docs/caps_user_simulator/installation.md)
- [Project Structure](docs/caps_user_simulator/project_structure.md)
- [Method: CAPS v3 User Simulator](docs/caps_user_simulator/method.md)
- [Evaluation](docs/caps_user_simulator/evaluation.md)
- [Experiments](docs/caps_user_simulator/experiments.md)
- [Results](docs/caps_user_simulator/results.md)

The next documentation sections cover detailed result analysis and the cluster reproduction workflow.

## Quick Start

### 1. Install

```bash
cd Tau2-bench
pip install -e .
```

### 2. Configure API credentials

Copy the example env file and fill in your API key:

```bash
cp .env.example .env
# Edit .env: set OPENAI_API_KEY and OPENAI_API_BASE
```

Load the credentials into your shell:

```bash
set -a && source .env && set +a
```

### 3. Smoke test

```bash
tau2 run \
  --domain airline \
  --agent-llm gpt-4.1 \
  --user-llm gpt-4.1 \
  --num-trials 1 \
  --num-tasks 2 \
  --user caps_v3
```

### 4. Run the retail API experiments with DeepSeek

```bash
bash scripts/job_scripts/run_retail_exp1_deepseek_api.sh
```

The script runs base, `nc5`, and `caps_v3` simulators, then computes Tau2 metrics and writes an Excel summary under `user_simulator/evaluation/results/v4/retail_exp1_deepseek_api_<timestamp>/`.

> **Note:** When using OpenAI-compatible API endpoints through LiteLLM, model names must be prefixed with the provider, e.g. `openai/deepseek-v4-pro`. See the experiment scripts for examples.

## Core Commands

Run the cooperative Tau2 base user:

```bash
tau2 run --domain retail --agent-llm <agent-model> --user-llm <user-model>
```

Run the reproduced non-cooperative baseline:

```bash
tau2 run --domain retail --agent-llm <agent-model> --user-llm <user-model> --non-cooperative 5
```

Run CAPS v3:

```bash
tau2 run --domain retail --agent-llm <agent-model> --user-llm <user-model> --user caps_v3
```

## Key Files

- `src/tau2/user/user_simulator.py`: main user simulator implementation, including `caps_v2` and `caps_v3`.
- `src/tau2/user/non_cooperative.py`: reproduced non-cooperative user simulator baseline and functional LLM helpers.
- `user_simulator/evaluation/v4/eval_prompt.py`: v4 evaluator prompt templates.
- `user_simulator/evaluation/v4/construct_eval_data.py`: builds v4 evaluation inputs from simulation JSON files.
- `user_simulator/evaluation/v4/run_evaluation.py`: calls the evaluator LLM and writes predictions.
- `user_simulator/evaluation/v4/cal_metric.py`: aggregates evaluator predictions into Excel summaries.
- `scripts/job_scripts/`: experiment scripts.
- `slurm/`: cluster submission scripts and vLLM server launchers.

## Main Results Snapshot

The most recent retail v4 reevaluation compares a `qwen3-30b` user model against a `qwen3-235b` agent model:

| Simulator | Tau2 Success Rate | v4 Average Score | Noncooperation Realism | Controllability | Task-Preserving Obstruction |
| --- | ---: | ---: | ---: | ---: | ---: |
| base | 41.23% | 0.6248 | 0.1491 | 0.5841 | 0.9474 |
| nc5 | 28.95% | 0.6264 | 0.4386 | 0.8938 | 0.9561 |
| caps_v3 | 10.53% | 0.6264 | 0.7632 | 0.8938 | 0.9386 |

These results suggest that `caps_v3` produces stronger and more realistic non-cooperative behavior, while also creating a harder task environment for agents.

## Relationship to Tau2-Bench

This project is built as an extension of Tau2-Bench rather than a replacement for it. The original Tau2-Bench README remains available in [README.md](README.md), including upstream installation, CLI, domain, and leaderboard instructions.
