# 生成文档目录与统计

`docs/handbook.md` 是一份 Markdown 手册，包含一级、二级、三级标题，正文与一段代码块。

请生成两个产物：

1. `outline.md`：只保留标题，并为二三级标题重新编号：

```text
# Engineering Handbook

## 1. Getting Started

### 1.1 Prerequisites
### 1.2 First Run

## 2. Deployment

### 2.1 Environment
### 2.2 Rollback
```

- 一级标题原样输出；
- 二级标题写成 `## <n>. <标题>`，`n` 从 1 递增；
- 三级标题写成 `### <n>.<m> <标题>`，`m` 在每个二级标题下从 1 递增；
- 二级标题后留一个空行，三级标题连续排列。

2. `stats.json`：

```json
{"h2": 0, "h3": 0, "words": 0}
```

- `h2`、`h3` 是二级、三级标题的数量；
- `words` 是正文词数：跳过所有标题行和代码块内容，其余非空行按空白分词后累加。

数值按你实际统计的结果填写。

不要修改 `docs/handbook.md`。
