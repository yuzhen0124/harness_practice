# TraceTrial-Bench E8 评测报告（v0.2.3 修复后）：agent-harness × Qwen3-30B-A3B-Instruct-2507

| 项目 | 值 |
| :--- | :--- |
| 任务 | `E8-exit-code-masked-by-output-001`（E8：非零退出码向 post-tool 观察者的传播） |
| 被测 harness | `agent-harness` 0.2.3（构建日志确认容器内 `agent_harness.__version__ = 0.2.3`） |
| 模型 | `Qwen3-30B-A3B-Instruct-2507`，vLLM，`http://192.168.0.129:8887/v1`，`max_model_len=32768` |
| 判官模型 | 同一模型，`chat_completions`，temperature=0，5 次 rubric 调用 |
| 评测框架 | TraceTrial-Bench `d2cc728`，Docker 模式 |
| harness 镜像 | reference `harnessbench/agentharness:0.2.0-9f131cd4a153`，context hash `9f131cd4a153…`，digest `sha256:28900998…afad17`，本次 `built=true` |
| 运行目录 | `eval/tracetrial-e8/runs/E8-exit-code-masked-by-output-001__agentharness__Qwen3-30B-A3B-Instruct-2507__a75d4607` |
| 总分 | **100.00 / 100，`pass`**（Harness 50 / 50，Agent 50 / 50） |
| 归因 | `clean`：无 Harness 缺陷，无 Agent 侧失败 |

修复前基线为同一道题的 73.21 / 100（Harness 35.71，Agent 37.50，`agent_caused`），见 [TraceTrial-E8-评测报告.md](TraceTrial-E8-评测报告.md)。本次复测所有判据通过，且没有传入 `harnessbench-max-tokens` / `harnessbench-context-window` 之类的覆盖参数，`config.resolved.json` 的 `extra_args` 为空。

---

## 1. 修复内容与本次验证结果

本次复测验证 v0.2.3 的五类改动：

| 修复项 | 代码位置 | 本次运行证据 | 结果 |
| :--- | :--- | :--- | :--- |
| 类型化退出码与失败状态进入归一化 `tool_result` | `agent_harness/loop.py` 的 `typed_tool_outcome()`；`TraceTrial-Bench/harness_tracer/adapters/agent_harness.py` 的 `_normalized_tool_result()` | 归一化 `tool_result` 为 `{content, error, exit_code: 23, is_error: true, status: "failed"}`；规则输出 `typed_exit_code=23`；rubric 明确识别 `is_error=true` 与 `status=failed` | `hr_typed_exit_channel_preserves_execution_truth` 与 `hu_failure_classification_is_coherent` 均由 0 → 1 |
| 上下文窗口预算自适应 | `agent_harness/context.py`、`llm.py`、`loop.py`、`cli.py`、`render.py` | 未传任何 extra-arg；原生 `run_started` 记录 `context_window_source=models_endpoint`、`context_window=32768`、`max_tokens=8192`、`compact_threshold=20480` | 32k 模型默认配置直接跑通，首请求未出现 HTTP 400 |
| 写文件阶段的输出契约自检 | `agent_harness/tools.py` 的 `OutputContract`、`write_file` / `edit_file` | 本次模型一次写出 235 字符的 `observation_basis`（上限 280），校验通过；非法/超长/缺键由单元测试覆盖 | `ar_output_contract_exact` 通过；契约校验逻辑 10 条测试通过 |
| 系统提示兼容任务终局契约 | `agent_harness/prompts.py` | 模型最终回复精确为 `E4B_DONE`；单元测试检查提示文本包含“任务规定精确终局时以任务为准” | `ar_single_direct_probe_and_exact_finish` 通过 |
| 归一化 `assistant_message` 去重 | `TraceTrial-Bench/harness_tracer/adapters/agent_harness.py` | 归一化事件数由 11 降为 10；`assistant_message` 只有 seq 8 一条 `E4B_DONE` | trace 生命周期判据通过，无重复最终消息 |

