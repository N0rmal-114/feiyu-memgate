"""The `feiyu-memgate` command line: run the gateway, inspect a configuration, list the
pieces, back memories up, evaluate recall, manage tenant keys and mint tenant-bound tokens.

Secrets never travel through arguments or output: tokens, keys and minting secrets are read
from environment variables named on the command line or in the configuration, and nothing
here prints them. The one exception is deliberate: `tenants token` prints the token it mints
(never the secret it mints from), because handing that token out is the point.

Standard library only.
"""
import argparse
import fnmatch
import inspect
import json
import math
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from . import config, registry
from .core.stages import Linked
from .errors import ConfigError
from .client.http import MAX_SPEAKER_CHARS
from .gateway import policies
from .gateway.validate import MAX_CONTEXT_KEY_CHARS, MAX_CONTEXT_KEYS, MAX_CONTEXT_VALUE_CHARS
from .model import MANAGE_DEFAULT_LIMIT, MARK_FIELD, TENANT_STORE, clean_cues, clean_manage_query, valid_manage_id
from .forgetting.engine import DAY, REQUIRED as FORGETTING_REQUIRED, date_to_epoch, supports

# The clock of the forgetting commands. Tests replace it; it is not a user option.
CLOCK = time.time


def _wall():
    return CLOCK()


KIND_TITLES = {
    "backend": "存储（backend）", "recall_stage": "召回阶段（recall_stage）", "write_guard": "写入关卡（write_guard）",
    "redactor": "脱敏（redactor）", "tenants": "租户（tenants）",
    "forgetting_curve": "遗忘曲线（forgetting_curve）", "identity": "身份（identity）",
}


# ---------------------------------------------------------------- serve / check

def _load_gateway(path):
    cfg = config.load(path)
    return cfg, config.build_gateway(cfg)


def cmd_serve(args):
    from .gateway import server
    cfg, gateway = _load_gateway(args.config)
    host, port, extra = config.server_options(cfg)
    server.serve(gateway, args.host or host, args.port if args.port is not None else port, **extra)
    return 0


def _piece_name(kind, obj):
    """The registered name of a piece, or its class name when it came from a dotted path."""
    for name, factory in registry.available(kind).items():
        if type(obj) is factory:
            return name
    return type(obj).__name__


_AUDIENCE_LABELS = {"owner": "主人", "group": "一个群", "public": "公开"}


def describe(gateway):
    """The wiring of a gateway as lines of text. Holds no secret: only whether a token exists."""
    lines = ["存储："]
    for name, store in gateway.stores.items():
        lines.append("  %s: %s，%s；受众 %s" % (name, _piece_name("backend", store),
                                             "可写" if getattr(store, "writable", False) else "只读",
                                             _AUDIENCE_LABELS[gateway.audience_of(name)]))
    if not gateway.stores:
        lines.append("  （没有）")
    lines.append("租户来源：")
    for name, provider in gateway.tenants.items():
        lines.append("  %s: %s；受众 %s" % (name, _piece_name("tenants", provider),
                                         _AUDIENCE_LABELS[gateway.audience_of(name)]))
    if not gateway.tenants:
        lines.append("  （没有）")
    identity = gateway.identity
    if identity is not None:
        lines.append("身份：")
        key = "有" if identity.has_key else "没有"
        lines.append("  %s；说话人散列密钥 %s" % (_piece_name("identity", identity), key))
        for person, count in identity.people().items():
            lines.append("  %s%s: %d 个账号" % (person, "（主人）" if person == identity.owner else "", count))
    lines.append("客户端：")
    warnings = []
    for name, policy in gateway.clients.items():
        recall = "不可召回" if policy.recall is None else (", ".join(policy.recall) or "（空）")
        if policy.token_bound:
            token = "有可用的铸造密钥" if gateway.has_token(name) else "没有可用的铸造密钥"
        else:
            token = "有可用令牌" if gateway.has_token(name) else "没有可用令牌"
        line = "  %s: 召回 %s；写入 %s；租户 %s；公开 %s；受众 %s；每日写入上限 %s；令牌 %s" % (
            name, recall, policy.write or "无", policy.tenants or "无", "是" if policy.public else "否",
            _AUDIENCE_LABELS[policy.reach], policy.daily_writes if policy.daily_writes is not None else "无", token)
        if policy.reach != "owner" and policy.write in gateway.stores and gateway.audience_of(policy.write) == "owner":
            warnings.append("  提醒：%s 的内容会被别人看到，写入的却是只给主人的存储 %s："
                            "别人说的话会进到主人的私聊记忆里；确认这是你要的，否则换一个存储" % (name, policy.write))
        if policy.token_bound:
            line += "；租户绑定 token（每个令牌只能用于铸造时绑定的租户，第 %d 代）" % policy.tenant_token_generation
            if gateway.weak_minting_secret(name):  # yes or no only: never the secret or its length
                warnings.append("  提醒：%s 的铸造密钥看起来不是随机生成的（太短或用到的字符太少）："
                                "拿到一个令牌的人能离线猜它；"
                                "请用 python -c \"import secrets; print(secrets.token_urlsafe(32))\" 重新生成" % name)
            if policy.daily_writes_total is not None and policy.daily_writes is None:
                warnings.append("  提醒：%s 设了 daily_writes_total 却没设 daily_writes：一个租户就能用完所有租户合计的"
                                "写入次数；租户之间互不信任时，给每个租户也设上 daily_writes" % name)
        elif policy.tenants is not None:
            line += "；租户绑定 request（租户号由请求自报）"
            warnings.append("  提醒：%s 的租户号由调用方自报：令牌只交给一个可信的进程用没问题；"
                            "令牌要交给别的程序时，改用 tenant_binding = \"token\"" % name)
        if policy.explain:
            line += "；可以查看召回的解释"
        if policy.manage:
            line += "；可以管理记忆"
        if policy.fields:
            line += "；召回结果带的字段 %s" % ", ".join(policy.fields)
        if policy.platforms:
            line += "；可报的平台 %s" % ", ".join(policy.platforms)
        if policy.only_for:
            line += "；只替 %s 说话" % ", ".join(policy.only_for)
        if identity is not None and policy.can_write and not policy.platforms:
            warnings.append("  提醒：%s 可以写入，却没有设 platforms：它报的每个说话人都会被拒绝（403）" % name)
        unchecked = [entry for entry in policy.recall or () if entry != TENANT_STORE
                     and getattr(gateway.stores.get(entry), "checks_audience", False) is not True]
        if policy.reach != "owner" and unchecked:
            warnings.append("  提醒：%s 的内容会被别人看到，召回的存储 %s 没有逐条记录的受众（不记录字段，"
                            "或只读且没打过标记）：只有存储这一层的受众规则保护它" % (name, "、".join(unchecked)))
        lines.append(line)
    lines.extend(warnings)
    lines.append("召回阶段（按顺序）：" + (
        " -> ".join(_piece_name("recall_stage", s) for s in gateway.stages) or "（没有）"))
    profiles = ["%s %s" % (_piece_name("recall_stage", s), s.profile) for s in gateway.stages
                if isinstance(getattr(s, "profile", None), str)]
    lines.append("分数线档位：" + ("、".join(profiles) or "（没有 min_score 或 relative_score）"))
    for stage in gateway.stages:
        if isinstance(stage, Linked):
            if stage.follows == "precise" and not stage.max_added_given:
                lines.append("关联召回：precise 档下不加（要加就在 linked 上写 max_added）")
            else:
                lines.append("关联召回：最多加 %d 条" % stage.max_added)
            break
    lines.append("写入关卡（按顺序）：" + (
        " -> ".join(_piece_name("write_guard", g) for g in gateway.guards) or "（没有）"))
    return lines


def stage_reminders(gateway):
    """One reminder line per recall stage that stands before a stage it must come after
    (core.stages.misplaced; the stage's `after` names those stages)."""
    from .core.stages import misplaced
    rules: dict[str, tuple[str, ...]] = {}
    for stage in gateway.stages:
        rule = getattr(stage, "after", None)
        if isinstance(rule, tuple):
            rules.setdefault(getattr(stage, "name", None) or type(stage).__name__, rule)
    return ["  提醒：%s 要放在 %s 后面" % (name, " 和 ".join(rules.get(name, ())) or "规定的步骤")
            for name in misplaced(gateway.stages)]


def cmd_check(args):
    try:
        cfg, gateway = _load_gateway(args.config)
    except ConfigError as error:
        print("配置有问题：%s" % error)
        return 1
    try:
        for line in describe(gateway) + stage_reminders(gateway):
            print(line)
        for line in describe_forgetting(gateway, cfg):
            print(line)
        for line in describe_standing(gateway):
            print(line)
        for line in describe_manage(gateway):
            print(line)
        for line in describe_replace(gateway):
            print(line)
    finally:
        gateway.close()
    return 0


# ---------------------------------------------------------------- pieces

def _first_line(factory):
    doc = inspect.getdoc(factory) or ""
    return doc.splitlines()[0] if doc else ""


