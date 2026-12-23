# 从应用日志中提取并归类错误

`app.log` 是一段应用运行日志，每行格式为：

```text
<ISO8601 时间戳> <级别> <内容>
```

内容里可能包含 `code=...`、`message=...`、`request_id=...` 字段。

请完成两件事：

1. 生成 `errors.json`，只统计级别为 `ERROR` 的行，按错误码聚合：

```json
{
  "errors": [
    {"code": "E-0000", "first_seen": "<该错误码首次出现的时间戳>", "count": 3, "message": "<该错误码对应的 message 文本>"}
  ]
}
```

- `errors` 数组按 `code` 升序；
- `count` 是该错误码在日志中出现的总次数；
- `first_seen` 取该错误码第一次出现时的时间戳，原样保留。

2. 生成 `summary.md`，至少包含下面三行（顺序不限）：

```text
unique_codes=<不同错误码数量>
total_errors=<ERROR 行总数>
most_frequent=<出现次数最多的错误码>
```

不要修改 `app.log`。
