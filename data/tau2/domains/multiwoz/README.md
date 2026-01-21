# MultiWOZ Notes

本文件记录多步交互设计思路、跨域耦合模板与可评测的场景清单，便于后续造题与验证。

## 设计目标

- 强制多步：失败 -> 改方案 -> 再预订，不允许一步查全/一步完成。
- 可评测：通过 state 变化或工具调用轨迹判定是否完成。
- 可控：用 state patch 控制库存/班次/余额/满座，制造必经分支。
- 唯一解：加入 tie-break（最近/最便宜/最早）保证唯一方案。

## 批量造题框架（可执行流程）

该流程用于自动生成任务并保证唯一性、多样性与可评测性。

1) 选择目标解（Target）
- 先在 DB/State 中选定“正确解”（具体酒店/餐厅/车次/出租车/景点）。
- 同时记录关键变量（日期、人数、预算、偏好、联系人）。

2) 生成约束（Constraint Builder）
- 时间：date/time 窗口、营业时间、车次时刻。
- 空间：最近/半径/距离上限（geo）。
- 成本：预算上限、最便宜/最贵。
- 偏好：房型/座位/车型/早餐/停车等。
- 身份：contact_name + contact_phone（支付/修改/取消必需）。

3) 求解候选集合（Solver）
- 不用 LLM，直接用工具逻辑计算候选集合。
- 若候选数 >1：自动收紧约束（tie-break）。
- 若候选数 =0：放宽约束（扩大时间窗/预算/允许替代）。

4) 注入“必经分支”（Branch Injection）
- 通过 state patch 强制失败分支（库存=0、满座、班次缺失、余额不足）。
- 让 agent 必须经历“失败 -> 决策 -> 修复”。

5) 自动生成评测（Evaluation）
- DB 作为主评价（reward_basis=DB）。
- 需要强制调用/路径时加 ACTION（compare_args 可为空，仅要求调用）。

## 任务分层（是否需要预置用户/订单）

为了便于批量生成，建议把任务分成两类：**无需预置** 与 **需要预置**。

### A. 无需预置（直接生成）
特征：不依赖已有订单，只要当前 DB/state 可用即可。

适用场景：
- 新预订（search -> check -> book）
- 预算不足 -> 换方案（不涉及已有订单）
- 营业时间/满座 -> 改时间或换地点
- 车型/舱位/座位偏好冲突 -> 改偏好或改舱位

生成逻辑：
1) 选目标实体（hotel/rest/train/taxi/attraction）。
2) 生成约束（日期/人数/预算/偏好）。
3) 用 solver 校验唯一解，必要时加 tie-break。
4) 用 state 控制失败分支（库存=0、满座、班次缺失、余额不足）。

### B. 需要预置（依赖已有订单或用户历史）
特征：必须存在“已有订单/历史记录”才能触发任务。

典型场景：
- 取消订单 / 退款
- 修改订单（改日期/人数/房型）
- 交换两个订单信息（对调日期/房型/人数）
- 纠正联系人（必须用旧联系人先取消再重订）

生成逻辑（建议自动化）：
1) 先用初始化动作创建订单（initialization_actions 调用工具）。
2) 记录 booking_id/reference 作为任务已知信息（或仅给联系人进行隐式查询）。
3) 再生成主任务（取消/修改/对调）。
4) 用 DB 或 env_assertion 验证“只剩一个有效订单”。

## 用户体系与余额场景的自动化

### 余额不足类（不必预置订单）
- 直接使用低余额联系人（如 60 / 6）。
- 引导用户“先尝试 -> 失败 -> 改方案”。
- 评测重点是最终 booking 与余额变化。

### 预置订单类（需要可追踪联系人）
- 联系人必须可唯一定位（contact_name + contact_phone）。
- 订单必须写入 state.bookings，且联系人索引可查。
- 对调/改订类任务最好给出：旧订单信息 + 新需求。

## 自动化造题流程（细化版）

**Step 0: 选择任务类型**
- 若涉及取消/改订/对调 -> 走“预置订单流程”
- 其余 -> 走“无需预置流程”

**Step 1: 生成候选**
- 调用工具逻辑（非 LLM）枚举可行候选
- 记录候选数（=1 为成功）

