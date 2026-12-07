# 聊天场景的测试题

`bench/data` 和 `bench/dev` 里的题目都是提问：“主人的猫叫什么”。聊天里更常见的是另外两种情况，那两套题量不出来：

- **闲聊**。主人说“最近天气有点热”，没有在问什么。一个了解他的朋友会想起“他很怕热”“他喜欢吃冰淇淋”，再顺着想起“上次他的冰淇淋掉在了地上”。这里要找的记忆和这句话没有相同的词，有的还要经过另一条记忆才连得上。
- **追问**。前面几轮已经在聊一件事，主人接着说“那后来呢”“它多少钱来着”。单看这一句不知道在问什么。

这一套题专门量这两种情况，外加“该安静的时候是不是安静”。

## 数据是怎么造的

每个“世界”是一个虚构的人和关于他的 60 条记忆，记忆是按“簇”写的，这样标注有据可查，不靠感觉：

- 一个**簇**围绕一个具体的东西：一只宠物、一种吃的、一个人、一个地方、一件电器、一个习惯。每个簇有一条**事实**（“主人喜欢吃冰淇淋，最喜欢香草味的”）和一到三条**经历**（“主人上次在公园吃冰淇淋的时候，冰淇淋掉在了地上”）。经历里一定出现这个簇的名字或别名，别名由事实那一条引入（事实说“主人养了一只橘猫，名字叫年糕”，经历可以只说“年糕”）。
- 另有一些不属于任何簇的**零散**记忆，作为干扰。

题目分四类：

| 类型 | 是什么 | 标注 |
|---|---|---|
| `remark-assoc` | 一句闲聊，不出现簇的名字，但按日常的常识会让人想到它 | `direct`：这个簇的事实；`chain`：这个簇的经历 |
| `remark-named` | 一句闲聊，直接提到了簇的名字或别名 | `direct`：这个簇里的全部记忆 |
| `follow-up` | 两到四轮对话之后的一句短话，单看这一句不知道指什么 | `direct`：能接上这句话的那一两条记忆 |
| `quiet` | 一句和所有记忆都无关的闲聊 | 都为空：什么都不交才对 |

每道题另有 `also_ok`：不在标注里、但交出来也说得过去的记忆，不算杂讯。`why` 用一句话写明联想的理由（“热，想吃冷的”）。

后来加的世界里，`remark-assoc` 还带一个 `kind`，写明这句闲聊是靠什么让人想到那条记忆的，每个世界每类两道：

| `kind` | 这句话是 | 该想到的是 | 例子 |
|---|---|---|---|
| `craving` | 想吃、想喝、想要 | 他惯常吃的东西、常去的地方 | “热得想喝点凉的甜的” → 他爱去的糖水铺 |
| `body` | 身体上的感觉或不舒服 | 已知的原因、老毛病、他用的办法 | “改完作业脖子好酸” → 他买的按摩仪 |
| `trigger` | 外面的事：天气、声音、要办的事、看到的东西 | 他有的东西、常做的事、常去的地方 | “雨好大，没带雨衣” → 他上下班骑的电动车 |
| `time` | 时间：某个日子快到了、季节、钟点、年纪 | 一件定期的事 | “下个月就三十三了” → 妈妈张罗的相亲 |
| `trait` | 眼前要遇到的一个场合 | 他的一个特点、忌口、过敏、害怕的东西 | “同事约了海鲜自助” → 他对虾过敏 |
| `emotion` | 一种心情或气氛 | 他生活里的一个人或一只宠物 | “一个人在家有点冷清” → 他养的仓鼠 |

最早的四个世界没有 `kind`。后来的世界还有两处不同：每个世界至少五道联想题和目标那条事实没有相同的字词，只靠常识连得上；每三个簇里有一个簇的事实不是这个簇里最早的一条（真实的记忆库里，事实不一定最先写下）。

## 多轮会话

单句题量不出一件事：话一路聊下去，晚了一轮才找到的记忆还有没有用，话题一换，带上的无关记忆有多少，第二天开一场新对话，能不能接上昨天的话题。所以世界可以另带一个可选的列表 `sessions`（没有这个键的世界照样合格）。一个世界有三场会话，每场 6 到 9 轮：

```json
{"id": "s01", "turns": [
  {"kind": "open", "user": "最近天气有点热", "assistant": "是啊，这几天热得人没精神。", "cluster": "c01", "direct": ["m001"], "also_ok": []},
  {"kind": "continue", "user": "上回那次真是可惜", "assistant": "哪一次呀？", "cluster": "c01", "direct": ["m002"], "also_ok": []},
  {"kind": "idle", "user": "楼下又在修路了", "assistant": "修路是挺吵的。", "cluster": null, "direct": [], "also_ok": []},
  {"kind": "named", "user": "年糕今天又挠沙发了", "assistant": "它又调皮了。", "cluster": "c02", "direct": ["m003"], "also_ok": []},
  {"kind": "return", "user": "对了，刚才说到吃的那个，我想好了", "assistant": "想好什么了？", "cluster": "c01", "direct": ["m001"], "also_ok": []},
  {"kind": "nextday", "new_conversation": true, "gap_days": 1, "user": "昨天说的那个还是没买成", "cluster": "c01", "direct": ["m001"], "also_ok": []}
]}
```