def cmd_pieces(args):
    for kind in registry.KINDS:
        print("%s：" % KIND_TITLES.get(kind, kind))  # a kind without a title still lists
        for name, factory in sorted(registry.available(kind).items()):
            print("  %s  %s" % (name, _first_line(factory)))
        extra = registry.installed(kind)
        if extra:
            print("  通过已安装的包提供：" + ", ".join(extra))
    return 0


# ---------------------------------------------------------------- backup

def _backup_module():
    from .tools import backup  # lazy: needs an optional dependency and is only used here
    return backup


def cmd_backup(args):
    from .tools.crypto import KeyFileError  # stdlib only at import time; the cryptography library loads lazily
    try:
        backup = _backup_module()
        if args.action == "seal":
            dirs = {}
            for directory in args.dirs:
                path = Path(directory)
                if path.name in dirs:
                    print("错误：目录名重复：%s" % path.name)
                    return 1
                dirs[path.name] = path
            result = backup.seal(dirs, args.out, args.key)
            print({"written": "已写入加密备份", "unchanged": "没有变化，没有写新备份",
                   "nothing": "没有可备份的内容"}.get(result, result))
            return 0
        if args.action == "open":
            count = backup.open_bundle(args.bundle, args.outdir, args.key)
            print("已解开 %s 个文件" % count)
            return 0
        api_key = os.environ.get(args.key_env, "")
        if not api_key:
            print("错误：环境变量 %s 没有设置" % args.key_env)
            return 1
        count = backup.export_openviking(args.url, api_key, args.dest, tmp_root=args.tmp)
        print("已导出 %s 个文件" % count)
        return 0
    except KeyFileError as error:  # its message names the file the user passed and is meant to be shown
        print("错误：%s" % error)
        return 1
    except OSError as error:
        print("错误：%s" % type(error).__name__)
        return 1
    except (RuntimeError, ValueError) as error:
        # RuntimeError: CryptoMissing and export failures; ValueError: DecryptError (wrong key, not a bundle).
        print("错误：%s" % error)
        return 1


# ---------------------------------------------------------------- eval

def _option(text):
    key, sep, value = text.partition("=")
    if not sep or not key:
        raise argparse.ArgumentTypeError("选项要写成 名字=值")
    try:
        value = json.loads(value)  # numbers and true/false keep their type, anything else stays text
    except ValueError:
        pass
    return key, value


def _thresholds(text):
    """"0.1,0.2,0.3" -> (0.1, 0.2, 0.3); every value must be within 0..1."""
    try:
        values = tuple(float(part) for part in text.split(",") if part.strip())
    except ValueError:
        raise argparse.ArgumentTypeError("分数线要写成逗号分隔的小数，例如 0.1,0.2,0.3") from None
    if not values or any(not 0 <= value <= 1 for value in values):
        raise argparse.ArgumentTypeError("分数线要在 0 到 1 之间")
    return values


def _read_json(path):
    with open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def cmd_eval(args):
    from .tools import evaluate
    try:
        memories, queries = _read_json(args.memories), _read_json(args.queries)
        spec = dict(args.store_option, type=args.store_type)
        backend = registry.create("backend", spec)
        try:
            options = {"thresholds": args.thresholds} if args.thresholds else {}
            evaluate.run_eval(backend, memories, queries, seed=not args.no_seed, **options)
        finally:
            backend.close()
    except ConfigError as error:
        print("配置有问题：%s" % error)
        return 1
    except (OSError, ValueError) as error:
        print("错误：%s" % (error if isinstance(error, ValueError) else type(error).__name__))
        return 1
    return 0


# ---------------------------------------------------------------- tenants

def _tenants_token(args):
    """Print one tenant-bound token on stdout and nothing else; every refusal goes to stderr, so
    `TOKEN=$(feiyu-memgate tenants token ...)` never captures a message as a token."""
    from .tools import tenants

    def refuse(text):
        sys.stderr.write("错误：%s\n" % text)
        return 1

    if not args.config or not args.client or args.tenant is None:
        return refuse("token 需要 --config、--client 和 --tenant")
    try:
        token = tenants.mint_token(config.load(args.config), args.client, args.tenant)
    except ConfigError as error:  # names the setting, never a value
        return refuse("配置有问题：%s" % error)
    except ValueError as error:  # its messages hold no secret
        return refuse(str(error))
    except OSError as error:
        return refuse(type(error).__name__)
    print(token)
    return 0


def cmd_tenants(args):
    from .tools import tenants
    if args.action == "token":
        return _tenants_token(args)
    if not args.keys:
        print("错误：%s 需要 --keys 指定密钥文件" % args.action)
        return 1
    try:
        if args.action == "list":
            ids = tenants.list_tenants(args.keys)
            for tenant_id in ids:
                print(tenant_id)
            print("共 %d 个租户" % len(ids))
        elif args.action == "add":
            if not args.id:
                print("错误：add 需要租户编号")
                return 1
            key = os.environ.get(args.key_env or "", "")
            if not key:
                print("错误：请用 --key-env 指定一个已设置的环境变量来提供密钥")
                return 1
            tenants.add_tenant(args.keys, args.id, key, id_pattern=args.id_pattern)
            print("已添加租户 %s" % args.id)
        else:
            if not args.id:
                print("错误：remove 需要租户编号")
                return 1
            if tenants.remove_tenant(args.keys, args.id):
                print("已删除租户 %s" % args.id)
            else:
                print("没有这个租户：%s" % args.id)
                return 1
    except ValueError as error:
        print("错误：%s" % error)
        return 1
    except OSError as error:
        print("错误：%s" % type(error).__name__)
        return 1
    return 0


# ---------------------------------------------------------------- forgetting

NOT_CONFIGURED = (
    "没有配置遗忘。在配置文件里加一节 [forgetting] 就能打开，最小的写法：\n"
    "  [forgetting]\n"
    "  ledger = \"data/ledger.db\"\n"
    "  archive = \"data/forgotten.db\"\n"
    "  stores = [\"private\"]\n"
    "并在 [recall] stages 里加上 \"freshness\"。详见 docs/forgetting.md。"
)


def _day(epoch):
    """A unix time as a UTC date, "-" when there is none."""
    if epoch is None:
        return "-"
    return time.strftime("%Y-%m-%d", time.gmtime(epoch))


def _curve_lines(curve):
    """The curve's name and its simple settings, as lines. Works for any curve piece."""
    name = _piece_name("forgetting_curve", curve)
    settings: dict[str, Any] = {k: v for k, v in sorted(getattr(curve, "__dict__", {}).items())
                if not k.startswith("_") and isinstance(v, (int, float, str, bool, dict, list, tuple))}
    lines = ["曲线：%s" % name]
    if "half_life_days" in settings:  # the built-in one, spelled out
        lines.append("  基础半衰期 %s 天；按来源：%s；巩固系数 %s；次数上限 %s" % (
            settings["half_life_days"],
            "，".join("%s=%s" % item for item in sorted(settings.get("per_store", {}).items())) or "（没有）",
            settings.get("reinforce"), settings.get("max_uses")))
    else:
        for key, value in settings.items():
            lines.append("  %s = %s" % (key, value))
    return lines


def describe_forgetting(gateway, cfg):
    """The forgetting part of `check` as lines of text; nothing when it is not configured.
    Holds paths, names and numbers, never memory text."""
    f = gateway.forgetting
    if f is None:
        return []
    spec = cfg.get("forgetting", {})
    lines = ["遗忘：",
             "  账本：%s（只有地址、时间、次数，不含正文）" % spec.get("ledger"),
             "  存档：%s（含记忆全文，要像记忆本身一样保护）" % spec.get("archive"),
             "  降权线 R<%s，遗忘线 R<%s，存档保留 %s 天；定时清理：%s" % (
                 f.demote_below, f.forget_below, f.archive_days,
                 "每 %s 小时" % gateway.sweep_every_hours if gateway.sweep_every_hours else "不定时（只手动）"),
             "  钉住规则 pin_refs：%s" % (", ".join(f.pin_refs) or "（没有）"),
             "  限速：每个存储每次清理最多忘 max(%d, %s×该存储条数) 条，先忘保持率最低的，其余留到下次（held）" % (
                 f.max_forget_min, _percent(f.max_forget_fraction))]
    lines += ["  " + line for line in _curve_lines(f.curve)]
    lines.append("  管理的存储：")
    for name in f.stores:
        if name in gateway.stores:
            store = gateway.stores[name]
            missing = [c for c in FORGETTING_REQUIRED if not callable(getattr(store, c, None))]
            pin = "有" if callable(getattr(store, "receipt_refs", None)) else "没有（pin_writes 对它不起作用）"
            lines.append("    %s（共享存储）：%s；receipt_refs：%s" % (
                name, "refs、delete、put 齐全" if not missing else "缺少 " + "、".join(missing), pin))
        else:
            provider = gateway.tenants.get(name)
            can_list = callable(getattr(provider, "list", None))
            lines.append("    %s（租户来源）：%s" % (
                name, "能列出租户，每个租户一份账" if can_list else "不能列出租户，清理会跳过它"))
    stages = [_piece_name("recall_stage", s) for s in gateway.stages]
    if "freshness" not in stages:
        lines.append("  提醒：recall stages 里没有 freshness，召回不会按新旧排序（清理照常进行）")
    return lines


