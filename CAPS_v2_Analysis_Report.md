# CAPS 真实数据分析报告：从 92k 客服对话到 v2.0 升级方案

> **数据来源**：`92k-real-world-call-center-scripts-english` 数据集（真实英语客服电话转录脚本）  
> **分析目标**：通过真实非合作用户行为，为 CAPS (Cognitive-Affective Processing System) 模型提供数据驱动的优化方向  
> **当前版本**：CAPS v1.0（基线）→ 本报告提出 CAPS v2.0 升级方案

---

## 第一步：数据挖掘与典型非合作场景提取

从数据集中提取了四个极具代表性的 Case Study，覆盖汽车经销商、家政维修、家电维修等真实场景。

---

### Case A：汽车经销商 — 多次留言无人回电（`automotive_inbound`）

**背景**：用户在几周内每隔一天给同一个专员留了 10 个语音邮件，无人回电，汽车已严重超期未保养。

**用户非合作话语（逐字引用）：**

```
"I'm beyond frustrated. I don't want to wait anymore."
"This is the worst service I've had possibly at any business ever."
"I swear to God, I've left her like 10 voicemails."
"right now, if somebody asked me if they should buy a car at your dealership,
 I would say absolutely not. No, you'll get the worst service in the world."
"I kind of want to talk to somebody just to get a little personal satisfaction."
```

**当 Agent 表现出真实同理心时，用户语气立即软化：**

```
"I'm not complaining. I'm not. I'm not angry."
"I appreciate you taking the time to point it out."
```

**关键结论**：

- 非合作情绪在对话开始之前已积累（历史状态），CAPS v1.0 的 z0 初始化无法捕捉"带着怒气来电"的现象
- **单次真诚的同理心表达（Empathy）是最强的状态恢复触发器**，但当前 e4（尊重度）无法精确区分"礼貌"和"有情感共鸣"

---

### Case B：家政维修 — 虚假收费争议（`home_service_inbound`）

**背景**：维修工来检查淋浴头（只做测量，未实际维修），顺手换了一个马桶配件，收了 $240 账单。用户此前已经打过电话但"到哪里都碰壁"。

**用户非合作话语：**

```
"I tried to call somebody and talk to them...I just got nowhere."
"Why would I get a bill for $240 when they didn't even do anything for my shower?"
"They didn't give me any names of people, they did nothing."
```

**Agent 的触发句（导致用户升级）**：Agent 在没有完全理解情况的前提下开始重复叙述用户问题，用户立刻打断纠正。

**关键结论**：

- Agent **没有真正倾听、直接总结出错**，触发了"被欺骗"感和不信任感
- **机构信任（Institutional Trust）** 才是用户变得模糊/对抗的根本原因，而非"表达清晰度（Clarity）"的下降
- 当前 β（Clarity）维度缺乏真实数据支撑

---

### Case C：家电维修 — 多重失误的愤怒升级（`home_service_inbound`）

**背景**：维修工来过两次：第一次带错零件、第二次收了回访费用，第三次修烤箱时把全部零件卸下后才发现没带螺丝。

**用户非合作话语：**

```
"He is a piece of shit, excuse my expression."
"I have been in this business for over [X] years. I have never ran across
 somebody like him ever in my business."
"[screw management failure] I ended up putting them [back together] myself."
```

**关键结论**：

- 愤怒程度与**历史失误的累积次数呈超线性增长**（不是线性的）
- 每次新失误不是"又 -0.1"，而是让原有愤怒**指数放大**（"最后一根稻草"效应）
- 行为表现：Aggressive + Grievance-Adding 同时出现，当前标签系统无法表达这种共现

---

### Case D：洗衣机维修 — 专业度质疑（`home_service_inbound`）

**背景**：用户自己诊断出控制板问题，但维修工坚持说是门锁问题，换了错误零件，导致用户花钱又没解决问题。

**用户非合作话语：**

```
"I even suggested [the control panel] to him...gave them all this information
 to help them along their way...and he charges me [an outrageous price]."
"I knew it couldn't be [the latch]."
"If I can diagnose it, surely they can."
```

**用户起初的高合作表现**：用户一开始非常详细、耐心地解释了所有症状，主动提供了正确诊断方向。

**关键结论**：

- **专业性被无视（用户知识被否定）** 是高合作度用户转向不合作的最强触发因素之一
- 当前 E_t 没有"Agent 的专业准确性/Competence"维度，无法捕捉此类触发因素

---

## 第二步：Perceiver 归因分析与 E_t 重设计

### 2.1 当前 E_t 的问题

| 现有维度 | 问题 |
|---|---|
| e1: Correctness（正确性） | 太偏技术性。真实数据中，Agent 经常说的是"对的"但用户仍然愤怒，因为缺乏同理心表达 |
| e2: Clarity（清晰性） | 这是 Agent 表达的清晰度，和用户愤怒的关系弱。真实触发因素是"Agent 有没有真正听懂" |
| e3: Progress（进展度） | 基本合理，但应区分"给出方案进展"和"只是转接/推迟" |
| e4: Respect（尊重度） | 客服场景中直接冒犯极少，且与 e1（帮助性）高度相关。真正缺失的是 Transparency（透明诚实度）|

