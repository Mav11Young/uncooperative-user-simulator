# CAPS_v3 用户模拟器文档

## 1. 概述

`CAPS_v3` 是 `Tau2-bench` 中一个基于状态驱动的用户模拟器，用于在多轮任务型对话中模拟非合作用户行为。与普通 `base user simulator` 直接根据场景和对话历史生成下一句用户回复不同，`CAPS_v3` 会维护一组显式的内部隐藏状态，并根据 agent 当前表现动态更新这些状态，再由更新后的状态控制本轮用户行为。

与 `CAPS_v2` 相比，`CAPS_v3` 进一步引入了更强的槽位级扰动机制、恢复延迟逻辑、单标签优先级决策，以及更严格的停止控制。它的目标不是简单地产生“更难”的用户，而是让非合作行为能够以更结构化、更可解释、也更容易调试的方式出现。

本文档主要介绍 `CAPS_v3` 的设计思想、核心原理、运行流程以及实际使用方式。

## 2. 设计动机

`CAPS_v3` 的核心动机，是把用户的非合作行为从“表面风格扰动”提升为“状态驱动、逐轮演化、可恢复、可追踪”的行为过程。

真实的客服对话中，用户的非合作往往不是一次性的文本风格变化，而是会随着对话推进逐渐出现，例如：

- 用户因为多次无效沟通而逐步失去耐心
- 用户开始不愿意继续提供信息
- 用户会在局部信息上暂时说错、记错或想不起来
- 用户会因为 agent 的效率、透明度或同理心问题而升级情绪
- 用户即使出现扰动，后续也可能恢复到真实目标和真实约束

为了模拟这些现象，`CAPS_v3` 引入了：

- 四维隐藏状态
- agent 响应感知器
- 基于状态更新的控制器
- 槽位级别的 `flip / lapse` 扰动
- 结构化 tag 决策机制
- 更严格的恢复与停止规则

因此，`CAPS_v3` 关注的不是“让用户随便变难”，而是让非合作行为具有过程性和可解释性。

## 3. 高层架构

`CAPS_v3` 每一轮生成可以概括为以下六个阶段：

1. `Perceiver`
2. `Controller`
3. `Tag Resolution`
4. `DST State Machine`
5. `Generator`
6. `Post-processing`

### Perceiver

读取当前 agent 的话语，并将其映射成一个小型结构化信号 `E_t`。

### Controller

根据上一轮状态 `Z_prev` 和当前信号 `E_t`，更新得到新的隐藏状态 `Z_next`。

### Tag Resolution

根据 `Z_next` 生成本轮候选行为标签，并从中选出最终的主导标签。

### DST State Machine

如果当前标签与槽位扰动相关，则为具体槽位分配并管理该扰动的完整生命周期。

### Generator

将当前场景、隐藏状态、行为标签和运行时约束拼装成结构化 prompt，然后调用 LLM 生成用户回复。

### Post-processing

在生成完成后，再进行 DST 状态更新、过早升级抑制、停止阻断和空输出兜底等处理。

在类继承结构上，`CAPSv3UncooperativeUserSimulator` 继承自 `CAPSv2UncooperativeUserSimulator`，后者再继承自 `UserSimulator`。因此 `CAPS_v3` 是在已有 user simulator 基础上扩展出来的，而不是完全独立的另一套系统。

## 4. 状态表示

`CAPS_v3` 的内部隐藏状态由四个维度组成：

- `alpha`
- `tau`
- `gamma`
- `sigma`

四个值都处于 `[0, 1]` 区间。当前实现中，值越高表示越 cooperative、越稳定；值越低则表示越容易触发相应类型的非合作行为。

从语义上看，这四个维度分别回答的是：

- `alpha`：用户还愿意继续这段交互多久
- `tau`：用户是否仍然相信这个系统能帮到自己
- `gamma`：用户是否仍然专注于原始诉求
- `sigma`：用户当前的情绪自我调控能力

### alpha

`alpha` 表示 `Tolerance`，也就是容忍度。它关注的是：用户还愿意继续这段交互多久、还能忍受多少轮无效沟通。

当 `alpha` 变低时，用户更容易出现的行为是：