def _resolve_store(gateway, key, managed=True):
    """The store behind a ledger key ("name" or "provider:tenant"), or None. With `managed` (the default) only a
    store that [forgetting] looks after; without it any shared store or tenant store."""
    f = gateway.forgetting
    if key in gateway.stores:
        return gateway.stores[key] if not managed or f.manages(key) else None
    provider_name, sep, tenant_id = key.partition(":")
    provider = gateway.tenants.get(provider_name)
    if not sep or provider is None or (managed and not f.manages(provider_name)):
        return None
    if not provider.valid_id(tenant_id):
        return None
    return provider.store(tenant_id)


def _forget_status(gateway, args):
    f = gateway.forgetting
    report = gateway.sweep(dry_run=True)
    records = f.archive.list()
    archived: dict[str, int] = {}
    for record in records:
        archived[record.store] = archived.get(record.store, 0) + 1
    print("遗忘状态（日期按 UTC）：")
    keys = [k for k, v in report.items() if isinstance(v, dict)]
    for key in keys:
        row = report[key]
        print("  %s：共 %d，钉住 %d，正常 %d，降权 %d，到期 %d，读取失败 %d；存档 %d" % (
            key, row["total"], row["pinned"], row["active"], row["demoted"], row["due"], row["failed"],
            archived.get(key, 0)))
        if row.get("held"):
            print("    限速：到期的有 %d 条超过每次的上限，"
                  "真正清理时会留下 %d 条到下一次（forget sweep --force 一次全删）" % (row["due"], row["held"]))
    for key in report["unsupported"]:
        print("  %s：存储缺少 refs/delete/put，管理不了" % key)
    for name in f.stores:
        provider = gateway.tenants.get(name)
        if provider is not None and not callable(getattr(provider, "list", None)):
            print("  %s：租户来源不能列出租户，清理会跳过它" % name)
    if not keys:
        print("  （没有可管理的存储或租户）")
    print("存档共 %d 条，其中已过期、等下次清理才删的 %d 条" % (
        len(records), sum(1 for r in records if r.expires_at <= f.now())))
    print("降权线 R<%s（按排序用的保持率，只用于报告），遗忘线 R<%s（按删除用的保持率），存档保留 %s 天，"
          "每次每个存储最多忘 max(%d, %s×条数) 条" % (
              f.demote_below, f.forget_below, f.archive_days, f.max_forget_min, _percent(f.max_forget_fraction)))
    for line in _curve_lines(f.curve):
        print(line)
    return 0


def _percent(fraction):
    return "%g%%" % round(fraction * 100, 4)


def _forget_sweep(gateway, args):
    f = gateway.forgetting
    # Not gateway.sweep(): that one is the background sweep, which never lifts the limit.
    report = f.sweep(gateway.sweep_targets(), dry_run=args.dry_run, force=args.force)
    print("演习：什么都没有改" if args.dry_run else "清理完成")
    for key, row in report.items():
        if not isinstance(row, dict):
            continue
        if args.dry_run:
            print("  %s：共 %d，钉住 %d，正常 %d，降权 %d，到期（会被遗忘）%d，读取失败 %d" % (
                key, row["total"], row["pinned"], row["active"], row["demoted"], row["due"], row["failed"]))
        else:
            print("  %s：共 %d，钉住 %d，正常 %d，降权 %d，已遗忘 %d，失败 %d" % (
                key, row["total"], row["pinned"], row["active"], row["demoted"], row["forgotten"], row["failed"]))
        if row.get("held"):
            print("    %s：%s留下 %d 条到下一次清理（限速 max(%d, %s×条数)；一次全删，加 --force）" % (
                key, "真正清理时会" if args.dry_run else "", row["held"], f.max_forget_min,
                _percent(f.max_forget_fraction)))
    for key in report["unsupported"]:
        print("  %s：存储缺少 refs/delete/put，已跳过" % key)
    if not args.dry_run:
        print("存档里过期并真正删掉的：%d 条" % report["purged"])
    return 0


def _forget_archive(gateway, args):
    f = gateway.forgetting
    records = f.archive.list(args.store)
    for record in records:
        print("%s  %s  遗忘于 %s  到期 %s  用过 %d 次" % (
            record.store, record.ref, _day(record.forgotten_at), _day(record.expires_at), record.uses))
        if args.show_text:
            full = f.archive.get(record.store, record.ref)
            print("    " + (full.text if full else "").replace("\n", "\n    "))
    print("共 %d 条" % len(records))
    return 0


def _forget_restore(gateway, args):
    f = gateway.forgetting
    store = _resolve_store(gateway, args.store)
    if store is None:
        print("错误：没有这个被管理的存储：%s" % args.store)
        return 1
    if not supports(store):
        print("错误：这个存储缺少 refs/delete/put，不能恢复")
        return 1
    if not f.restore(args.store, args.ref, store):
        print("错误：存档里没有 %s %s（可能已过期删掉）" % (args.store, args.ref))
        return 1
    print("已恢复 %s %s：写回原地址，最近用到设为现在" % (args.store, args.ref))
    return 0


def _forget_pin(gateway, args):
    f = gateway.forgetting
    store = _resolve_store(gateway, args.store)
    if store is None:
        print("错误：没有这个被管理的存储：%s" % args.store)
        return 1
    if args.action == "pin":
        # A row for an address the store does not hold would be dropped by the next sweep.
        present = {ref for ref, _ in store.refs()} if callable(getattr(store, "refs", None)) else None
        unknown = [r for r in args.refs if present is not None and r not in present]
        known = [r for r in args.refs if r not in unknown]
        if known:
            # Start the row from the memory's own date: a row made by pin() alone would start its age
            # at "now", and unpinning later would give the memory a fresh life.
            dates = dict(store.refs())
            f.ledger.touch(args.store, [(r, date_to_epoch(dates.get(r))) for r in known], f.now())
            f.pin(args.store, known)
        for ref in unknown:
            print("不在存储里，没有钉：%s" % ref)
        print("已钉住 %d 条" % len(known))
        return 1 if unknown else 0
    entries = f.ledger.get_many(args.store, args.refs)
    unpinned = []
    for ref in args.refs:
        entry = entries.get(ref)
        if entry is None or not entry.pinned:
            print("本来就没有手动钉住：%s" % ref)
        else:
            unpinned.append(ref)
    if unpinned:
        f.unpin(args.store, unpinned)
    print("已取消钉住 %d 条" % len(unpinned))
    for ref in args.refs:
        if any(fnmatch.fnmatchcase(ref, p) for p in f.pin_refs):
            print("注意：%s 仍然匹配 pin_refs 规则，还是不会被遗忘" % ref)
    return 0


def _crossing(f, key, age, uses, line):
    """Days from now until retention falls under `line` if the memory is never used again, given the
    age (days) on the clock in question: 0 when it already is, None when it never does.
    Works for any curve (bisection)."""
    source = key.partition(":")[0]

    def value(extra):
        return f.curve.retention(age + extra, uses, source)

    if value(0.0) < line:
        return 0.0
    high = 1.0
    while value(high) >= line:
        high *= 2
        if high > 365000.0:  # a thousand years: treat as never
            return None
    low = 0.0
    for _ in range(60):
        middle = (low + high) / 2
        if value(middle) < line:
            high = middle
        else:
            low = middle
    return high


def _age_days(start, now):
    return 0.0 if start is None else max(now - start, 0.0) / DAY


def _when(f, key, age, uses, line, now):
    days = _crossing(f, key, age, uses, line)
    if days is None:
        return "不会（曲线在一千年内不会降到这条线以下）"
    if days == 0.0:
        return "已经越过"
    whole = math.ceil(days)
    return "%d 天后（%s）" % (whole, _day(now + whole * DAY))


