# Tau2 Session Manager Client

本模块提供一个独立的有状态服务，用于将用户模拟过程解耦为两阶段，并支持局部 N-rollout：

- **Task A**: 栈操作（`inputs` 批量候选，兼容 `stack_ops_text` 单条输入）
- **Task B**: 自然语言生成（`inputs` 批量候选，兼容 `nlg_text` 单条输入）

服务实现位于 `src/tau2/session_manager/service.py`，可通过 `FastAPI` 暴露 REST API 给 RL 环境（如 `verl`）调用。

---

## 1. 核心能力

- **会话状态机管理**
  - `INIT` / `AGENT_PROCESSING` / `WAIT_TASK_A` / `WAIT_TASK_B` / `COMPLETED` / `ERROR`
- **两阶段动作解耦**
  - Task A 接口只负责栈操作解析执行与 A 奖励
  - Task B 接口只负责 NLG 打分、历史合并与轮次推进
- **局部 N-Rollout + Hard Pruning**
  - 每轮支持批量输入并行打分（Group Size = `num_rollouts`）
  - 仅保留 `scores` 最高的分支推进真实状态（Beam Width `K=1`）
- **动态奖励**
  - `R_final = mean(soundness, faithfulness, adherence) + R_format - alpha * think_length`
  - `R_format`：合法格式为 `0`，严重格式错误为 `-1`
  - **Stack（Task A）**：合法格式为「含 `think` / `redacted_reasoning` 块」**或** 能解析出 tool_call JSON（与 `parse_llm_output(..., "tool_call")` 一致，支持 `<tool_call>` 与无标签 JSON 回退）。
  - **NLG（Task B）**：只要解析出非空的用户回复文本即视为格式合法（think 可选）。
  - 落盘 `data.json`：`action_stack` / `action_nlg` 的 `rollout_evaluations[]` 含 `dimension_scores`；`snapshot` 中 `reward_a_history` / `reward_b_history` 每项含 `selected_dimension_scores`（与选中 rollout 对应）。
  - Evaluator 若返回顶层 `soundness`/`faithfulness`/`adherence` 而非嵌套 `dimension_scores`，也会参与聚合。
  - 支持外部传入 `think_lengths`，缺失时内部懒加载 tokenizer 兜底计算
- **Agent 执行与 tau-bench 原生一致**
  - 复用 `registry` + `agent` + `environment` 实现
  - 复用原始 agent prompt / tool-call / 环境工具执行链
  - 保持 DB 状态更新与工具副作用行为一致
- **Agent 后端可切换**
  - `AGENT_BACKEND=vllm`（默认）
  - `AGENT_BACKEND=openai`
- **即时评估**
  - 对接 distilled evaluator（vLLM OpenAI-compatible API）
  - `DEBUG_MODE=true` 时跳过 evaluator 请求并返回 mock reward
- **自动保存 simulation artifact**
  - 按实验主任务聚合保存到单个 JSON 文件（`simulations` 数组）
  - 默认路径：`data/simulations/<SESSION_MAIN_TASK_NAME>/<SESSION_SIMULATION_FILE_NAME>`
  - 在 `COMPLETED / ERROR / DELETE` 时追加写入
  - 支持多 worker 并发写（文件锁）
