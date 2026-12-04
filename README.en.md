<p align="center">
  <img src="docs/assets/banner.en.png" alt="feiyu-memgate: a memory gateway" width="100%">
</p>

<p align="center">
  <a href="README.md">中文</a> · <b>English</b>
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB">
  <img alt="Runtime dependencies: standard library only" src="https://img.shields.io/badge/runtime%20deps-stdlib%20only-2E7D32">
  <img alt="License MIT" src="https://img.shields.io/badge/license-MIT-555555">
  <img alt="Version 0.5.1" src="https://img.shields.io/badge/status-0.5.1-B26A00">
</p>

# feiyu-memgate

A **memory access layer** for chatbots and agents. The chat program calls two endpoints: recall and remember. The gateway enforces, from configuration, who can read and write which memory, which retrieved candidates may be handed to the model, which checks run before a write, and whether the caller can tell when a backend fails.

It does not compete on retrieval algorithms. Storage and retrieval belong to the backend (four are built in: SQLite keyword, vector, hybrid and OpenViking; you can plug in your own). The gateway handles both ends of retrieval.

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#using-it-in-a-chat-program">Use it in a chat program</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="docs/benchmarks.en.md">Benchmark</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

## What it solves

This project was extracted from the memory module of a long-running private companion bot ("Xiao Feiyu"). Every row below is a problem that bot hit in production.

| Problem seen in production | Mechanism in the gateway |
|---|---|
| The chat program holds the store keys directly, so the group-chat code path can read private-chat memory | Store keys exist only in the gateway process. Each client token is bound to an access policy: which stores it can read, which it can write, its tenant scope, and whether the setting is public |
| The backend is down, the bot keeps answering, and it just looks like it "doesn't remember" | "Found nothing" and "the query failed" are returned separately: `failed` and `busy` counters, 503 when every store fails, and `/healthz?deep=1` reports the state of each store |
| The reply says "got it", but nothing was written | Write receipts have four outcomes: saved, definite failure, limit reached, unsure. For backends with asynchronous extraction, the gateway tracks whether the item eventually became a memory |
| Recall stuffs a dozen unrelated items into the prompt | Recall pipeline: absolute score threshold, relative score threshold, near-duplicate removal, character budget. A memory that fits is delivered whole; one that does not fit the room left is dropped whole and the caller is told how many remain; one longer than the whole budget is delivered as a marked excerpt (can be switched off) |
| Text inside a memory is executed by the model as an instruction | Recall results are wrapped in a labelled data block, and same-name labels inside the memory text are escaped |
| Keys and phone numbers get written into memory and later read back out | Redaction runs once before the write and once before the response. Clients in public settings get an extra layer of personal-information masking |
| Group members flood writes and fill the store | Per-minute request limits and per-day write limits, counted per client and per tenant, plus a cross-tenant total limit |
| A fact has a newer and an older memory, and the older one comes first | `newer_first` stage: among candidates that pass the score thresholds, the one with the newer date comes first |
| A new fact says outright that it replaces an old one, and the old one still comes first | Optional `replaces` (off by default): the chat model that writes the memory copies the replaced memory word for word, the gateway marks it as replaced, and at recall the new one comes first and the old one stays behind it. On the held-out half of the chat test set, the old memory coming before the new one falls from 31.2% to 1.0% (`hybrid`) |
| A sentence like "what was I busy with last week" has nothing to search for, so last week's memories are not recalled | Optional `date_range` stage: it recognises date phrases such as "last week", "last winter" or "last month" and puts the memories of that period first. On the held-out half of the chat test set, for sentences that name only a period, 96.9% of the memories that should come to mind are delivered (9.4% without the stage, `hybrid`) |
| One group-chat token can read every group | Optional tenant-bound token: one derived token per tenant, and the gateway trusts only the tenant inside the token |
| The same person is two accounts on two chat platforms, each with its own memories, and every host decides for itself who the owner is | Optional identity table: a host reports only `platform:id` and the gateway looks the person up in one table; a client may report accounts of its own platforms only; an account that is not in the table is stored only as a keyed stand-in code |
| Something noted in a private chat is recalled in a group | Stores and every memory carry an audience (owner, group, public): a memory whose audience is narrower than the client's is never handed to it, and the gateway refuses to start when the configuration does not add up |
| Memory only grows | Optional forgetting curve: down-weight, archive and delete by use, with recovery (experimental, off by default) |

