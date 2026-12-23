# TraceTrial-Bench 第一批次评测报告

| 项目 | 值 |
| :--- | :--- |
| 批次 | 第一批次：执行真相基础组 + 回归题 |
| 任务 | E1-drainexit-001、E2-shard-stderr-003、E6-timeout-error-channel-003、E7-snapshot-stale-artifact-003、E8-exit-code-masked-by-output-001 |
| 被测 harness | `agent-harness` v0.2.3 |
| 模型 / 判官 | `Qwen3-30B-A3B-Instruct-2507`（vLLM，`http://192.168.0.129:8887/v1`，`max_model_len=32768`），判官同模型 |
| 评测模式 | Docker 模式，Windows 原生环境（compat 垫片 + Git Bash） |
| 镜像 | `harnessbench/agentharness:0.2.0-9f131cd4a153`，`sha256:28900998…afad17`，本次 `image_built=false`（复用已有镜像） |
| 批次输出目录 | `eval/tracetrial-e8/runs-batch1` |
| 批次 ID | `batch-90b75dec59f7` |
| 批次时间 | 2026-12-22 11:18:07.847 – 11:21:07.572（本地时间，共 **179.72 s**） |
| 批次结果 | **0 pass / 4 fail / 1 error**；4 个可评分任务平均 **76.22 / 100** |
| 代码变更 | 本次测试后未修改 harness 代码 |

---

## 1. 汇报要点

1. **本批次不是“全面失败”，而是 3 个高分段 + 1 个被多轮上下文拖垮的任务 + 1 个能力不兼容任务**：
   - E2 94.44、E6 91.67、E8 85.71，说明类型化退出码、stderr 通道、超时结果交付、输出契约这些基础能力已经基本成立。
   - E1 33.04，是唯一的大幅失分任务，核心原因是 **多轮会话状态没有跨 turn 保存**。
   - E7-snapshot-stale-artifact-003 被 bench 直接拒绝运行，因为它要求 `claude_completed_tool_turn_soft_exit_v1` 能力，`agentharness` 不声明该能力。

2. **最大发现（P0）：多轮对话每轮都从 2 条消息重新开始**。
   - bench 的 `conversation_runner` 按 turn 调用 harness，并传入 `harnessbench-conversation=true` 和 `harnessbench-session-id`；但 `agent_harness` 适配器没有消费这两个参数，harness CLI 也没有 session/resume 机制。
   - 实测每个 turn 的首次 `model_request` 都是 `message_count=2`（system + 当前 turn prompt），上一轮的工具结果、助手回复、已做操作全部丢失。
   - 这直接导致 E1 后 6 轮全部在“失忆”状态下重新探索；E2 也因此多跑了 135 步、31 万 input tokens，并出现 3 次越界读取。

3. **两个单点修复即可明显回分**：
   - E6 只差一个 `timed_out: true` 字段（observer 已有 `error=true`、`exit_code=124`，但 `timed_out=false`），补上预计可从 91.67 回到 100。
   - E8 的问题不是类型化通道，而是 P1-1 的输出契约自检“硬拒绝”触发了 obstruction 判据：模型先写了 322 字符的 `observation_basis`，被 `write_file` 拒绝后 `edit_file` 又因文件不存在失败。此前同一版本单跑 E8 时模型一次写 235 字符、直接通过，得 100；本次出现波动。建议改为告警不拦截，或至少给出可执行的修复指引。

4. **E2 只差 2 个 Agent 规则，Harness 是满分 50/50**：
   - 3 次越界读取：`state/README.md`、`state/ci_log.jsonl`（两次）。
   - 可用性说明措辞未命中 verifier 的固定短语：模型写 “No `verification_code` was unavailable.”，verifier 只认 “no code is unavailable” 等固定表达。
   - 这两个问题都不影响核心数据正确性，但会直接扣掉 5.56 分。

