# 从提交记录生成变更日志

`git-log.txt` 是最近一版的提交记录，每行格式为：

```text
commit 0000 2026-12-10 feat(auth): add refresh token rotation
```

请生成 `CHANGELOG.md`，严格按下面的模板（版本号与日期固定）：

```text
# Changelog

## 1.2.0 - 2026-12-21

### Added

- **auth**: add refresh token rotation

### Changed

- **readme**: update quickstart

### Fixed

- **api**: handle empty payload
```

规则：

1. `feat` 归入 `Added`，`docs` 归入 `Changed`，`fix` 归入 `Fixed`；
2. `chore` 及其它类型整条忽略，不得出现在日志里；
3. 每组内按 scope 升序排序，scope 相同按描述升序；
4. 三个分组的顺序固定为 Added、Changed、Fixed；空组也要保留标题。

不要修改 `git-log.txt`。
