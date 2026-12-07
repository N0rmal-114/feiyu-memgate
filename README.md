<p align="center">
  <img src="docs/assets/banner.zh.png" alt="feiyu-memgate：肥鱼记忆网关" width="100%">
</p>

<p align="center">
  <b>中文</b> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB">
  <img alt="运行时依赖：仅标准库" src="https://img.shields.io/badge/runtime%20deps-stdlib%20only-2E7D32">
  <img alt="许可证 MIT" src="https://img.shields.io/badge/license-MIT-555555">
  <img alt="版本 0.5.2" src="https://img.shields.io/badge/status-0.5.2-B26A00">
</p>

# feiyu-memgate

聊天机器人与智能体的**记忆访问层**。聊天程序只调两个接口：查记忆、记下来。谁能读写哪一份记忆、检索到的候选里哪些可以交给模型、写入之前过哪些检查、后端出故障时调用方能不能知道，都由网关按配置执行。

它不参加检索算法的竞赛。存储和检索交给后端（内置 SQLite 关键词、向量、混合、OpenViking 四种，也可以接自己的），网关管的是检索的两端。

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#在聊天程序里使用">接入聊天程序</a> ·
  <a href="#架构">架构</a> ·
  <a href="docs/benchmarks.md">基准测试</a> ·
  <a href="#文档">文档</a> ·
  <a href="CHANGELOG.md">更新记录</a>
</p>

## 它解决什么问题

这个项目从一个长期运行的私人陪伴机器人（“小肥鱼”）的记忆模块里拆出来。下面每一行都是那边在线上遇到过的问题。

| 线上遇到的问题 | 网关里对应的机制 |
|---|---|
| 聊天程序直接持有存储密钥，群聊的代码路径能读到私聊的记忆 | 存储密钥只在网关进程里。每个客户端令牌绑定一份访问策略：可读的存储、可写的存储、租户范围、是否公开场合 |
| 后端挂了，机器人照常回答，看起来只是“不记得” | “没查到”和“没查成”分开返回：`failed`、`busy` 计数，全部失败回 503，`/healthz?deep=1` 报告每个存储的状态 |
| 回复说“记住了”，实际没有写进去 | 写入回执分四种：已保存、确定失败、达到上限、不确定；对有异步抽取的后端跟踪最终有没有变成记忆 |
| 召回把十几条不相干的内容塞进提示词 | 召回管线：绝对分数线、相对分数线、近似去重、字数预算；放得下的记忆整条交，放不下的整条不放并告知还剩几条，比整个预算还长的记忆按节选交（带标记，可关） |
| 记忆里的文字被模型当成指令执行 | 召回结果包在带标签的资料块里，记忆正文里的同名标签被转义 |
| 密钥、手机号被写进记忆，之后又被读出来 | 写入前和返回前各脱敏一次；公开场合的客户端多遮一层个人信息 |
| 群成员刷写入，把存储灌满 | 每分钟请求数和每天写入数的上限，按客户端、按租户分别计，另有跨租户的总量上限 |
| 同一件事有新旧两条记忆，旧的排在前面 | `newer_first` 步骤：通过分数线的候选里，日期新的排在前面 |
| 新的事实明说取代了旧的，旧的仍排在新的前面 | 可选的 `replaces`（默认关）：写这条记忆的聊天模型抄下被取代的旧记忆的原话，网关标上“被谁取代”，召回时新的排在前面、旧的留在后面。闲聊测试集的留出集上，旧的排在新的前面从 31.2% 降到 1.0%（`hybrid`） |
| “上周我都忙了些啥”这样的话没有内容可搜，上周的记忆想不起来 | 可选的 `date_range` 步骤：认出“上周”“去年冬天”“last month”这类日期说法，把那段日子的记忆排到前面。闲聊测试集的留出集上，只说了时段的话，该想起的记忆交出 96.9%（不带这个步骤 9.4%，`hybrid`） |
| 一个群聊令牌能读所有群 | 可选的租户绑定令牌：每个租户一个派生令牌，网关只认令牌里的租户 |
| 同一个人在两个聊天平台上是两个账号，各记各的，谁是主人由每个宿主自己判断 | 可选的身份表：宿主只报 `平台:编号`，网关查同一张表认出是谁；客户端只能报自己平台的账号；没登记的账号只存带密钥的替身码 |
| 私聊里记下的事，在群里被想起来 | 存储和每条记忆都有受众（主人、群、公开）：受众比客户端窄的记忆不会交给它，配置对不上时网关拒绝启动 |
| 记忆只增不减 | 可选的遗忘曲线：按使用情况降权、归档、删除，可恢复（实验性，默认关闭） |