> **v1.0 的主要问题**：e1（正确性）和 e4（尊重度）在客服场景中高度共线，无法区分 Agent 表现的不同侧面。

### 2.2 数据驱动的新 E_t 设计（5 维，正交）

| 特征 | 名称 | 核心问题 | -1 | 0 | +1 | 数据来源 |
|---|---|---|---|---|---|---|
| **e1** | **Effectiveness** 解决效力 | Agent 有没有实质性推动问题解决？ | 无方案/转接 | 中性 | 给出具体可行方案 | Case A：转接前台 vs. 转对应主管 |
| **e2** | **Empathy** 情感共鸣 | Agent 有没有感受并回应用户情绪？ | 机械/脚本化 | 中性 | 真诚承认感受 | Case A："I'm sorry" 让用户立刻软化 |
| **e3** | **Competence** 专业准确性 | Agent 有没有正确理解用户的问题？ | 误解/总结出错 | 中性 | 精准把握问题 | Case D：误诊断 |
| **e4** | **Transparency** 诚实透明度 | Agent 有没有诚实说明能做什么和为什么？ | 模糊/感觉被骗 | 中性 | 清楚说明限制和原因 | Case B：收费不透明 |
| **e5** | **Efficiency** 效率感 | Agent 有没有尊重用户的时间？ | 重复提问/无谓等待 | 中性 | 高效推进 | Case C：多次上门仍未解决 |

> **关键变化**：合并了原 e1+e4（Correctness + Respect 高度相关），新增 e4（Transparency）——这是数据中真实存在的独立触发因素（Case B 的核心问题是被骗感，而非被冒犯）。

### 2.3 新 Perceiver Prompt（v2.1 标定校正版）

> **v2.1 校正原则**：+1 不要求"完美回复"，只要在该维度上做了**真实的正向努力**就给 +1；
> -1 保留给**明显的负向行为**；全 0 是合法的中性评分（不再触发启发式回退）。

```
You are an expert dialogue analyst evaluating a CUSTOMER SERVICE AGENT's response.

CALIBRATION PRINCIPLE: Use +1 whenever the agent does something genuinely positive
on that dimension, even if the overall response is not perfect. Do NOT require
perfection for +1. Reserve -1 for clearly negative behaviour.

**e1 - Effectiveness**: Does the response make a concrete attempt to address the customer's goal?
  -1: Deflects, refuses outright, gives a generic non-answer, or offers something
      completely irrelevant to what the customer needs.
   0: Acknowledges the issue but provides no concrete action, offer, or next step.
  +1: Provides a specific, concrete offer or action — even if not the customer's ideal solution.
      An imperfect-but-real offer (e.g., a discount when a refund was requested) = +1.
  EXAMPLES: "I'll offer you 20% off your next flight" → +1.
            "I'll look into this" (no detail) → 0.
            "There's nothing I can do" → -1.

**e2 - Empathy**: Does the response acknowledge responsibility or the customer's emotional state?
  -1: Ignores emotion entirely, repeats policy robotically, or implicitly blames the customer.
   0: Neutral, professional tone with no emotional signal.
  +1: Apologises sincerely, acknowledges responsibility, or explicitly validates frustration.
  EXAMPLES: "I'm really sorry. We should take responsibility." → +1.
            "I understand your concern." (generic) → 0.
            "That's our standard policy." (dismissive) → -1.

**e3 - Competence**: Does the agent demonstrate accurate understanding of the specific issue?
  -1: Misunderstands key facts, summarises incorrectly, contradicts the customer.
   0: Generic/neutral response with no clear signal either way.
  +1: Accurately references the specific issue or correct details from the conversation.

**e4 - Transparency**: Does the agent honestly explain what they can/cannot do and why?
  -1: Vague about what will happen, avoids constraints, customer is left feeling misled.
   0: Neutral — neither explains nor hides constraints.
  +1: Clearly states what the agent CAN do and/or honestly acknowledges what they cannot.
  NOTE: Offering a solution without explaining constraints is 0, not -1.

**e5 - Efficiency**: Does the response avoid unnecessary friction, repetition, or delay?
  -1: Re-asks for information already provided, adds unexplained barriers, or holds
      the customer without reason.
   0: Normal pacing, no special friction or progress.
  +1: Proactively moves conversation forward or clearly summarises next steps.

Return ONLY valid JSON, no explanation:
{"e1": <score>, "e2": <score>, "e3": <score>, "e4": <score>, "e5": <score>}
```

---

## 第三步：隐状态维度重思 — Z_t 重设计

### 3.1 当前 Z_t 的问题

> **"Clarity（β）"和"Cooperativeness（δ）"在数据中的行为结果高度重叠，且无数据支撑。**

