# 自动化任务型对话数据构造系统

## 📋 目录

- [系统概述](#系统概述)
- [核心设计思想](#核心设计思想)
- [系统架构](#系统架构)
- [核心模块详解](#核心模块详解)
- [功能特性](#功能特性)
- [技术优势](#技术优势)
- [使用指南](#使用指南)
- [扩展性设计](#扩展性设计)

---

## 系统概述

本系统是一个**完全基于规则的、基于数据库真实状态的自动化任务合成流水线**，专门用于生成高质量的任务型对话评估数据。系统的核心目标在于确保 **"Golden Actions" 的绝对正确性**，进而确保最终任务数据库状态的正确性。

### 核心特点

- ✅ **确定性生成**：基于真实数据库状态，确保所有生成的任务都有唯一、确定的解决方案
- ✅ **Golden Actions 验证**：通过全知执行器验证每个任务的可行性，确保答案的正确性
- ✅ **复杂对话流程**：支持条件分支、失败回退、多任务并发等非线性对话结构
- ✅ **真实用户行为模拟**：包含隐私陷阱、记忆遗忘、交互协议等真实用户心理模式
- ✅ **可扩展架构**：模块化设计，易于添加新的任务类型和约束条件

---

## 核心设计思想

### 1. 基于真实状态的确定性生成

**设计理念**：所有任务生成都基于数据库的真实状态，确保：
- 每个任务都有唯一确定的解决方案
- 生成的约束条件在数据库中确实存在满足条件的物品
- 订单状态、库存状态等都与真实数据一致

**实现方式**：
- `RetailWorld` 维护完整的数据库状态和索引
- `ExpertAgentSimulator` 在执行前验证所有约束的可行性
- 如果存在歧义或不可行，系统会抛出明确的错误

### 2. Golden Actions 优先原则

**设计理念**：Golden Actions 的正确性是评估数据质量的核心，必须绝对保证。

**实现方式**：
- `ExpertAgentSimulator` 作为"全知执行器"，每一步都：
  - 检查状态合法性（订单状态、库存等）
  - 验证约束条件的唯一性（避免歧义）
  - 确保所有操作都符合业务规则
- 如果无法找到唯一解，系统会：
  - 抛出 `AmbiguousIntentError`（意图歧义）
  - 或返回 `transfer_to_human_agents`（业务不可行）

### 3. 分层抽象的任务生成

**设计理念**：将任务生成分为三个层次，每层独立可扩展。

```
Layer 1: Flow Logic (做什么)
    ↓
Layer 2: Intent Constraints (换成什么/怎么换)
    ↓
Layer 3: Interaction Style (怎么说/交互陷阱)
```

**优势**：
- 每层可以独立扩展新功能
- 不同层次的组合产生丰富的任务变体
- 清晰的职责分离，易于维护

### 4. 状态依赖的动态条件

**设计理念**：任务流程应该根据数据库的实时状态动态调整，而不是静态模板。

**实现方式**：
- `conditional_flow` 支持多种条件类型：
  - `status_check`：订单状态检查
  - `total_amount_check`：订单金额检查
  - `item_count_check`：物品数量检查
  - `has_tracking_check`：物流跟踪号检查
  - `payment_method_check`：支付方式检查
  - `item_availability_check`：库存可用性检查（新增）
- 条件结果决定不同的执行路径

### 5. 真实用户心理模式

**设计理念**：模拟真实用户的复杂心理和行为模式，而非简单的指令执行。

**实现方式**：
- **记忆遗忘**：用户可能忘记订单号、邮箱等信息
- **隐私保护**：用户可能拒绝提供敏感信息
- **后悔行为**：用户可能在确认后改变主意
- **预算控制**：用户有明确的预算限制
- **部分信息披露**：用户可能只提供部分信息，需要Agent主动询问

---

## 系统架构

```
┌─────────────────────────────────────────────────────────────┐
│                    TauBenchDataSynthesizer                    │
│                    (主控制器/集成器)                           │
└─────────────────────────────────────────────────────────────┘
                            │
        ┌───────────────────┼───────────────────┐
        │                   │                   │
        ▼                   ▼                   ▼
┌──────────────┐   ┌──────────────┐   ┌──────────────┐
│ RetailWorld  │   │  Scenario    │   │   Expert     │
│   (环境)     │   │  Generator   │   │   Agent      │
│              │   │ (任务生成器) │   │  Simulator   │
│ - 数据库管理 │   │              │   │ (全知执行器) │
│ - 索引构建   │   │ - Flow生成   │   │              │
│ - 数据检索   │   │ - 约束注入   │   │ - 可行性检查 │
│              │   │ - NLG渲染    │   │ - 动作生成   │
└──────────────┘   └──────────────┘   └──────────────┘
        │                   │                   │
        └───────────────────┼───────────────────┘
                            │
                            ▼
                    ┌──────────────┐
                    │  输出数据     │
                    │  (JSON格式)   │
                    └──────────────┘
```

### 数据流

1. **初始化阶段**：
   - `RetailWorld` 加载数据库并构建索引
   - `ScenarioGenerator` 和 `ExpertAgentSimulator` 初始化

2. **生成阶段**：
   - `ScenarioGenerator` 根据用户和订单生成任务脚本（Script）
   - Script 包含多个步骤（Steps），每个步骤定义了一个任务或查询

3. **验证阶段**：
   - `ExpertAgentSimulator` 执行 Script，生成 Golden Actions
   - 验证每个步骤的可行性，确保唯一解

4. **后处理阶段**：
   - 优化动作序列（去重、合并）
   - 提取通信信息
   - 格式化输出

---

## 核心模块详解

### 1. RetailWorld (环境模块)

**职责**：维护数据库状态，提供数据查找接口

**核心功能**：
- 数据库加载和索引构建
- 多维索引（用户邮箱、姓名+邮编、产品名称、物品标签）
- 确定性数据检索（支持库存检查）
- 支付方式信息查询（用于余额检查）

**关键方法**：
```python
find_items_by_criteria(product_id, criteria, must_be_available=True)
check_order_uniqueness(user_id, product_name, options)
get_payment_method_info(user_id, payment_id)
```

**设计亮点**：
- 一次性构建所有索引，避免运行时查询
- 支持标签匹配、价格筛选等复杂查询
- 强制库存检查，确保只返回可用物品

### 2. ScenarioGenerator (任务生成器)

**职责**：负责"出题"，构建复杂的对话流程

**核心组件**：

#### 2.1 ConditionFactory (条件工厂)

负责生成各种类型的任务模板：

- **Flow Logic (做什么)**：
  - `state_dependent_flow`：状态依赖型（条件分支）
  - `fallback_flow`：降级回退型
  - `atomic_flow`：原子组合型（All-or-Nothing）
  - `independent_flow`：独立多意图型
  - `bulk_flow`：批量升级/降级型
  - `regret_flow`：后悔行为型

- **Intent Constraints (换成什么)**：
  - `inject_price_constraint`：价格约束（更便宜/更贵/不加价）
  - `inject_attribute_constraint`：属性约束（颜色、尺寸等）
  - `inject_budget_constraint`：预算约束（新增）
  - `inject_payment_constraint`：支付方式约束
  - `inject_sequential_chain`：顺序偏好链

- **Interaction Style (怎么说)**：
  - `inject_protocol_trigger`：协议触发（要求Agent先做某事）
  - `inject_partial_reveal`：部分信息披露

#### 2.2 ScenarioGenerator (场景生成器)

负责整合所有组件，生成完整的会话脚本：

- 用户选择和任务分配
- Hidden State 生成（鉴权状态、记忆状态）
- 约束递归注入
- 自然语言渲染

**设计亮点**：
- 递归注入约束，支持嵌套结构
- 基于 Hidden State 的一致性风格注入
- 支持调试模式，可强制指定流程类型

### 3. ExpertAgentSimulator (全知执行器)

**职责**：生成 Golden Actions，确保绝对正确性

**核心原则**：
1. **唯一性检查**：每个约束必须产生唯一解
2. **状态合法性**：所有操作必须符合业务规则
3. **确定性执行**：相同输入必须产生相同输出

**执行流程**：

```
1. Auth Resolution (鉴权)
   ↓
2. Target Resolution (目标订单定位)
   ↓
3. Flow Router (流程路由)
   ↓
4. Intent Handlers (意图处理)
   ↓
5. Inventory Probing (库存探测)
   ↓
6. Constraint Checking (约束验证)
   ↓
7. Action Generation (动作生成)
```

**关键机制**：

- **可行性检查** (`_check_intent_feasibility`)：
  - 检查订单状态是否允许操作
  - 检查库存是否满足约束

- **库存探测** (`_probe_inventory`)：
  - 根据约束条件查找满足要求的物品
  - 确保唯一性，避免歧义

- **约束验证** (`_check_constraints`)：
  - 价格约束（更便宜/更贵/不加价）
  - 属性约束（必须包含/不能包含某些标签）
  - 预算约束（总价上限/差价上限）

- **动作批处理** (`_batch_tool_calls`)：
  - 合并同类型的多次操作为单次工具调用
  - 优化动作序列，减少冗余

**错误处理**：
- `AmbiguousIntentError`：当约束条件产生多个解时抛出
- `RuntimeError`：当业务规则不允许时抛出
- `transfer_to_human_agents`：当无法自动处理时返回转人工

### 4. DifficultyConfig (难度配置)

**职责**：控制任务生成的复杂度

**难度等级**：
- `easy`：单任务，简单约束
- `medium`：双任务，中等复杂度
- `hard`：多任务，高复杂度
- `expert`：多任务并发，最高复杂度

**可配置参数**：
- `num_tasks`：任务数量
- `condition_prob`：条件分支概率
- `complex_constraints`：是否启用复杂约束
- `prob_auth_forgot`：忘记邮箱概率
- `prob_auth_withhold`：拒绝提供邮箱概率
- `prob_forget_order_id`：忘记订单号概率

---

## 功能特性

### 1. 基础任务类型

- ✅ **订单取消** (`cancel_order`)
- ✅ **订单退货** (`return_item`)
- ✅ **订单换货** (`exchange_item`)
- ✅ **订单修改** (`modify_item`)
- ✅ **地址修改** (`modify_pending_order_address`)
- ✅ **支付方式修改** (`modify_pending_order_payment`)
- ✅ **订单查询** (`get_order_details`)

### 2. 高级查询功能（新增）

#### 2.1 比较查询 (`compare_query`)

支持比较多个订单的信息：
- 最高/最低金额订单
- 最多物品订单
- 最早/最新订单

**触发方式**：20% 概率作为前置查询，15% 概率作为后置查询

#### 2.2 聚合查询 (`aggregate_query`)

支持聚合用户历史数据：
- 总消费金额（所有订单/已完成订单）
- 订单数量统计（pending/delivered/全部）
- 平均订单金额

**触发方式**：20% 概率作为前置查询，15% 概率作为后置查询

### 3. 复杂流程类型

#### 3.1 状态依赖流 (`conditional_flow`)

根据订单状态或其他条件决定执行路径：

**支持的条件类型**：
- `status_check`：订单状态（pending/delivered/processed）
- `total_amount_check`：订单总金额（>= / < 阈值）
- `item_count_check`：物品数量（== 1 / != 1）
- `has_tracking_check`：是否有物流跟踪号
- `payment_method_check`：支付方式类型（gift_card/credit_card/paypal）
- `item_availability_check`：库存可用性（新增）

**用户心理模式**：
- `rejection`：彻底反悔（Cancel/Return）
- `correction`：规格纠错（Modify/Exchange）
- `downgrade`：预算控制（换便宜的/退货）
- `upgrade`：升级需求（换更好的）

#### 3.2 降级回退流 (`fallback_flow`)

尝试主要方案，如果不可行则执行备选方案：

- `cancel_to_return`：想取消 → 已发货 → 退货
- `modify_to_exchange`：想修改 → 已发货 → 换货
- `exchange_to_return`：想换货 → 没库存 → 退款

#### 3.3 原子组合流 (`atomic_flow`)

多个操作必须同时成功，否则全部不执行：

- `bulk_return`：批量退货
- `bulk_exchange`：批量换货
- `mixed_return_exchange`：混合操作（退一个换一个）

**失败策略**：
- `none`：全部取消
- `prefer_cheapest`：选择最省钱的
- `prefer_most_expensive`：选择最贵的
- `prefer_exchange`：优先换货
- `prefer_return`：优先退货

#### 3.4 独立多意图流 (`independent_flow`)

多个任务独立执行，失败的忽略，成功的执行：

- 尽可能多地完成任务
- 每个任务使用统一的支付方式

#### 3.5 批量更新流 (`bulk_flow`)

全单升级或降级：

- `upgrade`：所有物品升级到最贵版本
- `downgrade`：所有物品降级到最便宜版本
- 支持额外的属性约束

#### 3.6 后悔流 (`regret_flow`)

模拟用户后悔行为：

- `conf_regret`：确认阶段后悔（Modify → Cancel）
- `post_regret`：执行后后悔（Modify Address → 改回去）

### 4. 约束类型

#### 4.1 价格约束 (`price_check`)

- `lt`：更便宜
- `gt`：更贵（升级）
- `lte`：不加价（同价或更便宜）

#### 4.2 属性约束 (`attribute_match`)

- `has_all`：必须包含所有指定标签（如 "blue" 和 "cotton"）
- `not_in`：不能包含指定标签（如 "not white"）

#### 4.3 预算约束 (`budget_constraint`)（新增）

- `absolute_max`：总金额不超过某个值
- `price_diff_max`：差价不超过某个值

**触发条件**：25% 概率在 `exchange_item` 时注入

#### 4.4 库存可用性检查 (`item_availability_check`)（新增）

- 检查目标物品是否有可用的替代品
- 只在 `delivered` 状态下使用（因为只有换货才需要关注库存）
- 有库存 → Exchange，无库存 → Return

### 5. 交互陷阱

#### 5.1 隐私陷阱

- `refuse_email`：拒绝提供邮箱（需要Agent再次询问）
- `refuse_order_id`：拒绝提供订单号（需要Agent通过描述查找）

#### 5.2 记忆遗忘

- `FORGOT`：忘记邮箱（必须使用姓名+邮编）
- `prob_forget_order_id`：忘记订单号（需要Agent通过描述查找）

#### 5.3 部分信息披露

- `partial_address`：只提供街道名，需要Agent询问城市/邮编
- `partial_name`：只提供名，需要Agent询问姓
- `vague_intent`：只说"有问题"，不说明具体问题

#### 5.4 协议触发

- `verify_refund_amount`：要求Agent先告知退款金额
- `confirm_address_readback`：要求Agent复述完整地址

---

## 技术优势

### 1. 确定性保证

**优势**：
- 所有任务都有唯一确定的解决方案
- Golden Actions 的正确性得到绝对保证
- 可复现：相同输入产生相同输出

**实现**：
- 基于真实数据库状态生成
- 全知执行器验证每个约束的唯一性
- 如果存在歧义，系统会明确报错

### 2. 真实性与多样性

**优势**：
- 模拟真实用户的复杂心理和行为
- 支持多种对话流程和交互模式
- 丰富的约束组合产生大量任务变体

**实现**：
- 多种用户心理模式（rejection/correction/downgrade/upgrade）
- 多种交互陷阱（隐私保护/记忆遗忘/部分信息披露）
- 递归约束注入，支持复杂的嵌套结构

### 3. 可扩展性

**优势**：
- 模块化设计，易于添加新功能
- 清晰的职责分离
- 支持调试模式，便于开发和测试

**实现**：
- 三层抽象（Flow Logic / Intent Constraints / Interaction Style）
- 工厂模式生成不同类型的任务模板
- 插件化的约束注入机制

### 4. 质量保证

**优势**：
- 自动验证任务的可行性
- 区分可完成和不可完成的任务
- 错误样本单独收集，便于分析

**实现**：
- 可行性检查确保所有操作合法
- 三个输出桶：solvable / unsolvable / error
- 详细的错误日志和调试信息

### 5. 性能优化

**优势**：
- 一次性构建索引，避免运行时查询
- 动作批处理，减少冗余操作
- 智能去重，优化动作序列

**实现**：
- RetailWorld 预构建所有索引
- ExpertAgentSimulator 合并同类型操作
- 后处理阶段优化查询序列

---

## 使用指南

### 基本使用

```python
from data_synthesis.retail.main import TauBenchDataSynthesizer

# 初始化
synthesizer = TauBenchDataSynthesizer(
    db_path="/path/to/db.json",
    output_path="/path/to/output.json"
)

# 生成数据
synthesizer.generate(
    samples_per_user=10,        # 每位用户尝试生成10个样本
    target_solvable=100,        # 目标：100个可完成样本
    target_unsolvable=10,       # 目标：10个不可完成样本
    target_error_count=5,       # 目标：5个错误样本
    difficulty='medium',        # 难度等级
    debug=False                 # 是否启用调试模式
)
```

### 难度配置

```python
from data_synthesis.retail.difficulty_config import DifficultyConfig

# 使用预设难度
config = DifficultyConfig(level='hard')

# 自定义配置
config = DifficultyConfig(
    level='medium',
    num_tasks=3,                    # 覆盖默认值
    condition_prob=0.8,            # 覆盖默认值
    prob_auth_forgot=0.5           # 覆盖默认值
)
```

### 调试模式

```python
# 强制生成特定类型的流程
hidden_state, script, text = generator.generate_session(
    user_id="user_123",
    config=config,
    debug=True,
    debug_flow_type='state_dependent',      # 强制状态依赖流
    debug_condition_type='status_check',    # 强制状态检查
    debug_pattern_type='correction'          # 强制纠错模式
)
```

### 输出格式

生成的样本包含以下信息：

```json
{
  "id": "user_123_0",
  "user_scenario": {
    "instructions": {
      "task_instructions": "...",      // 交互协议说明
      "domain": "retail",
      "reason_for_call": "...",        // 任务描述
      "known_info": "...",              // 用户已知信息
      "unknown_info": "..."             // 用户未知信息
    }
  },
  "evaluation_criteria": {
    "actions": [...],                   // Golden Actions
    "communicate_info": [...]           // 需要通信的信息
  },
  "debug_info": {
    "target_user_id": "...",
    "generation_strategies": [...],
    "raw_script_trace": {...},          // 完整的生成逻辑树
    "hidden_state": {...}               // 隐藏状态
  }
}
```

---

## 扩展性设计

### 添加新的流程类型

1. 在 `ConditionFactory` 中添加新的 `create_xxx_flow` 方法
2. 在 `ExpertAgentSimulator._execute_step_logic` 中添加路由逻辑
3. 在 `ScenarioGenerator._describe_step` 中添加自然语言渲染

### 添加新的约束类型

1. 在 `ConditionFactory` 中添加 `inject_xxx_constraint` 方法
2. 在 `ExpertAgentSimulator._check_constraints` 中添加验证逻辑
3. 在 `ExpertAgentSimulator._probe_inventory` 中添加筛选逻辑

### 添加新的查询类型

1. 在 `ConditionFactory` 中添加 `create_xxx_query` 方法
2. 在 `ExpertAgentSimulator` 中添加 `_execute_xxx_query` 方法
3. 在 `ScenarioGenerator._describe_step` 中添加自然语言渲染

### 添加新的交互陷阱

1. 在 `ConditionFactory` 中添加 `inject_xxx` 方法
2. 在 `ScenarioGenerator._render_interaction_warnings` 中添加警告文本
3. 在 `ScenarioGenerator._inject_interaction_styles` 中添加触发逻辑

---

## 总结

本系统通过**基于真实状态的确定性生成**和**全知执行器的严格验证**，确保了生成数据的质量和正确性。通过**分层抽象的设计**和**模块化的架构**，系统具有良好的可扩展性，可以轻松添加新的任务类型、约束条件和交互模式。

系统的核心优势在于：
1. **绝对正确性**：Golden Actions 的正确性得到保证
2. **真实多样性**：模拟真实用户的复杂行为
3. **易于扩展**：清晰的架构设计便于添加新功能
4. **质量保证**：自动验证和错误处理机制

这使得系统能够生成高质量、多样化的任务型对话评估数据，为对话系统的评估和优化提供可靠的数据基础。

---

## 相关文件

- `retail_world.py`：环境模块
- `scenario_generator.py`：任务生成器
- `expert_agent_simulator.py`：全知执行器
- `difficulty_config.py`：难度配置
- `main.py`：主程序入口

---

*最后更新：2025年1月*

