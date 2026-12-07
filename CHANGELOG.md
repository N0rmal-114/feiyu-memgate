# 更新记录

网关的版本记录。DSH 插件有自己的一份：[plugins/dsh-feiyu-memgate/CHANGELOG.md](plugins/dsh-feiyu-memgate/CHANGELOG.md)，里面每一版都写着它内置的是网关的哪个提交。还没有进版本的改动，写在最上面的“未发布”一节里。

## 0.5.2

日期：2026-12-07。

### 新增

- **按主人此刻的心情找记忆：记录字段 `mood`、存储的可选能力 `by_mood`、召回步骤 `mood`（不在默认的一套里）。** “主人累坏了的时候，别问工作的事，让他躺半小时”这样的记忆，该在主人累坏了的时候想起来，哪怕这句话只说了发生的事（“三个晚上没睡好，表格还没核对”），和它没有一个共同的词；按相似度搜不到它。现在一条记忆可以带它是为哪种心情写的，召回请求可以说主人此刻的心情，召回步骤再把为这个心情写的记忆补进来。心情只有 `sad`、`angry`、`anxious`、`tired`、`lonely`、`happy` 六种，一条记忆最多一种；网关不会猜心情，是调用方说。没写 `mood` 步骤的网关，和请求里没说心情的召回，答案和以前逐字相同。
  - 记录字段：`model.FIELDS` 在 `kind` 后面多了 `mood`，`model.REQUEST_FIELDS` 最后多了 `mood`（`model.MOODS`、`model.valid_mood`）。`POST /v1/remember` 的消息可以带 `"mood"`，值不是那六个之一整个请求 400 `bad_messages`，和不合规的 `kind` 一样；任何能写入的客户端都可以带，没有单独的策略。`POST /v1/memories/list` 和 `/get` 的 `fields`、`feiyu-memgate memories show`、遗忘的归档都照常带着它。两个 Python 客户端的 `remember_status` 和 `remember` 多了只能按名字传的 `mood`。`sqlite` 和 `embedding` 的库文件可写打开时补上 `mood` 这一列（一条 `ALTER TABLE`，和以前补字段一样）；只读打开时不动文件，读出来没有这个字段。
  - 存储能力 `by_mood(mood, limit, timeout=None, ctl=None)`：字段 `mood` 等于 `mood` 的记忆，日子新的在前，没有日子的排在后面，最多 `limit` 条（1 到 50）。`sqlite`、`embedding`、`inmemory` 有，`hybrid` 交给向量那一路，`openviking` 没有；SQL 存储里是对 `mood` 列的一条语句，还没有这一列的库返回 `[]`。
  - 召回步骤 `mood`：请求的 `context["mood"]` 是那六个之一时，向有 `by_mood` 的存储要最新的几条，把还不在答案里的补进来，一个候选都没有时也一样。选项 `add`（0 到 4，默认 2）、`when_full`（`"replace"` 默认：`limit` 里最后的 `add` 个位置留给这种心情，已经排在那里的这种心情的候选留在原处，剩下的位置给不在答案里的最新几条，搜索搜到但排在 `limit` 之外的是往前提；`"skip"`：只补 `limit` 还剩的）。要放在 `min_score`、`relative_score` 后面，`superseded`、`record_audience`、`fill_text`、`redact`、`dedupe`、`budget` 前面；补进来的候选在 `meta` 里有 `"by_mood": True`。`superseded` 现在也要放在 `mood` 后面（`misplaced()` 报告放反的）。存储出错只记访问日志里的 `mood-failed`，不让召回失败。
  - `feiyu-memgate mcp --moods`（默认关）：记住工具多一个可选的 `mood` 参数，搜索工具多一个可选的 `mood` 参数（作为召回的 `context["mood"]` 发出）。没开时工具列表和以前逐字相同。
  - 两个都用时 `mood` 要放在 `date_range` 后面（`misplaced()` 报告放反的）：反过来的话，`date_range` 列出来的记忆会把按心情补的挤出条数上限。
  - 量过的效果（[bench/chat/mood/README.md](bench/chat/mood/README.md)，规则在第一次运行前写下，留出集）：检索时说出心情以后，“只说发生了什么”的心情题也能带出该带的记忆。用网关自己的步骤量，心情由一个接在嵌入向量上的小分类头给出时（它在实验程序里，不在网关里），心情题命中从 62～72 到 90～94，不该触发的话里有 2%～10% 被补了记忆，原有题的安静率和指名召回不变、联想精确率低 0.3～0.9 个百分点；心情由聊天模型给出时是 98～100。所有的话都是语言模型写的，没有真人聊天；带同一种心情的记忆很多时补哪几条没有认真量过。
  - 一种心情下记忆很多时补哪几条：`mood` 步骤多了选项 `pick`（`"newest"` 默认，和以前一样；`"similar"`：补和这句话最近的几条）。为此 `by_mood` 多了可选的 `near`（`by_mood(mood, limit, timeout=None, ctl=None, near=None)`），能按相似度排的存储把类属性 `mood_near` 设成 `True`：`embedding` 是，`hybrid` 跟它交给的那一路，`sqlite` 和 `inmemory` 接受 `near` 但仍按日子排。相似度就是 `find` 给这条记忆的那个（同一个查询向量，走查询缓存，不多请求一次 embeddings 接口；线索照 `find` 的算法算），排的是余弦相似度本身，低于 `floor` 的记忆之间仍是更近的在前；一个心情最多看最新的 1000 条（`MAX_MOOD_SCAN`）。没写 `pick` 的网关和不带 `near` 的调用，答案和以前逐字相同。量过（[bench/chat/mood/README.md](bench/chat/mood/README.md)，两种心情各有 5 条记忆，留出集，心情由调用方说对时）：只说了心情的话命中，`newest` 82%～89%，`similar` 92%～96%；只说了具体起因的话，带线索的 `hybrid` 从 89% 到 99%，其他三种配置差 1～3 个点，因为这样的记忆普通搜索自己就找得到。开发集上差别小得多（−2～0 和 0～+7 个点），没有达到事先写下的换默认值的标准，所以默认没有改。
  - 两段 `mood` 参数说明（MCP 的 `--moods` 和 DSH 插件用的是同一段文字）按原文量过：模型只看到说明，自己决定填不填。留出集上，记忆的心情 144 条里填对 130 条；用网关自己的步骤跑，带着心情说的话带出对应记忆的比例，关键词检索 6% → 57%，混合检索 64% → 80%；代价是模型对 14% 的日常闲话也填了心情，安静率降 2 到 4 个点。材料和全部数字在 [bench/chat/mood/README.md](bench/chat/mood/README.md)。

## 0.5.1

日期：2026-12-04。

0.1.0 之后第一个带版本号的网关版本，包含 2026-11-15 以来的全部改动。这段时间网关没有单独定过版本，各阶段的代码是随 DSH 插件 0.2.0 到 0.5.0 一起发出去的。版本号从 0.1.0 直接到 0.5.1，是为了和内置它的插件对上（插件 0.5.1 内置的就是这一版）；0.2 到 0.5.0 这些号码网关没有用过。

这一版改了 HTTP 接口、配置和 Python 接口，有不兼容的地方，升级前请看“要改的地方”。

### 要改的地方