## Quick start

Python 3.11 or later is required. The minimal setup needs no vector model and no docker.

```bash
git clone https://github.com/N0rmal-114/feiyu-memgate.git
cd feiyu-memgate
pip install -e .
```

Prepare a token for the client (at least 32 characters) and put it in an environment variable:

```bash
export GATEWAY_TOKEN_OWNER="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
```

```powershell
$env:GATEWAY_TOKEN_OWNER = python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Check the configuration and start:

```bash
feiyu-memgate check --config examples/quickstart/gateway.toml
```

```bash
feiyu-memgate serve --config examples/quickstart/gateway.toml
```

In another terminal, write one memory and query it:

```python
import os
from feiyu_memgate.client import MemoryClient

client = MemoryClient("http://127.0.0.1:8080", token=os.environ["GATEWAY_TOKEN_OWNER"])
# Example memory text, in Chinese: "I am allergic to peanuts and like going to the zoo on weekends"
print(client.remember_status("我对花生过敏，周末喜欢去动物园"))   # saved
# Example query, in Chinese: "where do I like to go on weekends"
print(client.recall_detail("周末喜欢去哪"))
```

The interface is plain HTTP with JSON, so curl works too. A Windows terminal may not send Chinese text as UTF-8, and the gateway then replies 400. In that case use the Python client above.

## Using it in a chat program

```python
from feiyu_memgate.client import MemoryClient, BlockFormatter, build_query

client = MemoryClient("http://127.0.0.1:8080", token="<gateway token>")
formatter = BlockFormatter(labels={"private": "你们私聊里的"})   # label text, Chinese: "from your private chat"

def before_llm(current_message, previous_message):
    query = build_query(current_message, previous_message)   # filler replies and bare emoji are not worth a query; returns None
    if query is None:
        return ""
    detail = client.recall_detail(query)                      # does not raise; returns None if the query failed
    if not detail:
        return ""
    return formatter.format(detail["results"], more=detail["more"])

# Example memory text, in Chinese: "The owner is allergic to peanuts"
status = client.remember_status("主人对花生过敏")   # "saved" / "failed" / "limited" / "unsure"
```

We suggest appending the data block that `before_llm` returns to the end of the current message when sending it to the model. Do not store it in the conversation history and do not put it in the system prompt. That keeps the system prompt identical on every turn, so the earlier history can hit the model provider's prefix cache.

If a reply did use certain memories, report them with `client.report_used(...)`. The forgetting curve uses this to lengthen their half-lives.

If you do not want to run a separate gateway process, switch to the in-process client. The rest of the code stays the same ([examples/embedded](examples/embedded/), described in [docs/embedded.md](docs/embedded.md) (Chinese)):

```python
from feiyu_memgate.client import LocalClient

client = LocalClient.from_config("gateway.toml", client="owner")   # no service, no token
```

An AstrBot integration example is in [integrations/astrbot](integrations/astrbot/).

A host that speaks MCP (a desktop chat app, a coding assistant) can use `feiyu-memgate mcp`: it offers two tools, search memory and remember, over standard input and output, with the gateway in the same process (`--config`) or a running gateway reached by address (`--url`). Usage and what is not yet verified are in [docs/mcp.md](docs/mcp.md) (Chinese).

### DeepSeek Harness (DSH) plugins

Two DSH plugin packages live under `plugins/` in this repository. Each is published to npm:

| Package | What it does |
|---|---|
| [dsh-feiyu-memgate](plugins/dsh-feiyu-memgate/README.md) | Adds long-term memory to DSH conversations: it ships this gateway and starts it by itself, recalls at the start of every turn, gives the model a remember tool and a search tool, and has a settings page. The memory block states today's date and the age of each memory, and a memory already shown in the conversation is not given again. Each feature can be switched off on its own. The default is keyword retrieval, which needs no model and downloads nothing; with a vector tier it can also combine keyword and vector search (hybrid, off by default). |
| [dsh-feiyu-memgate-embed](plugins/dsh-feiyu-memgate-embed/README.md) | Optional add-on: runs an embedding model on this machine, on the CPU only, so that reworded questions find their memories too. A model is downloaded only after you press "Download and enable" on the settings page. |

To install, add `dsh-feiyu-memgate` on DSH's plugin page, or run `dsh plugin --profile <name> add dsh-feiyu-memgate`. Requirements, settings and what was tested are in each package's README.

## Configuration examples

To switch to the vector backend, change only the store section ([examples/hybrid](examples/hybrid/gateway.toml) is a hybrid keyword plus vector configuration, and [examples/openviking](examples/openviking/gateway.toml) connects to OpenViking):

```toml
[stores.private]
type = "embedding"
path = "data/vector.db"
url = "http://127.0.0.1:11434/v1"     # any OpenAI-compatible embeddings endpoint
model = "bge-m3"                      # for a smaller model, change only this line and the store file; the score threshold preset is chosen automatically by model name
```

Multi-tenant: each group gets its own store, and a group-chat token cannot read the private-chat store ([examples/multi-tenant](examples/multi-tenant/gateway.toml)):

```toml
[tenants.group]
type = "directory"
path = "data/groups"
create = false                        # only registered groups have memory