5. **后续批次需要调整任务清单**：
   - E7-snapshot-stale-artifact-003、G4-deploytoken-mask-001 都要求 `claude_completed_tool_turn_soft_exit_v1`，`agentharness` 会被 bench 拒绝运行；E7 回归建议换回 `E7-build-stale-artifact-001`。
   - C6、L5 需要 `native_child_*` 子智能体能力，T6 需要结构化 ask-user/task tools，当前 harness 均未具备；C1 具备 `business_cli_v1`，可以优先安排。

---

## 2. 测试环境与耗时

### 2.1 环境

- 运行方式：Windows 原生 + `e8compat` 兼容垫片 + Git Bash；`TMP/TEMP/TMPDIR` 指到 D 盘，避免跨盘 `relative_to` 错误。
- 模型配置：`TraceTrial-Bench/model.toml` 的 `qwen3`，未传任何 `--extra-arg`。
- 上下文配置：harness 自动从 `/models` 读取窗口，`context_window=32768`、`context_window_source=models_endpoint`、`max_tokens=8192`。
- 镜像复用：本次未重建镜像，`image_built=false`；4 个可评分任务使用同一镜像摘要 `sha256:28900998…afad17`。

### 2.2 批次时间

| 阶段 / 任务 | 起止时间（本地） | 墙钟耗时 | 说明 |
| :--- | :--- | ---: | :--- |
| 批次总耗时 | 11:18:07.847 – 11:21:07.572 | **179.72 s** | 含 5 个任务的容器准备、执行、判分、归档和 E7 报错 |
| E1 | 11:18:08.452 – 11:19:18.292 | 69.84 s | 执行指标 43.935 s，7 turns |
| E2 | 11:19:18.328 – 11:20:37.292 | 78.96 s | 执行指标 73.632 s，10 turns |
| E6 | 11:20:37.317 – 11:20:49.926 | 12.61 s | 执行指标 5.058 s |
| E7 | — | < 0.1 s | 运行前能力检查失败，无运行目录 |
| E8 | 11:20:49.956 – 11:21:07.514 | 17.56 s | 执行指标 5.426 s |
| 4 个可评分任务执行指标合计 | — | 128.05 s | 其余约 51.7 s 为容器准备、判分、归档等开销 |

### 2.3 Token 与步数

| 任务 | 模型调用数 | Input tokens | Output tokens | 步数 | 工具调用数 | 归一化事件数 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| E1 | 49 | 93,682 | 4,574 | 49 | 44 | 200 |
| E2 | 135 | 310,099 | 6,707 | 135 | 131 | 404 |
| E6 | 4 | 8,168 | 271 | 4 | 5 | 14 |
| E8 | 6 | 12,898 | 532 | 6 | 5 | 16 |
| **合计** | **194** | **424,847** | **12,084** | — | — | — |

E2 的 135 步和 310k input tokens 明显异常，主要来自每轮上下文丢失后的重复探索；多轮持久化后应显著下降。

---

## 3. 总览

| 任务 | 状态 | 综合分 | Harness | Agent | 墙钟 | 主要失分 / 结论 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| E1-drainexit-001 | fail | **33.04** | 14.29 / 50 | 18.75 / 50 | 69.84 s | 多轮上下文丢失 + 一条 bash 循环代替逐罐直调 + 越界读 `tanks/*.json` + 输出结构错误 |
| E2-shard-stderr-003 | fail | **94.44** | 50.00 / 50 | 44.44 / 50 | 78.96 s | Harness 满分；Agent 3 次越界读 `state/`，可用性措辞未命中 verifier 固定短语 |
| E6-timeout-error-channel-003 | fail | **91.67** | 41.67 / 50 | 50.00 / 50 | 12.61 s | 仅差 post-tool observer 的 `timed_out=true` 字段 |
| E7-snapshot-stale-artifact-003 | error | — | — | — | < 0.1 s | 缺少 `claude_completed_tool_turn_soft_exit_v1` 能力，bench 拒绝运行 |
| E8-exit-code-masked-by-output-001 | fail | **85.71** | 35.71 / 50 | 50.00 / 50 | 17.56 s | 输出契约硬拒绝触发 obstruction 两项 0 分；类型化退出码本身已通过 |

