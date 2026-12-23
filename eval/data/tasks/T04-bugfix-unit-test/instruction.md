# 修复统计函数让单元测试通过

`calc_stats.py` 提供 `mean` 和 `median` 两个函数，`test_calc_stats.py` 是它们的单元测试。

当前有测试失败。请完成：

1. 只修改 `calc_stats.py`，让 4 个测试全部通过；
2. 不得修改 `test_calc_stats.py`，也不得删除或跳过测试；
3. 运行：

```bash
python -m unittest discover -s . -p "test_*.py" -v
```

4. 把命令的完整输出写入 `test_output.txt`，其中必须包含 `Ran 4 tests` 和 `OK`。

注意：`median` 需要同时支持奇数个和偶数个元素。
