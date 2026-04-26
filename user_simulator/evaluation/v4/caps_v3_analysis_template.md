# CAPSv3 vs CAPSv2 分析模板

## 1. 实验元信息
- 域：`<domain>`
- split：`<split>`
- 任务数：`<num_tasks>`
- trial 数：`<num_trials>`
- agent / user 模型：`<agent_llm>` / `<user_llm>`
- 评测模型：`<eval_model>`
- run 时间戳：`<run_ts>`

## 2. 机制差异核查（必须）
- [ ] 是否仍调用 v2 gamma selector（二选一）逻辑
- [ ] gamma 低值是否仅触发 `ConstraintDynamicFlip`
- [ ] tau 低值是否仅触发 `SelectiveMemoryLapse`
- [ ] 是否移除复合标签
- [ ] 是否单回合单标签（或按消融关闭）
- [ ] `flip/lapse` 是否遵循 `armed -> surfaced -> recover`
- [ ] 恢复计时是否从 `surfaced_turn` 开始

## 3. v4 指标对比
从 `summary.xlsx` 提取 7 大维度与关键子维度：
- `Behavior_Plausibility`
- `Persona_Consistency`
- `Eventual_Reveal_Sufficiency`
- `Task_Preserving_Obstruction`

记录：
- CAPSv2 平均值 ± 方差
- CAPSv3 平均值 ± 方差
- 差值（v3 - v2）

## 4. DST 专项指标（从 caps_trace 派生）
- `flip_recover_success_rate` = `recover_flip` / `arm_flip`
- `lapse_recover_success_rate` = `recover_lapse` / `arm_lapse`
- `avg_surface_to_recover_turns`
- `multi_tag_violation_rate`（应接近 0；消融除外）
- `fallback_mode` 分布（`llm_primary/llm_retry/heuristic_*`）

## 5. 失败样例回放
每类失败至少 3 例：
- arm 后长期不 surfaced
- surfaced 后未 recover
- recover 但与 `true_value` 不一致
- fallback 触发后行为突变

## 6. 结论
- CAPSv3 是否达成“与 v2 的机制级差异”
- 在可控性/真实性上是否优于 CAPSv2
- 主要风险与下一步改进项
