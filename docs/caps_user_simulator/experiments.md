# Experiments

This document summarizes the experiment groups and identifies which results are complete enough for reporting.

> **Note:** Simulation output files (`data/simulations/`) and evaluation results (`user_simulator/evaluation/results/`) are excluded from version control via `.gitignore` due to their size. The paths below describe the local directory structure that is created when you run the experiments yourself.

Unless otherwise stated, the domain is `retail` and the task split is `base`. A complete single-trial retail run contains 114 simulations. A complete 3-trial pass@k run contains 342 simulations.

## Main Experiment 1: User Simulator Comparison

This experiment compares three user simulators under the same agent setting:

- `base`: cooperative Tau2 user;
- `nc5`: reproduced non-cooperative baseline with `--non-cooperative 5`;
- `caps_v3`: CAPS v3 user simulator.

Configuration:

```text
domain: retail
user model: qwen3-30b
agent model: qwen3-235b
simulators: base, nc5, caps_v3
evaluation: Tau2 metrics + v4 LLM evaluation
```

Main result directory:

```text
user_simulator/evaluation/results/v4/retail_exp1_reeval_20260508_222835/
```

Important files:

```text
retail_exp1_reeval_20260508_222835_results.xlsx
summary.tsv
```

The corresponding simulation files are:

```text
data/simulations/retail_base_qwen30b_user_qwen235b_agent_20260507_211416.json
data/simulations/retail_nc5_qwen30b_user_qwen235b_agent_20260507_211416.json
data/simulations/retail_capsv3_qwen30b_user_qwen235b_agent_20260507_211416.json
```

Summary:


| Simulator | Tau2 success rate | v4 average score | Noncooperation realism | Controllability | Task-preserving obstruction |
| --------- | ----------------- | ---------------- | ---------------------- | --------------- | --------------------------- |
| base      | 41.23%            | 0.6248           | 0.1491                 | 0.5841          | 0.9474                      |
| nc5       | 28.95%            | 0.6264           | 0.4386                 | 0.8938          | 0.9261                      |
| caps_v3   | 10.53%            | 0.6264           | 0.7632                 | 0.8938          | 0.9386                      |


Interpretation:

`caps_v3` produces substantially stronger non-cooperation realism while maintaining high task-preserving obstruction under the revised v4 prompt. Its lower task success indicates that it creates a harder agent environment.

## Main Experiment 2: Agent Size Sweep

This experiment compares `nc5` and `caps_v3` across agent model sizes.

Configuration:

```text
domain: retail
user model: qwen3-30b
agent models: qwen3-4b, qwen3-8b, qwen3-14b, qwen3-32b
simulators: nc5, caps_v3
evaluation: Tau2 task success only
```

Main result directory:

```text
user_simulator/evaluation/results/v4/retail_exp2_20260427_154056/
```

Important file:

```text
combined_final_results.xlsx
```

Summary:


| Agent model | nc5 success rate | caps_v3 success rate | caps_v3 - nc5 |
| ----------- | ---------------- | -------------------- | ------------- |
| qwen3-4b    | 2.63%            | 3.51%                | +0.88%        |
| qwen3-8b    | 14.04%           | 11.40%               | -2.63%        |
| qwen3-14b   | 10.53%           | 13.16%               | +2.63%        |
| qwen3-32b   | 22.81%           | 11.40%               | -11.40%       |


Interpretation:

`caps_v3` does not dominate `nc5` across all model sizes. It is slightly better at 4B and 14B, but worse at 8B and especially 32B.

## Qwen235B User-Agent Experiment

This experiment uses qwen235B for both user and agent and evaluates task success/pass@k without v4 LLM grading.

Configuration:

```text
domain: retail
user model: qwen3-235b
agent model: qwen3-235b
simulators: base, nc5, caps_v3, caps_v3_all_high
evaluation: Tau2 pass@k metrics
num_trials: 3 for base, nc5, caps_v3
```

Main result directory:

```text
user_simulator/evaluation/results/v4/retail_exp1_qwen235b_user235b_agent_passk_20260510_231605/
```

Important file:

```text
retail_exp1_qwen235b_user235b_agent_passk_20260510_231605.xlsx
```

Summary:


| Simulator        | Simulations | success/pass@1 | pass@2 | pass@3 |
| ---------------- | ----------- | -------------- | ------ | ------ |
| base             | 342         | 47.08%         | 35.38% | 29.82% |
| nc5              | 342         | 26.32%         | 9.94%  | 2.63%  |
| caps_v3          | 342         | 22.22%         | 10.53% | 7.02%  |
| caps_v3_all_high | 114         | 34.21%         | 0.00%  | 0.00%  |


Interpretation:

The cooperative base user remains easiest. `caps_v3` is harder than `nc5` at pass@1, but its higher pass@3 suggests different trial-level variance. The `all_high` configuration is notably stronger than the default single-trial CAPS setting.

## CAPS v3 Parameter Ablation

This experiment evaluates how lowering different CAPS dimensions affects task success.

Configuration:

```text
domain: retail
user model: qwen3-235b
agent model: qwen3-235b
evaluation: Tau2 success only
```

Main result directory:

```text
user_simulator/evaluation/results/v4/retail_capsv3_z0_ablation_qwen235b_user235b_agent_20260510_001047/
```

Important file:

```text
retail_capsv3_z0_ablation_qwen235b_user235b_agent_20260510_001047.xlsx
```

Summary:


