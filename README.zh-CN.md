# FaultReplay Agent

FaultReplay Agent 在回放预算内缩减事件日志，保留能触发同一断言失败的输入序列，并导出 pytest 回归测试。

[English](README.md) · [变更记录](CHANGELOG.md) · [MIT](LICENSE)

![15 条采集记录缩减成仍然能复现走廊灯故障的 3 条 motion 事件](docs/reduction.png)

```sh
python -m pip install -e ".[test]"
faultreplay demo
```

需要 Python 3.11 或更新版本。安装完成后，演示和测试均可离线运行，无需 API Key。

[v0.3.0 变更记录](CHANGELOG.md) · [走廊灯演示证据](docs/corridor-demo.md)

```text
Original log: 15 records (13 replay inputs)
Target: corridor.turn_on_once | light.turn_on [0, 500) ms <= 1
Status: complete; replays: 18/100
Manifest: faultreplay-output/current.json
Report: faultreplay-output/.runs/<run-id>/report.md
Reduced inputs: 3 (motion-01, motion-02, motion-03)
Observed light.turn_on at [50, 250] ms (original) and [50, 250] ms (reduced)
Single-deletion verified: yes
Verify exported regression: python -m pytest -q "faultreplay-output/.runs/<run-id>/test_regression.py"
```

## 验证走廊灯回归测试

导出的 `test_regression.py` 用相同的断言分别测试 `original.jsonl` 和 `reduced.jsonl`。断言规定在 `[0, 500)` 毫秒内最多发出一次 `light.turn_on`。

可复制演示打印的 pytest 命令，也可以通过当前清单定位测试。以下是 Bash 命令，两行可分别运行。

```sh
regression="$(faultreplay current regression)" && python -m pytest -q "$regression"
regression="$(faultreplay current regression)" && python -m pytest -q "$regression" -p faultreplay.pytest_plugin --faultreplay-simulator faultreplay.corridor:BUGGY
```

| 模拟器 | 原始日志与缩减日志的开灯时间 | pytest 实际结果 |
| --- | --- | --- |
| 修复版（导出测试的默认值） | 均为 50 ms | `2 passed` |
| 故障版 | 均为 50、250 ms | `2 failed`，两例均违反 `corridor.turn_on_once` |

将生成的测试移入项目时，把 `original.jsonl`、`reduced.jsonl`、`initial_state.json` 和 `assertions.json` 一起复制到测试文件所在目录，并安装 FaultReplay Agent 和相应的模拟器适配器。源示例位于 `src/faultreplay/examples/corridor/`。

## 贴近真实复杂度的 128 条日志示例：消息队列重试与过期提交故障

为展示更大规模日志下的预算优势，[examples/queue-retry](examples/queue-retry/README.md) 构造了一个包含 **128 条记录（126 条回放输入 + 2 条历史输出）** 的消息队列 Worker 租约超时与过期提交（缺少 fencing token）故障场景，混入 6 类运维背景流量及共享相同事件类型的无关订单干扰事件，真正致障因果链仅为 4 条输入事件。

![128 条消息队列重试日志上 FaultReplay 与 ddmin 的实测对比：FaultReplay 仅用 56 次回放完成 126 -> 4 验证缩减，ddmin 需要 426 次](docs/queue-retry-comparison.png)

| 回放预算（`repeats=2`） | FaultReplay 离线缩减 | `ddmin` 基线 |
| --- | --- | --- |
| 30 | 剩余 6 条（`30/30`） | 剩余 94 条（`30/30`） |
| 100（默认） | **保留 4 条（`56/100`，完成且逐条验证）** | 剩余 55 条（`100/100`，预算耗尽） |
| 500 | **保留 4 条（`56/500`，完成且逐条验证）** | 保留 4 条（`426/500`，完成） |

运行 `python examples/queue-retry/compare_ddmin.py` 可一键复现以上实测对比数据。

## 接入自己的事件日志

JSONL 每行包含唯一的 `id`、非负整数 `offset_ms`、事件 `type` 和对象 `payload`。按 `offset_ms` 升序写入日志，同一时间戳的事件按文件顺序执行。`direction` 默认为 `input`。用 `"direction":"output"` 标记历史输出，供报告展示。每轮回放从初始状态的副本和 0 毫秒开始，按事件的原始偏移更新虚拟时钟并注入输入事件。

```jsonl
{"id":"motion-01","offset_ms":50,"type":"sensor.motion","payload":{"active":true}}
{"id":"history-on-01","offset_ms":50,"type":"light.turn_on","payload":{"light":"corridor"},"direction":"output"}
```

初始状态是 JSON 对象，例如 `{"motion": false}`。断言文件包含一个或多个计数断言，并用 `target_assertion_id` 选定需要复现的故障。`window_ms` 包含起点，排除终点。

```json
{
  "target_assertion_id": "corridor.turn_on_once",
  "assertions": [
    {"id": "corridor.turn_on_once", "output_type": "light.turn_on", "window_ms": [0, 500], "max_count": 1}
  ]
}
```

在可导入的 Python 模块中定义 `faultreplay.replay.Adapter` 实例。`Adapter` 的 `create(initial_state)` 每轮创建一个模拟器。模拟器实现 `handle(event, clock)`，用 `clock.now_ms` 读取当前虚拟时间，用 `clock.emit(output_type, payload)` 发出当前时刻的输出。可选的 `validate_initial` 和 `validate_event` 在首次回放前校验模拟器的输入。