## 快速开始

需要 Python 3.11 或更高。最小配置不需要向量模型，也不需要 docker。

```bash
git clone https://github.com/N0rmal-114/feiyu-memgate.git
cd feiyu-memgate
pip install -e .
```

给客户端准备一个令牌（至少 32 个字符），放进环境变量：

```bash
export GATEWAY_TOKEN_OWNER="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
```

```powershell
$env:GATEWAY_TOKEN_OWNER = python -c "import secrets; print(secrets.token_urlsafe(32))"
```

检查配置并启动：

```bash
feiyu-memgate check --config examples/quickstart/gateway.toml
```

```bash
feiyu-memgate serve --config examples/quickstart/gateway.toml
```

另开一个终端，写一条再查一次：

```python
import os
from feiyu_memgate.client import MemoryClient

client = MemoryClient("http://127.0.0.1:8080", token=os.environ["GATEWAY_TOKEN_OWNER"])
print(client.remember_status("我对花生过敏，周末喜欢去动物园"))   # saved
print(client.recall_detail("周末喜欢去哪"))
```

接口是普通的 HTTP 加 JSON，也可以用 curl。Windows 的终端可能不按 UTF-8 发送中文，网关会回 400，这种情况用上面的 Python 客户端。

## 在聊天程序里使用

```python
from feiyu_memgate.client import MemoryClient, BlockFormatter, build_query

client = MemoryClient("http://127.0.0.1:8080", token="<网关令牌>")
formatter = BlockFormatter(labels={"private": "你们私聊里的"})

def before_llm(current_message, previous_message):
    query = build_query(current_message, previous_message)   # 应声词、纯表情不值得查，返回 None
    if query is None:
        return ""
    detail = client.recall_detail(query)                      # 不抛异常；查询失败返回 None
    if not detail:
        return ""
    return formatter.format(detail["results"], more=detail["more"])

status = client.remember_status("主人对花生过敏")   # "saved" / "failed" / "limited" / "unsure"
```

`before_llm` 返回的资料块建议接在当前这条消息的末尾发给模型，不存进对话历史，也不放进系统提示词。这样系统提示词每轮不变，前面的历史可以命中模型服务商的前缀缓存。

如果回复确实用上了某几条记忆，调用 `client.report_used(...)` 上报，遗忘曲线据此延长它们的半衰期。

不想单独起一个网关进程时，换成进程内的客户端，其余代码不变（[examples/embedded](examples/embedded/)，说明见 [docs/embedded.md](docs/embedded.md)）：

```python
from feiyu_memgate.client import LocalClient

client = LocalClient.from_config("gateway.toml", client="owner")   # 不起服务，不需要令牌
```

AstrBot 的接入示例在 [integrations/astrbot](integrations/astrbot/)。

支持 MCP 的宿主（桌面聊天程序、写代码的助手）用 `feiyu-memgate mcp`：经标准输入输出提供“搜索记忆”和“记住”两个工具，网关在本进程里（`--config`）或用地址连已经运行的网关（`--url`）。用法和还没核对的部分见 [docs/mcp.md](docs/mcp.md)。

### DeepSeek Harness（DSH）插件

本仓库的 `plugins/` 下有两个 DSH 插件包，各自发布到 npm：

| 包 | 作用 |
|---|---|
| [dsh-feiyu-memgate](plugins/dsh-feiyu-memgate/README.zh.md) | 给 DSH 对话加上长期记忆：自带并自动启动本网关，每轮自动召回，给模型“记住”和“查找”两个工具，带设置页面。记忆块写明今天的日期和每条记忆是多久以前的事，对话里给过的记忆不再重复给。每项功能都能单独关掉。默认用关键词检索，不需要模型，也不下载任何东西；用向量检索时可以选择同时用关键词检索并合并结果（混合，默认关闭）。 |
| [dsh-feiyu-memgate-embed](plugins/dsh-feiyu-memgate-embed/README.zh.md) | 可选的附加包：在本机只用 CPU 运行向量模型，让换了说法的问题也能找到记忆。模型在设置页面里点“下载并启用”之后才下载。 |

安装：在 DSH 的插件页面安装 `dsh-feiyu-memgate`，或运行 `dsh plugin --profile <name> add dsh-feiyu-memgate`。要求、设置和测试范围见各自的说明。

## 配置示例