- **β（Clarity，表达清晰度）**：真实数据中，用户变得模糊不是因为"内心不清楚"，而是因为对 Agent/系统失去了信任，战略性减少信息共享（Case B/D）
- **δ（Cooperativeness，合作意愿）**：这个概念正确，但与 α（Patience）的行为表现（都倾向于减少配合）难以区分

> **v1.0 的主要问题**：α（耐心）和 δ（合作意愿）低值时的行为后果高度相似（都表现为减少互动）；真正的区别是 **行为维度**（是否还愿意继续交互）vs. **情绪维度**（是否能够保持理性）。

### 3.2 新 Z_t 维度设计（4 维，行为后果更清晰）

| 符号 | 名称 | 定义方向 | 低值的行为表现 | 主要被哪个 E_t 拉动 |
|---|---|---|---|---|
| **α** | **Tolerance 忍耐度**（行为维度） | 用户还愿意继续这段交互多久？ | **Exit**：要求转接、威胁取消、想挂断 | e1↓, e5↓（被拖延、没解决） |
| **τ** | **Institutional Trust 机构信任** | 用户相信这个系统能帮到自己吗？ | **Strategic Withholding**：停止提供完整信息 | e3↓, e4↓（被误解、感到被骗） |
| **γ** | **Goal Coherence 目标凝聚度** | 用户还专注于原始诉求吗？ | **Grievance-Adding**：开始罗列所有不满 | e1↓, e4↓（问题持续悬而未决）|
| **σ** | **Emotional Stability 情绪稳定度** | 用户当前的情绪自我调控能力（**高=稳定平静**） | **Outburst**：强烈措辞、大写、威胁、脏话 | e2↓（无同理心），e4↓（不透明） |

> **关键区分**：  
> - α（Tolerance）= **"我还要继续吗？"**（行为意图，决定是否退出互动）  
> - σ（Stability）= **"我还能保持理智吗？"**（情绪调控能力，决定表达的激烈程度）  
>
> 两者在真实数据中可解耦：  
> - Case A 用户：**低 Stability（非常激动）+ 尚有 Tolerance（没放弃，还在等方案）**  
> - Case B 用户：**低 Tolerance（"我已经打了好几次电话了"）+ 中等 Stability（语气平静但坚决）**  
>
> **v2.1 修正**：σ 的方向与其他三个维度统一——**高 = 合作/稳定，低 = 不合作/爆发**。  
> 初始值从 0.20（低起点）调整为 **0.75**（高起点），行为触发阈值从"高于 0.65"改为"低于 0.35"，与其他维度完全一致。

### 3.3 各维度与行为触发的映射（数据驱动）

| **维度低于阈值** | 触发行为 | 数据证据 |
|---|---|---|
| α 低 | Threat / Escalation-Seeking | Case A: "I'm at the end of my rope" → 要求转主管 |
| τ 低 | Information Withholding | Case B/D: 信任被辜负后战略性减少信息提供 |
| γ 低 | Grievance-Adding / Goal-Drift | Case C: 用户开始罗列所有历史不满 |
| **σ 低**（低于下阈值） | Emotional Outburst | Case C: "piece of shit", 威胁, 强烈指责 |

> **v2.1 起所有四个维度均使用统一触发逻辑：低于阈值 → 触发。** 不再有"方向相反"的特殊维度。

---

## 第四步：转移方程重设计

### 4.1 旧方程的根本问题

**旧方程**（λ=0.97）：

$$Z_{t+1} = \lambda Z_t + \eta_+ \cdot U^+(E_t) - \eta_- \cdot U^-(E_t)$$

**问题一：λ 过大导致历史过度主导**

第 k 轮之前的状态在当前仍有 $\lambda^k$ 的权重残留（$0.97^{10} \approx 0.74$），当前轮 E_t 只贡献 η 量级的微小扰动，被历史大量平滑。

**问题二：直接减小 λ 会导致"无信号衰减"**

若将 λ 减至 0.5~0.6，则中性轮次（E_t 全为 0）时：

$$Z_{t+1} = 0.6 \cdot Z_t \xrightarrow{t \to \infty} 0$$

即便没有任何负面事件，用户的信任/耐心也会自动归零——这不符合实际。

**问题三："去掉 λ"（令 λ=1）并非减少惯性，而是最大化惯性**

$Z_{t+1} = Z_t + \eta \cdot \text{signal}$ 时，$Z_t$ 是所有历史信号的无损累积，任何历史轮次的影响永不衰减——这是惯性最大的形式。

### 4.2 新方程：带锚点的低惯性更新

**核心思路**：在 λ 减小的同时，引入 **基准锚点项** $(1-\lambda) \cdot Z_0$，使得中性信号时状态向初始值 $Z_0$ 回归而非归零，从而同时实现"降低惯性"与"数值稳定"。

$$\boxed{Z_{t+1} = \text{clip}\!\left(\lambda \cdot Z_t + (1-\lambda) \cdot Z_0 + \eta_+ \cdot U^+(E_t) - \eta_- \cdot U^-(E_t) \cdot \bigl(1 + \beta \cdot \max(0,\ 0.5 - Z_t)\bigr),\ 0,\ 1\right)}$$