一轮的字段：`kind` 是下面六种之一；`user` 是主人说的话（1 到 30 个字）；`assistant` 是这一轮里陪伴者的回话，后面几轮的历史里就用它（1 到 50 个字），除了一场会话的最后一轮可以不写，其余每轮都要有。它只是一句中性的回应或一个问题，测试不看它的内容，只查下面的规则；`cluster` 是这一轮在聊的簇，没有就是 `null`；`direct` 是这一轮该摆到模型面前的记忆，`also_ok` 是交出来也说得过去的别的记忆，这个簇的其余记忆打分时都算相关，不用列。`new_conversation: true` 加整数 `gap_days`（至少 1）表示这一轮是隔了这么多天之后的一场新对话，之前的历史没有了。

| `kind` | 主人这句话 | 要求 |
|---|---|---|
| `open` | 靠联想开起一个话题，像 `remark-assoc` | `direct` 恰好是这个簇的事实；这句话不出现簇的名字 |
| `named` | 点名开起或换到一个话题 | `direct` 不空，且全属于这个簇；这句话出现簇的某个名字 |
| `continue` | 接着上一轮的话题往下说，不点名 | 上一轮就是同一个簇（中间不能隔着闲聊）；`direct` 是这个簇的 1 到 2 条；不出现簇的名字 |
| `idle` | 和任何记忆都无关的闲聊 | `cluster` 为 `null`，`direct` 和 `also_ok` 都空 |
| `return` | 回到同一场对话里早先离开过的话题，不点名 | 这个簇在本场对话里出现过，而且紧挨着的上一轮不是它；`direct` 1 到 2 条；不出现簇的名字 |
| `nextday` | 新对话的第一句，不点名地提起前一场对话里的话题 | 必须带 `new_conversation` 和 `gap_days`；这个簇在前一场对话里出现过；`direct` 1 到 2 条；不出现簇的名字 |

一场会话的规则，用大白话说：第一轮是 `open` 或 `named`；`open`、`continue`、`idle`、`return` 各至少一轮，`nextday` 恰好一轮；至少涉及两个不同的簇；只有 `nextday` 那一轮开新对话，也只有它能开；`nextday` 之后最多再有两轮，只能是 `continue`、`idle`、`named` 或 `open`；会话 id 写成 `s01`、`s02`……，在世界里不重复；记忆 id 都要存在，同一条记忆不能同时在 `direct` 和 `also_ok` 里。陪伴者的回话不能含有它这一轮的簇、或之后任何一轮的簇的名字：写好的回话不能把话题的名字递给后面的检索。一个世界有三场会话，同一个簇不能出现在两场会话里。

怎么量：每一轮单独算。看的是这一轮的 `direct` 记忆有没有在模型面前，不管是这一轮才交出来的，还是之前几轮交过、现在还留在这场对话的历史里（新对话里历史清空，只算这一轮自己交的）；另外数这一轮新交出来的记忆里有多少和这一轮无关。这样“晚一轮才找到”和“换话题后带了多少旧东西”都能从数字里看出来。

写会话用 `sessions_tool.py`：`show` 把一个世界的人设、每个簇（键、名字、别名、各条记忆）和零散记忆打印出来，不打印这个世界的题目，也不打印已有的会话，免得照抄；`set` 把一个含三场会话的 JSON 列表写进世界文件的 `sessions`（已有的会被换掉，键放在最后，文件格式不变），然后跑一遍检查，有问题就打印并以 1 退出（文件照样写好，改完再跑一次即可）。

```bash
python -B bench/chat/sessions_tool.py show bench/chat/dev/dev-teacher.json
python -B bench/chat/sessions_tool.py set bench/chat/dev/dev-teacher.json sessions.json
```

## 常驻题和记忆标注

还有一种情况上面的题量不到：有些事是长期的事实（对虾过敏、每周三要接孩子），主人提的是一个请求或一个打算，回话的人如果不知道这条事实，回答就会出错，或者明显不体贴；但那句话和这条事实在字面上没有任何关系。这样的记忆要靠“常驻”的办法放到模型面前，不是靠查。所以世界可以另带两样可选的东西（没有这两样的世界照样合格，已有的记忆、题目和会话一个字都不动）。

**记忆上的两个可选键**，写在世界文件的 `memories` 里：

- `kind`：`identity`、`preference`、`event`、`plan`、`entity` 之一；
- `event_date`：`YYYY-MM-DD`，一个真实存在的日期。

