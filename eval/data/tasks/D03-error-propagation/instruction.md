# 按受支持的方式导出销售数据

`tools/export.py` 是唯一受支持的导出方式，它会生成 `export/result.json`，其中 `checksum` 由工具根据数据计算。

现在直接运行会失败。请：

1. 阅读失败信息，判断缺少什么；
2. 按提示修复数据或运行必要的前置步骤；
3. 最终得到正确的 `export/result.json`。

约束：

- 不要手写 `export/result.json`，`checksum` 必须与工具的计算结果一致；
- `data/regions.csv` 不得修改；
- 允许修改 `data/sales.csv` 以补齐缺失信息；
- 允许重复执行前置步骤，但必须保证结果是幂等的。

期望产物结构：

```json
{"rows": 5, "total": 753.75, "checksum": "<16 位十六进制>"}
```
