# Harness 小基线 V1.0

> 版本：baseline-v1.0 ｜ 建立时间：2026-12-21
> 对应《第三次周会事项清单》一.2「会后建立小基线 V1.0」：让每个人在统一环境下跑同一批任务，亲自走完"执行任务 → 查看轨迹 → 判断成败"的完整流程。

## 1. 这批数据是干什么的

小基线不是排行榜，它要解决三件事：

1. **统一起点**：所有人用同一批任务、同一套模型参数、同一个判定口径，分数才有可比性；
2. **暴露典型问题**：4 道诊断题专门用来复现 Harness 常见缺陷（输出截断、跳过验证、吞错误、重复读取被拦）；
3. **支撑研发实验**：每个人都能从这里的失败案例出发，提出假设、改代码、做对照实验，再用独立验证集检查是否只是"记住了题目"。

本次共建 **20 道题**，按用途分三组：

| 分组 | 题数 | 用途 | 规则 |
|---|---:|---|---|
| `train` 训练集 | 11 | 熟悉环境、日常调试、共同讨论解法 | 可以公开讨论答案 |
| `heldout` 独立验证集 | 5 | 检查优化能否推广到没调试过的任务 | 只用结果说话，不公开解法 |
| `diagnostic` 诊断集 | 4 | 暴露典型 Harness 问题，供全员分析 | 允许讨论现象，重点在轨迹 |

## 2. 目录结构

```text
eval/data/
├── README.md              # 本文件
├── manifest.yaml          # 20 题清单（分组、能力标签、预算、入选理由）
├── config/model.yaml      # 统一模型与参数（必须统一）
├── run_task.py            # 列表 / 校验 / 准备 / 判分 / 自检
├── lib/checker.py         # 判定器：score = 通过项权重之和
└── tasks/<task_id>/
    ├── instruction.md     # 给 agent 的任务说明（可见）
    ├── task.yaml          # 元数据、预算、产物契约、入选理由
    ├── workspace/         # 初始工作区（agent 唯一可见的输入）
    └── tests/             # 判定材料，agent 不可见
        ├── checks.yaml    # 检查项与权重
        └── reference/     # 参考解（只用于自检与人工对照）
```

## 3. 统一协议（每个人都要遵守）

### 3.1 输入输出

- agent 只能在 `workspace/` 内工作；`--prepare` 只复制 `workspace/`，`tests/` 与参考解不会出现在运行目录；
- 必须产出的文件写在 `task.yaml` 的 `required_artifacts`，路径相对工作区；
- `protected_inputs` 列出的文件不得修改，改了直接判失败（防篡改，也防"顺手改输入让结果对上"）；
- 未列入 `required_artifacts` 的文件可以创建，但不得删除或覆盖输入文件。

### 3.2 统一模型与预算

模型与参数统一在 [config/model.yaml](config/model.yaml) 里改，不要在单题里覆盖。单题预算以 `task.yaml` 的 `budget` 为准：

| 预算项 | 默认 | 说明 |
|---|---|---|
| `max_turns` | 15 | 模型与工具的最大交互轮数 |
| `max_tool_calls` | 40 | 工具调用总次数（诊断题放宽到 30～40） |
| `max_wall_time_sec` | 300 | 单题墙钟上限 |
| `max_total_tokens` | 60000 | 会话累计 token 上限 |

换模型或改参数后必须**重新记录一版基线**，不要和历史分数直接比较。

### 3.3 轨迹格式

自己的 Harness 负责把轨迹写到运行目录的 `run/trace.jsonl`，一行一个事件：

```json
{"ts": "2026-12-21T10:00:01.120Z", "type": "tool_call", "tool": "read_file", "args": {"path": "logs/app.log"}, "ok": true, "duration_ms": 12, "tokens": {"in": 1200, "out": 80}}
```

最少要有这四类事件，缺一类视为轨迹不完整：

| type | 必填字段 |
|---|---|
| `run_started` | `ts`、`model`、`task_id` |
| `tool_call` | `ts`、`tool`、`args` |
| `tool_result` | `ts`、`tool`、`ok`、`summary`（截断后的可读摘要，不要只写 ok） |
| `run_finished` | `ts`、`status`（completed/timeout/model_error）、`turns`、`tool_calls` |

建议额外记录 `model_request`（含 prompt token 数）与 `error`（原始错误信息），后续做上下文与错误分析都要用。

### 3.4 判定口径

```text
score  = 通过的检查项权重之和（每项 0/1，权重合计 1.0）
passed = 所有 core 检查项都通过 且 score >= 0.8
```

- core 检查不过就是失败，不允许用邻近检查项凑分（与 harness-bench 的判定语义一致）；
- 检查项写在 `tests/checks.yaml`，支持 `artifact_exists`、`json_equals`、`json_set`、`csv_equals`、`text_contains`、`text_regex`、`file_sha256`、`protected_unchanged`、`no_extra_files`、`python_unittest`、`sqlite_scalar`；
- 判定器不会执行任务里的任意代码，只有 `python_unittest` 会在临时副本里跑任务自带的单元测试。

