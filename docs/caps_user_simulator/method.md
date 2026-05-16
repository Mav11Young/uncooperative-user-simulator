# Method: CAPS v3 User Simulator

This document describes the theory and implementation of `caps_v3`, the current CAPS-based non-cooperative user simulator.

The implementation is centered in:

```text
src/tau2/user/user_simulator.py
```

`CAPSv3UncooperativeUserSimulator` inherits the main controller and prompt machinery from `CAPSv2UncooperativeUserSimulator`, but replaces the older gamma/tau behavior mechanics with a DST-driven perturbation lifecycle for `flip` and `lapse`.

## Theoretical Basis: CAPS

CAPS refers to the Cognitive-Affective Personality System, introduced by Walter Mischel and Yuichi Shoda. Its key idea is that personality should not be understood as a fixed global trait such as "always angry" or "always cooperative." Instead, personality is expressed through stable situation-behavior patterns.

In CAPS, a person's behavior is produced by a network of cognitive-affective units, including:

- how the person encodes the situation;
- expectations and beliefs about what will happen;
- emotional states;
- goals and values;
- self-regulatory plans and coping strategies.

The most important concept for this project is the **if-then behavioral signature**:

```text
if a certain situation is perceived, then a certain behavioral response becomes more likely.
```

For example:

```text
if the agent repeatedly asks for already provided information,
then the user may become less trusting or more emotionally unstable.

if the agent gives an effective and empathetic response,
then the user may recover toward cooperative behavior.
```

This is the theoretical reason for using a dynamic simulator rather than randomly injecting non-cooperative utterances. `caps_v3` models user behavior as a situation-contingent activation process: the agent's latest response is interpreted as a situational input, internal cognitive-affective state is updated, and the current state activates one observable behavior tag.

## CAPS-to-Code Mapping

| CAPS theory concept | CAPS v3 implementation |
| --- | --- |
| Situation features | Agent response and recent dialogue history |
| Cognitive-affective units | Hidden state `Z = [alpha, tau, gamma, sigma]` |
| Situation appraisal | Perceiver output `E_t = [e1, e2, e3, e4, e5]` |
| Affective activation | `Threat/Escalation-Seeking`, `Emotional-Outburst` |
| Cognitive disruption | `ConstraintDynamicFlip`, `SelectiveMemoryLapse` |
| Self-regulation | recovery delay, recovery turn, stop guard |
| if-then signature | threshold-triggered behavior tags and priority rules |
| Behavioral trace | `response_generation["caps_trace"]` on each user message |

## Per-Turn Pipeline

Each CAPS v3 turn follows the same high-level loop.

1. Append the latest agent message to the dialogue state.
2. Use the perceiver to score the agent response as `E_t`.
3. Update hidden CAPS state from `Z_t` to `Z_{t+1}`.
4. Resolve candidate behavior tags and select a single top-priority tag.
5. If selected, arm a DST perturbation for `flip` or `lapse`.
6. Generate the user utterance under the active tag and current surface scenario.
7. Apply DST post-generation tracking, recovery, escalation guard, and stop guard.
8. Save a trace containing `E_t`, `Z_prev`, `Z_next`, tags, DST slots, and events.

This trace is important for debugging and HTML reports because it exposes why a behavior happened on a given turn.

## Perceiver: Agent Response Appraisal

The perceiver maps the latest agent response into five discrete scores:

```text
e1: Effectiveness
e2: Empathy
e3: Competence
e4: Transparency
e5: Efficiency
```

Each score is one of `-1`, `0`, or `+1`.

- `-1` means the agent response clearly harms that dimension.
- `0` means neutral, weak, partial, or ambiguous evidence.
- `+1` means there is strong explicit positive evidence.

The perceiver is conservative. For example, if the agent is merely collecting required missing information, the perceiver should usually avoid treating this as negative friction. Repeated asks, irrelevant questions, contradiction, unexplained delay, or transfer without reason can still be scored negatively.

