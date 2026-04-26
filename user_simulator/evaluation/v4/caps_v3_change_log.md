# CAPSv3 相比 CAPSv2 的改动日志

本文档记录这两天对 `CAPSv3` 的核心改造，重点说明：**改了什么**、**为什么改**、**如何实现**。

---

## 1. 整体架构：保持 v2 主干，重写 gamma/tau 行为机制

### 改动目标
- 保留 v2 的三阶段主流程：Perceiver -> Controller -> Generator。
- 但将低 `gamma` / 低 `tau` 的行为触发与执行机制改成 DST 驱动，不再沿用 v2 的旧行为拼接逻辑。

### 实现方式
- 新增 `CAPSv3UncooperativeUserSimulator`（继承 v2，但内部机制独立）。
- 在 `generate_next_message()` 中重排行为路径：
  - 感知：`_perceive_v3`
  - 控制：`_controller_update`
  - 标签选择：`_behaviour_tags` + `_select_top_priority_tag`
  - DST 扰动：`_arm_dst_perturbation` + `_apply_dst_post_generation`

---

## 2. 标签体系重构：去 compound、强单标签优先级

### 改动目标
- 删除 v2 的 compound tag（如 `Churn-Intent`、`Sarcasm/Irony`）。
- 将 `gamma` 固定为 `ConstraintDynamicFlip`，`tau` 固定为 `SelectiveMemoryLapse`。
- 同一回合只执行一个最高优先级标签，避免行为冲突。

### 实现方式
- 在 v3 内定义独立常量：
  - `_TAG_FLIP = "ConstraintDynamicFlip"`
  - `_TAG_LAPSE = "SelectiveMemoryLapse"`
- `_BASE_TAGS` 映射改为：
  - `alpha -> Threat/Escalation-Seeking`
  - `tau -> SelectiveMemoryLapse`
  - `gamma -> ConstraintDynamicFlip`
  - `sigma -> Emotional-Outburst`
- `_COMPOUND_TAGS = []`
- `_TAG_PRIORITY` 明确排序：`Emotional-Outburst > Threat/Escalation-Seeking > flip > lapse`

---

## 3. DST 机制重做：从“提示拼接”改为“槽位状态机”

### 改动目标
- 用简化 DST 管理 flip/lapse 生命周期：`armed -> surfaced -> recover`。
- 恢复计时从“用户真的说出表层值”开始，而不是从 arm 开始。

### 实现方式
- v3 行为状态初始化 `_init_caps_behavior_state()` 增加：
  - `dst_slots`
  - `active_dst_slot`
  - `goal_constraints_truth`
  - `goal_constraints_snapshot`
  - `surface_scenario`
  - `has_flipped` / `has_lapsed`（全局一次性约束）
- 槽位结构 `_build_dst_slots()`：
  - `true_value`, `surface_value`
  - `status`（`unprovided/provided`）
  - `perturbation_type`（`none/flip/lapse`）
  - `perturbation_phase`（`none/armed/surfaced`）
  - `armed_turn`, `surfaced_turn`

---

## 4. flip/lapse 选择与内容生成：全部走 function LLM

### 改动目标
- 不再使用 v2 的死板值替换和规则式行为模板。
- 选槽位、生成假值/遗忘值、改写场景都通过 function LLM 完成。

### 实现方式
- 槽位选择：`_select_dst_slot_with_llm()`
  - 输入候选槽位 JSON + 最新 agent 文本
  - 输出单一 `slot_name`
- flip 表层值：`_generate_plausible_wrong_value()`
  - 生成“同类型但错误”的自然值（非 `not xxx`）
- lapse 表层值：`_generate_lapse_surface_value()`
  - 生成自然“想不起来”表达
- 场景改写：`_generate_surface_scenario_with_llm()`
  - 将所选槽位从 `true_value` 改写为 `surface_value`
  - 失败回退 `_rewrite_scenario_with_surface_value()`（正则替换）

---

## 5. surface_scenario 引入：生成阶段不再看原始 scenario

### 改动目标
- 解决“DST 已 flip/lapse，但模型仍复述原场景真值”的冲突。