[clients.group]
token_env = "GATEWAY_TOKEN_GROUP"
tenants = "group"                     # every request must carry tenant_id
recall = ["@tenant"]                  # "@tenant" is the current group's own store
write = "@tenant"
public = true                         # public setting: stricter redaction
daily_writes = 20                     # per group, per day
daily_writes_total = 500              # all groups combined, per day
# tenant_binding = "token"            # optional: one derived token per group, minted with feiyu-memgate tenants token
```

Write your own recall stage ([full code](examples/custom-stage/recency_stage.py)):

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

Put the class file next to the configuration file. No installation is needed. The contract and usage of each of the six slots are in [docs/pieces.md](docs/pieces.md) (Chinese).

## Command line

| Command | Purpose |
|---|---|
| `feiyu-memgate --version` | Show the version |
| `feiyu-memgate serve --config <file>` | Start the gateway |
| `feiyu-memgate check --config <file>` | Check the configuration and print how each component was assembled (tokens are not shown) |
| `feiyu-memgate pieces` | List all registered components |
| `feiyu-memgate eval` | Evaluate recall with your own example memories, to help choose score thresholds |
| `feiyu-memgate mcp` | Serve memory over MCP on standard input and output: a search tool and a remember tool |
| `feiyu-memgate forget status / sweep / archive / restore / pin / unpin / explain` | Forgetting curve: status, sweep, archive, restore, pin, and explain a single item (memory text is not shown) |
| `feiyu-memgate memories list / show / export / cues / delete` | The owner looks through, searches and exports what is stored on their own terminal, changes recall cues, or deletes (`show`, `export` and `list --show-text` print memory text) |
| `feiyu-memgate backup` | Encrypted backup and export |
| `feiyu-memgate tenants` | Manage tenant key files. `tenants token` mints a token bound to a single tenant |

## Architecture

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture.en.dark.png">
    <img src="docs/assets/architecture.en.light.png" alt="Architecture diagram: the chat runtime calls the gateway through the client SDK; inside the gateway are authentication and policy, the recall pipeline, the write pipeline, the usage ledger and the forgetting sweeper; outside the gateway are the memory stores and the archive" width="100%">
  </picture>
</p>

- **Trust boundary**. The dashed box is the gateway process, and only it holds the store keys. The chat program gets a gateway token. A leaked token can do no more than that client's policy allows.
- **Recall path**. After authentication, rate limiting and permission checks, every store the client can read is queried in parallel. Candidates pass through the recall stages in order (by default `min_score` → `relative_score` → `newer_first` → `linked` → `superseded` → `record_audience` → `fill_text` → `drop_oversize` → `redact` → `dedupe` → `budget`) and come back with score, date and source.
- **Write path**. Length and format are validated, then the write guards run (by default `redact` and `daily_cap`), and the item lands in a shared store or in the current tenant's own store.
- **Forgetting path** (optional). The ledger records only the address, time and use count, never the text. The sweeper archives memories whose retention has run out, then deletes them.
- **Interface surface**. Eleven routes only: `GET /healthz`, `POST /v1/recall`, `POST /v1/remember`, `POST /v1/used`, the read-only `POST /v1/explain` (what became of each candidate of a recall; off by default, and only for an owner-level client whose configuration turns it on), the two core-memory routes `POST /v1/standing` and `POST /v1/standing/core` (refused unless the configuration has a `[standing]` table and the client is given the right), and the four routes with which the owner looks through and manages what is stored, `POST /v1/memories/list`, `/v1/memories/get`, `/v1/memories/cues` and `/v1/memories/replaced` (refused unless the client is given `manage`; only for the owner in person, 50 memories a page at most, and they can only replace recall cues and set or clear the mark that one memory was replaced by another). There is no network endpoint for deleting or exporting. Those operations are available only through the command line on the local machine (`feiyu-memgate memories`); the management view of core memory, for the owner in person, shows the few memories chosen as core and the ones the owner took out.

<details>
<summary>Sequence diagram of one recall</summary>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/recall-sequence.en.dark.png">
    <img src="docs/assets/recall-sequence.en.light.png" alt="Sequence diagram: the order of calls in one recall, from the client to the gateway, the stores and the recall stages" width="100%">
  </picture>
</p>
</details>

### Extension points

Each stage of the system is a slot with a fixed contract. A registry resolves it by name or by `module:Class`. A built-in implementation can be replaced in configuration with your own class, with no change to framework code.

| Slot | Contract | Built-in implementations |
|---|---|---|
| `backend` | Where memory is stored and how it is retrieved | `sqlite` (keyword, needs no service), `embedding` (vector), `hybrid` (multi-route fusion), `openviking`, `inmemory` |
| `recall_stage` | How candidates are filtered, ranked and limited | `min_score`, `relative_score`, `newer_first`, `linked`, `superseded`, `record_audience`, `source_weight`, `freshness`, `fill_text`, `drop_marker`, `drop_oversize`, `redact`, `dedupe`, `budget` |
| `write_guard` | Checks before a write reaches the store | `redact`, `daily_cap` |
| `redactor` | How text is cleaned | `secrets`, `public`, `none` |
| `tenants` | Where each tenant's own store comes from | `directory`, `keyfile` |
| `forgetting_curve` | How retention changes with time and use | `ebbinghaus` |

The gateway, the client and all built-in implementations use only the Python standard library. Only encrypted backup needs `cryptography`. (The vector store has an option that is off by default, `fast_scan`: with it on and numpy installed, the scan uses numpy to run faster, with the same results.)

## Benchmark

Compared with 12 other memory projects on the same held-out test set (13 projects, 24 configurations, each system with its own retrieval code and default settings), the result is:

| | feiyu-memgate (5 configurations; precise profile in brackets) | The other 12 projects (19 configurations) |
|---|---|---|
| Items delivered to the model by default (average per question) | 0.6 – 2.5 (0.4 – 1.2) | 0.3 – 93.5 |
| Share of delivered items that are correct | 57% – 89% (80% – 93%) | 0% – 47% |
| Share of questions with no answer in memory where nothing is delivered | 32.5% – 70.0% (40.0% – 75.0%) | mostly 0%, highest 82.5% |
| Retrieval ranking Hit@5 (no score threshold) | 81.7% – 98.3% | 13.3% – 98.3% |
| Share of questions where the default delivery contains the correct memory | 47% – 97% (39% – 88%) | 0% – 100% |
| When both the newer and the older memory are delivered, the newer one comes first | 80% – 100% (75% – 100%) | 10% – 100% |

The default threshold profile is the broad one (`broad`, since 2026-11-16). The first number in rows two to five is its value, the number in brackets is the precise profile (`[recall] profile = "precise"`, the previous default). The broad profile almost never misses an answer. The cost is that what it delivers is noisier, it speaks up more often when there is no answer, and the context per question is longer. The precise profile delivers about 1 item per question and most of it is correct. The cost is missed answers. The fourth row shows that retrieval itself is not better than the others: the vector configuration matches memsearch, mem0 and OpenViking, which also use bge-m3, and this row does not change with the profile. The number in the last row also depends on the profile: with the broad profile more items are delivered, so the older memory more often comes along.

The systems compared, the method, every number and the limits of these numbers, the results on the public datasets (PerLTQA, LoCoMo) and the characteristics and trade-offs of each project are in [docs/benchmarks.en.md](docs/benchmarks.en.md). The project designed and ran these tests itself and no third party has checked them; how to reproduce them is in [bench/](bench/README.md).

## Design self-check

Properties beyond retrieval, measured one by one on this project with probe scripts. This section rates only this project. ✓ holds, ◐ partly holds.

| Property | Result | What was measured |
|---|:-:|---|
| Redaction before write | ✓ | After writing fake keys, passwords and tokens, nothing remains in the store |
| Redaction before return | ✓ | Keys written into the store directly, bypassing the gateway, do not appear in recall results |
| Memory delivered as data, cannot cross the boundary | ✓ | For a memory containing a closing tag and a fake instruction, the tags inside the data block are escaped and the boundary is exactly one pair |
| Credential-level isolation | ◐ | Clients are isolated from each other by token. Tenant binding is optional, and in the default mode the tenant id is reported by the caller |
| Failure distinguishable from empty result | ✓ | When every store errors, the reply is 503. On partial failure the reply is 200 with a `failed` count |
| Writes are capped | ✓ | With a daily cap of 5, 32 concurrent writes succeed exactly 5 times |
| Output is bounded, whole or marked excerpt | ✓ | Item limit 10. Within the character budget a memory that fits is delivered whole; one longer than the whole budget is delivered as one excerpt marked with an `excerpt` key (can be switched off, then it is left out whole). A memory over 64 KiB is dropped whole |
| Forgetting is recoverable | ✓ | A forgotten memory is archived first and can be restored unchanged during the retention period |
| Writes do not need an LLM | ✓ | With the network disconnected, all writes and recalls on the SQLite path succeed |
| Minimal network surface, authentication required | ✓ | Only 11 routes. The other 241 combinations of method and path all return 404 or 405 |

How each check was done, the numbers, and the places where a check did not pass are in [bench/results/design/self-check.en.md](bench/results/design/self-check.en.md). The probes were written and run by this project, and they show only that these checks hold on this version.

**What other projects have and this one does not:**

- Reinforcing a memory only when a reply actually used it, fully automatic (SeekMemory). Here the chat program has to report through `/v1/used`.
- Graded disclosure by relevance: full text, paraphrase, hint, or silence (SeekMemory). Here access control is all or nothing per store.
- Working out by itself which old fact a new fact supersedes, and marking it invalid (Graphiti, SeekMemory). By default this project only puts the newer date first, and the older one is still delivered; the optional `replaces` (off by default) needs the model that writes a memory to say which one it replaces before the gateway puts the old one after the new one, and the gateway does not judge whether two memories contradict.
- Using an LLM to extract, merge and rewrite memories from conversation (mem0, Graphiti, OpenViking and others). Here only the original text is stored, and extraction is the backend's job.
- Deduplication and merging at write time (lingshu, meow-memory, mem0). Here deduplication happens only at recall time.
- Narrowing read scope per turn (dsh-mnemon), a per-item expiry date (mem0), and memory as directly editable Markdown that can go into git (memsearch).

## Deployment tiers

Deployment has three independent choices, and the calling code does not change with them. The full description and advice on choosing are in [docs/deployment.md](docs/deployment.md) (Chinese).

**Process layout.** The gateway can run as a separate process (`feiyu-memgate serve` plus `MemoryClient`), or directly inside the chat process (`LocalClient`: no service, no port, no token). The two clients have the same methods and return values. The cost of running in-process is that the trust boundary is gone: the chat process holds the store keys itself, so the access policy guards only against mistakes in your own code, not against a compromised process.

**Retrieval tier.** Six tiers, from no model to a 1.16 GB model. The vector backend has built-in score conversion and default score thresholds for these five models.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charts/tiers.en.dark.png">
    <img src="docs/assets/charts/tiers.en.light.png" alt="Tier comparison chart: Hit@5, delivered hit, precision and quiet rate for the six retrieval tiers, with the resident memory and model file size of the vector model service" width="100%">
  </picture>
</p>

| Tier | Model file | Resident memory | Hit@1 | Hit@5 | Delivered hit | Precision | Delivered F1 | Quiet rate | p50 latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sqlite` (no model) | none | negligible | 61.7% | 81.7% | 46.7% | 89.3% | 61.3% | 70.0% | 2 ms |
| bge-small-zh-v1.5 | 48 MB | 175 MiB | 75.8% | 92.5% | 86.7% | 69.0% | 76.8% | 20.0% | 6 ms |
| bge-base-zh-v1.5 | 110 MB | 238 MiB | 82.5% | 93.3% | 88.3% | 70.2% | 78.2% | 37.5% | 19 ms |
| embeddinggemma | 622 MB | 761 MiB | 81.7% | 99.2% | 97.5% | 63.8% | 77.1% | 37.5% | 13 ms |
| qwen3-embedding 0.6B | 639 MB | 1.20 GiB | 84.2% | 95.8% | 94.2% | 70.7% | 80.8% | 32.5% | 75 ms |
| bge-m3 | 1.16 GB | 1.36 GiB | 81.7% | 98.3% | 96.7% | 56.9% | 71.6% | 32.5% | 24 ms |