```sh
faultreplay reduce --events events.jsonl --initial-state initial_state.json --assertions assertions.json --simulator my_app.replay:BUGGY --regression-simulator my_app.replay:FIXED --max-replays 100 --output replay-result
```

`--regression-simulator` 指定导出测试默认使用的适配器，省略时沿用 `--simulator`。CLI 退出码 `0` 表示导出了回归测试，`1` 表示本次运行只导出诊断报告，`2` 表示参数、输入或写入错误。

## 复用输出目录

每次运行将报告和可选的 pytest 回归包写入 `--output` 下的 `.runs/<run-id>/`。本轮文件写完后才更新 `current.json`，清单里的路径相对于输出目录。此前的运行仍可按运行 ID 查阅。只生成诊断报告时，当前清单只列出本轮报告。发布失败时，上一份清单继续指向完整产物。

`faultreplay current report --output replay-result` 打印当前报告的绝对路径。`faultreplay current regression --output replay-result` 打印 CI 应运行的测试的绝对路径，当清单只有诊断报告时返回 `1`，标准输出为空。两个命令均可接收相对的输出目录。复用 v0.1 创建的目录时请从清单取产物，原来直接写在输出根目录中的文件仍在原位。

## 模型与回放预算

FaultReplay 内置零三方依赖的 OpenAI 兼容 Responses API 适配器（`faultreplay.openai:suggest`），无需额外安装 SDK 即可开箱体验 LLM 辅助事件缩减：

```sh
OPENAI_API_KEY="sk-..." faultreplay demo --model faultreplay.openai:suggest
```

`faultreplay.openai:suggest` 支持以下环境变量：
- `OPENAI_API_KEY`（必填）
- `OPENAI_BASE_URL`（可选，默认 `https://api.openai.com/v1`，自动兼容误填的末尾 `/responses`）
- `OPENAI_MODEL`（可选，默认 `gpt-5.4-mini`）
- `OPENAI_TIMEOUT`（可选正数秒数，默认 `45`）

你也可以传入自定义的 `--model my_app.model:suggest` 回调函数。`suggest(system_prompt, message_json)` 接收运行时提示词，以及目标断言、当前事件的 ID 与摘要、当前观测和最近的回放结果。它返回形如 `{"remove_ids":["temp-01","temp-02"]}` 的 JSON 文本。程序校验建议并自行执行回放。模型加载失败、调用异常或建议无效时，使用确定性策略依次尝试事件类别、连续区段和逐条删除。

`--max-replays` 默认是 100，包含基线、候选和最终复核的实际运行次数。每次判断默认回放两次，比较输出事件的时间、类型与内容。可用 `--replay-repeats` 增加次数。候选必须正常结束并稳定违反目标断言。异常或观测不一致时记为无法判定。基线无法稳定复现时，报告原始观测并结束。每次尝试删减前会预留一轮完整复核的预算。

预算不足时，`report.md` 列出本轮找到且验证过的最短序列，以及尚待检查的删除批次。报告还会标出回放无法判定的批次。只有对当前序列的每一种单事件删除都得到稳定结果且目标断言均未失败，报告才会显示 `Single-deletion verified: yes`（逐条删除已验证）。

```sh
python -m faultreplay.benchmark --seeds 0 1 2 --max-replays 150 --replay-repeats 5
```

基准在同一组合成日志上对照离线缩减策略与 ddmin。JSON 记录随机种子、原始和保留事件数、实际回放次数、基线及最终复现率。样例中的无关事件按类型聚集，结果适用于这组负载。

上述命令中，离线策略三个确定性案例均在 40 次回放内从 27 条缩为 3 条。相同的 150 次预算下，ddmin 分别保留 17、6、9 条。三个间歇性案例的基线复现次数分别为 3/5、4/5、3/5，两种策略均停止缩减。

[独立 webhook 示例](examples/webhook-service/README.md) 可以复制到其他项目目录，演示应用、薄适配器与导出的 pytest 如何配合。

## 开发验证

```sh
python -m pytest -q
faultreplay demo --max-replays 8 --output faultreplay-output/budget-8
```

GitHub Actions 在 Ubuntu 和 Windows 的 Python 3.11、3.12 与 3.13 上运行 `ruff` 静态检查、测试套件、离线演示和生成的回归测试。测试套件用模拟模型验证建议、回放反馈和离线回退，也验证导出的测试会在故障版和修复版上分别得到预期结果。

## 发布到 PyPI

`.github/workflows/publish.yml` 采用手动触发（`workflow_dispatch`），防止误操作直接向公共 PyPI 发包。首次发布前需完成：

1. 确认 `faultreplay-agent` 包名在 PyPI 上可用或已归属当前账号。
2. 在 GitHub 仓库设置中创建名为 `pypi` 的 Environment。
3. 在 PyPI 登记 `.github/workflows/publish.yml` 与 `pypi` Environment 的 OIDC Trusted Publisher。

## 免克隆运行

GitHub Release 里的 wheel 可以直接跑 demo，这也是 CI 验证的路径：

```sh
uvx --from https://github.com/hhxx6666/faultreplay-agent/releases/download/v0.4.0/faultreplay_agent-0.4.0-py3-none-any.whl faultreplay demo
```

以后把包发到 PyPI，就能用更短的 `uvx --from faultreplay-agent faultreplay demo`；在 PyPI 项目存在之前，这种写法会报找不到包，用上面的 release 地址即可。

## 许可

[MIT](LICENSE)