- **Run 与逐会话 JSON 轨迹（多 run 并行）**
  - **无默认 run**：进程启动后 `runs` 为空，必须先 **`POST /run/new`** 拿到 `run_id`（UUID），再在 **`POST /session/create`** 的 body 里传入 **`run_id`**（必填）。同一进程可同时保留多个 run，各自多个 session。
  - **`POST /run/new`**：新增一个 run，**不会**清空其它 run 的 session。返回 `run_id` / `run_name` / `exp_name`。可选 body：`exp_name`（更新 manager 后续使用的实验名）、`run_name`（目录名；若省略则在当前 `exp_name` 下取 **磁盘上已有 `run_<数字>` 目录** 与 **本进程内仍活跃的同名 run** 的最大序号 +1，避免尚未落盘时连续 `POST /run/new` 都拿到 `run_1`）。若显式 `run_name` 且目录已存在、或与本进程内同 `exp_name` 的活跃 run 重名则 **409**。
  - 推荐客户端使用 **`/run/{run_id}/session/{session_id}/...`** 访问会话，避免多 run 下相同 `session_id` 时旧路径歧义（**409**）。
  - 每个会话数据：`data/session_client/<exp_name>/<run_name>/<session_id>/data.json`（`exp_name` 由 `SESSION_EXP_NAME`、`POST /run/new`、或单次 `POST /session/create` 的 `exp_name` 等决定）
  - **停止并移除某个 run**：`POST /run/stop`，可选 `exp_name`、`run_id`；省略 `run_id` 时在该 `exp_name` 下选「最后一个」run（优先 `run_<n>` 序号最大，否则 `created_at` 最新），取消该 run 下后台任务并从内存删除。
- **复用 tau-bench 原生任务评估**
  - 会话 `COMPLETED` 后调用 `evaluate_simulation` 计算最终 task reward（含 DB 匹配、action/communicate 等）
  - 结果写入 `task_reward/task_reward_info`

---

## 2. 关键接口

### 2.1 Run 管理

- `GET /runs`
  - 列出当前进程内所有活跃 run：`run_id`, `run_name`, `exp_name`, `session_count`, `created_at`

- `GET /run/current`
  - 返回「当前」run 的 `run_id` / `run_name` / `exp_name`：优先 `last_run_id`（若仍在 `runs` 中），否则取 `created_at` 最新的 run
  - 若当前**没有任何**活跃 run：**503**（需先 `POST /run/new`）

- `POST /run/new`
  - 可选 body：`exp_name`、`run_name`（规则见上文「Run 与逐会话 JSON 轨迹」）
  - 返回新的 `run_id`（UUID）、`run_name`、`exp_name`；**不会**删除其它 run 中的 session

- `POST /run/stop`
  - 可选 body：`exp_name`（默认 manager 的 `SESSION_EXP_NAME`）、`run_id`
  - 省略 `run_id` 时：在指定 `exp_name` 下按「最后一个 run」规则选中并停止（见上文）
  - 取消该 run 下所有会话的后台任务，从内存移除该 run

### 2.2 会话管理

- `POST /session/create`
  - **必填**：`domain`, `task_id`, `trial`, **`run_id`**（须为已通过 `POST /run/new` 创建的 run）
  - 可选：`exp_name`（可覆盖该会话在 `data/session_client/` 下的实验目录段）、`session_id`（与**同一 run 内**已有活跃 session 冲突则 **409**）
  - 若未提供 `session_id`：在对应 `exp_name` / `run_name` 下扫描 `session_<数字>` 并结合内存，取最大序号 +1
  - 创建后会自动触发首轮 Agent，成功后进入 `WAIT_TASK_A`；初始化完成前其它接口可能 **503**

- **推荐路径（带 run）**
  - `GET /run/{run_id}/session/{session_id}/status`
  - `GET /run/{run_id}/session/{session_id}/prompt`
  - `POST /run/{run_id}/session/{session_id}/action/stack`
  - `POST /run/{run_id}/session/{session_id}/action/nlg`
  - `GET /run/{run_id}/session/{session_id}/history`
  - `GET /run/{run_id}/session/{session_id}/metrics`
  - `DELETE /run/{run_id}/session/{session_id}`

- **兼容路径（仅 session_id）**：`/session/{session_id}/...`
  - 当该 `session_id` 在**恰好一个**活跃 run 中出现时，自动解析；若出现在多个 run 中则 **409**，应改用带 `run_id` 的路径

### 2.3 Prompt 获取

- `GET .../prompt`：`WAIT_TASK_A` 为 Stage 1；`WAIT_TASK_B` 为 Stage 2

### 2.4 动作提交

- `POST .../action/stack` / `POST .../action/nlg`
  - 输入（推荐批量）：`num_rollouts`, `inputs`, `think_lengths`；向后兼容 `stack_ops_text` / `nlg_text`
  - 返回：`scores`, `selected_index`, `is_done`, `current_status`