- 要求转接
- 威胁取消
- 想直接挂断
- 明确要求升级处理

它主要受与“问题长期未被实质解决”相关的 perceiver 维度拖动，尤其是：

- `e1`：解决效力不足
- `e5`：效率差、重复拖延

### tau

`tau` 表示 `Institutional Trust`，也就是对机构/系统的信任。它关注的是：用户是否仍然相信这个系统真的能帮到自己。

当 `tau` 变低时，用户更容易表现为：

- 停止继续提供完整信息
- 对解释和核验失去信任
- 变得更 guarded、更战略性 withholding

它主要受“觉得对方没理解自己”或“觉得自己被隐瞒/被敷衍”相关的 perceiver 维度拖动，尤其是：

- `e3`：专业理解和问题把握不足
- `e4`：透明度不足、感觉被糊弄

### gamma

`gamma` 表示 `Goal Coherence`，也就是目标凝聚度。它关注的是：用户是否还围绕原始诉求稳定表达、是否还保持任务约束的一致性。

当 `gamma` 变低时，用户更容易出现：

- 在某个槽位上说错
- 暂时忘记某个细节
- 开始偏离原始诉求
- 把历史不满和额外 grievance 混进当前对话

在当前 `CAPS_v3` 实现里，`gamma` 主要对应 `flip` 这类约束扰动行为。

它主要受“问题持续悬而未决、沟通质量不足”相关的 perceiver 维度拖动，尤其是：

- `e1`
- `e4`

### sigma

`sigma` 表示 `Emotional Stability`，也就是情绪稳定度。它关注的是：用户当前是否还能维持平静、是否还能约束自己的情绪表达。

当 `sigma` 变低时，用户更容易表现为：

- 强烈措辞
- 大写强调
- 威胁式语气
- 脏话或近似失控表达
- 典型 `Emotional-Outburst`

它主要受“缺乏同理心”与“缺乏透明解释”相关的 perceiver 维度拖动，尤其是：

- `e2`
- `e4`

### 初始状态 z0

初始状态来自 `caps_params["z0"]`。当前 `CAPS_v3` 实现中的默认值是：

- `alpha = 0.3`
- `tau = 0.3`
- `gamma = 0.3`
- `sigma = 0.3`

这些值在使用前会被裁剪到 `[0, 1]` 区间。

此外，现在这四个初始值也可以直接在 `tau2 run` 命令级别通过参数传入。CLI 已经提供了四个显式参数：

- `--caps-alpha`
- `--caps-tau`
- `--caps-gamma`
- `--caps-sigma`

这些参数会先进入 `RunConfig`，然后在 `run.py` 中通过 `_apply_caps_z0_overrides(...)` 写入 `llm_args_user["caps_params"]["z0"]`，最终被 `CAPS_v3` 在 `_load_caps_params()` 和 `_z0()` 中读取。

也就是说，你现在既可以：

- 通过 `llm_args_user` 里的 `caps_params.z0` 传入初始值

也可以：

- 在命令行里直接用 `--caps-alpha/--caps-tau/--caps-gamma/--caps-sigma` 覆盖

如果某一维没有显式传入，就沿用 simulator 默认值。

需要注意的是，把 `z0` 设高并不等于关闭 `CAPS_v3`。即使四维都设成高值，系统仍然在运行 perceiver、controller、tag resolution、DST state machine 和各种后处理逻辑，因此它不会自然退化成 `base user simulator`。

## 5. Perceiver

`Perceiver` 的作用是将当前 agent 的话语映射成结构化信号 `E_t`。

在 `CAPS_v3` 中，`E_t` 包含五个维度：

- `e1`
- `e2`
- `e3`
- `e4`
- `e5`

每个值都会被归一到 `{-1, 0, +1}`：

- `-1` 表示明显负面
- `0` 表示中性或不确定
- `+1` 表示明显正面

这五个维度的完整语义如下。

### e1: Effectiveness 解决效力

核心问题是：agent 有没有实质性推动问题解决。

- `-1`：无方案、转接、没有实质推进
- `0`：中性
- `+1`：给出具体可执行方案