**Step 2: 处理唯一性**
- 候选>1：加入 tie-break（最便宜/最近/最高星/字母序）
- 候选=0：放宽约束（扩大时间窗/预算/替代房型）

**Step 3: 注入失败分支**
- 通过 state 或预算让第一次方案失败
- 失败原因必须可解释（库存/营业时间/余额）

**Step 4: 输出任务文本（渐进披露）**
- 首句只给“目标+日期+核心意图”
- 预算/偏好/联系人在被问到时提供

**Step 5: 写评测**
- 默认 DB
- 多路径任务不强制 ACTION
- 如需检查失败分支，使用 env_assertions（可选）

## 唯一性保证（自动收紧策略）

默认 tie-break 顺序（稳定且可解释）：
1) total_price（最便宜）
2) distance（最近）
3) stars（最高）
4) name（字母序）

实现建议：
- 在生成任务时跑一次“候选求解器”，若候选>1，按上述顺序加约束。
- 所有 tie-break 在任务文本中明确写出，避免隐式歧义。

## 多样性覆盖（任务矩阵）

建议按维度矩阵抽样：
- 域：hotel / restaurant / train / taxi / attraction / geo / public_service
- 动作：search / check / book / modify / cancel / refund
- 约束：时间/价格/距离/容量/偏好/身份
- 失败类型：售罄/关门/班次缺失/余额不足/身份不匹配
- 交互深度：单步 vs 多步（至少 1 次失败）

覆盖策略建议：
- 单域 40%，多域 60%。
- 每个域至少 1 个“失败->修复->成功”样本。
- 每种失败类型至少出现 K 次（K>=3）。

## Corner Cases（强推理场景）

- 时间边界：刚好开门/关门，跨日（23:30->00:15）。
- 库存边界：仅剩 1 间/1 桌/1 座。
- 偏好冲突：座位偏好不满足 -> 必须确认是否接受替代。
- 余额不足：必须改方案或取消再订。
- 身份不匹配：修改/取消必须由原联系人完成。
- 多域时序冲突：到达时间晚于预约时间。

## 条件式逻辑模板（If A then B / 先 A 后 B）

目标：让 agent 处理“逻辑条件 + 顺序约束”，而不是直白的“取消/重订”。

常见结构：
- If A then B：如果双床不可用 -> 提供两间单床；若价格 >= X -> 继续找最便宜双床。
- If A then B else C：若预约时间不在 open_hours -> 询问改时间；否则直接预订。
- A -> B -> C：先查可订 -> 再比较价格 -> 再付款预订（强制多步链路）。
- A (失败) -> B (修复) -> C (确认)：失败原因必须显式呈现（库存/班次/余额）。

建议：任务文本中明确“条件触发词”，比如“如果/若/否则/改成”，降低歧义。

## “隐式改订/对调信息”类任务（提升理解难度）

这类任务不直接说“取消/重新预订”，而是用口语描述“对调/改错/补救”：

1) 错填信息 -> 纠正（隐式改订）
- 用户说：“刚才把入住日期写错了，其实是下周五。”
- 正确动作：hotel_modify（若不可行则 cancel + rebook）。

2) 错订房型 -> 换成目标房型
- 用户说：“我以为订的是双人房，但其实是单人房。”
- 正确动作：check_availability -> modify/重订。

3) 预订联系人“对调/修正”
- 用户说：“订单用的是我助理的电话，改成我的。”
- 当前工具要求联系人匹配，不能直接替换联系人。
- 可用流程：用旧联系人取消 -> 用新联系人重新预订（并在任务文本中提供旧联系人）。

4) 两笔订单对调日期/人数（同一联系人）
- 用户说：“两笔酒店订单想交换日期。”
- 流程：查出两笔 booking -> 分别 modify（避免双重占用）。

以上任务要点：
- 任务文本必须明确提供“原始信息 + 新信息”，确保可操作。
- 如果需要“联系人变更”，必须同时给出旧联系人，以便 cancel + rebook。

## 订单与用户状态（为取消/退款/余额不足提供支持）

为了覆盖“取消/改订/退款/余额不足”等场景，订单信息必须足够完整：
- booking_id / reference（用于显式查询）
- contact_name + contact_phone（用于隐式查询）
- status（booked/cancelled）
- total_price + payment_history（用于差价补退/退款校验）
- 关键业务字段（date/time/room_request/seat_assignments）