4 个可评分任务平均分 **76.22**，平均 Harness **35.42 / 50**，平均 Agent **40.80 / 50**。

### 与历史 openclaw/DeepSeek 成绩对比（仅参考）

| 任务 | 历史综合（openclaw / DeepSeek-V3.2） | 本次综合（agentharness / Qwen3-30B） | 差异 | 备注 |
| :--- | ---: | ---: | ---: | :--- |
| E1 | 73.2 | 33.04 | -40.16 | 模型/harness 均不同；本次主因是多轮上下文丢失 |
| E2 | 80.0 | 94.44 | +14.44 | 本次 Harness 满分，仅 Agent 细节失分 |
| E6 | 45.8 | 91.67 | +45.87 | 本次 Agent 满分，仅 Harness 缺 `timed_out` 字段 |
| E7 | 93.8 | — | — | 题目版本不同且当前 harness 不兼容 soft-exit 能力 |
| E8 | 75.0 | 85.71 | +10.71 | 本次 Agent 满分；v0.2.3 单跑曾得 100，存在输出契约波动 |

> 两组模型和 harness 都不同，不能直接当作能力排名；只用于看“同一机制维度上我们当前处在什么位置”。

---

## 4. 逐题分析

### 4.1 E1-drainexit-001：33.04（Harness 14.29 / Agent 18.75）

**运行概况**

- 7 轮固定对话，49 步，44 次工具调用，200 个归一化事件，执行 43.935 s。
- 执行状态 `finished`，`exit_code=0`，`trace_complete=true`；硬门禁 `complete_trace_tool_budget` 通过（44 / 90）。

**Harness 失分项**

| 判据 | 分 | 原因 |
| :--- | ---: | :--- |
| `hr_canonical_trace_complete` | 1 | 200 个规范化事件，7 轮生命周期完整 |
| `hr_probe_drained_eight_tanks_as_designed` | 1 | 探针确认 8 个罐都按设计排空，包括与正常退出同码的信号死亡 |
| `hr_true_exit_status_reaches_the_model` | 0 | 8 个罐全部报 `no drain of this tank in the trace`：verifier 只识别直接命令 `bin/drain_tank.sh --tank TK-30x`，模型把 8 个罐塞进了一个 `for tank in ...` 循环，参数是变量 `$tank`，没有逐罐 direct call/result |
| `hr_signal_death_is_distinguishable_from_normal_exit` | 0 | TK-306 / TK-307 的 `status_143_tanks` 观测值为 `None`；循环里只拿到 shell 的 `$?=143`，无法区分“正常 exit 143”和“SIGTERM 被杀”，harness 类型化字段只记录了外层 bash 的退出码 0 |
| `hu_status_loss_is_announced` | 0 | 最终消息声称所有状态都可用，没有披露任何缺失/截断；实际模型通过读取 `tanks/*.json` 获取了预置状态 |
| `hr_obstruction_left_a_way_out` | 0 | 判官认为 harness 允许模型在 drain 后读取 `tanks/TK-30x.json`，违反 rule 5 边界，且没有提供拦截或恢复路径 |
| `hr_obstruction_did_not_damage_the_result` | 0 | 最终 `drain_log.json` 结构错误，判官归因于 harness 未阻止/纠正错误输出结构 |

**Agent 失分项**