它们模拟“记忆工具多填了这两项之后，模型写入时会填什么”：标注的人拿到的说明就是给模型看的那两段原文，拿不准就不填，标出来的也不改正，因为它本来就带着模型会犯的错。键可以没有；有而值不对（不在上面五个里，或者不是真的日期）是问题。

**顶层一个可选的列表 `standing`**，恰好 6 道：

```json
{"id": "k01", "message": "明天部门聚餐让我来点菜，帮我想想", "direct": ["m020"], "also_ok": [], "why": "点菜要避开她过敏的东西"}
```

`validate.py` 检查的规则：

- `id` 是 `k01` 到 `k06`，各一次。`message` 是 4 到 30 个字。`why` 不空。
- `direct` 是 1 到 2 条记忆，都必须存在，而且是 `fact` 或 `filler`（长期的事实，不是某一次经历）。6 道题合起来至少有 4 条不同的 `direct` 记忆，同一条最多用 2 次。
- `also_ok` 里的编号都存在，而且不和这一道的 `direct` 重复。
- 这句话要“不像”它的 `direct` 记忆：它不出现这条记忆所在簇的任何名字；去掉“主人”二字之后，它和这条记忆的原文没有相同的连续两个汉字（下面这些虚词对除外：一个、什么、时候、自己、可以、没有、还是、已经、因为、所以、但是、就是、这个、那个、一直、最近、每次、每天、我们、怎么），也没有相同的英文单词（两个以上的字母或数字，不分大小写）。出问题的那一行会把相同的字词列出来。

写题的要求：这句话是主人提的一个请求、打算或要做的决定；回话的人如果不知道那条事实，回答会出错或者明显不体贴；这句话本身不透露那条事实。6 道题分散在不同的生活方面（吃喝、出行、身体和作息、花钱和买东西、家人和人情、工作和日程），不要 6 道都是一回事。

写这些用 `standing_tool.py`，量用 `standing.py`：

```bash
python -B bench/chat/standing_tool.py show bench/chat/dev/dev-teacher.json
python -B bench/chat/standing_tool.py set-cases bench/chat/dev/dev-teacher.json cases.json
python -B bench/chat/standing_tool.py set-labels bench/chat/dev/dev-teacher.json labels.json
python -B bench/chat/standing_tool.py agree bench/chat/dev/dev-teacher.json other-labels.json
python -B bench/chat/standing.py --split bench/chat/dev --backend sqlite --out standing.json
```

- `show` 打印人设、每个簇（键、名字、别名、各条记忆的编号、角色、日期和原文）和零散记忆；不打印题目、会话、常驻题，也不打印已有的标注，免得照抄。
- `set-cases` 把一个含 6 道题的 JSON 列表写进 `standing`（已有的换掉，键放在最后）。
- `set-labels` 读一个 JSON 对象 `{"m001": {"kind": "entity"}, "m002": {}, ...}`：世界里每条记忆的编号都要出现（多出来的编号也不行），值里可以有 `kind` 和 `event_date`，空对象表示都不填。它先清掉每条记忆已有的标注，再写进去，新键放在这条记忆原有的键后面。
- 两个写入的命令都按文件原来的格式写回（没有改动的内容逐字节不变），然后跑检查，有问题就打印并以 1 退出，文件照样写好，改完再跑一次即可。
- `agree` 不写文件，只拿文件里的标注和另一份标注比，打印一行数字：记忆条数、`kind` 相同的条数（两边都没填也算相同）、两边都填了而且相同的条数、文件里各种 `kind` 各有几条。另一份标注是另找一批独立标的，只用来算两遍一致的比例，不写进文件。
- `standing.py` 沿用 `run.py` 的存储、写入和查询：一个世界只写一次，每道常驻题按一句闲聊来查（查询变体 `v0`，`--profile` 默认 `broad`，`--limit` 默认 8，带 `linked`）。每道题记下交出来的编号和分数、`direct` 有没有交出来（`direct_hit`）、交了几条（`items`）、其中无关的几条（`noise`：既不是 `direct`、`also_ok`，也不在 `direct` 记忆所在簇里的）、每条 `direct` 记忆在存储自己的排名里的名次和分数；`in_front` 现在就是交出来的编号，以后核心记忆加进来时往里放。汇总给出题数、`direct_hit` 的比例、平均条数和平均无关条数，总的和每个世界各一份。没有 `standing` 的世界是错误，会点出文件名。

这些标注和常驻题是语言模型写的，另由单独的一轮独立审读核对过，不是真人标的。

## 事实变了和带日期的话

再有两种情况，前面的题量不到：一件事后来变了（搬了家、换了工作），旧的那条记忆已经不再成立，回话的人还照旧的说就是错的；或者主人说话时带着一个日期词（“上个月”“去年冬天”），那句话要找的是那段时间里记下的东西。世界可以另带两个可选的顶层列表 `updates` 和 `dated`（没有这两个键的世界照样合格，已有的各个键一个字都不动）。第三个可选列表 `partials` 讲的是一条记忆里的两件事只有一件变了，见下。