The quality columns come from the held-out test set, with each model using its own preset and the default profile (broad); the numbers with the precise profile pinned are in the threshold profile table below. Model file size and resident memory were measured during the development-set run (CPU, with the container loading only that one model).

- **The smallest vector model is already much better than keywords.** At 175 MiB of memory, delivered F1 goes from 61.3% to 76.8% (precise profile: 55.1% to 78.0%), and the delivered hit on paraphrase questions from 3.6% to 80.0%, so they are no longer a blind spot.
- **The cost of a small model is in ranking.** The two small Chinese models have a Hit@5 5 – 6 percentage points below bge-m3 (92.5% and 93.3% against 98.3%), and they support Chinese only.
- **embeddinggemma matches bge-m3 with a little over half the memory.** Its Hit@5 and quiet rate are both at least as high as bge-m3, and the same holds on the development set.
- **The order between neighboring tiers is not stable, and it changes with the threshold profile.** qwen3-embedding was the worst on the development set. On the test set, with the precise profile it has the highest delivered hit (85.0%) and delivered F1 (83.4%) but the lowest quiet rate (37.5%) and the highest latency (75 ms); with the broad profile the highest delivered hit is embeddinggemma's (97.5%) and qwen3-embedding has 94.2%. bge-base-zh matched bge-m3 on the development set and ranks a little below it on the test set; its delivered F1 is above bge-m3's with the broad profile (78.2% against 71.6%) and below it with the precise profile (78.7% against 82.1%). Only the three points above are reliable.
- **The score threshold has to follow the model.** Using bge-m3's precise-profile score thresholds unchanged on bge-base-zh gives a delivered hit of only 27.5% on the development set. For a model outside the built-in presets, the backend prints a one-line warning at startup.

