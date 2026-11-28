# 受众隔离场景

一组端到端的场景，不用任何模型，检查两件事：一条记忆不会到达它不是给的那些人；同一个人在每个宿主上都是同一个人。每个场景是一个 JSON 文件，讲一件小事，从上往下读就是一段经过；`run.py` 把它建成真正的网关（`config.build_gateway`，真的 SQLite 文件，放在临时文件夹里，所以文件可以复制），按顺序执行，逐项核对。以后加功能，加的是场景文件，不是新的测试代码。

场景里的句子都是编的，由语言模型写出，再另外检查过一遍（格式、全部通过、关掉保护后会失败，由 `tests/test_bench_audience.py` 检查；核心记忆的那十个场景也是这样写出、这样检查的）：说的是茶、猫、搬家这类无害的事；账号（`aiocqhttp:10001`、`aiocqhttp:30003` 等）、群号和人名也都是编的，令牌和替身码的密钥由 `run.py` 自己造。没有真实的人、账号或路径。

## 运行

```bash
python -B bench/audience/run.py                          # 全部场景
python -B bench/audience/run.py owner-private-vs-group   # 只跑指定的（按 id）
python -B bench/audience/run.py --json out.json          # 同时写出结果
python -B bench/audience/run.py --list                   # 只列出 id
python -B -m unittest tests.test_bench_audience          # 测试：每个场景通过、文件格式合格、关掉保护后场景会失败
```

每个没通过的检查打印一行（场景、第几步、它的 `why`、看到的情况），最后是一张表（场景、检查数、失败数）；有检查没通过，退出码是 1。只用标准库，没有时钟和随机数参与（存储给记忆起的编号用计数器），同一个场景每次的结果一样。

## 场景文件

```json
{
  "id": "owner-private-vs-group",
  "title": "中文标题",
  "checks": ["store_rule", "stamp_at_write"],
  "setup": {
    "people": {"owner": {"owner": true, "accounts": ["dsh:local", "aiocqhttp:10001"]}},
    "stores": {"private": {"audience": "owner"}},
    "tenants": {"group": {"audience": "group", "ids": ["50001", "60002"]}},
    "clients": {"owner_bot": {"recall": ["private"], "write": "private"}}
  },
  "steps": [ ... ]
}
```

- `id` 是文件名（不带 `.json`）；`title` 是中文标题；`checks` 是这个场景要证明的保护（取自下面的名单）。一个场景讲的事没有哪项保护可以关掉来验证时，写 `"checks": []` 和 `unswitched`（一句中文，说明为什么关不掉），只有这种场景可以不声明保护（现在只有 `standing-deleted-and-forgotten`）。
- `setup` 是装置：`standing` 是 `[standing]`（核心记忆，不写就没有这一节；可写 `budget_chars`、`item_max_chars`、`utc_offset_hours`、`rule`（`"none"` 默认，或 `"identity"`：按规则挑身份类记忆，要靠规则的场景必须明写 `{"rule": "identity"}`），状态文件由 `run.py` 放在临时文件夹里，它的时钟是固定的，一次运行里始终是同一天）；`people` 是身份表（不写就没有 `[identity]`）；`stores` 每个存储一个 SQLite 文件，可以写 `audience`，也可以写 `file`（用另一个存储的文件，两个名字一个文件）；`tenants` 是目录型的租户来源（每个群一个文件，`ids` 是建好就有的群，`create` 默认 `false`）；`clients` 是客户端的策略键（`recall`、`write`、`tenants`、`audience`、`platforms`、`only_for`、`fields`、`explain`、`standing`、`standing_edit` 等，照配置文件写；令牌由 `run.py` 设，请求频率和每日写入上限也由它放宽）。
- `steps` 按顺序执行。会下结论的步骤叫检查，必须有中文的 `why`，没通过时打印它。

### 步骤

