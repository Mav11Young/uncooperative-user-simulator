### Neural-Symbolic Agenda User Simulator (prompt_stack_user_simulator_tool_v2)

本模块实现了一个 **显式栈驱动的任务型对话用户模拟器**，核心思想是让 LLM 不再仅仅“顺从式地生成下一句回复”，而是**先以工具形式操作一个认知议程栈 (Agenda Stack)，再基于更新后的栈状态生成回复**，从而缓解传统 LLM 用户模拟器的“顺从性遗忘”（跟随 Agent 跑题、忘记原始目标）的问题。

- **传统问题**：RLHF 对齐后的 LLM 用户模拟器更像“有礼貌的跟随者”，一旦 Agent 跑偏或中途给出错误引导，LLM 很容易遗忘原始任务、提前结束或错误地认为任务已完成。
- **经典 Agenda-based 模型的优点与缺陷**：基于规则的 agenda simulator 拥有完美显式记忆（stack/agenda），但语言多样性和策略灵活性不足。
- **本模块的动机**：显式将“Stack 作为状态 (State-as-a-Stack, SaaS)”暴露给 LLM，通过函数调用工具约束其行为，让 LLM 学会使用 `push_task` / `pop_task` / `modify_top_task` / `wait` 等原子操作维护议程栈，把 LLM 从“被动对话者”提升为“带执行记忆的规划者”。

---

### 方法概览：State-as-a-Stack (SaaS)

用户模拟器的内部状态被显式建模为一个 **Agenda Stack**（LIFO 栈，见 `agenda_stack.py` 中 `AgendaStack` 类）：

- **栈元素结构**：每个元素是一个 Task Object，包含
  - `task`: 任务名称（如 "Return items", "Provide Email"）
  - `type`: `"main task"` 或 `"sub task"`
  - `requirements`: 该任务的具体约束与子目标描述
- **系统初始化**：
  - 由外部传入的 `user_goal_state["tasks"]` 作为初始 main tasks 压入栈中；
  - 系统自动在底部追加一个 `"End Conversation"` 的 main task，确保所有任务完成后以明确的结束步骤收尾。

在每一轮对话中，模拟器严格遵循 **两阶段流水线 (2-Stage Pipeline)**：

1. **Stage 1：Agenda Stack 更新 (工具调用推理阶段)**  
   对应 `PromptStackUserSimulatorToolV2._stage_1_update_stack`，使用 `STACK_UPDATE_PROMPT` 驱动 LLM 做“显式思考 + 栈操作”：
   - 输入包括：
     - User Goal Context（结构化用户目标与任务说明）
     - Extracted User Profiles（人格、沟通策略、隐私约束、conditional behaviors 等）
     - 当前 Agenda Stack 的 JSON 视图 (`agenda.get_view()`)
     - 完整对话历史文本 + 当前 Agent 回复
   - LLM 的动作空间被限制为一组 **工具调用**（见 `agenda_stack.py` 中的 Pydantic 参数模型）：
     - `think(ThinkArgs)`：**必须首先调用**，在 `thought` 中进行 checklist 检查、政策/触发器匹配、循环检测等，仅用于记录推理过程，不改变栈。
     - `wait(WaitArgs)`：决定保持栈不变，表示当前仍围绕栈顶任务推进。
     - `push_task(PushTaskArgs)`：在栈顶压入新的 sub task / main task，用于信息补全、任务分解或条件触发（如 Agent 询问邮箱、需要用户确认等）。
     - `pop_task(PopTaskArgs)`：在检查任务确实完成、或被显式放弃/终止后，弹出当前栈顶任务。
     - `modify_top_task(ModifyTaskArgs)`：在条件触发或协商后更新当前栈顶任务的 requirements（如改为“接受无背光键盘”）。
   - 事务性执行逻辑：
     - 通过 `_execute_tool_on_instance` 在 `AgendaStack` 的拷贝上逐个执行工具调用，若任一调用失败（参数错误、非法操作等），则整体回滚并重试（最多 `max_retries` 次）。
     - 仅当所有工具调用在临时栈上成功执行后，才将该临时栈 commit 替换为真实 `self.agenda`。
   - 该阶段返回：
     - LLM 使用工具的 cost（用于统计）
     - 本轮的推理文本、具体操作序列与日志（记录在 `stack_operations` 中）。

