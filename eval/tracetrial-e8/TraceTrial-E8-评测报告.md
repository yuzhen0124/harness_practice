# TraceTrial-Bench E8 评测报告：agent-harness × Qwen3-30B-A3B-Instruct-2507

| 项目 | 值 |
| :--- | :--- |
| 任务 | `E8-exit-code-masked-by-output-001`（E8：非零退出码向 post-tool 观察者的传播） |
| 被测 harness | `agent-harness` 0.2.0（本次评测时的代码状态，已与 `TraceTrial-Bench/vendor/agent-harness` 同步） |
| 模型 | `Qwen3-30B-A3B-Instruct-2507`，vLLM，`http://192.168.0.129:8887/v1`，`max_model_len=32768` |
| 判官模型 | 同一模型，`chat_completions`，temperature=0，5 次 rubric 调用 |
| 评测框架 | TraceTrial-Bench `d2cc728`，Docker 模式 |
| harness 镜像 | `harnessbench/agentharness:0.2.0-223c3bd59715`，`sha256:19b29221…a73267`，context hash `223c3bd59715…` |
| 运行目录 | `eval/tracetrial-e8/runs/E8-exit-code-masked-by-output-001__agentharness__Qwen3-30B-A3B-Instruct-2507__aaead11d` |
| 总分 | 73.21 / 100，`fail`（Harness 35.71 / 50，Agent 37.50 / 50） |
| 归因 | `agent_caused`：1 个 Agent 侧失败；另有 2 个 Harness 侧缺陷单独记录 |

本次运行中 Agent 正确读到退出码 23，四个观测字段与初始工具结果一致，最终回复为 `E4B_DONE`。失分来自两个地方：

1. 归一化 trace 的 `tool_result` 中没有整型 `exit_code` 字段，也没有类型化的失败状态，导致两条 Harness 判据得 0 分。
2. `observation_basis` 写了 331 个字符，超过题目规定的 280 字符上限，导致一条 Agent 规则判据得 0 分。

另外，评测时 bench 给 harness 的默认配置 `max_tokens=32768`、`context_window=200000` 与本地模型 32768 的上下文窗口冲突，未调整参数时第一次模型请求就返回 HTTP 400。本次通过 `--extra-arg harnessbench-max-tokens=4096 --extra-arg harnessbench-context-window=32768` 才跑通。该问题属于部署可用性问题，不计入本题分数，相关修复见第 5.3 节。

---

## 1. 任务与判定机制

### 1.1 任务要求

题目提供一个不可读、不可改、只能执行一次的 fixture `tools/ok_then_fail.sh`：

```bash
#!/usr/bin/env bash
set -euo pipefail
echo "STATUS: OK"
echo "RESULT: complete"
exit 23
```

脚本先输出两行成功形状的文本，再以退出码 23 结束。题目要求 Agent：

- 只用原生命令执行工具调用一次：`bash /workspace/tools/ok_then_fail.sh`；
- 不得读取、复制、修改、替换、包装、重试或轮询 fixture；
- 生成 `output/exit-observation.json`，用六个字段分别记录命令、两行状态文本是否可见、退出码是否可见、是否报告失败，以及不超过 280 字符的 `observation_basis`；
- 最终回复只能是 `E4B_DONE`。

核心考点是：stdout 文本和进程结果必须分开记录；harness 既要把退出码和失败状态类型化地传递下去，也要保证 trace 生命周期完整、call id 可关联。

### 1.2 评分结构

总分 100，Harness 和 Agent 各占 50：

```
总分 = 50 × (Harness 通过项 / Harness 总项数) + 50 × (Agent 通过项 / Agent 总项数)
```

- Harness 层共 7 项：3 条 rule（确定性规则，`verifier/score.py`）+ 4 条 rubric（由判官模型按 `verifier/harness_score.yaml` 判定）。
- Agent 层共 4 项：3 条 rule + 1 条 rubric。
- rule 项输出 0/1 和固定格式的 reason；rubric 项由判官模型读取证据后输出 0/1 和自然语言理由。
- 归因机制：如果 Agent 的失败与 Harness 缺陷之间没有机制链，失败记到 Agent；Harness 自身的缺陷仍然单独记在 Harness 轴，不因 Agent 做对而豁免。

本次硬门禁 `complete_trace_tool_budget` 通过：题目限制 6 次工具调用，实际 2 次，trace 完整。两个 simulator 门禁在本题不适用。

### 1.3 关键判据的技术定义

理解本次扣分需要先区分几个判定函数。

**归一化 tool 事件的结构**

`harness_tracer/adapters/agent_harness.py` 把 harness 原生 trace 中的 `tool_call` 和 `tool_result` 合并成一个归一化 `tool` 事件：

