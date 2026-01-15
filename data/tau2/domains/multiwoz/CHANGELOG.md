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
