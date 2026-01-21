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

## 当前实现概览

MultiWOZ 目前已经具备“可写、可控、可扩展”的基础能力，但评测断言仍待进一步完善。

### 数据与状态
- 静态 DB：`hotel_db.json` / `restaurant_db.json` / `attraction_db.json` / `train_db.json` / `taxi_db.json` / `hospital_db.json` / `hospital_meta.json` / `police_db.json`
- 状态文件（7 天覆盖）：`state/hotel_state.json` / `state/restaurant_state.json` / `state/train_state.json` / `state/taxi_state.json`
- 联系人与余额：`users.json`
- Attraction 无独立 state 文件，仅维护内存 booking 列表

### 评测现状
- `tasks.json` 仍是从 MultiWOZ 转换得到的基础版本
- `evaluation_criteria` 与 `initial_state` 还未系统化补齐

## 状态结构（当前实现）

- **HotelState**
  - `room_types[hotel_id][room_type] -> {capacity, min_price}`
  - `inventory[hotel_id][date][room_type] -> int`
  - `daily_prices[hotel_id][date][room_type] -> int`
  - `bookings[]`
- **RestaurantState**
  - `table_inventory[rest_id][date][slot] -> {tables_2,tables_4,tables_6,tables_10}`
  - `bookings[]`
- **TrainState**
  - `seat_inventory[train_id][date][class][seat] -> int`
  - `bookings[]`
- **TaxiState**
  - `driver_shifts[taxi_id][date] -> {start,end}`（缺失日期表示休息）
  - `bookings[]`
- **Attraction（内存态）**
  - `bookings[]`

## 工具清单（当前实现）

### 通用说明
- 搜索工具返回**完整静态信息**，并支持按可订/价格等进行筛选（见各工具签名）。
- `*_book/modify/cancel` 会写入 state，并校验库存/班次/余额等约束。

### Hotel
- `hotel_search(filters)`  
  返回完整静态信息（地址/电话/postcode/parking/breakfast/checkout_time 等）；不返回 room_types；可选 `date/nights/room_request/available_only/max_total_price/sort_by/sort_order` 进行可订筛选与排序；排序时仅返回可订酒店。
- `hotel_check_availability_and_price(hotel_id, check_in_date, nights, room_request)`  
  返回库存 + 每日价格 + 总价。
- `hotel_book(hotel_id, check_in_date, nights, room_request, guest_info, pay_amount)`  
  `guest_info` 必须包含 `contact_name` 与 `contact_phone`；校验 `pay_amount == total_price`，按联系人余额扣款并写 booking + 扣库存。
- `hotel_modify(booking_id, changes, contact_name, contact_phone, pay_amount)`  
  计算差价：`delta > 0` 时校验支付并扣余额；`delta <= 0` 时要求 `pay_amount == 0` 并退款入余额。
- `hotel_cancel(booking_id, contact_name, contact_phone)`  
  释放库存并退款入余额。
- `hotel_get_booking(booking_id=None, contact_name=None, contact_phone=None)`  
  支持通过 booking_id 直查；或使用姓名+电话返回该联系人名下的所有订单（可能为空列表）。
- `calculate(expression)`（可选通用工具）  
  用于简单算价校验（与 airline 对齐）。

#### Hotel 逻辑细节
- **身份与订单绑定**：`hotel_book` 用 `guest_info{contact_name,contact_phone}` 锁定联系人；`hotel_modify/hotel_cancel` 必须提供同名同号，否则拒绝。
- **库存一致性**：`hotel_modify` 会先释放旧库存以便重新校验可订性；任意异常都会恢复旧库存，避免中途污染。
- **库存原子性**：库存写入前会做完整校验，任何房型/日期不满足时不修改状态。
- **退款策略**：改订差价为负时直接退款；不允许提交负数 `pay_amount`。
- **查单逻辑**：`hotel_list_bookings(contact_name, contact_phone)` 通过姓名+电话匹配订单；若联系人不在余额表也可查。
- **订单直查**：`hotel_get_booking` 支持 id 查询；联系人查询返回全部匹配订单。
- **房型请求**：`room_request` 接受 count/rooms/number_of_rooms/num_rooms 作为数量字段。

