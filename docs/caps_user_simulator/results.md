# Results

This section consolidates the complete and reportable experiment results. It is intended to be a paper-style result summary rather than a raw experiment inventory. For exact file paths and incomplete/debug run notes, see [Experiments](experiments.md).

> **Note:** Result files are generated locally when you run experiments and are not included in the repository. See [Experiments](experiments.md) for output path conventions.

Unless otherwise stated, all experiments use the `retail` domain. A complete single-trial retail run contains 114 simulations. A complete 3-trial pass@k run contains 342 simulations.

## Result Selection Criteria

An experiment is treated as reportable when it satisfies the following conditions:

- The run contains the expected number of simulations: 114 for one trial per task or 342 for three trials per task.
- Tau2 metric computation completed successfully.
- The run is not a smoke test, interrupted debug run, or malformed metric run.
- Runs with complete counts but all `AGENT_ERROR` outcomes are excluded from performance claims.
- Variants that use different simulator logic, such as the DeepSeek `recovery_stop_once` run, are reported separately from the default `caps_v3` configuration.

These criteria are intentionally conservative. They keep incomplete runs useful for debugging while preventing them from being mixed into final comparisons.

## Main User Simulator Comparison

The central comparison evaluates three user simulators with a `qwen3-30b` user-side model and a `qwen3-235b` agent:


| Simulator | Tau2 success rate | v4 average score | Noncooperation realism | Controllability | Task-preserving obstruction |
| --------- | ----------------- | ---------------- | ---------------------- | --------------- | --------------------------- |
| base      | 41.23%            | 0.6248           | 0.1491                 | 0.5841          | 0.9474                      |
| nc5       | 28.95%            | 0.6264           | 0.4386                 | 0.8938          | 0.9261                      |
| caps_v3   | 10.53%            | 0.6264           | 0.7632                 | 0.8938          | 0.9386                      |


The base user remains the easiest setting for task completion, while `caps_v3` creates the strongest user-side difficulty. Under the revised v4 evaluation prompt, `caps_v3` also receives the highest noncooperation realism score. Its task-preserving obstruction score remains high, indicating that the simulator usually obstructs the dialogue without simply withholding necessary information forever.

The key result is therefore not that `caps_v3` maximizes task success. Instead, it produces a more challenging and more realistic non-cooperative user condition while still largely preserving the task goal.

## Agent Scale Sensitivity

The agent-size sweep compares `nc5` and `caps_v3` with a fixed `qwen3-30b` user-side model:


| Agent model | nc5 success rate | caps_v3 success rate | caps_v3 - nc5 |
| ----------- | ---------------- | -------------------- | ------------- |
| qwen3-4b    | 2.63%            | 3.51%                | +0.88%        |
| qwen3-8b    | 14.04%           | 11.40%               | -2.63%        |
| qwen3-14b   | 10.53%           | 13.16%               | +2.63%        |
| qwen3-32b   | 22.81%           | 11.40%               | -11.40%       |


The effect of `caps_v3` is not monotonic across agent sizes. It is slightly easier than `nc5` for 4B and 14B agents, but harder for 8B and 32B agents. The 32B result is especially useful because it suggests that stronger agents can benefit from the simpler baseline obstruction pattern, while CAPS-style dynamic behavior remains disruptive.

## Strong User and Strong Agent Setting

The qwen235B user-agent experiment evaluates a stronger model setting without v4 LLM grading:


| Simulator        | Simulations | success/pass@1 | pass@2 | pass@3 |
| ---------------- | ----------- | -------------- | ------ | ------ |
| base             | 342         | 47.08%         | 35.38% | 29.82% |
| nc5              | 342         | 26.32%         | 9.94%  | 2.63%  |
| caps_v3          | 342         | 22.22%         | 10.53% | 7.02%  |
| caps_v3_all_high | 114         | 34.21%         | 0.00%  | 0.00%  |