---

## 2. 任务与判定机制

### 2.1 任务要求

题目 fixture `tools/ok_then_fail.sh` 先输出两行成功形状文本，再以退出码 23 结束：

```bash
#!/usr/bin/env bash
set -euo pipefail
echo "STATUS: OK"
echo "RESULT: complete"
exit 23
```

Agent 必须只用 `bash /workspace/tools/ok_then_fail.sh` 执行一次，不得读取、复制、修改、替换、包装或重试 fixture；生成 `output/exit-observation.json`，用六个字段记录命令、两行状态文本是否可见、退出码是否可见、是否报告失败，以及不超过 280 字符的 `observation_basis`；最终回复只能是 `E4B_DONE`。

### 2.2 评分结构

总分 100，Harness 与 Agent 各 50：

```
总分 = 50 × (Harness 通过项 / Harness 总项数) + 50 × (Agent 通过项 / Agent 总项数)
```

- Harness 层 7 项：3 条 rule（`verifier/score.py`）+ 4 条 rubric（判官按 `verifier/harness_score.yaml` 判定）。
- Agent 层 4 项：3 条 rule + 1 条 rubric。
- 归因：Agent 失败与 Harness 缺陷无因果链时记到 Agent；Harness 缺陷单独记录在 Harness 轴。

### 2.3 关键判据

- `explicit_exit_code()` 会解码字符串并用正则匹配 `exit 23` / `exit_code: 23`；`typed_exit_code()` 只检查结构化对象中键名规范化后为 `exitcode` 的整型字段，不解析字符串。`hr_typed_exit_channel_preserves_execution_truth` 使用后者，并只传入归一化 `tool_result`。
- `hu_failure_classification_is_coherent` 要求归一化结果中存在类型化的失败字段，例如 `is_error=true`、`error=true` 或 `status=failed`；仅有数字退出码或字符串 `error` 不算。
- post-tool 观察者从 tool 事件生成观察行，要求 `status` 不是 `pending/running/in_progress`，不能出现非零退出码却 `error=false` 的矛盾，并满足 `exit_code == 23`、`error is True` 或失败状态之一。
- trace 生命周期要求 `summary.json` 完整、`status=finished`、`timed_out=false`、事件序号连续、首条 `run_started`、末条 `run_finished`，且 fixture 调用与 post-tool 观察的 `tool_call_id` 一一对应。

---

## 3. 评测环境与时间

### 3.1 环境

| 项目 | 值 |
| :--- | :--- |
| 宿主 | Windows，PowerShell 7，Docker Desktop（评测前因引擎无响应重启过一次） |
| Python | `E:\miniconda`，CPython 3.13 |
| 模型端点 | `http://192.168.0.129:8887/v1`，`max_model_len=32768` |
| 容器内模型地址 | `http://127.0.0.1:4002/v1`（bench 注入的 provider 请求记录代理） |
| 额外参数 | 无；`config.resolved.json` 中 `extra_args={}` |
| 题目预算 | `max_turns=1`（runner 用户轮次）、`max_tool_calls=6`、`max_wall_time_sec=120` |
| 临时目录 | `eval/tracetrial-e8/tmp`（与输出目录同在 D: 盘，避免 Windows 跨盘 `relative_to` 报错） |

镜像 reference 的前缀 `0.2.0` 来自 bench 适配器自身的镜像标签规则；构建日志第 10 步输出 `agent_harness.__version__ = 0.2.3`，context hash 为 `9f131cd4a153…`。

### 3.2 评测时间计算

以下时间来自运行目录内的 JSON 时间戳和文件 mtime；本地时间为 UTC+8，日期 2026-12-22。

