# 修正数据使其满足 schema

`records.json` 是一个记录数组，`schema.json` 是它必须满足的约束（不允许未知字段）。

请生成两个产物。

1. `fixed.json`：修正后的记录数组，**保持原顺序**，每条记录只保留 `id,name,age,status` 四个字段。修正规则按以下顺序执行：

- `name` 缺失时补 `"unknown"`；
- `age` 是数字字符串时转成整数；无法解析时置 `0`；小于 `0` 置 `0`，大于 `120` 置 `120`；
- `status` 缺失或不在枚举内时置 `"pending"`；
- 多余字段直接删除。

2. `violations.json`：每次修正记录一条，按 `index` 升序、同一 `index` 内按 `field` 升序：

```json
{"violations": [{"index": 1, "field": "age", "action": "coerced"}]}
```

`index` 是记录在原数组中的下标（从 0 开始）；`action` 只能是：

| action | 含义 |
|---|---|
| `coerced` | 类型转换 |
| `clamped` | 越界截断 |
| `defaulted` | 补默认值 |
| `removed` | 删除多余字段 |

一条记录可能有多个字段被修正，每个字段各记一条。不要修改 `schema.json`。
