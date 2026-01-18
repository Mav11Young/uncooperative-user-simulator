# MultiWOZ Notes

本文件记录多步交互设计思路、跨域耦合模板与可评测的场景清单，便于后续造题与验证。

## 设计目标

- 强制多步：失败 -> 改方案 -> 再预订，不允许一步查全/一步完成。
- 可评测：通过 state 变化或工具调用轨迹判定是否完成。
- 可控：用 state patch 控制库存/班次/余额/满座，制造必经分支。
- 唯一解：加入 tie-break（最近/最便宜/最早）保证唯一方案。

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
- 涉及金额的工具（hotel/train/taxi 的 book/modify/cancel）必须提供 contact_name + contact_phone，用于余额校验。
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
- 修改与取消：改订后日期或人数更新；取消后状态更新。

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
- 预订成功：attraction_book 后 bookings 新增。
- 不可预约：attraction_check_availability 返回 reservations_not_accepted 或 no_fee，不产生 booking。

## 造题 Checklist

- 是否触发至少 1 次失败/改方案？
- 是否需要支付或联系人信息？
- 是否强制使用 check 工具？
- 是否唯一解（tie-break + state patch）？
- 能否用 DB 变化或工具轨迹判定？