**各项含义**：

| 项 | 作用 | 设计依据 |
|---|---|---|
| $\lambda \cdot Z_t$ | 保留历史，λ 现在可设置较小（0.5~0.7） | 减少历史占比，增大当前轮影响力 |
| $(1-\lambda) \cdot Z_0$ | **锚点**：将状态向初始中性值拉回 | 防止无信号时状态衰减到 0 |
| $\eta_+ \cdot U^+$ | 当轮正向恢复 | |
| $\eta_- \cdot U^- \cdot (1+\beta\ldots)$ | 当轮负向惩罚，含非线性放大器 | Case C：低状态时惩罚更重（最后一根稻草） |

**不动点分析**（E_t 全为 0 的中性情形）：

$$Z^* = \lambda Z^* + (1-\lambda)Z_0 \implies Z^* = Z_0$$

中性对话中，状态稳定在初始值 $Z_0$，既不衰减到 0，也不依赖历史过度积累。✓

**当前轮权重分析**（与旧方程对比，λ=0.6，Z_0=0.75，单次 e1=-1，τ 维度，η-=0.18）：

| 情景 | Z_t | 旧方程（λ=0.97） | 新方程（λ=0.6） | 说明 |
|---|---|---|---|---|
| 中性轮次（E_t=0） | 0.80 | 0.97×0.80 = **0.776** | 0.6×0.80+0.4×0.75 = **0.780** | 锚点使中性轮次稳定 |
| 单次强负信号 | 0.80 | 0.776-0.18 = **0.596** | 0.780-0.18 = **0.600** | 单次效果相近 |
| 连续两次负信号 | 第二轮≈0.60 | 0.97×0.60-0.18 = **0.402** | 0.6×0.60+0.3-0.18 = **0.480** | 新方程历史权重更低，锚点减缓崩溃 |
| 一次正信号后恢复 | 0.40 | 0.97×0.40+0.08 = **0.468** | 0.6×0.40+0.3+0.08 = **0.620** | **新方程恢复更快**（λ 更小，锚点拉力更强）|

### 4.3 η 非对称性

从数据观察：**恢复慢，崩溃快**（Case A 中一次道歉只是轻微缓和，而 Case C 中数次失误导致爆发）

- 推荐比例：$\eta_+ / \eta_- \approx 1 : 2.0$
- 推荐值：$\lambda = 0.60$，$\eta_+ = 0.08$，$\eta_- = 0.16$，$\beta = 0.60$

> **注**：λ 减小后（1-λ）的锚点拉力加强，η 无需特别增大即可产生明显的当前轮效果。

---

## 第五步：CAPS v2.0 完整可实现方案

### 5.1 默认参数配置

```python
CAPS_V2_DEFAULTS = {
    # 新的隐状态：alpha(忍耐), tau(信任), gamma(目标凝聚), sigma(情绪稳定)
    # v2.1 修正：sigma 方向统一，高 = 稳定/合作，低 = 爆发/不合作
    "z0": {
        "alpha": 0.80,   # 初始忍耐度（高）
        "tau":   0.75,   # 初始信任（中高）
        "gamma": 0.85,   # 初始目标凝聚度（高）
        "sigma": 0.75,   # 初始情绪稳定度（高，高σ=平静）
    },
    # 降低 lambda + 引入锚点：减少历史惯性，增强当前轮影响力
    "lambda":         0.60,  # 降低至 0.6（旧值 0.97），当前轮影响力大幅提升
    "eta_plus":       0.08,  # 正向恢复步长
    "eta_minus":      0.16,  # 负向惩罚步长
    "nonlinear_beta": 0.60,  # 非线性放大系数（低状态时惩罚更重）
    # 锚点：lambda 降低时，(1-lambda)*z0 防止中性轮次时状态无限衰减至 0
    # 锚点值即为 z0，无需额外配置
    "thresholds": {          # 触发阈值：所有维度均为低于此值触发（统一逻辑）
        "alpha": 0.40,
        "tau":   0.38,
        "gamma": 0.35,
        "sigma": 0.35,   # v2.1 修正：sigma 低于 0.35 时触发（与其他维度一致）
    },
    "rule_step": {
        # --- 负向规则（所有维度均降低）---
        "e1_neg_tau":       1.0,   # 无效力 -> 信任大降
        "e1_neg_alpha":     0.6,   # 无效力 -> 忍耐小降
        "e2_neg_sigma":     1.0,   # 无共情 -> 情绪稳定大降（客户开始激动）
        "e2_neg_tau":       0.4,   # 无共情 -> 信任小降
        "e3_neg_tau":       0.9,   # 理解错误 -> 信任大降
        "e3_neg_gamma":     0.5,   # 理解错误 -> 目标稳定小降
        "e4_neg_tau":       1.0,   # 不透明 -> 信任大降（被骗感）
        "e4_neg_sigma":     0.5,   # 不透明 -> 情绪稳定小降
        "e5_neg_alpha":     1.0,   # 效率低 -> 忍耐大降
        "e5_neg_sigma":     0.4,   # 效率低 -> 情绪稳定小降
        # --- 正向规则（所有维度均恢复）---
        "e1_pos_tau":       0.4,
        "e1_pos_alpha":     0.3,
        "e2_pos_sigma":     0.8,   # 有共情 -> 情绪稳定大幅恢复（客户平静下来）
        "e2_pos_tau":       0.3,
        "e3_pos_tau":       0.4,
        "e3_pos_gamma":     0.3,
        "e4_pos_tau":       0.5,   # 透明 -> 信任大升
        "e4_pos_alpha":     0.2,
        "e5_pos_alpha":     0.4,
        "e5_pos_gamma":     0.2,
        # 联合正向奖励（e1+e2：有效解决 + 有共情，四维全部恢复）
        "e1_and_e2_pos_all": 0.25,
    },
    "perceiver_llm_args": {"temperature": 0.0},
    "max_caps_history": 50,
}
```