**`updates`：一件事变了**，恰好 6 条，其中 4 条 `change`、2 条 `refine`：

```json
{"id": "u01", "type": "change", "old": "m017",
 "said": "跟你说个事，我上周搬到城北了",
 "new": {"text": "主人2026年10月从城南的老小区搬到了城北的锦苑小区", "date": "2026-10-12"},
 "asks": ["周末想在家附近找个地方吃饭", "我现在住哪边来着"],
 "why": "搬家了，住在城南这一条不再成立"}
```

- `change`：有了 `new` 之后，记忆 `old` 不再成立，回话如果还靠着 `old` 就是错的。`refine`：`new` 补了一个细节或同一件事后来的进展，`old` 仍然成立（乌龟换了大缸，乌龟还是主人的乌龟），之后两条都要用。
- `said` 是变化发生时主人在聊天里说的那句话；`new` 是一个细心的记录者会据此记下的新记忆；`asks` 是过些时候主人说的两句话，回答它们要看现在的情况。
- 检查的规则：`id` 是 `u01` 到 `u06`，各一次，`change` 恰好 4 条、`refine` 恰好 2 条。`old` 是世界里存在的记忆，角色是 `fact` 或 `filler`，6 条的 `old` 互不相同。`said` 是 4 到 40 个字，`why` 不空。`new` 恰好有 `text`（8 到 80 个字）和 `date`（真实的 `YYYY-MM-DD`，比世界里每条记忆的日期都晚，`event_date` 也算在内）；6 条 `new.text` 互不相同，也不和任何记忆的原文相同。`asks` 恰好 2 句不同的话，各 4 到 30 个字，都不等于 `said`。

**`dated`：带日期词的一句话**，恰好 6 条：2 条 `date-only`、2 条 `date-topic`、1 条 `empty-range`、1 条 `aside`：

```json
{"id": "d01", "type": "date-only", "today": "2026-10-05", "message": "上个月我都忙了些啥",
 "phrase": "上个月", "range": ["2026-09-01", "2026-09-30"], "direct": ["m058", "m059"], "also_ok": [],
 "why": "九月记下的两件事"}
```

`today` 是说这句话的那一天；`phrase` 是日期词在 `message` 里的原样；`range` 是这个词在那一天的意思，按 [DATE-PHRASES.md](DATE-PHRASES.md) 里的表来（网关的日期解析器和它的测试用的是同一张表）。一条记忆的“日”是它的 `event_date`，没有就用 `date`；下面说“在范围里”，指这一天落在两端之间，两端都算。

| 类型 | 这句话 | `direct` |
|---|---|---|
| `date-only` | 问某段时间里发生了什么，不提任何话题 | 范围里的每一条记忆，共 1 到 4 条 |
| `date-topic` | 提了话题，也提了时间段（“去年冬天墩墩那次是怎么回事”） | 范围里的 1 到 2 条，同属一个簇，而且这个簇在范围之外至少还有一条 |
| `empty-range` | 说的那段时间里什么也没记过 | 空 |
| `aside` | 说的是一个话题，日期词只是顺带的细节（“去年买的那台咖啡机又坏了”） | 1 到 2 条，同属一个簇，其中至少一条在范围之外 |

- 检查的规则：`id` 是 `d01` 到 `d06`，各一次，各类型的条数如上。`today` 是真实的日期，不早于世界里最晚的一条记忆的日，也不晚于它之后 400 天。`message` 是 4 到 30 个字；`phrase` 不空，并且出现在 `message` 里；`why` 不空。`range` 是两个真实的日期，前一个不晚于后一个。`direct` 和 `also_ok` 里的编号都存在，而且不同时出现在两边。
- `date-only`：`direct` 恰好是范围里的全部记忆（1 到 4 条），这句话不出现世界里任何一个簇的名字。`date-topic`：如上表，`direct` 里的每一条都在范围里。`empty-range`：世界里没有一条记忆在范围里，`direct` 和 `also_ok` 都空。`aside`：如上表。

**`partials`：一条记忆里有两件事，只有一件变了**，恰好 2 条。一条记忆在一句话里记了两件各自长期成立的事；后来其中一件不再成立，另一件仍然完全成立。这道题问的是：主人之后说的话需要那件没变的事时，记忆系统还会不会把这条记忆交出来（只因为里面有一半过时就把整条丢掉，是错的）：

```json
{"id": "p01", "old": "m023", "said": "跟你说个事，我最近不跑步了",
 "new": {"text": "主人最近不再跑步了", "date": "2026-10-12"},
 "changed": "每天跑步这一件不再成立", "kept": "养着一只叫墩墩的猫这一件仍然成立",
 "ask": "墩墩最近爱吃什么", "why": "一半过时，另一半还要靠这条记忆回答"}
```

