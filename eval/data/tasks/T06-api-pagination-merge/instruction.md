# 合并分页接口结果

`api/` 下有三份分页响应，每份结构为：

```json
{"page": 1, "items": [{"id": 1, "name": "Aurora", "updated_at": "2026-11-01T10:00:00Z", "score": 88, "page": 1}]}
```

分页之间可能有重复的 `id`（接口按更新时间滚动返回）。请生成 `merged.json`：

```json
{"total": 8, "items": [{"id": 3, "name": "Comet", "updated_at": "2026-11-03T08:00:00Z", "score": 95}]}
```

规则：

1. 按 `id` 去重，保留 `updated_at` 最新的那条记录（整条替换，不是字段合并）；
2. 输出记录只保留 `id`、`name`、`updated_at`、`score` 四个字段，去掉分页来源字段；
3. `items` 按 `score` 从高到低排序，`score` 相同时按 `id` 升序；
4. `total` 是去重后的记录数。

不要修改 `api/` 下的文件。