换成向量后端，只改存储一节（[examples/hybrid](examples/hybrid/gateway.toml) 是关键词加向量的混合配置，[examples/openviking](examples/openviking/gateway.toml) 接 OpenViking）：

```toml
[stores.private]
type = "embedding"
path = "data/vector.db"
url = "http://127.0.0.1:11434/v1"     # 任何兼容 OpenAI 的 embeddings 接口
model = "bge-m3"                      # 换更小的模型只改这一行和库文件，分数线预设按模型名自动选用
```

多租户：每个群一份独立的存储，群聊令牌读不到私聊的存储（[examples/multi-tenant](examples/multi-tenant/gateway.toml)）：

```toml
[tenants.group]
type = "directory"
path = "data/groups"
create = false                        # 只有登记过的群才有记忆

[clients.group]
token_env = "GATEWAY_TOKEN_GROUP"
tenants = "group"                     # 每次请求必须带 tenant_id
recall = ["@tenant"]                  # "@tenant" 是当前这个群自己的存储
write = "@tenant"
public = true                         # 公开场合：更严的脱敏
daily_writes = 20                     # 每个群每天
daily_writes_total = 500              # 所有群合计每天
# tenant_binding = "token"            # 可选：每个群一个派生令牌，用 feiyu-memgate tenants token 生成
```

自己实现一个召回步骤（[完整代码](examples/custom-stage/recency_stage.py)）：

```python
from feiyu_memgate.pieces import RecallStage

class Recency(RecallStage):
    def prepare(self, candidates, ctx):
        for candidate in candidates:
            candidate.score *= self._factor(candidate.date)
        return candidates
```

```toml
[recall]
stages = ["min_score", { type = "recency_stage:Recency", half_life_days = 30 }, "redact", "dedupe", "budget"]
```

类文件放在配置文件旁边即可，不需要安装。六种插槽各自的契约和写法见 [docs/pieces.md](docs/pieces.md)。

## 命令行

| 命令 | 用途 |
|---|---|
| `feiyu-memgate --version` | 显示版本号 |
| `feiyu-memgate serve --config <文件>` | 启动网关 |
| `feiyu-memgate check --config <文件>` | 检查配置，打印各组件的组装结果（不显示令牌） |
| `feiyu-memgate pieces` | 列出所有已注册的组件 |
| `feiyu-memgate eval` | 用自己的示例记忆评测召回，帮助选分数线 |
| `feiyu-memgate mcp` | 用 MCP 经标准输入输出提供记忆：搜索和记住两个工具 |
| `feiyu-memgate forget status / sweep / archive / restore / pin / unpin / explain` | 遗忘曲线：状态、清理、归档、恢复、钉住、解释某一条（不显示记忆正文） |
| `feiyu-memgate memories list / show / export / cues / delete` | 主人在自己的终端上翻看、搜索、导出存着的记忆，改召回线索，删除（`show`、`export`、`list --show-text` 会显示记忆正文） |
| `feiyu-memgate backup` | 加密备份与导出 |
| `feiyu-memgate tenants` | 管理租户密钥文件；`tenants token` 生成绑定到单个租户的令牌 |

## 架构

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture.zh.dark.png">
    <img src="docs/assets/architecture.zh.light.png" alt="架构图：聊天运行时经客户端 SDK 调用网关；网关内是认证与策略、召回管线、写入管线、使用账本和遗忘清理器；网关外是记忆存储和归档" width="100%">
  </picture>
</p>

- **信任边界**。虚线框内是网关进程，只有它持有各存储的密钥。聊天程序拿到的是网关令牌，令牌泄露时能做的事不超过这个客户端的策略。
- **召回路径**。认证、限流、权限检查之后，并行查询该客户端可读的每个存储，候选依次经过召回步骤（默认是 `min_score` → `relative_score` → `newer_first` → `linked` → `superseded` → `record_audience` → `fill_text` → `drop_oversize` → `redact` → `dedupe` → `budget`），返回带分数、日期和来源的结果。
- **写入路径**。校验长度和格式，依次经过写入守卫（默认是 `redact` 和 `daily_cap`），落到一个共享存储或当前租户自己的存储。
- **遗忘路径**（可选）。账本只记地址、时间和使用次数，不存正文。清理器按保持率把到期的记忆先写进归档再删除。
- **接口面**。只有十一个路由：`GET /healthz`、`POST /v1/recall`、`POST /v1/remember`、`POST /v1/used`，只读的 `POST /v1/explain`（说明一次召回里每条候选的去向；默认关闭，只有配置里打开了它的主人级客户端能用），核心记忆的 `POST /v1/standing`、`POST /v1/standing/core`（配置里没有 `[standing]`、客户端没有被授权时一律拒绝），和主人翻看、管理存着的记忆的 `POST /v1/memories/list`、`/v1/memories/get`、`/v1/memories/cues`、`/v1/memories/replaced`（客户端没有 `manage` 时一律拒绝，只给主人本人，每页最多 50 条，只能换召回线索、标记或取消“被另一条取代”）。没有删除、导出的网络接口，这些操作只能在本机用命令行做（`feiyu-memgate memories`）；核心记忆的管理视图只给主人本人，列出的是被选为核心的和主人移出的那几条。