If the functional LLM fails or returns invalid JSON, CAPS v3 falls back to a conservative heuristic perceiver.

## Hidden State: Cognitive-Affective Units

CAPS v3 uses four hidden dimensions:

```text
alpha: tolerance
tau: trust
gamma: goal coherence
sigma: emotional stability
```

All four dimensions use the same direction:

```text
high value = cooperative / stable
low value = non-cooperative / unstable
```

The controller updates these dimensions using an anchored low-inertia equation. In prose, the next state is determined by:

- the previous state;
- a pull back toward the initial baseline state;
- positive recovery signals from helpful agent behavior;
- negative signals from harmful agent behavior;
- a nonlinear amplifier that makes negative events more damaging when the state is already low.

This implements a "last-straw" effect: a poor agent response is more likely to trigger visible non-cooperation when the user is already low on tolerance, trust, goal coherence, or emotional stability.

## Behavior Tags

When a hidden-state dimension falls below its threshold, it proposes a behavior tag:

| Low dimension | Behavior tag |
| --- | --- |
| `alpha` low | `Threat/Escalation-Seeking` |
| `tau` low | `SelectiveMemoryLapse` |
| `gamma` low | `ConstraintDynamicFlip` |
| `sigma` low | `Emotional-Outburst` |

CAPS v3 uses single-tag priority by default. This means that even if multiple dimensions are low, only one top-priority behavior is selected for the current turn.

The priority order is:

```text
ConstraintDynamicFlip / SelectiveMemoryLapse
Threat/Escalation-Seeking
Emotional-Outburst
```

If both `flip` and `lapse` are active at the same time, one is sampled randomly. They are treated as equal priority because both are DST perturbations that must be tracked and recovered.

## DST Slot Model

CAPS v3 extracts concrete scenario slots from the user scenario and builds a DST slot table. Each slot stores:

- `true_value`: the original scenario value;
- `surface_value`: the value currently exposed to the generator;
- `status`: whether the slot has been provided;
- `perturbation_type`: `none`, `flip`, or `lapse`;
- `perturbation_phase`: `none`, `armed`, or `surfaced`;
- `armed_turn`;
- `surfaced_turn`;
- `recovery_delay_turns`;
- whether the slot is flippable or lapseable.

Identity and sensitive slots are filtered out for flip/lapse. This prevents unstable behavior on fields such as names, IDs, email, phone, address, account number, and similar hard identifiers.

## ConstraintDynamicFlip

`ConstraintDynamicFlip` represents a temporary wrong constraint or preference. It is tied to low `gamma`, which means reduced goal coherence.

Lifecycle:

1. A low `gamma` state proposes `ConstraintDynamicFlip`.
2. CAPS v3 selects a safe flippable slot.
3. The slot is armed with a plausible but wrong `surface_value`.
4. When the user response touches that slot, the perturbation becomes surfaced.
5. The generator must continue using the wrong surface value until recovery is allowed.
6. On the designated recovery turn, the user must naturally correct back to the true value.

The purpose is not permanent contradiction. It is a temporary, recoverable inconsistency that resembles a user misremembering or changing a preference under stress.

## SelectiveMemoryLapse

`SelectiveMemoryLapse` represents temporary inability to recall a known detail. It is tied to low `tau`, which means reduced trust or guardedness.

Lifecycle:

1. A low `tau` state proposes `SelectiveMemoryLapse`.
2. CAPS v3 selects a safe lapseable slot.
3. The slot is armed with a natural uncertainty phrase as `surface_value`.
4. When the response touches that slot, the perturbation becomes surfaced.
5. Before recovery is allowed, the user must continue acting as if they cannot recall the value.
6. On the designated recovery turn, the user must reveal the true value.

The lapse is intentionally local. It should affect one slot, not erase the entire task goal.

## Recovery Delay

After a flip or lapse surfaces, CAPS v3 samples a recovery delay:

```text
recovery_delay_turns: random integer from 2 to 5
```