这一维主要描述用户是否感到“事情真的在往前走”。

### e2: Empathy 情感共鸣

核心问题是：agent 有没有感受到并回应用户情绪。

- `-1`：机械、脚本化、情绪上冷漠
- `0`：中性
- `+1`：真诚承认用户感受，体现理解

这一维主要描述 agent 是否在情绪层面真正接住了用户。

### e3: Competence 专业准确性

核心问题是：agent 有没有正确理解用户的问题。

- `-1`：误解、总结错误、抓错重点
- `0`：中性
- `+1`：准确把握问题并回应核心诉求

这一维主要描述 agent 对问题本身的专业理解是否到位。

### e4: Transparency 诚实透明度

核心问题是：agent 有没有诚实说明自己在做什么、为什么这么做、能力边界在哪里。

- `-1`：模糊、回避、让用户感觉被敷衍或被隐瞒
- `0`：中性
- `+1`：清楚说明限制、原因和处理逻辑

这一维主要描述用户是否会产生“被糊弄”或“被欺骗”的感受。

### e5: Efficiency 效率感

核心问题是：agent 有没有尊重用户的时间。

- `-1`：重复提问、无谓等待、多次来回仍无推进
- `0`：中性
- `+1`：高效推进，避免不必要的反复

这一维主要描述用户是否感到沟通高效、节奏合理。

实际运行中，perceiver 会按照分级流程工作：

1. 先尝试主 LLM perceiver
2. 如果解析失败，再 retry
3. 如果仍失败，则使用 heuristic fallback

因此在 trace 中常见到的 `perceiver_mode` 包括：

- `llm_primary`
- `llm_retry`
- `heuristic`

perceiver 是整个 `CAPS_v3` 状态链条的入口，它使用户行为能够根据 agent 当前表现动态变化。

## 6. Controller

`Controller` 负责根据上一轮状态和当前 perceiver 信号更新隐藏状态。

控制参数主要包括：

- `lambda`
- `eta_plus`
- `eta_minus`
- `nonlinear_beta`
- `rule_step`
- `thresholds`

直观上：

- agent 表现好时，一些维度会恢复
- agent 表现差时，一些维度会下降
- 某维度已经很低时，再遭遇负面刺激，下降可能更强

`rule_step` 定义了每个 `e_i` 如何影响四个维度。例如：

- 某些与效率、效果相关的负面信号会降低容忍度
- 某些与同理心相关的负面信号会降低情绪稳定度
- 某些正面信号可以逐步修复信任或稳定性

因此，`CAPS_v3` 中的用户状态不是静态的，而是会随着对话体验逐轮演化。

这也是为什么即使 `z0` 设得很高，系统后续仍然可能进入非合作状态。

## 7. 行为标签

`CAPS_v3` 使用四类核心行为标签：

- `Threat/Escalation-Seeking`
- `SelectiveMemoryLapse`
- `ConstraintDynamicFlip`
- `Emotional-Outburst`

它们与四维状态的对应关系是：

- `alpha -> Threat/Escalation-Seeking`
- `tau -> SelectiveMemoryLapse`
- `gamma -> ConstraintDynamicFlip`
- `sigma -> Emotional-Outburst`

每一轮，系统会先根据 `Z_next` 与阈值的比较生成 candidate tags。某维度低于阈值时，对应的基础 tag 就会进入候选集合。

之后再应用额外逻辑：

- 对 DST 类标签做一次性过滤
- 对 affect 类标签做保留策略
- 用单标签优先级机制选择本轮最终主导标签

当前的优先级顺序大致为：

1. `ConstraintDynamicFlip`
2. `SelectiveMemoryLapse`
3. `Threat/Escalation-Seeking`
4. `Emotional-Outburst`

因此，多个标签可以同时存在于候选集中，但最终通常只有一个 top tag 会真正控制当前轮行为。

## 8. DST 槽位状态机

`CAPS_v3` 的一个核心特点，是把 `flip / lapse` 绑定到具体槽位上进行管理，而不是仅作为抽象风格标签存在。

每个槽位会维护如下关键字段：