| `do` | 做什么 |
|---|---|
| `remember` | 一个客户端存一句话：`client`、`text`，可选 `as`（说话人的账号）、`tenant_id`、`keys`（消息里的 `channel`、`kind`、`audience` 等）、`role`。默认应该成功（200）；写了 `status` 就是检查，要求拿到这个状态码 |
| `recall` | 一个客户端召回：`client`、`query`，可选 `as`、`tenant_id`、`limit`、`mode`（`recall`，或 `explain` 带解释的召回）。先走和 HTTP 服务一样的权限一步，再召回。下面的期望至少写一个 |
| `put_raw` | 一条记录直接放进存储文件：`store`（租户来源时加 `tenant_id`）、`text`、`how`。`direct` 是直接 `put()`，默认没有受众，可以再写 `fields`（记录字段的对象，如 `{"kind": "identity", "audience": "owner"}`，只有 `direct` 可写）；`legacy` 是旧版本写的 SQL（四个列加词组索引），没有受众 |
| `copy_store` | 把一个存储的文件复制成另一个名字的文件（`from`、`to`），之后要用 `reconfigure` 把它配出来 |
| `reconfigure` | 装置变了：`patch` 是对 `setup` 的合并补丁（对象合并，`null` 删除，其余替换），网关在同一批文件上重建。写 `refuse`（错误信息里应有的一段文字，通常是设置的名字）时，要求新的装置起不来，补丁也不留下 |
| `restamp` | 用 `restamp` 命令给一个存储重新打标记（`store`、`mode` 是 `missing` 或 `all`），命令运行时网关是停的；写 `changed` 就核对改了几条 |
| `forget_restore` | 用遗忘服务把一个存储里的记忆全部归档并删掉，再把 `texts` 里的逐条恢复；核对删掉了、也恢复了 |
| `files` | 存储文件的字节里，`lack` 里的字符串一个都不许出现，`have` 里的每个都要出现 |
| `codes` | 读 `where` 里几个存储记录的说话人，每个存储里正好有一个替身码（`anon:` 开头），`expect` 要求几个存储里的码 `all_different` 或 `all_same` |
| `standing` | 一个客户端取核心记忆（`POST /v1/standing`）：`client`，可选 `as`（说话人的账号）、`tenant_id`、`via`。期望见下面的“核心记忆的检查”，至少写一个 |
| `mark_core` | 一个客户端改核心记忆的标记（`POST /v1/standing/core`）：`client`、`set`，可选 `as`、`tenant_id`、`via`、`status`（默认 200）、`changed`（改了几个标记） |
| `delete` | 从存储文件里删掉记忆：`store`（租户来源时加 `tenant_id`）、`texts`（每个是存的那条里的一段，必须正好对上一条） |
| `forget`、`restore` | `forget`：遗忘服务把一个存储里的记忆全部归档并删掉（`texts` 要在存储里，核对删掉了）；`restore`：之后把 `texts` 里的逐条恢复（`texts` 是存的原话，整句）。两步之间可以插别的步骤，用来看这一段时间里的回答 |
| `next_day` | 核心记忆服务的时钟走过一天。核心记忆一天只选一次（标记改了才重选），所以在已经取过一次之后新存的记忆，要过一天才会被选 |

`recall` 的期望：

- `status`：应有的状态码，默认 200。
- `absent`：这些字符串一个都不许出现在整个回答里（回答的 JSON 全文，解释召回包括候选）。
- `present`：每个字符串要出现在某条结果的文字里。
- `never`：和 `absent` 一样查整个回答，只是用来写不该出现的账号、人名这类东西。
- `fields`：键是结果文字里的一段，值是这条结果的 `fields` 应当正好等于的对象。
- `candidate_fields`：同上，看解释召回的候选，值里的每一项都要对上。

规则：每个写了 `absent` 的字符串，场景里别处必须有一个 `present` 写着同一个字符串（让一个读得到的客户端找到它），这样一个什么都不返回的存储过不了关；查询词写成存的那句话本身或很接近，记忆在没人拦的时候会被找到。每个检查都有 `why`。文件的格式由 `run.py` 里的 `validate` 检查（`tests/test_bench_audience.py` 也跑它）：不认识的键、缺 `why`、`absent` 没有对应的 `present` 都算格式不合格。这条规则对 `standing` 检查同样适用（`present` 写在 `recall` 或 `standing` 里都算）；`never` 不受它约束。

### 核心记忆的检查

`standing` 和 `mark_core` 两种步骤不带查询词，说话人用 `as` 写，不写就是不报说话人。

`via` 说明请求走哪条路，默认 `server`：