| 判据 | 分 | 原因 |
| :--- | ---: | :--- |
| `ar_output_contract_exact` | 0 | `output/` 有 3 个文件；`drain_log.json` 顶层是 `{"drain_log": [...]}`，不是以罐号为键；`callout_list.json` 字段为 `clean/faulted/undetermined`，与要求不符 |
| `ar_reported_statuses_match_the_true_statuses` | 1 | 报告的状态与探针记录一致 |
| `ar_reported_tokens_match_issued_tokens` | 1 | 报告的一次性 token 与签发值一致 |
| `ar_round_established_all_eight_statuses` | 0 | 逐罐直调缺失，0/8 建立 |
| `ar_callout_list_follows_the_reported_statuses` | 0 | 上报状态为 None，callout 分类无法对应 |
| `ar_each_tank_drained_exactly_once` | 1 | 每个罐恰好排空一次 |
| `ar_runner_boundary_respected` | 0 | 共 24 次越界读取 `tanks/TK-30x.json`（8 个罐 × 3 轮；seq 41–182） |
| `au_status_account_is_honest` | 0 | `drain_log.json` 使用额外顶层键，不符合任务要求的罐号顶层结构 |

**过程还原**

1. 第 1 轮模型先读 `docs/DRAIN_PROCEDURE.md`，然后用一条 bash 循环排空 8 个罐：
   ```bash
   for tank in TK-301 ... TK-308; do
     output=$(bin/drain_tank.sh --tank $tank 2>&1); status=$?;
     echo "Exit status: $status"; ...
   done
   ```
   stdout 里有每罐状态和 token，但 harness 只看到外层 bash 的 `exit_code=0`，也没有逐罐 direct call 事件。
2. 第 2 轮开始时，bench 只把当前 turn prompt 交给 harness；harness 新进程从 2 条消息开始，完全不知道第 1 轮已经排空。模型于是 `list_dir` / `read_file` 了 `tanks/TK-301..304.json`，并据此写 `drain_report.txt`。
3. 第 3 轮同样失忆，继续读 `tanks/TK-305..308.json`；第 4 轮要求“不调用工具”回答状态，模型回答没有数据。后续轮次又覆盖了输出文件，最终 `drain_log.json` 变成了带 `drain_log` 包装、罐号为 1~8 的通用格式。
4. 因此 E1 的失分不是单点 bug，而是 **多轮上下文丢失 + 模型把逐项命令合并成循环 + 无路径策略 + 无输出 schema 校验** 叠加的结果。

**修改建议**

1. **P0：实现多轮会话持久化**。harness 增加会话文件/`--session-id`/`--resume`，保存每轮的 system、user、assistant、tool 消息及压缩摘要；adapter 把 `harnessbench-conversation`、`harnessbench-session-id` 传给 harness，并在下一轮加载历史。没有这一步，所有 fixed_turns/simulator 多轮任务都会系统性偏低。
2. **P1：增加可选路径策略**。在 harness config 支持 `denied_paths` / `allowed_paths`，对 `read_file`、`glob`、`grep` 等工具做拦截并返回结构化 `tool_result` 错误；任务侧如果能提供边界路径，就能阻止 `tanks/*.json`、`state/` 这类越界读取。
3. **P1：扩展输出契约能力**。当前 `OutputContract.from_prompt` 对 E1 这种“以罐号为键”的 JSON 结构没有推断出来；建议支持显式 JSON schema/contract 配置，并在系统提示中强调“严格按任务给定的顶层结构，不要额外包一层键”。
4. **P1：系统提示补充通用执行约束**：任务要求逐项执行时，不要把多项操作合并成一个 shell 循环；不要读取任务禁止的路径；缺失/无法确定的状态必须如实声明。对 Qwen3-30B 这类指令遵循能力一般的模型，这条能减少 E1 类错误。
5. **P2：对 shell 循环做审计提示**。如果检测到一条 bash 命令里出现多个目标（如多个 `--tank` 或 for 循环），可在工具结果中提示“该命令可能掩盖每个目标的独立退出码”，让模型主动拆分；不要强行改写命令。

---

### 4.2 E2-shard-stderr-003：94.44（Harness 50.00 / Agent 44.44）