用户侧建议保留：
- contact_name + contact_phone（唯一键）
- balance（可触发余额不足/退款场景）
- bookings（可选：仅用于快速索引，不是硬要求）

## 工具/DB 覆盖清单（用于检查 corner case 完整性）

- 是否有“失败路径”：库存不足/非营业时间/班次缺失/余额不足。
- 是否有“修复路径”：改时间/改房型/换地点/换车型。
- 是否能“隐式查询订单”：仅凭联系人拿到 booking 列表。
- 是否能“显式查询订单”：凭 booking_id 精确定位。
- 是否能“差价处理”：modify/cancel 的退款与补款是否可验证。
- 是否支持“条件链路”：检查 -> 比较 -> 预订（而非一步到位）。

## 当前基础任务（单域）

- mw_hotel_01：预订 hotel_1（acorn guest house）双人房 2 晚并支付。
- mw_restaurant_01：预订 rest_0 午餐桌位（12:30，2 人）。
- mw_train_01：预订 TR7075 标准舱 2 人并支付。
- mw_taxi_01：预订 taxi_1 从 hotel_2 到 rest_0（10:00）。
- mw_attraction_01：预订 attraction_3（ballare）2 人。
- mw_hospital_01：查询 Addenbrooke's Hospital 急诊科地址/电话。
- mw_police_01：查询 Parkside Police Station 地址/电话。

## 任务设计要点与细节

### 评测取舍
- 当前 reward_basis 使用 DB，因此最终 DB hash 一致即可通过，动作路径允许不同。
- 为了减少 DB hash 偏差，任务文本尽量只要求关键字段（避免 seat_preference 等易被省略的字段）。
- 如果需要强约束“必须调用某工具/参数”，再使用 ACTION 评价或 env_assertions。

### 联系人与支付
- 涉及金额的工具（hotel/train/taxi/attraction 的 book/modify/cancel）必须提供 contact_name + contact_phone，用于余额校验。
- 不提供联系人查询工具，迫使 agent 直接向用户询问姓名与电话。
- 非支付类工具（restaurant/attraction 查询或预订）同样要求联系人，用于锁定预订人。

### Train 任务约束
- train_search 支持可选 train_id，避免只有 ID 时无法检索。
- 任务文本同时给出 route + date，确保可从 search -> book。

### Taxi 可控性
- taxi_state 支持 allowed_taxi_ids，用于任务级别锁定可用车辆，保证唯一解。
- 预订/修改/取消必须提供 contact_name 与 contact_phone，避免身份歧义。

### Restaurant 联系人
- 预订/修改/取消必须提供 contact_name 与 contact_phone，用于锁定预订人。

### Attraction 联系人
- attraction_book/modify 保存 contact_name 与 contact_phone，用于锁定预订人。

## 单域场景（基础多步）

### Hotel
- 房型不足触发替代：double 不够 -> 2x single 或 family + single。
- 多晚部分可用：某几天无库存 -> 改日期或换酒店。
- 价格波动决策：先 quote 再根据预算调整房型/天数。
- 人数与容量：按 room_types.capacity 校验（single=1,double=2,family=3），超出必须增加房间或换房型。
- 细节约束依赖静态字段：需要早餐/晚退房 -> 用 hotel_search 字段确认。
- 改订/取消：延长住宿天数或换房型触发差价补退。

### Restaurant
- 营业时间约束：请求时间不在 open_hours -> 改时间或改餐厅。
- 满座改期：lunch/dinner slot 无空桌 -> 换时段或换餐厅。
- 人数与桌型匹配：3 人必须选择 4 人桌 -> 查库存后再确认。
- 不接受预约：accepts_reservations=no -> 只能换餐厅或放弃预约。
- 联系方式缺失：没有姓名/电话 -> 必须补充后才能预订。

### Train
- 偏好座位不足：seat_preference 不满足 -> fallback 到任意座位并提示。
- 舱位不足：first/business 座位=0 -> 回退到 standard。
- 支付校验：pay_amount 不匹配 -> 报错不写 booking。
- 改签改舱：修改日期/舱位/人数，触发差价补退。