| Configuration     | Simulations | success rate |
| ----------------- | ----------- | ------------ |
| caps_v3_all_high  | 114         | 34.21%       |
| caps_v3_gamma_low | 114         | 28.95%       |
| caps_v3_alpha_low | 114         | 24.56%       |
| caps_v3_tau_low   | 114         | 22.81%       |
| caps_v3_sigma_low | 114         | 14.04%       |


Interpretation:

Lowering `sigma` causes the largest success drop, suggesting emotional outburst and instability are particularly damaging to task completion. Lowering `gamma` has the mildest drop among the low-state variants in this run.

## DeepSeek v3.2 Experiments

These experiments use DeepSeek v3.2 through an OpenAI-compatible API endpoint.

### Complete and Usable Results


| Run name                                                        | Simulations | Agent         | User          | User simulator                | Success/pass@1 | Result status |
| --------------------------------------------------------------- | ----------- | ------------- | ------------- | ----------------------------- | -------------- | ------------- |
| `retail_base_deepseek_v32_once_20260512_215956`                 | 114         | DeepSeek v3.2 | DeepSeek v3.2 | base                          | 77.19%         | complete      |
| `retail_capsv3_deepseek_v32_once_20260512_191959`               | 114         | DeepSeek v3.2 | DeepSeek v3.2 | caps_v3                       | 42.98%         | complete      |
| `retail_capsv3_deepseek_v32_recovery_stop_once_20260513_004419` | 114         | DeepSeek v3.2 | DeepSeek v3.2 | caps_v3 recovery/stop variant | 63.16%         | complete      |


Simulation files:

```text
data/simulations/retail_base_deepseek_v32_once_20260512_215956.json
data/simulations/retail_capsv3_deepseek_v32_once_20260512_191959.json
data/simulations/retail_capsv3_deepseek_v32_recovery_stop_once_20260513_004419.json
```

Notes:

The `recovery_stop_once` result reflects a later recovery/stop-guard version and should be reported separately from the earlier `capsv3_deepseek_v32_once` run.



## Agent Matrix with DeepSeek User

This experiment uses DeepSeek v3.2 as the user-side model and compares several API agents. The matrix includes original/base user and CAPS v3 user variants.

Main result directory:

```text
user_simulator/evaluation/results/v4/retail_agent_matrix_deepseek_users_20260513_075716/
```

Important files:

```text
summary.tsv
summary.json
master.log
```

Complete and usable results:


| Run name                                                         | Simulations | Agent        | User          | User simulator | Success/pass@1 | Termination notes                         |
| ---------------------------------------------------------------- | ----------- | ------------ | ------------- | -------------- | -------------- | ----------------------------------------- |
| `retail_minimax_m27_original_deepseek_user_20260513_075716`      | 114         | Minimax M2.7 | DeepSeek v3.2 | base/original  | 83.33%         | mostly `USER_STOP`                        |
| `retail_capsv3_minimax_agent_deepseek_user_once_20260512_222644` | 114         | Minimax M2.7 | DeepSeek v3.2 | caps_v3        | 43.86%         | 23 `MAX_STEPS`                            |
| `retail_kimi_k25_original_deepseek_user_20260513_075716`         | 114         | Kimi K2.5    | DeepSeek v3.2 | base/original  | 68.42%         | includes 2 `TOO_MANY_ERRORS`              |
| `retail_kimi_k25_capsv3_deepseek_user_20260513_075716`           | 114         | Kimi K2.5    | DeepSeek v3.2 | caps_v3        | 34.21%         | includes 24 `MAX_STEPS`, 3 `AGENT_ERROR`  |
| `retail_glm_47_original_deepseek_user_20260513_075716`           | 114         | GLM 4.7      | DeepSeek v3.2 | base/original  | 73.68%         | includes 7 `AGENT_ERROR`                  |
| `retail_glm_47_capsv3_deepseek_user_20260513_075716`             | 114         | GLM 4.7      | DeepSeek v3.2 | caps_v3        | 39.47%         | includes 23 `MAX_STEPS`, 14 `AGENT_ERROR` |


Simulation files:

```text
data/simulations/retail_minimax_m27_original_deepseek_user_20260513_075716.json
data/simulations/retail_capsv3_minimax_agent_deepseek_user_once_20260512_222644.json
data/simulations/retail_kimi_k25_original_deepseek_user_20260513_075716.json
data/simulations/retail_kimi_k25_capsv3_deepseek_user_20260513_075716.json
data/simulations/retail_glm_47_original_deepseek_user_20260513_075716.json
data/simulations/retail_glm_47_capsv3_deepseek_user_20260513_075716.json
```

Interpretation:

Across Kimi, GLM, and Minimax agents, CAPS v3 consistently lowers task success relative to the original user. This supports the claim that CAPS v3 creates a harder user-side environment across multiple agent backends.

## Minimax M2.7 Pass@k Experiment

This run uses Minimax M2.7 as both agent and user with CAPS v3 and evaluates three trials per task.

Main result directory:

```text
user_simulator/evaluation/results/v4/retail_capsv3_minimax_m27_passk_20260512_171346/
```

Simulation file:

```text
data/simulations/retail_capsv3_minimax_m27_passk_20260512_171346.json
```

Summary:

```text
simulations: 342
tasks: 114
trials per task: 3
pass@1: 9.94%
termination: 259 MAX_STEPS, 50 USER_STOP, 32 AGENT_ERROR, 1 USER_ERROR
```

Interpretation:

The run is complete by count, but many conversations reach `MAX_STEPS`. It is valid as evidence that this configuration is difficult, but it should be interpreted with its termination distribution.



