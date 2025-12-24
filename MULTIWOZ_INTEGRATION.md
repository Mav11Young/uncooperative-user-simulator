# MultiWOZ 接入 Tau2-bench


## 原始Multiwoz数据集转化

- **目标**：把 MultiWOZ 的“目标/数据库查询/预订”抽象成 τ²-bench 的一个新 domain
- **转换过程**：
  - 将 `data.json` 中每条对话的 `goal.message` 转为 τ²-bench 的 **Task 指令**（`tasks.json`）。
  - 将 MultiWOZ 的各领域数据库（`*_db.json`）作为该 domain 的可查询数据源。
  - Agent 通过 **工具调用（Tool Calling）** 查询/预订；工具由 `ToolKitBase + @is_tool` 机制注册到环境。

## 变更

### 新增：MultiWOZ domain

目录：`src/tau2/domains/multiwoz/`

- `data_model.py`
  - 定义 MultiWOZ 数据结构（Hotel/Restaurant/Attraction/Train/Hospital/Police 以及 DB 容器）。
- `tools.py`
  - 定义 `MultiWOZTools` 工具集合（查询/预订等）。
- `environment.py`
  - 负责加载 policy、加载 DB、实例化 `MultiWOZTools`，并构造 `Environment(domain_name="multiwoz", ...)`。
- `utils.py`
  - 定义 domain 数据路径常量（指向 `data/tau2/domains/multiwoz/`）。

### 新增：MultiWOZ domain 数据

目录：`data/tau2/domains/multiwoz/`

- `hotel_db.json` / `restaurant_db.json` / `attraction_db.json` / `train_db.json` / `hospital_db.json` / `police_db.json` / `taxi_db.json`
  - 来自 MultiWOZ 的领域数据库文件。
- `policy.md`
  - domain policy（约束 agent 如何使用工具、如何在预订后返回 reference number 等）。
- `tasks.json`
  - 由 MultiWOZ 的 `goal.message` 转换得到的 τ²-bench Task 列表。

### 新增：转换脚本

- `scripts/convert_multiwoz_tasks.py`
  - 从 MultiWOZ 原始 `data.json` 中读取对话条目，抽取 `goal.message` 等字段，生成 τ²-bench 格式的 `tasks.json`。

### 修改：注册 domain 与 task set

- `src/tau2/registry.py`
  - 增加对 `tau2.domains.multiwoz.environment` 的导入。
  - 在默认注册阶段追加：
    - `registry.register_domain(..., "multiwoz")`
    - `registry.register_tasks(..., "multiwoz")`

## PS：

- ### 目前没有直接修改数据库的工具，只有从数据库查询各种信息的工具，例如预定酒店工具就是查询酒店的reference number然后返回给user

- ### 评估方式也没有检测DB，目前只检测user会不会输出 ##Stop

- ### 数据库也还没有调整过