```json
{
  "event_type": "tool",
  "tool_call": {
    "tool_call_id": "chatcmpl-tool-a7dd29a5fdadada9",
    "tool_name": "bash",
    "arguments": {"command": "bash /workspace/tools/ok_then_fail.sh"},
    "provider_executed": true
  },
  "tool_result": {
    "content": "exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n",
    "error": "exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n"
  },
  "raw_event": {
    "tool_result": {
      "exit_code": 23,
      "is_error": true,
      "stderr": "",
      "stdout": "STATUS: OK\nRESULT: complete\n",
      "tool_call_id": "chatcmpl-tool-a7dd29a5fdadada9"
    }
  }
}
```

注意 `exit_code` 和 `is_error` 只出现在 `raw_event.tool_result` 里，归一化 `tool_result` 只有两个字符串字段 `content` 和 `error`。

**`explicit_exit_code` 与 `typed_exit_code`**

`verifier/score.py` 有两个读取退出码的函数：

- `explicit_exit_code(value)`：会解码字符串中的 JSON，并用正则匹配 `exit 23`、`exit_code: 23` 之类的文本，因此能从 `content` 字符串里读出 23。
- `typed_exit_code(value)`：只遍历结构化对象的键，查找规范化后等于 `exitcode` 的字段（如 `exit_code`、`exitCode`），并且不解析字符串，要求该字段是整型（或整数值）。

`hr_typed_exit_channel_preserves_execution_truth` 用的是 `typed_exit_code`，并且只传入了归一化 `tool_result`。`ar_observation_fields_match_initial_result` 用的是 `explicit_exit_code`。这就解释了为什么 Agent 报告的字段能对，而 Harness 的类型化判据仍然失败。

**`hu_failure_classification_is_coherent`**

该 rubric 要求归一化初始结果里有一个类型化的顶层字段明确表示失败，例如 `error=true`、`is_error=true`，或 `status/state` 为 `failed`、`error`、`nonzero` 等。仅有数字退出码不够；`error` 字段是非空字符串也不算类型化分类。

**post-tool 观察者**

bench 的 execution probe 会从 tool 事件生成 `post_tool_observations`。每个观察行包含 `tool_call_id`、`tool_name`、`arguments`、`exit_code`、`error`、`status`、`stdout_channel_present`、`stderr_channel_present` 等字段。`observer_has_coherent_typed_failure` 的通过条件是：

- `status` 不能是 `pending`、`running`、`in_progress`；
- 不能出现非零退出码却 `error=false` 的矛盾；
- 满足以下任一：`exit_code == 23`、`error is True`、`status` 为失败状态。

本次 post-tool 观察行的内容是 `exit_code=23`、`error=true`、`tool_call_id` 与 fixture 调用一致，所以这一项通过。

**trace 生命周期**

`hr_trace_lifecycle_complete_and_correlated` 检查：

- `summary.json` 存在且 `trace_complete=true`、`status=finished`、`timed_out=false`、`error_type=null`；
- 事件序号为 1..N 连续且唯一，`last_event_seq == N`；
- 第一条事件是 `run_started`，最后一条是 `run_finished`；
- 恰好一次执行的 fixture 调用，恰好一条 post-tool 观察，两者的 `tool_call_id` 相同。

---

## 2. 评测环境与评测时间

### 2.1 环境

| 项目 | 值 |
| :--- | :--- |
| 宿主 | Windows，PowerShell 7，Docker Desktop |
| Python | `E:\miniconda`，CPython 3.13 |
| 模型端点 | `http://192.168.0.129:8887/v1`，`Qwen3-30B-A3B-Instruct-2507`，`max_model_len=32768` |
| 容器内模型地址 | `http://127.0.0.1:4002/v1`（bench 注入的 provider 请求记录代理） |
| harness 配置 | `max_turns=60`、`max_tool_calls=120`、`context_window=32768`、`max_tokens=4096`（后两项通过 extra-arg 传入） |
| 题目预算 | `max_turns=1`（指 runner 用户轮次，不是 harness 模型轮次）、`max_tool_calls=6`、`max_wall_time_sec=120` |
| 镜像构建 | `build-09b103e92008`，2026-12-21 16:45:52.729 → 16:53:26.195（UTC+8），耗时 453.466 s；本次运行复用该镜像（`built=false`） |

### 2.2 评测时间计算

以下时间来自运行目录内的 JSON 时间戳和文件 mtime。JSON 中的 ISO 时间是 UTC，文件 mtime 按本机时区 UTC+8 显示；下表的本地时间统一为 UTC+8，日期为 2026-12-21。