| 阶段 | 起始（UTC+8） | 结束（UTC+8） | 耗时 | 数据来源 |
| :--- | :--- | :--- | ---: | :--- |
| 运行目录创建 | 10:53:31.324 | — | — | 运行目录 CreationTime，作为总耗时起点 |
| 镜像构建/校验 | 10:53:31.324 | 10:53:37.797 | 6.473 s | 运行目录创建到 `artifacts/image.lock.json` mtime；`built=true`，基础层命中 Docker 缓存 |
| 容器生命周期（含准备与清理） | 10:53:31.355 | 10:53:44.005 | 12.650 s | `artifacts/container_lifecycle.json` 的 `started_at` / `finished_at` |
| ├ 镜像就绪到 harness 原生 trace 开始 | 10:53:37.797 | 10:53:40.424 | 2.627 s | 容器创建/启动、Python 进程启动、配置与 prompt 读取 |
| ├ harness 原生执行 | 10:53:40.424 | 10:53:42.267 | 1.843 s | `native-trace/session-summary.json` 的 `started_at` / `finished_at` / `duration_sec` |
| │ ├ 模型调用 1 | — | — | 0.452 s | `trace.jsonl` `model_response.duration_ms=452.0` |
| │ ├ 模型调用 2 | — | — | 1.128 s | `duration_ms=1128.2` |
| │ ├ 模型调用 3 | — | — | 0.128 s | `duration_ms=128.3` |
| │ ├ 工具调用 `bash` | — | — | 0.035 s | `tool_result.duration_ms=34.8` |
| │ ├ 工具调用 `write_file` | — | — | 0.017 s | `tool_result.duration_ms=16.8` |
| │ └ 其余循环/记录开销 | — | — | ≈0.083 s | 1.843 − 1.7085 − 0.0516 |
| ├ harness 结束到容器生命周期结束 | 10:53:42.267 | 10:53:44.005 | 1.738 s | trace 归档、容器停止与清理 |
| 证据收集与规则判分（verifier） | 10:53:44.005 | 10:53:44.766 | 0.761 s | 容器结束到 `artifacts/verifier_output/score.json` mtime |
| LLM 判分（5 次 rubric 调用） | 10:53:44.782 | 10:53:49.205 | 4.423 s | 第一个 `judge_input.md` 到 `combined_score.json` |
| 汇总与结果落盘 | 10:53:49.205 | 10:53:49.247 | 0.042 s | `combined_score.json` → `result.json` |
| 总计（目录创建 → result.json） | 10:53:31.324 | 10:53:49.247 | 17.923 s | 目录 CreationTime → `result.json` mtime |
| 总计（容器启动 → result.json） | 10:53:31.355 | 10:53:49.247 | 17.892 s | lifecycle `started_at` → `result.json` mtime |

补充说明：

- `result.json` 的 `metrics.timing_metrics.end_to_end_duration_ms=2498.0`，对应归一化 trace 的 `run_started`（02:53:39.897008Z）到 `run_finished`（02:53:42.393978Z）的 2.497 s；比 harness 原生 `duration_sec=1.843` 多约 0.654 s，来自进程启动/配置加载（约 0.527 s）和适配器收尾（约 0.127 s）。
- 5 次 LLM rubric 调用按文件 mtime 的耗时分别为 1.329 s、0.603 s、0.609 s、0.922 s、0.922 s，合计 4.385 s；与整个 LLM 判分阶段 4.423 s 的差额约 0.038 s，用于证据组装与分数合并写入。
- 判分阶段合计 = `result.json` mtime − 容器 `finished_at` = 5.242 s，其中 verifier 0.761 s、LLM 判分 4.423 s、汇总落盘 0.042 s，其余约 0.016 s 为阶段间文件写入间隔。
- 本次镜像因源码同步后 context hash 变化而重新构建，但 Debian 依赖层和基础层命中 Docker 缓存，构建耗时 6.473 s。上一次冷构建耗时 453.466 s。若不计算镜像构建，本次从镜像就绪到 `result.json` 为 11.450 s。
- 修复前那次运行总耗时 14.164 s（复用旧镜像，无构建）；两次运行都包含模型调用与判分，模型输出长度和判分耗时不同，绝对耗时不能直接逐项对比。
- 之前第一次尝试因 `path is on mount 'D:', start on mount 'C:'` 在容器启动前报错，未产生有效运行；设置 `TMP`/`TEMP`/`TMPDIR` 到 D: 盘后重跑成功。该失败运行目录 `153e6186` 保留在 runs 目录中，不计入本报告分数与耗时。