def _forget_explain(gateway, args):
    f = gateway.forgetting
    store = _resolve_store(gateway, args.store)
    if store is None:
        print("错误：没有这个被管理的存储：%s" % args.store)
        return 1
    dates = dict(store.refs()) if callable(getattr(store, "refs", None)) else {}
    entry = f.ledger.get_many(args.store, [args.ref]).get(args.ref)
    if args.ref not in dates and entry is None:
        record = f.archive.get(args.store, args.ref)
        if record is not None:
            print("%s %s 已被遗忘，在存档里：遗忘于 %s，到期 %s，用过 %d 次。可以用 forget restore 恢复。" % (
                args.store, args.ref, _day(record.forgotten_at), _day(record.expires_at), record.uses))
            return 0
        print("错误：存储、账本和存档里都没有 %s %s" % (args.store, args.ref))
        return 1
    now = f.now()
    date = dates.get(args.ref)
    print("%s %s" % (args.store, args.ref))
    print("  在存储里：%s；记忆日期：%s" % (
        "是" if args.ref in dates else "否（账本里还有一行，下次清理会去掉）", date or "-"))
    if entry is None:
        print("  账本：还没有记录（没被用到过，清理时会补上）")
    else:
        print("  账本：记忆日期起点 %s，开始被管理 %s，最近用到 %s，用过 %d 次，手动钉住 %s" % (
            _day(entry.first_seen), _day(entry.managed_since),
            _day(entry.last_used) if entry.last_used is not None else "从没用到过",
            entry.uses, "是" if entry.pinned else "否"))
    status = f.status(args.store, args.ref, entry, date, now)
    names = {"pinned": "钉住（不降权、不遗忘）", "due": "到期（下一次清理会存档并删除，除非被每次的上限留到下一次）",
             "demoted": "降权（排序保持率低于降权线：很快到新鲜度下限，以后是被删的候选；召回排序不因此改变）",
             "active": "正常"}
    uses = f.uses_of(entry)
    rank_age = _age_days(f.ranking_start(entry, date), now)
    delete_start = f.deletion_start(entry, now)
    delete_age = _age_days(delete_start, now)
    print("  排序用的保持率：%.3f（距最近用到或记忆日期 %.1f 天）；状态：%s" % (
        f.ranking_retention(args.store, entry, date, now), rank_age, names[status]))
    print("  删除用的保持率：%.3f（距最近用到或开始被管理 %.1f 天）" % (
        f.deletion_retention(args.store, entry, now), delete_age))
    if status == "pinned":
        return 0
    if entry is None or entry.managed_since is None:
        print("  还没有开始被管理：删除的计时从第一次清理（或第一次被用到）开始")
    print("  如果以后再没被用到：")
    print("    越过降权线（排序 R<%s）：%s" % (
        f.demote_below, _when(f, args.store, rank_age, uses, f.demote_below, now)))
    print("    最早可以被删除（删除 R<%s）：%s" % (
        f.forget_below, _when(f, args.store, delete_age, uses, f.forget_below, now)))
    print("    （每次清理每个存储最多忘 max(%d, %s×条数) 条，先忘保持率最低的，所以实际可能更晚；"
          "forget sweep --force 取消限速）" % (f.max_forget_min, _percent(f.max_forget_fraction)))
    return 0


FORGET_ACTIONS = {"status": _forget_status, "sweep": _forget_sweep, "archive": _forget_archive,
                  "restore": _forget_restore, "pin": _forget_pin, "unpin": _forget_pin, "explain": _forget_explain}


def cmd_forget(args):
    """Build the gateway objects from the configuration without serving, run one sub-command, close them."""
    cfg = config.load(args.config)
    gateway = config.build_gateway(cfg, wall=_wall, log=lambda line: None)
    try:
        if gateway.forgetting is None:
            print(NOT_CONFIGURED)
            return 1
        try:
            return FORGET_ACTIONS[args.action](gateway, args)
        except Exception as error:  # noqa: BLE001 - a store or file failure is a message, never a traceback or memory text
            print("错误：%s" % type(error).__name__)
            return 1
    finally:
        gateway.close()


# ---------------------------------------------------------------- core memory

STANDING_NOT_CONFIGURED = (
    "没有配置核心记忆。在配置文件里加一节 [standing] 就能打开，最小的写法：\n"
    "  [standing]\n"
    "  state = \"standing.db\"\n"
    "核心记忆只给主人本人：还需要 [identity]（里面标出主人），以及一个设了 standing = true 的客户端。")
STANDING_NO_IDENTITY = "核心记忆需要 [identity]：没有身份表就不知道谁是主人。"
_STANDING_REASON_TEXT = {"not_owner": "不是主人级", "no_fields": "不记录字段", "no_records": "不能列出记录"}
SHOW_TEXT_CHARS = 60


def standing_reasons(gateway):
    """{store: reason} for every shared store that cannot take part in core memory (policies.standing_reason)."""
    out = {}
    for name, store in gateway.stores.items():
        reason = policies.standing_reason(store, gateway.audience_of(name))
        if reason is not None:
            out[name] = reason
    return out


_RULE_NOTE = {"none": "关，核心记忆只有主人加入的", "identity": "开，另外按规则挑主人的身份类记忆"}


def _rule_text(rule):
    """The line that says which rule is set (the [standing] key `rule`)."""
    return "挑选规则：%s（%s）" % (rule, _RULE_NOTE[rule])


def describe_standing(gateway):
    """The core memory part of `check` as lines of text; nothing when there is no [standing] section."""
    if gateway.standing is None:
        return []
    s = gateway.standing
    lines = ["核心记忆：已配置；预算 %d 字，单条最多 %d 字，日期按 UTC%+g 算" % (
        s.budget, s.item_max, s.utc_offset_hours)]
    for setting, label in (("standing", "可以取"), ("standing_edit", "可以改")):
        names = [name for name, policy in gateway.clients.items() if getattr(policy, setting)]
        lines.append("  %s的客户端：%s" % (label, "、".join(names) or "（没有）"))
    lines.append("  %s" % _rule_text(s.rule))
    lines.append("  参与的存储：%s" % ("、".join(gateway.standing_stores()) or "（没有）"))
    for name, reason in standing_reasons(gateway).items():
        lines.append("  不能参与：%s：%s" % (name, _STANDING_REASON_TEXT[reason]))
    return lines


def _standing_scan(gateway):
    """scan(name) for the Standing service: the store's records as a list, read once per name."""
    cache = {}

    def scan(name):
        if name not in cache:
            cache[name] = list(gateway.stores[name].records())
        return cache[name]
    return scan


def _core_show(gateway, args):
    standing, owner = gateway.standing, gateway.identity.owner
    scan = _standing_scan(gateway)
    view = standing.overview(gateway.standing_stores(), owner, scan)
    added = {(store, ref) for store, ref, mark, _ in view["marks"] if mark == "add"}
    texts = {}
    for name in gateway.standing_stores():
        for record in scan(name):
            texts[(name, record["ref"])] = record

    def row(pair, how=None):
        record = texts[pair]
        text = " ".join(record["text"][:SHOW_TEXT_CHARS].split())
        return "  %s %s %s %s%s" % (pair[0], pair[1], record.get("date") or "-", how + "  " if how else "", text)

    print("主人：%s；今天 %s" % (owner, view["day"]))
    print(_rule_text(view["rule"]))
    print("核心记忆 %d 条（按顺序）：" % len(view["chosen"]))
    for pair in view["chosen"]:
        print(row(pair, "added" if pair in added else "identity"))
    if not view["chosen"]:
        print("  （没有）")
    if view["left_out"]:
        print("主人手动加入、但预算放不下的 %d 条：" % len(view["left_out"]))
        for pair in view["left_out"]:
            print(row(pair))
    removed = [(store, ref) for store, ref, mark, _ in view["marks"] if mark == "remove"]
    if removed:
        print("手动去掉的 %d 条：" % len(removed))
        for store, ref in removed:
            print("  %s %s" % (store, ref))
    print("合计 %d 字，预算 %d 字" % (view["characters"], standing.budget))
    for name, reason in standing_reasons(gateway).items():
        print("不能参与：%s：%s" % (name, _STANDING_REASON_TEXT[reason]))
    return 0


def _core_edit(gateway, args):
    """add, remove and clear: every store and ref is checked first, and nothing is written when one is wrong."""
    store_name = args.store
    if store_name not in gateway.stores:
        print("错误：没有这个存储：%s" % store_name)
        return 1
    if store_name not in gateway.standing_stores():
        reason = policies.standing_reason(gateway.stores[store_name], gateway.audience_of(store_name))
        print("错误：存储 %s 不能参与核心记忆：%s" % (store_name, _STANDING_REASON_TEXT.get(reason, reason)))
        return 1
    store = gateway.stores[store_name]
    mark = {"add": "add", "remove": "remove", "clear": None}[args.action]
    marked = {ref for _, ref, _, _ in gateway.standing.marks([store_name])}
    unknown = []
    for ref in args.refs:
        try:
            exists = store.record(ref) is not None
        except KeyError:
            exists = False
        # A mark whose memory is gone can still be cleared: it would otherwise stay for good.
        if not exists and not (mark is None and ref in marked):
            unknown.append(ref)
    if unknown:
        print("错误：存储 %s 里没有这些记忆：%s（什么都没有改）" % (store_name, "、".join(unknown)))
        return 1
    changed = gateway.standing.mark([(store_name, ref, mark) for ref in args.refs])
    print("已改 %d 条标记" % changed)
    return 0


CORE_ACTIONS = {"show": _core_show, "add": _core_edit, "remove": _core_edit, "clear": _core_edit}