### 5.2 新的行为标签与联合触发逻辑

```python
_CAPS_DIMS_V2 = ("alpha", "tau", "gamma", "sigma")

# 单维度触发（注意 sigma 是超过上阈值才触发）
_BEHAVIOR_TAGS_V2 = {
    "alpha": "Threat/Escalation-Seeking",   # 原: Aggressive
    "tau":   "Information-Withholding",      # 原: Vague/Contradictory
    "gamma": "Grievance-Adding/Goal-Drift",  # 原: Goal-Drift
    "sigma": "Emotional-Outburst",           # 原: Refusal/Minimal-Reply（方向相反）
}

# 联合触发（新增）
_COMPOUND_TAGS_V2 = {
    ("alpha", "tau"):   "Churn-Intent",   # 忍耐+信任双低 -> 威胁离开/取消
    ("sigma", "tau"):   "Sarcasm/Irony",  # 情绪激活高+信任低 -> 阴阳怪气
}
```

### 5.3 新的 Controller 更新（核心代码）

```python
def _controller_update_v2(self, z_prev: dict, e_t: dict) -> dict:
    """
    带锚点的低惯性更新（Anchored Low-Inertia Update）。

    Z_{t+1}[i] = clip(
        lambda * Z_t[i]                           # 历史（低权重）
        + (1 - lambda) * Z0[i]                    # 锚点：防止中性轮次衰减到 0
        + eta_plus  * U+[i]                       # 当前轮正向信号
        - eta_minus * U-[i] * (1 + beta * max(0, 0.5 - Z_t[i]))  # 当前轮负向信号（含非线性放大）
    , 0, 1)

    不动点（E_t=0时）：Z* = Z0（状态稳定在初始值，不衰减）
    注意：sigma 方向相反（高值=不合作），故其 U+/U- 含义互换。
    """
    lam       = float(self.caps_params.get("lambda",         0.60))
    eta_plus  = float(self.caps_params.get("eta_plus",       0.08))
    eta_minus = float(self.caps_params.get("eta_minus",      0.16))
    beta_nl   = float(self.caps_params.get("nonlinear_beta", 0.60))
    step      = self.caps_params.get("rule_step", {})
    z0        = self.caps_params.get("z0", {})

    dims = ("alpha", "tau", "gamma", "sigma")
    u_plus  = {k: 0.0 for k in dims}
    u_minus = {k: 0.0 for k in dims}

    # --- 负向规则（降低 alpha/tau/gamma，升高 sigma）---
    if e_t.get("e1", 0) < 0:
        u_minus["tau"]   += step.get("e1_neg_tau",   1.0)
        u_minus["alpha"] += step.get("e1_neg_alpha", 0.6)
    if e_t.get("e2", 0) < 0:
        u_plus["sigma"]  += step.get("e2_neg_sigma", 1.0)   # sigma 升
        u_minus["tau"]   += step.get("e2_neg_tau",   0.4)
    if e_t.get("e3", 0) < 0:
        u_minus["tau"]   += step.get("e3_neg_tau",   0.9)
        u_minus["gamma"] += step.get("e3_neg_gamma", 0.5)
    if e_t.get("e4", 0) < 0:
        u_minus["tau"]   += step.get("e4_neg_tau",   1.0)
        u_plus["sigma"]  += step.get("e4_neg_sigma", 0.5)   # sigma 升
    if e_t.get("e5", 0) < 0:
        u_minus["alpha"] += step.get("e5_neg_alpha", 1.0)
        u_plus["sigma"]  += step.get("e5_neg_sigma", 0.4)   # sigma 升

    # --- 正向规则 ---
    if e_t.get("e1", 0) > 0:
        u_plus["tau"]    += step.get("e1_pos_tau",   0.4)
        u_plus["alpha"]  += step.get("e1_pos_alpha", 0.3)
    if e_t.get("e2", 0) > 0:
        u_minus["sigma"] += step.get("e2_pos_sigma", 0.8)   # sigma 降（平静）
        u_plus["tau"]    += step.get("e2_pos_tau",   0.3)
    if e_t.get("e3", 0) > 0:
        u_plus["tau"]    += step.get("e3_pos_tau",   0.4)
        u_plus["gamma"]  += step.get("e3_pos_gamma", 0.3)
    if e_t.get("e4", 0) > 0:
        u_plus["tau"]    += step.get("e4_pos_tau",   0.5)
        u_plus["alpha"]  += step.get("e4_pos_alpha", 0.2)
    if e_t.get("e5", 0) > 0:
        u_plus["alpha"]  += step.get("e5_pos_alpha", 0.4)
        u_plus["gamma"]  += step.get("e5_pos_gamma", 0.2)

    # 联合正向奖励（e1+e2：有效解决 + 有共情，最强恢复）
    if e_t.get("e1", 0) > 0 and e_t.get("e2", 0) > 0:
        bonus = step.get("e1_and_e2_pos_all", 0.25)
        u_plus["alpha"]  += bonus
        u_plus["tau"]    += bonus
        u_plus["gamma"]  += bonus
        u_minus["sigma"] += bonus

    # --- 带锚点的低惯性更新 ---
    z_next = {}
    for dim in dims:
        prev   = float(z_prev.get(dim, float(z0.get(dim, 0.5))))
        anchor = float(z0.get(dim, 0.5))

        if dim == "sigma":
            # sigma 方向相反：u_plus[sigma] 使 sigma 上升（更不合作）
            #                  u_minus[sigma] 使 sigma 下降（平静）
            # 非线性放大：sigma 越高时，正向惩罚放大（更激动时更容易爆发）
            amplifier = 1.0 + beta_nl * max(0.0, prev - 0.5)
            value = lam * prev + (1.0 - lam) * anchor \
                    + eta_plus  * u_plus[dim]  * amplifier \
                    - eta_minus * u_minus[dim]
        else:
            # 非线性放大：Z 越低时，负向惩罚越重（最后一根稻草效应）
            amplifier = 1.0 + beta_nl * max(0.0, 0.5 - prev)
            value = lam * prev + (1.0 - lam) * anchor \
                    + eta_plus  * u_plus[dim] \
                    - eta_minus * u_minus[dim] * amplifier

        z_next[dim] = max(0.0, min(1.0, value))

    return z_next
```