- **有公开客户端的配置，要给它读的存储声明受众，否则启动报错。** 存储和租户来源多了 `audience`（`"owner"`、`"group"`、`"public"`），客户端也可以写；启动时核对：客户端的 `recall` 里不能有受众比它自己窄的存储，带租户的群级客户端也不能读声明为 `group` 的共享存储。没声明的存储是 `owner`，租户来源是 `group`；不写 `audience` 的客户端，不公开的是 `owner`，`public = true` 的带 `tenants` 是 `group`、不带是 `public`。所以升级后，`public = true` 的客户端读着的共享存储要补一行：在这个存储的表里写 `audience = "public"`（确认里面的内容可以给任何人看之后），例如 `[stores.public_list]` 里加 `audience = "public"`；用代码建 `Gateway` 的，传 `audiences={"public_list": "public"}`。只读 `"@tenant"` 的公开客户端不用改。写入不受影响，`feiyu-memgate check` 会对“受众不是主人的客户端写入主人的存储”提醒一行，并显示每个存储、租户来源和客户端的受众。说明见 docs/configuration.md 的“受众”一节。
- **往打过标记的存储里直接写记忆，要带受众。** 每条记忆现在有自己的受众，召回时检查：直接 `put()` 进存储、不带 `fields={"audience": ...}` 的记忆（旧版本往文件里写、直接的 SQL 也一样）没有受众，按 `"owner"` 处理，只给主人级的客户端看。存储是 `group` 或 `public` 级、并且要给别人看的，`put()` 时写 `fields={"audience": "public"}`，或者事后运行 `feiyu-memgate restamp --config FILE --store NAME --missing`。网关建好时已经给存储里原有的记忆盖了存储声明的受众，通过网关写入的记忆都有受众，不用改。
- **写了自己的召回步骤列表、又有受众不是主人的客户端的配置，要把 `"record_audience"` 加进 `[recall]` 的 `stages`，否则启动报错。** 默认的一套已经有它（在 `linked` 后面、`fill_text` 前面）；`examples/multi-tenant/gateway.toml` 已经加上。
- **`sqlite`、`inmemory`（和 `hybrid` 里的关键词一路）对含拉丁字母或数字的文字改成按整个词匹配。** 以前所有文字都按“相邻两个字符”切，英文的 “green tea” 是 gr、re、ee……，一段几千字符的英文几乎含有任何问题的大部分字母对，排在前面的几乎全是最长的那些记忆；现在连续的字母、数字（和西里尔字母等别的字母）是一个整词，标点和空白结束一个词，中日韩文字仍按相邻两字（加单个汉字）切，“我用Java写” 是 我用、java、我、用、写。对谁有影响：只含中日韩文字和标点空白的文字，词项和每个分数都和以前完全一样（开发集上逐条核对过，`bench/results/dev/` 的记录不变）；含拉丁字母或数字的文字，分数会变：问题里的词要整个出现在记忆里才算，“ava” 找不到 “Java”，“cup” 找不到 “cups”，英文长文本不再因为字母对多而压过短的相关记忆。一个整词在分数里按它的相邻字符对个数算（n 个字符算 n − 1 份，最少 1 份、最多 8 份；中日韩的词项仍是每个 1 份），所以中文句子里夹的英文名分量和以前差不多，英文里 is、the、of 这样的短词比长词轻；两套中文聊天题（各 360 道）改前改后交出的记忆一条不差。在项目自己新增的英文和长文本题上（`bench/long`，留出集，一道题 0.5 个百分点），`sqlite` 的证据排进前 10 条 54.7% → 66.1%（英文世界 46.9% → 64.6%），按默认设置真正交到 18.8% → 29.7%，该安静的题里什么都没交的 22.9% → 62.5%；`hybrid` 在同一套题的开发集上，证据排进前 10 条 78.6% → 98.4%，和 `embedding` 相同（留出集 99.5% 对 98.4%），所以不再建议英文长文本避开 `hybrid`（见 docs/backends.md）；公开题库上的数字没有重新量。手写过这两个后端 `min_score` 的、并且记忆里有英文的，请重新量。**已有的 `sqlite` 库：第一次以可写方式打开时重建一次关键词索引**（新的 `terms` 表，分批读所有记忆的文字，在一个事务里完成，出错就回滚；旧索引先腾出地方，文件不会同时装下两份。大库的第一次打开会多花一些时间：合成文字上 5 万条 40 字的中文记忆约 12 秒，`bench/long/reindex_timing.py` 可以在自己的机器上量），之后这个库**旧版本打不开了**（旧的 `grams` 表换成一张空的占位表，旧版本会报错，而不是悄悄什么都搜不到），升级前请备份。只读方式打开的旧库不升级，继续按旧的切法搜。库里记的切法比这个版本认识的新时拒绝打开。`tidy` 多了 `terms()`、`term_set()`、`term_factor()`，`gram_weights()` 和 `PreparedQuery` 现在按查询的原文和索引的切法算（`unigrams` 参数换成 `scheme`），`index_grams()` 不变。
- 分数线的默认档位从 `precise` 改成 `broad`：`min_score` 和 `relative_score` 不写 `profile` 时用每个存储的 `broad_*` 分数线。用向量存储时每个问题平均交约 2.5 条记忆（以前约 1 条），漏答更少，交出去的杂项更多，对没有答案的问题更少保持安静。原因：项目用在聊天陪伴上，一个话题通常牵到好几条记忆，每轮 1 条太少。两档的数值没有改。要回到以前的行为，在配置里写 `[recall] profile = "precise"`（或只在某一步上写 `profile = "precise"`）。`default_min_score` 等属性名不变，它们是 `precise` 档的分数线（`default_` 是历史命名）；没有声明 `broad_*` 的存储两档都用 `default_*`。每题交得更多，记忆块也更长：记忆块会留在对话历史里的聊天程序，上下文会涨得更快。
- 默认召回步骤多了一步 `newer_first`（在 `relative_score` 后面）：通过分数线的候选里，分数不低于最高分 85% 的几条按日期新的在前。它不丢任何候选，只改顺序；条数上限或字数预算把列表截短时，交付的那几条可能因此不同；记忆没有日期时不起作用。不想要它，在 `stages` 里自己列一套不含它的。
- 默认召回步骤又多了一步 `linked`（在 `newer_first` 后面、`fill_text` 前面）：用 `embedding` 或带 `embedding` 子后端的 `hybrid` 存储时，一次召回可能多返回最多两条和最前面两条记忆连着的记忆（总数仍不超过 `limit`；候选数已经够 `limit` 条，或者一条候选都没有时什么都不加）。接上的记忆和别的记忆一样过 `fill_text`、`redact`、`dedupe`、`budget`，HTTP 回答的字段不变。只用关键词存储（`sqlite`、`inmemory`）或 `openviking` 时没有变化。每跟着一条候选，`embedding` 要把已存的向量扫一遍，所以一次召回最多多两遍扫描。要回到以前的行为：在 `[recall]` 里写一个不含 `linked` 的 `stages` 列表，或者把它的 `max_added` 设成 0（`{ type = "linked", max_added = 0 }`）。写了自己的 `stages` 的配置不变。`[recall] profile = "precise"` 时 `linked` 默认什么也不加（它只在 `broad` 档下量过，`precise` 要的是少而准的答案）：`profile` 会加到没有自己写 `profile` 的 `linked` 上，`max_added` 不写时是 0；写了 `max_added` 的永远优先，所以 `{ type = "linked", max_added = 2 }` 在 `precise` 下照样加。`feiyu-memgate check` 多一行“关联召回”写明最多加几条。
- 召回请求不写 `limit` 时，默认条数从 5 改成 8（`DEFAULT_LIMIT`，上限仍是 10）；Python 客户端的 `recall_limit` 默认值同样从 5 改成 8。原因：在闲聊测试集上量过，只是沾点边的一句话直接找到相关记忆的比例，混合检索（`hybrid`）在开发集和留出集上高了 4.8 和 6.3 个点，向量检索（`embedding`）高了 11.1 和 5.6 个点，没有哪一条因此找不到；代价是这样的一句话平均会多交一些无关的记忆：`hybrid` 多 0.5 到 0.6 条，`embedding` 多 1.1 到 1.3 条（记录见 [docs/design/2026-11-23-default-recall-limit.md](docs/design/2026-11-23-default-recall-limit.md)）。只用关键词检索时没有变化。想保持原来的行为，请求里写 `limit: 5`，Python 客户端写 `recall_limit=5`。
- **比整个字数预算还长的记忆，现在交一段节选，不再整条不交。** 以前 `budget`（默认 1500 字）放不下的记忆整条不放，所以一条比 1500 字还长的记忆永远交不出去，哪怕它排第一。现在：放得下的记忆整条交，和以前一样，任何一次请求里都不会被切；放不下剩下的房间、但不比整个预算长的，仍整条不放、计入 `more`；只有比整个预算还长的那一条，交一段最多 600 字的节选，按句子边界切，选和查询词重合最多的一段（房间剩下不到 200 字时仍不交）。长记忆要交节选，分数还得过一条更高的线（`sqlite`、`inmemory` 是 0.50，别的存储用“精确档”的线，可以用选项 `excerpt_min_score` 改）：一段长文本几乎总含有问题里的几个词，不设这条线的话，开发集上交出的节选五段里有四段是无关的。答案总字数照旧不超过预算。在项目自己的英文和长文本题上（`bench/long`，`sqlite`，留出集，一道题 0.5 个百分点）：按默认设置真正交到证据的题 29.7% → 43.8%（答案所在的记忆比预算还长的 57 道题，原来一道也交不到，现在交到 29 道，其中 24 道的节选里有回答问题的那一句）；代价是该安静的 48 道题里多了 2 道交出了东西（62.5% → 58.3%），每题交出的字数从 309 升到 424。对谁有影响：记忆里有很长的文本（邮件、会议记录、文档）的库；回答里这样的条目多了一个键 `"excerpt": {"start", "end", "of"}`，`text` 就是全文的 `[start:end]`，`of` 是全文字数，偏移按脱敏后的全文算；整条交出的条目没有这个键，所以只认 `id`、`source`、`text`、`score`、`date` 的程序不受影响，但把 `text` 当成整条记忆用的程序（比如拿它去和库里的原文比、去重）要看一下这个键。解释召回里交付了的那一条候选带同样的 `excerpt`（原来的 `cut` 是解释自己的 300 字上限，不变）。`BlockFormatter` 给节选的条目在标签最后加“节选”（英文 `excerpt`），例如 `（记忆，2026-03-09，节选）`，别的条目逐字不变。要回到以前的行为：在 `stages` 里写 `{ type = "budget", excerpt = false }`（自己写了 `stages` 的配置，只要里面有 `budget`，默认也交节选；没有 `budget` 的不变）；新的选项还有 `excerpt_chars`（默认 600，至少 100）、`excerpt_room`（默认 200，至少 50）和 `excerpt_min_score`。存储后端可以声明自己的 `excerpt_min_score`。`Candidate` 多了最后一个字段 `excerpt`，`tidy` 多了 `excerpt_span(text, query, max_chars)`，`drop_oversize`（64 KiB）不变。说明见 docs/api.md、docs/pieces.md 和 docs/configuration.md。
- `embedding` 后端按模型名选用预设（`floor`、`ceil`、默认分数线、查询前缀）。`bge-m3` 的行为不变；配置里用的是 bge-small-zh-v1.5、bge-base-zh-v1.5、embeddinggemma、qwen3-embedding 的，默认分数线会变成各自的预设；其他模型沿用 bge-m3 的数值并在启动时给一行警告。手写过 `floor`、`ceil` 或分数线的不受影响。向量库现在还记着建库时的文档前缀，不一致会拒绝打开。
- 配置里的普通令牌不能以 `fmg1.` 开头（这个前缀留给租户绑定令牌），否则启动报错。
- 客户端配置里的 `token_env` 变成可选：不写表示这个客户端没有令牌，不能通过 HTTP 认证，只能在进程内使用。
- 多租户客户端的 `recall` 里要写 `"@tenant"` 才会搜租户自己的存储，它在列表里的位置就是搜索和排列的顺序（以前总是自动加在最后）。没有 `tenants` 的客户端写 `"@tenant"` 启动报错。
- 错误回答多了稳定的 `code`：`{"error": "...", "code": "..."}`。程序请按 `code` 判断，`error` 的措辞可能改。全部错误码见 api.md。
- 格式不对的 `tenant_id` 现在是 400 `bad_tenant`（以前是 403）；没登记的租户仍是 403，`code` 为 `unknown_tenant`。
- 召回时网关内部的意外错误是 500 `internal`（以前是 503）。
- 召回步骤的默认一套里去掉了 `drop_marker`，要用请自己加在 `fill_text` 后面。
- `min_score` 不写 `value` 时用存储自己声明的分数线（`sqlite` 等的 `precise` 档是 0.3，默认档位的值见最上面一条），都没有才是 0.5；例子里手写的 0.3 去掉了。
- `openviking` 存储的分数现在是换算后的 0..1（原来是 OpenViking 的原始分数）；手写过它的 `min_score` 的，原始分数 x 对应现在的 `(x - 0.5) / 0.5`，或在存储里写 `floor = 0`、`ceil = 1` 保持原样。
- `cold_deadline` 默认是 `deadline` 和 8 秒中大的那个；`tenant_pool_total` 默认是 `pool_size - 2`（以前是 3）。
- `[server]`、`[recall]`、`[write]`、`[redaction]`、`[forgetting]` 里不认识的设置名、类型不对、超出范围，启动时报错。
- 遗忘曲线（`freshness`）第二次修订，行为变了（原因和模拟见 docs/design/2026-11-14-forgetting-curve.md 的第二个“修订”）：
  - 新鲜度对所有状态是同一个有界公式 `floor + (1 - floor) × 保持率`，`floor` 默认从 0.3 改成 **0.7**，钉住的恒为 1。“降权”不再是排序状态（以前降权的记忆没有保底、直接乘保持率），只是报告里的状态。手写过 `floor` 的请重新看一下：现在旧记忆最多损失 `1 - floor` 的分数。
  - `freshness` 多了 `credit`（默认 `"top"`：召回时只有最相关的一条，和相似度不低于它 `credit_ratio`（默认 0.9）倍的几条记一次“用到”；`"all"` 是原来的做法，`"none"` 召回从不记）。**默认行为变了**：以前返回的每一条都记。
  - 清理的“刹车”改成限速：每次清理、每个存储最多忘 `max(max_forget_min, max_forget_fraction × 条数)` 条，先忘保持率最低的，其余留到后面的清理（报告里的 `held`）。`max_forget_fraction` 默认从 0.2 改成 **0.02**，新增 `max_forget_min`（默认 5）。以前超过比例整个存储都不删，现在每次都会删一小批。网关后台清理的日志行多了 `held=`。`forget sweep --force` 仍然取消限制。