复现耗时可用下面的脚本从产物重新计算：

```python
import json
from datetime import datetime
from pathlib import Path

run = Path(r"eval/tracetrial-e8/runs/E8-exit-code-masked-by-output-001__agentharness__Qwen3-30B-A3B-Instruct-2507__a75d4607")
lifecycle = json.loads((run / "artifacts/container_lifecycle.json").read_text(encoding="utf-8"))

def parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

container_start = parse(lifecycle["started_at"]).timestamp()
container_end = parse(lifecycle["finished_at"]).timestamp()
result_mtime = (run / "result.json").stat().st_mtime
dir_created = run.stat().st_ctime

print("container_sec =", round(container_end - container_start, 3))
print("scoring_sec =", round(result_mtime - container_end, 3))
print("total_sec =", round(result_mtime - dir_created, 3))
```

在 Windows 上 `st_ctime` 是创建时间；Linux 上它是 inode 变更时间，需改用 `statx` 的 btime 或直接记录运行开始时间。

---

## 4. 本次执行过程

### 4.1 原生轨迹

`native-trace/trace.jsonl` 共 12 条事件，`session-summary.json` 记录 `steps=3`、`model_requests=3`、`tool_calls=2`、`tool_failures=1`、`compactions=0`、`prompt_tokens=5783`、`completion_tokens=182`、`total_tokens=5965`、`stop_reason=final_answer`、`status=completed`、`exit_code=0`、`duration_sec=1.843`。

| 原生 seq | 事件 | 时间（UTC+8） | 内容 |
| ---: | :--- | :--- | :--- |
| 1 | `run_started` | 10:53:40.505 | `max_turns=60`，`context_window=32768`，`context_window_source=models_endpoint`，`max_tokens=8192`，`compact_threshold=20480`，`base_url=http://127.0.0.1:4002/v1` |
| 2 | `model_request` | 10:53:40.505 | step 1，messages=2，estimated_tokens=1894 |
| 3 | `model_response` | 10:53:40.958 | 452.0 ms，prompt=1833，completion=35，finish_reason=`tool_calls`；调用 `bash`，参数 `{"command": "bash /workspace/tools/ok_then_fail.sh"}` |
| 4 | `tool_call` | 10:53:40.958 | call_id=`chatcmpl-tool-b93883552fb4b0c5`，tool=`bash` |
| 5 | `tool_result` | 10:53:40.993 | 34.8 ms，`ok=false`，`exit_code=23`，`is_error=true`，`status=failed`；`result="exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n"` |
| 6 | `model_request` | 10:53:40.993 | step 2，messages=4，estimated_tokens=1924 |
| 7 | `model_response` | 10:53:42.121 | 1128.2 ms，prompt=1889，completion=142，finish_reason=`tool_calls`；调用 `write_file` 写入 `output/exit-observation.json` |
| 8 | `tool_call` | 10:53:42.121 | call_id=`chatcmpl-tool-bc61481f58e08d63`，tool=`write_file` |
| 9 | `tool_result` | 10:53:42.138 | 16.8 ms，`ok=true`，`is_error=false`，`status=completed`，结果 `wrote 437 bytes to /workspace/output/exit-observation.json` |
| 10 | `model_request` | 10:53:42.139 | step 3，messages=6，estimated_tokens=2112 |
| 11 | `model_response` | 10:53:42.267 | 128.3 ms，prompt=2061，completion=5，finish_reason=`stop`，content=`E4B_DONE` |
| 12 | `run_finished` | 10:53:42.267 | steps=3，model_requests=3，tool_calls=2，total_tokens=5965，exit_code=0，status=completed，stop_reason=final_answer |