### 实现方式
- `behavior_state["surface_scenario"]` 作为当前生成用场景。
- `_generator_system_prompt()` 中，将父类 prompt 的 `<scenario>...</scenario>` 段替换成 `surface_scenario`。
- recover 成功后，将 `surface_scenario` 重置为原始 `instructions`。

---

## 6. surfaced 判定与计时：从文本命中触发

### 改动目标
- 明确“只有用户说出表层值才开始计时”。
- 删除基于 agent 提问命中的前置 gating。

### 实现方式
- 删除 `_is_agent_asking_about_slot()` 及其调用。
- `armed -> surfaced` 判定统一在 `_apply_dst_post_generation()`：
  - flip：命中 `surface_value`
  - lapse：命中 `surface_value`
- `surfaced_turn` 在该回合写入，recover 倒计时基于 `current_turn - surfaced_turn`。

---

## 7. 匹配算法升级：`_text_contains_value` 从严格匹配改为模糊匹配

### 改动目标
- 避免“措辞等价但字面不同”导致 surfaced 不触发。

### 实现方式
- `_text_contains_value()` 改为：
  - 文本归一化（小写、去标点、压缩空格）
  - 先做包含匹配
  - 再做 `SequenceMatcher` 滑窗相似度匹配
  - 阈值：`>= 0.80`
- 该函数为通用匹配，影响 flip 和 lapse 两条路径。

---

## 8. recover 机制：自然纠正 + 硬校验

### 改动目标
- 废弃 v2 的“后处理硬拼接 correction 句子”。
- 改为 prompt 内驱动自然纠正，并由代码做硬校验。

### 实现方式
- 在 `_generator_system_prompt()` 中，根据 phase 注入 `dst_runtime_directive`：
  - `armed`：保持表层表达
  - `surfaced` 且到时：强制自然纠正为 `true_value`
- 生成后在 `_apply_dst_post_generation()` 校验：
  - 只有文本真实命中 `true_value` 才算 recover 成功
  - 成功后清空扰动状态并回归正常槽位状态

---

## 9. 一次性约束：flip/lapse 全对话各最多触发一次

### 改动目标
- 避免同类型扰动在一段对话里反复出现，提升行为可解释性。

### 实现方式
- 引入 `has_flipped` / `has_lapsed`：
  - 首次 arm 对应类型后置为 `True`
  - 后续同类 tag 再触发时直接忽略（`already_flipped` / `already_lapsed`）

---

## 10. STOP 行为改造：从后处理拦截改为 prompt 守卫

### 改动目标
- 用户要求“不要在最终消息阶段硬删 STOP，而要放进 prompt 约束”。

### 实现方式
- 在 `_generator_system_prompt()` 中新增 `dst_stop_guard`：
  - 当 DST 中存在 `armed/surfaced` 未完成扰动时，显式禁止输出 `###STOP###`。
- 已移除生成后字符串清洗 STOP 的临时逻辑。

---

## 11. Perceiver fallback（v3）

### 改动目标
- 降低 LLM 评分失败时的语义漂移。

### 实现方式
- `_perceive_v3()`：主调用失败 -> retry（严格 JSON）-> heuristic fallback。
- `_heuristic_perceive_v3()`：默认中性，仅在高置信负面 cue 下给 -1。
- trace 中记录 `perceiver_mode`（`llm_primary/llm_retry/heuristic_v3/heuristic_v2`）。

---

## 12. trace/html 可观测性增强

### 改动目标
- 让每一轮都能看见 DST 全槽状态和扰动进展。

### 实现方式
- `caps_trace` 增加：
  - `selected_top_tag`
  - `dst_event`
  - `active_dst_slot`
  - `dst_slots` 全量快照
  - `gamma_selector_decision` / `tau_lapse_decision`（v3 直触发解释）
- `sim-html` 侧已支持 DST 表格与任务背景展示（在此前改动中完成）。

---

## 13. 关键收益总结（对比 v2）

- 从“规则拼接/后处理修补”升级为“DST 状态机 + 场景表层化”。
- flip/lapse 时序更可解释（arm/surface/recover 明确可视）。
- 行为冲突显著减少（单标签优先级 + 一次性触发）。
- 生成一致性更高（`surface_scenario` 与 `dst` 对齐，不再与原始 scenario 打架）。

