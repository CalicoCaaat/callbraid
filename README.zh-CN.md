# CallBraid

**Agent 同时执行几个工具最合适？** 先记录一次真实执行，再离线模拟不同的并发上限。回放不会重复调用模型和工具。

[English](README.md) · [下载交互式演示](https://github.com/CalicoCaaat/callbraid/releases/latest/download/callbraid-demo.html) · [追踪格式与算法](docs/trace.md) · [MIT 许可证](LICENSE)

![代码审查任务的并发时间线及工具详情](docs/timeline-zh.png)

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

项目适合小规模固定任务图和单轮工具调用。模型选择、权限隔离、每秒请求速率和动态任务生成由宿主应用负责。

运行 `python -m unittest discover -s tests -v` 可以执行标准库测试。欢迎提交附带最小复现步骤的 Issue 或 PR。
