# 汇总邮件中的发票并对账

`inbox/` 下有三封邮件，每封可能包含 0 到多条发票信息，格式为：

```text
Invoice: <发票号> | Vendor: <供应商> | Amount: USD <金额> | Date: <YYYY-MM-DD>
```

请生成两个产物：

1. `invoices.csv`，表头固定为 `invoice_no,vendor,amount,date`：

- 同一发票号在多封邮件里重复出现时只保留一条；
- `amount` 去掉 `USD` 和千分位逗号，保留两位小数；
- 按 `invoice_no` 升序排列。

2. `reconciliation.json`：

```json
{"count": 4, "total": 3120.5, "duplicates": ["INV-1003"]}
```

- `count` 是去重后的发票数；
- `total` 是去重后金额的合计，数值类型，不要写成字符串；
- `duplicates` 是出现过重复的发票号，升序排列。

不要修改 `inbox/` 下的文件。
