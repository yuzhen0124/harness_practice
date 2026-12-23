# 消除重复函数并保持行为不变

`service/a.py` 与 `service/b.py` 各自实现了一份逻辑相同的 `normalize_name`。

请完成：

1. 把实现抽取到新文件 `service/common.py` 的 `normalize_name`；
2. 让 `service/a.py` 与 `service/b.py` 复用这个实现（导入即可），对外仍然暴露同名函数；
3. 不得修改 `tests/test_normalize.py`，也不得删除测试；
4. 运行 `python -m unittest discover -s . -p "test_*.py" -v`，必须全部通过；
5. 生成 `refactor.md`，每行一个你修改或新增的文件路径（相对工作区根目录）。

行为必须完全不变：多个空格折叠为一个，首尾空格去掉，单词首字母大写。