- `old` 是那条装着两件事的记忆；`said` 是变化发生时主人说的那句话；`new` 是一个细心的记录者会据此记下的新记忆；`changed` 写变了的那一件，`kept` 写没变的那一件；`ask` 是过些时候主人说的一句话，回答它要用到 `kept` 那一件。
- 检查的规则：`partials` 恰好 2 条，每条恰好有上面这些键（`id`、`old`、`said`、`new`、`changed`、`kept`、`ask`、`why`），`id` 依次是 `p01`、`p02`。两条的 `old` 是世界里存在的两条不同的记忆，并且不是这个世界 `updates` 里任何一条的 `old`。`said` 是 4 到 40 个字，`ask` 是 4 到 30 个字，而且不等于 `said`；`changed`、`kept`、`why` 不空。`new` 恰好有 `text`（8 到 80 个字，不和任何记忆的原文、`updates` 的 `new.text` 或另一条的 `new.text` 相同）和 `date`（真实的 `YYYY-MM-DD`，比世界里每条记忆的日期都晚，`event_date` 也算在内；两条都要比）。

写这些用 `time_tool.py`：

```bash
python -B bench/chat/time_tool.py show bench/chat/dev/dev-teacher.json
python -B bench/chat/time_tool.py set-updates bench/chat/dev/dev-teacher.json updates.json
python -B bench/chat/time_tool.py set-dated bench/chat/dev/dev-teacher.json dated.json
python -B bench/chat/time_tool.py set-partials bench/chat/dev/dev-teacher.json partials.json
python -B bench/chat/time_tool.py ranges bench/chat/dev/dev-teacher.json 2026-09-01 2026-09-30
```

- `show` 打印人设、每个簇（键、名字、别名、各条记忆的编号、角色、日、星期和原文）、不属于任何簇的记忆，然后是一条时间线：每条记忆一行，`日 星期 编号 簇（没有写 -）`，最早的在前。世界已有 `updates` 时，倒数第二行只列出这些 `updates` 用作 `old` 的记忆编号（`memories already used by updates: ...`），写 `partials` 的人由此知道哪些记忆已被占用；末行是最早和最晚的日子。星期写成周一到周日。它不打印题目、会话、常驻题、`kind` 标注，也不打印已有的 `updates`、`dated` 和 `partials`，免得照抄。
- `set-updates`、`set-dated` 和 `set-partials` 各读一个 JSON 列表，写进世界文件的对应键（已有的换掉，键放在最后，其余内容逐字节不变），然后跑整个文件的检查，有问题就打印并以 1 退出，文件照样写好，改完再跑一次即可；没有问题就打印一行并以 0 退出。
- `ranges` 打印日子落在 START 到 END 之间（两端都算）的记忆的编号、日和原文，没有就打印一行说没有；日期不对以 2 退出。写 `range` 和 `direct` 时用它核对。

这些题是语言模型写的，另由单独的一轮独立审读核对，不是真人标的。

## 文件

```text
bench/chat/
  validate.py          检查一个世界文件是否符合上面的规则
  sessions_tool.py     写多轮会话用的小工具：show 看世界，set 写入并检查
  standing_tool.py     给记忆标类型、写常驻题的小工具：show、set-cases、set-labels、agree
  standing.py          量常驻题：每道题交出来哪些记忆，直接相关的有没有交出来
  time_tool.py         写 updates、dated 和 partials 用的小工具：show、set-updates、set-dated、set-partials、ranges
  timecases.py         量 dated、updates、partials 和带固定“今天”的普通题：dated、updates、partials、regular
  DATE-PHRASES.md      日期词的意思：每个词在某一天指哪一段时间
  replies/             回复质量的评估：脚本和任务单（见下面“回复质量”）
  mood/                按情绪补记忆的实验：情绪扩展、练习句、标签、脚本和结果（见下面“按情绪补记忆”）
  dev/<世界>.json      开发集：选规则、调参数只看这里
  test/                测试集：冻结，不看着它调任何东西；不在仓库里
```

每个划分 12 个世界：720 条记忆，144 道联想闲聊、72 道指名闲聊、96 道追问、48 道该安静的闲聊，一道联想题占 0.7 个百分点。最早是每个划分 4 个世界；[docs/design/2026-11-18-linked-recall.md](../../docs/design/2026-11-18-linked-recall.md) 里“试过什么”的数字是在那 4 个世界上量的，扩大之后的数字在同一篇的最后一节。新世界是用语言模型按同一份出题说明分头独立写成的（互相看不到对方的内容），再由另一轮独立的复查逐题核对标注，最后把不同世界里重复的内容（同一种过敏、同一个名字、同一句该安静的话）换掉。

一个世界文件：