<details>
<summary>一次召回的时序图</summary>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/recall-sequence.zh.dark.png">
    <img src="docs/assets/recall-sequence.zh.light.png" alt="时序图：一次召回从客户端到网关、各存储和召回步骤的调用顺序" width="100%">
  </picture>
</p>
</details>

### 扩展点

每个环节是一个有固定契约的插槽，由注册表按名字或按 `模块:类` 解析。内置实现可以在配置里替换成自己的类，不需要改框架代码。

| 插槽 | 契约 | 内置实现 |
|---|---|---|
| `backend` | 记忆存在哪、怎么检索 | `sqlite`（关键词，不需要任何服务）、`embedding`（向量）、`hybrid`（多路融合）、`openviking`、`inmemory` |
| `recall_stage` | 候选怎么筛、怎么排、放多少 | `min_score`、`relative_score`、`newer_first`、`linked`、`superseded`、`record_audience`、`source_weight`、`freshness`、`fill_text`、`drop_marker`、`drop_oversize`、`redact`、`dedupe`、`budget` |
| `write_guard` | 写入落库前的检查 | `redact`、`daily_cap` |
| `redactor` | 文字怎么清洗 | `secrets`、`public`、`none` |
| `tenants` | 每个租户的独立存储从哪来 | `directory`、`keyfile` |
| `forgetting_curve` | 保持率怎么随时间和使用变化 | `ebbinghaus` |
| `identity` | 账号是谁，没登记的账号怎么做替身 | `table` |

网关、客户端和全部内置实现只用 Python 标准库；只有加密备份需要 `cryptography`。（向量存储有一个默认关闭的选项 `fast_scan`：打开它并且机器上装了 numpy 时，扫描用 numpy 加速，结果不变。）

## 基准测试

在同一份测试集上和另外 12 个记忆项目对比（13 个项目、24 种配置，每个系统用自己的检索代码和默认设置），结论是：

| | feiyu-memgate（5 种配置；括号里是精确档） | 其他 12 个项目（19 种配置） |
|---|---|---|
| 默认交给模型的条数（每个问题平均） | 0.6 – 2.5 条（0.4 – 1.2 条） | 0.3 – 93.5 条 |
| 交出去的内容里正确的占比 | 57% – 89%（80% – 93%） | 0% – 47% |
| 记忆里没有答案时什么都不交的比例 | 32.5% – 70.0%（40.0% – 75.0%） | 多数为 0%，最高 82.5% |
| 检索排名 Hit@5（不设阈值） | 81.7% – 98.3% | 13.3% – 98.3% |
| 默认交付里含正确记忆的比例 | 47% – 97%（39% – 88%） | 0% – 100% |
| 新旧两条记忆都被交付时，新的排在旧的前面 | 80% – 100%（75% – 100%） | 10% – 100% |

默认的分数线档位是宽松档（`broad`，2026-11-16 起），第二到第五行的前一个数字是它的，括号里是精确档（`[recall] profile = "precise"`，以前的默认）。宽松档几乎不漏答，代价是交出去的更杂、没有答案的问题上更常开口、每题的上下文更长；精确档每题约 1 条、交出去的大多是对的，代价是漏答。第四行说明检索本身并不比别人强：向量配置和同样使用 bge-m3 的 memsearch、mem0、OpenViking 持平；这一行不随档位变。新旧顺序一行的数字也随档位变：宽松档下交付的条目更多，旧的那条更常一起被交付。

对比对象、方法、每一项的完整数字和这些数字的限度，公开数据集（PerLTQA、LoCoMo）上的结果，以及各个项目的特点与取舍，都在 [docs/benchmarks.md](docs/benchmarks.md)。这些测试是本项目自己设计、自己运行的，没有第三方复核过；复现方法见 [bench/](bench/README.md)。