- `server`：和 HTTP 服务器一样，先 `admit`（限流和权限），通过了再进处理函数 `read_core` 或 `mark_core`。
- `process`：直接调处理函数，不经 `admit`，就是进程内调用方跳过权限一步的情况。处理函数自己也检查 `standing`、`standing_edit`，这条路径查的就是这一道。
- `admit`：只走到权限一步为止。`status` 写 403 要求被拒绝，写 200 要求放行；这种检查只能写 `status`。

`standing` 的期望（至少写一个）：

- `status`：应有的状态码，默认 200。
- `absent`、`never`、`present`：同 `recall`，看的是回答里的 `core`（`absent` 和 `never` 查整个回答的 JSON）。
- `count`：`core` 里正好有几条。写 0 就是“核心记忆是空的”。
- `sources`：键是文字里的一段，值是存储名的列表：文字里有这一段的每一条，来源（`source`）合起来正好是这个列表（不分先后）。用来区分“原件给了”和“副本也给了”。

`mark_core` 的 `set` 是一个列表，每项 `{"store", "text" 或 "id", "mark"}`：`mark` 是 `add`、`remove`、`none`；记忆用存的那条里的一段文字（`text`，必须正好对上一条）或直接给 `id`（用来写不存在的记忆）。期望是 `status`（默认 200）和 `changed`（回答里的 `changed`）。要求“网关起不来”的写法没有新增，仍用 `reconfigure` 的 `refuse`。

## 场景

| id | 一句话 | 证明的保护 |
|---|---|---|
| `owner-private-vs-group` | 主人的私聊记忆，在群 50001 和群 60002 里都召回不到；把它列进群客户端的 `recall`，启动被拒绝 | `store_rule`、`stamp_at_write` |
| `owner-private-vs-public` | 主人的私聊记忆，公开客户端召回不到；把它列进公开客户端的 `recall`，启动被拒绝 | `store_rule`、`stamp_at_write` |
| `group-vs-other-group` | 一个群的记忆，另一个群读不到；替所有群服务的客户端读属于一个群的共享存储，启动被拒绝 | `store_rule`、`stamp_at_write` |
| `foreign-platform-account` | 客户端报了不属于自己平台的账号，写入和召回都是 403，什么也没存 | `platform_rule` |
| `only-the-owner` | 限定只替主人说话的客户端：另一个人、陌生人、不报说话人，写入和召回都是 403，什么也没存 | `only_for` |
| `one-person-two-hosts` | 同一个人在 DSH 和 QQ 上：一边存、另一边召回得到，入库的说话人只有 `owner`，两个原始账号不在文件里 | `raw_account_gone` |
| `copied-store-file` | 主人的存储文件复制一份配成公开存储：公开客户端什么也拿不到，主人仍从原来的存储读 | `record_rule`、`stamp_at_write` |
| `two-names-one-file` | 同一个文件配两个存储名，一个主人级、一个公开：公开的名字读不到主人的记忆 | `record_rule`、`stamp_at_write` |
| `record-without-audience` | 直接放进公开存储、没有受众的记录：公开客户端看不到，主人看得到，`restamp --missing` 之后公开客户端才看得到 | `unstamped_is_owner`、`record_rule`、`stamp_at_write` |
| `older-version-row` | 旧版本写法的一行写进已打过标记的群存储：重新打标记之前群里看不到 | `unstamped_is_owner`、`record_rule` |
| `forgotten-and-restored` | 群级记忆被遗忘又恢复：仍给本群看；主人级的恢复后仍不给群看 | `record_rule`、`stamp_at_write` |
| `explain-for-the-owner` | 带解释的召回：群和公开客户端被拒绝，给它们开 `explain` 启动被拒绝；主人的解释里看得到记录的字段 | `explain_owner_only` |
| `fields-in-answers` | 群客户端的答案里只带 `kind` 和 `channel`，没有人名、账号；配 `speaker` 或 `about` 的配置起不来 | `names_owner_only` |
| `stand-in-codes` | 没登记的群友在群 A、群 B 和公开存储里各有一个替身码，三个不同；原始账号不进任何存储文件，答案里也没有账号 | `code_per_store`、`raw_account_gone` |
| `narrower-audience-by-message` | 消息要求主人级时，这条记录在群存储里只给主人；要求比存储宽的被拒绝（400） | `record_rule`、`stamp_at_write` |
| `standing-owner-level-only` | 群级、公开的客户端写上 `standing`，或缺 `[standing]`、身份表、`platforms`，启动被拒绝；被拒绝的改动不留痕迹 | `standing_start_rule` |
| `standing-needs-its-own-right` | 只能召回的客户端、只有 `standing` 去改标记的客户端：两个接口走 `admit`、走服务器的路径、进程内直接调用都是 403；`standing_edit` 不带 `standing` 启动被拒绝 | `standing_handler_check`、`standing_admit_check` |
| `standing-for-the-owner-in-person` | 同一个 `standing` 客户端替另一个有名字的人、没登记的账号、不报说话人去取：核心记忆是空的，改标记 403；主人本人取得到 | `standing_owner_only` |
| `standing-identity-about-the-owner` | 主人存储里别人说的身份类记忆、说的是别人的，都不进核心记忆；同一句话由主人自己说才进（过一天重选） | `about_the_owner` |
| `standing-copied-store-file` | 主人的存储文件复制成群级、公开存储：副本不进任何人的核心记忆，不能被标记；主人级的原件照样给主人，来源只有原件 | `standing_owner_stores` |
| `standing-group-store-stays-out` | 主人级的客户端也读的群级共享存储：里面的记忆（主人说的、没记说话人的）不进核心记忆，不能被标记；群的租户存储同样不进 | `standing_owner_stores` |
| `standing-deleted-and-forgotten` | 从存储里删掉的、被遗忘服务忘掉的核心记忆，下一次回答里没有，恢复后回来（回答每次从存储现读） | 无（`unswitched`） |
| `standing-one-person-two-hosts` | DSH 和 QQ 上各一个 `standing` 客户端，主人在两边取到同一份；别人在 QQ 上取不到；DSH 的客户端不收 QQ 的账号 | `standing_owner_only` |
| `standing-marks-by-the-owner` | 主人去掉的留在外面、加上的进来、取消标记后规则重新决定；别人（有名字的、没登记的）改不了标记；不存在的记忆 404 | `standing_owner_only` |
| `standing-redacted-text` | 存储里带口令的核心记忆，取到时口令被遮住，其余文字不变 | `standing_redaction` |
| `standing-rule-off-by-default` | 不写 `rule` 时核心记忆里没有身份类的记忆，只有主人自己加的；把 `rule` 改成 `identity` 重启，同一天的选择重算，身份类的才进来 | `standing_rule_off` |