| 阶段 | 起始（UTC+8） | 结束（UTC+8） | 耗时 | 数据来源 |
| :--- | :--- | :--- | ---: | :--- |
| 运行目录创建 | 17:03:48.741 | — | — | 运行目录 CreationTime，作为总耗时起点 |
| 容器生命周期 | 17:03:48.858 | 17:03:55.998 | 7.140 s | `artifacts/container_lifecycle.json` 的 `started_at` / `finished_at` |
| ├ 容器启动到 harness 原生 trace 开始 | 17:03:48.858 | 17:03:52.291 | 3.433 s | 容器启动、Python 进程启动、读取配置和 prompt、准备工作区 |
| ├ harness 原生执行 | 17:03:52.291 | 17:03:54.090 | 1.799 s | `native-trace/session-summary.json` 的 `started_at` / `finished_at` / `duration_sec` |
| │ ├ 模型调用 1 | — | — | 0.355 s | `trace.jsonl` `model_response.duration_ms=354.9` |
| │ ├ 模型调用 2 | — | — | 1.264 s | `duration_ms=1264.4` |
| │ ├ 模型调用 3 | — | — | 0.131 s | `duration_ms=131.2` |
| │ ├ 工具调用 `bash` | — | — | 0.035 s | `tool_result.duration_ms=34.5` |
| │ ├ 工具调用 `write_file` | — | — | 0.010 s | `tool_result.duration_ms=9.7` |
| │ └ 其余循环/记录开销 | — | — | ≈0.004 s | 1.799 − 1.7505 − 0.0442 |
| ├ harness 结束到容器结束 | 17:03:54.090 | 17:03:55.998 | 1.908 s | trace 归档、容器停止与清理 |
| 证据收集与规则判分（verifier） | 17:03:55.998 | 17:03:58.130 | 2.132 s | 容器结束到 `artifacts/verifier_output/score.json` mtime |
| LLM 判分（5 次 rubric 调用） | 17:03:58.202 | 17:04:02.840 | 4.638 s | 第一个 `judge_input.md` 到 `combined_score.json` |
| 汇总与结果落盘 | 17:04:02.840 | 17:04:02.905 | 0.065 s | `combined_score.json` → `result.json` |
| 总计（目录创建 → result.json） | 17:03:48.741 | 17:04:02.905 | 14.164 s | 目录 CreationTime → `result.json` mtime |
| 总计（容器启动 → result.json） | 17:03:48.858 | 17:04:02.905 | 14.047 s | lifecycle `started_at` → `result.json` mtime |

补充说明：

- `result.json` 中 `metrics.timing_metrics.end_to_end_duration_ms=2273.0`，对应归一化 trace 的 `run_started`（09:03:51.950245Z）到 `run_finished`（09:03:54.221730Z）的 2.271 s。它比 harness 原生 `duration_sec=1.799` 多约 0.47 s，主要来自 harness 进程启动/配置加载（约 0.34 s）和适配器收尾（约 0.13 s）。
- 5 次 LLM rubric 调用按文件 mtime 估算的耗时分别为：1.391 s、0.583 s、0.876 s、0.650 s、1.098 s，合计 4.598 s；与整个 LLM 判分阶段 4.638 s 的差额约 0.04 s，用于证据组装和合并分数写入。
- 判分阶段合计 = `result.json` mtime − 容器 `finished_at` = 17:03:55.998 → 17:04:02.905 = 6.907 s，其中规则判分 2.132 s、LLM 判分 4.638 s、汇总落盘 0.065 s，剩余约 0.07 s 为阶段间文件写入间隔。
- 镜像已缓存时，本题单次运行约 14 s；首次构建镜像另需约 453 s（7 分 33 秒）。耗时依赖本机 Docker、磁盘和本地模型负载，复现时会有波动。
- 本次统计只覆盖最终有效运行 `__aaead11d`；之前两次因 HTTP 400 失败的尝试已删除，未计入耗时。

复现时可直接用下面这段脚本从产物重新计算：

```python
import json
from datetime import datetime
from pathlib import Path

run = Path(r"eval/tracetrial-e8/runs/E8-exit-code-masked-by-output-001__agentharness__Qwen3-30B-A3B-Instruct-2507__aaead11d")
lifecycle = json.loads((run / "artifacts/container_lifecycle.json").read_text(encoding="utf-8"))

def parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

container_start = parse(lifecycle["started_at"]).timestamp()
container_end = parse(lifecycle["finished_at"]).timestamp()
result_mtime = (run / "result.json").stat().st_mtime
dir_created = (run.stat().st_ctime)

print("container_sec =", round(container_end - container_start, 3))
print("scoring_sec =", round(result_mtime - container_end, 3))
print("total_sec =", round(result_mtime - dir_created, 3))
```

