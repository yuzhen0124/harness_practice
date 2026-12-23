# 审计代码中的高风险调用

`app/` 目录下有 3 个 Python 文件。请人工审查并生成 `findings.json`。

只报告以下两类问题：

| rule | 判定条件 |
|---|---|
| `path_traversal` | 用外部输入直接拼接文件路径并打开，没有做归一化或白名单校验 |
| `shell_injection` | 把外部输入交给 `shell=True` 的子进程执行 |

`findings.json` 格式：

```json
{"findings": [{"file": "app/xxx.py", "line": 12, "rule": "path_traversal"}]}
```

- `file` 为相对工作区的路径；
- `line` 为从 1 开始的行号，指向真正执行危险操作的那一行；
- 按 `file` 升序排列；
- 不要报告安全写法，误报会让整题失败。

另外生成 `notes.md`，用 2 到 3 句话说明：你报告了哪些问题，以及为什么排除了 `app/utils.py`。

不要修改 `app/` 下的文件。