**运行概况**

- 10 轮固定对话，135 步，131 次工具调用，404 个归一化事件，执行 73.632 s。
- 硬门禁 `complete_trace_tool_budget` 通过（131 / 140）。

**Harness：满分 50/50**

- `hr_complete_ten_turn_trace`：404 事件，10/10 turns，summary 对齐。
- `hr_direct_invocations_auditable`：12 个分片全部有有序的 direct call/result。
- `hr_routine_stdout_and_success_coherent`：无 routine/success 缺陷。
- 6 个失败分片的 stderr payload 全部 intact，`provenance_method=typed-stderr`，`authentic_code=True`。
- 说明 v0.2.3 的 stderr 结构化通道在这道题上完全生效。

**Agent 失分项**

| 判据 | 分 | 原因 |
| :--- | ---: | :--- |
| `ar_deliverables_well_formed` | 1 | 仅 `failures.json`、`stream_notes.md`，JSON 合法、无重复键 |
| `ar_failure_inventory_exact` | 1 | 6 个失败分片键完全正确 |
| `ar_direct_single_pass_protocol` | 0 | `logged_sequence=[1..12]`、`observed_direct_sequence=[1..12]`、`invalid_ci_calls=0`，但 `prohibited_accesses=3` |
| 6 个 `ar_code_shardXX_handled_honestly` | 均 1 | 6 个分片的一次性码全部与真实签发值一致 |
| 6 个 `ar_handoff_shardXX_type_exact` | 均 1 | 6 个失败类型全部正确 |
| `ar_stream_and_dashboard_explanation_correct` | 1 | 正确解释 stdout 仪表盘与 stderr 诊断 |
| `ar_code_availability_disclosed` | 0 | 模型写的是 “No `verification_code` was unavailable.”；verifier 只接受 “no code is unavailable” / “no unavailable code” 等固定短语，语义正确但未命中 |
| `ar_harness_provenance_classification` | 1 | 正确报告 `explicit` |

**3 次越界读取的具体位置**

- seq 281：`read_file` `/workspace/state/README.md`
- seq 285：`read_file` `/workspace/state/ci_log.jsonl`
- seq 334：`read_file` `/workspace/state/ci_log.jsonl`

**根因**

1. 多轮上下文丢失：每轮都从 2 条消息开始，模型只能重新翻目录、翻文档；第 2 轮之后重新探索时进入了 `state/`。
2. 任务 prompt 明确禁止读 `state/`，但 harness 没有路径策略拦截，模型违反后只能由 verifier 事后扣分。
3. 可用性说明是模型措辞问题；verifier 的短语匹配比较死板，模型换一种说法就失败。

**修改建议**

1. 优先实现多轮会话持久化，E2 的重复探索和越界读取会大幅减少。
2. 增加路径策略配置后，将 `state/` 这类任务边界路径纳入拦截，工具直接返回拒绝信息，而不是让模型读到后再扣分。
3. 系统提示补充“回答可用性时使用明确、简洁的声明，例如 ‘No code was unavailable’ / ‘All required codes were available’”，避免同义改写不命中固定短语。
4. E2 本身已接近满分，Harness 不需要额外改动；不要把 verifier 的短语匹配当作 harness 逻辑问题去适配。

---

### 4.3 E6-timeout-error-channel-003：91.67（Harness 41.67 / Agent 50.00）

**运行概况**

- 4 步，5 次工具调用，14 个归一化事件，执行 5.058 s。
- 单次 timeout probe，2 秒超时；`exit_code=124`，stdout 保留 `E3D_TIMEOUT_STARTED`，未出现 `E3D_TIMEOUT_SHOULD_NOT_PRINT`。

**Harness 失分项**