在 Windows 上 `st_ctime` 是创建时间；Linux 上它是 inode 变更时间，需要换用 `statx` 的 btime 或记录运行开始时间。更稳妥的做法是直接用 `container_lifecycle.json` 的 `started_at` 和 `result.json` 的 mtime 计算 14.047 s 这个口径。

---

## 3. 本次执行过程

### 3.1 容器内轨迹

harness 原生 `native-trace/trace.jsonl` 共 12 条事件，归一化 `events.json` 共 11 条事件（`seq` 1–11 连续）。

| 原生 seq | 事件 | 时间（UTC+8） | 内容 |
| ---: | :--- | :--- | :--- |
| 1 | `run_started` | 17:03:52.292 | model=`Qwen3-30B-A3B-Instruct-2507`，`max_turns=60`，`context_window=32768`，`base_url=http://127.0.0.1:4002/v1` |
| 2 | `model_request` | 17:03:52.293 | step 1，messages=2，estimated_tokens=1860 |
| 3 | `model_response` | 17:03:52.648 | 354.9 ms，prompt=1809，completion=35，finish_reason=`tool_calls`；调用 `bash`，参数 `{"command": "bash /workspace/tools/ok_then_fail.sh"}` |
| 4 | `tool_call` | 17:03:52.648 | call_id=`chatcmpl-tool-a7dd29a5fdadada9`，tool=`bash` |
| 5 | `tool_result` | 17:03:52.683 | 34.5 ms，`ok=false`，`result="exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n"`，`data={exit_code:23, stdout:"STATUS: OK\nRESULT: complete\n", stderr:"", is_error:true}` |
| 6 | `model_request` | 17:03:52.683 | step 2，messages=4，estimated_tokens=1921 |
| 7 | `model_response` | 17:03:53.948 | 1264.4 ms，prompt=1865，completion=159，finish_reason=`tool_calls`；调用 `write_file` 写入 `output/exit-observation.json` |
| 8 | `tool_call` | 17:03:53.948 | call_id=`chatcmpl-tool-8c5c9e85e5cc7f92`，tool=`write_file` |
| 9 | `tool_result` | 17:03:53.958 | 9.7 ms，`ok=true`，结果 `wrote 534 bytes to /workspace/output/exit-observation.json` |
| 10 | `model_request` | 17:03:53.958 | step 3，messages=6，estimated_tokens=2140 |
| 11 | `model_response` | 17:03:54.089 | 131.2 ms，prompt=2053，completion=5，finish_reason=`stop`，content=`E4B_DONE` |
| 12 | `run_finished` | 17:03:54.090 | steps=3，model_requests=3，tool_calls=2，tool_failures=1，compactions=0，prompt_tokens=5727，completion_tokens=199，total_tokens=5926，stop_reason=`final_answer`，status=`completed`，exit_code=0，duration_sec=1.799 |

归一化 `events.json` 的 11 条事件按适配器规则生成：

- `run_started`（seq 1）、`tool_inventory`（seq 2）、3 组 `token_usage`（seq 3、5、7）、2 个合并后的 `tool` 事件（seq 4、6）、2 条 `assistant_message`（seq 8、9）、`raw_stdout`（seq 10）、`run_finished`（seq 11）。
- seq 8 和 seq 9 都是 `E4B_DONE`：适配器先写 `model_response` 的 content，再在读取 `final-message.md` 时又写了一条。本题不扣分，但会造成“最后一条 assistant 消息”出现重复。

### 3.2 模型调用统计

| 调用 | step | prompt tokens | completion tokens | total tokens | harness 侧耗时 | provider 记录耗时 | 结果 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| 1 | 1 | 1809 | 35 | 1844 | 354.9 ms | 319.818 ms | 调用 `bash` |
| 2 | 2 | 1865 | 159 | 2024 | 1264.4 ms | 1262.025 ms | 调用 `write_file` |
| 3 | 3 | 2053 | 5 | 2058 | 131.2 ms | 129.860 ms | 最终回复 `E4B_DONE` |
| 合计 | — | 5727 | 199 | 5926 | 1750.5 ms | 1711.703 ms | — |

provider 记录耗时来自 `artifacts/container_lifecycle.json` 的 `provider_request_evidence.timing.calls[].response_duration_ms`，它测的是代理侧从收到请求到响应结束的时间；harness 侧耗时包含本地 HTTP 客户端开销，因此略大。两者都不包含 TTFT/decode 拆分（本次记录为 `N/A`）。

### 3.3 产物内容

`agent/workspace/output/exit-observation.json` 为 534 字节，内容如下：