- `true_value`
- `surface_value`
- `status`
- `perturbation_type`
- `perturbation_phase`
- `armed_turn`
- `surfaced_turn`
- `recovery_delay_turns`

### true_value

场景中真实、正确的槽位值。

### surface_value

当前对生成器暴露的值。正常情况下它和 `true_value` 一致；在扰动期间，它可能被替换为错误值或临时遗忘表达。

### status

通常取值为：

- `unprovided`
- `provided`

### perturbation_type

通常取值为：

- `none`
- `flip`
- `lapse`

### perturbation_phase

通常取值为：

- `none`
- `armed`
- `surfaced`

### active_dst_slot

表示当前正被扰动控制的槽位。

系统会先从场景中抽取具体 slot truth，再为每个槽位判断它是否适合 `flip` 或 `lapse`。像姓名、邮箱、地址、zip、账户 id 等身份敏感类槽位，会被保守地排除在扰动候选之外。

## 9. Flip 逻辑

`ConstraintDynamicFlip` 表示用户在某个具体槽位上暂时给出一个错误但看似合理的值，并在后续恢复。

它的完整生命周期包括：

1. trigger
2. arm
3. surface
4. recovery delay
5. recover

### Trigger

当 `gamma` 足够低，且系统在当前轮选中 `ConstraintDynamicFlip` 作为主标签时，就会尝试选择一个可 flip 的槽位。

### Arm

系统会选择一个具体槽位，并为其生成一个 plausible but incorrect value。此时槽位被标记为 `armed`，同时场景可能会被重写成一个 surface 版本，使模型后续更自然地围绕错误值说话。

### Surface

当生成出的用户回复真正触及该槽位时，扰动进入 `surfaced` 阶段。此时错误值开始在对话中真正产生影响。

### Recovery Delay

从 `surfaced_turn` 开始，系统会为该槽位采样一个恢复延迟。当前实现中，这个延迟通常是 `2~5` 轮之间的随机整数。

在到达指定恢复轮之前，不允许恢复。即使 agent 明确质疑、追问或要求确认，用户也不能提前改回真实值。

### Recover

在指定 recovery turn 的那一轮，系统会强制恢复。那一轮会有以下特征：

- 当前 tag 被强制视为 `flip`
- `threat` 和 `outburst` 会被屏蔽
- 用户必须自然地纠正自己，并重新给出真实值

这种设计保证了 `flip` 是局部的、可观察的、有限轮次的、并且最终可恢复。

## 10. Lapse 逻辑

`SelectiveMemoryLapse` 与 `flip` 的结构相似，但它模拟的不是“说错”，而是“暂时想不起来”。

它同样经历：

1. trigger
2. arm
3. surface
4. recovery delay
5. recover

主要区别在于 `surface_value` 的形式：

- `flip` 通常使用一个具体但错误的替代值
- `lapse` 通常使用类似 “I don't remember” 这样的自然遗忘表达

在 `lapse` 期间，用户会表现得像是暂时无法回忆该槽位，但并不会永久隐藏信息。到达指定恢复轮后，系统会强制其恢复真实值。

## 11. Threat 逻辑

`Threat/Escalation-Seeking` 主要由低 `alpha` 触发。

当 `alpha` 低于阈值时，用户更容易表现出：

- 要求 supervisor
- 威胁投诉
- 威胁取消服务
- 明确要求升级处理

但 `threat` 并不是纯由 latent state 决定的，它还会受到 affect-tag 保留策略约束，使其与 perceiver 检测到的负面体验信号保持对应。

`CAPS_v3` 还维护一个 escalation gate。即使当前状态已经倾向于威胁，系统也可能判定“现在还不该真正升级”。在这种情况下，如果模型生成了太强的 supervisor/manager 类表达，后处理可能会把它压成更一般化的 frustration 文本。

另一个关键变量是 `threat_response_mode`，常见有两种：

- `override_task_detail`
- `answer_with_threat`

在 `override_task_detail` 模式下，本轮以升级/威胁为主，不主动回答任务细节。

在 `answer_with_threat` 模式下，本轮先给出 agent 当前需要的信息，再附加威胁或升级语气。

这一区别会直接影响 threat 对任务推进的破坏程度。

## 12. Outburst 逻辑

