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

---

# MultiWOZ 后续调整方案（按类型 state 方案）

本文档记录后续 MultiWOZ domain 的完整调整方案，目标是做成“可控、可写、可评测”的复杂交互环境，同时保持 DB 按类型拆分，不引入全局 world_state。

## 目标与原则
- **可控**：每个 task 通过 `initial_state` 控制状态（库存、延误、满座等），保证任务可复现。
- **可写**：工具必须真实写入状态（book/modify/cancel），否则 DB 评测失效。
- **限权**：搜索工具只返回摘要，必须二次调用才能获取细节。
- **可评测**：使用 DB hash 或 env assertions 判断正确性，避免仅靠 “Stop”。

## 一、按类型 state 的数据结构

### 1) MultiWOZDB 扩展
在 `MultiWOZDB` 中增加以下字段（按类型拆分）：
- `hotel_state`
- `restaurant_state`
- `train_state`
- `taxi_state`
- （可选）`attraction_state`

这些 state 都是 MultiWOZDB 的一部分，以确保 `get_db_hash()` 能反映写操作结果。

### 2) State JSON 文件
建议新增独立文件，便于维护与 patch：
- `data/tau2/domains/multiwoz/state/hotel_state.json`
- `data/tau2/domains/multiwoz/state/restaurant_state.json`
- `data/tau2/domains/multiwoz/state/train_state.json`
- `data/tau2/domains/multiwoz/state/taxi_state.json`
- （可选）`data/tau2/domains/multiwoz/state/attraction_state.json`

`load_db()` 将静态 DB 与 state JSON 合并进 MultiWOZDB。

**时间范围约束**：state 中的日期键使用 `YYYY-MM-DD`，每个 state 文件需覆盖至少连续 7 天（详见 `data/tau2/domains/multiwoz/SCHEMA.md`）。

### 3) 必需字段补齐
- `hospital_db.json` 补 `address`、`postcode`
- `taxi_db.json` 修成合法 JSON
- 所有地点/服务统一唯一 ID（建议 `place_id` 或保证现有 `id` 全局唯一）

## 二、各类型 state 字段建议

### 1) HotelState
- `inventory[hotel_id][date][room_type] -> int`
- `room_types[room_type] -> {capacity, beds, base_price}`
- `rate_overrides[hotel_id][date][room_type] -> price`（可选）
- `bookings[]`（包含 booking_id, reference, room_allocation, status 等）

### 2) RestaurantState
- `table_inventory[rest_id][date][time] -> {tables_2, tables_4, ...}`
- `open_hours[rest_id][weekday] -> [{start,end}, ...]`
- `bookings[]`

### 3) TrainState
- `seat_inventory[train_id][day][class] -> int`
- `delay[train_id][day] -> delay_minutes`
- `cancelled[train_id][day] -> bool`
- `bookings[]`

### 4) TaxiState
- `assignments[]`（包含 ref, vehicle_id, pickup/dropoff, eta 等）
- `driver_shifts[vehicle_id] -> [{start,end}]`
- `traffic_multiplier[area_or_event] -> float`

### 5) AttractionState（可选）
- `capacity_per_slot[attraction_id][date][time] -> int`
- `bookings[]`

## 三、工具改造（分层 + 可写）

### 通用原则
- `*_search` 返回摘要，不含电话/地址等敏感字段
- `*_get_details` 才返回全字段
- `*_check_*` 只返回可用性与原因
- `*_book/modify/cancel` 必须写入 state 并可失败

### Hotel
- `hotel_search(filters, sort_by, limit)`
- `hotel_get_details(hotel_id)`
- `hotel_check_availability(hotel_id, start_date, nights, room_request, people)`
- `hotel_quote(hotel_id, start_date, nights, room_request, people)`
- `hotel_book(...) -> {booking_id, reference}`
- `hotel_modify(booking_id, changes)`
- `hotel_cancel(booking_id)`