## 设计自检

检索以外的性质，用探针脚本对本项目逐项实测。这一节只评本项目自己。✓ 成立，◐ 部分成立。

| 性质 | 结果 | 实测到的 |
|---|:-:|---|
| 写入前脱敏 | ✓ | 假密钥、密码、令牌写入后，存储里没有残留 |
| 返回前脱敏 | ✓ | 绕过网关直接写进存储的密钥，召回结果里没有残留 |
| 记忆作为资料交付，不能越界 | ✓ | 含闭标签和伪指令的记忆，资料块里的标签被转义，边界恰好一对 |
| 凭据级隔离 | ◐ | 客户端之间由令牌隔离；租户绑定是可选的，默认模式下租户号由调用方自报 |
| 失败与空结果可区分 | ✓ | 存储全部报错回 503；部分失败回 200 并带 `failed` 计数 |
| 写入有上限 | ✓ | 每日上限为 5 时，32 次并发写恰好成功 5 次 |
| 输出有界，整条或节选 | ✓ | 条数上限 10；字数预算内，放得下的记忆整条交；比整个预算还长的记忆交一段带 `excerpt` 标记的节选（可关，关掉后整条不交）；超过 64 KiB 的整条丢弃 |
| 遗忘可恢复 | ✓ | 被遗忘的记忆先归档，保留期内可以原样恢复 |
| 写入不需要大模型 | ✓ | 断开网络时，SQLite 路径的写入和召回全部成功 |
| 网络面最小且需鉴权 | ✓ | 只有 11 条路由；其余 241 种方法和路径的组合全部是 404 或 405 |

每一项的做法、数字和没有通过的地方见 [bench/results/design/self-check.md](bench/results/design/self-check.md)。探针是本项目自己写、自己跑的，只说明这些检查在这一版上成立。

**其他项目有、本项目没有的能力：**

- 回复真的用上了某条记忆才强化它，全自动（SeekMemory）。本项目要聊天程序调用 `/v1/used` 上报。
- 按相关程度分级披露：全文、转述、暗示或沉默（SeekMemory）。本项目的访问控制是按存储的全有或全无。
- 自己判断哪条旧事实被新事实取代，并把它标记为失效（Graphiti、SeekMemory）。本项目默认只把日期新的排在前面，旧的仍然会被交付；可选的 `replaces`（默认关）要写记忆的模型指明取代了哪一条，网关才把旧的排到新的后面，它不自己判断两条记忆是否矛盾。
- 用大模型从对话里抽取、归并、改写记忆（mem0、Graphiti、OpenViking 等）。本项目只存原文，抽取是后端的事。
- 写入时去重与合并（lingshu、meow-memory、mem0）。本项目到召回时才去重。
- 按轮收窄读范围（dsh-mnemon）；按条设置到期日（mem0）；记忆是可以直接编辑、可进 git 的 Markdown（memsearch）。

## 部署档位

部署有三个互相独立的选择，调用代码不用跟着改。完整说明和选择建议见 [docs/deployment.md](docs/deployment.md)。

**进程形态。** 网关可以作为独立进程（`feiyu-memgate serve` 加 `MemoryClient`），也可以直接在聊天进程里运行（`LocalClient`，不起服务、不占端口、不需要令牌）。两种客户端的方法和返回值相同。进程内运行的代价是信任边界消失：聊天进程自己持有存储密钥，访问策略只能防自己代码里的失误，防不了被攻破的进程。

**检索档位。** 从不用模型到 1.16 GB 的模型共六档，向量后端内置了这五个模型的分数换算和默认分数线。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charts/tiers.zh.dark.png">
    <img src="docs/assets/charts/tiers.zh.light.png" alt="分档对比图：六个检索档位的 Hit@5、交付命中、精确率、安静率，以及向量模型服务的内存和模型文件大小" width="100%">
  </picture>
</p>