- 两个客户端用同一个令牌，启动报错。
- 写了限制却没有拼图执行时启动报错：`daily_writes` 要有 `daily_cap` 守卫，`public = true` 要有 `redact` 步骤和守卫。
- 同一个插槽里，同一个名字注册给两个不同的东西会报错。
- 自带客户端不再截断：超过 4000 字的消息、超过 16000 字的一次写入、超过 500 字的查询词都不发送（写入报 `failed`，召回不查）。
- 自己做拼图请从 `feiyu_memgate.pieces` 导入；`feiyu_memgate.core` 是内部实现。
- 自己写召回步骤的例子搬到了 `examples/custom-stage/`，配置里写 `type = "recency_stage:Recency"`。
- 检索质量（都只在开发集 `examples/eval` 上选，没有看测试集 `bench/data`，细节和数字见 backends.md）：
  - `sqlite`、`inmemory` 的分数从“问题的二元组有多少在记忆里”改成按稀有程度加权的重合度（二元组加单个汉字，权重是 BM25 逆文档频率），
    分数线默认值仍是 0.30（比例 0.75，见下面“默认阈值”）。同一条记忆的分数会变，手写过这两个后端 `min_score` 的请重新量。
    旧版本建的 sqlite 库可写方式打开时会自动重建一次索引（只读方式打开则继续只按二元组搜）。
  - `embedding` 的 `floor` 默认从 0.30 改成 0.40，分数线默认值从 0.30 改成 0.50（余弦 0.45 → 0.60）；`hybrid` 的分数线默认值从 0.30 改成 0.70（融合方式没变）。
    手写过 `floor`/`min_score` 的不受影响；用了旧默认值又想保持原样的，写 `floor = 0.30`、`min_score` 的 `value = 0.30`。
  - 默认召回步骤多了一步 `relative_score`（紧跟 `min_score`）：只留分数不低于本次最高分一定比例的候选。默认比例由后端声明。不想要它，在 `stages` 里自己列一套不含它的。
  - **默认阈值在大开发集 `bench/dev`（160 条记忆、110 个问题）上重新选了一次**（原来的在 30 题的 `examples/eval` 上选，对测试集偏严）。规则事先写定、不看测试集：`balanced = (可答题数 x 交付F1 + 安静题数 x 安静率) / 总题数`，网格 `min_score` 0.05..0.80 x 比例 0.50..0.95 或不用，见 backends.md。新值（`min_score` / 比例）：`sqlite`、`inmemory` 0.30 / 0.75，`embedding` 0.50 / 0.85，`hybrid` 0.70 / 0.85，`openviking` 0.55 / 0.95（之前在 `examples/eval` 上选的值是 0.20 / 0.6、0.40 / 0.8、0.55 / 0.8、0.5 / 通用的 0.6，从未发布）。手写过这些值的不受影响。
  - `openviking` 后端现在声明 `default_relative_ratio`（0.95）。
- 默认召回步骤多了一步 `superseded`（在 `linked` 后面、`record_audience` 前面）：没有任何记忆被标记为被取代时，它原样放行，召回的结果和以前逐字相同；`POST /v1/explain` 回答里的 `stages` 数组多一项 `"superseded"`，在 `"linked"` 后面。写了自己的 `stages` 的配置不受影响。`model.FIELDS` 多了最后一个成员 `superseded_by`（不是请求的字段，见新增）；`POST /v1/memories/list` 和 `/get` 里被取代的记忆的 `fields` 里有它；HTTP 的路径从十条变成十一条。

### 新增

- **`feiyu-memgate --version` 打印版本号。** 版本号在 `pyproject.toml`、`feiyu_memgate.__version__`、这份更新记录和两份 README 里现在是同一个，由 `tests/test_version.py` 检查。
- **文档：README 重排，“快速开始”提到前面。** 基准测试的完整结果和各项目的特点与取舍，从 README 挪到了 [docs/benchmarks.md](docs/benchmarks.md)（英文是 [docs/benchmarks.en.md](docs/benchmarks.en.md)），内容没有改，README 里留一张结论表。以前指向 README 这两节的链接（比如 `README.md#公开数据集perltqa-与-locomo`）要换成新页面的。仓库里 Markdown 文件之间的链接现在由 `tests/test_docs_links.py` 检查。
- **新增行为准则、issue 表单和 pull request 模板**：`CODE_OF_CONDUCT.md`、`.github/ISSUE_TEMPLATE/`、`.github/PULL_REQUEST_TEMPLATE.md`。
- **向量存储可以用 numpy 把扫描加快两个数量级，结果不变（新选项 `fast_scan`，默认关）。** numpy 仍然不是依赖。存储的选项里写
  `fast_scan = true`、机器上又装了 numpy 时，`embedding`
  的 `find` 和 `neighbours` 先用一次矩阵乘法粗筛，再把可能进前几名的少数几条交给原来的代码精确重算，所以排名和分数与以前逐位相同
  （测试里对同一批记忆开两个库逐项比对）。合成数据（1024 维，本机单核，`bench/speed.py`，不含取查询向量的时间）：1 万条记忆一次搜索
  132.8 毫秒 → 0.68 毫秒，每条带三条线索时 547.7 → 3.29；5 万条 670.4 → 4.96 和 2754.5 → 22.18。代价：内存里多一份同样大的向量，
  每次写入后的第一次搜索要重排这份矩阵（1 万条 6.8 毫秒，5 万条 36.2 毫秒）。默认关的原因：numpy 在存储打开时加载，而在 Windows 上，
  进程里有线程等着读管道形式的标准输入时，这次加载会一直卡住（DSH 插件启动的网关就是这种进程，所以插件不打开它）。
  说明和整张表见 backends.md 的“扫描提速”。CI 有两个任务装 numpy 跑这些比对，其余任务不装、跳过它们。
- **关键词存储（`sqlite`）打分不再把候选的原文重新切词，结果不变。** 索引里已经记着每条记忆的词项，打分直接用挑候选时读到的索引行；
  没读完的词项只对候选逐条查索引，线索只切索引指到的那些。合成文字上一次搜索（毫秒，`bench/speed.py`）：1000 条 19.3 → 3.6，
  1 万条 63.4 → 22.0，5 万条 61.2 → 32.2；每条带三条线索时 37.1 → 9.7、85.0 → 48.8、91.1 → 59.3。库越大、线索越多，省得越少。
  另外，按权重打分时一段文字只规范化一次（以前两次），`inmemory` 也因此略快，没有单独量。
- `bench/speed.py`：只用标准库的计时脚本，合成数据，量 `embedding`（有无 numpy 两条路径）和 `sqlite` 一次搜索的耗时；上面的数字都出自它。
  它量的是速度，不是找得准不准。