### Restaurant
- `restaurant_search(filters, sort_by, limit)`
- `restaurant_get_details(rest_id)`
- `restaurant_check_availability(rest_id, date, time, people, allow_split_tables)`
- `restaurant_book(...) -> {booking_id, reference}`
- `restaurant_modify(booking_id, changes)`
- `restaurant_cancel(booking_id)`

### Train
- `train_search(departure, destination, day, leave_after, arrive_by, sort_by, limit)`
- `train_get_details(train_id)`
- `train_check_seats(train_id, day, class, people)`
- `train_book(...)`
- `train_modify(booking_id, changes)`
- `train_cancel(booking_id)`

### Taxi
- `taxi_estimate(pickup_place_id, dropoff_place_id, depart_time, people)`
- `taxi_request(pickup_place_id, dropoff_place_id, latest_arrival_time, people, luggage)`
- `taxi_cancel(ref)`

### Geo（跨域耦合）
- `geo_distance(place_id_a, place_id_b) -> km`
- `geo_nearby(place_id, category, max_k, max_distance_km)`

## 四、评测逻辑建议

评测方式建议使用 `reward_basis = [DB, ACTION, COMMUNICATE]` 或 `DB + ENV_ASSERTION`：
- **DB**：依赖工具写入 state，确保最终状态一致
- **ACTION**：检查关键工具调用是否发生
- **ENV_ASSERTION**：检查库存/booking 等关键状态

推荐在 tools 内增加可被断言的函数，例如：
- `hotel_booking_exists(booking_id) -> bool`
- `inventory_nonnegative() -> bool`
- `taxi_eta_within(ref, latest_time) -> bool`

## 五、任务生成与 initial_state

新任务必须携带：
- `initial_state.initialization_data.agent_data`（对各类型 state 的 patch）
- `evaluation_criteria`（actions + env_assertions + communicate_info）

可根据模板批量生成任务，并对“唯一性/可行性”进行自动校验。

## 六、最小落地顺序（建议）
1) Hotel + Restaurant state & tools
2) Train + Taxi state & tools
3) 任务生成脚本 + 评测 criteria

---

如需对上述方案进行具体实现拆分，可在此文档继续补充字段定义、JSON 样例、以及各工具的 schema。

## 七、扩充数据与实施顺序（含数据量不足的处理）

> 目标：先补齐“数据量不足”再做工具与评测，保证新任务可跑、可扩展。

### 步骤 1：数据扩充与一致性修复（优先）
**做什么**
- 扩充静态 DB（hotel/restaurant/attraction/train/taxi/hospital/police）规模，确保可覆盖“最近/备选/满座/改期”等分支。
- 统一 ID（全局唯一），保证跨域引用一致。
- 修复缺失字段与非法 JSON（hospital/taxi）。

**产出**
- 更大规模的 `data/tau2/domains/multiwoz/*_db.json`
- 合法的 `taxi_db.json` + 补齐 hospital 地址/邮编

### 步骤 2：新增类型 state 并接入 DB
**做什么**
- 增加 `hotel_state / restaurant_state / train_state / taxi_state` 数据结构。
- 新增 `data/tau2/domains/multiwoz/state/*.json` 并在 `load_db()` 合并加载。

**产出**
- `MultiWOZDB` 包含类型 state，DB hash 可反映写入变化。

### 步骤 3：工具分层与可写（按域分批）
**做什么**
- 拆分 `search / get_details / check / book / modify / cancel`。
- 书写工具写入对应 state，并设计可失败原因。

**产出**
- Hotel + Restaurant 工具先落地；Train + Taxi 随后落地。

### 步骤 4：任务生成与唯一性校验
**做什么**
- 新增任务生成脚本，输出带 `initial_state` 和 `evaluation_criteria` 的任务。
- 加入自动唯一性校验（候选集合 size=1）。

**产出**
- 新任务集可跑、可评测、可复现。

### 步骤 5：评测闭环与回归验证
**做什么**
- 统一任务 `reward_basis`（推荐 `DB + ACTION + COMMUNICATE` 或 `DB + ENV_ASSERTION`）。
- 添加必要的 env assertion 工具。

**产出**
- 评测可区分成功/失败，避免“Stop 即成功”。