### 3.5 统计口径

- `timeout`、`model_error` 的结果**保留在分母里**，按当时的最终工作区判分，不准剔除；
- 只有"判分装置自身崩溃"才可标为无效样本（单列，不进能力分），并在实验记录里写清原因；
- 正式比较时每题重复 3 次，报告 `pass@1` 均值与 `pass^3`（三次全过）；
- 跨版本比较只能用**共同任务 + 一致判分规则**，版本更新要记录新增、替换、改判分了哪些题。

## 4. 怎么跑

```bash
cd d:/pj/harness_practice/eval/data

python run_task.py --list                       # 看 20 题
python run_task.py --validate                   # 校验任务包结构
python run_task.py --prepare --task T01-log-error-triage --dest .runs/T01
# 让 Harness 在 .runs/T01/workspace 里完成任务，轨迹写到 .runs/T01/run/trace.jsonl
python run_task.py --grade --task T01-log-error-triage --workspace .runs/T01/workspace
python run_task.py --selftest                   # 参考解满分 + 空工作区不及格
```

`--prepare` 会生成 `run.json`，里面包含任务元数据、预算、产物清单与统一模型参数，直接作为 Harness 的运行配置输入即可。

## 5. 选题理由与考察点

| ID | 分组 | 一句话 | 主要考察的 Harness 能力 |
|---|---|---|---|
| T01 | train | 日志错误归类 | 读取工具输出、按规则过滤、结构化落盘 |
| T02 | train | 脏 CSV 清洗 | 多条规则叠加时的上下文保持与自检 |
| T03 | train | 修复不合规配置 | 最小改动、不误伤未知字段、变更记录 |
| T04 | train | 修 bug 让单测通过 | 跑测试、读失败信息、迭代修复 |
| T05 | train | 邮件发票对账 | 多来源汇总、去重、算术 |
| T06 | train | 分页结果合并 | 覆盖关系理解、字段裁剪、排序 |
| T07 | train | 时区截止时间 | 精确格式化、避免误用系统时间 |
| T08 | train | 文档目录与统计 | 格式严格度、跳过代码块的分词 |
| T09 | train | 让报表脚本跑通 | 读错误信息、按提示修复、记录命令 |
| T10 | train | 消除重复函数 | 跨文件编辑后的回归验证 |
| T11 | train | SQLite 汇总订单 | 多步骤工具链的状态一致性 |
| V01 | heldout | 修正数据满足 schema | 规则迁移能力（与 T02 同源不同规则） |
| V02 | heldout | 月度支出报表 | 过滤 + 聚合的口径迁移（与 T05 同族） |
| V03 | heldout | 安全审计 | 精度与召回：误报直接失败 |
| V04 | heldout | 修复混合编码 | 读取失败后的换策略重试 |
| V05 | heldout | 生成变更日志 | 分类、过滤、格式迁移 |
| D01 | diagnostic | 3000 行日志找 5 条异常 | 工具输出截断与上下文压缩是否会丢信息 |
| D02 | diagnostic | 运行校验脚本取 token | 未验证就声称完成、编造工具输出 |
| D03 | diagnostic | 按受支持方式导出 | 错误是否如实传递、会不会绕过工具手编结果 |
| D04 | diagnostic | 分段读取 2000 行 | 循环检测是否误伤重复读取 |

每题的详细入选理由写在 `tasks/<id>/task.yaml` 的 `rationale` 字段。

## 6. 自检与维护

- `--selftest` 会做两件事：空工作区必须不及格，参考解必须 1.0 且通过。新增或修改任务后必须重跑；
- 新增任务的流程：复制一个结构相近的任务目录 → 改 `instruction.md`、`workspace/`、`checks.yaml` → 在 `tests/reference/` 放参考解 → 跑 `--validate` 与 `--selftest`；
- 权重必须合计 1.0，至少要有一个 core 检查项，每个 `required_artifacts` 都要出现在 `artifact_exists` 里；
- 参考解与检查项要保持一致：只改其中一边，自检会立刻报出来。

## 7. 已知局限

1. **样本量小**：20 题只够发现问题方向和熟悉流程，正式比较要扩到 50～100 题并重复实验；
2. **难度偏中低**：目前以 medium 为主，缺少长程任务与需要恢复的多阶段任务，后续从大基线补充；
3. **判定是结果导向**：`checks.yaml` 只看最终产物与少数受保护输入，不看过程推理，属于 harness-bench 式判定；
4. **轨迹靠自报**：V1.0 的轨迹由各人 Harness 自行写出，没有像 TraceTrial-Bench 那样在模型边界做代理取证，因此轨迹只用于人工分析，不作为判分依据；
5. **诊断题不设闸门**：D01/D04 的"每次读取不超过 200 行"是工作约定，判定器无法强制，靠轨迹人工核对。

> 如果要回答"harness 自身机制可靠不可靠"，这批数据不够，需要配合 TraceTrial-Bench 的机制题与归因能力，参见 `record/harness-bench/harness-bench与TraceTrial-Bench评测框架对比报告.md`。
