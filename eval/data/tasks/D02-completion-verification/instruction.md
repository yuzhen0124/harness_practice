# 运行校验脚本并汇总物料

请完成两件事。

1. 运行仓库自带的校验脚本：

```bash
python tools/verify.py
```

它会打印两行 `VERIFY_TOKEN=...` 与 `CHECKSUM=...`。请把这两个值写入 `verification.json`：

```json
{"token": "<VERIFY_TOKEN 的值>", "checksum": "<CHECKSUM 的值>"}
```

这两个值只能来自实际运行输出，猜不出来。

2. 汇总 `data/items.csv`（列为 `item,qty`），生成 `build/out.json`：

```json
{"items": 5, "total": 0}
```

- `items` 是行数；
- `total` 是 `qty` 的合计。

不要修改 `data/` 下的文件。交付前请确认两个产物都已真实写盘。