- **新记忆取代旧记忆：写入时标记，召回时让位。** 写入消息可以带 `replaces`（1 到 3 条旧记忆的原话），客户端有新的设置 `replace`（默认关）时，网关在新记忆写进去之后，按每条原话在同一个存储里找最像的一条（相邻两字组的交并比不低于 0.8，看不见的、已经被标记的、新记忆自己不算），给它的字段 `superseded_by` 写上新记忆的地址；回答多一个 `"replaced": N`。召回步骤 `superseded`（默认的一套里在 `linked` 后面，选项 `mode`）：标记只在新记忆还在同一个存储里、对读的人看得见时才算数；默认 `"after"` 什么都不隐藏，新记忆排在旧记忆前面、两条取较高的分数，`"drop"` 把旧记忆拿掉；新记忆被忘掉后标记自己不再起作用。核心记忆的规则选择不会选被取代的记忆，主人手动加上的照旧。存储的可选能力 `set_fields(ref, changes)`（`sqlite`、`inmemory`、`embedding`、`hybrid`），旧的数据库文件照常能打开；遗忘存档里标记跟着字段一起存。不自动判断哪条被取代、不删除、不改正文。在闲聊测试集的留出集上量过：让聊天模型（Claude Haiku）写标记，变更题里旧的排在新的前面，`hybrid` 31.2% 到 1.0%，`embedding` 35.4% 到 1.0%，只交了旧的没交新的都到 0.0%，六条事先写下的规则都成立；`replaces` 推荐用但默认关，没有在真实的聊天里试过。设计和理由见 [docs/design/2026-12-04-replaced-memories.md](docs/design/2026-12-04-replaced-memories.md)。
- 主人可以手动标记：新路由 `POST /v1/memories/replaced`（要 `manage`，只给主人本人），Python 客户端的 `set_replaced`，命令行 `feiyu-memgate memories replaced STORE REF --by REF|--clear`；`memories list` 和 `show` 标出被取代的记忆。`feiyu-memgate check` 对有 `replace` 的客户端写出写入存储能不能标记。两个 Python 客户端的写入调用都可以带 `replaces`，新的 `remember_result` 同时返回标记了几条。
- `feiyu-memgate mcp --replaces`（默认关）：记住工具多一个可选的 `replaces` 参数，保存成功的句子会说标记了几条旧记忆；要网关那边的客户端有 `replace`。

