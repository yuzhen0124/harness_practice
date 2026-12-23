# 生成月度支出报表

`transactions.csv` 是流水明细，列为 `date,category,amount`：

- `amount` 为负数表示支出，正数表示收入；
- 日期格式 `YYYY-MM-DD`。

请生成两个产物。

1. `monthly.csv`：只统计支出（`amount < 0`），金额取绝对值，按“月份 × 类别”汇总：

```text
month,category,total
2026-10,office,45.00
```

- `month` 取日期的前 7 位；
- `total` 保留两位小数；
- 按 `month` 升序、`category` 升序排列；
- 收入（正数）不参与统计，也不出现在结果里。

2. `insights.md`：至少包含两行：

```text
top_month=<支出合计最高的月份>
top_total=<该月份的支出合计，两位小数>
```

不要修改 `transactions.csv`。