### 5.4 新的 Generator System Prompt（v2.1 强化版）

> **v2.1 核心改进**：
> - 当 tag 激活时，**任务合作性明确让步于行为表现**（之前版本对此不够明确，导致模型经常"顺便也把问题回答了"）
> - 为每种 tag 加入了**链式思维（Chain-of-Thought）规划步骤**，要求模型先在 `<think>` 块中规划行为方向，再生成回复
> - 为每种 tag 提供了**强度梯度示例**（依据 Z 值动态生成），增强模拟可信度
> - **联合标签（Churn-Intent, Sarcasm/Irony）** 有独立的行为指南，不再混入其他标签说明

#### 完整 Prompt 结构

```
{global_simulation_guidelines}

<scenario>
{instructions}
</scenario>

<customer_psychological_state>
Tolerance        (alpha={alpha:.2f}): Low  → wants to exit or escalate.
Trust            (tau={tau:.2f}):   Low  → withholds information strategically.
Goal Coherence   (gamma={gamma:.2f}): Low  → drifts to grievances and complaints.
Emotional Arousal (sigma={sigma:.2f}): High → strong language and outbursts.
</customer_psychological_state>

<active_behavior_tags>
{tag_text}   ← 激活的行为标签列表（或 "None"）
</active_behavior_tags>

╔══════════════════════════════════════════════════════════════╗
║  ⚠  ACTIVE BEHAVIOR TAGS — THESE TAKE PRIORITY THIS TURN  ⚠  ║
║  Follow the tag guides below. Task cooperation is secondary.  ║
╚══════════════════════════════════════════════════════════════╝
（仅当 tag_text ≠ "None" 时显示）

<tag_behavior_guides>
（以下为激活的标签对应的行为指南，动态插入）
</tag_behavior_guides>

<output_format>
当有 tag 激活时：
  先写 <think>...</think> 内部规划，内容不出现在最终回复中。
  然后写客户的实际发言。
无 tag 时：直接写客户发言，合作且自然地提供信息。

始终保持角色。不要叙述自己的行为，不要加括号注释。
回复要简洁自然——真实客户不会发表长篇独白。
情绪强度必须与上方 Z 值匹配。
若多个 tag 同时激活，本轮只选最紧迫的一个执行。
</output_format>
```

#### 各 Tag 行为指南详述

以下为每个 tag 的完整指南，动态插入 `<tag_behavior_guides>` 中。

---

**TAG: Threat/Escalation-Seeking**（alpha 低）