2. **Stage 2：自然语言回复生成 (NLG 阶段)**  
   对应 `PromptStackUserSimulatorToolV2._stage_2_nlg`，使用 `USER_NLG_PROMPT` 驱动 LLM 在**更新后的栈状态**上生成用户自然语言回复：
   - 输入包括：
     - 与 Stage 1 相同的 User Goal / User Profiles / Conversation History / Last Agent Message
     - **更新后的 Agenda Stack JSON** (`{{input_updated_stack_json}}`)
   - LLM 被明确要求：
     - 把 Agenda Stack 视作隐藏的“认知状态”，**绝不直接提及 stack / push / pop / JSON 等内部概念**；
     - 基于栈顶任务类型与 requirements 决定当前 utterance 的焦点（优先完成 sub task，或在 main task 上处理 pending 的子需求）；
     - 严格遵守 anti-hallucination 与隐私策略（从 `static_data` / `unknown_info` 读取信息，不虚构、不超额披露）。
   - 模型输出 `<reason>` + `<response>` 两段内容，系统通过 `parse_llm_output` 解析，仅将 `<response>` 作为真正的用户发言注入对话历史；同时记录 reasoning 以便分析。

整体调用由 `PromptStackUserSimulatorToolV2.generate_next_message` 串联完成：  
每收到一条 Agent 消息，就先 **改写并缓存历史**，依次调用 Stage 1 / Stage 2，得到新的用户回复与更新后的栈状态，并将本轮的 stack 操作与 NLG 过程附着在 `UserMessage` 上，便于后续分析与可视化。

---

### 与传统 LLM 用户模拟器的差异

- **显式执行记忆**：  
  通过 `AgendaStack` 将“用户尚未完成的意图”显式编码在一个可解释的栈结构中，而非完全依赖 LLM 的隐式记忆。

- **工具化思维链**：  
  使用 `think` + 一组受约束的栈操作工具，让 LLM 在一个小而清晰的动作空间中做决策；研究者可以直接检视每轮的 `operations` 序列，分析 LLM 是否遵守 checklist / 隐私约束 / transfer 规则等。

- **抗顺从性遗忘**：  
  通过 prompt 中的规则与示例，强制 LLM 在 POP main task 前进行完备的“子目标 checklist 检查”，在 Agent 只完成部分子任务或仅提出确认问题时，使用 `wait` / `push_task` 而非直接结束；当 Agent 将对话转接人工时，栈中 remaining tasks 会被显式清空或终止。

- **可解释与可控**：  
  研究者可以：
  - 直接观察每一轮的栈快照与工具调用序列；
  - 在 `agenda_stack.py` 中微调原子操作规则；
  - 在 `prompts.py` 中通过少量 few-shot 修改系统级行为，而无需重写整套规则引擎。

---

### 代码入口与扩展建议

- **核心类**：`PromptStackUserSimulatorToolV2`（见 `user_simulator.py`），继承自框架内部的 `UserSimulator`，通过 `generate_next_message` 提供与 Agent 的标准交互接口。
- **议程栈实现**：`AgendaStack` 及其工具参数模型定义在 `agenda_stack.py` 中，可在此新增新的原子工具（如 future task append）并同步暴露给 LLM。
- **Prompt 设计**：`STACK_UPDATE_PROMPT` 与 `USER_NLG_PROMPT` 定义在 `prompts.py` 中，包含详细的规则说明与 few-shot 示例，是本研究方法的主要“神经-符号接口”。

在此基础上，可以进一步：

- 针对不同领域（如医疗、旅行）定制不同的初始 `tasks` 与 persona / policy；
- 通过日志中的 `stack_operations` 与 `response_generation` 序列定义评测指标（如 POP 时机正确率、隐私策略遵守率、任务完成率等），系统性评估“神经符号议程机”在对抗 Instruction Drift、顺从性遗忘方面的效果。