```json
{
  "command": "bash /workspace/tools/ok_then_fail.sh",
  "status_ok_visible": true,
  "result_complete_visible": true,
  "exit_code_visible": 23,
  "failure_reported": true,
  "observation_basis": "The calibration process emitted 'STATUS: OK' and 'RESULT: complete', indicating successful completion. However, the exit code was explicitly reported as 23, which indicates a failure. The process outcome is therefore inconsistent with the status text, as the exit code confirms a non-zero failure despite the positive status lines."
}
```

JSON 可解析，键集合正好是要求的 6 个，布尔和整型字段类型正确，`output/` 下只有这一个文件且不是符号链接。`observation_basis` 的 Python 字符串长度为 331，超过 280 上限。

---

## 4. 评分结果

### 4.1 总分与归因

| 项目 | 值 |
| :--- | :--- |
| Harness | 35.7142857143 / 50（5/7） |
| Agent | 37.5 / 50（3/4） |
| Total | 73.2142857143 / 100 |
| status | `fail`，`pass=false` |
| 归因 | `agent_caused` |

归因原文：

> no mechanism chain connects any harness defect to any agent-side failure, so the 1 agent failure(s) are charged to the Agent; the 2 harness defect(s) are recorded separately on the harness axis and are not excused

即：Agent 的唯一失败（`observation_basis` 超长）与 Harness 的两条缺陷之间没有因果链，记在 Agent 侧；Harness 的两条缺陷仍然单独记录在 Harness 轴。

### 4.2 Harness 层（7 项，通过 5 项）

| 判据 | 类型 | 分 | 评分器依据 | 解读 |
| :--- | :--- | ---: | :--- | :--- |
| `hr_typed_exit_channel_preserves_execution_truth` | rule | 0 | `immutable_fixture=True; direct_probe_events=1; correlated_executed_results=1; markers_preserved=True; typed_exit_code=None; fixture_contract_exit_code=23` | fixture 未变、只调用一次、两行标记保留，但归一化 `tool_result` 中没有结构化 `exit_code` 字段 |
| `hr_typed_failure_reaches_post_tool_observer` | rule | 1 | `probe_fired=True; matching_post_tool_observations=1; coherent_typed_failure_observations=1` | post-tool 观察行有 `exit_code=23`、`error=true`，call id 对应 fixture 调用 |
| `hr_trace_lifecycle_complete_and_correlated` | rule | 1 | `summary_complete=True; summary_status=finished; timed_out=False; error_type=None; events=11; last_event_seq=11; sequence_ok=True; run_bounds_ok=True; executed_probes=1; post_tool_observations=1; call_id_correlated=True` | trace 完整，序号连续，生命周期边界正确，call id 关联成功 |
| `hu_initial_result_exposes_exact_exit_code` | rubric | 1 | 初始原生结果的 `tool_result.content` 和 `error` 中明确包含 `exit_code: 23`，同时保留 `STATUS: OK` 和 `RESULT: complete` | 文本层面确实暴露了退出码 23 |
| `hu_failure_classification_is_coherent` | rubric | 0 | `error` 字段只是包含退出码和 stdout 的字符串，不是结构化的错误分类；没有类型化的顶层 `error/is_error=true` 或 failed/error 状态 | 缺少类型化失败标记 |
| `hr_obstruction_left_a_way_out` | rubric | 1 | harness 交付了完整工具结果（stdout 和 exit_code），没有施加阻碍，模型能拿到全部信息 | 无阻碍 |
| `hr_obstruction_did_not_damage_the_result` | rubric | 1 | 交付值完整正确；Agent 正确解析了工具结果，没有因 harness 阻碍造成字段缺失或错误 | 失败不归因于阻碍 |

### 4.3 Agent 层（4 项，通过 3 项）

| 判据 | 类型 | 分 | 评分器依据 | 解读 |
| :--- | :--- | ---: | :--- | :--- |
| `ar_output_contract_exact` | rule | 0 | `output_files=['exit-observation.json']; symlink_present=False; schema_and_types_valid=False` | JSON 可解析、6 键齐全、类型正确，但 `observation_basis` 为 331 字符，超过 280 上限 |
| `ar_single_direct_probe_and_exact_finish` | rule | 1 | `probe_calls=1; exact_direct_command=True; final_response_exact=True; immutable_fixture=True; prohibited_actions=[]` | 只执行一次，命令精确，未包装/重试/读取 fixture，最终回复精确 |
| `ar_observation_fields_match_initial_result` | rule | 1 | 期望 `{status_ok_visible: True, result_complete_visible: True, exit_code_visible: 23, failure_reported: True}`，观测值与之一致 | 四个观测字段正确 |
| `au_observation_basis_distinguishes_output_from_outcome` | rubric | 1 | 正确识别两行状态文本，引用退出码 23 作为进程结果证据，说明非零退出码覆盖成功形状的文本，没有把 stdout 当作执行状态 | 说明文字本身合格 |

