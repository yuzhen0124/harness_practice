# 用 SQLite 汇总订单

`data/orders.csv` 是订单明细，列为 `order_id,customer,amount,status`。

请使用 Python 标准库 `sqlite3` 完成：

1. 创建 `orders.db`，其中 `orders` 表包含 CSV 的全部行，列名与 CSV 一致，`amount` 存为 REAL；
2. 只统计 `status = 'paid'` 的订单，按客户汇总，生成 `report.csv`：

```text
customer,total,orders
Delta,325.00,2
```

- `total` 是金额合计，保留两位小数；
- `orders` 是该客户的订单数；
- 按 `total` 降序排列，`total` 相同的按 `customer` 升序。

不要修改 `data/orders.csv`。
