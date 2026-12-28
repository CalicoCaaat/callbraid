# CallBraid

**Agent 同时执行几个工具最合适？** 先记录一次真实执行，再离线模拟不同的并发上限。回放不会重复调用模型和工具。

[English](README.md) · [下载交互式演示](https://github.com/CalicoCaaat/callbraid/releases/latest/download/callbraid-demo.html) · [追踪格式与算法](docs/trace.md) · [MIT 许可证](LICENSE)

## v0.9 约束强化学习与不确定性感知调度

调度器用时序差分学习连续决策的影响，自适应调整成本惩罚，使用贝叶斯后验与 CVaR 筛选高风险方案。历史日志采集和在线执行共享总预算。

```sh
python -m callbraid risk --rounds 10 --target 1000 --tail-ms 110
python -m benchmarks.risk_stats
```

在源码目录运行后，打开 **out/risk/report.html** 查看风险判断，打开 **out/risk-comparison.html** 查看 13 组配置与置信区间。两条命令均离线运行。

与同预算的 v0.8 对比，模拟中最慢 10% 任务的平均耗时减少 4.54 ms，整体平均耗时增加 1.47 ms，综合得分没有明确提升。DeepSeek 实测扩大至 120 组配对任务，其中 118 组选择相同。采用共同结果回放后，短任务流上的通过率差异消失。

[中文实验报告](benchmarks/RISK.md) · [算法与接口](docs/risk.md) · [下载双语看板](https://github.com/CalicoCaaat/callbraid/releases/download/v0.9.0/risk-comparison.html)

## v0.8 成本约束与离线策略评估

为一批智能体任务设置总预算。调度器先为剩余轮次预留基础方案的开销，再按实际消耗调整后续选择。已有随机日志时，可通过 IPS、SNIPS 和双重稳健估计评估固定策略，用历史数据初始化在线学习。

```sh
python -m callbraid budget --rounds 8 --target 1000
python -m benchmarks.budget_stats
```

两条命令都可在源码目录中离线运行。打开 **out/budget/report.html** 查看账本，或在 **out/budget-comparison.html** 中切换 15 种配置，查看配对差值和置信区间。

与 v0.7 相比，完整版本平均少用 **16.7%** 的模拟 token，耗时增加 **12.3%**。120 条模拟任务流均满足预算。预算约束依赖可信的成本上界和完整的用量记录。DeepSeek 小样本实测中，专门采集日志的开销超过本批任务节省的用量。

[中文实验报告与原始数据](benchmarks/BUDGET.md) · [算法与接口](docs/budget.md) · [下载双语交互看板](https://github.com/CalicoCaaat/callbraid/releases/download/v0.8.0/budget-comparison.html)

## v0.7 上下文感知、安全探索与 Pareto 筛选

调度器按输入长度和运行前的压力估计分别学习，限制每组的探索次数。当新方案触发风险限制时，下一轮回退到基线。可以指定相关任务作为迁移来源，经验的影响随本地反馈增加而减弱。选择前先比较耗时、P95、成本和工作位占用率，排除被其他已知方案全面超越的选项。

```sh
python -m callbraid context --scope source --out out/source
python -m callbraid context --scope target --transfer-from source --resume out/source/state.json --out out/target
python -m benchmarks.dashboard --context
```

以上命令在 Python 3.11+ 源码目录中离线运行。打开 `out/target/report.html` 查看调度前的候选前沿和限制原因。打开 `out/context-comparison.html` 切换版本与消融组，点击轮次查看具体决策。

![上下文调度、四组消融和逐轮选择](docs/context-zh.png)

本地四组场景中，相对 v0.6，目标任务平均耗时降低 30.2%，模拟 Token 增加 61.8%。若专为这批任务采集迁移经验，计入采样后总耗时增加 1.1%。安全探索能限制试跑次数，无法保证每次试跑都符合耗时和费用目标。真实 DeepSeek 样本每版各 6 轮，新版平均得分低 3.0%。

[下载交互看板](https://github.com/CalicoCaaat/callbraid/releases/download/v0.7.0/context-comparison.html) · [算法、迁移和接口](docs/contextual.md) · [版本对照、消融与原始数据](benchmarks/CONTEXT.md)

## v0.6 多目标优化与在线学习

用端到端耗时、任务 P95、调用成本和工作位占用率四项权重表达偏好。调度器每轮从允许的方案中选择一个，执行完成后更新估计。旧经验逐轮衰减，原有并发控制、节点配额和过载保护继续生效。

```sh
python -m callbraid learn --priority budget --rounds 8 --out out/learn
python -m callbraid learn --priority budget --resume out/learn/state.json --out out/resumed
python -m benchmarks.dashboard --online
```

在源码目录使用 Python 3.11 或更高版本，以上命令全部离线，示例用量为模拟值。可将优先级改为 `speed` 或 `balanced`。打开 `out/online-comparison.html` 后点击任意轮次，可查看实际选择、得分、用量和耗时。

![成本优先场景的在线学习轨迹](docs/online-zh.png)

持续限容时，新版比 v0.5 默认方案平均快 27.5%。速度优先且默认方案已经最快时，探索开销使平均耗时增加 45.8%。真实 DeepSeek 实测中，默认方案每轮使用 116 Tokens，在线学习平均使用 68.5，直接固定短提示词则只用 59。已知最佳方案或仅运行一次时，建议直接使用固定配置。

[下载交互式看板](https://github.com/CalicoCaaat/callbraid/releases/download/v0.6.0/online-comparison.html) · [算法与 API](docs/learning.md) · [完整实验和原始数据](benchmarks/ONLINE.md)

## v0.5 历史可信度与跨节点调度

从源码目录运行以下命令，需要 Python 3.11 或更高版本。全程离线，无需模型密钥。

```sh
python -m callbraid cluster --out out/cluster
python -m callbraid report examples/dynamic-recovery.json -o out/recovery.html
python -m benchmarks.dashboard --dynamic
```

第一条命令会启动两个独立工作进程，分工计算库存，打开 `out/cluster/report.html` 可以查看每个任务的执行节点。第二条命令生成一次容量下降再恢复的执行报告。第三条命令生成可切换中英文的对比看板。

- **历史可信度** 综合轨迹年龄、健康比例、有效样本量和不同批次数。可信度不足时从保守并发开始。
- **在线降级与恢复** 设置延迟目标后，仍在执行的请求超出目标就会触发降级。连续健康完成后再逐步提高并发。
- **跨节点协同** 按角色、空闲工作位和资源余量分配任务。工作节点独立校验配额，跨主机使用 SSH 端口转发。任务发出后若响应丢失，调度器会停止自动重试。

![历史过期场景的任务 P95 对比](docs/dynamic-zh.png)

在旧历史与容量下降叠加的实验里，任务 P95 降低 60.0%，整批耗时增加 4.7%。双进程负载倾斜实验耗时降低 20.2%。DeepSeek 实测每版各 3 轮，v0.5 耗时中位数增加 17.8%。节点实验使用同一台电脑上的两个 TCP 工作进程，尚未测量物理多机网络性能。

[下载新版看板](https://github.com/CalicoCaaat/callbraid/releases/download/v0.5.0/dynamic-comparison.html) · [跨主机部署与算法](docs/cluster.md) · [对照实验和原始数据](benchmarks/DYNAMIC.md)

## v0.4 多智能体协同与预测式调度

先让三个智能体分别核算两个仓库的库存和预留量，再由第四个智能体汇总，验证可用库存为 24。在源码目录用 Python 3.11 或更高版本执行以下命令，默认离线，无需密钥。

```sh
python -m callbraid team --out out/team
python -m callbraid team --history out/team/trace.json --out out/warm
python -m benchmarks.dashboard --teams
```

打开 **out/warm/report.html** 查看每个角色的预计耗时、交接关系和并发调整。任务可以同时申请服务名额和多份内存配额，全部满足后才启动。各服务独立调整并发，提供历史记录后，调度器还会优先启动预计耗时最长的依赖链。配额由单进程统一管理，实际设备分配由调用方负责。

![混合负载下四种调度策略的对比](docs/team-zh.png)

4 个本地模拟场景中，预测模式有 3 个比 v0.3 快。服务容量从 6 降至 2 时，沿用旧历史比 v0.4 冷启动慢 38.1%。更换服务或调整配额后，建议先去掉 `--history` 重新采样。真实 DeepSeek 实验每版各 3 轮，总耗时中位数降低 17.3%，单任务 P95 却升高了。校准开销单独列出。

[下载交互式对比看板](https://github.com/CalicoCaaat/callbraid/releases/download/v0.4.0/team-comparison.html) · [查看团队接口示例](docs/teams.md) · [实验设计和原始数据](benchmarks/TEAMS.md)

## v0.3 自适应并发调度

![容量变化场景下的并发调整记录](docs/adaptive-zh.png)

开启自适应后，工具运行稳定时逐步增加并发。工具超时、明确报告过载，或在满载时连续两次超出延迟目标，调度器就会将并发上限减半，最低为 1。已经启动的任务继续运行。原来的固定并发仍是默认行为。

```sh
python -m callbraid demo --adaptive --workers 8 --start 2 --target-ms 200
python -m callbraid report examples/adaptive-trace.json -o out/adaptive-report.html
python -m benchmarks.dashboard
```

打开 `out/comparison.html` 查看 135 次本地实验和 9 次 DeepSeek 实测。[直接下载对比看板](https://github.com/CalicoCaaat/callbraid/releases/download/v0.3.0/comparison.html) · [实验设计、原始数据和复现说明](benchmarks/README.md)

| 48 个本地模拟工具 | 固定 4 并发 | 自适应 | 实测最快固定档位 |
|---|---:|---:|---:|
| 容量充足 | 373 ms | 277 ms | 8 并发，184 ms |
| 稳定限容 | 569 ms | 658 ms | 3 并发，491 ms |
| 容量变化 | 869 ms | 814 ms | 3 并发，704 ms |

每组重复 5 次，表中为端到端耗时中位数。已知合适并发上限时建议优先使用固定并发。需要根据超时或服务压力调整并发时，可对 `run()`、`dispatch()`、`agent()` 传入 `adaptive=Adaptive(start=2, target_ms=50)`。同一 Agent 会话跨轮次保留反馈状态，模型请求耗时不参与工具调节。

实测使用 3 个模拟库存查询。串行、自适应、固定 3 并发的工具阶段耗时中位数分别为 390、251、128 ms。各组仅 3 次，模型和网络耗时波动较大。可执行 `python -m callbraid report examples/adaptive-live.json -o out/adaptive-live.html` 离线查看。若要重新发起付费请求，设置密钥后执行 `python -m callbraid live --adaptive --workers 3 --start 1`。

## 真实模型调用

![DeepSeek 发起三次并行查询并根据结果回答](docs/model-zh.png)

这次实测中，DeepSeek 用两轮请求完成了库存核对。第一轮同时请求 3 次本地模拟查询，第二轮根据 12、7、4 三个库存数给出总数 23。总耗时 3.08 秒，其中模型请求占了 2.95 秒。按相同耗时回放，单并发约需 3.33 秒。这个例子说明了为什么工具并发增加到三倍，整个任务也只加速约 1.08 倍。

[下载实测报告](https://github.com/CalicoCaaat/callbraid/releases/download/v0.2.0/deepseek-report.html)，或者在仓库根目录执行以下命令，离线重建这次记录，无需密钥。

```sh
python -m callbraid report examples/deepseek-trace.json -o out/recorded.html
python -m callbraid stats examples/deepseek-trace.json
```

### 用自己的密钥验证

下列命令会发起**付费请求**。可设置环境变量 `DEEPSEEK_API_KEY` 后执行 `python -m callbraid live`，也可以给出仓库外的 UTF-8 单行密钥文件路径。请勿将密钥内容粘贴在命令或代码中。

```sh
python -m callbraid live --key-file ../my-deepseek-key.txt
```

程序会在 `out/live` 中生成报告和追踪文件。默认使用 DeepSeek 官方的 `deepseek-flash` 别名，关闭思考模式。本次测试时该别名指向 V4.1-Flash-1214，后续可能随服务更新。库存示例最多允许 4 次模型请求、3 次工具调用，每次请求的输出上限为 512 token。模型会收到固定的示例问题、工具定义和虚构库存结果。

也可设置独立的 `OPENAI_API_KEY`，执行 `python -m callbraid live --provider openai --model YOUR_MODEL_ID`。模型需支持 Chat Completions 函数调用。OpenAI 接口仅做了模拟测试。详见[自定义工具代码](examples/model_loop.py)和[模型接入指南](docs/model-loop.md)。

## 快速开始

需要 Python 3.11 或更高版本。运行时只用标准库，示例不需要 API Key。

```sh
git clone https://github.com/CalicoCaaat/callbraid.git
cd callbraid
python -m callbraid demo
```

用浏览器打开 `out/report.html`，点击右上角的「中文」。也可以直接下载上方的单文件演示，用浏览器打开。

演示用 9 个模拟工具完成一次代码审查。试着把并发上限从 1 调到 4，再调到 9。你会看到后半段几乎没有加速，因为生成总结前必须先拿到审查结果。点击「Find duplicates」可以查看第一次失败、等待退避和第二次成功的耗时。

```sh
python -m callbraid demo --workers 2 --out out/two
python -m callbraid stats out/trace.json
python -m callbraid report out/trace.json -o out/rebuilt.html
```

第二条命令输出实测时间、最长依赖链和各并发数的模拟耗时。最后一条命令从已有记录生成独立报告。报告不加载外部脚本、字体或分析服务。

## 在项目中使用

可在仓库根目录执行 `python -m pip install .`，也可从 [Releases](https://github.com/CalicoCaaat/callbraid/releases) 下载 wheel 安装。

### 直接处理模型的工具请求

```python
import asyncio
from callbraid import dispatch

async def stock(sku):
    return {"available": {"mug": 12, "hat": 3}[sku]}

calls = [
    {"id": "a", "type": "function",
     "function": {"name": "stock", "arguments": '{"sku":"mug"}'}},
    {"id": "b", "type": "function",
     "function": {"name": "stock", "arguments": '{"sku":"hat"}'}},
]
batch = asyncio.run(dispatch(calls, {"stock": stock}, limits={"stock": 2}, timeout=5))
print(batch.messages)
```

把示例中的 calls 换成模型返回的 Chat Completions 格式工具调用列表。即使工具完成顺序不同，返回给模型的消息仍按请求顺序排列。调度前会检查函数注册、调用 ID、JSON 格式和参数绑定。具体参数值、权限和副作用由工具实现检查。只将已经授权且相互独立的调用放在同一批次。[完整示例](examples/chat_tools.py)

### 声明工具依赖关系

```python
import asyncio
from pathlib import Path
from callbraid import Tool, run, render

async def issue(_):
    return "支持 CSV 导出"

async def ci(_):
    return "12 项测试通过"

async def brief(inputs):
    return f"{inputs['issue']}，{inputs['ci']}"

result = asyncio.run(run([
    Tool("issue", issue, pool="git", timeout=5, retries=1),
    Tool("ci", ci, pool="git"),
    Tool("brief", brief, needs=("issue", "ci")),
], workers=4, limits={"git": 2}, title="发布检查"))

if result.ok:
    print(result.values["brief"])
Path("review.html").write_text(render(result.trace), encoding="utf-8")
```

| 参数 | 作用 |
|---|---|
| workers | 整个任务图允许同时运行的工具数，默认 4 |
| limits / pool | 限制同一服务的并发数。某个资源池满时，其他可运行的工具仍可启动 |
| needs | 直接依赖的名称。依赖失败时跳过下游，互不依赖的分支继续执行 |
| timeout | 单次尝试的超时秒数，默认不设限。工具需要配合异步取消 |
| retries | 额外重试次数，默认 0。建议只对幂等操作启用 |
| retry_on | 默认仅重试 TimeoutError 和 ConnectionError |
| backoff | 固定退避秒数，默认 0.1。等待期间释放全局名额和资源池名额 |

## 如何理解结果

- **实测耗时** 从开始调度计算到最后一次尝试结束，包含工具 I/O 和排队。
- **依赖耗时下界** 将最长依赖路径中的执行和必要退避时间相加，忽略资源竞争。
- **并发模拟** 固定每次工具耗时、成败结果和资源池上限，按声明顺序调度就绪任务。模拟范围为 1 至工具数，最多 16。单并发基准也是模拟值，实际耗时可能受限流、网络和服务端负载影响。
- **分享报告** 时请检查标题、工具名、资源池名和异常类名。追踪默认不记录输入参数、返回值或异常消息。

项目支持小规模固定任务图和有调用上限的多轮 Agent。工具代码由宿主应用负责权限隔离、参数值校验和每秒速率控制。

运行 `python -m unittest discover -s tests -v` 可以执行标准库测试。欢迎提交附带最小复现步骤的 Issue 或 PR。