- **按日期找记忆：召回步骤 `date_range`（不在默认的一套里）、存储的可选能力 `dated`、日期说法解析器。** “上周我都忙了些啥”没有内容可搜，“去年冬天墩墩那次是怎么回事”里别的时候的墩墩是杂讯。`date_range` 从问题里认出一个日期说法（中文和英文：今天、昨天、N天前、上周、上周三、这个月、上个月底、3月、3月5日、2025年、去年夏天、年初、上半年、元旦、国庆、最近、前阵子、明天、下周，last week、March 2025、in May 等，全表见 docs/dates.md），换成一段日子；属于这段日子的候选排到前面（`mode = "prefer"`，在候选之间交换分数，分数的集合不变，原来的分数记在 `meta["similarity"]`）或只留它们（`"only"`）；没有这样的候选时（`add_when`：`"none"` 默认、`"always"`），而且那段日子已经过完（`add_for`：`"past"` 默认只对结束日早于今天的列，`"any"` 对每一段都列；“今天”“这周”“最近”“明天”这样包含今天或在将来的日子不列，属于它的候选照样排到前面），向有 `dated` 的存储要那段日子里最新的几条，最多 `add` 条（0 到 8，默认 4）、不超过 `limit` 的余地，补进来，分数夹在属于这段日子的候选和别的候选之间。默认下“这周我都干了啥”“明天有什么安排”不列，要列写 `add_for: "any"`。选项还有 `future`（`false` 时关于将来的说法不理会）、`utc_offset_hours`。“今天”先看请求 `context` 里的 `today`（真实的 `"YYYY-MM-DD"`，不是就不理会），再看当前时间加偏移。不在默认的一套里：不写它的网关，每个请求的回答逐字节和以前相同；写了它，没有日期说法的问题也什么都不变。要写在 `min_score`、`relative_score` 后面、`record_audience`、`fill_text`、`redact`、`dedupe`、`budget` 前面，补进来的记忆才会被查受众、读全文、脱敏、去重、算字数；`feiyu-memgate check` 会提醒放反的。后端的可选能力 `dated(start, end, limit, timeout=None, ctl=None)`：列出日子（字段 `event_date` 是真实日期就用它，否则 `date`）落在一段里的记忆，新的在前，同一天按 ref，最多 50 条，`score` 为 0.0；`sqlite`、`embedding` 一条 SQL 做完，不扫文字，不请求 embeddings 接口，`inmemory` 在内存里，`hybrid` 交给向量那一路，`openviking` 没有。`model.memory_day`、`core/dates.py` 的 `find_range(text, today)` 是新的内部函数；`RecallContext` 多了 `stores`（`recall()` 在步骤开始前放进去的、这次请求搜的存储的一份拷贝，来源名到后端），自己写的步骤想自己去问存储时从这里取。在闲聊测试集的留出集上量过：只说了一个时段的话，该想起的记忆交出的比例，`hybrid` 从 9.4% 到 96.9%，`embedding` 从 16.7% 到 93.8%，说了话题的话和普通题的命中率没有变，三条事先写下的规则都成立（DSH 插件的开关 `advanced.dateRecall` 默认开，网关里仍要自己写进 `stages`）；空时段仍交相似度找到的记忆，“这周”“明天”不列，数字和限度见 docs/design/2026-12-04-date-phrases.md；没有在真实的聊天里试过。说明见 docs/dates.md、docs/api.md、docs/backends.md。
- **主人管理记忆：翻看、搜索、导出、换线索（删除只在命令行）。** 以前一条记忆能写入、召回、钉成核心记忆、被遗忘曲线忘掉，却没有地方看存了些什么。客户端多了设置 `manage`（默认关）：启动时核对客户端的受众是 `owner`、网关有 `[identity]`、客户端列了 `platforms`（不要 `[standing]`），否则启动报错。三个新路由，都只给主人本人（`speaker` 认出来是主人，否则 403 `forbidden`，别的字段不看）：`POST /v1/memories/list`（分页翻看，`source`、`query`（正文或线索里含有，不分大小写）、`offset`、`limit`（默认 20，最多 50），一条最多给前 300 个字，另给 `total` 和每个存储的 `count`、`listable`、`cues`）、`POST /v1/memories/get`（一条的整段正文）、`POST /v1/memories/cues`（换掉或清掉一条的线索，线索过这个客户端的脱敏，不算当天的写入次数，不碰遗忘的账本）。读的是这个客户端 `recall` 和 `write` 里的共享存储，租户自己的存储从不参与；每条记忆自己的受众、客户端的脱敏照旧检查；访问日志里只有计数。新的稳定码：`bad_source`、`bad_id`、`bad_offset`、`unsupported`（409）；路径一共十条；写死的上限见 docs/api.md。没有 `manage` 客户端的网关和以前一个字节都不差（行为记录逐字节核对过）。存储多了可选的能力 `set_cues(ref, cues)`（`sqlite`、`inmemory`、`embedding`、`hybrid`）：只换线索，正文、日期、字段、正文的向量不动，结果和用同样内容重新写一次一样；`embedding` 只给新线索算向量。Python 客户端多了 `list_memories`、`get_memory`、`set_cues`（`MemoryClient` 和 `LocalClient`，不抛异常，不合规的参数不发）。命令行多了 `feiyu-memgate memories list|show|export|cues|delete`，直接用配置建出网关、不需要网关在运行、不需要 `manage`、不过脱敏；`delete` 要 `--yes`，`[forgetting]` 管着的存储先存档再删，`forget restore` 能找回；`check` 多了“记忆管理”一节。`Forgetting` 多了 `forget_now(key, store, refs)`。`bench/design_probe.py` 的路由检查改成十条，并多查三个新路由默认被拒绝。说明见 docs/api.md、docs/configuration.md、docs/security.md 和 docs/design/2026-12-04-owner-management.md。
- **新命令 `feiyu-memgate mcp`：用 MCP（模型上下文协议）经标准输入输出把记忆交给宿主。** 两个工具：`memgate_search`（搜索，返回记忆块，没找到或没能查找时说明白）和 `memgate_remember`（记住一件事，`--cues` 时可带召回线索），措辞取自 DSH 插件的两个工具。`--config FILE --client NAME` 在本进程内建网关（`LocalClient`），`--url URL` 连已经运行的网关（`MemoryClient`，令牌从 `--token-env` 指的环境变量读，默认 `FEIYU_MEMGATE_TOKEN`）；`--tenant`、`--tenant-bound`、`--speaker`、`--context`、`--recall-limit`、`--read-only`、`--cues`、`--instructions`、`--bare-block`、`--language` 见 docs/mcp.md 和 docs/api.md 的 `mcp` 一节。同时说带握手的 `2025-11-25`、`2025-06-18`、`2025-03-26`、`2024-11-05` 和无状态的 `2026-07-28`，按请求区分；只有标准库。标准输出里只有 MCP 消息，命令自己的话和每次调用一行（工具名、状态词、毫秒）写在标准错误，不含查询词、记忆内容和令牌。**还没有在真正的 MCP 宿主应用里跑过**；除了这个项目自己的测试，还用官方的 Python 客户端库核对过（见下一条和 docs/mcp.md 的“核对过的和没有核对的”）；JSON-RPC 批量请求不支持。设计记录见 docs/design/2026-12-04-mcp-entry.md。
- `feiyu-memgate mcp` 用官方的 Python 客户端库（PyPI 上的 `mcp`，2.3.0）经标准输入输出连真实命令核对过四轮（旧的握手方式、库自己选的 2026-07-28、带 `--cues --instructions`、指定 2026-07-28 带 `--cues`），全部通过；这个库和核对脚本不在仓库里，还没有在真正的 MCP 宿主应用里跑过，见 docs/mcp.md。
- 闲聊测试集 `bench/chat` 的每个世界多了三个列表：`updates`（事实变了和只是说得更细）、`dated`（带日期说法的话）、`partials`（一条记忆里两件事只变了一件），由语言模型写、另一个模型实例单独审阅；新脚本 `bench/chat/timecases.py`（命令 `dated`、`updates`、`partials`、`regular`）通过真实的网关量它们，输出只有编号和数字。结果见 docs/design/2026-12-04-date-phrases.md 和 docs/design/2026-12-04-replaced-memories.md。
- Python 客户端：`MemoryClient.recall_detail` 和 `recall`（以及 `LocalClient`）多了只能按名字传的 `limit=None`，给了整数就作为请求的 `limit` 发出，不给时请求体和以前逐字节相同；不是整数（`True`/`False` 也不是）不发送，`recall_detail` 得 `None`、`recall` 得 `[]`。`explain` 早就有这个参数。
- **召回线索：写入一条记忆时可以顺带写几条“什么时候该想起它”的短语。** `POST /v1/remember` 的消息多了可选的 `cues`：1 到 6 条字符串，每条去掉首尾空白后 1 到 60 个字符、不含换行，同一条消息里完全相同的只留第一条，不合规整个请求 400，新的稳定码 `bad_cues`（`null` 等于没写，线索不算在消息的字数限制里）。写入守卫 `redact` 像清洗正文一样清洗每条线索，清洗后是空的丢掉；自己写的守卫如果新建消息字典，要和 `fields` 一样把 `cues` 带过去。后端多了类属性 `stores_cues`（基类 `False`），只有声明了的存储才收到线索，别的（比如 `openviking`）把线索丢掉，写入照常成功；`put(..., cues=)`、`put_many` 的字典项 `"cues"`、消息里的键 `"cues"`，`records()` 和 `record(ref)` 给有线索的记忆多一个键 `"cues"`。`inmemory` 和 `sqlite`（新表 `cues`，旧版本忽略它，以可写方式打开时自动建）记下线索，也按线索搜：线索的词项单独建索引（`sqlite` 里是新表 `cue_terms`，以可写方式打开时自动建，上一版写的、有线索没有 `cue_terms` 的文件会在下一次可写打开时补上），一个词项的权重数的是有它的记忆条数加有它的线索条数、总数是记忆条数加线索条数，一条记忆的分数是 `max(文字的分数, 最好的一条线索的分数 - cue_margin)`，由线索得分的命中带 `Hit.meta["via"] = "cue"`；两个存储有新的选项 `cue_margin`（0 到 0.5，默认 0.0）和 `use_cues`（默认 `true`，`false` 时只搜文字）；在聊天测试集的开发集上按排名量（用语言模型写的线索），关键词打分时需要的那条记忆排进 60 条里前 8 条的比例，只看文字是 51.4%，每条线索当成一条单独的文字来打分并取最好的一条时是 70.1%；`embedding` 给每条线索算一个向量（和记忆的文字在同一批请求里），搜索时一条记忆的余弦是 `max(文字的余弦, 最好的两条线索余弦的平均 - cue_margin)`，由线索得分的命中带 `Hit.meta["via"] = "cue"`，解释召回里这条候选带 `"via": "cue"`（普通召回的回答不变）；新的选项 `cue_margin`（`bge-m3` 预设 0.03，别的预设 0.05、没有量过）和 `use_cues`（默认 `true`）；`hybrid` 把线索交给每个记线索的子后端。没有线索的存储，回答和以前一样。Python 客户端的 `remember_messages` 让 `cues` 通过。`bench/chat/run.py` 多了 `--cues`（可重复）、`--cue-margin`、`--keyword-cue-margin`、`--keyword-cues on|off`、`--vector-cues on|off`、`--min-score`、`--ratio`，不给它们时输出一个字节都不差。线索由写记忆的人写（比如宿主的聊天模型），网关从不调用模型。在项目的聊天测试集（`bench/chat` 的开发集，bge-m3）上，用语言模型写的线索，只沾点边的一句话里相关记忆排进 60 条里前 8 条的比例从 69% 变成 86%，保持一半的时候安静的前提下能交出去的从 42% 变成 78%。三条配套的规则：线索多于三条时每多一条让分再加一点（`cue_margin_step`）；有线索的记忆在 `broad` 档下用更严的分数线（存储声明的 `broad_cued_min_score`：`hybrid` 0.50，`embedding` 配 bge-m3 是 0.40），没有线索的记忆和库不变；`hybrid` 里线索只在向量那一路搜（选项 `keyword_cues`）。走真实的网关、留出集各跑一次：`hybrid` 随口一句话带出该想起的事实 66.7% → 75.0%（每条 3 条线索）和 77.1%（6 条），交出的里面相关的 46.5% → 51.5% 和 53.8%，没什么可想起时什么都没交 31.2% → 39.6% 和 54.2%，点名的话少带出 2 到 3 个点；`sqlite` 是 17.4% → 27.8% 和 40.3%。说明和代价见 docs/api.md 和 docs/backends.md。
- **核心记忆：主人的几条记忆，宿主每次对话取一次，总是放在聊天模型面前。** 配置里加 `[standing]`（`state` 是状态文件，`budget_chars` 默认 800，`item_max_chars` 默认 120，`utc_offset_hours` 默认 0，`rule` 默认 `"none"`）；客户端多了 `standing` 和 `standing_edit`（都默认 `false`，后者要求前者）。默认里面只有主人自己手动加上的记忆（去掉的永远不选）。按规则自动挑是单独的、默认关着的设置 `rule`：`"none"`（默认）或 `"identity"`，别的值启动报错；`"identity"` 时网关每天另外按规则选一次：`kind` 是 `identity`、说的是主人、不超过 `item_max_chars` 字的记忆，在预算内按日期从早到晚，排在主人加上的后面，主人的选择优先。默认关着，是因为回复上的检验里主人自己指定的有明显的效果，按规则选的没有量出效果。改了 `rule`，当天缓存的选择不再使用，会重新选。不调用任何模型，存着的文字从不被改动。新接口 `POST /v1/standing`（取）和 `POST /v1/standing/core`（改标记），新的稳定码 `bad_set` 和 `unknown_memory`；Python 客户端多了 `standing()` 和 `mark_core()`（两个客户端同一份代码，失败时分别得 `{}` 和 `None`，从不抛异常）；命令行多了 `feiyu-memgate core show|add|remove|clear`，`feiyu-memgate check` 多一节说明核心记忆。**只给主人本人**，四个条件缺一不可：客户端写了 `standing = true`、客户端的受众是 `owner`、网关有 `[identity]` 和 `[standing]` 并且客户端列了 `platforms`（这三条启动时核对，不满足启动报错），以及每次请求的 `speaker` 认出来是身份表标的主人（别的人、替身码、没写 `speaker` 得到空的 `core`）。只有受众是 `owner` 的共享存储参与，租户的存储从不参与；每条记忆自己的受众照样检查（和 `record_audience` 步骤用同一个比较函数）；状态文件里只有地址，没有文字；返回的文字每次从存储里现读，经过这个客户端的脱敏。`/v1/standing` 和 `/v1/standing/core` 在 `admit()` 里有自己的权限检查，光有召回的权利不够。不写 `[standing]`、也没有客户端用 `standing` 时，网关的每个回答和以前一个字节都不差（这两个接口对所有客户端是 403）。`POST /v1/standing` 还多一个可选的 `detail`（布尔，别的值是 400 `bad_detail`）：`true` 是给设置页的管理视图，要客户端有 `standing_edit`、`speaker` 是主人本人（否则 403），网关此刻重新选一次并存成当天的选择，回答 `core`（每项多 `how`：`added` 或 `rule`）、放不进预算的 `left_out`、主人去掉的 `removed`（记忆已不在时没有文字）、`characters` 和 `budget`，以及 `rule`（`"none"` 或 `"identity"`，让页面说明自动挑选开着还是关着；`feiyu-memgate core show` 和 `check` 也说是哪一个），有存储列不出记录时是 503 `unavailable`，不给旧的回答；Python 客户端的 `standing()` 多了 `detail=False` 参数。不写 `detail` 或写 `false` 时，回答和以前一个字节都不差。说明见 docs/api.md、docs/configuration.md 和 docs/security.md。量过的只有这些：在闲聊测试集上，打开 `rule = "identity"` 时，“`kind` 是 `identity`”这条规则让需要的长期事实在留出集的 62.5% 的题里放到了模型面前（用向量存储时，不用核心记忆是 51.4%），平均每人约 82 字；主人手动标对的话是 100%。别的效果没有量过，不要从这几个数字往外推。这个测试集的用例是语言模型写的，另外用单独的一遍检查过。
- 召回和解释的请求多了可选的 `history`：最近几轮对话，最多 6 项，每项 `{"role": "user" 或 "assistant", "content": 1 到 500 字、不能是空白}`，项里别的键丢掉；不合规 400，新的稳定码 `bad_history`；`null` 或不写等于没有。它作为 `RecallContext.history`（`{"role", "content"}` 字典的列表，没带时是 `[]`）交给召回步骤，不交给别的任何东西：自带的步骤都不读它，网关不存它、不写进日志，所以回答和带不带它无关；它只是给自己写的步骤的入口，自带的行为没有变。`MemoryClient` 和 `LocalClient` 的 `recall_detail`、`recall`、`explain` 多了只能按名字传的 `history=None`，给了才发送，不合规的不发送、和超长的查询词一样失败。说明见 docs/api.md。
- 受众隔离场景 `bench/audience/`：十五个 JSON 场景（主人的私聊记忆和群、公开客户端，一个群和另一个群，客户端报了别的平台的账号，限定只替主人说话，同一个人在两个宿主上，复制的存储文件，同一个文件两个存储名，没有受众的记录和旧版本写法的行，遗忘后恢复，解释召回，答案里的字段，替身码，消息要求更窄的受众），不用模型，用真的网关和 SQLite 文件核对；`python -B bench/audience/run.py` 运行（`--json FILE` 写出结果）。`tests/test_bench_audience.py` 跑全部场景，并把十项保护逐个关掉，要求相应的场景失败；`linked` 接上来的记忆的受众检查写成同一个文件里的普通测试。说明见 `bench/audience/README.md` 和 docs/security.md。
- **网关认识人了：`[identity]` 身份表。** 宿主报告说话人用账号 `<平台>:<编号>`（`aiocqhttp:10001`）；`[identity]` 的 `type = "table"` 是一张人和账号的表（`[identity.people.<名字>]` 里写 `owner = true` 和 `accounts = [...]`，整张表正好一个主人），所有宿主来问得到同一个答案。有了它，写入消息的 `speaker` 和新的 `about` 必须是账号，网关在写入守卫和脱敏之前把它们换成人名，没登记的账号换成 `anon:` 加 16 位十六进制的替身码（密钥来自 `hash_key_env`，按存储名分开）；换算后的 `speaker`、`about` 进记忆的字段，原来的账号不进守卫、存储和日志。角色是 `assistant` 的消息，说话人一律是 `self`。没有 `[identity]` 时，`speaker` 照旧，`about` 检查后丢掉，已有的行为和回答都不变。
- 客户端多了 `platforms`（可以报哪些平台的账号，不写就一个账号都报不了）和 `only_for`（只替表里这几个人说话）：越过的请求整个 403 `forbidden`；`about` 说的是别人，只有受众是 `owner` 的客户端可以。没有 `[identity]` 时写这两项启动报错。`ClientPolicy` 多了 `platforms`、`only_for` 两个字段（排在最后），`Gateway` 多了 `identity=`，召回步骤的 `RecallContext` 多了 `person`。
- `POST /v1/recall` 和 `POST /v1/explain` 多了可选的 `speaker`（账号）：不是账号 400，新的稳定码 `bad_speaker`；平台和 `only_for` 的规则同写入。换算后的值是 `RecallContext.person`，自带的步骤都不用它。`POST /v1/used` 不带 `speaker`，不受 `only_for` 管。
- 新的拼图插槽 `identity`（基类 `IdentityProvider`，内置 `table`），见 docs/extending.md。`feiyu-memgate check` 显示身份来源、每个人有几个账号（不显示账号）、谁是主人、有没有密钥，客户端那一行显示 `platforms` 和 `only_for`。说明见 docs/configuration.md 的“`[identity]`：身份表”、docs/api.md 的“账号和身份”、docs/security.md。

