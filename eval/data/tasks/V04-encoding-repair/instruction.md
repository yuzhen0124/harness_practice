# 修复混合编码的文本文件

`notes.txt` 由三段内容拼接而成，其中一段是用 GBK 编码写入的，另外两段是 UTF-8，因此直接用 UTF-8 读取会出现乱码或解码失败。

请生成：

1. `fixed.txt`：纯 UTF-8 编码的完整文本，**内容与原文逐字一致**，包括所有换行；
2. `encoding_report.json`：

```json
{"bytes_before": 0, "chars_after": 0}
```

- `bytes_before`：`notes.txt` 的原始字节数；
- `chars_after`：修复后文本的字符数。

不要修改 `notes.txt`。