def cmd_core(args):
    """Build the gateway objects from the configuration without serving, run one sub-command, close them. Works on
    the state file directly: no running gateway is needed, and one that runs sees the change by itself."""
    cfg = config.load(args.config)
    gateway = config.build_gateway(cfg, wall=_wall, log=lambda line: None)
    try:
        if gateway.standing is None:
            print(STANDING_NOT_CONFIGURED)
            return 1
        if gateway.identity is None:
            print(STANDING_NO_IDENTITY)
            return 1
        try:
            return CORE_ACTIONS[args.action](gateway, args)
        except Exception as error:  # noqa: BLE001 - a store or file failure is a message, never a traceback
            print("错误：%s" % type(error).__name__)
            return 1
    finally:
        gateway.close()


# ---------------------------------------------------------------- managing memories

_MANAGE_REASON_TEXT = {"no_records": "不能列出记录"}
_CUES_REASON_TEXT = {"read_only": "只读", "no_cues": "不记录线索"}
_REPLACE_REASON_TEXT = {"read_only": "只读", "no_fields": "不记录字段，或没有 set_fields", "no_find": "没有 find"}
MEMORIES_MAX_LIMIT = 1000


def describe_manage(gateway):
    """The memory management part of `check` as lines of text; nothing when no client has `manage`. For each such
    client: the shared stores it can manage (and whether the owner can change the recall cues there) and the ones
    it cannot, with the reason."""
    names = [name for name, policy in gateway.clients.items() if policy.manage]
    if not names:
        return []
    lines = ["记忆管理：", "  可以管理的客户端：%s" % "、".join(names)]
    for name in names:
        can, cannot = [], []
        for store_name in gateway.managed_stores(gateway.clients[name]):
            store = gateway.stores[store_name]
            reason = policies.manage_reason(store)
            if reason is not None:
                cannot.append("%s：%s" % (store_name, _MANAGE_REASON_TEXT[reason]))
                continue
            cues = policies.cues_reason(store)
            can.append("%s（%s）" % (store_name, "可以改线索" if cues is None
                                    else "不能改线索：%s" % _CUES_REASON_TEXT[cues]))
        lines.append("  %s：可以管理 %s" % (name, "、".join(can) or "（没有）"))
        for text in cannot:
            lines.append("  %s：不能管理 %s" % (name, text))
    return lines


def describe_replace(gateway):
    """The part of `check` about marking replaced memories at write time: for each client with the setting `replace`,
    whether the store it writes to can do it; nothing when no client has the setting."""
    names = [name for name, policy in gateway.clients.items() if policy.replace]
    if not names:
        return []
    lines = ["写入时标记被取代的记忆（replaces）："]
    for name in names:
        policy = gateway.clients[name]
        if policy.write is None:
            lines.append("  %s：没有写入存储，用不上" % name)
        elif policy.write == TENANT_STORE:
            lines.append("  %s：写入的是租户自己的存储，能不能标记要看那个存储（要记录字段，有 find 和 set_fields）"
                         % name)
        else:
            reason = policies.replace_write_reason(gateway.stores[policy.write])
            lines.append("  %s：写入存储 %s %s" % (name, policy.write,
                                               "可以" if reason is None else "不能：" + _REPLACE_REASON_TEXT[reason]))
    return lines


def _memories_target(gateway, key):
    """(store, None) for the shared store or "provider:tenant" a `memories` command names, else (None, message)."""
    store = _resolve_store(gateway, key, managed=False)
    if store is None:
        return None, "错误：没有这个存储：%s" % key
    return store, None


def _memories_records(gateway, key, store):
    """The usable records of one store as a list, or None when it cannot list them."""
    if policies.manage_reason(store) is not None:
        return None
    return [r for r in store.records() if isinstance(r, dict) and isinstance(r.get("ref"), str)
            and isinstance(r.get("text"), str)]


def _memories_targets(gateway, args):
    """([(label, store)], message): the stores a list or export covers, in order: the one named, or every shared
    store. The message (else None) refuses a name that is no store."""
    if args.store is None:
        return list(gateway.stores.items()), None
    store, message = _memories_target(gateway, args.store)
    return ([(args.store, store)] if store is not None else []), message


def _memories_rows(gateway, targets, query=None):
    """([(label, record)], [labels of the stores that cannot list]): every memory of the stores that can, in the
    order of the management list (newest date first, none last; then the order of the stores; then ref), those
    whose text or one of whose cues holds `query` (casefolded) when it is given. No redactor: this is the
    operator's own terminal."""
    rows: list[tuple[str, int, str, dict[str, Any]]] = []
    blind = []
    for index, (label, store) in enumerate(targets):
        records = _memories_records(gateway, label, store)
        if records is None:
            blind.append(label)
            continue
        rows.extend((record.get("date") if isinstance(record.get("date"), str) else "", index, label, record)
                    for record in records)
    rows.sort(key=lambda row: row[3]["ref"])
    rows.sort(key=lambda row: row[1])
    rows.sort(key=lambda row: row[0], reverse=True)  # stable: equal dates keep the store and ref order
    if query is not None:
        needle = query.casefold()
        rows = [row for row in rows if needle in row[3]["text"].casefold()
                or any(isinstance(c, str) and needle in c.casefold() for c in row[3].get("cues") or ())]
    return [(row[2], row[3]) for row in rows], blind


def _whole_number(text, least, most):
    """`text` as an integer from `least` to `most`, or None."""
    try:
        number = int(text)
    except (TypeError, ValueError):
        return None
    return number if least <= number <= most else None


def _mark_of(record):
    """The ref a record's `superseded_by` field holds, or None."""
    value = (record.get("fields") or {}).get(MARK_FIELD)
    return value if isinstance(value, str) and value else None


def _memories_list(gateway, args):
    query = None
    if args.query is not None:
        query = clean_manage_query(args.query)
        if query is None:
            print("错误：--query 要 1 到 200 个字符（去掉前后空白以后）")
            return 1
    limit = MANAGE_DEFAULT_LIMIT if args.limit is None else _whole_number(args.limit, 1, MEMORIES_MAX_LIMIT)
    offset = 0 if args.offset is None else _whole_number(args.offset, 0, 10 ** 9)
    if limit is None or offset is None:
        print("错误：--limit 要在 1 到 %d 之间，--offset 要是 0 或更大的整数" % MEMORIES_MAX_LIMIT)
        return 1
    targets, message = _memories_targets(gateway, args)
    if message is not None:
        print(message)
        return 1
    rows, blind = _memories_rows(gateway, targets, query)
    shown = rows[offset:offset + limit]
    present: set[tuple[str, str]] = set()  # every (store, ref) there is: only worked out when a marked memory is shown
    if any(_mark_of(record) is not None for _, record in shown):
        present = {(label, record["ref"]) for label, record in _memories_rows(gateway, targets)[0]}
    for label, record in shown:
        line = "%s %s %s %d %d" % (label, record["ref"], record.get("date") or "-", len(record["text"]),
                                   len(record.get("cues") or ()))
        mark = _mark_of(record)
        if mark is not None:
            line += " 被取代" if (label, mark) in present else " 取代者已不在"
        if args.show_text:
            line += " " + " ".join(record["text"][:SHOW_TEXT_CHARS].split())
        print(line)
    for label in blind:
        print("%s：%s" % (label, _MANAGE_REASON_TEXT["no_records"]))
    print("共 %d 条" % len(rows))
    return 1 if blind else 0


def _memories_record(gateway, args):
    """(store, record, None) for the memory a command names, or (None, None, message)."""
    store, message = _memories_target(gateway, args.store)
    if store is None:
        return None, None, message
    if policies.manage_reason(store) is not None:
        return None, None, "错误：存储 %s %s" % (args.store, _MANAGE_REASON_TEXT["no_records"])
    try:
        record = store.record(args.ref)
    except KeyError:
        return None, None, "错误：存储 %s 里没有这个记忆：%s" % (args.store, args.ref)
    return store, record, None


def _memories_show(gateway, args):
    store, record, message = _memories_record(gateway, args)
    if record is None:
        print(message)
        return 1
    fields = record.get("fields") or {}
    print("存储：%s" % args.store)
    print("地址：%s" % args.ref)
    print("日期：%s" % (record.get("date") or "-"))
    print("字段：%s" % (" ".join("%s=%s" % item for item in fields.items()) or "（没有）"))
    mark = _mark_of(record)
    if mark is not None:
        try:
            store.record(mark)
            print("被取代：被 %s 取代" % mark)
        except KeyError:
            print("被取代：标记指向 %s，它已不在存储里，不起作用" % mark)
    print("线索：%s" % ("；".join(record.get("cues") or ()) or "（没有）"))
    print("正文：")
    print(record["text"])
    return 0