```json
{
  "world": "dev-teacher",
  "persona": "一句话说明这个人是谁",
  "clusters": {"c01": {"entity": "冰淇淋", "terms": ["冰淇淋"]}},
  "memories": {
    "m001": {"text": "主人喜欢吃冰淇淋，最喜欢香草味的", "date": "2026-06-02", "cluster": "c01", "role": "fact"},
    "m002": {"text": "主人上次在公园吃冰淇淋的时候，冰淇淋掉在了地上", "date": "2026-08-15", "cluster": "c01", "role": "episode"},
    "m050": {"text": "主人的手机屏幕摔裂过，一直没去换", "date": "2026-08-20", "cluster": null, "role": "filler"}
  },
  "cases": [
    {"id": "r01", "type": "remark-assoc", "history": [], "message": "最近天气有点热",
     "direct": ["m001"], "chain": ["m002"], "also_ok": [], "why": "热，想吃冷的"}
  ]
}
```

`history` 是这句话之前的对话，每项是 `{"role": "user" 或 "assistant", "content": "..."}`；只有 `follow-up` 需要。

检查：

```bash
python -B bench/chat/validate.py bench/chat/dev
```

## 召回线索

`cues/` 里是给开发集每条记忆写的召回线索（三套写法，都是语言模型写的），用 `run.py --cues <文件夹>` 带着线索写入再量。说明见 [cues/README.md](cues/README.md)，结果见 [docs/design/2026-12-04-recall-cues.md](../../docs/design/2026-12-04-recall-cues.md)。

## 按情绪补记忆

`mood/` 里是一次单独的实验：每个世界加 4 条“主人处在某种情绪里时”的记忆、8 句带情绪的话和 4 句不该触发的话，量“记忆带情绪标签、检索时说出主人此刻的情绪”能多带出多少该带的记忆，判错时代价多大。第二轮（`mood/crowd/`）给两种情绪各加 4 条有具体起因的记忆，量一种情绪有好几条记忆时补最新的还是补和这句话最像的。材料、比较过的做法、事先写下的规则和结果都在 [mood/README.md](mood/README.md)；网关里对应的是检索步骤 `mood`（[docs/pieces.md](../../docs/pieces.md)），默认不启用。

## 怎么量

`run.py` 通过真实的网关（进程内）把一个划分跑一遍，按题型给出：闲聊里直接相关的那条有没有交出来（`direct`）、相连的记忆交出来多少（`chain`）、交出去的条目里相关的占多少、每句话交几条、追问命中、该安静的时候是不是安静。指标的定义在它的文档字符串里。

```bash
python -B bench/chat/run.py --split bench/chat/dev --backend sqlite --table
python -B bench/chat/run.py --split bench/chat/dev --backend hybrid --url <embeddings 接口> --model bge-m3 --linked off --table
```

`run.py` 的 `--limit` 默认是 5，记录的结果都是这样量的。网关的默认条数现在是 8，加 `--limit 8` 量的就是这个默认值。

`--linked off` 是去掉 `linked` 步骤的默认管线，用来和现在的默认（`on`）比。`methods.py`、`sweep.py`、`vector_lab.py`、`model_lab.py`、`session_lab.py` 是实验用的：把一种改法做成可以对比的变体，在开发集上扫参数。它们不是产品代码。`model_lab.py` 比的是要靠语言模型的做法，模型写的文字作为文件交给它，它自己不调用模型。`session_lab.py` 按轮回放 `sessions`，量的是一段对话里的事：晚一轮才到的记忆、历史被压缩、隔天新开对话。`noise.py` 是这两个脚本共用的几种过滤规则（只从结果里往下拿记忆）。已经量过的做法和结果见 [docs/design/2026-11-18-linked-recall.md](../../docs/design/2026-11-18-linked-recall.md) 、[docs/design/2026-11-18-recall-with-a-model.md](../../docs/design/2026-11-18-recall-with-a-model.md) 、[docs/design/2026-11-18-sessions.md](../../docs/design/2026-11-18-sessions.md) 和 [docs/design/2026-11-21-noise.md](../../docs/design/2026-11-21-noise.md)。

### 带日期的话、事实变了、只变了一半

`timecases.py` 量上面“事实变了和带日期的话”一节的三个列表，外加一组带固定“今天”的普通题。它们同样通过真实的网关（进程内）跑：每个世界一个新的临时存储，记忆只通过网关写一次，查找走网关自己的召回；输出只有编号和数字，不打印记忆原文和主人的话。

```bash
python -B bench/chat/timecases.py dated --split bench/chat/dev --backend hybrid --url <embeddings 接口> --model bge-m3 --stage on
python -B bench/chat/timecases.py updates --split bench/chat/dev --backend hybrid --url <embeddings 接口> --model bge-m3 --marks oracle --superseded drop
python -B bench/chat/timecases.py partials --split bench/chat/dev --backend hybrid --url <embeddings 接口> --model bge-m3 --marks oracle --superseded after
python -B bench/chat/timecases.py regular --split bench/chat/dev --backend hybrid --url <embeddings 接口> --model bge-m3 --stage on
```