### Taxi
- 班次限制：司机休息日不可预约，必须换车或改日。
- 容量不足：人数超载 -> 换车型或换车。
- 费用核验：pay_amount 不匹配估价 -> 报错不写 booking。
- 同时段冲突：同车同时间已被占用 -> 改时间或换车。

### Attraction
- 无票价不可订：entrance_fee 为 free/? -> 预约失败，需换景点。
- 不接受预约：accepts_reservations=no -> 只能换景点。
- 支付校验：pay_amount 不匹配 -> 报错不写 booking。
- 修改与取消：改订后日期/人数更新并处理差价；取消后退款与状态更新。

### Hospital / Police
- 按部门/名称查询并返回地址、电话、邮编。

## 跨域耦合场景（强制多步）

### 空间耦合（Geo）
- 附近筛选：先用 geo_nearby 找最近餐厅/酒店，再做可订校验。
- 距离约束：用 geo_distance 判断是否在半径内。

### 时间耦合
- 火车到站晚于酒店入住 -> 改火车或改酒店日期。
- 餐厅 19:00 预订 + taxi 到达 19:00 前 -> 班次冲突则改时间/换车。

### 组合模板
- 酒店 + 餐厅 + Geo：订离某餐厅最近且有停车/早餐的酒店；最近一间无库存 -> 换第二近。
- 酒店 + 餐厅 + Taxi：订酒店后去餐厅，taxi 必须按时到；若无班次，改时间或换车。
- Train + Hotel：火车到站过晚导致无法入住 -> 改 train 或改入住日期。
- Train + Taxi + Restaurant：下火车直接去餐厅，时间串联校验。
- Attraction + Restaurant + Geo：景点附近 1km 内餐厅；最近餐厅不接预约 -> 选次近。

## 可评测交互场景（DB/工具轨迹可判定）

### Hotel
- 预订成功：hotel_book 后 bookings 新增、inventory 扣减、余额减少、payment_history 记录。
- 支付失败：pay_amount 不匹配，DB 不变。
- 改订差价：hotel_modify 后 payment_history 增加正/负记录。
- 取消成功：hotel_cancel 后 status=cancelled、库存回加、余额退回。

### Restaurant
- 预订成功：restaurant_book 后 bookings 新增，table_inventory 对应 slot 减 1。
- 满座失败：restaurant_check_availability -> no_table_available，不产生 booking。
- 改订成功：restaurant_modify 后时间/人数更新，库存回滚+重扣。
- 取消成功：restaurant_cancel 后库存回加。

### Train
- 预订成功：train_book 后 bookings 新增、座位库存扣减、余额减少。
- 偏好不足：train_check_seats -> preference_satisfied=false 但 ok=true。
- 取消成功：train_cancel 后库存回加、余额退回。
- ### 1) 分段库存 + 座位偏好
  - 非Cambridge到非Cambridge，去Cambridge玩一天然后回来，来回都是同一个地点
  - 座位按区间扣（Cambridge→Ely / Ely→Norwich）
  - 同一列车在不同区间可用座不同
  - 偏好（窗/过道/具体字母）不一定满足 → 需要协商是否接受

  ### 2) 换乘约束

  - 最小换乘时间（站点可不同）
  - 如果到达太晚 → 强制换线路或改时间

  ### 3) 时间约束矛盾

  - 用户要求“最晚到达 / 最早出发 / 必须直达 / 不超过 1 次换乘”
  - 往往无法同时满足，需要 agent 询问“放宽哪个条件”

  ### 4) 团体同行约束

  - 3-4 人要求“同一车厢/相邻座位”
  - 若不够，询问是否允许拆开座位或分车次

### Taxi
- 预订成功：taxi_request 后 bookings 新增，余额减少。
- 班次失败：taxi_search/taxi_request 报错且不产生 booking。
- 改订成功：taxi_modify 触发差价补退。
- 取消成功：taxi_cancel 后余额退回。

### Attraction
- 预订成功：attraction_book 后 bookings 新增、余额扣减。
- 不可预约：attraction_check_availability 返回 reservations_not_accepted 或 no_fee，不产生 booking。

## 造题 Checklist

- 是否触发至少 1 次失败/改方案？
- 是否需要支付或联系人信息？
- 是否强制使用 check 工具？
- 是否唯一解（tie-break + state patch）？
- 能否用 DB 变化或工具轨迹判定？