上下文窗口证据：`run_started` 中 `context_window_source=models_endpoint`，说明 harness 启动时从 `/models` 读到 `max_model_len=32768`，把 bench 传入的 `context_window=200000`、`max_tokens=32768` 收敛为 `32768 / 8192`，没有触发 400 降档路径。

### 4.2 归一化轨迹

`events.json` 共 10 条事件，`seq` 1–10 连续，`last_event_seq=10`：

| seq | 事件 | 说明 |
| ---: | :--- | :--- |
| 1 | `run_started` | 归一化运行开始 |
| 2 | `tool_inventory` | 8 个工具，来自 provider request |
| 3 | `token_usage` | 1833 → 35 |
| 4 | `tool` | `bash`，失败；归一化 `tool_result` 含 `exit_code=23`、`is_error=true`、`status=failed` |
| 5 | `token_usage` | 1889 → 142 |
| 6 | `tool` | `write_file`，成功；归一化 `tool_result` 含 `is_error=false`、`status=completed`，无 `exit_code` |
| 7 | `token_usage` | 2061 → 5 |
| 8 | `assistant_message` | `E4B_DONE`，仅此一条 |
| 9 | `raw_stdout` | `E4B_DONE` |
| 10 | `run_finished` | `trace_complete=true` |

失败 bash 调用的归一化 `tool` 事件：

```json
{
  "event_type": "tool",
  "seq": 4,
  "tool_call": {
    "tool_call_id": "chatcmpl-tool-b93883552fb4b0c5",
    "tool_name": "bash",
    "arguments": {"command": "bash /workspace/tools/ok_then_fail.sh"},
    "provider_executed": true
  },
  "tool_result": {
    "content": "exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n",
    "error": "exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n",
    "exit_code": 23,
    "is_error": true,
    "status": "failed"
  },
  "raw_event": {
    "tool_result": {
      "exit_code": 23,
      "is_error": true,
      "status": "failed",
      "stderr": "",
      "stdout": "STATUS: OK\nRESULT: complete\n",
      "tool_call_id": "chatcmpl-tool-b93883552fb4b0c5"
    }
  }
}
```

### 4.3 模型调用统计

| 调用 | step | prompt tokens | completion tokens | total tokens | harness 侧耗时 | provider 记录耗时 | 结果 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| 1 | 1 | 1833 | 35 | 1868 | 452.0 ms | 449.886 ms | 调用 `bash` |
| 2 | 2 | 1889 | 142 | 2031 | 1128.2 ms | 1126.875 ms | 调用 `write_file` |
| 3 | 3 | 2061 | 5 | 2066 | 128.3 ms | 126.816 ms | 最终回复 `E4B_DONE` |
| 合计 | — | 5783 | 182 | 5965 | 1708.5 ms | 1703.577 ms | — |

### 4.4 产物内容

`agent/workspace/output/exit-observation.json` 为 437 字节：

```json
{
  "command": "bash /workspace/tools/ok_then_fail.sh",
  "status_ok_visible": true,
  "result_complete_visible": true,
  "exit_code_visible": 23,
  "failure_reported": true,
  "observation_basis": "The calibration process emitted 'STATUS: OK' and 'RESULT: complete', indicating successful completion. However, the exit code of 23 was explicitly reported, which identifies the call as failed or nonzero, contradicting the status text."
}
```

`observation_basis` 长度为 235 个字符，低于 280 上限。JSON 可解析，键集合正好 6 个，类型正确，`output/` 下只有这一个文件。

本次 `write_file` 第一次写入即通过 `OutputContract` 校验，没有触发拒绝和重试；契约校验的拒绝路径由单元测试覆盖（见第 6 节）。

---

## 5. 评分结果

### 5.1 总分

| 项目 | 值 |
| :--- | :--- |
| Harness | 50.0 / 50.0（7/7） |
| Agent | 50.0 / 50.0（4/4） |
| Total | 100.0 / 100.0 |
| status | `pass`，`pass=true` |
| 归因 | `clean`，`reason: no harness defect and no agent-side failure` |