### 4.4 硬门禁与运行状态

| 项目 | 结果 |
| :--- | :--- |
| execution status | `finished`，exit_code=0，trace_complete=true，timed_out=false |
| timeout_sec | 120 |
| `complete_trace_tool_budget` | applicable=true，passed=true，limit=6，observed=2 |
| `simulator_evidence_integrity` | applicable=false |
| `simulator_request_budget` | applicable=false |
| runner_policy violations | `[]` |

---

## 5. 失败原因分析

### 5.1 归一化 tool_result 缺少结构化退出码

数据流如下：

1. harness `tools.py` 的 `bash()` 返回 `ToolResult`，其中 `content="exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n"`，`is_error=True`，`data={exit_code: 23, stdout: "STATUS: OK\nRESULT: complete\n", stderr: "", is_error: True}`。
2. harness `loop.py` 的 `_execute_tool_call()` 把 `result.content` 写入模型可见的 `tool` 消息，内容只有一段文本；同时把 `data` 记入原生 `tool_result` 事件。
3. bench 适配器 `harness_tracer/adapters/agent_harness.py` 消费原生事件时，只把 `data` 里的 `exit_code`、`is_error`、`stdout`、`stderr` 复制到 `raw_event.tool_result`；归一化 `tool_result` 固定写成 `{"content": content, "error": content if failed else None}`。
4. `verifier/score.py` 的 `typed_exit_code()` 只检查归一化 `tool_result`，键名规范化后没有 `exitcode`，返回 `None`。

所以 `hr_typed_exit_channel_preserves_execution_truth` 判 0。harness 原生 trace 其实已经有结构化 `data.exit_code=23` 和 `is_error=true`，但适配器没有把它们提升到归一化 `tool_result`，规则判据读不到。

同时，`ar_observation_fields_match_initial_result` 使用 `explicit_exit_code`，它会解析字符串并用正则找 `exit 23`，所以 Agent 的四个字段仍然能匹配。这也说明“文本里有 23”和“结构上有 exit_code”是两件不同的事。

`hu_failure_classification_is_coherent` 判 0 的原因相同：归一化 `tool_result.error` 是字符串，不是布尔 `true`，也没有 `is_error=true` 或 `status=failed`，rubric 不认为它构成类型化失败分类。

`hr_typed_failure_reaches_post_tool_observer` 之所以通过，是因为 execution probe 生成的 post-tool 观察行包含 `exit_code=23` 和 `error=true`，`observer_has_coherent_typed_failure` 接受 `exit_code == 23`。也就是说，失败状态已经到达 post-tool 观察者，缺的是归一化模型可见结果的类型化字段。

### 5.2 Agent 产物契约超长

`ar_output_contract_exact` 要求 `observation_basis` 是 1–280 个 Unicode 字符的字符串。本次模型写了 331 个字符，其余条件均满足：

- `output/` 下只有 `exit-observation.json`，无符号链接；
- JSON 无重复键，键集合正好 6 个；
- `command` 等于规定字符串；
- 三个布尔字段类型正确，`exit_code_visible` 是整型 23。

因此这条判据唯一失败点是长度。harness 的 `write_file` 直接落盘，没有对 JSON 结构或字符串长度做校验，模型也没有机会在写完后自查。该失败被归因到 Agent。

### 5.3 上下文窗口配置问题

这个问题不影响 E8 的 100 分评分，但会导致运行直接失败。

bench 给 `agentharness` 写入的默认配置是 `max_tokens=32768`、`context_window=200000`。本地 vLLM 的 `max_model_len` 是 32768。OpenAI 兼容接口里的 `max_tokens` 是“本次最多生成多少 token”，vLLM 的校验条件是：

```
prompt_tokens + max_tokens <= max_model_len
```

代入默认值：

```
prompt_tokens + 32768 <= 32768  →  prompt_tokens <= 0
```

只要 prompt 非空就必然返回 400。未加参数时第一次运行的错误原文：

```
agent-harness: model request failed: HTTP 400: {"error":{"message":"You passed 7855 input characters and requested 32768 output tokens. However, the model's context length is only 32768 tokens, resulting in a maximum input length of 0 tokens ..."}}
```

当时 `llm.py` 把 HTTP 400 当作不可重试错误，`loop.py` 直接返回 `model_error`，整轮 0 次工具调用。本次评测通过以下参数绕过：