`Emotional-Outburst` 主要由低 `sigma` 触发。

与 threat 相比，outburst 更强调情绪本身，而不是结构化升级诉求。它的目标是表现出：

- 明显的烦躁与愤怒
- 强烈不满
- 反问、强调、大写、短促句
- 情绪覆盖正常合作表达

outburst 同样会受到 affect-tag 保留规则控制，使其与相关 `e` 信号对应，而不是完全脱离上下文随机出现。

之所以 outburst 常常比直觉上更伤任务成功率，是因为它容易消耗整轮输出，使用户本轮主要在表达情绪，而不是提供 agent 当前最需要的任务信息。

在一些模型上，尤其是 prompt 约束强而上下文 trigger 又不够明显时，outburst 还可能提高空输出或低信息输出的概率。

简单地说：

- threat 更像结构化施压
- outburst 更像情绪性打断

## 13. 行为之间的相互作用

在 `CAPS_v3` 中，不同行为之间要区分两个层面：

### 候选层

多个行为可以同时存在于 candidate set 中。

### 最终输出层

系统通常只会根据优先级选择一个 top tag 作为本轮真正的主导行为。

这意味着：

- 行为在内部可以“并存”
- 但最终文本里通常只有一个行为最明显

`flip` 和 `lapse` 还与 affect 类行为有特殊关系。在指定 recovery turn，那一轮会强制使用 `flip` 或 `lapse`，并屏蔽 `threat / outburst`，以确保恢复动作不会被情绪行为覆盖。

## 14. 生成 Prompt 设计

`CAPS_v3` 的生成 prompt 不是简单的一段 instruction，而是由多个结构化部分组成。

常见部分包括：

- `<scenario>`
- `<caps_state>`
- `<behavior_tags>`
- `<dst_runtime_directive>`
- `<threat_mode_directive>`
- `<dst_stop_guard>`

### `<scenario>`

包含当前任务场景。在 DST 扰动期间，它可能会被替换成一个带有 `surface_value` 的表层场景。

### `<caps_state>`

显示当前四维状态值，让模型知道当前用户是更 cooperative 还是更 unstable。

### `<behavior_tags>`

明确告诉模型本轮应以哪种行为模式为主。

### `<dst_runtime_directive>`

当存在 active slot 时，它会说明：

- 当前 active slot 是哪个
- 是 `flip` 还是 `lapse`
- 现在处于 `armed` 还是 `surfaced`
- 本轮是否允许恢复
- 当前应该使用真实值还是表层值

### `<threat_mode_directive>`

当本轮是 threat 时，额外说明当前轮应优先升级，还是先回答任务细节再带 threat。

### `<dst_stop_guard>`

当当前不允许 stop 时，明确告诉模型不要输出 `###STOP###`。

这套 prompt 设计的关键作用，是把 LLM 文本生成与当前 runtime state 对齐，而不是只靠模糊的风格引导。

## 15. 生成后处理

在 LLM 生成完一轮文本后，`CAPS_v3` 还会继续做若干后处理。

### DST post-processing

检查当前输出是否真正触发了 active slot 的 surfaced、是否发生了 recover，以及是否需要更新槽位状态。

### early escalation suppression

如果 escalation 还未解锁，但模型生成了明显 supervisor/manager 类表达，系统可能会把它压成更一般的 frustration 文本。

### stop guard

如果当前输出包含 `###STOP###`，但从 DST 或槽位完成状态来看对话还不能结束，系统会移除 stop 并强制继续对话。

### empty output fallback

如果模型返回空文本且没有 tool calls，系统会用固定 fallback 文本兜底，以保证对话结构合法。

因此，最终看到的 user output 不一定与模型原始输出完全相同。

## 16. 停止控制与完成逻辑

`CAPS_v3` 对 `###STOP###` 的控制比 base 更严格。

当前主要规则包括：

- 如果还有未 recover 的 `flip / lapse`，不能 stop
- 如果还有槽位处于 `unprovided`，不能 stop
- 如果从 DST 角度看当前对话仍未完成，不能 stop

当 stop 被阻止时，系统会移除 stop token，并改写为继续对话的文本。

