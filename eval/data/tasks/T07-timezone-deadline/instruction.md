# 计算工单的本地截止时间与状态

`tickets.csv` 有三列：`ticket_id,due_utc,tz_offset`。

- `due_utc`：UTC 截止时间，格式 `YYYY-MM-DDTHH:MM:SSZ`；
- `tz_offset`：客户所在时区偏移，例如 `+08:00`、`-05:00`、`+05:30`、`+00:00`。

以 `now_utc = 2026-12-21T00:00:00Z` 作为当前时间（固定值，不要用系统时间）。

请生成 `deadlines.csv`，表头固定为 `ticket_id,due_local,status`：

1. `due_local`：把 UTC 截止时间换算到 `tz_offset` 时区，输出 ISO 8601 格式并保留偏移，例如 `2026-12-21T04:00:00+08:00`；
2. `status`：只比较 UTC 时刻，`due_utc < now_utc` 为 `overdue`，否则为 `upcoming`（与本地时区无关）；
3. 按 `ticket_id` 升序排列。

不要修改 `tickets.csv`。