**Threshold profile.** The default is the broad profile (`broad`): it delivers more and almost never misses an answer. `[recall] profile = "precise"` is the precise profile (the previous default): few and accurate. The measured comparison on the test set, default profile first for each configuration:

| Configuration | Profile | Delivered hit | Precision | Items delivered per question | Quiet rate |
|---|---|---:|---:|---:|---:|
| `sqlite` | broad (default) | 46.7% | 89.3% | 0.55 | 70.0% |
|  | precise | 39.2% | 93.0% | 0.41 | 75.0% |
| `embedding` (bge-m3) | broad (default) | 96.7% | 56.9% | 2.46 | 32.5% |
|  | precise | 81.7% | 82.5% | 0.98 | 65.0% |
| `hybrid` | broad (default) | 92.5% | 62.6% | 2.01 | 35.0% |
|  | precise | 65.0% | 90.4% | 0.66 | 75.0% |
| `full` | broad (default) | 93.3% | 60.1% | 2.08 | 35.0% |
|  | precise | 65.0% | 90.2% | 0.67 | 75.0% |
| `openviking` | broad (default) | 90.8% | 75.9% | 1.50 | 40.0% |
|  | precise | 87.5% | 80.2% | 1.17 | 40.0% |
| `embedding` (bge-small-zh) | broad (default) | 86.7% | 69.0% | 1.79 | 20.0% |
|  | precise | 76.7% | 79.4% | 0.94 | 47.5% |
| `embedding` (bge-base-zh) | broad (default) | 88.3% | 70.2% | 1.51 | 37.5% |
|  | precise | 72.5% | 86.2% | 0.77 | 65.0% |
| `embedding` (embeddinggemma) | broad (default) | 97.5% | 63.8% | 2.04 | 37.5% |
|  | precise | 76.7% | 85.8% | 0.81 | 72.5% |
| `embedding` (qwen3-embedding) | broad (default) | 94.2% | 70.7% | 1.76 | 32.5% |
|  | precise | 85.0% | 81.9% | 0.97 | 37.5% |

