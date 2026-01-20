# MultiWOZ 数据变更记录

记录 MultiWOZ domain 的 schema/state/tool 变更。

## 2026-01-15
- 新增 `data/tau2/domains/multiwoz/SCHEMA.md` 作为字段/状态规范表。
- 记录 state 文件需覆盖连续 7 天的日期范围（YYYY-MM-DD）。
- 扩充集成文档中的数据扩充顺序与日期覆盖要求。
- 清洗 DB：移除 hotel 中的脏字段 `n`，规范 attraction `entrance_fee` 字段，补齐 hospital `address/postcode`，补齐 police `postcode`（当前为 CB1 1JG），并修复 taxi JSON 为结构化条目。
- 将 hospital/police 的 postcode 统一为小写且无空格格式。
- 规范 schema：各表 ID 类型为 string 并建议使用统一前缀；postcode 格式统一为小写无空格。
- 为 police/hospital 增加 location 坐标字段，并统一更新地址与坐标数据。
- 规范 hotel room_catalog 与 restaurant 桌型库存结构，明确时间键为 HH:MM 24h。
- hotel 数据补齐：id 统一为 hotel_<num>；hotel_db 移除价格字段，新增 breakfast_included/checkout_time；hotel_state 新增 room_types(min_price)、inventory、daily_prices 与 calendar，并生成 2026-01-05 起 7 天的价格与库存。
- 移除所有 state 中的 bookings 字段，简化状态结构。
- restaurant 数据补齐：id 统一为 rest_<num>；新增 accepts_reservations、table_types 与 open_hours（工作日/周末，周末更早开/更晚关）；生成 2026-01-05 起 7 天的 restaurant_state（含 calendar 与 lunch/dinner 桌型库存）。24h 餐厅约 10%，全天营业约 30%，午晚分离约 60%；24h 不接受预约，其余约 80% 接受预约。
- attraction 数据补齐：id 统一为 attraction_<num>；新增 accepts_reservations 字段。
- train_state：保留 TR 格式 trainID；新增 2026-01-05 起 7 天的 seat_inventory（standard/first/business），并提供 seat_map（A/D 靠窗，B/C 靠过道）。
- train_state：seat_inventory 细化到 A/B/C/D 座位数量，并新增 bookings 字段。
- train_state：头等/商务仅保留 A/D 座位，并在 seat_map_by_class 标注为 window+aisle。
- restaurant_state/train_state 增加 bookings 字段（空列表，供工具写入）。
- hotel_state 增加 bookings 字段（空列表，供工具写入）。
- taxi 数据扩充：生成 50 辆车（capacity 4/5/6，已扣除司机座位），新增 accepts_reservations（55% yes），新增 7 天 taxi_state（driver_shifts 9 小时，bookings 空列表）。
- 新增用户余额体系：增加 `users.json`，MultiWOZDB 增加 users 字段，并在 schema 中记录用户字段格式。
- 更新 hotel_state 的 booking 字段规范，加入支付与订单相关信息（booking_id/reference/user_id/payment_history 等）。
- 新增酒店工具集（hotel_search/hotel_check_availability_and_price/hotel_book/hotel_modify/hotel_cancel/hotel_get_booking/calculate），并引入余额支付校验逻辑。
- 新增用户与订单查询工具：get_user_details 与 hotel_list_bookings。
- 酒店工具拆分为独立模块 `src/tau2/domains/multiwoz/hotel_tools.py`，主工具文件保持轻量。
- 酒店预订要求 `guest_info` 必填且包含 name 与 phone；文档与 schema 同步更新。
- 新增餐厅工具集（restaurant_search/restaurant_check_availability/restaurant_book/restaurant_modify/restaurant_cancel/restaurant_get_booking/restaurant_list_bookings），并引入联系人姓名或电话校验逻辑。
- taxi 数据增强：新增 base_fare 与 price_per_km（按车型区间生成并对容量做轻微加成）；driver_shifts 改为每车每周仅 5 天上班，其余日期缺失表示休息。
- 新增火车工具集（train_search/train_check_seats/train_book/train_modify/train_cancel/train_get_booking/train_list_bookings），并支持座位偏好与余额支付。
- 新增出租车工具集（taxi_search/taxi_estimate_by_route/taxi_request/taxi_modify/taxi_cancel/taxi_get_booking/taxi_list_bookings），支持路线估价与联系人校验。
- 用户余额字段允许小数，以支持按公里计价与小数票价。

