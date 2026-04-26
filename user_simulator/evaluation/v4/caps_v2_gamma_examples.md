# CAPSv2 Gamma 重构最小示例

本文档用于快速确认新逻辑已经生效（不需要跑完整实验）。

## 1) `ConstraintDynamicFlip` 示例（先错后纠）

- 前提：`gamma < threshold` 且 selector 判定当前语境更像“约束确认”
- 回合 A（触发扰动）：
  - 用户可能输出：`Actually, refund_condition is not refund_required_only.`
  - `caps_trace.gamma_event.event_type = "flip_wrong"`
- 回合 B/C（澄清后恢复）：
  - 用户应输出纠正：`Correction: refund_condition should be refund_required_only.`
  - `caps_trace.gamma_event.event_type = "flip_correct"`

期望：最终约束回到 `goal_constraints_snapshot` 的原值。

## 2) `SelectiveMemoryLapse` 示例（短时失忆恢复）

- 前提：`gamma < threshold` 且 selector 判定当前语境更像“槽位追问”
- 回合 A（触发失忆）：
  - 用户可能输出：`I can't recall the exact order_id right now.`
  - `caps_trace.gamma_event.event_type = "lapse"`
- 回合 B/C（agent追问后恢复）：
  - 用户应输出：`I remember now: order_id is ORD-12345.`
  - `caps_trace.gamma_event.event_type = "recall"`

期望：不出现持续失忆或永久隐瞒。

## 3) 如何在结果中检查

查看 simulation 里每条 user turn 的 `response_generation.caps_trace`，重点字段：

- `gamma_selector_decision`
  - `gamma_triggered`
  - `selected_tag`（`ConstraintDynamicFlip` / `SelectiveMemoryLapse`）
  - `reason`
- `gamma_event`
  - `event_type`（`flip_wrong` / `flip_correct` / `lapse` / `recall` / `none`）
  - `field_name`
  - `value_before`
  - `value_after`

如果能在一个短对话中观察到：

- `flip_wrong -> flip_correct`，或
- `lapse -> recall`

且对话结束后约束与原始目标一致，即说明本次 gamma 重构功能已生效。