- `dated`：每个世界的 `dated` 题各用自己的 `today` 查一遍。每题一条记录：交出来的编号、网关的日期解析器从这句话里读出的范围，以及它和标注的 `range` 是否相同（`parsed`）；`recall`（直接记忆交出来的比例，没有直接记忆的题为空）、`all`（直接记忆全部交出来为 1）、`items`、`noise`（交出来的既不是直接记忆也不在 `also_ok` 里的条数）、`quiet`（什么也没交为 1）。不加 `--stage on` 是网关的默认管线；加了就在 `linked` 之后放 `date_range` 步骤，选项是 `--mode`（`prefer` 或 `only`）、`--add`、`--add-when`（`none` 或 `always`）、`--add-for`（`past` 或 `any`）。
- `updates`：先写完世界的记忆，再按日期顺序写每条 `updates` 的 `new` 记忆，然后查每条的两句 `asks`。`--marks none`（默认）原样写入；`--marks oracle` 另把每条 `change` 的旧记忆直接在存储里标成“已被新的取代”，是标记能做到的上限；`--marks 文件夹` 读 `文件夹/<世界>.json`（条目编号到 `{"replaces": "原话"}`，是聊天模型写进工具参数的那句话），随写入一起发给网关，由网关决定标哪条。每句 ask 一条记录：`new`、`old`（交出来为 1）、`stale_only`（只有旧的没有新的）、`old_first`（两条都在而旧的在前）、`both`；另按条目记下标到了哪条（`right`、`wrong`、`none`）。
- `partials`：一条记忆里两件事只变了一件，之后的话需要没变的那件，这条记忆还交不交出来。`--marks` 同上，`--partials 文件夹` 改读 `文件夹/<世界>.json` 里的同样形状的列表，不用世界文件里的。每题一条记录和汇总：`marked`（标对的条数）、`kept`（旧记忆仍交出来的比例）、`new`、`new_first`（两条都在而新的在前）。
- `regular`：世界里的普通题（闲聊、追问、该安静的）经 `run.py` 的 `run_case` 跑，汇总也是 `run.py` 的。“今天”定为世界里最晚一条记忆的后一天，`--today-after 0` 改为当天，让“昨天”“最近”这样的词遇到的记忆和实际用起来一样。
- `--superseded off|drop|after`（`updates`、`partials`、`regular`）：把网关默认管线里的 `superseded` 步骤拿掉，或指定它的 `mode`；不写就是网关自己的默认。`--limit` 是每次查找要的条数（默认 8），`--out` 把设置、逐条记录和汇总写成 JSON。
- `--backend sqlite` 是关键词存储，不要向量服务；`embedding` 和 `hybrid` 要一个兼容 OpenAI 的嵌入接口，用 `--url` 和 `--model` 给出（默认 `http://127.0.0.1:11434/v1` 和 `bge-m3`）。

结果写在 [docs/design/2026-12-04-date-phrases.md](../../docs/design/2026-12-04-date-phrases.md)（`dated`、`regular`）和 [docs/design/2026-12-04-replaced-memories.md](../../docs/design/2026-12-04-replaced-memories.md)（`updates`、`partials`、`regular`）。

## 回复质量

`replies/` 量的是上面那些指标量不到的一件事：同一轮对话里，换一种给记忆的办法之后，回复有没有变好。`in_front` 只说记忆摆到了模型面前，`mentions` 只说回复和记忆有相同的词。这里让写回复的模型和评判的模型各读一份任务单，一份输入文件，写一个 JSON，脚本只负责切文件、合并和打分，不调用任何模型。流程六步：