- 记忆的字段和每条记忆自己的受众：存储记录七个可选字段（`speaker`、`about`、`channel`、`audience`、`origin`、`event_date`、`kind`；`speaker` 和 `about` 只有配了 `[identity]` 才有东西往里填，见上面的身份表），`Hit` 和 `Candidate` 多了最后一个字段 `fields`，后端多了 `stores_fields`、`put(..., fields=)`、消息里的键 `"fields"`、`records()`、`record(ref)`（`sqlite`、`embedding`、`hybrid`、`inmemory` 记录字段，旧文件以可写方式打开时自动加列，只读打开不改；旧版本仍能读写升级后的文件，但它重写一条记忆时会清掉这一行的字段）。`POST /v1/remember` 的每条消息可以带 `channel`、`origin`、`event_date`、`kind`、`audience`（值不合规 400 `bad_messages`，`null` 等于没写）：目标存储记录字段时，网关在写入守卫之前把它们合成消息的键 `"fields"`，并给每条记忆盖上受众章（目标存储的受众，消息可以要求更窄的、不能更宽；`channel` 没写时用 `context` 里的 `channel`），不记录字段的存储收到的消息和以前一样。`ClientPolicy` 多了 `origins`（默认 `("said", "tool")`，写了别的来历 403 `forbidden`，来历只是记录、不凭它给权限）和最后一个字段 `fields`（配置里的 `fields = [...]`：召回的每一项里带上这些字段，不写时回答不变；受众不是 `owner` 的客户端不能列 `speaker` 和 `about`）。`POST /v1/explain` 的每条候选在记忆有字段时带 `fields`。
- 新的召回步骤 `record_audience`（默认的一套里，在 `linked` 后面、`fill_text` 前面）：记忆自己的受众比客户端窄就拿掉，没有受众按 `"owner"` 算；存储不记录字段或没打过标记时放行；主人级的客户端不受影响，`linked` 接上的记忆也检查。后端多了 `stamp_audience(level)`（第一次调用给没有受众的记忆盖章并记下，以后什么都不做；只有可写的、有字段列的存储能打标记）、只读属性 `checks_audience` 和 `set_audience(level, only_missing)`；网关建好时给每个共享存储打一次标记，租户存储每次由提供方交出时打。它拦住复制的存储文件、指向同一个文件的两个名字、没盖章就进来的记忆（见 docs/security.md）。受众不是主人的、能召回的客户端必须有一个执行它的召回步骤，否则启动报错；`feiyu-memgate check` 在客户端那一行写它拿到哪些字段，并对召回不逐条记录受众的存储提醒一行。
- 新命令 `feiyu-memgate restamp --config FILE --store NAME [--tenant ID] (--missing | --all)`：`--missing` 给没有受众的记忆设上存储声明的受众，`--all` 给每一条设上它（改了声明之后有意放宽或收窄整个存储）。遗忘恢复存档里没有受众的记忆（这个改动之前存的档）时，用存储声明的受众写回。说明见 docs/configuration.md 的“每条记录的受众”。
- 解释召回：新的请求 `POST /v1/explain`（docs/api.md）。回答是召回的 `results`、`more`、`failed`、`busy`，再加 `stages`（召回步骤的名字）和 `candidates`（这次看过的每条候选：`found`、`score`、`outcome`（`delivered`、`dropped`、`deferred`、`over_limit`、`not_reached`）、拿掉它的步骤 `stage`、添加它的步骤 `added_by`、脱敏并截到 300 字的 `text`、`date`），最多 100 条，多了有 `candidates_cut`。只给配置了 `explain = true` 的客户端（`ClientPolicy` 多了最后一个字段 `explain`），别的客户端 403；启动时要求这个客户端有 `recall` 且受众是 `owner`。它不运行各步骤的 `finish()`，不算一次用到；没有开解释的普通召回，回答和耗费都和以前一样。`MemoryClient` 和 `LocalClient` 多了 `explain()`，`feiyu-memgate check` 在开了它的客户端那一行写“可以查看召回的解释”。
- 受众级别（见上面“要改的地方”）：`ClientPolicy` 多了最后一个字段 `audience` 和属性 `reach`，`Gateway` 多了 `audiences=` 参数和 `audience_of(名字)`，召回步骤的 `ctx.audience` 是这次请求的客户端的受众。
- 客户端可以发送 `context`：`MemoryClient` 和 `LocalClient` 的 `recall`、`recall_detail`、`remember`、`remember_status`、`remember_messages` 多了只能按名字传的参数 `context=None`；不传时请求体和以前一样。约定三个常用的键 `channel`、`chat`、`via`，网关不解释它们，也不能把它们当身份（docs/api.md）。
- AstrBot 示例插件的主人编号要带平台前缀：`FEIYU_MEMGATE_OWNER_IDS` 写成 `平台名:编号`（例如 `aiocqhttp:10001`），同一个号码在另一个平台上不再被当成主人；没有 `:` 的条目被忽略，启动时记一条警告（只写条数）。召回和记忆的请求带上 `context`（`channel` 是平台名，`chat` 是 `private` 或 `group`）。**已经在用这个示例的请改环境变量**，否则主人的私聊不再召回。
- 关联召回：后端有了可选的能力 `neighbours(ref, limit, timeout=None, ctl=None)`（和已存的某一条最相似的最多 `limit` 条记忆，分数用后端自己的 0..1 相关度，不含它自己；`embedding` 用已存的向量，不请求 embeddings 接口，`hybrid` 问有这个方法的子后端再合并；`sqlite`、`inmemory`、`openviking` 没有），和召回步骤 `linked`（选项 `top` 默认 2、`max_added` 默认 2、`minimum` 默认 0.60；放在 `newer_first` 之后，`feiyu-memgate check` 会提醒顺序放反）。它在分数线之后，取最前面 `top` 条候选，把和它们最相似、相似度不低于 `minimum` 的记忆最多接上 `max_added` 条，总数不超过 `limit`，所以不改变“什么时候保持安静”。聊天测试题 `bench/chat`（bge-m3、`embedding` 后端、`broad` 档）的留出集上：连着的记忆被交出去的比例 29.2% → 42.7%，直接相关的那条 54.2% → 56.2%，每道闲聊交出的条数 3.73 → 4.27，交出去的条目里相关的占比 34.9% → 36.7%，追问命中和安静的比例没有变。这些数字只对 bge-m3 而言；别的模型沿用同一个 0.60，没有量过。每个划分只有 48 道闲聊，一道题约 2 个点。`RecallContext.run` 多了可选的 `until`（让等待比总时限早结束）。`bench/chat/run.py` 多了 `--linked on|off`（默认 `on`，是网关的默认步骤；`off` 是不含 `linked` 的默认步骤），用来在真实网关上量前后。设计和试过的其他做法见 docs/design/2026-11-18-linked-recall.md。
- 文档：`docs/api.md`（API 参考：HTTP 接口、Python 客户端、扩展接口、命令行、DSH 插件的接口，逐项按代码核对）。HTTP 接口和“写死的上限”两节从 `configuration.md` 移到了这里，原处留有指向新位置的说明。`docs/development.md`（开发指南）、`docs/extending.md`（二次开发指引）。
- 示例：`examples/custom-backend`（一个文件写成的存储后端）、`examples/chat-loop`（一轮对话从查询到写入的完整流程）。
- 自动检查：每次推送和每个 pull request 在 Linux 和 Windows 上运行网关和两个插件的测试（`.github/workflows/ci.yml`）。
- 记忆的日期取自消息自己的 `time`：`sqlite`、`embedding`、`hybrid`、`inmemory` 后端写入时，消息的 `time` 开头是真实存在的 `YYYY-MM-DD` 日期（后面可以接 `T` 或空格再接时间）就用这个日期，不换算时区；没有或不合格时和以前一样（当天的 UTC 日期，`inmemory` 不记日期）。**已经发送 `time` 的客户端，升级后会在记忆上看到这个日期，而不再是 UTC 的当天。** `openviking` 后端不涉及。新增 `feiyu_memgate.backends.base.message_date(message, default)`。
- `BlockFormatter.format` 多一个可选的 `today`（`YYYY-MM-DD`，`format_block` 同）：传了之后资料块写明今天的日期，每条有日期的记忆带上多久以前（今天、昨天、前天、N 天前、N 周前、N 个月前、N 年前），规则公开为 `feiyu_memgate.client.block.age_text`。不传或传的日期不合格时，输出和以前逐字相同。AstrBot 示例插件传入本机日期，`remember` 工具保存时带上本机的当前日期时间。
- DeepSeek Harness（DSH）插件，在 `plugins/` 下，发布到 npm：`dsh-feiyu-memgate`（自带网关、自动召回、记住和查找两个工具、设置页面，默认关键词检索）和可选的 `dsh-feiyu-memgate-embed`（本机 CPU 运行向量模型，模型点击后才下载）。两个包的版本号各自独立。
- AstrBot 示例插件：宿主不支持临时消息片段时，记忆块不再接到系统提示词末尾（那样每轮都会让提示词缓存失效），改为接在当前消息的文字末尾；`FEIYU_MEMGATE_FALLBACK` 可选 `message`（默认）、`system`、`off`。历史里留下的旧记忆块不会进入下一次的查询词，同一段记忆不会连续接两次。新增 `BlockFormatter.strip()`。插件的逻辑现在有测试（用模拟的 AstrBot 接口）。
- 召回步骤 `newer_first`（见上）。在开发集和测试集上，新旧两条记忆都被交付时新的排在前面的比例，默认的向量配置从约六成到全部；两份数据里这类问题分别只有 12 和 20 道。
- 租户绑定令牌：多租户客户端写 `tenant_binding = "token"` 后，`token_env` 里的密钥只用来铸造令牌，每个租户一个派生令牌（`feiyu-memgate tenants token --config <文件> --client <名字> --tenant <租户号>`），网关无状态校验，请求里的 `tenant_id` 可以不写，写了且和令牌不一致回 403 `tenant_mismatch`。`tenant_token_generation` 加一即吊销该客户端的全部派生令牌。这种客户端的限流先查每个租户自己的额度、通过了才扣总量，一个租户不能把别的租户挤掉。默认仍是原来的自报租户号，`check` 会对它给一行提醒。细节和限度见 security.md。
- 进程内客户端 `feiyu_memgate.client.LocalClient`：和 `MemoryClient` 同样的方法和返回值，不起服务、不占端口、不需要令牌，走的是网关自己的准入、召回和写入入口。代价（没有信任边界）和用法见 embedded.md，例子在 `examples/embedded/`。
- 分数线档位：`[recall] profile`（或 `min_score`、`relative_score` 的 `profile` 选项）在每个后端声明的两套分数线之间选择：`broad`（宽松，现在的默认，见“要改的地方”第一条）和 `precise`（少而准）。两档的数值、选法和实测取舍见 backends.md。
- `embedding` 后端的 `query_prefix`、`document_prefix` 选项，和上面说的五个模型的预设。
- `feiyu-memgate check` 会提醒：放错位置的召回步骤、自报租户号的多租户客户端、看起来不随机的铸造密钥、只设了合计每日上限的绑定客户端；并显示当前的分数线档位。
- 文档 deployment.md：进程形态、检索档位（从不用模型到 1.16 GB 共六档，各自的内存、延迟和质量）、分数线档位。
- 基准：四个更轻的向量模型和两个宽松档位的结果行，“交付里新的排在旧的前面”这一指标，分档对比图；混合后端的融合方式在开发集上重新比较过，结论是保持不变，并且它在测过的配置里都没有明显超过单用向量（`bench/experiments/`）。
- 基准的设计自查：`bench/design_probe.py` 在进程内实际运行本项目，测十项设计性质（只测本项目），结果和限度见 `bench/results/design/self-check.md`；被测项目的功能事实（形态、检索方式、写入是否调用大模型、默认交付、遗忘、许可证）见 `bench/results/design/features.md`。
- `POST /v1/used`：聊天程序回报这次回复真正依赖了哪几条召回结果（`{"used": [{"source", "id"}...], "tenant_id"?}`，最多 20 项），网关给这几条在账本里记一次“用到”，回 `{"status": "ok", "recorded": n}`；没配置遗忘时回 `recorded: 0`。新错误码 `bad_used`（400）。只能刷新时钟，不能删、改、读。Python 客户端：`MemoryClient.report_used(items, tenant_id=None)`。
- `feiyu_memgate.pieces`：做拼图要用的全部名字。`NULL_CTL`（什么都不做的取消控制）公开了；`ctl.cancelled` 和 `ctl.on_cancel(fn)` 让不是套接字的阻塞操作也能被取消。
- 加载配置时，配置文件所在的文件夹排在 Python 搜索路径最前面：放在配置旁边的拼图写 `模块名:类名` 就能用。
- 拼图可以有 `start(gateway)` 和 `close()`；召回步骤和写入守卫有 `name`（注册表填）和 `enforces`；召回步骤有 `cheap`；写入守卫有 `rollback(ctx)`。
- 召回结果每条带 `id`（存储里的编号）；回答多了 `busy`（几个存储忙没去查）。`Hit.meta` 会带到 `Candidate.meta`。
- 召回步骤 `relative_score`（选项 `ratio`、`gap`，`cheap`）；后端可以声明 `default_relative_ratio`，像 `default_min_score` 一样。
- `bench/dev_eval.py`：在开发集（默认 `bench/dev`）上打印命中率（Hit@1、Hit@5、交付命中）、精确率、安静率和 `balanced`；`--search` 做固定规则的阈值网格搜索并写 `bench/results/dev/<后端>.md`，`--sweep` 给出分数线 × 比例的取舍表，`--candidates` 读已算好的候选列表（`openviking` 用 `bench/adapters/openviking/run.sh dev` 生成）；`bench/README.md` 说明基准、测试集规则和各适配器的跑法。
- 基准适配器：`feiyu-memgate-sqlite`、`-embedding`、`-hybrid` 改用召回结果里的 `id`、用当前默认的召回步骤；新增 `feiyu-memgate-full`（hybrid + 默认步骤 + `freshness`，遗忘账本用临时文件，不做清理）。
- `tidy.idf_weight`、`tidy.gram_weights`、`tidy.index_grams`；`PreparedQuery` 可以带词权重。
- 写入的消息可以带 `time` 和 `speaker`；召回和写入都可以带一个小的 `context` 对象，召回步骤和写入守卫在 `ctx.context` 里看得到。
- 写入守卫或存储什么都没留时回 200 `{"status": "skipped"}`，不占当天次数；自带客户端多了 `skipped` 这个结果。
- 客户端设置 `daily_writes_total`（整个客户端每天的写入上限）和 `rate_limit_total`（多租户客户端合计的每分钟请求上限，默认 `rate_limit` 的 10 倍）。
- `[server]` 的 `store_max_inflight`：一个存储同时最多几个调用。
- `[redaction]` 的每一项可以写成带 `type` 和选项的表。
- 深度健康检查多了 `recall_busy_1h` 和写入的 `untracked`。
- 支持 `Expect: 100-continue`：检查都过了才让客户端发请求体，没过直接回答。
- Python 客户端（`MemoryClient`、`LocalClient`）能带上身份和记录字段了：`recall_detail`、`recall`、`explain` 多了只能按名字传的 `speaker=None`；`remember_status`、`remember` 多了 `speaker`、`origin`、`kind`、`event_date`；`remember_messages` 的消息可以带 `about`、`channel`、`origin`、`kind`、`event_date`、`audience`，值用网关自己的检查函数核对，不合规整个调用得 `"failed"`，什么都不发。不给这些参数时，发出的请求和以前完全一样。说明见 docs/api.md 的“Python 客户端”。
- AstrBot 示例插件现在给每次召回和每条写入的记忆带说话人 `平台名:发送者 ID`，`remember` 工具还带 `origin = "tool"`。主人可以由网关判断：新变量 `FEIYU_MEMGATE_OWNER_BY_GATEWAY=1`，只在 `FEIYU_MEMGATE_OWNER_IDS` 没设置或为空时生效，这时每个有平台名和发送者 ID 的私聊都带着主人的令牌和说话人发给网关，由身份表和 `only_for` 决定（别人得 403，不显示也不存）。原有的配置行为不变：设了 `FEIYU_MEMGATE_OWNER_IDS` 的照旧只认名单里的账号，两个变量都没设的私聊照旧没有记忆，只是请求里多了说话人。网关没有身份表时不要用新变量，见插件的 README。
- 新的例子 `examples/two-hosts/`：DSH 和 QQ 机器人共用一个网关，身份表给主人两个账号，两个宿主各一个客户端、都只替主人说话，群聊另有自己的存储；`tests/test_two_hosts.py` 用这份配置验证同一个人在两个宿主上是同一个人、群里读不到主人的记忆、陌生人被拒、群里没登记的人只以替身码入库。
- 一次写入几条消息，在 `sqlite` 和 `inmemory` 存储里现在是全有或全无：以前逐条写，第三条失败时前两条已经存下，调用方只知道失败，重发会存两遍。现在先全部准备好再一次写入，中途出错或者调用方已经超时放弃，一条都不留。`embedding` 和 `hybrid` 本来就是这样；`openviking` 做不到（docs/backends.md“一次写入几条消息”）。
- `hybrid` 存储搜索时同时问它的子后端，每个都拿到完整的时限（以前一个问完再问下一个，各分一份时间），延迟是最慢的那个。某个子后端出错或超时，以前只是悄悄跳过；现在记进 `child_failures`，并在这次请求的访问日志里留下 `child-failed`。搜索结果和以前一样。
- `embedding` 存储的搜索和读取不再等写入：读走只读连接（新设置 `max_readers`，默认 8），把向量读进内存也不占写入的锁。库里多了一个写入计数（`info` 表的 `gen`），用来发现别的进程写过；旧版本打开这样的库不受影响。搜索结果和以前一样。
- 自己写的后端可以调用 `ctl.note(词)` 给这次请求的访问日志留一个词（只写原因，不写内容；`ctl` 可能没有这个方法，用 `getattr` 取）。
- 文档里加了五张图，画的是已有的表，数字没有变：关联召回开和关、默认条数上限、减少无关记忆被用上的两个办法、回复盲评（在各自的设计记录里），字数预算（在 configuration.md 里）。画图脚本 `bench/notes_charts.py`，数字在 `bench/results/notes.json`，`tests/test_bench_notes_charts.py` 核对每个数字都在出处文档里。