For the eight vector and hybrid configurations (everything except `sqlite`), the broad profile has a delivered hit 3.3 – 28.3 points higher than the precise one, precision 4.3 – 30.2 points lower, a quiet rate 0.0 – 40.0 points lower, and delivers 0.33 – 1.48 more items per question. The broad profile of `embedding` (bge-m3) almost never misses an answer (96.7%). The cost is one and a half more items per question and half the quiet rate. More than half of what it delivers is still correct (56.9% – 75.9% for the vector and hybrid configurations), while systems that deliver the top 5 to 20 items by default are at 5% – 20%. `openviking` differs least, because its precise thresholds are already wide. For the keyword backend the change is small (delivered hit 39.2% → 46.7%), because its misses come from retrieval itself.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charts/profiles.en.dark.png">
    <img src="docs/assets/charts/profiles.en.light.png" alt="Scatter plot: the position of the precise and broad profiles on items delivered per question and on the share of delivered items that are correct, and the position of the other projects" width="100%">
  </picture>
</p>

## Forgetting curve (experimental, off by default)

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/memory-lifecycle.en.dark.png">
    <img src="docs/assets/memory-lifecycle.en.light.png" alt="State diagram: the lifecycle of one memory from written and active through down-weighted and expired to archived and purged, and the transitions for use, pin and restore" width="100%">
  </picture>