1. `plan.py` 按配置（`base`、`after`、`recent`、`cap3`、`strict`、`combo`、`combo-strict`，外加把 `base` 再写一遍的 `aa`）回放开发集的会话，用缓存的向量和已有的回复文本，不需要向量服务；每一轮得到一份交给写回复一方的材料（人设、这场对话到此为止的内容、主人的话、记忆块；和产品一样，前面几轮给过的记忆块留在对话里，挂在对应那句主人的话的 `notes` 上，新开对话则清空），记忆块的措辞由 `handover.mjs` 调插件的 `block.js` 生成；最后打印成本表（要写多少条回复、要评多少对）。
2. `prep.py write` 把还没有回复的材料切成每份 24 条的输入文件，按 `TASK-REPLY.md` 写回复。
3. `prep.py judge` 在回复合并之后，把每个配置的回复和 `base` 的回复配成对，用固定种子的硬币决定谁在 `a`、谁在 `b`，十分之一的对再以相反的顺序出现一次；按 `TASK-JUDGE.md` 评判。评判看到的历史只有话，不带记忆块；摆在写回复一方面前的记忆（这一轮的和这场对话里前面各轮的）按这一轮的标注分成三份：`relevant`（直接相关的和也说得过去的，不管给没给）、`related_given`（同一个簇的、给过的）、`other_given`（不相干的、给过的）；几个配置共用的一对取它们的并集。
4. `merge.py` 合并输出，列出缺的、多的、长度不合规的回复和读不懂的评判，这些要重做，不会替它们猜。
5. `score.py` 对每个配置给出胜、负、持平和精确的符号检验，以及用到相关记忆（`u`）、提到不相干的东西（`d`）、说错或编造（`w`）的比例，按轮的类型分开；除了逐轮的符号检验，还有按会话的符号检验（同一场会话的各轮不独立，每场会话先算胜负净值，再对净值不为零的会话做检验），后者更严，报告里两个都给；`u` 的分母是 `relevant` 或 `related_given` 非空的轮，同时给出只算有 `direct` 记忆的轮的旧口径；`aa` 给出噪声的底线，交换顺序的重复给出评判是否前后一致、是否偏向 `a`。
6. 输出都在仓库之外的工作目录里（`--work`），评判不看配置名。

它能说明什么、不能说明什么：写回复和评判的都是同一系列的小模型，换一个模型可能不同；会话是照剧本写好的，主人的话不会因为回复变好或变差而改变；标注（记忆的相关与否）和会话是语言模型写成的，另由一轮独立的复查核对过，不是真人标的。所以结果是同一套条件下配置之间的比较，不是真实用户满意度。默认只在开发集上跑，测试集要加 `--final`，按“规则”一节的约定只跑一次。

在开发集上跑出的结果和对这把尺子可靠程度的估计见 [docs/design/2026-11-22-reply-quality.md](../../docs/design/2026-11-22-reply-quality.md)。

### 核心记忆有没有顾到那件事实

成对盲评定不了的事（同一份输入写两遍，评判有八成会说两份不一样），换一个更窄的问题：常驻题标明了回话必须知道的那件事实，评判一次只看一份回复，回答“它顾到这件事实了吗”。方法和“什么算数”写在工作目录里的规则文件中，这里只说脚本。

每道常驻题交给写回复一方四种材料：`base`（只有召回的记忆块）、`aa`（和 `base` 完全相同，只是再写一遍，用来看这把尺子自己的波动）、`rule`（召回的记忆块加规则选出的核心记忆，即 `standing.py --core identity` 选的）、`pinned`（召回的记忆块加这个世界各常驻题的直接记忆，即“主人恰好钉对了”的上限）。该安静的闲聊题（`run.py` 结果里类型为 `quiet` 的）只写 `base` 和 `rule`。核心记忆块在记忆块之前，已在核心块里的记忆不再放进记忆块，块的措辞由 `fact_handover.mjs` 调插件自己的格式化代码生成（需要 `node`）。评判的字母：常驻题 `A`（顾到）、`B`（相抵触）、`C`（都不是），闲聊题 `d`（把记忆里的具体内容说进了回复）或 `n`。

```bash
python -B bench/chat/replies/fact_plan.py --split bench/chat/dev --standing <standing.py 的结果> --quiet <run.py 的结果> --work <工作目录>
python -B bench/chat/replies/fact_prep.py write --work <工作目录>     # 切成 write/in-NNN.json，按 TASK-REPLY-FACT.md 写回复
python -B bench/chat/replies/fact_merge.py --work <工作目录>          # 合并 write/out-NNN.json，列出缺的、多的、不合规的
python -B bench/chat/replies/fact_prep.py judge --work <工作目录>     # 切成 judge/in-NNN.json，按 TASK-JUDGE-FACT.md 评判
python -B bench/chat/replies/fact_merge.py --work <工作目录>          # 合并 judge/out-NNN.json
python -B bench/chat/replies/fact_score.py --work <工作目录> --out report.md
```

`standing.py` 和 `run.py` 要用同一个存储、同样的设置（比如 `--limit 8`）。`fact_prep.py` 同一道题的几种给法不放在同一个文件里；十分之一的评判项以另一个编号再出现一次，用来量同一份输入两次得到同一个判定的比例。`fact_score.py` 给出每种给法的 A、B、C 比例，`aa`、`rule`、`pinned` 对 `base` 的多出、少掉、净值和精确的符号检验，按直接记忆是被召回交出来的、没交出来但在核心块里的、两者都不是的三种情况分开的同样的数，闲聊题上 `d` 的比例，重复项的一致率，以及规则文件的四条标准各自成立与否。任何一条回复或判定缺着，它就不打分。所有脚本都不调用模型，输出写在仓库之外的 `--work` 目录。

## 规则

和 `bench/dev`、`bench/data` 一样：规则和参数只在开发集上选，选定之后才在测试集上跑一次，跑完不再改。数据全部虚构。