### 2.5 观测与统计

- `GET .../history`、`GET .../metrics`（仅 `COMPLETED`）

- `GET /health`
  - 含 `active_runs`, `last_run_id`, `current_run`（`run_id` / `run_name` / `exp_name`，无 run 时为 `null`）, `default_exp_name`, `session_client_root` 等

---

## 3. Domain 输入规则

`/session/create` 的 `domain` 支持两种形式：

1. **直接 task set 名称**
   - 例如：`retail_train_new`
2. **alias 形式**
   - 例如：`Base-retail_train_new-train`
   - 解析后：
     - `task_set_name=retail_train_new`
     - `task_split_name=train`

---

## 4. 环境变量

### 4.1 通用

- `DEBUG_MODE`：`true/false`（默认 `false`）
- `SESSION_MAX_TURNS`：单 session 最大轮数（默认 `40`）
- `SESSION_HTTP_TIMEOUT`：HTTP 超时秒数（默认 `120`）
- `SESSION_IO_THREAD_POOL_SIZE`：`asyncio.to_thread` 使用的线程池上限（默认 `8`）。与 vLLM 同机或 Slurm `ulimit -u` 较小时，若出现 `RuntimeError: can't start new thread`，可适当调小或配合提高 `ulimit -u`
- `SESSION_EXP_NAME`：实验名，用于 `data/session_client/<SESSION_EXP_NAME>/...` 路径段（默认 `default`）；可被 `POST /run/new` 或单次 `POST /session/create` 的 `exp_name` 覆盖/补充
- `SESSION_CLIENT_DATA_ROOT`：可选，覆盖 session client 数据根目录（默认 `TAU2_DATA_DIR` 或项目下 `data` 下的 `session_client`）
- `SESSION_SAVE_ROOT`：artifact 根目录（默认 `data/simulations`）
- `SESSION_MAIN_TASK_NAME`：实验主任务名（默认 `session_manager`）
- `SESSION_SIMULATION_FILE_NAME`：聚合文件名（默认 `simulation.json`）
- `SESSION_STACK_OPS_STRICT`：是否对 `/action/stack` 解析错误直接报 400（默认 `false`，即降级为 `WAIT`）
- `SESSION_THINK_LENGTH_ALPHA`：`<think>` 长度惩罚系数（默认 `5e-4`）
- `SESSION_THINK_TOKENIZER_PATH`：think-length 兜底 tokenizer 路径（默认 Qwen2.5-7B-Instruct）

### 4.2 Agent 相关

- `AGENT_BACKEND`：`vllm` 或 `openai`（默认 `vllm`）
- `SESSION_AGENT_IMPLEMENTATION`：默认 `llm_agent`
- `SESSION_AGENT_LLM`：Agent 模型名（默认取 `AGENT_MODEL_ID`）
- `SESSION_AGENT_LLM_ARGS`：JSON 字符串（默认 `{"temperature": 0.2, "max_tokens": 4096}`）
- `AGENT_MODEL_ID`：兼容字段（默认回落到 `SESSION_AGENT_LLM`）

#### 当 `AGENT_BACKEND=vllm`

- `AGENT_VLLM_URL`：例如 `http://127.0.0.1:8006/v1`
  - 服务会设置 `VLLM_API_BASE_AGENT`，原生 agent 调用链直接走 tau-bench 的 `llm_utils.generate`

#### 当 `AGENT_BACKEND=openai`

- `AGENT_OPENAI_BASE_URL`：可选，兼容自定义 OpenAI endpoint
- `AGENT_OPENAI_API_KEY`：可选，未设置时走环境默认 key
  - 服务会设置 `OPENAI_API_BASE/OPENAI_API_KEY`，仍复用 tau-bench 原生 agent 执行链

### 4.3 Evaluator 相关

- `EVALUATOR_VLLM_URL`：例如 `http://127.0.0.1:8007/v1`
- `EVALUATOR_MODEL_ID`：可选，不传则从 `/models` 自动发现（`DEBUG_MODE=true` 时可省略）

---

## 5. 启动方式