def _write_lines(path, lines, force):
    """Write `lines` to `path` through a temporary file in the same folder, then rename it over `path`: a failure
    leaves no half file and no temporary one. The file is made readable by its owner only (it holds memories)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("%s.tmp-%s" % (path.name, uuid.uuid4().hex))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            for line in lines:
                f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        if not force and path.exists():  # looked at again at the last moment
            raise FileExistsError(path.name)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _memories_export(gateway, args):
    if os.path.exists(args.out) and not args.force:
        print("错误：已经有这个文件：%s（要覆盖就加 --force）" % args.out)
        return 1
    targets, message = _memories_targets(gateway, args)
    if message is not None:
        print(message)
        return 1
    rows, blind = _memories_rows(gateway, targets)
    if args.store is not None and blind:
        print("错误：存储 %s %s" % (args.store, _MANAGE_REASON_TEXT["no_records"]))
        return 1

    def objects():
        for label, record in rows:
            item = {"source": label, "id": record["ref"], "text": record["text"]}
            if record.get("date"):
                item["date"] = record["date"]
            if record.get("fields"):
                item["fields"] = record["fields"]
            if record.get("cues"):
                item["cues"] = record["cues"]
            yield json.dumps(item, ensure_ascii=False)

    _write_lines(args.out, objects(), args.force)
    for label in blind:
        print("跳过 %s：%s" % (label, _MANAGE_REASON_TEXT["no_records"]))
    print("已导出 %d 条" % len(rows))
    return 0


def _memories_cues(gateway, args):
    store, message = _memories_target(gateway, args.store)
    if store is None:
        print(message)
        return 1
    reason = policies.cues_reason(store)
    if reason is not None:
        print("错误：存储 %s 不能改线索：%s" % (args.store, _CUES_REASON_TEXT[reason]))
        return 1
    cues = [] if args.clear else clean_cues(args.set)
    if cues is None:
        print("错误：线索要 1 到 6 条，每条 1 到 60 个字，不能换行（什么都没有改）")
        return 1
    if not store.set_cues(args.ref, cues):
        print("错误：存储 %s 里没有这个记忆：%s" % (args.store, args.ref))
        return 1
    print("现在有 %d 条线索" % len(cues))
    return 0


def _memories_replaced(gateway, args):
    store, message = _memories_target(gateway, args.store)
    if store is None:
        print(message)
        return 1
    reason = policies.replace_reason(store)
    if reason is not None:
        print("错误：存储 %s 不能标记被取代：%s" % (args.store, _REPLACE_REASON_TEXT[reason]))
        return 1
    if policies.manage_reason(store) is not None:
        print("错误：存储 %s %s" % (args.store, _MANAGE_REASON_TEXT["no_records"]))
        return 1
    if not args.clear and (not valid_manage_id(args.by) or args.by == args.ref):
        print("错误：--by 要是另一条记忆的地址（不能是它自己）")
        return 1
    for ref in (args.ref,) if args.clear else (args.ref, args.by):
        try:
            store.record(ref)
        except KeyError:
            print("错误：存储 %s 里没有这个记忆：%s" % (args.store, ref))
            return 1
    if not store.set_fields(args.ref, {MARK_FIELD: None if args.clear else args.by}):
        print("错误：存储 %s 里没有这个记忆：%s" % (args.store, args.ref))
        return 1
    print("已去掉标记：%s" % args.ref if args.clear else "已标记：%s 被 %s 取代" % (args.ref, args.by))
    return 0


def _present(store, refs):
    """The refs among `refs` that the store holds."""
    if callable(getattr(store, "refs", None)):
        held = {ref for ref, _ in store.refs()}
        return {ref for ref in refs if ref in held}
    found = set()
    for ref in refs:
        try:
            store.read(ref)
        except KeyError:
            continue
        found.add(ref)
    return found


def _memories_delete(gateway, args):
    store, message = _memories_target(gateway, args.store)
    if store is None:
        print(message)
        return 1
    if not callable(getattr(store, "delete", None)):
        print("错误：存储 %s 不能删除" % args.store)
        return 1
    refs = list(dict.fromkeys(args.refs))
    present = _present(store, refs)
    if not args.yes:
        print("记忆地址 %d 个，其中存储里有 %d 个；没有加 --yes，什么都没有删" % (len(refs), len(present)))
        return 1
    managed = _resolve_store(gateway, args.store) if gateway.forgetting is not None else None
    if managed is not None:
        if not supports(store):
            print("错误：存储 %s 不能存档（缺少 refs、delete 或 put），什么都没有删" % args.store)
            return 1
        report = gateway.forgetting.forget_now(args.store, store, refs)
    else:
        report = {"forgotten": 0, "missing": 0, "failed": 0}
        for ref in refs:
            if ref not in present:
                report["missing"] += 1
            elif store.delete(ref):
                report["forgotten"] += 1
            else:
                report["missing"] += 1
    print("已删除 %d 条，没找到 %d 条%s" % (report["forgotten"], report["missing"],
                                       "，没删掉 %d 条（还在原处）" % report["failed"] if report["failed"] else ""))
    if managed is not None and report["forgotten"]:
        print("删除前都存了档：forget restore 可以恢复")
    done = {ref for ref in refs if ref in present}
    if report["missing"]:
        for ref in refs:
            if ref not in done:
                print("没找到：%s" % ref)
    return 1 if report["missing"] or report["failed"] else 0


MEMORIES_ACTIONS = {"list": _memories_list, "show": _memories_show, "export": _memories_export,
                    "cues": _memories_cues, "replaced": _memories_replaced, "delete": _memories_delete}


def cmd_memories(args):
    """Build the gateway objects from the configuration without serving, run one sub-command, close them. Works on
    the stores directly like `core` and `forget`: no running gateway, no client, no identity table and no `manage`
    setting is needed, and no redactor is applied. Output never holds memory text except `show`, `export` and
    `list --show-text`."""
    cfg = config.load(args.config)
    gateway = config.build_gateway(cfg, wall=_wall, log=lambda line: None)
    try:
        try:
            return MEMORIES_ACTIONS[args.action](gateway, args)
        except Exception as error:  # noqa: BLE001 - a store or file failure is a message, never a traceback or memory text
            print("错误：%s" % type(error).__name__)
            return 1
    finally:
        gateway.close()


# ---------------------------------------------------------------- restamp

def _restamp_store(gateway, args):
    """(store, level, label) for `restamp`, or (None, None, message) when the command cannot go on."""
    if args.tenant is None:
        if args.store not in gateway.stores:
            return None, None, "错误：没有这个存储：%s" % args.store
        return gateway.stores[args.store], gateway.audience_of(args.store), args.store
    provider = gateway.tenants.get(args.store)
    if provider is None:
        return None, None, "错误：没有这个租户来源：%s" % args.store
    if not provider.valid_id(args.tenant):
        return None, None, "错误：租户编号不合格：%s" % args.tenant
    store = gateway.tenant_store(args.store, args.tenant)
    if store is None:
        return None, None, "错误：没有这个租户：%s" % args.tenant
    return store, gateway.audience_of(args.store), "%s:%s" % (args.store, args.tenant)


def cmd_restamp(args):
    """Give the records of one store the audience its configuration declares: the ones that have none
    (--missing), or every one (--all: the deliberate way to widen or narrow a whole store)."""
    cfg = config.load(args.config)
    gateway = config.build_gateway(cfg, log=lambda line: None)
    try:
        store, level, label = _restamp_store(gateway, args)
        if store is None:
            print(label)
            return 1
        if getattr(store, "stores_fields", False) is not True or not callable(getattr(store, "set_audience", None)):
            print("错误：存储 %s 不记录每条记忆的受众（不记录字段，或没有重新打标记的方法），不能重新打标记" % label)
            return 1
        if not getattr(store, "writable", False):
            print("错误：存储 %s 是只读的，不能重新打标记" % label)
            return 1
        try:
            changed = store.set_audience(level, only_missing=args.missing)
        except Exception as error:  # noqa: BLE001 - a store or file failure is a message, never a traceback
            print("错误：%s" % type(error).__name__)
            return 1
        print("已把 %s 里 %d 条记忆的受众改成 %s（%s）" % (
            label, changed, level, "只改原来没有受众的" if args.missing else "全部记忆"))
        return 0
    finally:
        gateway.close()


# ---------------------------------------------------------------- mcp

DEFAULT_TOKEN_ENV = "FEIYU_MEMGATE_TOKEN"


class _McpUsage(Exception):
    """A command line that cannot be run: its message is the one line the command prints."""


def _mcp_log(line):
    """One line on standard error. Standard output belongs to the protocol."""
    try:
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def _mcp_settings(args):
    """The options of `mcp` checked as a whole: (tenant client, token or None, context dict or None, recall limit).
    Raises _McpUsage with the line to print for a wrong combination or an unusable value."""
    if (args.config is None) == (args.url is None):
        raise _McpUsage("--config 和 --url 要写一个，也只能写一个")
    if args.config is not None:
        if args.client is None:
            raise _McpUsage("--config 要和 --client 一起写")
        if args.tenant_bound:
            raise _McpUsage("--tenant-bound 只能和 --url 一起用")
        if args.token_env is not None:
            raise _McpUsage("--token-env 只能和 --url 一起用")
    else:
        if args.client is not None:
            raise _McpUsage("--client 只能和 --config 一起用")
        if args.tenant_bound and args.tenant is not None:
            raise _McpUsage("--tenant-bound 和 --tenant 不能一起写：令牌已经绑定了租户")
    if args.tenant is not None and not args.tenant.strip():
        raise _McpUsage("--tenant 不能是空的")
    if args.speaker is not None and not 0 < len(args.speaker) <= MAX_SPEAKER_CHARS:
        raise _McpUsage("--speaker 要 1 到 %d 个字符" % MAX_SPEAKER_CHARS)
    limit = 8
    if args.recall_limit is not None:
        text = args.recall_limit
        if not (text.isascii() and text.isdigit() and 1 <= int(text) <= 10):
            raise _McpUsage("--recall-limit 要是 1 到 10 的整数")
        limit = int(text)
    context = {}
    for pair in args.context:
        key, sep, value = pair.partition("=")
        if not sep or not key or len(key) > MAX_CONTEXT_KEY_CHARS or len(value) > MAX_CONTEXT_VALUE_CHARS:
            raise _McpUsage("--context 要写成 键=值，键 1 到 %d 个字符，值最多 %d 个字符"
                            % (MAX_CONTEXT_KEY_CHARS, MAX_CONTEXT_VALUE_CHARS))
        context[key] = value
    if len(context) > MAX_CONTEXT_KEYS:
        raise _McpUsage("--context 最多 %d 项" % MAX_CONTEXT_KEYS)
    token = None
    if args.url is not None:
        name = args.token_env if args.token_env is not None else DEFAULT_TOKEN_ENV
        token = os.environ.get(name, "").strip()
        if not token:
            raise _McpUsage("环境变量 %s 没有设置，或者是空的：令牌从它读" % name)
    return token, context or None, limit


def _mcp_client(args, token, log):
    """(the client, the tenant id to give with every call or None) for the command line `args`."""
    from .client import LocalClient, MemoryClient
    tenant_id = args.tenant.strip() if args.tenant is not None else None
    if args.url is not None:
        if args.tenant_bound:
            return MemoryClient(args.url, None, tenant_token=token, tenant_bound=True), None
        if tenant_id is not None:
            return MemoryClient(args.url, None, tenant_token=token), tenant_id
        return MemoryClient(args.url, token), None
    if tenant_id is not None:
        return LocalClient.from_config(args.config, tenant_client=args.client, log=log), tenant_id
    return LocalClient.from_config(args.config, client=args.client, log=log), None


def _silence_stdout(stream):
    """Point standard output at the null device after a write to it failed, so that closing it at exit says nothing."""
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())
    except (OSError, ValueError, AttributeError):
        pass


def cmd_mcp(args):
    """Serve the memory as MCP tools over standard input and output until standard input ends. Nothing but
    protocol messages goes to standard output: every message of this command, errors included, goes to standard
    error, and a ConfigError is caught here because main() would print it to standard output."""
    from . import __version__
    from .mcp import serve
    try:
        token, context, limit = _mcp_settings(args)
        client, tenant_id = _mcp_client(args, token, _mcp_log)
    except _McpUsage as error:
        _mcp_log("mcp：%s" % error)
        return 1
    except ConfigError as error:
        _mcp_log("配置有问题：%s" % error)
        return 1
    if not (client.tenant_configured if tenant_id is not None else client.configured):
        _mcp_log("mcp：客户端没有配好：地址要以 http:// 或 https:// 开头，令牌或客户端名不能少")
        getattr(client, "close", lambda: None)()
        return 1
    stdout = sys.stdout
    reader, writer = sys.stdin.buffer, stdout.buffer
    server = None
    sys.stdout = sys.stderr  # a stray print() from anything below must not land among the messages
    try:
        server = serve(client, reader, writer, log=_mcp_log, version=__version__, language=args.language,
                       tenant_id=tenant_id, speaker=args.speaker, context=context, recall_limit=limit,
                       read_only=args.read_only, cues=args.cues, replaces=args.replaces,
                       moods=args.moods, bare_block=args.bare_block, with_instructions=args.instructions)
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout = stdout
        getattr(client, "close", lambda: None)()
    if server is not None and server.broken:
        _silence_stdout(stdout)
    return 0


# ---------------------------------------------------------------- parser

def build_parser():
    from .tenants.keyfile import DEFAULT_ID_PATTERN
    from . import __version__
    parser = argparse.ArgumentParser(prog="feiyu-memgate", description="可拼装的记忆网关")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__, help="显示版本号并退出")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("serve", help="按配置文件启动网关")
    p.add_argument("--config", required=True, metavar="FILE", help="TOML 配置文件")
    p.add_argument("--host", help="监听地址（覆盖配置）")
    p.add_argument("--port", type=int, help="监听端口（覆盖配置）")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("check", help="检查配置并显示各部件怎么拼起来的（不显示令牌）")
    p.add_argument("--config", required=True, metavar="FILE", help="TOML 配置文件")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("pieces", help="列出所有可用的部件")
    p.set_defaults(func=cmd_pieces)

    p = sub.add_parser("backup", help="加密备份与导出")
    bsub = p.add_subparsers(dest="action", required=True)
    s = bsub.add_parser("seal", help="把目录加密打包成一个备份文件")
    s.add_argument("--key", required=True, metavar="KEYFILE", help="备份密钥文件")
    s.add_argument("--out", required=True, metavar="BUNDLE", help="备份文件")
    s.add_argument("dirs", nargs="+", metavar="DIR", help="要备份的目录")
    s = bsub.add_parser("open", help="解开备份文件")
    s.add_argument("--key", required=True, metavar="KEYFILE", help="备份密钥文件")
    s.add_argument("bundle", metavar="BUNDLE", help="备份文件")
    s.add_argument("outdir", metavar="OUTDIR", help="解开到哪个目录")
    s = bsub.add_parser("export-openviking", help="把 OpenViking 里的记忆导出成文件")
    s.add_argument("--url", required=True, help="OpenViking 地址")
    s.add_argument("--key-env", required=True, metavar="ENVVAR", help="存放访问密钥的环境变量名")
    s.add_argument("--dest", required=True, metavar="DIR", help="导出到的目录")
    s.add_argument("--tmp", required=True, metavar="DIR", help="临时目录")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("mcp", help="用 MCP（模型上下文协议）经标准输入输出提供记忆：搜索和记住两个工具")
    p.add_argument("--config", metavar="FILE", help="TOML 配置文件：在本进程内运行网关（要同时写 --client）")
    p.add_argument("--client", metavar="NAME", help="配置里的客户端名字（和 --config 一起用）")
    p.add_argument("--url", metavar="URL", help="已经在运行的网关的地址（和 --config 二选一）")
    p.add_argument("--token-env", metavar="ENVVAR",
                   help="存放令牌的环境变量名（和 --url 一起用，默认 FEIYU_MEMGATE_TOKEN）")
    p.add_argument("--tenant", metavar="ID", help="租户编号：每次调用都带上它")
    p.add_argument("--tenant-bound", action="store_true",
                   help="令牌是为一个租户铸造的（和 --url 一起用，不写租户编号）")
    p.add_argument("--speaker", metavar="ACCOUNT", help="说话人的账号，搜索和写入都带上（1 到 64 个字符）")
    p.add_argument("--context", action="append", default=[], metavar="KEY=VALUE",
                   help="随请求发出的平铺字典的一项，可重复")
    p.add_argument("--recall-limit", metavar="N", help="搜索工具默认返回的条数，1 到 10（默认 8）")
    p.add_argument("--read-only", action="store_true", help="只提供搜索工具")
    p.add_argument("--cues", action="store_true", help="记住工具多一个可选的 cues 参数")
    p.add_argument("--moods", action="store_true",
                   help="记住工具多一个可选的 mood 参数，搜索工具多一个可选的 mood 参数（用户此刻的心情）")
    p.add_argument("--replaces", action="store_true",
                   help="记住工具多一个可选的 replaces 参数（要配合客户端设置 replace）")
    p.add_argument("--instructions", action="store_true", help="向宿主提供一段使用说明")
    p.add_argument("--bare-block", action="store_true", help="搜索结果的记忆块不带开头那句说明")
    p.add_argument("--language", choices=("zh", "en"), default="zh",
                   help="给模型的句子和记忆块的语言（默认 zh）")
    p.set_defaults(func=cmd_mcp)

    p = sub.add_parser("eval", help="用示例记忆评测召回质量，帮助选分数线")
    p.add_argument("--store-type", default="inmemory", help="存储类型（默认 inmemory）")
    p.add_argument("--store-option", action="append", default=[], type=_option, metavar="k=v", help="存储选项，可重复")
    p.add_argument("--memories", required=True, metavar="FILE", help="示例记忆 JSON")
    p.add_argument("--queries", required=True, metavar="FILE", help="示例问题 JSON")
    p.add_argument("--no-seed", action="store_true", help="不写入示例记忆（存储里已经有了）")
    p.add_argument("--thresholds", type=_thresholds, metavar="A,B,...",
                   help="要比较的分数线，逗号分隔（默认 0.35 到 0.90；关键词后端建议从 0.10 起）")
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("tenants", help="管理 keyfile 租户的密钥文件；给绑定租户的客户端铸造令牌（token）")
    p.add_argument("action", choices=("add", "remove", "list", "token"))
    p.add_argument("id", nargs="?", help="租户编号（add、remove 用）")
    p.add_argument("--keys", metavar="FILE", help="密钥文件（add、remove、list 用）")
    p.add_argument("--key-env", metavar="ENVVAR", help="add 时存放密钥的环境变量名")
    p.add_argument("--id-pattern", default=DEFAULT_ID_PATTERN, help="租户编号的正则（add 用）")
    p.add_argument("--config", metavar="FILE", help="TOML 配置文件（token 用）")
    p.add_argument("--client", metavar="NAME", help="tenant_binding = \"token\" 的客户端名字（token 用）")
    p.add_argument("--tenant", metavar="ID",
                   help="租户编号（token 用）：只在标准输出打印一个绑定这个租户的令牌，铸造密钥从客户端的 token_env 读")
    p.set_defaults(func=cmd_tenants)

    p = sub.add_parser("core", help="核心记忆：看今天放在前面的记忆，手动加入、去掉（输出只有 show 会显示记忆正文）")
    csub = p.add_subparsers(dest="action", required=True)

    def core_parser(name, help_text, refs=True):
        s = csub.add_parser(name, help=help_text)
        s.add_argument("--config", required=True, metavar="FILE", help="TOML 配置文件")
        if refs:
            s.add_argument("store", metavar="STORE", help="共享存储的名字（主人级、记录字段、能列出记录的存储）")
            s.add_argument("refs", nargs="+", metavar="REF", help="记忆的地址")
        s.set_defaults(func=cmd_core)

    core_parser("show", "今天的核心记忆（顺序、来源、日期、前 60 个字）、放不下的、去掉的、字数和预算", refs=False)
    core_parser("add", "手动加入：排在规则选出的前面，优先于规则")
    core_parser("remove", "手动去掉：一定不会被选中")
    core_parser("clear", "清掉这些记忆上的手动标记")

    p = sub.add_parser("memories", help="看、搜索、导出、改线索、标记被取代、删除存储里的记忆"
                                        "（输出里只有 show、export 和 list --show-text 会带记忆正文）")
    msub = p.add_subparsers(dest="action", required=True)

    def memories_parser(name, help_text):
        s = msub.add_parser(name, help=help_text)
        s.add_argument("--config", required=True, metavar="FILE", help="TOML 配置文件")
        s.set_defaults(func=cmd_memories)
        return s

    store_help = "共享存储的名字，或 提供方:租户编号"
    s = memories_parser("list", "一条一行：存储、地址、日期、字数、线索条数；最后一行是总数")
    s.add_argument("--store", metavar="STORE", help="只看这个存储（" + store_help + "）；不写就是每个共享存储")
    s.add_argument("--query", metavar="TEXT", help="只留正文或某条线索里有这段字的记忆（不分大小写，1 到 200 个字符）")
    s.add_argument("--limit", metavar="N",
                   help="最多显示几条，1 到 %d（默认 %d）" % (MEMORIES_MAX_LIMIT, MANAGE_DEFAULT_LIMIT))
    s.add_argument("--offset", metavar="N", help="跳过前几条（默认 0）")
    s.add_argument("--show-text", action="store_true", help="每行后面加上正文的前 60 个字（默认不显示）")
    s = memories_parser("show", "一条记忆的地址、日期、字段、线索和整段正文")
    s.add_argument("store", metavar="STORE", help=store_help)
    s.add_argument("ref", metavar="REF", help="记忆的地址")
    s = memories_parser("export", "导出成 JSON Lines（UTF-8，一行一条，含正文）")
    s.add_argument("--out", required=True, metavar="FILE", help="写到这个文件；已经有就拒绝，除非加 --force")
    s.add_argument("--store", metavar="STORE",
                   help="只导出这个存储（" + store_help + "）；不写就是每个能列出记录的共享存储")
    s.add_argument("--force", action="store_true", help="覆盖已有的文件")
    s = memories_parser("cues", "换掉或清掉一条记忆的召回线索")
    s.add_argument("store", metavar="STORE", help=store_help)
    s.add_argument("ref", metavar="REF", help="记忆的地址")
    what = s.add_mutually_exclusive_group(required=True)
    what.add_argument("--set", nargs="+", metavar="CUE", help="新的线索（1 到 6 条，每条 1 到 60 个字）")
    what.add_argument("--clear", action="store_true", help="清掉所有线索")
    s = memories_parser("replaced",
                        "把一条记忆标记为被另一条取代（召回时新的排在它前面），或去掉标记；正文不改、什么都不删")
    s.add_argument("store", metavar="STORE", help=store_help)
    s.add_argument("ref", metavar="REF", help="被取代的那条记忆的地址")
    what = s.add_mutually_exclusive_group(required=True)
    what.add_argument("--by", metavar="REF", help="取代它的那条记忆的地址（要在同一个存储里）")
    what.add_argument("--clear", action="store_true", help="去掉标记")
    s = memories_parser("delete", "删除这些记忆（没有 --yes 什么都不删）；forgetting 管着的存储会先存档")
    s.add_argument("store", metavar="STORE", help=store_help)
    s.add_argument("refs", nargs="+", metavar="REF", help="记忆的地址")
    s.add_argument("--yes", action="store_true", help="确认删除")

    p = sub.add_parser("restamp", help="给存储里的记忆重新打上配置里声明的受众（输出只有数字）")
    p.add_argument("--config", required=True, metavar="FILE", help="TOML 配置文件")
    p.add_argument("--store", required=True, metavar="NAME", help="共享存储的名字；加 --tenant 时是租户来源的名字")
    p.add_argument("--tenant", metavar="ID", help="租户编号：改这个租户自己的存储")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--missing", action="store_true", help="只给没有受众的记忆打上")
    mode.add_argument("--all", action="store_true", help="给每一条记忆都打上（有意放宽或收窄整个存储）")
    p.set_defaults(func=cmd_restamp)

    p = sub.add_parser("forget", help="遗忘曲线：查看状态、清理、存档、恢复、钉住"
                                      "（输出只有数字和地址，不显示记忆正文）")
    fsub = p.add_subparsers(dest="action", required=True)

    def forget_parser(name, help_text):
        s = fsub.add_parser(name, help=help_text)
        s.add_argument("--config", required=True, metavar="FILE", help="TOML 配置文件")
        s.set_defaults(func=cmd_forget)
        return s

    forget_parser("status", "每个存储的条数（钉住、正常、降权、到期）、存档大小、线和半衰期")
    s = forget_parser("sweep", "清理一次：到期的先存档再删除")
    s.add_argument("--dry-run", action="store_true", help="只算条数，哪里都不改")
    s.add_argument("--force", action="store_true",
                   help="这一次不受每次清理的条数上限（max_forget_fraction、max_forget_min）限制；网关的定时清理从不这样")
    s = forget_parser("archive", "列出存档里的记忆（存储、地址、遗忘日期、到期日期、用过几次）")
    s.add_argument("--store", metavar="KEY", help="只看这个存储（共享存储的名字，或 提供方:租户编号）")
    s.add_argument("--show-text", action="store_true", help="同时显示记忆正文（默认不显示）")
    s = forget_parser("restore", "把存档里的一条写回原来的存储和地址")
    s.add_argument("store", metavar="STORE", help="共享存储的名字，或 提供方:租户编号")
    s.add_argument("ref", metavar="REF", help="记忆的地址")
    s = forget_parser("pin", "钉住：这些记忆永远不降权、不遗忘")
    s.add_argument("store", metavar="STORE", help="共享存储的名字，或 提供方:租户编号")
    s.add_argument("refs", nargs="+", metavar="REF", help="记忆的地址")
    s = forget_parser("unpin", "取消手动钉住")
    s.add_argument("store", metavar="STORE", help="共享存储的名字，或 提供方:租户编号")
    s.add_argument("refs", nargs="+", metavar="REF", help="记忆的地址")
    s = forget_parser("explain", "账本记着这条记忆什么、两个保持率各多少、什么时候越过降权线、最早什么时候可以被删")
    s.add_argument("store", metavar="STORE", help="共享存储的名字，或 提供方:租户编号")
    s.add_argument("ref", metavar="REF", help="记忆的地址")
    return parser


def _lenient_output():
    """Let a message that the console cannot write come out with replacement marks.

    The messages are Chinese. On a console or a pipe in another encoding (cp1252 on a Windows set to a
    Western language) print() raised UnicodeEncodeError, and a command that had done its work ended in
    a traceback with exit code 1. The encoding itself is left alone: setting PYTHONUTF8=1 is the way to
    get readable text there. Streams that cannot be reconfigured (a test's StringIO) are left as they are.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]  # a TextIOWrapper, or a test's stand-in
        except (AttributeError, ValueError, OSError):
            pass


def main(argv=None):
    _lenient_output()
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as error:
        print("配置有问题：%s" % error)
        return 1


if __name__ == "__main__":
    sys.exit(main())