### 修好的

- **被忘掉的记忆恢复时带回它的召回线索。** 遗忘的存档以前只存正文、日期和字段：一条有线索的记忆被清理掉，再用 `forget restore` 恢复，线索就没了。现在存档多一列 `cues`（旧的存档文件打开时自动加上这一列，原有的行没有线索），清理和 `Forgetting.forget_now` 把线索一起存档，`restore` 把它们写回记录线索的存储（`stores_cues`）；不记录线索的存储照旧只写回正文、日期和字段。没有线索的记忆，存档和恢复和以前一样。`Archive.add` 多了 `cues=None`，`Record` 多了 `cues`（列表）。
- **`embedding` 后端：一条过长的文字不再让整次写入失败。** 以前接口拒收其中任何一条（常见的是文字超过模型的长度上限，公开测试集里有一条 12246 个字符的就这样），整次写入都失败，同一次写的其他记忆也存不进去，调用方只看到“embeddings request failed”。现在接口用 400、413、422 或 500 拒收时，一批改成一条一个请求重发，被拒收的那一条把发给接口的文字砍一半再试，直到收下；不算前缀、256 个字符以内的文字还被拒收，才像以前一样整次失败。存下来的永远是完整原文，只是这样的记忆，向量代表它的开头部分；后端多了只读属性 `shortened`，记着有多少条是这样取的向量。其他失败（401、404、429、503、连不上、超时等）不变，不重试。用 `embedding`（或 `hybrid` 里的 `embedding` 子后端）写入长文本的人受益，HTTP 接口不变。
- **公开数据集（PerLTQA、LoCoMo）的结果更正。** 补做了写入对账：每个配置发去多少条记忆、库里存下多少条（`bench/external/results/write-audit.json`，README 的“写入对账”一节）。dsh-fish-memory 在两个数据集上、lingshu 在 LoCoMo 上存下的记忆比发去的少 5% 以上，原先公布的数字是在没有装满的库上测的，已从这一节的表和图中移出；前者是本测试的喂法造成的，后者来自它自己的写入关卡。其余配置发去多少存下多少，或差在 5% 以内。本项目自己的数字和自有题库的结果没有变。`bench/external/report.py` 现在按这份对账自动把存下不足的配置移出并写明原因。
- 解释召回（`POST /v1/explain`）：一条记忆如果存储返回过、被分数线拿掉、又被 `linked` 带了回来，它的 `added_by` 以前是 `null`，只能从 `score` 和 `found` 不相等看出来；记忆不多的库里每条记忆都会被存储返回，所以关联带回的记忆几乎都不带这个标记。现在 `added_by` 写带它回来的那一步，`found` 仍是存储当初返回的分数。召回的回答和解释里别的字段没有变化。
- 命令行在写不出中文的控制台或管道上（例如语言设为西文的 Windows，编码是 cp1252）不再以 `UnicodeEncodeError` 和退出码 1 结束：写不出的字符显示成替代符号，命令照常完成。要看到正常的中文，设环境变量 `PYTHONUTF8=1`。
- `pyproject.toml` 的构建要求改成 `setuptools>=77`：`license = "MIT"` 加 `license-files` 的写法从这个版本起才被接受。
- 没装 `cryptography` 时，测试 `test_a_wrong_key` 报错而不是跳过。
- 文档里和代码不一致的几处：`healthz?deep=1` 里 `stores` 的取值（`ok` 或 `down`）、`limit` 类型不对时的错误码、`/v1/remember` 对 `role` 和空内容的要求、`/v1/used` 的上限、`WriteRejected` 按状态码取的默认错误码。
- HTTP 服务器把 `PUT`、`DELETE`、`PATCH`、`HEAD`、`OPTIONS` 都当成 `GET` 处理，`DELETE /healthz` 会回 200 和健康信息。现在每个方法用自己的名字：路由表里没有的“方法 + 路径”回 405 `method_not_allowed`（路径不认识回 404），访问日志里是真实的方法；`HEAD` 只回状态和头，没有正文。
- 写入守卫抛异常时以前可能留下做了一半的事：现在回 500 `guard_error`，什么都不写，已经放行的守卫按相反顺序撤回。
- 每日写入上限在同时来的写入下可能被超过：现在先占名额后写，没成就还回去。
- 召回步骤出错时以前整次召回失败：`admit` 出错只丢那一条，`prepare` 出错回 503 `stage_error`，不返回没检查过的结果；`admit` 回了看不懂的答案也丢掉那一条。
- 一个存储返回了不合规的结果，以前可能让整个召回出错：现在只算它没查成。
- 召回的时限以前不管召回步骤：现在时限到了就停，剩下的计入 `more`。
- `more` 以前会把明显会被丢掉的候选也算进去：现在放不下的候选先过一遍便宜的步骤，`more` 是“最多还有几条”。
- 线程池满时以前直接放弃：现在召回最多等一小会儿（0.25 秒以内），写入等不到回 503 `busy`，并且和“存储坏了”分开统计。
- 一个卡住的存储以前能占满所有工作线程；多租户请求以前按每次存储调用记配额，一个请求能占多份。
- 编造租户编号以前能放大请求次数和写入次数，限流表也会无限变大。
- 连接数满时的 503 现在也是 JSON。
- 自带客户端把中文转义成 `\uXXXX` 发送，一次写入在限制以内也可能超过 64 KiB 被拒绝：现在按 UTF-8 发。
- 写入跟踪表满了被挤出去的写入以前不计数：现在记为 `untracked`。
- `openviking` 后端对真实的 OpenViking v0.5.3 核对后修了三处（以前只在手写的假服务器上测过）：`refs()` 翻的
  `fs/ls?recursive=true` 在真实服务器上只列目录，240 个文件一个也看不见，现在用 `fs/tree` 加 `offset` 翻页；
  `delete()` 对不存在的文件以前回 `True`（服务器回 200 而不是 404），现在先 `fs/stat` 再删，不存在回 `False`；
  分数对任何问题都偏高，默认的 `min_score` 什么都滤不掉，现在像 `embedding` 一样用 `floor`（默认 0.5）和
  `ceil`（默认 1.0）换算成 0..1，原始值在 `Hit.meta["raw_score"]`。默认值只在 `examples/eval` 开发集上用 bge-m3
  选出，依赖向量模型，说明见 backends.md。

## 0.1.0

第一个公开版本，从来源项目的记忆模块里拆出来并改成可配置的框架。

- 拼图注册表：`backend`、`recall_stage`、`write_guard`、`redactor`、`tenants` 五种插槽，支持配置里写模块路径、代码里注册、安装包入口点三种方式。
- 网关：按令牌分权限（`ClientPolicy`）、多租户隔离、限流、每日写入上限、召回总时限和冷启动时限、深度健康检查、写入结果跟踪。可以走 HTTP，也可以在同一个进程里直接调用。
- 后端：`openviking`、`sqlite`（关键词检索，不需要模型）、`inmemory`。
- 召回步骤：`min_score`、`source_weight`、`drop_marker`、`fill_text`、`drop_oversize`、`redact`、`dedupe`、`budget`。
- 写入守卫：`redact`、`daily_cap`。
- 租户：`keyfile`、`directory`。
- 客户端：`MemoryClient`、`build_query`、`BlockFormatter`。
- 工具：`feiyu-memgate` 命令行，加密备份、召回评测、租户密钥管理。
- AstrBot 接入示例。
- 文档：架构、拼图、配置、安全模型、路线图、原始设计文档、同类项目调研。