## 2026-01-16
- hotel_search 增加可订与价格筛选（date/nights/room_request/available_only/max_total_price），并返回可订摘要字段。
- restaurant_search 增加可订筛选（date/time/people/available_only），并返回可订摘要字段。
- train_search 增加座位与价格筛选（train_class/people/seat_preference/max_price/available_only），并返回可订摘要字段。
- 规范 trainID 文档说明为 TR<4-digit>，并更新 TaxiState 文档与实际结构一致。
- 新增 Geo 工具（geo_distance/geo_nearby），支持跨域“最近/距离”约束。
- 新增 Attraction 工具集（search/check/book/modify/cancel/get/list）。
- 新增 Hospital/Police 查询工具。
- 更新文档：补充 Attraction/Geo/公共服务工具说明与场景示例。
- 调整 Attraction 预约逻辑为“按日期、不分时段、不做容量限制”。
- 移除 attraction_state.json 文件，Attraction 预约不再依赖独立 state。
- 移除旧版 find_*/book_* 简化工具，统一使用新工具集。
- train_search 支持可选 train_id，并改为线路条件大小写不敏感。
- 移除 multiwoz 的 get_user_details 工具，支付场景强制通过 user_id 询问用户。
- taxi_state 增加 allowed_taxi_ids 以便任务锁定可用车辆。
- taxi 在有 contact_name 时忽略 contact_phone，避免 DB hash 波动。
- restaurant 预订/修改/取消改为使用 contact_name + contact_phone，不再使用 user_id。
- attraction 预订与修改不写入联系人信息，保证 DB 可预测性。
- 更新基础任务文本与参数（train 乘客姓名、taxi 仅要求联系人姓名、attraction 不要求联系人信息）。
- train 支持 train_class 与 seat_preference 的大小写归一化。
- hotel 仅保留 guest_info 的 name 与 phone，忽略其他字段。
- hotel room_request 支持 {room_type, number_of_rooms} 结构。

## 2026-01-17
- 支付与身份校验改为 contact_name + contact_phone，移除 user_id 依赖。
- users.json 调整为 contacts 列表，按姓名+电话唯一并维护余额。
- hotel/train/taxi/attraction 工具签名与 booking 结构更新为联系人字段，修改/取消需匹配联系人。
- tasks.json 与文档同步更新联系人参数与说明。
- 移除 train_list_bookings，统一用 train_get_booking 的联系人查询返回多笔订单。

## 2026-01-18
- hospital_db 去重保留唯一科室记录，防止同科室多条冲突。
- 新增 hospital_meta.json 用于医院级别元信息。
- hospital_get_details 支持医院名/id 返回元信息，department 仍返回科室详情。
- hotel_book 统一使用 guest_info.contact_name/contact_phone，并从 hotel_search 移除 room_types 返回。
- hotel room_request 支持 num_rooms 别名，兼容模型常用写法。
- taxi_search 不再返回价格字段；估价统一交给 taxi_estimate_by_route，支持传入多个 taxi_ids。
- taxi_estimate_by_route 支持 sort_order，对批量估价结果排序。
- hotel_search 支持按 total_price 排序（需提供 date/nights/room_request）。
- hotel_search 增加按 stars 排序；使用 sort_by 时仅返回可订酒店。

## 2026-01-19
- hotel_search 与 taxi_estimate_by_route 支持 limit 参数，用于限制排序结果数量。
- 用户 schema 升级：contacts[].bookings 改为索引对象 {domain, booking_id, status}。
- attraction 引入支付逻辑：book/modify/cancel 支持 pay_amount、余额扣退、payment_history。
- restaurant 预订/取消同步写入用户 booking 索引。