### Restaurant
- `restaurant_search(filters)`  
  返回完整静态信息（地址/电话/postcode/location/food/pricerange/accepts_reservations/open_hours/table_types）；可选 `date/time/people/available_only` 进行可订筛选。
- `restaurant_check_availability(rest_id, date, time, people)`  
  校验是否接受预约、是否在营业时间、是否有合适桌型库存。
- `restaurant_book(rest_id, date, time, people, contact_name, contact_phone, special_requests=None)`  
  需提供 `contact_name` 与 `contact_phone`；写 booking + 扣库存（餐厅暂不计算价格、不走支付）。
- `restaurant_modify(booking_id, changes, contact_name, contact_phone)`  
  改时间/人数/餐厅，重新校验库存与营业时间。
- `restaurant_cancel(booking_id, contact_name, contact_phone)`  
  释放库存。
- `restaurant_get_booking(booking_id)`  
  查询订单详情。
- `restaurant_list_bookings(contact_name, contact_phone)`  
  按联系人列出餐厅订单列表。

#### Restaurant 逻辑细节
- **联系人一致性**：预订/修改/取消均使用姓名+电话匹配；联系人不可转让。
- **库存原子性**：`_apply_table_delta` 先校验再写入，避免负库存污染。
- **改订回滚**：`restaurant_modify` 任意异常都会回滚旧桌位，避免“白加库存”。
- **查单方式**：`restaurant_get_booking` 支持 id 直查或联系人返回多笔订单。

### Train
- `train_search(departure, destination, date, leave_after=None, arrive_by=None, train_class=None, people=None, seat_preference=None, seat_requests=None, available_only=None)`  
  强制使用 date（YYYY-MM-DD），用 date 匹配 weekday；当同时提供 departure + destination 时返回直达或 1 次换乘的行程组合；可选筛选座位可用性。
- `train_check_seats(train_id, date, class, people, seat_preference=None, seat_requests=None)`  
  返回可用座位与建议分配；偏好不足时允许 fallback。
- `train_book(train_id, date, class, people, contact_name, contact_phone, pay_amount, seat_preference=None, seat_requests=None, passenger_names=None)`  
  校验 `pay_amount == total_price`，按联系人余额扣款，写 booking + 扣座位。
- `train_modify(booking_id, changes, contact_name, contact_phone, pay_amount)`  
  改期/改舱/改人数/改偏好，差价补退。
- `train_cancel(booking_id, contact_name, contact_phone)`  
  释放座位并退款。
- `train_get_booking(booking_id=None, contact_name=None, contact_phone=None)`  
  支持通过 booking_id 直查；或使用姓名+电话返回该联系人名下的所有订单（可能为空列表）。

#### Train 逻辑细节
- **联系人一致性**：改签/退票必须提供相同联系人；不允许转让联系人。
- **座位原子性**：座位扣减先校验再写入，避免负库存污染。
- **改签回滚**：`train_modify` 任意异常都会恢复旧座位并回滚新座位扣减。
- **查单方式**：`train_get_booking` 支持 id 直查或联系人返回多笔订单。
- **行程搜索**：`train_search` 默认支持 0/1 次换乘，需满足最小换乘时间。
- **座位组合**：`seat_requests` 支持按座位字母指定数量；与 `seat_preference` 互斥，人数必须匹配总数。

### Taxi
- `taxi_search(pickup_place_id, dropoff_place_id, date=None, time=None, people=None, car_type=None, color=None, accepts_reservations=None, min_capacity=None)`  
  仅支持 A→B 路线；返回可用车辆候选（不含价格），用于后续估价。
- `taxi_estimate_by_route(pickup_place_id, dropoff_place_id, taxi_id=None, taxi_ids=None, people=None, date=None, time=None, car_type=None, color=None, accepts_reservations=None, min_capacity=None, sort_order=asc)`  
  Haversine 距离估价；支持传入多个 taxi_ids 返回批量估价并按价格排序；若未指定 taxi_id(s)，返回当前可用的最便宜方案。