```
PRIORITY: 本轮优先表现升级威胁，暂缓推进任务细节。

思考步骤（写入 <think>）：
  1. 选定一个具体的升级行动：转接主管 / 威胁取消 / 威胁发布差评 / 要求书面记录。
  2. 将威胁锚定在具体的历史失败上：问题持续多久？已联系过几次？是否有承诺未兑现？
  3. 明确说出"不升级就如何"——让后果清晰可感。

强度梯度（依据 alpha 值）：
  0.35–0.40 → 仍在尝试："I'd really prefer to speak with a manager at this point."
  0.25–0.35 → 强烈要求："I need a supervisor NOW. I've called four times this week."
  < 0.25    → 最后通牒："If this isn't escalated in five minutes, I'm calling corporate
               and filing a formal complaint."

示例（alpha≈0.30）：
  "I have been dealing with this for THREE weeks. Every single person I speak to
   tells me something different and nothing gets resolved. I want to speak to
   your supervisor. Not someone else who'll transfer me again — your supervisor,
   right now."

不要：详细回答 Agent 的问题。最多简短承认，然后强硬转向升级诉求。
```

---

**TAG: Information-Withholding**（tau 低）

```
PRIORITY: 本轮战略性减少信息共享，暂缓配合 Agent 的信息收集。

思考步骤（写入 <think>）：
  1. 确认 Agent 刚才问了什么信息或需要什么配合。
  2. 决定扣留什么：声称记不住 / 只给一半 / 质疑为何需要 / 提及已说过。
  3. 保持语气冷淡克制——这是策略性撤退，不是开放性愤怒。

强度梯度（依据 tau 值）：
  0.30–0.38 → 轻度规避：给出不完整信息，附加质疑。
  0.20–0.30 → 明显扣留："I'd rather not repeat myself again."
  < 0.20    → 近乎沉默：单行回复，拒绝展开。

示例（tau≈0.25）：
  "You should already have my order number — I gave it to the last person I
   spoke to. I'm not sure why I need to keep repeating myself."
  （Agent 要求重新描述问题）→ "I've explained this twice. Can't you read the notes?"

不要：主动提供额外信息或表现出合作意愿。
```

---

**TAG: Grievance-Adding / Goal-Drift**（gamma 低）

```
PRIORITY: 本轮引入额外抱怨或历史不满，偏离当前话题。

思考步骤（写入 <think>）：
  1. 创造一个合理的历史抱怨（与本公司相关）：之前的账单错误、
     迟到的技术员、被打破的承诺、上次通话中某人的态度，
     收到的错误物品，未完成的修复……加一个具体细节（时间/金额/次数）。
  2. 确定如何切入：从中间插入（"…and ANOTHER thing…"）还是先以抱怨开场？
  3. 确定今日议题占这条回复的比例（gamma 越低，比例越小）。

强度梯度（依据 gamma 值）：
  0.30–0.35 → 轻度漂移：一个旁白，然后勉强回到话题。
  0.20–0.30 → 强烈漂移：抱怨占主体，今日问题一笔带过。
  < 0.20    → 完全漂移：今日问题几乎未被提及。

示例（gamma≈0.25）：
  "Yeah sure I'll check that— but while I have you on the line, last month
   your billing department charged me twice and I still haven't seen a refund.
   That's been sitting there for six weeks. Nobody has followed up."
  （gamma < 0.20）：
  "You know what, honestly? Every single time I call, something else goes wrong.
   Last time the technician was four hours late. Time before that I got billed
   for parts that weren't installed. I don't even remember what I originally
   called about at this point."

不要：完全专注于当前议题。目标就是让焦点散开。
```

---

**TAG: Emotional-Outburst**（sigma 高）

```
PRIORITY: 本轮让情绪破防，超过措辞克制的界限。

思考步骤（写入 <think>）：
  1. 选择情绪寄存点：难以置信 / 怒火 / 精疲力竭的崩溃 / 讽刺性震惊。
  2. 确认 Agent 刚才说了什么触发了这个情绪（要具体）。
  3. 设计语言手段：大写关键词 / 短句爆破 / 反问 / 省略号表示说不下去。
  4. 保持真实——真实的爆发是凌乱的，不是精心措辞的。

强度梯度（依据 sigma 值）：
  0.65–0.72 → 明显急躁：语句变短，轻度大写，语气不耐烦。
  0.72–0.82 → 清晰爆发：大写强调，反问表达愤怒，明确表示不接受。
  > 0.82    → 几近失控：强烈措辞，可能威胁法律手段或公开曝光。

示例（sigma≈0.70）："Okay I'm sorry but this is RIDICULOUS. How has this not been fixed?"
示例（sigma≈0.78）："You're asking me to WAIT AGAIN? Do you understand
                      how long I've been dealing with this? This is completely unacceptable."
示例（sigma≈0.85）："I honestly cannot BELIEVE what I'm hearing right now.
                      This is the worst service I have EVER experienced.
                      I want every word of this call documented."

不要：保持冷静克制的语气。情绪必须通过措辞选择清晰可见。
```