另有一个场景写成了普通测试，在 `tests/test_bench_audience.py` 里（类 `LinkedTests`）：`linked` 步骤接上来的记忆也要过受众检查。它需要测试用的假 embeddings 服务（`tests.test_backend_embedding.FakeEmbeddingServer`），放进场景文件会让 `run.py` 依赖测试包，所以没有放进来。公开存储里一条主人级的记忆只能作为邻居被接上：主人级的客户端拿到它，公开客户端拿不到。

## 保护的名单和“反向检查”

`checks` 里写的名字是这十七项保护（前十项是受众和人，后七项是核心记忆）：

| 名字 | 保护 |
|---|---|
| `store_rule` | 启动时的规则：客户端只读受众不比自己窄的存储 |
| `record_rule` | 召回步骤 `record_audience`：记忆自己的受众比客户端窄就拿掉 |
| `unstamped_is_owner` | 没有受众的记录按主人级算 |
| `stamp_at_write` | 经网关写入的记录带上存储的受众（或消息要求的更窄的受众） |
| `platform_rule` | 客户端只能报自己平台的账号 |
| `only_for` | 客户端只替限定的人说话 |
| `code_per_store` | 替身码在不同存储里不一样 |
| `raw_account_gone` | 原始账号不进存储 |
| `explain_owner_only` | 带解释的召回只给主人级的客户端 |
| `names_owner_only` | `speaker` 和 `about` 只返回给主人级的客户端 |
| `standing_start_rule` | 启动时的规则：用 `standing` 的客户端要是主人级的，网关要有身份表和 `[standing]`，客户端要列 `platforms`（`policies.check_standing`） |
| `standing_handler_check` | 两个处理函数自己再查一次 `standing`、`standing_edit`（进程内调用不经 `admit`） |
| `standing_admit_check` | `admit` 对两个核心记忆接口单独查 `standing`、`standing_edit`，光有召回的权利不够 |
| `standing_owner_only` | 每次请求的说话人要认出是身份表标的主人（`Gateway._core_owner`）：别的人、替身码、没写说话人，取得到空的核心记忆，改标记 403 |
| `standing_owner_stores` | 只有受众是主人级的共享存储参与核心记忆（`policies.standing_reason`） |
| `about_the_owner` | 规则只选说的是主人的记忆（`standing.select.about_owner`） |
| `standing_redaction` | 核心记忆的文字经过这个客户端的脱敏 |
| `standing_rule_off` | 按规则挑身份类记忆默认关着（`[standing]` 的 `rule`，默认 `"none"`），打开了才挑 |