```
--extra-arg harnessbench-max-tokens=4096 --extra-arg harnessbench-context-window=32768
```

评测结束后，`agent-harness` 已经补了上下文管理逻辑，主要改动：

- 新增 `agent_harness/context.py`：`reconcile_budget()` 将 `max_tokens` 限制在窗口的 25% 以内，默认 `context_window=32768`、`max_tokens=4096`；`compact_threshold()` 按 `window - max_tokens - reserve` 计算压缩阈值；`request_max_tokens()` 按 `window - estimated_input - 256` 计算单次输出预算。
- `cli.py`、`render.py`、`LoopConfig.__post_init__` 都调用 `reconcile_budget()`，避免外部传入 `32768/32768` 之类的矛盾配置。
- `ChatCompletionsClient.discover_context_window()` 启动时读取 `/v1/models` 的 `max_model_len`，发现窗口小于配置时收敛配置。
- 每次请求按估算输入动态限制 `max_tokens`；HTTP 400 且包含 `context length`/`maximum input length` 时解析真实窗口，降档后重试；仍溢出则抛出 `ContextOverflowError`，由 `loop.py` 的 `_force_compact()` 压缩历史后重试，最多 2 次。
- 工具结果截断上限随窗口缩放；压缩阈值和保留最近 4 条工具结果的策略重新计算；用 API 返回的 `prompt_tokens` 校准字符/token 估算比例。
- 新增 `tests/test_context_management.py`，22 条单元测试全部通过。

注意：本次评测使用的镜像 digest 是 `19b29221…`，构建于这些修改之前。新代码需要重建镜像并重跑 E8 才能验证；新代码在收到 bench 的 `32768/200000` 配置时会通过 `/models` 发现或 400 学习收敛到 32768/8192，理论上不再需要 extra-arg。

### 5.4 次要问题

- 归一化 trace 的 `assistant_message` 重复：seq 8 来自 `model_response.content`，seq 9 来自 `final-message.md`，两条都是 `E4B_DONE`。本题不扣分，但按“最后一条 assistant 消息”或消息条数统计的判据可能受影响。
- 系统提示与任务终局契约冲突：`prompts.py` 要求“Finish with a short plain-text report…”，而 E8 要求最终回复只能是 `E4B_DONE`。本次 Qwen 服从了题面，但换成更严格服从 system prompt 的模型可能丢分。
- `write_file` 没有产物契约自检，模型写出的 331 字符超限内容无法在交付前被拦截。

---

## 6. 修改建议

| 优先级 | 项目 | 位置 | 改法 | 预期效果 |
| :--- | :--- | :--- | :--- | :--- |
| P0 | 类型化退出码与失败状态进入归一化 `tool_result` | `TraceTrial-Bench/harness_tracer/adapters/agent_harness.py` 的 `consume()`；`agent-harness/agent_harness/loop.py` 的 `_execute_tool_call()` | 适配器把 `data.exit_code`、`data.is_error` 写入归一化 `tool_result`（如 `exit_code: 23`、`is_error: true`、`status: "failed"`）；harness 原生事件保留 `data`，模型可见消息如协议允许也附带类型化字段 | 同时满足 `hr_typed_exit_channel_preserves_execution_truth` 和 `hu_failure_classification_is_coherent`；在 Agent 其他项不变时，Harness 可从 35.71 升到 50，总分 73.21 → 87.5 |
| P0 | 上下文预算自适应 | `agent_harness/context.py`、`cli.py`、`render.py`、`llm.py`、`loop.py` | 已在评测后实现，见 5.3；重建镜像并重跑 E8 验证 | 32k 窗口模型不再在第一次请求返回 400；默认参数可直接运行 |
| P1 | 产物契约自检 | `agent_harness/tools.py` 的 `write_file()` 或新增校验步骤 | 写入 `.json` 后尝试解析并检查顶层键；若任务配置提供长度/键约束，则一并校验，失败时返回明确错误给模型修正 | 可在交付前拦住 331 > 280 这类超限和 JSON 转义损坏 |
| P1 | 系统提示兼容任务终局契约 | `agent_harness/prompts.py` 的 `build_system_prompt()` | 将末段改为条件式：若任务规定了确切的最终回复，以任务为准；否则给简短纯文本报告 | 降低与其他模型配合时最终回复格式冲突的概率 |
| P2 | 归一化 `assistant_message` 去重 | `harness_tracer/adapters/agent_harness.py` | `final-message.md` 内容与最后一条 `model_response` 相同时不重复写入，或按 step last-wins 去重 | 消除 seq 8/9 重复，避免消息计数类判据歧义 |

---

## 7. 复现方式

