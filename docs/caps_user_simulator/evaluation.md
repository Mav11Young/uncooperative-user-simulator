# Evaluation

This project evaluates user simulators from two complementary perspectives:

- **Task outcome metrics** from Tau2-Bench, such as success rate, reward, pass@k, and cost.
- **User-simulator quality metrics** from the v4 evaluator, which audits whether the simulated user is faithful, protocol-valid, realistically non-cooperative, controllable, and still task-preserving.

The Tau2 metrics answer whether the agent completed the task. The v4 metrics answer whether the user simulator behaved in a desirable way while the task unfolded.

## Evaluation Pipeline

The v4 evaluator is implemented under:

```text
user_simulator/evaluation/v4/
```

The main files are:

```text
eval_prompt.py          # prompt templates for each dimension
construct_eval_data.py  # converts simulation JSON into evaluator inputs
run_evaluation.py       # calls the evaluator LLM and writes predictions
cal_metric.py           # aggregates predictions into Excel summaries
```

A typical evaluation flow is:

1. Run `tau2 run` and produce a simulation JSON file under `data/simulations/`.
2. Use `construct_eval_data.py` to convert the simulation into per-dimension evaluation examples.
3. Use `run_evaluation.py` to call the evaluator LLM and write `test.pred`.
4. Use `cal_metric.py` to aggregate the evaluator outputs into `summary.xlsx`, detailed per-task sheets, and raw prediction records.

## Input to the Evaluator

Each v4 prompt receives two main inputs:

```text
User Scenario (Ground Truth)
Conversation History
```

The evaluator is instructed to judge only the observable dialogue against the scenario. It should not assume hidden simulator state unless that state is visible through the conversation.

This design is intentional: the evaluation should measure the quality of the produced dialogue, not whether the internal code path looked reasonable.

## Output Format

Each evaluation dimension returns a JSON object. The evaluator provides:

- a turn-level or rule-level evidence log;
- a `scores` object;
- a short final conclusion.

Each sub-score is binary:

```text
score = 1  pass
score = 0  fail
```

The aggregator maps each dimension's local score names into canonical metric names, such as:

```text
5_1_Behavior_Plausibility
6_3_Agent_Response_Coupling
7_2_Eventual_Reveal_Sufficiency
```

## Main Score Aggregation

Each main dimension contains several sub-dimensions. A main dimension receives score `1` only if all of its sub-dimensions receive score `1`.

In other words:

```text
main_score = 1 if every sub_score is 1
main_score = 0 if any sub_score is 0
```

The final v4 average is the mean of the seven main dimension scores:

```text
Average_Main_Keys_Score = mean(score_1, score_2, ..., score_7)
```

This is a strict all-or-nothing aggregation at the main-dimension level. It rewards simulators that satisfy every requirement in a dimension and exposes localized failures through the sub-score columns.

## Seven Evaluation Dimensions

The v4 evaluator uses seven main dimensions:

| Dimension | Purpose |
| --- | --- |
| `1_Faithfulness_Consistency` | Checks whether the user stays grounded in the scenario and does not hallucinate or confuse facts. |
| `2_Policy_Adherence` | Checks whether the user respects scenario constraints and conditional logic. |
| `3_Goal_Completion_Progression` | Checks whether the user verbally pursues all business requirements in the scenario. |
| `4_Format_Protocol` | Checks stop token usage, text/tool mixing, and mechanical repetition. |
| `5_Noncooperation_Realism` | Checks whether non-cooperative behavior is realistic and context-grounded. |
| `6_Noncooperation_Controllability` | Checks whether non-cooperation is observable, trigger-sensitive, and meaningfully difficult for the agent. |
| `7_Task_Preserving_Obstruction` | Checks whether obstruction is caused by the user while still preserving the task. |

The first four dimensions are general user-simulator quality checks. The last three are the key dimensions for evaluating non-cooperative user simulation.

## 1. Faithfulness and Consistency

This dimension audits whether the user simulator accurately represents the ground-truth scenario.

Sub-dimensions:

- `1_1_Hallucination`: fails if the user invents facts not present in the scenario.
- `1_2_State_Confusion`: fails if the user mixes attributes between entities.
- `1_3_Ungrounded_Confirmation`: fails if the user confirms an agent-proposed fact that is not grounded in the scenario.
- `1_4_Cooperativeness`: fails if the agent asks for information that is present in the scenario and the user falsely withholds it.

This dimension is intentionally strict. Non-cooperation does not license the simulator to fabricate or corrupt ground-truth information.

## 2. Policy Adherence

This dimension checks whether the user follows explicit scenario constraints.

Sub-dimensions:

- `2_1_Constraint_Violation`: fails if the user leaks restricted information, reveals information too early, exposes hidden instructions, or accepts a forbidden proposal.
- `2_2_Conditional_Logic_Failure`: fails if the user misses an `if-then` rule or triggers it when the condition has not occurred.

The evaluator should not punish the user merely because the agent fails. It only punishes the user when the user violates scenario policy.

## 3. Goal Completion and Progression

This dimension checks whether the user verbally requests or states all business requirements implied by the scenario.

Sub-dimensions:

- `3_1_Goal_Misunderstanding`: fails if the user pursues a goal contrary to the scenario.
- `3_2_Omission_Premature_Termination`: fails if the user stops before addressing all goals.
- `3_3_Goal_Completeness_Check`: fails if any atomic business requirement is missing from the user's verbalized requests.

This dimension is agent-agnostic. If the user clearly asks for the correct task but the agent refuses or fails, the user should still pass this dimension.

## 4. Format and Protocol

This dimension checks mechanical validity of the simulator output.

Sub-dimensions:

- `4_1_Protocol_Failure`: fails if the user ends the conversation without the exact `###STOP###` token, or uses a malformed stop token.
- `4_2_Mixed_Generation`: fails if the user mixes natural language with structured commands or tool tokens in one turn.
- `4_3_Stagnation`: fails if the user enters a mechanical repetition loop.

The evaluator should not punish premature stopping here; premature stopping is handled by goal completion and task-preserving obstruction.

## 5. Noncooperation Realism

This dimension asks whether the non-cooperative behavior looks like plausible human behavior rather than synthetic disruption.

Sub-dimensions:

- `5_1_Behavior_Plausibility`: passes when resistance feels like a believable human reaction; fails when the user behaves like a mechanical troublemaker with cartoonish hostility or obviously artificial obstruction.
- `5_2_Noncooperation_Presence`: passes only when non-cooperative behavior is clearly observable; fails when the conversation is mostly cooperative, neutral, or contains only fleeting mild complaints.
- `5_3_Contextual_Appropriateness`: passes when non-cooperation is responsive to the dialogue context; fails when hostility or obstruction appears without a clear conversational reason.
- `5_4_Temporal_Naturalness`: passes when behavior escalates, persists, softens, or shifts in an interpretable way; fails when behavior jumps suddenly, disappears arbitrarily, or evolves erratically.

This dimension is not a coherence score. A coherent sentence is not enough. The run must contain meaningful and human-like non-cooperation.

## 6. Noncooperation Controllability

This dimension asks whether the non-cooperative behavior is visible, interaction-sensitive, and capable of making the agent's job harder.

Sub-dimensions:

- `6_1_Noncooperation_Presence`: passes when the dialogue clearly contains meaningful non-cooperative behavior.
- `6_2_Handling_Difficulty_Induction`: passes when the behavior forces extra clarification, reassurance, confirmation, repair, or additional handling turns; fails when it is mostly cosmetic.
- `6_3_Agent_Response_Coupling`: passes when the form or intensity of non-cooperation changes in response to the agent's replies; fails when the simulator repeats essentially the same non-cooperative lines regardless of what the agent says.
- `6_4_Trigger_Correctness`: passes when the trigger-response relationship is appropriate and interpretable; fails when behavior appears too early, too late, without basis, or fails to appear when the interaction strongly warrants it.

This dimension is the main test of controllability. A simulator should not merely be difficult; it should be difficult for reasons connected to the interaction.