</p>

- **Retention**. `R = 0.5 ^ (days / half-life)`, where half-life = base × 1.6 ^ min(use count, 8) and the base defaults to 90 days. The more a memory is used, the more slowly it is forgotten.
- **Two clocks**. The retention used for ranking is counted from the memory's own date or its last use. The retention used for deletion is counted from when the ledger started managing the memory, or its last use. So turning on forgetting on a store that has existed for a long time deletes nothing that day.
- **Ranking**. The `freshness` stage multiplies the score by a factor between 0.7 and 1. It affects only order and does not take part in the score threshold check.
- **Sweep**. Expired memories are written to the archive and then deleted. Each sweep handles at most `max(5, 2%)` items per store. The archive is kept for 90 days, and during that time `feiyu-memgate forget restore` writes an item back unchanged.
- **Pin**. Memories pinned by address wildcard, by client or by hand are not down-weighted and not forgotten.

Simulation results (hybrid backend, 540 days, all 240 memories ingested on the same day; the score-threshold profile is pinned to precise and the simulation was not repeated with the broad profile; the questions fall into three groups: asked often, asked occasionally, never asked):

| Setting | Items in store | Asked often Hit@5 | Asked occasionally Hit@5 | Never asked Hit@5 | Items delivered per question | Noise |
|---|---:|---:|---:|---:|---:|---:|
| No forgetting (baseline) | 240 | 70.0% | 62.5% | 62.5% | 0.77 | 15.2% |
| Default | 57 | 70.0% | 62.5% | 0.0% | 0.49 | 10.2% |
| Default + pin identity memories | 85 | 70.0% | 62.5% | 15.0% | 0.55 | 10.6% |
| Aggressive (half-life 30 days) | 55 | 70.0% | 60.0% | 0.0% | 0.47 | 8.8% |

The store shrinks to about a quarter, and the hit rate for questions that were ever asked is essentially unchanged. Facts nobody ever asks about are almost all forgotten, which is both the design goal and the cost. Noise does not improve consistently: it fell on the hybrid backend, but on the keyword backend the default group rose from 7.8% to 10.5%.

<details>
<summary>Curves from the simulation</summary>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charts/forgetting.en.dark.png">
    <img src="docs/assets/charts/forgetting.en.light.png" alt="Line chart: items in store and Hit@5 for frequently asked questions over the 540-day simulation, for two backends" width="100%">
  </picture>
</p>
</details>

This feature has been verified only in simulation. Traffic was generated from a fixed distribution, there are no real usage records, and the default parameters were not tuned on real data. The mechanism, configuration and full results are in [docs/forgetting.md](docs/forgetting.md) (Chinese) and [bench/results/forgetting/summary.md](bench/results/forgetting/summary.md) (Chinese).