With both sides using qwen235B, non-cooperative users still substantially reduce task success. `caps_v3` is slightly harder than `nc5` at pass@1, while its higher pass@3 suggests that some tasks remain recoverable across repeated trials. The `caps_v3_all_high` run should be interpreted as a separate configuration rather than directly pooled with the three-trial runs.

## CAPS Parameter Ablation

The CAPS ablation lowers one CAPS dimension at a time in the qwen235B user-agent setting:


| Configuration     | Simulations | success rate |
| ----------------- | ----------- | ------------ |
| caps_v3_all_high  | 114         | 34.21%       |
| caps_v3_gamma_low | 114         | 28.95%       |
| caps_v3_alpha_low | 114         | 24.56%       |
| caps_v3_tau_low   | 114         | 22.81%       |
| caps_v3_sigma_low | 114         | 14.04%       |


The strongest degradation appears when lowering `sigma`, which is associated with emotional instability and outburst-like behavior in the current simulator design. This supports the qualitative observation that emotionally intense behavior can be particularly damaging to task completion, especially when it interrupts answers to required agent questions.

## API Model Results

Several complete API-based runs are available and can be used as additional evidence that CAPS-style behavior generalizes beyond local Qwen models.

### DeepSeek v3.2 Self-Play


| Run                                         | User simulator  | Simulations | Success/pass@1 |
| ------------------------------------------- | --------------- | ----------- | -------------- |
| DeepSeek v3.2 base                          | base            | 114         | 77.19%         |
| DeepSeek v3.2 CAPS v3                       | caps_v3         | 114         | 42.98%         |
| DeepSeek v3.2 CAPS v3 recovery/stop variant | caps_v3 variant | 114         | 63.16%         |


DeepSeek v3.2 obtains a high success rate with the base user, but success drops sharply under `caps_v3`. The recovery/stop variant improves task success and should be reported as an implementation variant, not as the same default CAPS v3 condition.

### DeepSeek User with API Agents


| Agent        | Base/original success | CAPS v3 success | Absolute drop |
| ------------ | --------------------- | --------------- | ------------- |
| Minimax M2.7 | 83.33%                | 43.86%          | -39.47%       |
| Kimi K2.5    | 68.42%                | 34.21%          | -34.21%       |
| GLM 4.7      | 73.68%                | 39.47%          | -34.21%       |


Across Minimax, Kimi, and GLM agents, CAPS v3 consistently reduces task success by roughly 34 to 39 percentage points. This is one of the cleanest cross-backend results currently available: the same DeepSeek user-side model is used, and the drop appears across all three agent families.

### Minimax M2.7 CAPS v3 Pass@k


| Setting                   | Simulations | Tasks | pass@1 | Termination distribution                                          |
| ------------------------- | ----------- | ----- | ------ | ----------------------------------------------------------------- |
| Minimax M2.7 with CAPS v3 | 342         | 114   | 9.94%  | 259 `MAX_STEPS`, 50 `USER_STOP`, 32 `AGENT_ERROR`, 1 `USER_ERROR` |


This run is complete, but the termination distribution shows that the configuration is extremely difficult. It is useful as evidence of failure modes and stress testing, but any main-text interpretation should mention the high `MAX_STEPS` rate.

## Overall Findings

The available results support four main claims:

- `caps_v3` reliably creates a harder task environment than the cooperative Tau2 base user.
- Compared with `nc5`, `caps_v3` produces stronger noncooperation realism under v4 evaluation, while still maintaining a high task-preserving obstruction score after the revised prompt.
- CAPS-style behavior generalizes across local Qwen models and API agents, including DeepSeek, Minimax, Kimi, and GLM settings.
- The main practical risk is over-obstruction: repeated `threat`, `outburst`, `flip`, or `lapse` behavior can push dialogues into `MAX_STEPS` or premature transfer/failure, especially when the agent asks for required identity or order information.

For paper writing, the strongest evidence should come from the main qwen30B/qwen235B comparison, the qwen agent-size sweep, and the DeepSeek-user API agent matrix. The incomplete/debug runs should remain in the repository for traceability but should not be used as final quantitative evidence.