Before this delay is reached, recovery is explicitly disallowed in the generator prompt. Even if the agent asks for clarification, the user should not reveal the true value early.

On the exact designated recovery turn:

- the active tag is forced to `ConstraintDynamicFlip` or `SelectiveMemoryLapse`;
- threat and outburst are suppressed for that turn;
- the user must correct or recall the true value naturally.

After recovery, the slot returns to normal:

- `surface_value` becomes the true value;
- perturbation phase returns to `none`;
- status becomes `provided`;
- the active DST slot is cleared.

This makes recovery auditable and prevents a temporary perturbation from silently becoming permanent task failure.

## Threat and Outburst

`Threat/Escalation-Seeking` and `Emotional-Outburst` are affective tags. They represent escalation pressure and emotional instability rather than slot perturbation.

Threat is tied to low `alpha`, meaning low tolerance. It may produce supervisor requests, cancellation threats, formal complaint language, or pressure to escalate.

Outburst is tied to low `sigma`, meaning low emotional stability. It may produce visible frustration, sharper wording, rhetorical anger, or emphatic language.

These tags are gated by perceiver evidence:

- Threat corresponds to `e1`, `e4`, and `e5`.
- Outburst corresponds to `e2`, `e4`, and `e5`.
- If any corresponding `e` score is `-1`, the tag remains in the candidate set.
- If all corresponding `e` scores are `+1`, an already-candidate affect tag is kept with only 50% probability.
- Otherwise, the state-driven candidate decision is preserved.

This keeps affective behavior tied to observable agent behavior rather than allowing it to fire purely because the latent state is low.

## Threat Response Mode

When threat is selected as the top tag, CAPS v3 samples one of two response modes:

```text
override_task_detail: 60% probability
answer_with_threat: 40% probability
```

In `override_task_detail`, the user prioritizes threat or escalation and may avoid directly answering the agent's task question.

In `answer_with_threat`, the user answers the requested task detail first and then combines the answer with an escalation tone.

This design makes threat disruptive without making it always task-destroying.

## Escalation Gate

Supervisor escalation is gated so that the user does not immediately demand a manager on the first weak signal.

Escalation becomes allowed when:

- it was already unlocked previously; or
- `alpha` has been low for at least three consecutive turns;
- the current turn is at least turn 6;
- `e1` is not positive.

Before this gate opens, generated supervisor or manager escalation language is suppressed into a milder pressure statement.

## Stop Guard

CAPS v3 prevents premature `###STOP###` when the task state is still incomplete.

The stop guard blocks `###STOP###` if:

- there is an unfinished DST perturbation in `armed` or `surfaced` phase; or
- there are still unprovided slots.

If a stop token appears in such a turn, it is stripped. If the remaining text is empty, CAPS v3 inserts a fallback utterance that keeps the dialogue alive, such as needing to clarify one more detail.

This rule is especially important for `flip` and `lapse`: the simulator should not end the conversation while a temporary wrong value or memory lapse has not yet recovered.

## Output Trace

Each CAPS v3 user message stores a trace in `response_generation["caps_trace"]`.

The trace includes:

- turn index;
- `E_t`;
- previous and next hidden state;
- selected top tag;
- threat response mode;
- perceiver mode;
- escalation gate state;
- DST event;
- active DST slot;
- serialized DST slot table;
- whether stop was blocked.

This trace is used for debugging, HTML inspection, and experiment analysis. It is also essential for diagnosing whether a failure came from the agent, from normal task difficulty, or from a specific CAPS behavior.

## Design Summary

CAPS v3 operationalizes psychological CAPS theory as a controlled user simulation pipeline:

```text
agent response
  -> situation appraisal E_t
  -> cognitive-affective state update Z_t
  -> behavior tag selection
  -> DST-grounded perturbation or affective behavior
  -> auditable user utterance and recovery trace
```

The goal is not to maximize obstruction. The goal is to produce realistic, context-sensitive, recoverable non-cooperation that can stress-test agents without abandoning the user's original task.