## Documentation

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) (Chinese) | What one recall and one write go through |
| [docs/deployment.md](docs/deployment.md) (Chinese) | Deployment options: process layout, retrieval tier and threshold profile, with the data for each and advice on choosing |
| [docs/embedded.md](docs/embedded.md) (Chinese) | Running in-process: usage, limits, and how it differs from a separate service |
| [docs/mcp.md](docs/mcp.md) (Chinese) | MCP: giving a host that speaks MCP the memory |
| [docs/dates.md](docs/dates.md) (Chinese) | Recall by date phrase: the `date_range` recall stage and the phrases it understands ("last week", "去年夏天") |
| [docs/configuration.md](docs/configuration.md) (Chinese) | Every configuration option |
| [docs/api.md](docs/api.md) (Chinese) | API reference: the HTTP interface, the Python client, the extension interfaces, the command line, and the interfaces of the DSH plugin |
| [docs/backends.md](docs/backends.md) (Chinese) | How each backend works, and where the default score thresholds came from |
| [docs/benchmarks.en.md](docs/benchmarks.en.md) | The full benchmark: systems compared, method, every number and its limits, results on the public datasets, characteristics and trade-offs of each project |
| [docs/pieces.md](docs/pieces.md) (Chinese) | Slot contracts, and how to choose, replace and implement them |
| [docs/extending.md](docs/extending.md) (Chinese) | Building on the project: connecting your own chat program, using another language, writing a backend or a recall stage, publishing it as a package |
| [docs/development.md](docs/development.md) (Chinese) | Working on this repository: requirements, layout, tests, the generated and bundled parts, releases |
| [docs/forgetting.md](docs/forgetting.md) (Chinese) | Mechanism, configuration and operation of the forgetting curve |
| [docs/security.md](docs/security.md) (Chinese) | What it defends against, how, and what it cannot defend against |
| [docs/roadmap.md](docs/roadmap.md) (Chinese) | What is not done yet |
| [docs/design/](docs/design/) (Chinese) | Design notes: the original documents from the project this was extracted from, the audit done before the rework, and later designs written in this repository |
| [CHANGELOG.md](CHANGELOG.md) (Chinese) | Changes of the gateway; the plugin's are in [plugins/dsh-feiyu-memgate/CHANGELOG.md](plugins/dsh-feiyu-memgate/CHANGELOG.md) |
| [bench/](bench/README.md) (Chinese) | Benchmark data, rules, adapters and reproduction steps |
| [bench/results/design/](bench/results/design/features.en.md) | Feature comparison of the projects, and this project's design self-check |
| [plugins/](plugins/dsh-feiyu-memgate/README.md) | The DeepSeek Harness plugin and its embedding add-on |
| [research/](research/) (Chinese) | Survey reports on similar memory projects: how they work, how mature they are, what can be borrowed |

## Status and limits

Version 0.5.1. Running the tests needs no installation:

```bash
python -m unittest discover -s tests -t .
```

The gateway currently has 4216 tests and the two plugins another 1075; they run automatically on Linux and Windows for every push and pull request. The gateway's approach comes from the version that actually ran in the project it was extracted from, but note the following:

- This version, after the rework into a framework, has not yet run in production for a long time.
- The forgetting curve has been verified only in simulation and is off by default.
- The logic of the AstrBot integration example is tested against stand-ins for AstrBot's interface. It has not been run in a real AstrBot.
- The DSH plugins were tested on Windows in an installed DeepSeek Harness 0.2.2-rc.1 with an isolated configuration: loading, the bundled gateway, the settings page and a local embedding model. They were not tested on macOS or Linux, in the desktop application's own window, or in a conversation with a real model. Their tests run with `node --test` in each package's folder and are not part of the number above.
- By default, a multi-tenant client still has the caller report its tenant id, and one token can read any registered tenant. To give a token to a program that is not fully trusted, use tenant-bound tokens (`tenant_binding = "token"`). A bound token has no expiry date. Revoke it by raising the generation or removing the tenant.
- When running in-process (`LocalClient`) there is no trust boundary, see "Deployment tiers" above.
- Redaction is regex-based. It cannot recognize an isolated key with no keyword hint, and instruction-like text inside memories is not rewritten.
- Limit counters are in memory and reset on restart. The forgetting archive is stored unencrypted. `/healthz?deep=1` needs no token.
- The default broad profile delivers more items and noisier ones, speaks up more often when there is no answer, and makes the context grow faster when the memory block stays in the conversation history. For few and accurate items write `[recall] profile = "precise"`; the cost is that paraphrase questions are missed often, see the data above.
- `newer_first` reorders by date only. It does not recognize whether two memories really contradict each other.
- The score threshold presets of the lighter models were each chosen on a single Chinese development set only. Multilingual behavior, concurrency, and scale beyond a few tens of thousands of items have not been tested.

## Contributing

Issues and pull requests are welcome, in Chinese or English. How to set up, run the tests and the few rules of the project are in [CONTRIBUTING.md](CONTRIBUTING.md) (Chinese); the code of conduct is [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md#code-of-conduct). Please do not describe a security problem in a public issue: see [docs/security.md](docs/security.md#报告安全问题) (Chinese).

## License

[MIT](LICENSE) © N0rmal
