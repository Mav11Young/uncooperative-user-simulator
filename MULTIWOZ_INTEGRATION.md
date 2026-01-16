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
- `users`（用于支付与余额）

这些 state 都是 MultiWOZDB 的一部分，以确保 `get_db_hash()` 能反映写操作结果。

### 2) State JSON 文件
建议新增独立文件，便于维护与 patch：
- `data/tau2/domains/multiwoz/state/hotel_state.json`
- `data/tau2/domains/multiwoz/state/restaurant_state.json`
- `data/tau2/domains/multiwoz/state/train_state.json`
- `data/tau2/domains/multiwoz/state/taxi_state.json`
- （可选）`data/tau2/domains/multiwoz/state/attraction_state.json`
- `data/tau2/domains/multiwoz/users.json`（用户余额与订单索引）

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
- 搜索工具返回**静态信息**（是否包含地址/电话取决于场景；酒店当前设计为全量静态返回）。
- 动态信息（库存/每日价格/可预订时段）用独立工具查询，避免一次调用拿到所有动态细节。
- `*_book/modify/cancel` 必须写入 state 并可失败。

### Hotel（当前决定）
- `hotel_search(filters)`  
  返回完整静态信息（地址/电话/postcode/parking/breakfast/checkout_time/room_types 等）；可选 `date/nights/room_request/available_only/max_total_price` 进行可订与价格筛选。
- `hotel_check_availability_and_price(hotel_id, check_in_date, nights, room_request)`  
  返回库存 + 每日价格 + 总价。
- `hotel_book(hotel_id, check_in_date, nights, room_request, guest_info, user_id, pay_amount)`  
  `guest_info` 必须包含 `name` 与 `phone`；校验 `pay_amount == total_price`，扣余额，写 booking + 扣库存。
- `hotel_modify(booking_id, changes, user_id, pay_amount)`  
  计算差价：`delta > 0` 时校验支付并扣余额；`delta < 0` 退款入余额。
- `hotel_cancel(booking_id)`  
  释放库存并退款入余额。
- `hotel_get_booking(booking_id)`  
  用于查询订单详情，支持“已有订单再改/退订”的场景。
- `calculate(expression)`（可选通用工具）  
  用于简单算价校验（与 airline 对齐）。

### Restaurant
- `restaurant_search(filters)`  
  返回完整静态信息（地址/电话/postcode/location/food/pricerange/accepts_reservations/open_hours/table_types）；可选 `date/time/people/available_only` 进行可订筛选。
- `restaurant_check_availability(rest_id, date, time, people)`  
  校验是否接受预约、是否在营业时间、是否有合适桌型库存。
- `restaurant_book(rest_id, date, time, people, user_id, special_requests=None)`  
- `restaurant_book(rest_id, date, time, people, user_id, contact_name=None, contact_phone=None, special_requests=None)`  
  需提供 `contact_name` 或 `contact_phone`（至少一个）；写 booking + 扣库存（餐厅暂不计算价格、不走支付）。
- `restaurant_modify(booking_id, changes, user_id)`  
  改时间/人数/餐厅，重新校验库存与营业时间。
- `restaurant_cancel(booking_id)`  
  释放库存。
- `restaurant_get_booking(booking_id)`  
  查询订单详情。
- `restaurant_list_bookings(user_id)`  
  按用户列出餐厅订单列表。

### Train
- `train_search(departure, destination, date, leave_after=None, arrive_by=None, train_class=None, people=None, seat_preference=None, max_price=None, available_only=None)`  
  强制使用 date（YYYY-MM-DD），用 date 匹配 weekday；可选筛选座位可用性与最高价格。
- `train_check_seats(train_id, date, class, people, seat_preference=None)`  
  返回可用座位与建议分配；偏好不足时允许 fallback。
- `train_book(train_id, date, class, people, user_id, pay_amount, seat_preference=None, passenger_names=None)`  
  校验 `pay_amount == total_price`，扣余额，写 booking + 扣座位。
- `train_modify(booking_id, changes, user_id, pay_amount)`  
  改期/改舱/改人数/改偏好，差价补退。
- `train_cancel(booking_id)`  
  释放座位并退款。
- `train_get_booking(booking_id)`  
  查询订单详情。
- `train_list_bookings(user_id)`  
  按用户列出火车订单列表。

### Taxi
- `taxi_search(pickup_place_id, dropoff_place_id, date=None, time=None, people=None, car_type=None, color=None, accepts_reservations=None, min_capacity=None, max_fare=None)`  
  仅支持 A→B 路线；可按时间/容量/价格筛选有班次可用的车。
- `taxi_estimate_by_route(pickup_place_id, dropoff_place_id, taxi_id=None, people=None, date=None, time=None, car_type=None, color=None, accepts_reservations=None, min_capacity=None)`  
  Haversine 距离估价；若未指定 taxi_id，则返回当前可用的最便宜方案。
- `taxi_request(taxi_id, pickup_place_id, dropoff_place_id, date, time, people, user_id, pay_amount, contact_name=None, contact_phone=None)`  
  必须提供 contact_name 或 contact_phone；校验 `pay_amount` 与估价一致，扣余额并写 booking。
- `taxi_modify(booking_id, changes, user_id, pay_amount)`  
  改时间/人数/路线/车辆，差价补退。
- `taxi_cancel(booking_id)`  
  取消并退款。
- `taxi_get_booking(booking_id)`  
  查询订单详情。
- `taxi_list_bookings(user_id)`  
  按用户列出出租车订单列表。

### Geo（跨域耦合）
- `geo_distance(place_id_a, place_id_b) -> km`
- `geo_nearby(place_id, category, max_k, max_distance_km)`

## 支付系统（简化版，带余额）

- 用户数据源：`users.json`，每个用户包含 `user_id`、`name`、`balance`、`bookings`。
- 订单记录：每个 booking 保存 `total_price` 与 `payment_history`。
- 支付校验（对齐 airline 逻辑，但只保留余额）：
  - `pay_amount` 必须等于系统计算出的 `total_price`（或改订的 `delta`）。
  - `user.balance` 必须 >= `pay_amount`。
  - 成功后扣余额并记录 payment。
- 退款规则：
  - `modify` 造成 `delta < 0` 时，将差额退回余额并记录负数 payment。
  - `cancel` 退回全额到余额并记录负数 payment。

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
