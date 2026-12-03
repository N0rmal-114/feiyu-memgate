# 召回线索（开发集）

这里是给闲聊测试集开发集的 12 个世界写的召回线索：每条记忆几句“什么时候该想起它”的短语。它们用来量“记忆带上线索以后，随口一句话能不能带出该想起的记忆”，说明和结果见 [docs/design/2026-12-04-recall-cues.md](../../../docs/design/2026-12-04-recall-cues.md)。

**线索是语言模型写的，不是真人写的。** 写的时候它只看得到一个世界的记忆，看不到任何测试题。测试用的话是另外的模型更早写的。两边都是模型的手笔，彼此可能比真人说话更对得上，所以这里量到的效果会高于真实使用。留出集也有同样三套线索，和留出集的世界一样只在本地，不在仓库里。

| 文件夹 | 每条记忆 | 是怎么写的 |
|---|---|---|
| `situations/` | 3 句 | 照一页说明写的“处境描述”：在什么处境、心情、身体状态、打算或决定下，一个知道这件事的朋友会想起它。要求三句三个角度，不许复述记忆 |
| `remarks/` | 3 句 | 照一页说明写的“主人可能随口说的话”：第一人称、口语，不提这件事本身 |
| `tool/` | 3 到 4 句 | 只凭 DSH 插件记忆工具 `cues` 参数的那一段说明写的（就是开着 `advanced.toolCues` 时聊天模型看到的原文），没有别的指引 |

一个文件是一个世界：`{记忆编号: [线索, ...]}`。

怎么用：

```bash
python -B bench/chat/run.py --split bench/chat/dev --backend sqlite --cues bench/chat/cues/tool --table
python -B bench/chat/run.py --split bench/chat/dev --backend hybrid --url http://127.0.0.1:11434/v1 --model bge-m3 \
    --cues bench/chat/cues/situations --cues bench/chat/cues/remarks --table
```

`--cues` 可以给几次，一条记忆的线索按给的顺序接起来，总共最多 6 句。不给 `--cues` 时跑分程序的输出和以前一个字节都不差。