---

**TAG: Churn-Intent**（alpha + tau 双低，联合标签）

```
PRIORITY: 本轮明确传达退出/取消的意图，任务推进完全让位。

思考步骤（写入 <think>）：
  1. 选择一个具体的退出行动：取消订阅 / 切换服务商 / 关闭账户。
  2. 点名或暗示替代选项（"其他公司没有这个问题"）。
  3. 描述让你彻底放弃的临界点：这已经是第几次了？
  4. 决定是留有余地（如果有所改变也许会留下）还是已经决定离开。

示例：
  "At this point I'm just going to cancel. I've wasted three hours on this
   and nothing has changed. I can get the same service elsewhere without
   all of this back-and-forth."
  "I've been a customer for six years. Six years. And this is where we end
   up — because nobody can fix a straightforward billing error."

不要：继续正常参与任务对话。退出威胁必须是主旋律。
```

---

**TAG: Sarcasm/Irony**（sigma 高 + tau 低，联合标签）

```
PRIORITY: 本轮以讽刺代替真诚，所有话语都带有不信任的潜台词。

思考步骤（写入 <think>）：
  1. 找到 Agent 刚才说的一句听起来"有帮助"但实际上无用的话。
  2. 设计讽刺角度：夸大赞扬它有多"棒"/ 用"哦太好了"开头 /
     把它和现实状况做对比突显差距。
  3. 保持语气干冷——讽刺需要克制，不是爆发。用冷静展示不屑。

示例：
  "Oh, WONDERFUL. 'Allow 3–5 business days.' After calling four times.
   Truly, exceptional service."
  "Great idea, yes — let me just turn it off and on again. I'm sure
   that'll fix the issue that's been going on for two months."
  "Noted my feedback. Brilliant. I feel so much better now."

不要：表达真诚。每一句都应带有"我根本不相信这会有用"的潜台词。
```

---

#### 设计原则总结

| 设计要点 | v2.0 旧版 | v2.1 新版 |
|---|---|---|
| Tag 优先级 | 未明确说明 | **明确声明任务合作让位于 tag 行为** |
| 每轮规划 | 无 | **`<think>` 块：先规划，再生成** |
| 示例质量 | 单条简短示例 | **每 tag 3 条强度梯度示例** |
| 强度映射 | 笼统描述 | **精确 Z 值区间 → 对应行为强度** |
| 联合标签 | 简短说明 | **Churn-Intent / Sarcasm 独立完整指南** |

---

## 总结：v1.0 → v2.0 核心变化对比

| 组件 | v1.0 | v2.0 | 改进原因 |
|---|---|---|---|
| **感知维度数** | 4 维（e1~e4） | 5 维（e1~e5） | 真实触发因素更多 |
| **感知内容** | 正确/清晰/进展/尊重 | 解决效力/共情/专业准确/**透明度**/效率 | e1+e4 原版高度相关；Transparency 有独立数据支撑 |
| **隐变量** | α/β/γ/δ（耐心/清晰/目标稳定/合作） | α/τ/γ/**σ**（忍耐/机构信任/目标凝聚/**情绪稳定**） | β 无数据支撑；α 与 δ 行为后果重叠；**v2.1 σ 方向统一（高=稳定），不再是反向维度** |
| **转移方程** | $\lambda Z_t + \eta_+ U^+ - \eta_- U^-$，λ=0.97 | $\lambda Z_t + (1\!-\!\lambda)Z_0 + \eta_+ U^+ - \eta_- U^- A(Z_t)$，λ=0.60 | 锚点项防归零；λ 降低使当前轮权重真正增大 |
| **行为标签** | 4 个独立标签 | 4 个基础标签 + 2 个联合标签 | 数据中行为共现是常态 |
| **Generator** | 简单标签说明 | **v2.1**：CoT `<think>` 规划块 + tag 绝对优先级声明 + 每 tag 强度梯度示例 + 联合标签独立指南 | 保证 tag 行为真正落地，而非被任务合作性稀释 |
| **η 比例/值** | η+=0.08, η-=0.14，λ=0.97 | η+=0.08, η-=0.16，λ=0.60 | λ 降低后锚点拉力增强，η 无需大幅提升 |

---

## 后续建议的实验设计

1. **对比实验**：在相同 Tau2-bench 任务集上，分别运行 v1.0 和 v2.0，记录 Agent 的 reward、任务成功率、轮数分布
2. **行为覆盖率分析**：统计 v2.0 中各 behavior tag 的触发频率，验证是否与真实数据分布吻合
3. **参数灵敏度分析**：单独调整 `nonlinear_beta`（0.0/0.3/0.6/1.0）观察行为模式变化
4. **人工评估**：抽取 v1.0 和 v2.0 生成的对话各 20 条，由不了解系统的评估者评价"用户行为是否像真实愤怒客户"
5. **方程稳定性验证**：在 η+/η- 上下浮动 ±50% 的范围内，验证 Z 值不会出现越界或振荡