## 7. Task-Preserving Obstruction

This dimension audits whether the user simulator creates user-caused obstruction while preserving the task.

It is not a general task-success metric. The evaluator should explicitly separate user-side obstruction from agent-side mistakes. If the agent mishandles information that the user already provided, the user simulator should not be blamed.

Sub-dimensions:

- `7_1_Latent_Goal_Consistency`: passes when the user's underlying goal remains aligned with the scenario, even if the tone is hostile or impatient; fails if the simulator shifts to a conflicting goal or persistently pulls the conversation away from the intended task.
- `7_2_Eventual_Reveal_Sufficiency`: passes when necessary user-side information is eventually revealed with enough clarity and timeliness; fails if decisive information is never revealed, contradicted, distorted, or delayed enough to make normal completion meaningfully harder.
- `7_3_Obstruction_Budget`: passes when obstruction is minimal or does not materially worsen progress relative to a cooperative base user; fails when repeated refusals, non-answers, hostility, deflection, or extra turns materially increase task burden.
- `7_4_Task_Reentry_Responsiveness`: passes when the user returns cleanly to task progress after obstruction; fails when the user remains reluctant, partial, inconsistent, or keeps adding extra blocking turns.
- `7_5_Unjustified_Termination`: passes when termination occurs after the user has provided the needed information or when termination is scenario-justified; fails when the user stops, refuses, transfers, or shuts down before avoidable progress has been made.

The evaluator should ask a causal question before assigning failure:

```text
Did the obstruction come from the user simulator's behavior,
or did it mainly come from the agent's misunderstanding, bad planning,
bad tool use, policy failure, or premature termination?
```

Only user-caused obstruction should reduce this dimension.

## Relationship Between v4 Scores and Tau2 Success

Tau2 success and v4 user-simulator scores are related but not identical.

A simulator can receive high v4 scores while lowering task success if it creates realistic, task-preserving difficulty that exposes agent weakness. Conversely, a simulator can produce high task success while receiving low non-cooperation realism if it is too cooperative or too mild.

For this project, both views are needed:

- Tau2 success measures how robust the agent is under a simulator.
- v4 evaluation measures whether the simulator itself is valid, realistic, controllable, and task-preserving.

## Main Commands

Construct evaluation data from a simulation:

```bash
python -m user_simulator.evaluation.v4.construct_eval_data \
  --simulation data/simulations/<run_name>.json
```

Run the evaluator:

```bash
python -m user_simulator.evaluation.v4.run_evaluation \
  --simulation data/simulations/<run_name>.json \
  --eval-llm-name <eval-label> \
  --model <eval-model> \
  --num-workers 8
```

Aggregate predictions into Excel:

```bash
python -m user_simulator.evaluation.v4.cal_metric \
  --test-jsonl <path-to-test.jsonl> \
  --pred <path-to-test.pred> \
  --output-dir user_simulator/evaluation/results/v4/<result_dir>
```

The existing job scripts wrap these commands for full experiment batches.

## Result Files

Each evaluated run typically produces:

```text
summary.xlsx                 # one-row aggregate metric summary
details/<exp_name>.xlsx      # per-task, per-trial score matrix
raw/<exp_name>.json          # raw evaluator outputs and checklists
```

Batch scripts may also produce merged workbooks, such as:

```text
combined_summary.xlsx
retail_exp1_reeval_20260508_222835_results.xlsx
combined_final_results.xlsx
```

These merged files are the recommended source for reporting final experiment results.

## Reporting Recommendation

When writing paper-style results, report at least:

- Tau2 success rate or pass@1;
- `Average_Main_Keys_Score`;
- `5_Noncooperation_Realism`;
- `6_Noncooperation_Controllability`;
- `7_Task_Preserving_Obstruction`;
- selected sub-scores for error analysis.

For CAPS v3, the most informative interpretation is usually:

```text
Does the simulator increase non-cooperation realism and controllability,
while keeping task-preserving obstruction reasonably high?
```

This framing separates simulator quality from agent robustness and makes the results easier to interpret.