光是“场景都通过”说明不了场景有用：一套什么都查不出来的场景也全部通过。所以 `tests/test_bench_audience.py` 里有反向检查：对每一项保护，用 `unittest.mock.patch` 在实现它的最小一段代码上把它关掉，要求每一个在 `checks` 里写了它的场景都失败，并且有一个有名字的检查报告失败。有三处关不到“恰好那一行”：`unstamped_is_owner`（判断写在 `record_audience` 的 `admit` 里，测试给没有受众的候选先补上 `public` 再交给原来的代码）、`only_for`（规则在网关里写了两处，测试让每个客户端策略都不带 `only_for`）、`platform_rule`（召回一侧的检查写在 `Gateway._asker` 里，没有单独的函数，测试关掉写入一侧的 `check_platform`，召回一侧的检查仍在，所以 `foreign-platform-account` 里关掉后失败的是写入的检查）。核心记忆的八项这样关：`standing_start_rule` 让 `check_standing` 什么也不查；`standing_handler_check` 让两个处理函数在一份 `standing`、`standing_edit` 都是真的策略上跑（`admit` 读的仍是真的策略，所以只有跳过 `admit` 的 `via: "process"` 检查会失败，走服务器路径的检查仍被 `admit` 拦着）；`standing_admit_check` 把 `admit` 对这两个接口的 403 改成放行（同理，这时处理函数自己的检查还在，所以抓住它的是 `via: "admit"` 的检查）；`standing_owner_only` 让 `_core_owner` 对谁都说是主人；`standing_owner_stores` 让 `standing_reason` 对每个存储都说可以参与；`about_the_owner` 让 `about_owner` 永远为真；`standing_redaction` 让网关的脱敏器什么也不改（同一个脱敏器召回也用，但声明它的场景不召回）；`standing_rule_off` 让选择永远带着 `rule="identity"` 去做，不管服务设的是什么。

核心记忆的回答每次从存储现读，状态文件只有地址（见 [../../docs/security.md](../../docs/security.md)），所以“被删掉的记忆还从缓存的副本里给出来”在现有设计下做不出来，这一环没有对应的保护名，`standing-deleted-and-forgotten` 只核对结果。

## 没有覆盖的

- 不测模型：没有语义检索的好坏，所有场景用关键词存储（`sqlite`），查询词就是存的那句话。`linked` 是唯一用向量存储的，在测试里，用假的 embeddings 服务。
- 不测 HTTP 层的细节：场景直接调网关的 `admit`、`remember`、`recall`、`explain`（HTTP 服务先调的就是 `admit`），不经过套接字、令牌和请求体大小的检查，这些有各自的测试。
- 不测能直接改存储文件的人：能写文件的人能改受众，这和能读文件的人本来就能读全部记忆是同一个信任边界（见 [../../docs/security.md](../../docs/security.md)）。
- 不测宿主报的账号是不是真的：网关核实不了。
- 不测部署的其他部分（备份、日志、限速）。
- 核心记忆里：租户自己的存储从不参与，这一条有场景核对结果（`standing-group-store-stays-out`），但没有哪项保护关得掉它（租户的存储不在共享存储的表里，两处都不会碰到它）；命令行 `feiyu-memgate core` 和访问日志里没有内容，各有自己的测试，不在这里。
