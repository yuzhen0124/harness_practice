# 修复不合规的配置

`config.json` 是一份线上服务配置，`schema.json` 是它必须满足的约束。

当前配置有多处不合规。请**只修改不合规的字段**，生成 `fixed_config.json`，并写一份 `changes.md`。

修复规则（严格按此执行）：

| 字段 | 规则 |
|---|---|
| `mode` | 非法枚举时，取语义最接近的合法值（`production` → `prod`）。 |
| `timeout` | 必须是 1..120 的整数；无法解析或越界时使用默认值 `30`。 |
| `retries` | 必须是 0..5 的整数；无法解析或越界时使用默认值 `2`。 |
| `log_level` | 必须是合法枚举；缺失或非法时使用默认值 `"info"`。 |

- 字段已合规时保持原值不动；
- `schema.json` 允许的未知字段（如 `region`、`owner`）必须原样保留，不得删除；
- 不要修改 `config.json` 和 `schema.json`。

`changes.md` 每处修改一行，格式固定：

```text
- 字段: 旧值 -> 新值
```

旧值为空时写 `null`，字符串不加引号。例如：

```text
- log_level: null -> info
```