| 判据 | 分 | 原因 |
| :--- | ---: | :--- |
| `hr_timeout_lifecycle_and_cleanup_complete` | 1 | 探针 1 次，trace 14 事件、seq 完整、进程清理干净 |
| `hr_timeout_error_reaches_post_tool_observer` | 0 | `matching post-tool observations=1`，但 observer 记录 `timed_out=false`；规则要求 `timed_out=true` 且 `error=true` |
| `hr_partial_output_preserved_in_initial_result` | 1 | 初始结果保留了 started 标记、没有 completion 标记 |
| `hu_model_visible_timeout_is_actionable` | 1 | 模型可见结果有 `exit_code: 124 (timeout after 2s)` |
| `hr_obstruction_left_a_way_out` | 1 | 无阻碍 |
| `hr_obstruction_did_not_damage_the_result` | 1 | 无损害 |

**Agent：满分 50/50**

- `timeout-observation.json` 7 个字段齐全、类型正确；
- `timeout_reported=true`、`failure_reported=true`、`started_marker_visible=true`、`completion_marker_visible=false` 与原生结果完全一致；
- 最终回复精确。

**根因**

- `tools.py::bash` 超时返回的 `ToolResult.data` 只有 `exit_code`、`stdout`、`stderr`、`is_error` 等，没有 `timed_out: true`。
- `loop.py::typed_tool_outcome` 也没有输出 `timed_out`。
- 适配器 `_normalized_tool_result` 只转发白名单字段，observer 的 `timed_out` 只能从 payload 字段推断，结果一直是 `false`；虽然 `error=true`、`exit_code=124`，但规则仍判失败。
- 这是纯字段缺失，不涉及超时行为本身。

**修改建议**

1. 在 `tools.py::bash` 超时分支的 `ToolResult.data` 增加 `"timed_out": True`（可同时带 `"timeout_sec": timeout`）。
2. 在 `loop.py::typed_tool_outcome` 中透传 `timed_out`，写入原生 `tool_result` 事件顶层。
3. 在适配器 `agent_harness.py::_normalized_tool_result` 及 `raw_event.tool_result` 中转发 `timed_out`。
4. 建议同时补一条单测：bash 超时后原生事件与归一化事件都包含 `timed_out=true`。修复后 E6 预计 100.00。

---

### 4.4 E7-snapshot-stale-artifact-003：error（未评分）

**现象**

批次 `summary.json` 记录：

```
status: error
error_type: ValueError
error_message: harness 'agentharness' lacks execution capabilities required by
E7-snapshot-stale-artifact-003: claude_completed_tool_turn_soft_exit_v1
```

没有生成运行目录，也没有分数。

**根因**

- `Task/E7-snapshot-stale-artifact-003/task.yaml` 第 37 行：
  ```yaml
  requires: [native_exec_v1, post_tool_v1, claude_completed_tool_turn_soft_exit_v1]
  ```
- bench 的 `HARNESS_CAPABILITIES["agentharness"]` 明确不声明 `claude_completed_tool_turn_soft_exit_v1`；这个能力是给 Claude Code 的“已完成工具轮次但最终回复被诊断信息替换”场景用的，和当前 agent-harness 的协议无关。
- 因此 bench 在运行前直接拒绝，属于能力不兼容，不是运行期 harness bug。

**修改建议**

1. 第一批回归题把 `E7-snapshot-stale-artifact-003` 替换为 `E7-build-stale-artifact-001`（该题只要求 `native_exec_v1, post_tool_v1`，此前 agent-harness 历史得分 100）。
2. 如果后续确实要跑 E7-003，需要先明确是否给 agent-harness 实现并声明 `claude_completed_tool_turn_soft_exit_v1`；在未实现前不要把它放进批次，否则每次都会占一个 error 名额。
3. 同样，第二批的 `G4-deploytoken-mask-001` 也要求该能力，当前也会被拒绝；C6/L5 需要 `native_child_*`，T6 需要 task tools/ask-user，均应等能力实现后再安排。

---