- `taxi_request(taxi_id, pickup_place_id, dropoff_place_id, date, time, people, pay_amount, contact_name, contact_phone)`  
  必须提供 contact_name 与 contact_phone；校验 `pay_amount` 与估价一致，扣余额并写 booking。
- `taxi_modify(booking_id, changes, contact_name, contact_phone, pay_amount)`  
  改时间/人数/路线/车辆，差价补退。
- `taxi_cancel(booking_id, contact_name, contact_phone)`  
  取消并退款。
- `taxi_get_booking(booking_id=None, contact_name=None, contact_phone=None)`  
  支持通过 booking_id 直查；或使用姓名+电话返回该联系人名下的所有订单（可能为空列表）。
- `taxi_list_bookings(contact_name, contact_phone)`  
  按联系人列出出租车订单列表。

#### Taxi 逻辑细节
- **联系人一致性**：预订/修改/取消必须匹配同一联系人；不允许转让联系人。
- **车辆可用性**：`taxi_modify` 同样会校验 allowed_taxi_ids 与接单能力。
- **人数校验**：所有 taxi 相关工具要求 people 为正整数。
- **支付规则**：改订 `delta <= 0` 时要求 `pay_amount == 0`。

### Attraction
- `attraction_search(filters)`  
  返回完整静态信息（地址/电话/postcode/location/type/accepts_reservations/openhours/entrance_fee 等）。
- `attraction_check_availability(attraction_id, date, people)`  
  校验是否接受预约、是否有票价（entrance_fee 含数字），不分时段/不做容量限制。
- `attraction_book(attraction_id, date, people, contact_name, contact_phone)`  
  写 booking（不分时段/不做容量限制）。
- `attraction_modify(booking_id, changes, contact_name, contact_phone)`  
  改日期/人数/景点，重新校验可预约条件。
- `attraction_cancel(booking_id, contact_name, contact_phone)`  
  取消预约。
- `attraction_get_booking(booking_id=None, contact_name=None, contact_phone=None)`  
  支持通过 booking_id 直查；或使用姓名+电话返回该联系人名下的所有订单（可能为空列表）。
- `attraction_list_bookings(contact_name, contact_phone)`  
  按联系人列出景点订单列表。

#### Attraction 逻辑细节
- **联系人一致性**：修改/取消必须匹配联系人；不允许转让联系人。

### Hospital / Police
- `hospital_search(filters)` / `hospital_get_details(hospital_id)`  
  `hospital_get_details` 支持医院名/id 返回医院元信息；科室仍通过 hospital_search 或 department 名称查询。
- `police_search(filters)` / `police_get_details(police_id)`  
  按名称/电话/地址/邮编检索警局信息。

#### Public Service 逻辑细节
- **匹配规范化**：`postcode` 与 `phone` 查询会自动去空格并转小写。
- **医院元信息**：`hospital_meta.json` 提供医院级别元信息，`hospital_get_details` 对医院名/id 返回元信息。

### Geo
- `geo_distance(place_id_a, place_id_b)`  
  计算两地点的直线距离（km），place 支持 id 或唯一名称。
- `geo_nearby(place_id, category, max_k=5, max_distance_km=None)`  
  查询指定类别的最近地点列表（hotel/restaurant/attraction/hospital/police）。

#### Geo 逻辑细节
- **参数校验**：`max_k` 与 `max_distance_km` 必须为正数（若提供）。

## 支付系统（简化版，带余额）

- 联系人数据源：`users.json`，每个联系人包含 `name`、`phone`、`balance`、`bookings`。
- 订单记录：每个 booking 保存 `total_price` 与 `payment_history`。
- 支付校验（对齐 airline 逻辑，但只保留余额）：
  - `pay_amount` 必须等于系统计算出的 `total_price`；改订时一般要求与 `delta` 匹配。
  - hotel 改订在 `delta <= 0` 时要求 `pay_amount == 0`，仅做退款与记录。
  - train/taxi 改订仍要求 `pay_amount == delta`（可能为负数）。
  - `contact.balance` 必须 >= `pay_amount`（仅当 `pay_amount > 0` 时生效）。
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