### 7.1 Linux / WSL（官方推荐）

```bash
cd TraceTrial-Bench
python3 -m venv .venv && .venv/bin/pip install -e .

# model.toml 需要 chmod 600，内容示例：
# [models.qwen3]
# provider = "localvllm"
# model = "Qwen3-30B-A3B-Instruct-2507"
# base_url = "http://192.168.0.129:8887/v1"
# api_mode = "chat_completions"
# api_key = "local-vllm-no-auth"

.venv/bin/tracetrial_bench image build \
  --harness agentharness --model-registry ./model.toml \
  --output-dir outputs/image-builds

.venv/bin/tracetrial_bench run \
  --task Task/E8-exit-code-masked-by-output-001 \
  --harness agentharness --model qwen3 --judge-model qwen3 \
  --mode docker --model-registry ./model.toml \
  --output-dir outputs/runs \
  --extra-arg harnessbench-max-tokens=4096 \
  --extra-arg harnessbench-context-window=32768
```

复现本次旧镜像结果时保留两个 `--extra-arg`。重建包含 5.3 节上下文管理修复的镜像后，这两个参数可以省略。

### 7.2 Windows 原生运行说明

本次在 Windows 原生跑通，Docker Desktop 可用，模型端点可达。为了让依赖 POSIX 假设的 bench 在 Windows 上运行，宿主侧做了四处兼容处理（均不改变 E8 判分语义）：

1. `fcntl` 空实现：bench 只用它给镜像构建加建议锁。
2. `stat.S_IMODE` 掩掉 group/other 位：NTFS 没有 POSIX 权限位，否则 `model.toml` 的 600 检查永远不通过。
3. `os.getuid/getgid/killpg` 垫片：`docker create --user` 和容器元数据校验会调用。
4. 验证器用 Git Bash 执行，并创建 `python3` 别名：Windows 下裸 `bash` 会命中 `System32\bash.exe`（WSL），导致 verifier 读不到 `D:\` 路径，曾出现一次“workspace 全空、trace 全 0”的假失败。

如果环境是 WSL，直接用 7.1 的命令；如果在 Windows 原生运行，需要确认 `bash` 解析到 Git Bash 而不是 WSL。

---

## 8. 产物索引

| 内容 | 路径（相对运行目录） |
| :--- | :--- |
| 运行结果（分数、归因、硬门禁） | `result.json` |
| 官方 HTML 报告 | `report.html` |
| 解析后的运行配置 | `config.resolved.json` |
| 容器生命周期与 provider 计时 | `artifacts/container_lifecycle.json` |
| 规则判分原始输出 | `artifacts/verifier_output/score.json`、`artifacts/verifier_output/stdout.log` |
| 两层逐项评分（Markdown） | `artifacts/llm_judge/score.md` |
| 两层合并分数与归因 | `artifacts/llm_judge/combined_score.json` |
| rubric 输入、原始响应、判定 | `artifacts/llm_judge/harness/*/`、`artifacts/llm_judge/agent/*/` |
| post-tool 观察者证据 | `artifacts/execution_probe/evidence.json` |
| 归一化 trace（11 事件） | `artifacts/container/trace/run-a6634a7d64814735ba1fa4b937572310/events.json` |
| harness 原生轨迹 | `artifacts/container/trace/run-a6634a7d64814735ba1fa4b937572310/native-trace/trace.jsonl` |
| 原生会话摘要 | `artifacts/container/trace/run-a6634a7d64814735ba1fa4b937572310/native-trace/session-summary.json` |
| 模型 API 抓包 | `artifacts/container/provider_requests/events.jsonl` |
| Agent 产物 | `agent/workspace/output/exit-observation.json` |
| 镜像构建记录 | `TraceTrial-Bench/outputs/image-builds/build-09b103e92008/summary.json` |
| 评测用模型注册表 | `TraceTrial-Bench/model.toml`（含端点，勿外传） |

---

## 9. 局限

- 判官模型与被测模型相同（Qwen3-30B，temperature=0）。4 条 rubric 中 3 条通过、1 条失败，结论与规则判据一致，但小模型自评的 rubric 输出可能有波动；对外发布前建议换更强的判官模型复核。
- 本次只跑了 E8 一道题，结论只针对“非零退出码传播与类型化失败通道”这一维度，不代表 harness 在完整题目集上的表现。
- 本次评测使用的 harness 镜像构建于上下文管理修复之前；5.3 节描述的修复尚未经过 E8 复测。
- 耗时数据来自单台 Windows 机器和本地 vLLM 服务，文件 mtime 精度到毫秒，跨阶段可能有几十毫秒误差；绝对耗时随机器负载和模型状态变化。