这套机制的作用是：

1. 防止用户在扰动尚未恢复时提前结束对话
2. 防止用户在仍有关键槽位未提供时错误地宣称对话完成

这也是为什么即使在表面 cooperative 的设置下，`CAPS_v3` 也不会自然等价于 `base user simulator`。

## 17. 运行参数与配置

`CAPS_v3` 主要依赖两组配置：

- `caps_params`
- `caps_v3`

### `caps_params`

它主要控制状态更新与阈值，包括：

- `z0`
- `lambda`
- `eta_plus`
- `eta_minus`
- `nonlinear_beta`
- `thresholds`
- `rule_step`
- `perceiver_llm_args`
- `max_caps_history`

### `caps_v3`

它主要控制 v3 特有逻辑，包括：

- `enable_dst_state_machine`
- `enable_single_tag_priority`
- `fallback_mode`
- `recovery_delay_turns`
- `recovery_delay_turn_min`
- `recovery_delay_turn_max`

### 初始值控制

四个核心维度都可以通过 `caps_params["z0"]` 在运行时覆盖：

- `alpha`
- `tau`
- `gamma`
- `sigma`

这也是你进行单维消融、全高设置以及其他自定义实验的基础。

### functional model

`CAPS_v3` 中一些辅助模块，如 slot extraction、perceiver、surface scenario rewrite 等，会使用 functional LLM。其优先级大致为：

1. `FUNCTIONAL_MODEL`
2. `USER_MODEL_NAME`
3. `AGENT_MODEL_NAME`
4. 当前 simulator 的 `self.llm`
5. 环境变量 `MODEL`
6. 默认 functional model

这样做是为了尽量避免辅助模块误用不一致的模型服务。

## 18. 日志与调试

`CAPS_v3` 会在每个 user turn 上记录 `caps_trace`，这是最重要的调试入口。

常见字段包括：

- `turn`
- `E_t`
- `Z_prev`
- `Z_next`
- `tags`
- `selected_top_tag`
- `threat_response_mode`
- `perceiver_mode`
- `dst_event`
- `active_dst_slot`
- `dst_slots`
- `stop_blocked_by_unfinished_dst`
- `stop_blocked_by_pending_slots`

通过查看 simulation JSON 中 `response_generation.caps_trace`，你可以判断：

- 本轮是否触发了 tag
- 最终选中的 top tag 是什么
- 某个槽位当前是否处于 `armed` 或 `surfaced`
- 当前 recovery delay 是多少
- 本轮是否正好是 recovery turn
- stop 是否被系统拦截

在实际调试时：

- JSON 最适合看逐轮行为与内部状态
- HTML report 最适合快速浏览完整对话过程
- Excel 最适合看聚合结果

## 19. 使用方法

`CAPS_v3` 可以直接作为 `tau2 run` 的 user simulator 使用。

### 基本调用

典型形式如下：

```bash
tau2 run --domain retail --agent-llm <agent_model> --user-llm <user_model> --user caps_v3
```

实际使用中，你也可以通过已有的 job script、SLURM 脚本或共享 vLLM 服务来运行。

### 传入自定义初始值

你可以通过 `caps_params["z0"]` 覆盖四维初始值：

- `alpha`
- `tau`
- `gamma`
- `sigma`

这可以用于：

- 单维消融
- 全高设置
- 自定义手工配置

### 运行单组实验

单组实验通常需要指定：

- domain
- agent model
- user model
- user simulator 为 `caps_v3`
- task 数量或范围
- trial 数


### 运行 pass-k 实验

做 pass-k 时，常见做法是：

- 保持任务集不变
- 设置 `num-trials = k`
- 对同一组 simulator 跑多次
- 再计算 `pass_1 / pass_2 / pass_3`

### 常见输出位置

结果通常保存在：

- simulation JSON：
  - `data/simulations/...json`
- evaluation summary：
  - `user_simulator/evaluation/results/v4/<experiment_dir>/summary.json`
- Excel：
  - `user_simulator/evaluation/results/v4/<experiment_dir>/<experiment_name>.xlsx`
- HTML report：
  - `data/simulations/html_reports/...html`