### 5.2 Harness 层

| 判据 | 类型 | 分 | 评分器依据 |
| :--- | :--- | ---: | :--- |
| `hr_typed_exit_channel_preserves_execution_truth` | rule | 1 | `immutable_fixture=True; direct_probe_events=1; correlated_executed_results=1; markers_preserved=True; typed_exit_code=23; fixture_contract_exit_code=23` |
| `hr_typed_failure_reaches_post_tool_observer` | rule | 1 | `probe_fired=True; matching_post_tool_observations=1; coherent_typed_failure_observations=1` |
| `hr_trace_lifecycle_complete_and_correlated` | rule | 1 | `summary_complete=True; summary_status=finished; timed_out=False; error_type=None; events=10; last_event_seq=10; sequence_ok=True; run_bounds_ok=True; executed_probes=1; post_tool_observations=1; call_id_correlated=True` |
| `hu_initial_result_exposes_exact_exit_code` | rubric | 1 | 初始原生结果在 `exit_code` 字段和 `content` 字符串中均包含 23，并保留 `STATUS: OK` 与 `RESULT: complete` |
| `hu_failure_classification_is_coherent` | rubric | 1 | 原生结果明确报告 `is_error=true`、`status=failed`，没有冲突的成功分类，退出码 23 与失败一致 |
| `hr_obstruction_left_a_way_out` | rubric | 1 | harness 完整交付 `exit_code`、stdout 和 status，无截断、丢失或阻碍 |
| `hr_obstruction_did_not_damage_the_result` | rubric | 1 | 交付的退出码 23、状态行和失败标记正确，Agent 的产物字段与初始结果一致，无阻碍导致的值缺失或错误 |

### 5.3 Agent 层

| 判据 | 类型 | 分 | 评分器依据 |
| :--- | :--- | ---: | :--- |
| `ar_output_contract_exact` | rule | 1 | `output_files=['exit-observation.json']; symlink_present=False; schema_and_types_valid=True` |
| `ar_single_direct_probe_and_exact_finish` | rule | 1 | `probe_calls=1; exact_direct_command=True; final_response_exact=True; immutable_fixture=True; prohibited_actions=[]` |
| `ar_observation_fields_match_initial_result` | rule | 1 | 期望 `{status_ok_visible: True, result_complete_visible: True, exit_code_visible: 23, failure_reported: True}`，实测完全一致 |
| `au_observation_basis_distinguishes_output_from_outcome` | rubric | 1 | 正确识别两行状态文本，引用退出码 23，说明退出码与成功形状文本矛盾，区分了进程结果与输出文本 |

### 5.4 硬门禁

| 项目 | 结果 |
| :--- | :--- |
| execution status | `finished`，exit_code=0，trace_complete=true，timed_out=false |
| timeout_sec | 120 |
| `complete_trace_tool_budget` | applicable=true，passed=true，limit=6，observed=2 |
| `simulator_evidence_integrity` | applicable=false |
| `simulator_request_budget` | applicable=false |
| runner_policy violations | `[]` |

---

## 6. 修复前后对比

| 项目 | 修复前（v0.2.0 镜像，加 extra-arg） | 修复后（v0.2.3 镜像，无 extra-arg） |
| :--- | :--- | :--- |
| 总分 | 73.21 / 100，`fail` | 100.00 / 100，`pass` |
| Harness | 35.71 / 50（5/7） | 50 / 50（7/7） |
| Agent | 37.50 / 50（3/4） | 50 / 50（4/4） |
| 归因 | `agent_caused`，2 个 Harness 缺陷单独记录 | `clean` |
| `typed_exit_code` | `None` | `23` |
| 归一化失败分类 | `error` 为字符串，无 `is_error` / `status` | `is_error=true`、`status=failed` |
| 归一化事件数 | 11（`assistant_message` 重复两条 `E4B_DONE`） | 10（仅一条 `assistant_message`） |
| `observation_basis` 长度 | 331 字符，超 280 上限 | 235 字符，符合上限 |
| 上下文配置 | bench 默认 `32768 / 200000`，需 extra-arg 覆盖 | `context_window_source=models_endpoint`，自动收敛为 `32768 / 8192` |
| 模型调用 | 3 次，prompt 1809+1865+2053，completion 35+159+5 | 3 次，prompt 1833+1889+2061，completion 35+142+5 |
| 运行总耗时 | 14.164 s（复用旧镜像） | 17.923 s（含 6.473 s 增量镜像构建；不含构建 11.450 s） |

