# Project Overview

This project studies user simulation for task-oriented dialogue under non-cooperative behavior. It extends Tau2-Bench with user simulators that can remain task-grounded while producing realistic friction, emotional escalation, temporary forgetting, refusal, and recovery.

The central question is:

> Can a user simulator make the dialogue meaningfully harder for an agent while still preserving the user's original task goal?

The project evaluates this question in the Tau2 retail domain by comparing three user simulator families:

- `base`: the original cooperative Tau2 user simulator.
- `nc5`: a reproduced non-cooperative baseline invoked with `--non-cooperative 5`.
- `caps_v3`: the current CAPS-based simulator with controlled affective and cognitive behaviors.

## Motivation

Most benchmark user simulators are cooperative: they answer agent questions directly, reveal needed information when asked, and rarely create user-side difficulty. This makes evaluation easier but can understate the challenges faced by real customer-service agents.

Real users may be impatient, distrustful, angry, distracted, inconsistent, or temporarily forgetful. At the same time, a realistic user usually still has an underlying task they want solved. The purpose of this project is to model that middle ground: non-cooperative behavior that is observable and challenging, but not arbitrary task destruction.

## Simulator Families

### Base User

The base user is the standard Tau2 user simulator. It is mostly cooperative and is useful as the easiest baseline for task success.

### Non-Cooperative Baseline (`nc5`)

The `nc5` baseline is implemented in `src/tau2/user/non_cooperative.py`. It reproduces a paper-style non-cooperative simulator with auxiliary modules such as information sharding, dialogue state tracking, complaints, impatience, tangential responses, incomplete responses, and cynical style transfer.

It is invoked as:

```bash
tau2 run --domain retail --agent-llm <agent-model> --user-llm <user-model> --non-cooperative 5
```

### CAPS v3

`caps_v3` is the current simulator developed in this project. It introduces explicit behavior tags and stateful recovery logic. Important behaviors include:

- `flip`: a temporary reversal or contradiction in the user's provided information or stance.
- `lapse`: a temporary memory lapse or failure to recall relevant information.
- `threat`: user-side escalation involving complaint, pressure, or threat-like language.
- `outburst`: stronger emotional expression that can override normal cooperative answering.
- `recover`: the process by which a temporary `flip` or `lapse` returns to the correct task-grounded state.

It is invoked as:

```bash
tau2 run --domain retail --agent-llm <agent-model> --user-llm <user-model> --user caps_v3
```

## Evaluation Overview

The project uses two evaluation layers:

- Tau2 built-in metrics: task success, reward, pass@k, cost, and related agent metrics.
- v4 user-simulator evaluation: LLM-based auditing across seven dimensions.

The seven v4 dimensions are:

- `1_Faithfulness_Consistency`
- `2_Policy_Adherence`
- `3_Goal_Completion_Progression`
- `4_Format_Protocol`
- `5_Noncooperation_Realism`
- `6_Noncooperation_Controllability`
- `7_Task_Preserving_Obstruction`

The last three dimensions are the project-specific core. They measure whether non-cooperative behavior is realistic, controllable, and compatible with preserving the task.

## Main Experimental Themes

The experiments are organized around four questions:

- Does CAPS v3 produce more realistic non-cooperation than the baseline?
- Does CAPS v3 preserve the user's task goal despite stronger obstruction?
- How does agent model size affect task success under non-cooperative users?
- Which CAPS parameters most strongly affect success and obstruction?

The current retail results show that `caps_v3` receives high non-cooperation realism and controllability scores, but it also lowers task success more than the baseline. This is a useful signal: the simulator is challenging enough to expose agent brittleness, but its behavior still needs careful calibration.