启动脚本：`scripts/start_session_manager.sh`

```bash
AGENT_BACKEND=openai \
AGENT_MODEL_ID=gpt-4o-mini \
AGENT_OPENAI_API_KEY=<YOUR_KEY> \
EVALUATOR_VLLM_URL=http://127.0.0.1:8009/v1 \
./scripts/start_session_manager.sh
```

默认监听：

- `SESSION_MANAGER_HOST=127.0.0.1`
- `SESSION_MANAGER_PORT=8010`

---

## 6. 调试脚本（5个随机 train 任务全流程）

脚本：`scripts/debug_session_manager.py`

能力：

- 启动后先 **`POST /run/new`**，再对每次任务 **`POST /session/create`**（带 `run_id`），全程使用 **`/run/{run_id}/session/{session_id}/...`**
- 从 `data/tau2/domains/retail_train_new/split_tasks.json` 的 `train` 随机抽取任务
- 跑通 `create -> prompt(A) -> action/stack -> prompt(B) -> action/nlg -> ...`，轮询至结束
- 每个会话结束后 `DELETE /run/{run_id}/session/{session_id}`
- 输出：`data/simulations/session_manager/debug_runs/*.json`

示例：

```bash
python scripts/debug_session_manager.py \
  --service-base-url http://127.0.0.1:8010 \
  --domain-alias Base-retail_train_new-train \
  --user-vllm-api-base http://127.0.0.1:8007/v1 \
  --exp-name my_exp \
  --num-tasks 5
```

---

## 6.1 全任务并行跑批脚本（N worker × M trial）

脚本：`scripts/session_client/run_domain_all_tasks_parallel.py`

能力：

- 批处理开始前 **`POST /run/new` 一次**，本批所有 worker 共享同一 `run_id`（并行多 session 同属一个 run）
- 每个 task-trial：`session/create`（含 `run_id`）+ 带 run 前缀的 REST 调用
- 失败可重试（`--max-retries`，`-1` 为无限重试至成功）
- 报告 JSON 中记录 `run_id` / `run_name` / `exp_name`

示例：

```bash
python scripts/session_client/run_domain_all_tasks_parallel.py \
  --service-base-url http://127.0.0.1:8010 \
  --domain retail_train_new \
  --split train \
  --user-vllm-api-base http://127.0.0.1:8007/v1 \
  --exp-name my_exp \
  --num-trials 2 \
  --num-workers 24 \
  --max-retries 3
```

---

## 6.2 一键实验脚本（对齐 run_all_exp 风格）

脚本：`scripts/job_scripts/run_all_exp_session_client.sh`

能力：

- 启动 session manager
- 调用 `run_domain_all_tasks_parallel.py` 对 domain 全量任务测试
- supervisor 风格失败重试
- 输出 session manager 与跑批日志

示例：

```bash
DOMAIN_ALIAS=Base-retail_train_new-train \
NUM_TRIALS=2 \
NUM_WORKERS=24 \
USER_VLLM_API_BASE=http://127.0.0.1:8007/v1 \
bash scripts/job_scripts/run_all_exp_session_client.sh
```

---

## 7. 保存文件格式（artifact）

单个实验文件包含顶层 `simulations` 数组，每个元素是一个 session 的完整记录。  
文件结构示意：

- 顶层：`timestamp/main_task_name/simulation_file_name/info/simulations`
- `simulations[i]`：`session_id/domain/task_set_name/task_split_name/task_id/trial/.../messages`

---

## 8. 注意事项

- `AGENT_BACKEND=openai` 时，建议显式设置 `AGENT_MODEL_ID`
- `DEBUG_MODE=true` 只会 mock evaluator，**不会** mock agent 调用
- `metrics` 接口仅在 `COMPLETED` 状态可用
- 会话是内存态对象，训练时建议及时调用 `DELETE`，避免内存增长
- 必须先调用 `POST /run/new`，再调用 `POST /session/create`；自定义训练/RL 客户端请缓存 `run_id` 并使用带 run 前缀的 URL，避免多 run 并行时旧路径返回 **409**

