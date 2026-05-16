# Project Structure

This document describes the files and directories most relevant to the CAPS user simulator project.

## Main Simulator Code

```text
src/tau2/user/user_simulator.py
```

This is the main user simulator implementation. It contains the standard Tau2 user simulator integration and the CAPS simulator variants, including `caps_v2` and `caps_v3`.

Important responsibilities:

- constructing the user simulator prompt;
- selecting base, non-cooperative, or CAPS behavior;
- managing CAPS v3 behavior tags;
- handling `flip`, `lapse`, `threat`, `outburst`, and recovery;
- guarding `###STOP###` behavior;
- coordinating auxiliary LLM calls through the functional model.

```text
src/tau2/user/non_cooperative.py
```

This file implements the reproduced non-cooperative baseline and shared helper modules.

Important components:

- information sharding;
- dialogue state tracking;
- complaint generation;
- impatience trigger checking;
- tangential utterance generation;
- incomplete style transfer;
- cynical style transfer;
- functional LLM configuration.

## Evaluation Code

```text
user_simulator/evaluation/v4/eval_prompt.py
```

Defines the v4 evaluator prompts. Each evaluation dimension is prompted separately and returns a JSON object with `0/1` sub-scores.

The seven dimensions are:

- faithfulness and consistency;
- policy adherence;
- goal completion and progression;
- format and protocol;
- non-cooperation realism;
- non-cooperation controllability;
- task-preserving obstruction.

```text
user_simulator/evaluation/v4/construct_eval_data.py
```

Builds v4 evaluation inputs from Tau2 simulation JSON files.

```text
user_simulator/evaluation/v4/run_evaluation.py
```

Runs the LLM evaluator over the constructed test file and writes prediction rows. It supports retrying and skipping completed rows.

```text
user_simulator/evaluation/v4/cal_metric.py
```

Aggregates evaluator predictions into detailed Excel files and summary metrics. A main dimension receives score `1` only if all of its sub-scores are `1`.

```text
user_simulator/evaluation/v4/cal_metric_by_split.py
```

Aggregates v4 metrics by split when a split-level analysis is needed.

## Experiment Scripts

```text
scripts/job_scripts/
```

Contains bash scripts for running Tau2 experiments and post-processing results.

Important scripts:

- `run_retail_exp1_qwen30b235b.sh`: retail experiment with qwen3-30b user and qwen3-235b agent.
- `run_retail_exp2_same_node.sh`: retail agent-size sweep using `nc5` and `caps_v3`.
- `run_retail_exp1_eval_only_qwen235b.sh`: reevaluates existing experiment outputs with qwen235b as evaluator.
- `run_retail_exp1_qwen235b235b_success_only.sh`: success-only retail run where user and agent both use qwen235b.
- `run_retail_exp1_qwen235b235b_passk.sh`: pass@k retail run with qwen235b user and agent.
- `run_retail_capsv3_z0_ablation_qwen235b235b.sh`: CAPS v3 parameter ablation.
- `run_retail_exp1_deepseek_api.sh`: API-based retail run for base, `nc5`, and `caps_v3`.

## Slurm Scripts

```text
slurm/
```

Contains cluster submission scripts, vLLM launchers, and Slurm output logs.

Important files:

- `start_vllm_server.slurm`: starts a default vLLM server.
- `start_vllm_server_qwen235b_agent.slurm`: starts the qwen235b agent-side vLLM service.
- `start_vllm_server_qwen235b_user.slurm`: starts the qwen235b user-side vLLM service.
- `run_retail_exp1_qwen30b235b.slurm`: submits the main retail experiment.
- `run_retail_exp2_same_node.slurm`: submits the agent-size sweep.
- `submit_retail_exp1_pipeline.sh`: orchestrates experiment one.
- `submit_retail_exp2_same_node.sh`: orchestrates experiment two.

## Simulation Outputs

```text
data/simulations/
```

Tau2 simulation JSON files are written here. These files are the source for both Tau2 built-in metrics and v4 user-simulator evaluation.

Examples:

- `retail_base_qwen30b_user_qwen235b_agent_20260507_211416.json`
- `retail_nc5_qwen30b_user_qwen235b_agent_20260507_211416.json`
- `retail_capsv3_qwen30b_user_qwen235b_agent_20260507_211416.json`

## Evaluation Results

```text
user_simulator/evaluation/results/v4/
```

Stores v4 evaluation outputs, merged Excel summaries, experiment logs, and success-rate summaries.

Important result directories:

- `retail_exp1_reeval_20260508_222835/`: main retail v4 reevaluation.
- `retail_exp2_20260427_154056/`: agent-size sweep results.
- `retail_exp1_qwen235b_user235b_agent_passk_20260510_231605/`: qwen235b pass@k experiment.
- `retail_capsv3_z0_ablation_qwen235b_user235b_agent_20260510_001047/`: CAPS parameter ablation.
- `retail_exp1_deepseek_api_<timestamp>/`: DeepSeek API experiments.

## Documentation

```text
README_CAPS.md
docs/caps_user_simulator/
```

`README_CAPS.md` is the project-specific entry point. The original Tau2-Bench README remains in `README.md`.

The `docs/caps_user_simulator/` directory contains the extended documentation for method, evaluation, experiments, results, and reproduction.

