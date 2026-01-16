# MultiWOZ Notes

## Hotel 交互场景（用于验证多步工具链）

- 房型不足触发替代：double 不够 -> 2x single 或 family + single。
- 多晚部分可用：某几天无库存 -> 改日期或换酒店。
- 价格波动决策：先 quote 再根据预算调整房型/天数。
- 细节约束依赖静态字段：需要早餐/晚退房 -> 用 hotel_search 的字段确认。
- 跨域时间耦合：火车到达晚于入住 -> 改酒店或改行程。

## Restaurant 交互场景（用于验证多步工具链）

- 营业时间约束：请求时间不在 open_hours -> 改时间或改餐厅。
- 满座改期：lunch/dinner slot 无空桌 -> 换时段或换餐厅。
- 人数与桌型匹配：3 人必须选择 4 人桌 -> 查库存后再确认。
- 不接受预约：accepts_reservations=no -> 只能换餐厅或放弃预约。
- 联系方式缺失：没有姓名/电话 -> 必须补充后才能预订。

## Attraction 交互场景（用于验证多步工具链）

- 无票价不可订：entrance_fee 为 free/? -> 预约失败，需换景点。
- 修改与取消：改订后日期或人数更新；取消后状态更新（不分时段/不做容量）。

## Train 交互场景（用于验证多步工具链）

- 偏好座位不足：seat_preference 不满足 -> fallback 到任意座位并提示。
- 支付校验：pay_amount 不匹配 -> 报错不写 booking。
- 改签改舱：修改日期/舱位/人数，触发差价补退。

## Taxi 交互场景（用于验证多步工具链）

- 班次限制：司机休息日不可预约，必须换车或改日。
- 容量不足：人数超载 -> 换车型或换车辆。
- 费用核验：pay_amount 不匹配估价 -> 报错不写 booking。

## Hospital/Police 查询场景

- 按部门/名称查询并返回地址、电话、邮编。

## Geo 场景（跨域耦合）

- 附近筛选：先用 geo_nearby 找最近餐厅/酒店，再做可订校验。
- 距离约束：用 geo_distance 判断是否在半径内。

## 更多任务构造想法（Brainstorm）

- 酒店与餐厅时间耦合：先订酒店，再找步行距离最近且可预约的餐厅。
- 火车到站 + 酒店入住：列车到站过晚触发改订酒店日期或取消。
- 出租车班次限制：指定日期无班次 -> 只能改日或改路线。
- 预算约束：酒店/火车/出租车三段合计预算内，需多次试算与改订。
- 位置约束：要求“离某景点最近的餐厅”，通过 geo_nearby + restaurant_search 筛选。

## 可评测交互场景（DB/工具轨迹可判定）

### Restaurant（只看 DB/工具调用就能判定）

- 预订成功：调用 `restaurant_book` 后 `bookings` 新增，且 `table_inventory` 对应 slot 减 1。
- 满座失败：`restaurant_check_availability` 返回 `ok=false` 且 `reasons` 包含 `no_table_available`，不应产生 booking。
- 不接受预约：`accepts_reservations=no` 时，`restaurant_check_availability` 返回 `reservations_not_accepted`。
- 超出营业时间：`outside_open_hours`，不产生 booking。
- 改订成功：`restaurant_modify` 后 booking 的 date/time/slot/table_type 更新，库存回滚+重扣。
- 取消成功：`restaurant_cancel` 后 status=cancelled，库存回加。

### Hotel（只看 DB/工具调用就能判定）

- 预订成功：`hotel_book` 后 `bookings` 新增、`inventory` 扣减、`user.balance` 减少、`payment_history` 记录。
- 支付失败：`pay_amount != total_price` 报错，DB 不应变化。
- 余额不足：报错，DB 不应变化。
- 改订差价：`hotel_modify` 后 `payment_history` 新增正/负记录，`user.balance` 相应变化。
- 取消成功：`hotel_cancel` 后 status=cancelled，库存回加，余额退回。

### Attraction（只看 DB/工具调用就能判定）

- 预订成功：`attraction_book` 后 `bookings` 新增。
- 不可预约：`attraction_check_availability` 返回 `reservations_not_accepted` 或 `no_fee`，不产生 booking。

### Train（只看 DB/工具调用就能判定）

- 预订成功：`train_book` 后 `bookings` 新增，座位库存扣减，余额减少。
- 偏好不足：`train_check_seats` 返回 `preference_satisfied=false` 但 `ok=true`。
- 取消成功：`train_cancel` 后 status=cancelled，库存回加，余额退回。

### Taxi（只看 DB/工具调用就能判定）

- 预订成功：`taxi_request` 后 `bookings` 新增，余额减少。
- 班次失败：`taxi_search`/`taxi_request` 报错且不产生 booking。

### 工具轨迹约束（适合 action assertion）

- 预订前必须出现 `*_check_availability`，再出现 `*_book`。
- 改订/取消场景必须出现 `*_modify` 或 `*_cancel`。