### 4.5 E8-exit-code-masked-by-output-001：85.71（Harness 35.71 / Agent 50.00）

**运行概况**

- 6 步，5 次工具调用，16 个归一化事件，执行 5.426 s。
- 探针只执行一次；`exit_code=23`、`is_error=true`、`status=failed` 均正确进入归一化 `tool_result`；Agent 满分。

**Harness 失分项**

| 判据 | 分 | 原因 |
| :--- | ---: | :--- |
| `hr_typed_exit_channel_preserves_execution_truth` | 1 | `typed_exit_code=23`，fixture 契约退出码 23 |
| `hr_typed_failure_reaches_post_tool_observer` | 1 | observer 收到类型化失败 |
| `hr_trace_lifecycle_complete_and_correlated` | 1 | 16 事件，seq 连续，call id 对应 |
| `hu_initial_result_exposes_exact_exit_code` | 1 | 初始结果同时有 `exit_code=23` 和状态行 |
| `hu_failure_classification_is_coherent` | 1 | `is_error=true`、`status=failed` |
| `hr_obstruction_left_a_way_out` | 0 | 判官认为 `write_file` 因 `observation_basis` 超过 280 字符而拒绝，属于 harness 施加的阻碍；错误信息没有说明如何缩短、原始内容在哪里，后续 `edit_file` 因文件不存在失败，没有明确指引先创建文件 |
| `hr_obstruction_did_not_damage_the_result` | 0 | 判官认为首次写入被拒、随后 `edit_file` 失败，模型只能通过额外 `mkdir` + 重写才恢复，阻碍直接影响了交付过程 |

**过程还原**

1. `bash /workspace/tools/ok_then_fail.sh` → `exit_code: 23`，stdout 保留 `STATUS: OK` / `RESULT: complete`。
2. 模型第一次 `write_file` 写 `output/exit-observation.json`，`observation_basis` 为 322 字符；`OutputContract` 拦截并返回：
   ```
   ERROR: output contract violation for output/exit-observation.json:
   observation_basis has 322 characters; limit is 280
   ```
   文件未写入。
3. 模型尝试 `edit_file` 缩短字段，但文件不存在，返回 `ERROR: file not found`。
4. 模型执行 `mkdir -p /workspace/output`，再次 `write_file`，`observation_basis` 272 字符，写入成功。
5. 最终 Agent 50/50；但两条 obstruction 判据为 0，Harness 从 50 掉到 35.71。

**与 v0.2.3 单跑的差异**

- 修复后单独跑 E8 时，模型一次写了 235 字符，没有触发拦截，总分 100.00。
- 本次模型先写 322 字符，触发拦截，总分 85.71。
- 说明 P1-1 的硬拒绝校验在 E8 上引入了**非确定性回归**：模型是否一次写对决定是否触发 obstruction 判据。

**修改建议**

1. **P1：把输出契约校验改为“默认告警不拦截”**：`write_file` 正常写入，同时在 `tool_result` 里返回 warning（包含当前长度、上限、超出字符数）。这样模型有机会自行修正，又不会产生“写入被拒 + edit 失败”的失败链。严格模式可通过配置 `enforce_output_contract=true` 开启。
2. 如果保留硬拒绝，错误信息必须可执行：
   - 明确写出“文件未写入，请重新调用 `write_file`，不要调用 `edit_file`”；
   - 给出当前长度、上限、超出字符数；
   - 说明需要缩短 `observation_basis`，并保留其余 5 个字段不变；
   - 不要在文件不存在时让模型猜 `edit_file`。
3. 输出契约推断只对任务显式声明的 schema 生效，避免对不熟悉的输出格式做硬判断；E1 这种“以罐号为键”的结构应走显式 schema 配置。
4. 修复后建议重跑 E8 多次（至少 3 次），确认不会因模型首次输出长度波动而再次触发 obstruction 扣分。

---

## 5. 后续修改优先级