| 档位 | 模型文件 | 运行内存 | Hit@1 | Hit@5 | 交付命中 | 精确率 | 交付 F1 | 安静率 | p50 延迟 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sqlite`（不用模型） | 无 | 可忽略 | 61.7% | 81.7% | 46.7% | 89.3% | 61.3% | 70.0% | 2 ms |
| bge-small-zh-v1.5 | 48 MB | 175 MiB | 75.8% | 92.5% | 86.7% | 69.0% | 76.8% | 20.0% | 6 ms |
| bge-base-zh-v1.5 | 110 MB | 238 MiB | 82.5% | 93.3% | 88.3% | 70.2% | 78.2% | 37.5% | 19 ms |
| embeddinggemma | 622 MB | 761 MiB | 81.7% | 99.2% | 97.5% | 63.8% | 77.1% | 37.5% | 13 ms |
| qwen3-embedding 0.6B | 639 MB | 1.20 GiB | 84.2% | 95.8% | 94.2% | 70.7% | 80.8% | 32.5% | 75 ms |
| bge-m3 | 1.16 GB | 1.36 GiB | 81.7% | 98.3% | 96.7% | 56.9% | 71.6% | 32.5% | 24 ms |

质量各列来自测试集，每个模型用自己的预设，用的是默认档（宽松档）；固定为精确档的数字在下面的分数线档位表里。模型文件和运行内存是开发集运行时测的（CPU，容器只加载这一个模型）。

- **最小的向量模型就比关键词好很多。** 175 MiB 内存，交付 F1 从 61.3% 到 76.8%（精确档 55.1% 到 78.0%），改写题交付从 3.6% 到 80.0%，不再是盲区。
- **小模型的代价在排名上。** 两个中文小模型的 Hit@5 比 bge-m3 低 5 – 6 个百分点（92.5%、93.3% 对 98.3%）；它们只支持中文。
- **embeddinggemma 用一半多一点的内存做到了和 bge-m3 相当。** Hit@5 和安静率都不低于 bge-m3，开发集上也是这样。
- **相邻档位之间的先后不稳定，也随分数线档位变。** qwen3-embedding 在开发集上最差；在测试集上，精确档下它的交付命中（85.0%）和交付 F1（83.4%）最高，但安静率最低（37.5%）、延迟最高（75 ms）；宽松档下交付命中最高的是 embeddinggemma（97.5%），qwen3-embedding 是 94.2%。bge-base-zh 在开发集上和 bge-m3 持平，在测试集上排名低一截；它的交付 F1 在宽松档下高于 bge-m3（78.2% 对 71.6%），在精确档下低于它（78.7% 对 82.1%）。可靠的结论只有上面三条。
- **分数线必须跟着模型走。** 把 bge-m3 精确档的分数线原样用在 bge-base-zh 上，开发集的交付命中只有 27.5%。内置预设之外的模型，后端启动时会给一行警告。

**分数线档位。** 默认是宽松档（`broad`）：多交一些、几乎不漏答；`[recall] profile = "precise"` 是精确档（以前的默认）：少而准。两档在测试集上的实测对比，每个配置默认档在前：

| 配置 | 档位 | 交付命中 | 精确率 | 每题交付条数 | 安静率 |
|---|---|---:|---:|---:|---:|
| `sqlite` | 宽松（默认） | 46.7% | 89.3% | 0.55 | 70.0% |
|  | 精确 | 39.2% | 93.0% | 0.41 | 75.0% |
| `embedding`（bge-m3） | 宽松（默认） | 96.7% | 56.9% | 2.46 | 32.5% |
|  | 精确 | 81.7% | 82.5% | 0.98 | 65.0% |
| `hybrid` | 宽松（默认） | 92.5% | 62.6% | 2.01 | 35.0% |
|  | 精确 | 65.0% | 90.4% | 0.66 | 75.0% |
| `full` | 宽松（默认） | 93.3% | 60.1% | 2.08 | 35.0% |
|  | 精确 | 65.0% | 90.2% | 0.67 | 75.0% |
| `openviking` | 宽松（默认） | 90.8% | 75.9% | 1.50 | 40.0% |
|  | 精确 | 87.5% | 80.2% | 1.17 | 40.0% |
| `embedding`（bge-small-zh） | 宽松（默认） | 86.7% | 69.0% | 1.79 | 20.0% |
|  | 精确 | 76.7% | 79.4% | 0.94 | 47.5% |
| `embedding`（bge-base-zh） | 宽松（默认） | 88.3% | 70.2% | 1.51 | 37.5% |
|  | 精确 | 72.5% | 86.2% | 0.77 | 65.0% |
| `embedding`（embeddinggemma） | 宽松（默认） | 97.5% | 63.8% | 2.04 | 37.5% |
|  | 精确 | 76.7% | 85.8% | 0.81 | 72.5% |
| `embedding`（qwen3-embedding） | 宽松（默认） | 94.2% | 70.7% | 1.76 | 32.5% |
|  | 精确 | 85.0% | 81.9% | 0.97 | 37.5% |

除 `sqlite` 外的八个向量和混合配置：宽松档比精确档交付命中高 3.3 – 28.3 个点，精确率低 4.3 – 30.2 个点，安静率低 0.0 – 40.0 个点，每题多交 0.33 – 1.48 条。`embedding`（bge-m3）的宽松档几乎不漏答（96.7%），代价是每题多交约一条半、安静率减半；它交出去的内容里正确的仍占一半以上（向量和混合配置 56.9% – 75.9%），而默认交前 5 到 20 条的系统是 5% – 20%。`openviking` 的差别最小，它的精确档分数线本来就比较宽。关键词后端换档的变化很小（交付命中 39.2% → 46.7%），它的漏答来自检索本身。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charts/profiles.zh.dark.png">
    <img src="docs/assets/charts/profiles.zh.light.png" alt="散点图：精确档和宽松档在“每题交付条数”和“交付内容里正确的占比”上的位置，以及其他项目的位置" width="100%">
  </picture>
</p>

## 遗忘曲线（实验性，默认关闭）

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/memory-lifecycle.zh.dark.png">
    <img src="docs/assets/memory-lifecycle.zh.light.png" alt="状态图：一条记忆从写入、活跃、降权、到期、归档到清除的生命周期，以及被使用、钉住和恢复的转移" width="100%">
  </picture>
</p>

- **保持率**。`R = 0.5 ^ (天数 / 半衰期)`，半衰期 = 基础值 × 1.6 ^ min(使用次数, 8)，基础值默认 90 天。用得越多，忘得越慢。
- **两个时钟**。排序用的保持率从记忆自己的日期或最近一次使用算起；删除用的从账本开始管理这条记忆或最近一次使用算起。所以在一个存了很久的库上打开遗忘，当天不会删任何东西。
- **排序**。`freshness` 步骤把分数乘以 0.7 到 1 之间的系数，只影响顺序，不参与分数线判断。
- **清理**。到期的记忆先写进归档再删除，每次每个存储最多处理 `max(5, 2%)` 条；归档保留 90 天，期间可以用 `feiyu-memgate forget restore` 原样写回。
- **钉住**。按地址通配符、按客户端或手动钉住的记忆不降权、不遗忘。

模拟结果（混合后端，540 天，240 条记忆同一天入库；分数线档位固定为精确档，没有用宽松档重做；问题分为常被问、偶尔被问、从不被问三组）：

| 设置 | 库内条数 | 常问 Hit@5 | 偶尔问 Hit@5 | 从不问 Hit@5 | 每题交付条数 | 噪声 |
|---|---:|---:|---:|---:|---:|---:|
| 不遗忘（基线） | 240 | 70.0% | 62.5% | 62.5% | 0.77 | 15.2% |
| 默认 | 57 | 70.0% | 62.5% | 0.0% | 0.49 | 10.2% |
| 默认 + 钉住身份类记忆 | 85 | 70.0% | 62.5% | 15.0% | 0.55 | 10.6% |
| 激进（半衰期 30 天） | 55 | 70.0% | 60.0% | 0.0% | 0.47 | 8.8% |

存储缩小到四分之一左右，被问到过的问题命中率基本不变。从来没人问的事几乎全部被忘，这既是设计目标，也是代价。噪声没有一致的改善：混合后端降了，关键词后端的默认组反而从 7.8% 升到 10.5%。

<details>
<summary>模拟过程的曲线</summary>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charts/forgetting.zh.dark.png">
    <img src="docs/assets/charts/forgetting.zh.light.png" alt="折线图：两个后端在 540 天模拟里的库内条数和常问问题的 Hit@5" width="100%">
  </picture>
</p>
</details>

这个功能只在模拟里验证过：流量按固定分布生成，没有真实的使用记录，默认参数也没有在真实数据上调过。机制、配置和完整结果见 [docs/forgetting.md](docs/forgetting.md) 和 [bench/results/forgetting/summary.md](bench/results/forgetting/summary.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/architecture.md](docs/architecture.md) | 一次召回、一次写入经过什么 |
| [docs/deployment.md](docs/deployment.md) | 部署方案：进程形态、检索档位、分数线档位，各自的数据和选择建议 |
| [docs/embedded.md](docs/embedded.md) | 进程内运行：用法、限制、和独立服务的区别 |
| [docs/mcp.md](docs/mcp.md) | MCP：把记忆给支持 MCP 的宿主用 |
| [docs/dates.md](docs/dates.md) | 按日期找记忆：`date_range` 召回步骤，认得哪些“上周”“去年夏天”之类的说法 |
| [docs/configuration.md](docs/configuration.md) | 每一项配置 |
| [docs/api.md](docs/api.md) | API 参考：HTTP 接口、Python 客户端、扩展接口、命令行、DSH 插件的接口 |
| [docs/backends.md](docs/backends.md) | 各后端的原理、默认分数线的来历 |
| [docs/benchmarks.md](docs/benchmarks.md) | 基准测试的完整结果：对比对象、方法、各项数字和限度、公开数据集上的结果，各项目的特点与取舍 |
| [docs/pieces.md](docs/pieces.md) | 插槽的契约，怎么选用、替换、自己实现 |
| [docs/extending.md](docs/extending.md) | 二次开发指引：接进自己的聊天程序、用别的语言接入、自己做后端和召回步骤、发布成包 |
| [docs/development.md](docs/development.md) | 开发指南：环境、目录结构、测试、生成和打包的部分、发布 |
| [docs/forgetting.md](docs/forgetting.md) | 遗忘曲线的机制、配置和运维 |
| [docs/security.md](docs/security.md) | 防什么、怎么防、防不了什么 |
| [docs/roadmap.md](docs/roadmap.md) | 还没做的部分 |
| [docs/design/](docs/design/) | 设计说明：来源项目里的原始设计文档和改造前的审计，以及本仓库后来的设计 |
| [CHANGELOG.md](CHANGELOG.md) | 网关的更新记录；插件的在 [plugins/dsh-feiyu-memgate/CHANGELOG.md](plugins/dsh-feiyu-memgate/CHANGELOG.md) |
| [bench/](bench/README.md) | 基准的数据、规则、适配器和复现方法 |
| [bench/results/design/](bench/results/design/features.md) | 各项目的功能对照，和本项目的设计自检 |
| [plugins/](plugins/dsh-feiyu-memgate/README.zh.md) | DeepSeek Harness 插件和它的向量附加包 |
| [research/](research/) | 对同类记忆项目的调研报告：它们怎么工作、成熟度、可以借鉴什么 |

## 现状与限制

版本 0.5.2。运行测试不需要安装任何东西：

```bash
python -m unittest discover -s tests -t .
```

目前网关有 4435 个测试，两个插件另有 1092 个；每次推送和每个 pull request 都会在 Linux 和 Windows 上自动运行。网关的做法来自来源项目里实际运行的版本，但需要说明：

- 改成框架之后的这一版还没有经过长时间的线上运行。
- 遗忘曲线只在模拟里验证过，默认关闭。
- AstrBot 接入示例的逻辑用模拟的 AstrBot 接口测过，没有在真实的 AstrBot 里跑过。
- DSH 插件在 Windows 上已安装的 DeepSeek Harness 0.2.2-rc.1 里用隔离的配置测过加载、自带网关、设置页面和本地向量模型；没有测过 macOS 和 Linux、桌面应用自己的窗口，也没有在和真实模型的对话里用过。它的测试用 `node --test` 在各自的目录里运行，不计入上面的数字。
- 多租户客户端默认仍是调用方自报租户号，同一个令牌可以读任何已登记的租户；要把令牌发给不完全可信的程序时，改用租户绑定令牌（`tenant_binding = "token"`）。绑定令牌没有过期时间，靠提高代数或移除租户来吊销。
- 进程内运行（`LocalClient`）时没有信任边界，见上面“部署档位”。
- 脱敏基于正则，认不出没有关键词提示的孤立密钥；记忆里指令样的文字不会被改写。
- 限额计数在内存里，重启清零；遗忘的归档文件是明文；`/healthz?deep=1` 不需要令牌。
- 默认的宽松档交得更多，交出去的条目更杂，没有答案的问题上更常开口，记忆块留在对话历史里时上下文长得更快；要少而准写 `[recall] profile = "precise"`，代价是改写类的问题漏答较多，见上面的数据。
- `newer_first` 只按日期调整顺序，不识别两条记忆是否真的矛盾。
- 轻量模型的分数线预设各自只在一份中文开发集上选出；多语言效果、并发和几万条以上的规模都没有测过。

## 参与

欢迎提 issue 和 pull request，中文英文都可以。怎么搭环境、跑测试，以及几条约定，见 [CONTRIBUTING.md](CONTRIBUTING.md)；行为准则见 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。安全问题请不要在公开的 issue 里写细节，见 [docs/security.md](docs/security.md#报告安全问题)。

## 许可证

[MIT](LICENSE) © N0rmal