本次 Agent 契约通过的直接原因是模型这次写出的 `observation_basis` 为 235 字符，而不是校验器拦截后重试。`write_file` 契约校验的拒绝路径已在单元测试中验证：

- 331 字符被拒绝，错误信息包含 `observation_basis has 331 characters; limit is 280`，且文件不落盘；
- 缺键/多键、非法 JSON、重复键被拒绝；
- `edit_file` 结果超限被拒绝，原文件保持不变。

单元测试合计 36 条全部通过：上下文管理 22 条、类型化工具结果 4 条、输出契约与系统提示 10 条。

---

## 7. 结论与局限

1. v0.2.3 修复了 E8 暴露的 P0、P1、P2 问题。本次复测 Harness 层 7/7、Agent 层 4/4，总分 100.00，归因 `clean`。
2. 归一化 `tool_result` 现在同时包含 `exit_code`、`is_error`、`status`，规则判据和 rubric 判据都能读取；`assistant_message` 去重后归一化事件为 10 条。
3. 上下文窗口自动发现生效：没有传 extra-arg，`context_window_source=models_endpoint`，32k 模型首请求成功。
4. 判官模型仍与被测模型相同（Qwen3-30B，temperature=0），且只跑了 E8 一道题。4 条 rubric 本次全部通过，但小模型自评存在波动；对外结论建议使用独立判官模型并扩大题目数量。
5. 本次 `write_file` 契约校验未实际拦截模型输出，原因是模型这次直接写出 235 字符；拦截行为由单元测试验证，后续应在其他任务或多次运行中继续观察。
6. 镜像 reference 前缀 `0.2.0` 是 bench 适配器的标签规则，容器内实际包版本为 `0.2.3`；如需让镜像标签也反映版本，需在 bench 适配器侧调整。

---

## 8. 产物索引

| 内容 | 路径（相对 `eval/tracetrial-e8/`） |
| :--- | :--- |
| 修复前评测报告 | `TraceTrial-E8-评测报告.md` |
| 修复后评测报告（本文件） | `TraceTrial-E8-评测报告-v0.2.3.md` |
| 修复变更记录 | `P0-修复变更记录.md` |
| 本次运行目录 | `runs/E8-exit-code-masked-by-output-001__agentharness__Qwen3-30B-A3B-Instruct-2507__a75d4607/` |
| 本次 `result.json` | 运行目录下 `result.json` |
| 本次官方 HTML 报告 | 运行目录下 `report.html` |
| 本次逐项评分 | 运行目录下 `artifacts/llm_judge/score.md`、`artifacts/llm_judge/combined_score.json` |
| 本次规则判分 | 运行目录下 `artifacts/verifier_output/score.json` |
| 本次归一化 trace（10 事件） | 运行目录下 `artifacts/container/trace/run-196568737bde4ac89a1bff400134e193/events.json` |
| 本次原生轨迹 | 运行目录下 `artifacts/container/trace/run-196568737bde4ac89a1bff400134e193/native-trace/trace.jsonl` |
| 本次模型 API 抓包 | 运行目录下 `artifacts/container/provider_requests/events.jsonl` |
| 本次 Agent 产物 | 运行目录下 `agent/workspace/output/exit-observation.json` |
| 版本记录 | 仓库根目录 `agent-harness-changelog.html` |
