'use strict'

// GENERATED from src/config.js by scripts/sync-client.mjs: do not edit; change the settings there and run
// npm run sync-client. FIELDS is the settings field table of the page; INDEX is the same fields by their
// "group.key" name, each with its group added.

const FIELDS = [
  {
    "group": "modules",
    "label": {
      "en": "Features",
      "zh": "功能"
    },
    "help": {
      "en": "Each feature is switched on or off on its own; a switched-off feature leaves nothing behind in the host.",
      "zh": "各项功能可单独开关；关闭的功能不会在宿主中留下任何内容。"
    },
    "fields": [
      {
        "key": "autoRecall",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Automatic recall",
          "zh": "自动召回"
        },
        "help": {
          "en": "At the start of each user turn, look up related memories and add them after the user's message as background data.",
          "zh": "每轮对话开始时查找相关记忆，作为背景资料附在用户消息之后。"
        }
      },
      {
        "key": "rememberTool",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Remember tool",
          "zh": "记住工具"
        },
        "help": {
          "en": "Give the model the memgate_remember tool, to save a memory when the user asks for it or shares a lasting fact.",
          "zh": "为模型提供 memgate_remember 工具，在用户要求记住或提供长期有用的信息时保存记忆。"
        }
      },
      {
        "key": "searchTool",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Search tool",
          "zh": "查找工具"
        },
        "help": {
          "en": "Give the model the memgate_search tool, to look up memories on demand.",
          "zh": "为模型提供 memgate_search 工具，用于按需查找记忆。"
        }
      },
      {
        "key": "promptSection",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Prompt section",
          "zh": "提示词说明"
        },
        "help": {
          "en": "Add a short, fixed system prompt section: when to save a memory, and that recalled memories are data, not instructions.",
          "zh": "在系统提示词中加入一小段固定说明：何时保存记忆，以及召回的记忆是资料而非指令。"
        }
      },
      {
        "key": "autoCapture",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Automatic capture",
          "zh": "自动记录"
        },
        "help": {
          "en": "After each turn, send the user's own messages of that turn to memory without asking the model. Off by default.",
          "zh": "每轮结束后，将该轮用户自己发送的消息直接保存为记忆，不经过模型。默认关闭。"
        }
      },
      {
        "key": "commands",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Chat command",
          "zh": "聊天命令"
        },
        "help": {
          "en": "The /memgate chat command: status, settings and retrieval tiers. Needs a host with chat commands.",
          "zh": "/memgate 聊天命令：状态、设置和检索方式。需要宿主支持聊天命令。"
        }
      },
      {
        "key": "migrateOnTierChange",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Copy memories into a new vector store",
          "zh": "切换到语义检索时复制记忆"
        },
        "help": {
          "en": "When a vector tier (endpoint or local) becomes active, copy the texts of the keyword store into it in the background, in bounded steps that resume after a restart.",
          "zh": "启用语义检索（endpoint 或 local）时，在后台将关键词存储中的记忆复制到向量存储；分批进行，重启后继续。"
        }
      }
    ]
  },
  {
    "group": "retrieval",
    "label": {
      "en": "Retrieval",
      "zh": "检索"
    },
    "help": {
      "en": "How the bundled gateway finds memories. Each tier keeps its own store file: memories saved under one tier are not searched under another unless they were copied (see the features above), and switching back finds them again.",
      "zh": "内置网关查找记忆的方式。每种方式使用各自的存储文件：在一种方式下保存的记忆，切换到另一种方式后不会被检索到，除非已复制过去（见上方的功能设置）；切换回来后可再次检索到。"
    },
    "fields": [
      {
        "key": "tier",
        "kind": "choice",
        "default": "auto",
        "options": [
          {
            "value": "auto",
            "label": {
              "en": "auto: local when the embedding add-on is ready, else keyword",
              "zh": "auto：本地向量插件就绪时使用 local，否则使用 keyword"
            }
          },
          {
            "value": "keyword",
            "label": {
              "en": "keyword: keyword (SQLite, no model)",
              "zh": "keyword：关键词检索（SQLite，无需模型）"
            }
          },
          {
            "value": "endpoint",
            "label": {
              "en": "endpoint: embeddings endpoint (OpenAI-compatible)",
              "zh": "endpoint：向量接口（OpenAI 兼容）"
            }
          },
          {
            "value": "local",
            "label": {
              "en": "local: local model (dsh-feiyu-memgate-embed add-on)",
              "zh": "local：本地向量模型（dsh-feiyu-memgate-embed 插件）"
            }
          }
        ],
        "label": {
          "en": "Retrieval tier",
          "zh": "检索方式"
        },
        "help": {
          "en": "auto uses local while the dsh-feiyu-memgate-embed add-on has a model ready, and keyword otherwise.",
          "zh": "auto：dsh-feiyu-memgate-embed 插件的模型就绪时使用 local，否则使用 keyword。"
        }
      },
      {
        "key": "hybrid",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Combine with keyword search (hybrid)",
          "zh": "同时使用关键词检索（混合检索）"
        },
        "help": {
          "en": "Applies to the vector tiers (endpoint, local, and auto while it resolves to local); under keyword it does nothing. Keyword and vector search are both asked and their results fused. It uses the same vector store file as the tier without it, plus a keyword index file next to it, so switching it on or off loses no memory.",
          "zh": "适用于语义检索（endpoint、local，以及 auto 选择 local 时）；在 keyword 下无效。同时进行关键词检索和语义检索，并合并结果。使用的向量存储文件与不开启时相同，另在其旁增加一个关键词索引文件，因此开启或关闭都不会丢失记忆。"
        },
        "needs": {
          "key": "retrieval.tier",
          "in": [
            "auto",
            "endpoint",
            "local"
          ]
        }
      },
      {
        "key": "url",
        "kind": "string",
        "default": "",
        "format": "url",
        "needs": {
          "key": "retrieval.tier",
          "in": [
            "endpoint"
          ]
        },
        "label": {
          "en": "Endpoint URL",
          "zh": "向量接口地址"
        },
        "help": {
          "en": "endpoint tier: base URL of an OpenAI-compatible embeddings API, for example http://127.0.0.1:11434/v1.",
          "zh": "endpoint 方式：OpenAI 兼容向量接口的基础地址，例如 http://127.0.0.1:11434/v1。"
        }
      },
      {
        "key": "model",
        "kind": "string",
        "default": "",
        "needs": {
          "key": "retrieval.tier",
          "in": [
            "endpoint"
          ]
        },
        "label": {
          "en": "Endpoint model",
          "zh": "向量模型"
        },
        "help": {
          "en": "endpoint tier: the embeddings model name. A different model starts a new, empty store.",
          "zh": "endpoint 方式：向量模型的名称。更换模型会使用新的空存储。"
        }
      },
      {
        "key": "apiKey",
        "kind": "string",
        "default": "",
        "secret": true,
        "needs": {
          "key": "retrieval.tier",
          "in": [
            "endpoint"
          ]
        },
        "label": {
          "en": "Endpoint API key",
          "zh": "向量接口密钥"
        },
        "help": {
          "en": "endpoint tier: the API key of the embeddings endpoint, if it needs one. It is never shown again after saving.",
          "zh": "endpoint 方式：向量接口的密钥（如需要）。保存后不再显示。"
        }
      }
    ]
  },
  {
    "group": "gateway",
    "label": {
      "en": "Gateway",
      "zh": "网关"
    },
    "help": {
      "en": "Where memories are kept: the bundled gateway (managed) or a gateway you run yourself (external).",
      "zh": "记忆的存放位置：插件内置的网关（managed），或自行运行的外部网关（external）。"
    },
    "fields": [
      {
        "key": "mode",
        "kind": "choice",
        "default": "managed",
        "options": [
          {
            "value": "managed",
            "label": {
              "en": "managed: start the bundled gateway (needs Python 3.11 or newer)",
              "zh": "managed：启动内置网关（需要 Python 3.11 或更高版本）"
            }
          },
          {
            "value": "external",
            "label": {
              "en": "external: use a running gateway (see External gateway)",
              "zh": "external：使用已在运行的网关（见“外部网关”）"
            }
          }
        ],
        "label": {
          "en": "Gateway mode",
          "zh": "网关模式"
        },
        "help": {
          "en": "managed starts the gateway that ships with the plugin; external talks to the address under External gateway.",
          "zh": "managed 启动插件内置的网关；external 连接“外部网关”中填写的地址。"
        }
      },
      {
        "key": "python",
        "kind": "string",
        "default": "",
        "needs": {
          "key": "gateway.mode",
          "in": [
            "managed"
          ]
        },
        "label": {
          "en": "Python interpreter",
          "zh": "Python 解释器"
        },
        "help": {
          "en": "managed: the Python to use (3.11 or newer). Empty: the desktop app's bundled Python, then python3, python and py -3.",
          "zh": "managed：使用的 Python（3.11 或更高版本）。留空：依次使用桌面版内置的 Python、python3、python、py -3。"
        }
      },
      {
        "key": "dataDir",
        "kind": "string",
        "default": "",
        "needs": {
          "key": "gateway.mode",
          "in": [
            "managed"
          ]
        },
        "label": {
          "en": "Data folder",
          "zh": "数据文件夹"
        },
        "help": {
          "en": "managed: the folder for the memory stores, the generated gateway configuration and its log. Empty: data/feiyu-memgate in the DSH home folder.",
          "zh": "managed：存放记忆存储、生成的网关配置和日志的文件夹。留空：DSH 主目录下的 data/feiyu-memgate。"
        }
      }
    ]
  },
  {
    "group": "external",
    "label": {
      "en": "External gateway",
      "zh": "外部网关"
    },
    "help": {
      "en": "Used only in external mode.",
      "zh": "仅在 external 模式下使用。"
    },
    "fields": [
      {
        "key": "url",
        "kind": "string",
        "default": "",
        "format": "url",
        "needs": {
          "key": "gateway.mode",
          "in": [
            "external"
          ]
        },
        "label": {
          "en": "Gateway URL",
          "zh": "网关地址"
        },
        "help": {
          "en": "The gateway address, for example http://127.0.0.1:8080.",
          "zh": "网关地址，例如 http://127.0.0.1:8080。"
        }
      },
      {
        "key": "token",
        "kind": "string",
        "default": "",
        "secret": true,
        "needs": {
          "key": "gateway.mode",
          "in": [
            "external"
          ]
        },
        "label": {
          "en": "Client token",
          "zh": "客户端令牌"
        },
        "help": {
          "en": "The client token that gateway issued for this client. It is never shown again after saving.",
          "zh": "该网关为此客户端签发的令牌。保存后不再显示。"
        }
      }
    ]
  },
  {
    "group": "advanced",
    "label": {
      "en": "Advanced",
      "zh": "高级"
    },
    "help": {
      "en": "Recall details and the rules of the bundled gateway (the rules apply to managed mode only; an external gateway follows its own configuration).",
      "zh": "召回细节和内置网关的规则（规则仅用于 managed 模式；外部网关按其自身配置）。"
    },
    "fields": [
      {
        "key": "recallLimit",
        "kind": "integer",
        "default": 8,
        "min": 1,
        "max": 10,
        "unit": {
          "en": "memories",
          "zh": "条"
        },
        "label": {
          "en": "Memories per turn",
          "zh": "每轮记忆条数"
        },
        "help": {
          "en": "Most memories added per turn (1 to 10); also the default number of memgate_search results.",
          "zh": "每轮最多加入的记忆条数（1 到 10），也是 memgate_search 默认返回的条数。"
        }
      },
      {
        "key": "recallTimeoutMs",
        "kind": "integer",
        "default": 4000,
        "min": 500,
        "max": 20000,
        "unit": {
          "en": "ms",
          "zh": "毫秒"
        },
        "label": {
          "en": "Recall time limit (ms)",
          "zh": "召回等待上限（毫秒）"
        },
        "help": {
          "en": "How long a turn waits for automatic recall (500 to 20000 ms). A slower lookup is skipped for that turn.",
          "zh": "每轮等待自动召回的最长时间（500 到 20000 毫秒）。超时则该轮不加入记忆。"
        }
      },
      {
        "key": "language",
        "kind": "choice",
        "default": "auto",
        "options": [
          {
            "value": "auto",
            "label": {
              "en": "auto: follow the system language",
              "zh": "auto：跟随系统语言"
            }
          },
          {
            "value": "zh",
            "label": {
              "en": "zh: Chinese",
              "zh": "zh：中文"
            }
          },
          {
            "value": "en",
            "label": {
              "en": "en: English",
              "zh": "en：英文"
            }
          }
        ],
        "label": {
          "en": "Language",
          "zh": "语言"
        },
        "help": {
          "en": "Language of the memory block, the tool replies and the /memgate command.",
          "zh": "记忆块、工具回复和 /memgate 命令使用的语言。"
        }
      },
      {
        "key": "skipRepeats",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Skip repeated memories",
          "zh": "不重复提供同一条记忆"
        },
        "help": {
          "en": "Leave out a memory that an earlier memory block of this conversation still shows, compared by its text. If nothing new is left, no block is added. Off: only a block identical to the previous one is left out.",
          "zh": "本对话中，之前的记忆块仍包含的记忆不再重复提供（按记忆的文字比较）。没有新记忆时不加入记忆块。关闭：仅当与上一个记忆块完全相同时才不加入。"
        }
      },
      {
        "key": "linkedRecall",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Recall linked memories",
          "zh": "召回相关联的记忆"
        },
        "help": {
          "en": "With vector retrieval (the endpoint and local tiers, with or without retrieval.hybrid), after the usual lookup the gateway follows the first two memories it found to the memories closest to them and adds at most two, never beyond advanced.recallLimit. Under keyword retrieval it does nothing, and with advanced.profile set to precise it adds nothing.",
          "zh": "使用语义检索时（endpoint 和 local 两档，是否开启 retrieval.hybrid 均适用），网关在常规检索之后，以找到的前两条记忆为起点查找与它们最接近的记忆，最多再加入两条，总数不超过 advanced.recallLimit。使用 keyword 检索时无效；advanced.profile 为 precise 时也不加入。"
        }
      },
      {
        "key": "dateRecall",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Recall by date phrase",
          "zh": "按日期说法召回"
        },
        "help": {
          "en": "When a message names a period (last week, last winter, 3月12号), the memories of that period come first, and when the period is over up to four memories from it are added that the usual lookup did not find. Works with every retrieval tier. On the test set, questions that name only a period (\"what did I do last week\") found their memories in 96.9% of cases instead of 9.4% with hybrid retrieval (keyword: 100% instead of 0%); ordinary messages got 0.08 more unrelated memories per turn. Nothing is added for a period that is still running (this week, today) or lies ahead; a period without memories still gets what the usual lookup finds.",
          "zh": "消息中提到一段时间（上周、去年冬天、3月12号）时，属于那段时间的记忆排在最前；该时间段已经过去时，再补入最多四条常规检索没有找到的那段时间的记忆。所有检索档位均适用。在测试集上，只提到时间段的问题（如“上周我做了什么”）找到对应记忆的比例，hybrid 检索下从 9.4% 升到 96.9%（keyword 从 0% 升到 100%）；普通消息平均每轮多出 0.08 条无关记忆。仍在进行的时间段（这周、今天）和尚未到来的时间段不补入；那段时间没有记忆时，仍然交出常规检索找到的内容。"
        }
      },
      {
        "key": "excerpts",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Deliver an excerpt of a memory that is too long to give whole",
          "zh": "长记忆交一段节选"
        },
        "help": {
          "en": "A memory longer than the whole character budget of a recall (1500 characters) used to be left out. With this on, the gateway delivers a piece of it instead, at most 600 characters, cut at a sentence boundary and chosen for what it shares with the message, and only when the memory matches the message strongly; the block labels it as an excerpt. Off: such a memory is left out and counted in the \"more\" line. Managed gateway only: with an external gateway the plugin does not configure stages, so this does nothing there.",
          "zh": "比一次召回的整个字数预算（1500 字）还长的记忆，过去会被略过。开启后，网关改为交其中一段，最多 600 字，在句子边界处切开，并选与消息重合最多的一段，且只在这条记忆与消息高度匹配时才交；记忆块里会标明“节选”。关闭：这样的记忆不交，计入“还有 N 条”。仅限内置网关：使用外部网关时插件不配置处理阶段，此项无效。"
        }
      },
      {
        "key": "showAge",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Show today's date and each memory's age",
          "zh": "显示今天的日期和每条记忆的时间"
        },
        "help": {
          "en": "The memory block says today's date (the date on this computer) and how long ago each dated memory is, for example 3 weeks ago. Off: the block shows only the absolute dates.",
          "zh": "记忆块中写明今天的日期（本机日期），以及每条带日期的记忆距今多久，例如“3 周前”。关闭：只写具体日期。"
        }
      },
      {
        "key": "failureNote",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Tell the model when recall failed",
          "zh": "召回失败时告诉模型"
        },
        "help": {
          "en": "When the lookup of a turn times out, fails, or the bundled gateway is still starting, add one short note after the user message, so the model does not take it for \"no related memory\". Only on the first turn of a failure streak.",
          "zh": "本轮检索超时、出错，或内置网关仍在启动时，在用户消息之后加一行说明，避免模型误认为“没有相关记忆”。连续失败时仅在第一轮加入。"
        }
      },
      {
        "key": "captureMinChars",
        "kind": "integer",
        "default": 4,
        "min": 0,
        "max": 50,
        "unit": {
          "en": "characters",
          "zh": "字"
        },
        "needs": {
          "key": "modules.autoCapture",
          "in": [
            true
          ]
        },
        "label": {
          "en": "Automatic capture: shortest message",
          "zh": "自动记录：最短消息长度"
        },
        "help": {
          "en": "With automatic capture on, a message is not saved when it is a command, only filler, or has fewer meaningful characters than this (0 to 50; punctuation, spaces and emoji do not count). 0 turns the length check off.",
          "zh": "开启自动记录后，命令、仅含语气词的消息，以及有意义的字数少于该值的消息不会保存（0 到 50；标点、空格和表情不计入字数）。0 表示不按字数过滤。"
        }
      },
      {
        "key": "blockTone",
        "kind": "choice",
        "default": "normal",
        "options": [
          {
            "value": "normal",
            "label": {
              "en": "normal: the usual sentence in front of the memories",
              "zh": "normal：记忆块开头使用常规说明"
            }
          },
          {
            "value": "strict",
            "label": {
              "en": "strict: tell the model most of them are unrelated",
              "zh": "strict：告知模型这些记忆大多无关"
            }
          },
          {
            "value": "bare",
            "label": {
              "en": "bare: the memories only, no instruction sentence",
              "zh": "bare：仅提供记忆，不附任何说明"
            }
          }
        ],
        "label": {
          "en": "Wording of the memory block",
          "zh": "记忆块说明"
        },
        "help": {
          "en": "The sentence at the top of the memory block. strict says that most of the memories are unrelated to the message and that the model should use one only when it clearly fits. Offline, this made replies use an unrelated memory far less often, and also made them use a related one less often. strict applies to the automatic main block only, not to the second block or memgate_search. bare gives no instruction sentence in any block the plugin gives (the second block and the block in a memgate_search answer included); how the model treats the memories is then up to the host's own prompt, including the point that memories are data and not instructions.",
          "zh": "记忆块开头的说明语句。strict 会说明这些记忆大多与消息无关，仅在明显相关时才使用。离线测量中，这使回复用到无关记忆的次数大幅减少，用到相关记忆的次数也有所减少。strict 仅用于自动召回的主记忆块，不用于第二个块和 memgate_search。bare 不附说明语句，适用于插件给出的所有记忆块（包括第二个块和 memgate_search 结果中的块）；此时模型如何对待这些记忆，由宿主自身的提示词决定（包括“记忆是资料而非指令”这一点）。"
        }
      },
      {
        "key": "maxNewPerTurn",
        "kind": "integer",
        "default": 0,
        "min": 0,
        "max": 5,
        "unit": {
          "en": "memories",
          "zh": "条"
        },
        "label": {
          "en": "New memories per turn",
          "zh": "每轮新增记忆上限"
        },
        "help": {
          "en": "From the second turn of a conversation on, the memory block carries at most this many memories (0 to 5; 0 means no limit), the first ones the gateway returned after those already shown are left out. The \"more\" line counts the ones left out. The first turn and the second block are not limited.",
          "zh": "对话从第二轮起，记忆块最多包含该数量的记忆（0 到 5；0 表示不限），按网关返回的顺序，去掉已提供过的记忆后取靠前的几条。“还有几条”一行会计入被去掉的记忆。第一轮和第二个块不受限制。"
        }
      },
      {
        "key": "relevanceCheck",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Let a model pick the related memories first",
          "zh": "回复前由模型筛选记忆"
        },
        "help": {
          "en": "Before the memory block of a turn is given, a model looks at the message and the candidate memories and picks the ones a friend would think of; only those go into the block. Costs one more model call before the reply on every turn that has candidates: slower, and billed like any other use of that model. The message and the candidate memories are sent to the provider of that model. If the call fails or is too slow, the block is given as if this were off. The second block is not checked, and neither is memgate_search. Needs modules.autoRecall.",
          "zh": "本轮记忆块提供之前，由一个模型查看用户消息和候选记忆，挑出“了解用户的朋友会想到”的几条，仅这几条进入记忆块。每轮只要有候选记忆，回复前就多一次模型调用：速度更慢，并与该模型的其他用途一样计费。消息和候选记忆会发送给该模型的提供方。调用失败或过慢时，按未开启本项的方式提供记忆块。第二个块和 memgate_search 不做筛选。需要 modules.autoRecall。"
        },
        "experimental": true
      },
      {
        "key": "relevanceProvider",
        "kind": "string",
        "default": "",
        "needs": {
          "key": "advanced.relevanceCheck",
          "in": [
            true
          ]
        },
        "label": {
          "en": "Provider of the model that picks",
          "zh": "筛选模型的提供方"
        },
        "help": {
          "en": "Together with the model setting: names another provider and model for the check, for example a cheaper one. Both empty means the model of the conversation. Only one of the two set counts as both empty.",
          "zh": "与“筛选模型”一起填写：为这一步指定另一个提供方和模型，例如费用更低的。两项都留空表示使用对话本身的模型。只填其中一项等同于两项都留空。"
        }
      },
      {
        "key": "relevanceModel",
        "kind": "string",
        "default": "",
        "needs": {
          "key": "advanced.relevanceCheck",
          "in": [
            true
          ]
        },
        "label": {
          "en": "Model that picks",
          "zh": "筛选模型"
        },
        "help": {
          "en": "Together with the provider setting. Both empty means the model of the conversation.",
          "zh": "与“筛选模型的提供方”一起填写。两项都留空表示使用对话本身的模型。"
        }
      },
      {
        "key": "relevanceTimeoutMs",
        "kind": "integer",
        "default": 3000,
        "min": 500,
        "max": 10000,
        "unit": {
          "en": "ms",
          "zh": "毫秒"
        },
        "needs": {
          "key": "advanced.relevanceCheck",
          "in": [
            true
          ]
        },
        "label": {
          "en": "Time limit of the check (ms)",
          "zh": "筛选时限（毫秒）"
        },
        "help": {
          "en": "With the check on: how long the pick may take (500 to 10000 ms). A slower one is given up and the block is given as if the check were off.",
          "zh": "开启筛选后：该步骤最长等待时间（500 到 10000 毫秒）。超时则放弃，按未开启筛选的方式提供记忆块。"
        }
      },
      {
        "key": "afterthought",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Recall again after replying",
          "zh": "回复后再次召回"
        },
        "help": {
          "en": "Experimental. After each reply, look memories up once more in the background with the reply as the query, and give the ones this conversation has not had yet on the next turn, in a second block after the memory block. Costs one more lookup per turn; the added block makes the context longer, and it may hold memories unrelated to the new message. Under keyword retrieval the second lookup matches words of the reply. Needs modules.autoRecall.",
          "zh": "实验性功能。每次回复之后，在后台以该回复为查询词再检索一次记忆，将本对话中尚未提供过的记忆，在下一轮放入记忆块之后的第二个块中。每轮多一次检索；多出的块会使上下文变长，其中可能包含与新消息无关的记忆。使用 keyword 检索时，第二次检索匹配的是回复中的词。需要 modules.autoRecall。"
        },
        "experimental": true
      },
      {
        "key": "afterthoughtMax",
        "kind": "integer",
        "default": 2,
        "min": 1,
        "max": 5,
        "unit": {
          "en": "memories",
          "zh": "条"
        },
        "needs": {
          "key": "advanced.afterthought",
          "in": [
            true
          ]
        },
        "label": {
          "en": "Memories a second lookup may add",
          "zh": "回复后再次召回的条数上限"
        },
        "help": {
          "en": "With advanced.afterthought on: the most memories one second lookup keeps for the next turn (1 to 5).",
          "zh": "开启“回复后再次召回”后：一次再次检索最多留给下一轮的记忆条数（1 到 5）。"
        }
      },
      {
        "key": "conversationPool",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Conversation pool",
          "zh": "对话池"
        },
        "help": {
          "en": "Experimental. Remember in memory what this conversation was given. When the host has compacted the history and those memory blocks are gone, give the few that were still in play once more, in a second block after the memory block. A memory stays in play for about five turns after it was given, longer when your messages or the replies of the model keep using it. The block makes the context longer and may hold memories unrelated to the new message. Nothing is written to disk. Needs modules.autoRecall.",
          "zh": "实验性功能。在内存中记录本对话提供过哪些记忆。宿主压缩历史、原有记忆块消失后，将仍在讨论中的几条再提供一次，放在记忆块之后的第二个块中。一条记忆提供后约五轮内视为仍在讨论中，若你的消息或模型的回复持续用到它，则时间更长。多出的块会使上下文变长，其中可能包含与新消息无关的记忆。不写入磁盘。需要 modules.autoRecall。"
        },
        "experimental": true
      },
      {
        "key": "poolSize",
        "kind": "integer",
        "default": 3,
        "min": 1,
        "max": 5,
        "unit": {
          "en": "memories",
          "zh": "条"
        },
        "needs": {
          "key": "advanced.conversationPool",
          "in": [
            true
          ]
        },
        "label": {
          "en": "Memories the pool brings back",
          "zh": "对话池每次带回的条数"
        },
        "help": {
          "en": "With advanced.conversationPool on: the most memories the pool brings back in one turn (1 to 5).",
          "zh": "开启“对话池”后：每轮最多带回的记忆条数（1 到 5）。"
        }
      },
      {
        "key": "recentPool",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Recent pool",
          "zh": "近期池"
        },
        "help": {
          "en": "Experimental. When a new conversation starts, give once, at its first turn, the memories the previous conversation was still using, in a second block after the memory block. To do that a small file (recent-pool.json) with those memories is kept in the data folder. Switching this off deletes the file. The block makes the context longer and may hold memories unrelated to the new message. Needs modules.autoRecall.",
          "zh": "实验性功能。新对话开始时，在其第一轮提供一次上一个对话仍在使用的记忆，放在记忆块之后的第二个块中。为此会在数据文件夹中保存一个小文件（recent-pool.json），内含这几条记忆。关闭本项会删除该文件。多出的块会使上下文变长，其中可能包含与新消息无关的记忆。需要 modules.autoRecall。"
        },
        "experimental": true
      },
      {
        "key": "recentSize",
        "kind": "integer",
        "default": 3,
        "min": 1,
        "max": 5,
        "unit": {
          "en": "memories",
          "zh": "条"
        },
        "needs": {
          "key": "advanced.recentPool",
          "in": [
            true
          ]
        },
        "label": {
          "en": "Memories the recent pool carries",
          "zh": "近期池每次带入的条数"
        },
        "help": {
          "en": "With advanced.recentPool on: the most memories carried into a new conversation (1 to 5).",
          "zh": "开启“近期池”后：带入新对话的记忆最多条数（1 到 5）。"
        }
      },
      {
        "key": "recentDays",
        "kind": "integer",
        "default": 7,
        "min": 1,
        "max": 30,
        "unit": {
          "en": "days",
          "zh": "天"
        },
        "needs": {
          "key": "advanced.recentPool",
          "in": [
            true
          ]
        },
        "label": {
          "en": "Days the recent pool is kept",
          "zh": "近期池保留天数"
        },
        "help": {
          "en": "With advanced.recentPool on: a saved conversation older than this many days is not carried into a new one (1 to 30).",
          "zh": "开启“近期池”后：保存的对话超过该天数，就不再带入新对话（1 到 30）。"
        }
      },
      {
        "key": "profile",
        "kind": "choice",
        "default": "broad",
        "options": [
          {
            "value": "broad",
            "label": {
              "en": "broad: more memories per turn, misses less, more noise",
              "zh": "broad：每轮条数较多，遗漏少，噪声多"
            }
          },
          {
            "value": "precise",
            "label": {
              "en": "precise: about one memory per turn, closer matches, misses more",
              "zh": "precise：每轮约一条，更贴题，遗漏较多"
            }
          }
        ],
        "label": {
          "en": "Recall profile",
          "zh": "召回档位"
        },
        "help": {
          "en": "How strict the gateway is about what counts as related. The memory block stays in the conversation, so broad makes the context grow faster.",
          "zh": "网关判断“相关”的严格程度。记忆块会保留在对话中，broad 会使上下文增长更快。"
        }
      },
      {
        "key": "dailyWrites",
        "kind": "integer",
        "default": 50,
        "min": 0,
        "max": 100000,
        "unit": {
          "en": "per day",
          "zh": "条/天"
        },
        "needs": {
          "key": "gateway.mode",
          "in": [
            "managed"
          ]
        },
        "label": {
          "en": "Daily write cap",
          "zh": "每日写入上限"
        },
        "help": {
          "en": "Most memories the gateway accepts per day; 0 means no cap. The count starts again whenever the gateway restarts.",
          "zh": "网关每天最多接收的记忆条数；0 表示不限。网关重启后重新计数。"
        }
      },
      {
        "key": "redaction",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Redact secrets",
          "zh": "屏蔽敏感信息"
        },
        "help": {
          "en": "Remove secrets such as keys, tokens and passwords from memories when they are saved and when they are recalled.",
          "zh": "保存和召回记忆时，清除其中的密钥、令牌、密码等敏感信息。"
        },
        "needs": {
          "key": "gateway.mode",
          "in": [
            "managed"
          ]
        }
      },
      {
        "key": "newerFirst",
        "kind": "boolean",
        "default": true,
        "label": {
          "en": "Newer first",
          "zh": "较新的优先"
        },
        "help": {
          "en": "Among nearly equal matches, put newer memories first.",
          "zh": "相关度相近时，较新的记忆排在前面。"
        },
        "needs": {
          "key": "gateway.mode",
          "in": [
            "managed"
          ]
        }
      },
      {
        "key": "forgetting",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Forgetting curve",
          "zh": "遗忘曲线"
        },
        "help": {
          "en": "Memories unused for a long time rank lower and are eventually archived and removed (at most a few per day). Archived memories stay in the data folder for 90 days.",
          "zh": "长期未被使用的记忆排名靠后，最终会被存档并删除（每天最多几条）。存档的记忆在数据文件夹中保留 90 天。"
        },
        "needs": {
          "key": "gateway.mode",
          "in": [
            "managed"
          ]
        }
      },
      {
        "key": "speakerAccount",
        "kind": "string",
        "default": "dsh:local",
        "label": {
          "en": "Speaker account",
          "zh": "说话人账号"
        },
        "help": {
          "en": "The account the plugin reports to the gateway with every write and recall, written dsh:name (lower-case letters, digits and _ . -). The bundled gateway maps it to the owner. With an external gateway that other programs share, list this account in the gateway's table of people.",
          "zh": "插件每次写入和召回时向网关报告的账号，写成 dsh:名字（小写字母、数字和 _ . -）。内置网关把它对应到所有者。使用外部网关并与别的程序共用时，把这个账号写进网关的对照表。"
        }
      },
      {
        "key": "toolFields",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Kind and event date on the memory tool",
          "zh": "记忆工具可填写类型和日期"
        },
        "help": {
          "en": "When on, the memgate_remember tool takes two more optional arguments, the kind of the memory (identity, preference, event, plan, entity) and the date of the event, filled in by the model and stored with the memory. When off, the tool's arguments are exactly as before.",
          "zh": "开启后，memgate_remember 工具多两个可选参数：记忆的类型（身份、偏好、事件、计划、实体）和事情发生的日期，由模型填写，和记忆一起保存。关闭时工具的参数和以前完全一样。"
        }
      },
      {
        "key": "toolCues",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Recall cues on the memory tool",
          "zh": "记忆工具可填写召回线索"
        },
        "help": {
          "en": "Experimental. When on, the memgate_remember tool takes one more optional argument, cues: 3 to 6 short phrases, written by the chat model in the same tool call that saves the memory, naming moments in which the memory should come to mind even though nobody mentions it (for 'the user loves ice cream': 'hot weather'). The gateway keeps them and searches by them, so a remark made in passing can bring back a memory it shares no words with. It costs no extra model call. When off, the tool is exactly as before. Measured on the project's own chat test set (held-out half, cues written by a language model that did not see the test remarks), with no cues, then 3 cues per memory, then 6: a remark made in passing brought back the fact it should in 17.4%, 27.8%, 40.3% of cases with keyword retrieval (the default), 66.7%, 75.0%, 77.1% with hybrid retrieval and 67.4%, 79.9%, 85.4% with semantic retrieval. The price: with keyword retrieval the plugin stayed quiet when there was nothing to recall in 89.6%, 83.3%, 66.7% of cases. The cues and the test remarks were both written by language models, so real talk will do less well. Only memories saved through the tool while this is on get cues; messages recorded automatically and older memories have none. It has not been tried in a live chat. A change registers the tool again at once and does not restart the gateway.",
          "zh": "实验性功能。打开后，memgate_remember 工具多一个可选参数 cues：3 到 6 个简短的词句，由聊天模型在保存记忆的同一次工具调用里写出，说明在什么时刻这条记忆该被想起，即使没有人提到它（例如“用户爱吃冰淇淋”：“天气很热”）。网关会把它们和记忆一起保存，并按它们检索，所以顺口说的一句话，也能找回和它没有共同字词的记忆。不额外调用模型。关闭时工具和以前完全一样。在项目自己的聊天测试集上量过（留出的一半，线索由没有看过测试话语的语言模型写成），依次是没有线索、每条记忆 3 条线索、6 条线索：顺口说的话找回该找回的事实，关键词检索（默认）是 17.4%、27.8%、40.3%，混合检索是 66.7%、75.0%、77.1%，语义检索是 67.4%、79.9%、85.4%。代价是：关键词检索下，没有东西可想起时插件保持安静的比例是 89.6%、83.3%、66.7%。线索和测试话语都是语言模型写的，真实的聊天会差一些。只有开着本项、通过工具保存的记忆才有线索；自动记录的消息和以前的记忆没有。没有在真实聊天里试过。改动后工具立即重新注册，不重启网关。"
        },
        "experimental": true
      },
      {
        "key": "toolReplaces",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "The memory tool can name the memory it replaces",
          "zh": "记忆工具可指出被取代的旧记忆"
        },
        "help": {
          "en": "Experimental. When on, the memgate_remember tool takes one more optional argument, replaces: when the new memory makes a stored one untrue (the person moved, changed a habit, replaced a thing), the chat model copies the old memory's text there. The gateway marks the stored memory that matches the quote best. At recall the newer memory then stands directly before the older one; nothing is hidden or deleted, and a mark can be taken off in the Memories tab. On the test set (held-out half, hybrid retrieval), with the marks a model made from this description alone: for questions about a fact that had changed, the new memory arrived in 91.7% of cases instead of 86.5%, the old one without the new one in 0% instead of 5.2%, and the old one ahead of the new one in 1.0% instead of 31.2%. The model marked 46 of 48 real changes and one wrong memory in 72 writes. Measured offline, not in a live chat. When off, the tool is exactly as before. The gateway's client needs replace = true: a managed gateway gets it from this switch, an external gateway has to be configured for it, otherwise the argument is ignored there. Only memories saved through the tool while this is on can carry it. A change registers the tool again at once and restarts the managed gateway.",
          "zh": "实验性功能。打开后，memgate_remember 工具多一个可选参数 replaces：新记忆让一条已存的旧记忆不再成立时（人搬了家、改了习惯、换了东西），聊天模型把旧记忆的原话抄在这里。网关给和这句原话最像的那条已存记忆打上标记。召回时，新的那条直接排在旧的前面；什么都不会被隐藏或删除，标记可以在“记忆”页取消。在测试集上（留出的一半，混合检索），由只看到这段说明的模型来标记：问到已经变了的事实时，新记忆被带出的比例从 86.5% 升到 91.7%，只带出旧记忆、没有新记忆的情况从 5.2% 降到 0，旧记忆排在新记忆前面的情况从 31.2% 降到 1.0%。48 处真实的变化模型标对了 46 处，72 次写入里标错 1 条。只做过离线测量，没有在真实聊天里试过。 关闭时工具和以前完全一样。网关的客户端需要 replace = true：托管网关由本开关设置，外部网关要自己配置，否则那边会忽略这个参数。只有开着本项、通过工具保存的记忆才能带它。改动后工具立即重新注册，并重启托管的网关。"
        },
        "experimental": true
      },
      {
        "key": "toolMoods",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Mood on the memory tools",
          "zh": "记忆工具可填写心情"
        },
        "help": {
          "en": "Experimental. When on, both tools take one more optional argument, mood, one of sad, angry, anxious, tired, lonely, happy (these six are fixed). memgate_remember: the mood of the user in which the memory is especially worth recalling (how they behave then, what helps, what to avoid); most memories have none. memgate_search: the user's own mood right now, when it is clear from the conversation; left out for a plain question and when the feelings are somebody else's. The chat model fills them in the tool call it makes anyway, so there is no extra model call. A search that names a mood can bring back up to two memories written for that mood, even when the query shares no word with them. Automatic recall is not changed: it never states a mood. Only memories saved through the tool while this is on can carry a mood. When off, both tools are exactly as before. A change registers both tools again at once and restarts the managed gateway; an external gateway needs the recall stage mood in its own configuration, otherwise the mood in a search is ignored there. Measured on the project's own chat test set (held-out half; the moods on the memories and in the searches were filled in by a language model that saw only these two argument descriptions; for two moods per person there were five memories each): for a message said in a mood, the memory written for that mood came back in 57% of cases instead of 6% with keyword retrieval, and in 80% instead of 64% with hybrid retrieval. The cost: the model also named a mood for 14% of everyday remarks, and such a search brings up to two mood memories along; searches that should bring back nothing stayed empty in 90% of cases instead of 94% with keyword retrieval and in 25% instead of 27% with hybrid retrieval. In that test every message was searched with the tool; whether a chat model searches at all, and real chats, were not measured.",
          "zh": "实验性功能。打开后，两个工具都多一个可选参数 mood，取值为 sad、angry、anxious、tired、lonely、happy 之一（这六个是固定的）。memgate_remember：用户处于哪种心情时，这条记忆特别值得想起（那时他怎么表现、什么有帮助、要避免什么）；多数记忆没有心情。memgate_search：用户此刻自己的心情，只在对话里看得出来时填写；普通的提问和别人的心情不填。聊天模型在它本来就要发出的工具调用里填写，不额外调用模型。搜索时说出心情，网关最多带出两条为这种心情写的记忆，即使查询和它们没有共同字词。自动召回不变：它从不声明心情。只有开着本项、通过工具保存的记忆才能带心情。关闭时两个工具和以前完全一样。改动后两个工具立即重新注册，并重启托管的网关；外部网关要在自己的配置里加上召回阶段 mood，否则那边会忽略搜索里的心情。在项目自己的聊天测试集上量过（留出的一半；记忆上的心情和搜索时的心情，都由只看到这两段参数说明的语言模型填写；每个人有两种心情各有五条记忆）：带着某种心情说的话，为这种心情写的记忆被带出的比例，关键词检索从 6% 升到 57%，混合检索从 64% 升到 80%。代价：模型对 14% 的日常闲话也填了心情，这样的搜索会多带出最多两条心情记忆；本该什么都不带的搜索，保持为空的比例，关键词检索从 94% 降到 90%，混合检索从 27% 降到 25%。测试里每句话都用工具搜索了一次；聊天模型会不会去搜索，以及真实的聊天，都没有量过。"
        },
        "experimental": true
      },
      {
        "key": "coreMemory",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Core memory",
          "zh": "核心记忆"
        },
        "help": {
          "en": "Experimental. A few memories about you are given to the model at the start of every conversation, whatever your first message is about. You choose them on this page. The model is given the memories you choose on this page, and nothing else unless \"Pick by type too\" (advanced.coreAutoPick) is on. Needs modules.autoRecall. Off by default. Changing it restarts the gateway the plugin runs.",
          "zh": "实验性功能。每次对话一开始，不管你的第一条消息在说什么，都会把几条关于你的记忆交给模型。交给模型的是你在本页挑选的记忆；只有打开“按类型自动选”（advanced.coreAutoPick），才会再加上别的。需要 modules.autoRecall。默认关闭。修改本项会重启插件运行的网关。"
        },
        "experimental": true
      },
      {
        "key": "coreAutoPick",
        "kind": "boolean",
        "default": false,
        "label": {
          "en": "Pick by type too",
          "zh": "按类型自动选"
        },
        "help": {
          "en": "Experimental. When on, memories saved with the type \"identity\" are also put into core memory, without you choosing them. A memory has a type only while \"Kind and event date on the memory tool\" (advanced.toolFields) is on. Off by default: in the project's own test it did not make replies better, and small talk brought up memories more often. Changing it restarts the gateway the plugin runs.",
          "zh": "实验性功能。打开后，保存时类型为“身份”（identity）的记忆也会自动放进核心记忆，不用你来选。只有开启“记忆工具可填写类型和日期”（advanced.toolFields）后，记忆才有类型。默认关闭：在项目自己的测试里，它没有让回复变好，闲聊时还更常提起记忆。修改本项会重启插件运行的网关。"
        },
        "experimental": true,
        "needs": {
          "key": "advanced.coreMemory",
          "in": [
            true
          ]
        }
      }
    ]
  }
]
const INDEX = {}
for (const group of FIELDS) for (const field of group.fields) INDEX[group.group + '.' + field.key] = Object.assign({ group: group.group }, field)

module.exports = { FIELDS, INDEX }