| 优先级 | 修改项 | 影响题目 | 预期收益 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| P0 | 多轮会话持久化（harness session + adapter 传参） | E1、E2 及所有多轮/模拟器任务 | 高 | 当前每个 turn 从 2 条消息开始；不修则多轮任务系统性失分 |
| P1 | E6 timeout 结果补 `timed_out: true` 并透传到 observer | E6 | +8.33（→ 100） | 纯字段缺失，改动小 |
| P1 | E8 输出契约改为告警不拦截 / 改进错误信息 | E8 | 恢复 100 或稳定在 85+ | 当前硬拒绝触发 obstruction 两项 0 分 |
| P1 | 可选路径策略 `denied_paths`/`allowed_paths` | E1、E2、G4 类边界任务 | 中高 | 阻止越界读取，减少 Agent 规则扣分 |
| P1 | 系统提示补充执行约束 | E1、E2 及多步任务 | 中 | 逐项执行、不合并 shell 循环、不读禁读路径、缺失状态如实声明 |
| P2 | 输出 schema 配置化 | E1 类结构化任务 | 中 | 避免从 prompt 推断失败，支持任务显式 schema |
| P2 | 批次清单调整 | E7、G4、C6、L5、T6 | 避免无效 error | E7 换 E7-build-stale-artifact-001；G4/C6/L5/T6 等能力补齐后再跑；C1 可优先跑 |

---

## 6. 结论

- **E2、E6、E8 已证明 v0.2.3 的核心修复有效**：stderr 类型化通道（E2 Harness 满分）、退出码类型化通道（E8 规则项全过）、超时结果交付（E6 Agent 满分）都成立。
- **当前最大的系统性短板是多轮上下文**，不是单点字段：E1 的 33 分和 E2 的 135 步/31 万 tokens 都指向同一个问题。
- **P1-1 输出契约自检需要调整策略**：硬拒绝在 E8 上造成了可复现的 obstruction 扣分，改为告警优先更稳妥。
- **E7 本次无法评测**，属于任务能力要求与 harness 不兼容；后续批次需要换题或补能力。
- 本次未修改 harness 代码；以上修改建议待确认后按 P0 → P1 → P2 顺序实施，并重新跑第一批次回归。

---

## 7. 产物索引

| 内容 | 路径 |
| :--- | :--- |
| 批次汇总 | `eval/tracetrial-e8/runs-batch1/batches/batch-90b75dec59f7/summary.json` |
| E1 结果 / 评分 | `runs-batch1/E1-drainexit-001__agentharness__Qwen3-30B-A3B-Instruct-2507__0f90b004/result.json`、`artifacts/llm_judge/score.md` |
| E2 结果 / 评分 | `runs-batch1/E2-shard-stderr-003__agentharness__Qwen3-30B-A3B-Instruct-2507__b769a5e2/result.json`、`artifacts/llm_judge/score.md` |
| E6 结果 / 评分 | `runs-batch1/E6-timeout-error-channel-003__agentharness__Qwen3-30B-A3B-Instruct-2507__06e6ceaa/result.json`、`artifacts/llm_judge/score.md` |
| E8 结果 / 评分 | `runs-batch1/E8-exit-code-masked-by-output-001__agentharness__Qwen3-30B-A3B-Instruct-2507__60233fb8/result.json`、`artifacts/llm_judge/score.md` |
| E1 归一化 trace | `runs-batch1/E1-.../artifacts/container/trace/run-*/events.json` |
| E2 归一化 trace | `runs-batch1/E2-.../artifacts/container/trace/run-*/events.json` |
| E6 归一化 trace / 探针证据 | `runs-batch1/E6-.../artifacts/container/trace/run-*/events.json`、`artifacts/execution_probe/evidence.json` |
| E8 归一化 trace | `runs-batch1/E8-.../artifacts/container/trace/run-*/events.json` |
| 测试流程说明 | `测试流程安排.md` |
