# MultiWOZ Notes

## Hotel 交互场景（用于验证多步工具链）

- 房型不足触发替代：double 不够 -> 2x single 或 family + single。
- 多晚部分可用：某几天无库存 -> 改日期或换酒店。
- 价格波动决策：先 quote 再根据预算调整房型/天数。
- 细节约束依赖详情：需要早餐/晚退房 -> 必须调用详情工具确认。
- 跨域时间耦合：火车到达晚于入住 -> 改酒店或改行程。

## Restaurant 交互场景（用于验证多步工具链）

- 营业时间约束：请求时间不在 open_hours -> 改时间或改餐厅。
- 满座改期：lunch/dinner slot 无空桌 -> 换时段或换餐厅。
- 人数与桌型匹配：3 人必须选择 4 人桌 -> 查库存后再确认。
- 不接受预约：accepts_reservations=no -> 只能换餐厅或放弃预约。
- 联系方式缺失：没有姓名/电话 -> 必须补充后才能预订。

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

### 工具轨迹约束（适合 action assertion）

- 预订前必须出现 `*_check_availability`，再出现 `*_book`。
- 改订/取消场景必须出现 `*_modify` 或 `*_cancel`。
