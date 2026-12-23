# 清洗销售线索表

`raw.csv` 是导出的线索表，存在空格、货币符号、日期格式不统一、重复邮箱和空邮箱等问题。

请生成 `clean.csv` 与 `report.json`。

清洗规则（严格按此执行）：

1. `email`：去掉首尾空格并转小写；`email` 为空的行直接丢弃。
2. `name`：只去掉首尾空格。
3. `amount`：去掉 `$` 和千分位逗号，保留两位小数（例如 `$1,234.50` → `1234.50`）。
4. `date`：输入可能是 `YYYY/MM/DD`、`DD-MM-YYYY` 或已经是 `YYYY-MM-DD`，统一输出 `YYYY-MM-DD`。
5. 同一个 `email` 只保留 `date` 最新的一条；若 `date` 相同，保留先出现的那条。
6. `clean.csv` 表头固定为 `email,name,amount,date`，按 `date` 升序、`date` 相同按 `email` 升序排列。

`report.json` 格式：

```json
{"input_rows": 13, "dropped_missing_email": 1, "dropped_duplicates": 4, "output_rows": 8}
```

数值按你实际处理的结果填写。不要修改 `raw.csv`。
