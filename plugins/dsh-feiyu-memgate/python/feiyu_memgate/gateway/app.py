"""The gateway: the one place that holds backend keys and decides who may read or write what.

It can be used in two ways: behind the HTTP server (gateway/server.py), or in the
same process, by calling admit(), recall() and remember() directly. Either way a
caller is a named client with a ClientPolicy (plus, for a client whose tokens are bound
to a tenant, the tenant its token names: see identify()), and every answer is a Reply
(status, body, note) with the HTTP meaning of `status`. recall() and remember() never
raise; an error body is always {"error": <human text>, "code": <stable code>}
(the codes are listed in docs/api.md).

Standard library only.

The parts that need no Gateway live beside it: tokens.py (token floor and the tenant token
format), validate.py (request-body checks and their limits) and policies.py (start-up checks).
Their public names are re-exported here, so this module stays the one place to import from.
"""
import collections
import hmac
import inspect
import sys
import threading
import time
from typing import Any

from .. import registry
from ..backends.base import receipt_ref
from ..core import limits, stages as stages_module, write as write_module
from ..core.pool import POOL_SIZE, Pool
from ..core.recall import (BUSY, OK, RECALL_DEADLINE, MAX_WAIT, RecallContext, StageError, _hits, call, piece_name,
                           recall)
from ..core.tidy import bigram_overlap
from ..core.watch import ExtractionWatch, RecallFailures
from ..errors import WriteRejected
from ..model import (MANAGE_DEFAULT_LIMIT, MARK_FIELD, TENANT_STORE, clean_cues, platform_of, valid_account)
from . import policies
from .fields import Refused, request_fields
# The names below were defined in this module before it was split. They are imported here for
# the callers and tests that still reach them as attributes of gateway.app (re-exports).
from ..errors import ConfigError  # noqa: F401
from ..model import AUDIENCES, TENANT_BINDINGS  # noqa: F401
from .policies import _audience_choices  # noqa: F401
from .tokens import (  # noqa: F401
    MAX_TENANT_ID_BYTES, MAX_TENANT_TOKEN_CHARS, MIN_TOKEN_CHARS, PLACEHOLDER_TOKEN, RANDOM_SECRET_CHARS,
    RANDOM_SECRET_DISTINCT, TENANT_TOKEN_LABEL, TENANT_TOKEN_PREFIX, _B64URL, _MAC_BYTES, _b64, _b64_chars,
    _secret_bytes, _unb64, mint_tenant_token, minting_secret_looks_weak, parse_tenant_token, tenant_token_mac,
    usable_token)
from .validate import (  # noqa: F401
    MAX_CONTEXT_KEYS, MAX_CONTEXT_KEY_CHARS, MAX_CONTEXT_VALUE_CHARS, MAX_MESSAGE_CHARS, MAX_MESSAGES,
    MAX_QUERY_CHARS, MAX_SPEAKER_CHARS, MAX_TIME_CHARS, MAX_TOTAL_CHARS, MAX_USED, MAX_USED_ID_CHARS,
    MAX_USED_SOURCE_CHARS, BadCues, BadReplaces, _BadMessages, _check_shape, _valid_context, _valid_core_marks,
    _valid_history, _valid_manage_id, _valid_manage_limit, _valid_manage_offset, _valid_manage_query,
    _valid_manage_source, _valid_messages, _valid_used)

DEFAULT_LIMIT = 8
MAX_LIMIT = 10
USED_DEADLINE = 3.0
STANDING_DEADLINE = 5.0  # for a whole /v1/standing or /v1/standing/core request
MANAGE_DEADLINE = 5.0  # for a whole /v1/memories/list or /v1/memories/get request
MANAGE_WRITE_DEADLINE = 10.0  # for a whole /v1/memories/cues or /v1/memories/replaced request
MANAGE_TEXT_CHARS = 300  # how much of a memory's text the list shows
COLD_RECALL_DEADLINE = 8.0
COLD_AFTER = 600.0  # a local embedding model is often unloaded after 10 idle minutes
REMEMBER_DEADLINE = 10.0
REPLACE_OVERLAP = 0.8  # how close (character-pair overlap) a stored text has to be to a quote of `replaces`
REPLACE_FIND = 5  # the memories a quote is looked up with
TENANT_PER_TENANT = 2

Reply = collections.namedtuple("Reply", "status body note", defaults=("",))


def error_reply(status, code, text, note=""):
    """An error answer: a human text and a stable code clients match on."""
    return Reply(status, {"error": text, "code": code}, note)


def stderr_log(line):
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def default_stages():
    return [registry.create("recall_stage", name) for name in stages_module.DEFAULT_STAGES]


def default_guards():
    return [registry.create("write_guard", name) for name in write_module.DEFAULT_GUARDS]


def _join(notes):
    """The access-log note of a request: its distinct words, in order, as one token."""
    seen = []
    for word in notes:
        if word and word not in seen:
            seen.append(word)
    return ",".join(seen)


class Gateway:
    """stores    name -> backend (the shared stores)
    clients   name -> ClientPolicy
    tokens    name -> token; a client without a usable token cannot authenticate. For a client
              with tenant_binding = "token" this is its minting secret, which never authenticates
              by itself: only the tokens minted from it do (mint_tenant_token)
    tenants   name -> TenantProvider
    stages    the recall stages, in order (default: the built-in set)
    guards    the write guards, in order (default: redact, daily_cap)
    redactors {"private": fn, "public": fn}: the text cleaner for private and public clients
    audiences   {name: level}: who each store or tenants provider is for, "owner" (default for a
                store), "group" (default for a tenants provider) or "public"; see audience_of
    forgetting  an optional forgetting.Forgetting: ranks older memories lower and, every
                sweep_every_hours hours (0 = never), archives and removes the forgotten ones
    standing    an optional standing.Standing: core memory, a few of the owner's memories a host always puts in
                front of the chat model; the clients with `standing` may fetch them (see policies.check_standing)
    identity    an optional identity provider (feiyu_memgate.identity): with one, a message's speaker and
                about are accounts, resolved to people before any guard or store sees them, and the
                clients' platforms and only_for are enforced; without one, speaker is handled as it was

    Workers: pool_size calls to the stores at once; tenant_pool_total tenant requests in
    flight (default pool_size - 2), tenant_pool_per_tenant per tenant (default 2), and
    the store calls of tenant requests never take the last pool_size - tenant_pool_total
    workers; store_max_inflight calls in flight per store (default pool_size - 2).
    """

    def __init__(self, stores, clients, tokens, *, tenants=None, stages=None, guards=None, redactors=None,
                 clock=time.monotonic, log=stderr_log, recall_deadline=RECALL_DEADLINE,
                 cold_recall_deadline=None, cold_after=COLD_AFTER, remember_deadline=REMEMBER_DEADLINE,
                 pool_size=POOL_SIZE, tenant_pool_total=None, tenant_pool_per_tenant=TENANT_PER_TENANT,
                 store_max_inflight=None, forgetting=None, sweep_every_hours=24, audiences=None, identity=None,
                 standing=None):
        self.stores = dict(stores)
        self.clients = dict(clients)
        self.tenants = dict(tenants or {})
        self.audiences = self._load_audiences(audiences)
        self._check_policies()
        self.identity = identity
        policies.check_identity(self.clients, identity)
        self.standing = standing
        policies.check_standing(self.clients, identity, standing)
        policies.check_manage(self.clients, identity)
        self._tokens, self._minting = self._load_tokens(tokens)
        self.stages = list(stages) if stages is not None else default_stages()
        self.guards = list(guards) if guards is not None else default_guards()
        redactors = dict(redactors or {})
        self.redactors = {
            "private": redactors.get("private") or registry.create("redactor", "secrets"),
            "public": redactors.get("public") or registry.create("redactor", "public"),
        }
        self.pool = Pool(pool_size)
        if tenant_pool_total is None:
            tenant_pool_total = max(pool_size - 2, 1)
        self.tenant_budget = limits.TenantBudget(tenant_pool_total, tenant_pool_per_tenant)
        # Workers a tenant request's store calls always leave to the other clients.
        self.tenant_keep = max(pool_size - tenant_pool_total, 0)
        self.store_slots = limits.StoreSlots(store_max_inflight or max(pool_size - 2, 1))
        self.clock = clock
        self.recall_deadline = recall_deadline
        if cold_recall_deadline is None:
            cold_recall_deadline = max(COLD_RECALL_DEADLINE, recall_deadline)
        self.cold_recall_deadline = cold_recall_deadline
        self.cold_after = cold_after
        self._last_recall = None
        self._recall_lock = threading.Lock()
        self.recall_failures = RecallFailures(clock)
        self.recall_busy = RecallFailures(clock)
        self.writes = ExtractionWatch(clock)
        self.remember_deadline = remember_deadline
        self.limiter = limits.RateLimiter(clock)
        self._log = log
        self.forgetting = forgetting
        self.sweep_every_hours = sweep_every_hours
        self._sweep_halt = threading.Event()
        self._sweep_thread = None
        self._started = []
        self._closed = False
        self._stamp_shared_stores()

    def _load_audiences(self, audiences):
        """name -> level for every store and tenants provider; what was not declared gets its default."""
        levels, self._declared = policies.load_audiences(self.stores, self.tenants, audiences)
        return levels

    def audience_of(self, name):
        """The level of a store or a tenants provider: who its content may be shown to."""
        try:
            return self.audiences[name]
        except KeyError:
            raise KeyError("no store or tenants provider named %r" % name) from None

    def standing_stores(self, policy=None):
        """The names of the shared stores that take part in core memory, in order: with `policy`, those in its
        recall list; without, every store. Only a store whose audience is "owner", that keeps fields and has
        records() and record() takes part (policies.standing_reason); a tenant's store never does."""
        names = self.stores if policy is None else dict.fromkeys(
            name for name in policy.recall or () if name in self.stores)
        return [name for name in names if policies.standing_reason(self.stores[name], self.audiences[name]) is None]

    @staticmethod
    def _stamp(store, level):
        """Give the records of `store` that have no audience the store's `level`, once: the first time a
        store keeps fields and is stamped, its records get `level` and its recall check (record_audience)
        starts. A store without `stamp_audience` is left alone; a stamped one costs a flag test."""
        stamp = getattr(store, "stamp_audience", None)
        if callable(stamp):
            stamp(level)

    def _stamp_shared_stores(self):
        """Stamp every shared store with its declared level, once, when the gateway is built."""
        for name, store in self.stores.items():
            self._stamp(store, self.audiences[name])

    def tenant_store(self, name, tenant_id):
        """The store the tenants provider `name` has for `tenant_id`, stamped with the provider's level
        (see _stamp), or None for an unknown tenant. The provider's cache stays the provider's: nothing
        here is held under a lock."""
        store = self.tenants[name].store(tenant_id)
        if store is not None:
            self._stamp(store, self.audiences[name])
        return store

    def _check_audience(self, where, policy):
        """The two audience rules: a client reads only stores at least as wide as its own audience,
        and a client serving many groups reads no store that belongs to one group."""
        policies.check_audience(where, policy, self.audiences, self._declared)

    def _check_policies(self):
        policies.check_policies(self.stores, self.tenants, self.clients, self.audiences, self._declared)

    @staticmethod
    def _check_explain(where, policy):
        """An explained recall shows what a recall left out, so only a client that recalls and
        shows its answer to no one but the owner may have it."""
        policies.check_explain(where, policy)

    @staticmethod
    def _check_binding(where, policy):
        policies.check_binding(where, policy)

    def _load_tokens(self, tokens):
        """(plain, minting): name -> token bytes of the clients that present their token as it is,
        and name -> minting secret of the tenant-bound clients. Two clients with one secret would be
        indistinguishable, or one could mint the other's tokens: refused, naming both, never the
        value. A configured token may not look like a minted one (TENANT_TOKEN_PREFIX + "."):
        such a string is only ever checked as a minted token, so it could never authenticate.

        A minting secret must pass usable_token(), as the configuration loader requires of every
        token: a gateway built in code gets the same floor, as a ConfigError, because a token's
        holder can guess a weak secret offline."""
        owner: dict[str, str]
        plain, minting, owner = {}, {}, {}
        for name, token in tokens.items():
            if not token or name not in self.clients:
                continue
            if token in owner:
                raise ConfigError("clients %s and %s have the same token: give each client its own"
                                  % tuple(sorted((owner[token], name))))
            if token.startswith(TENANT_TOKEN_PREFIX + "."):
                raise ConfigError("clients.%s: a configured token may not start with \"%s.\", the mark of a "
                                  "minted tenant token" % (name, TENANT_TOKEN_PREFIX))
            try:
                raw = _secret_bytes(token)
            except UnicodeEncodeError:
                raise ConfigError("clients.%s: the token is not valid text" % name) from None
            owner[token] = name
            if self.clients[name].token_bound:
                if not usable_token(token):
                    raise ConfigError("clients.%s: the minting secret is the placeholder or shorter than %d "
                                      "characters" % (name, MIN_TOKEN_CHARS))
                minting[name] = token
            else:
                plain[name] = raw
        return plain, minting

    def weak_minting_secret(self, name):
        """True when the client's minting secret does not look randomly generated
        (minting_secret_looks_weak). Answers yes or no only: the secret and its length never leave
        the gateway."""
        secret = self._minting.get(name)
        return secret is not None and minting_secret_looks_weak(secret)

    # ---------------------------------------------------------------- who is calling

    def identify(self, presented):
        """(client name, tenant id) for a presented token, or None. The tenant id is the one a minted
        tenant token is bound to, None for every other token. A plain token is compared against every
        plain token in constant time; a minting secret is not among them, so presenting one is
        refused like any wrong token. Whatever is presented, the answer is a pair or None, never an
        exception."""
        if not presented or not isinstance(presented, str):
            return None
        if presented.startswith(TENANT_TOKEN_PREFIX + "."):
            return self._identify_bound(presented)
        try:
            given = presented.encode("utf-8", "surrogateescape")
        except UnicodeEncodeError:  # a lone surrogate outside the escape range: no token is spelt so
            return None
        match = None
        for name, token in self._tokens.items():
            if hmac.compare_digest(given, token):
                match = name
        return None if match is None else (match, None)

    def _identify_bound(self, presented):
        """(client name, tenant id) of a minted tenant token, or None. Every tenant-bound client is
        tried and nothing stops early, whichever part is wrong: the answer is the same None for a
        bad structure, a tenant id the provider refuses and a MAC that does not match. The tenant id
        is asked of the client's provider (valid_id) before it can reach a limiter key, a log line
        or a store; computing the MAC over it touches nothing."""
        parsed = parse_tenant_token(presented)
        if parsed is None:
            return None
        tenant_id, mac = parsed
        match = None
        for name, secret in self._minting.items():
            policy = self.clients[name]
            valid = self._valid_tenant_id(policy, tenant_id)
            expected = tenant_token_mac(secret, name, policy.tenants, policy.tenant_token_generation, tenant_id)
            if hmac.compare_digest(mac, expected) and valid:
                match = (name, tenant_id)
        return match

    def _valid_tenant_id(self, policy, tenant_id):
        try:
            return bool(self.tenants[policy.tenants].valid_id(tenant_id))
        except Exception:  # noqa: BLE001 - a provider that raises on an id has not accepted it
            return False

    def authenticate(self, presented):
        """The client name for a presented token, or None. A minted tenant token also names its
        tenant: see identify(), which is what the HTTP server uses."""
        caller = self.identify(presented)
        return None if caller is None else caller[0]

    def has_token(self, name):
        """True when the client can authenticate: it has a usable token, or a minting secret."""
        return name in self._tokens or name in self._minting

    @staticmethod
    def _tenant_rate_key(policy, tenant_id):
        return "%s:%s" % (policy.name, tenant_id)

    def admit(self, name, action, bound_tenant=None):
        """The checks that need no request body: rate limits, then permission.
        `action` is "recall", "used" (both need the right to recall), "explain" (needs that and the
        client's explain setting), "remember", "standing" (needs the client's standing setting), "core" (needs
        its standing_edit setting) or "manage" (needs its manage setting; none of the three needs the right to
        recall); bound_tenant is as for recall(). Returns a
        Reply to refuse, None to go on.

        A tenant-bound client's whole rate limiting happens here, per tenant and in total, because
        its tenant is known before the body is read; a caller that skips admit() (an in-process call
        straight to recall()) is not rate limited, as it is not for the total of any client."""
        policy = self.clients.get(name)
        if policy is None:
            return error_reply(401, "unauthorized", "unauthorized")
        if policy.token_bound != (bound_tenant is not None):
            return error_reply(401, "unauthorized", "unauthorized")
        if policy.token_bound:
            if not isinstance(bound_tenant, str) or not self._valid_tenant_id(policy, bound_tenant):
                return error_reply(400, "bad_tenant", "bad tenant_id")
            # The tenant's own bucket first, the client's total only when that passes: one tenant's
            # refused requests never spend what the client's other tenants share, so a tenant can take
            # at most rate_limit of rate_limit_total. Tenants of a bound client need not trust each other.
            if not self.limiter.allow(self._tenant_rate_key(policy, bound_tenant), policy.rate_limit):
                return error_reply(429, "rate_limited", "rate limited")
            if not self.limiter.allow(name, policy.total_rate_limit):
                return error_reply(429, "rate_limited", "rate limited")
        else:
            # A request-mode tenant client keeps the total first on purpose: its tenant id is still
            # unread and chosen by the caller, and asking per tenant first would let invented ids
            # multiply the budget. The price, documented in docs/security.md: one caller can use up
            # the shared total. A client without tenants has only its own rate_limit.
            limit = policy.total_rate_limit if policy.tenants is not None else policy.rate_limit
            if not self.limiter.allow(name, limit):
                return error_reply(429, "rate_limited", "rate limited")
        if action == "remember":
            allowed = policy.can_write
        elif action == "standing":  # core memory has its own permissions: the right to recall is not enough
            allowed = policy.standing
        elif action == "core":
            allowed = policy.standing_edit
        elif action == "manage":  # the owner's management routes: their own setting, not the right to recall
            allowed = policy.manage
        else:
            allowed = policy.can_recall and (action != "explain" or policy.explain)
        if not allowed:
            return error_reply(403, "forbidden", "forbidden")
        return None

    def _tenant(self, policy, body, bound_tenant=None):
        """(tenant_id, tenant store) for this request ((None, None) without tenants), or a
        Reply to refuse it. For a request-mode client the per-tenant limiter is asked here, before
        the provider, so asking for unknown tenants costs budget too.

        This is the only place a request's tenant is decided. A tenant-bound client's tenant is
        the one its token carries (bound_tenant): the body may leave tenant_id out or repeat it
        exactly; anything else in it is refused before the provider sees it. Its rate limits were
        charged in admit(), its own bucket before the total, and are not charged again here."""
        if policy.tenants is None:
            if "tenant_id" in body:
                return error_reply(400, "bad_tenant", "tenant_id is not allowed for this client")
            return None, None
        if policy.token_bound:
            if "tenant_id" in body:
                asked = body["tenant_id"]
                if not isinstance(asked, str) or asked != bound_tenant:
                    return error_reply(403, "tenant_mismatch", "tenant_id does not match the token", "tenant-mismatch")
            tenant_id = bound_tenant
        else:
            tenant_id = body.get("tenant_id")
        provider = self.tenants[policy.tenants]
        if not isinstance(tenant_id, str) or not provider.valid_id(tenant_id):
            return error_reply(400, "bad_tenant", "bad tenant_id")
        if not policy.token_bound and not self.limiter.allow(
                self._tenant_rate_key(policy, tenant_id), policy.rate_limit):
            return error_reply(429, "rate_limited", "rate limited")
        store = self.tenant_store(policy.tenants, tenant_id)
        if store is None:
            return error_reply(403, "unknown_tenant", "unknown tenant")
        return tenant_id, store

    def _redactor(self, policy):
        return self.redactors["public" if policy.public else "private"]

    def _keep(self, policy):
        return self.tenant_keep if policy.tenants is not None else 0

    def _admit_tenant(self, policy, tenant_id):
        """The budget key of a tenant request once admitted, None for other clients, or
        False when the tenant budget is used up. Keyed by provider and tenant: two clients
        of one provider share the tenant's budget."""
        if policy.tenants is None:
            return None
        key = "%s:%s" % (policy.tenants, tenant_id)
        return key if self.tenant_budget.acquire(key) else False

    def _piece_error(self, client, detail):
        self._log("piece-error client=%s %s" % (client, detail))

    def _guarded(self, method, name, body, bound_tenant):
        """Run method(name, body, bound_tenant); any unexpected error is a 500, logged by type, never raised.

        bound_tenant is the tenant a minted token named (Gateway.identify). A tenant-bound client
        cannot be called without one, and no other client can be called with one: an in-process
        caller that forgets it is refused, not guessed for, and the body never stands in for it."""
        try:
            if name not in self.clients:
                return error_reply(401, "unauthorized", "unauthorized")
            if self.clients[name].token_bound != (bound_tenant is not None):
                return error_reply(401, "unauthorized", "unauthorized")
            if not isinstance(body, dict):
                return error_reply(400, "bad_request", "bad request")
            return method(name, body, bound_tenant)
        except Exception as error:  # noqa: BLE001 - in-process callers must never see an exception
            self._piece_error(name if isinstance(name, str) else "-", "where=%s error=%s" % (
                method.__name__.strip("_"), type(error).__name__))
            return error_reply(500, "internal", "internal error")

    # ---------------------------------------------------------------- recall

    def recall_deadline_now(self):
        """Cold deadline for the first recall or one after cold_after idle seconds, else the usual one.
        Calling it counts as a recall starting."""
        with self._recall_lock:
            now = self.clock()
            cold = self._last_recall is None or now - self._last_recall >= self.cold_after
            self._last_recall = now
        return self.cold_recall_deadline if cold else self.recall_deadline

    def recall(self, name, body, bound_tenant=None):
        """Answer {"query": str, "limit": int, "tenant_id": str, "context": {...}} for the client `name`.
        bound_tenant: the tenant a tenant-bound client's token names (see identify), else None."""
        return self._guarded(self._recall, name, body, bound_tenant)

    def explain(self, name, body, bound_tenant=None):
        """Like recall(), and the answer also says what became of every candidate: "stages" and
        "candidates" (see core.recall.Trace). Only for a client whose policy has explain. It counts
        as no use: the stages' finish() does not run."""
        return self._guarded(self._explain, name, body, bound_tenant)

    def _explain(self, name, body, bound_tenant):
        if not self.clients[name].explain:
            return error_reply(403, "forbidden", "forbidden")
        return self._recall(name, body, bound_tenant, trace=True)

    def _recall(self, name, body, bound_tenant, trace=False):
        policy = self.clients[name]
        if not policy.can_recall:
            return error_reply(403, "forbidden", "forbidden")
        tenant = self._tenant(policy, body, bound_tenant)
        if isinstance(tenant, Reply):
            return tenant
        tenant_id, tenant_store = tenant
        query = body.get("query")
        limit = body.get("limit", DEFAULT_LIMIT)
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
            return error_reply(400, "bad_query", "bad query")
        if isinstance(limit, bool) or not isinstance(limit, int):
            return error_reply(400, "bad_limit", "bad limit")
        context = _valid_context(body.get("context"))
        if context is None:
            return error_reply(400, "bad_context", "bad context")
        history = _valid_history(body.get("history"))
        if history is None:
            return error_reply(400, "bad_history", "bad history")
        person = None
        if self.identity is not None:
            person = self._asker(policy, tenant_id, body)
            if isinstance(person, Reply):
                return person
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            self.recall_busy.record()
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            return self._search(policy, tenant_id, tenant_store, query, max(1, min(limit, MAX_LIMIT)), context,
                                trace, person, history)
        finally:
            if key:
                self.tenant_budget.release(key)

    def _recall_stores(self, policy, tenant_store):
        """source name -> store, in the order of the policy. Rebuilt per request, so only
        this tenant's store is ever used."""
        stores = {}
        for name in policy.recall:
            if name == TENANT_STORE:
                stores[policy.tenants] = tenant_store
            else:
                stores[name] = self.stores[name]
        return stores

    def _search(self, policy, tenant_id, tenant_store, query, limit, context, trace=False, person=None,
                history=()):
        stores = self._recall_stores(policy, tenant_store)
        notes = ["explain"] if trace else []
        deadline_s = self.recall_deadline_now() if stores else self.recall_deadline
        ctx = RecallContext(query, limit, pool=self.pool, clock=self.clock, deadline=self.clock() + deadline_s,
                            public=policy.public, redact=self._redactor(policy), client=policy.name,
                            tenant_id=tenant_id, notes=notes, context=context, log=self._log,
                            tenant_source=policy.tenants if TENANT_STORE in policy.recall else None,
                            slots=self.store_slots, keep=self._keep(policy), audience=policy.reach, trace=trace,
                            show_fields=policy.fields, person=person, history=history)
        try:
            out = recall(stores, self.stages, ctx)
        except StageError:
            self.recall_failures.record()
            return error_reply(503, "stage_error", "stage error", _join(notes))
        note = _join(notes)
        if out["failed"]:
            self.recall_failures.record()
        elif out["busy"]:
            self.recall_busy.record()
        if stores and out["failed"] + out["busy"] >= len(stores):
            # Nothing could be searched: "found nothing" and "could not look" must stay apart.
            if out["failed"] == 0:
                return error_reply(503, "busy", "busy", note)
            return error_reply(503, "unavailable", "unavailable", note)
        return Reply(200, out, note)

    # ---------------------------------------------------------------- used

    def used(self, name, body, bound_tenant=None):
        """Record that the caller's reply relied on memories: {"used": [{"source", "id"}, ...],
        "tenant_id": str} for the client `name`. Replies {"status": "ok", "recorded": n}.
        bound_tenant: as for recall()."""
        return self._guarded(self._used, name, body, bound_tenant)

    def _used(self, name, body, bound_tenant):
        policy = self.clients[name]
        if not policy.can_recall:
            return error_reply(403, "forbidden", "forbidden")
        tenant = self._tenant(policy, body, bound_tenant)
        if isinstance(tenant, Reply):
            return tenant
        tenant_id, _ = tenant
        items = _valid_used(body.get("used"))
        if items is None:
            return error_reply(400, "bad_used", "bad used")
        # Only sources this client may recall from: an unknown source and a forbidden one look alike.
        sources = {policy.tenants if s == TENANT_STORE else s for s in policy.recall}
        if any(source not in sources for source, _ in items):
            return error_reply(403, "forbidden", "forbidden")
        if self.forgetting is None or not items:
            return Reply(200, {"status": "ok", "recorded": 0})
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            recorded = self._record_used(policy, tenant_id, items)
        finally:
            if key:
                self.tenant_budget.release(key)
        return Reply(200, {"status": "ok", "recorded": recorded})

    def _exists(self, store, ref, deadline):
        """True when the store can read this memory. Never raises, never waits past the deadline."""
        outcome, text = call(self.pool, lambda t: store.read(ref, max(deadline - self.clock(), 0.05), t),
                             self.clock, deadline, wait=MAX_WAIT, slots=self.store_slots, store=store)
        return outcome == OK and isinstance(text, str)

    def _record_used(self, policy, tenant_id, items):
        """Record a use for each reported memory that exists. Returns how many. A memory is known
        when the ledger has a row for it or its store can read it: made-up ids record nothing."""
        f = self.forgetting
        by_key: dict[Any, list[Any]] = {}
        for source, ref in dict.fromkeys(items):
            if not f.manages(source):
                continue
            tenant = source == policy.tenants
            by_key.setdefault((f.key(source, tenant_id if tenant else None), source, tenant), []).append(ref)
        deadline = self.clock() + USED_DEADLINE
        recorded = 0
        for (key, source, tenant), refs in by_key.items():
            store = self.tenant_store(source, tenant_id) if tenant else self.stores[source]
            if store is None:
                continue
            known = f.ledger.get_many(key, refs)
            real = [ref for ref in refs if ref in known or self._exists(store, ref, deadline)]
            if real:
                f.record_use(key, [(ref, None) for ref in real], f.now())
                recorded += len(real)
        return recorded

    # ---------------------------------------------------------------- core memory

    def read_core(self, name, body, bound_tenant=None):
        """The core memories for the client `name`: {"speaker": account, "context": {...}, "tenant_id": str}.
        Replies {"day": "YYYY-MM-DD", "core": [{"id", "source", "text", "date"?}, ...]}, plus "stale": true when
        the selection could not be made again today. Only for a client with `standing`, and only the owner in
        person gets anything: any other speaker gets an empty core. bound_tenant: as for recall().

        With "detail": true (needs `standing_edit`, and the speaker must be the owner in person, else 403) the
        answer is the management view instead: see _core_detail()."""
        return self._guarded(self._read_core, name, body, bound_tenant)

    def mark_core(self, name, body, bound_tenant=None):
        """Add, remove or restore core memories by hand: {"speaker": account, "set": [{"source", "id", "mark":
        "add" | "remove" | "none"}, ...]}. Replies {"status": "ok", "changed": n}. Only for a client with
        `standing_edit`, and only when the speaker is the owner in person. All or nothing. bound_tenant: as for
        recall()."""
        return self._guarded(self._mark_core, name, body, bound_tenant)

    def _core_owner(self, policy, tenant_id, body):
        """True when the body's speaker is the owner in person, False when it is anyone else (another person, a
        stand-in code, no speaker), or a Reply to refuse the speaker (see _asker). The identity table is
        what says who the owner is: no table, or one that names no owner, makes everybody else."""
        if self.identity is None:
            return False
        person = self._asker(policy, tenant_id, body)
        if isinstance(person, Reply):
            return person
        owner = self.identity.owner
        return owner is not None and person == owner

    def _core_sources(self, policy):
        """The stores that take part in core memory for this client (standing_stores), checked once more here:
        a shared store only, at the owner level, that keeps fields and lists its records."""
        return [name for name in self.standing_stores(policy)
                if name != TENANT_STORE and policies.standing_reason(self.stores[name], self.audiences[name]) is None]

    def _read_core(self, name, body, bound_tenant):
        policy = self.clients[name]
        if not policy.standing or self.standing is None:
            return error_reply(403, "forbidden", "forbidden")
        tenant = self._tenant(policy, body, bound_tenant)
        if isinstance(tenant, Reply):
            return tenant
        tenant_id, _ = tenant  # a tenant's own store never takes part
        if _valid_context(body.get("context")) is None:
            return error_reply(400, "bad_context", "bad context")
        detail = body.get("detail", False)
        if not isinstance(detail, bool):
            return error_reply(400, "bad_detail", "bad detail")
        if detail and not policy.standing_edit:  # admit() checked `standing` only: the management view needs more
            return error_reply(403, "forbidden", "forbidden")
        owner = self._core_owner(policy, tenant_id, body)
        if isinstance(owner, Reply):
            return owner
        if not owner:
            if detail:  # the management view is never an empty answer for someone else
                return error_reply(403, "forbidden", "forbidden")
            return Reply(200, {"day": self.standing.today(), "core": []}, "core=0")
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            return self._core_detail(policy) if detail else self._core(policy)
        finally:
            if key:
                self.tenant_budget.release(key)

    def _core_scan(self, source, deadline):
        """The records of one store, listed on the worker pool within the deadline; raises when it cannot."""
        store = self.stores[source]
        outcome, listed = call(self.pool, lambda t: list(store.records()), self.clock, deadline,
                               wait=MAX_WAIT, slots=self.store_slots, store=store)
        if outcome != OK:
            raise RuntimeError("a store could not list its records")
        return listed

    def _core_item(self, policy, redact, stores, source, ref, deadline):
        """(item, stored length) for one memory read from its store now, or None when it is not there, cannot be
        read in time, is not visible at the client's level, or is empty after the redactor (which fails closed)."""
        if source not in stores or self.clock() >= deadline:
            return None
        store = self.stores[source]
        outcome, record = call(self.pool, lambda t, store=store, ref=ref: store.record(ref), self.clock, deadline,
                               wait=MAX_WAIT, slots=self.store_slots, store=store)
        if outcome != OK or not isinstance(record, dict):
            return None
        fields = record.get("fields")
        if not stages_module.record_visible(fields if isinstance(fields, dict) else {}, policy.reach):
            return None
        try:
            text = redact(record.get("text"))
        except Exception:  # noqa: BLE001 - a redactor that fails shows nothing (fail closed)
            return None
        if not isinstance(text, str) or not text.strip():
            return None
        item = {"id": ref, "source": source, "text": text}
        if isinstance(record.get("date"), str) and record["date"]:
            item["date"] = record["date"]
        stored = record.get("text")
        return item, len(stored) if isinstance(stored, str) else len(text)

    def _core(self, policy):
        """The answer for the owner: the selection of the day, with every memory read from its store now."""
        stores = self._core_sources(policy)
        deadline = self.clock() + STANDING_DEADLINE
        day, chosen, stale = self.standing.core(stores, self.identity.owner,
                                                lambda source: self._core_scan(source, deadline))
        redact = self._redactor(policy)
        core = []
        for source, ref in chosen:
            found = self._core_item(policy, redact, stores, source, ref, deadline)
            if found is not None:
                core.append(found[0])
        answer: dict[str, Any] = {"day": day, "core": core}
        if stale:
            answer["stale"] = True
        return Reply(200, answer, "core=%d%s" % (len(core), " stale" if stale else ""))

    def _core_detail(self, policy):
        """The management view for the owner (`detail: true`): chooses again now and saves that as the selection
        of the day, then reads every memory the way _core() does. What did not fit and what the owner removed come
        with it, and "rule" ("none" | "identity": whether picking by rule is on); a removed memory that cannot be
        shown has only its id and source. A store that cannot be listed is a 503: no older answer is given here."""
        stores = self._core_sources(policy)
        deadline = self.clock() + STANDING_DEADLINE
        try:
            view = self.standing.detail(stores, self.identity.owner, lambda source: self._core_scan(source, deadline))
        except Exception:  # noqa: BLE001 - whatever stopped the listing, the page must not show a stale answer
            return error_reply(503, "unavailable", "unavailable", "core-detail unavailable")
        redact = self._redactor(policy)
        added = {(source, ref) for source, ref, mark, _ in view["marks"] if mark == "add"}
        core, characters = [], 0
        for source, ref in view["chosen"]:
            found = self._core_item(policy, redact, stores, source, ref, deadline)
            if found is not None:
                core.append(dict(found[0], how="added" if (source, ref) in added else "rule"))
                characters += found[1]
        left_out = [found[0] for found in (self._core_item(policy, redact, stores, source, ref, deadline)
                                           for source, ref in view["left_out"]) if found is not None]
        removed = []
        for source, ref, mark, _ in view["marks"]:
            if mark != "remove":
                continue
            found = self._core_item(policy, redact, stores, source, ref, deadline)
            removed.append(found[0] if found is not None else {"id": ref, "source": source})
        answer = {"day": view["day"], "core": core, "left_out": left_out, "removed": removed,
                  "characters": characters, "budget": self.standing.budget, "rule": view["rule"]}
        return Reply(200, answer, "core=%d left_out=%d removed=%d" % (len(core), len(left_out), len(removed)))

    def _mark_core(self, name, body, bound_tenant):
        policy = self.clients[name]
        if not policy.standing_edit or not policy.standing or self.standing is None:
            return error_reply(403, "forbidden", "forbidden")
        tenant = self._tenant(policy, body, bound_tenant)
        if isinstance(tenant, Reply):
            return tenant
        tenant_id, _ = tenant
        items = _valid_core_marks(body.get("set"))
        if items is None:
            return error_reply(400, "bad_set", "bad set")
        owner = self._core_owner(policy, tenant_id, body)
        if isinstance(owner, Reply):
            return owner
        if not owner:  # nothing is changed on behalf of anyone else
            return error_reply(403, "forbidden", "forbidden")
        stores = self._core_sources(policy)
        if any(source not in stores for source, _, _ in items):
            return error_reply(403, "forbidden", "forbidden")
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            deadline = self.clock() + STANDING_DEADLINE
            marked = {(source, ref) for source, ref, _, _ in self.standing.marks(stores)}
            for source, ref, mark in items:
                # A mark whose memory is gone can still be cleared, or it would stay for good.
                if (mark is None and (source, ref) in marked) or self._exists(self.stores[source], ref, deadline):
                    continue
                return error_reply(404, "unknown_memory", "unknown memory")
            changed = self.standing.mark([(source, ref, mark) for source, ref, mark in items])
        finally:
            if key:
                self.tenant_budget.release(key)
        return Reply(200, {"status": "ok", "changed": changed}, "changed=%d" % changed)

    # ---------------------------------------------------------------- managing memories

    def list_memories(self, name, body, bound_tenant=None):
        """The owner looks through the stored memories: {"speaker": account, "source"?, "query"?, "offset"?,
        "limit"?, "context"?, "tenant_id"?}. Replies {"memories": [...], "total", "offset", "stores": [...]} (see
        docs/api.md). Only for a client with `manage`, and only the owner in person gets an answer (403 for anyone
        else). bound_tenant: as for recall()."""
        return self._guarded(self._list_memories, name, body, bound_tenant)

    def get_memory(self, name, body, bound_tenant=None):
        """One memory whole: {"speaker": account, "source", "id", ...} as for list_memories. Replies
        {"memory": {...}}."""
        return self._guarded(self._get_memory, name, body, bound_tenant)

    def set_memory_cues(self, name, body, bound_tenant=None):
        """Replace the recall cues of one memory: {"speaker": account, "source", "id", "cues": [...]} (an empty list
        removes them), as for list_memories. Replies {"status": "ok", "cues": [the cues now stored]}."""
        return self._guarded(self._set_memory_cues, name, body, bound_tenant)

    def set_memory_replaced(self, name, body, bound_tenant=None):
        """Mark one memory as replaced by another memory of the same store, or take the mark off: {"speaker":
        account, "source", "id", "by": ref | null}, as for list_memories. Replies {"status": "ok", "superseded_by":
        ref | null}. The text of a memory is never changed and nothing is deleted."""
        return self._guarded(self._set_memory_replaced, name, body, bound_tenant)

    def _manage_start(self, policy, body, bound_tenant):
        """(tenant id) for a management request whose client, tenant, context and asker are in order, or the Reply
        that refuses it. Only the owner in person gets on: the asker is judged before any other field is looked at,
        so that nobody else learns anything from the errors. A tenant's own store never takes part."""
        if not policy.manage:
            return error_reply(403, "forbidden", "forbidden")
        tenant = self._tenant(policy, body, bound_tenant)
        if isinstance(tenant, Reply):
            return tenant
        tenant_id, _ = tenant
        if _valid_context(body.get("context")) is None:
            return error_reply(400, "bad_context", "bad context")
        owner = self._core_owner(policy, tenant_id, body)
        if isinstance(owner, Reply):
            return owner
        if not owner:
            return error_reply(403, "forbidden", "forbidden")
        return tenant_id

    def managed_stores(self, policy):
        """The names of the shared stores a client with `manage` is about: the ones it recalls from, then the one it
        writes to, in that order and without repeats (a tenant's own store never takes part). Whether the owner can
        look through each is policies.manage_reason, whether they can change its cues policies.cues_reason."""
        names = (*(policy.recall or ()), policy.write)
        return [n for n in dict.fromkeys(names) if isinstance(n, str) and n != TENANT_STORE and n in self.stores]

    @staticmethod
    def _cues_of(redact, record):
        """The recall cues of a record as the client's redactor leaves them: one that fails or comes out empty is
        left out."""
        out = []
        for cue in record.get("cues") or ():
            if not isinstance(cue, str):
                continue
            try:
                cue = redact(cue)
            except Exception:  # noqa: BLE001 - a redactor that fails shows nothing (fail closed)
                continue
            if isinstance(cue, str) and cue.strip():
                out.append(cue)
        return out

    def _manage_item(self, policy, redact, source, record, whole):
        """The item of one memory for the owner, or None when the redactor fails on its text or leaves nothing of
        it. `whole` gives the whole text, else the first MANAGE_TEXT_CHARS characters (and "cut" when it is
        longer)."""
        stored = record.get("text")
        try:
            text = redact(stored)
        except Exception:  # noqa: BLE001 - a redactor that fails shows nothing (fail closed)
            return None
        if not isinstance(text, str) or not text.strip():
            return None
        item = {"id": record["ref"], "source": source, "text": text if whole else text[:MANAGE_TEXT_CHARS],
                "length": len(stored)}
        if not whole and len(text) > MANAGE_TEXT_CHARS:
            item["cut"] = True
        if isinstance(record.get("date"), str) and record["date"]:
            item["date"] = record["date"]
        fields = record.get("fields")
        if isinstance(fields, dict) and fields:
            item["fields"] = dict(fields)
        cues = self._cues_of(redact, record)
        if cues:
            item["cues"] = cues
        return item

    @staticmethod
    def _usable(record):
        """True for a record dict a store listed that has a ref and a text."""
        return isinstance(record, dict) and isinstance(record.get("ref"), str) and isinstance(record.get("text"), str)

    def _visible(self, policy, record):
        fields = record.get("fields")
        return stages_module.record_visible(fields if isinstance(fields, dict) else {}, policy.reach)

    def _list_memories(self, name, body, bound_tenant):
        policy = self.clients[name]
        tenant_id = self._manage_start(policy, body, bound_tenant)
        if isinstance(tenant_id, Reply):
            return tenant_id
        names = self.managed_stores(policy)
        source, query = body.get("source"), body.get("query")
        if source is not None and (not _valid_manage_source(source) or source not in names):
            return error_reply(400, "bad_source", "bad source")
        if query is not None:
            query = _valid_manage_query(query)
            if query is None:
                return error_reply(400, "bad_query", "bad query")
        offset, limit = body.get("offset"), body.get("limit")
        if offset is not None and not _valid_manage_offset(offset):
            return error_reply(400, "bad_offset", "bad offset")
        if limit is not None and not _valid_manage_limit(limit):
            return error_reply(400, "bad_limit", "bad limit")
        offset = 0 if offset is None else offset
        limit = MANAGE_DEFAULT_LIMIT if limit is None else limit
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            return self._list(policy, names, source, query, offset, limit)
        finally:
            if key:
                self.tenant_budget.release(key)

    def _list(self, policy, names, source, query, offset, limit):
        """The page for the owner: every managed store is listed on the worker pool (the answer says how many
        visible records each holds), the memories of the asked-for store or of all of them are put in order
        (newest date first, none last; then the order of the stores; then id) and the page is cut out. With a
        query only the memories whose redacted text or one of whose redacted cues holds it (casefolded) stay."""
        deadline = self.clock() + MANAGE_DEADLINE
        redact = self._redactor(policy)
        summary: list[dict[str, Any]] = []
        rows: list[tuple[str, int, str, dict[str, Any]]] = []
        failed = asked = 0
        for index, entry in enumerate(names):
            store = self.stores[entry]
            row = {"source": entry, "count": None, "listable": policies.manage_reason(store) is None,
                   "cues": policies.cues_reason(store) in (None, "read_only")}
            summary.append(row)
            if not row["listable"]:
                continue
            wanted = source is None or source == entry
            asked += wanted
            try:
                records = self._core_scan(entry, deadline)
            except RuntimeError:
                failed += wanted
                continue
            visible = [r for r in records if self._usable(r) and self._visible(policy, r)]
            row["count"] = len(visible)
            if wanted:
                rows.extend((r.get("date") if isinstance(r.get("date"), str) else "", index, entry, r)
                            for r in visible)
        if asked and failed >= asked:
            return error_reply(503, "unavailable", "unavailable", "memories unavailable")
        rows.sort(key=lambda r: r[3]["ref"])
        rows.sort(key=lambda r: r[1])
        rows.sort(key=lambda r: r[0], reverse=True)  # stable: equal dates keep the store and id order
        if query is not None:
            needle, kept = query.casefold(), []
            for entry in rows:
                if self.clock() >= deadline:
                    return error_reply(503, "unavailable", "unavailable", "memories unavailable")
                item = self._manage_item(policy, redact, entry[2], entry[3], True)
                if item is not None and (needle in item["text"].casefold()
                                         or any(needle in cue.casefold() for cue in item.get("cues", ()))):
                    kept.append(entry)
            rows = kept
        if self.clock() >= deadline:
            return error_reply(503, "unavailable", "unavailable", "memories unavailable")
        memories = []
        for _date, _index, entry, record in rows[offset:offset + limit]:
            item = self._manage_item(policy, redact, entry, record, False)
            if item is not None:
                memories.append(item)
        answer = {"memories": memories, "total": len(rows), "offset": offset, "stores": summary}
        return Reply(200, answer, "memories=%d total=%d" % (len(memories), len(rows)))

    def _manage_record(self, policy, source, ref, deadline):
        """(record, None) for a memory read from its store now that the client may see, (None, None) when there is
        no such memory or it is not visible at the client's level, or (None, Reply) when the store could not be
        read."""
        store = self.stores[source]
        if not callable(getattr(store, "record", None)):
            return None, None
        outcome, record = call(self.pool, lambda t: store.record(ref), self.clock, deadline, wait=MAX_WAIT,
                               slots=self.store_slots, store=store)
        if outcome == BUSY:
            return None, error_reply(503, "busy", "busy")
        if outcome != OK:
            if isinstance(record, KeyError):
                return None, None
            return None, error_reply(503, "unavailable", "unavailable")
        if not self._usable(record) or not self._visible(policy, record):
            return None, None
        return dict(record, ref=ref), None

    def _memory_target(self, policy, body):
        """((source, ref), None) for the "source" and "id" of a body that name a memory of a store this client
        manages, else (None, the Reply that refuses it)."""
        source, ref = body.get("source"), body.get("id")
        if not _valid_manage_source(source):
            return None, error_reply(400, "bad_source", "bad source")
        if not _valid_manage_id(ref):
            return None, error_reply(400, "bad_id", "bad id")
        return (source, ref), None

    def _get_memory(self, name, body, bound_tenant):
        policy = self.clients[name]
        tenant_id = self._manage_start(policy, body, bound_tenant)
        if isinstance(tenant_id, Reply):
            return tenant_id
        target, refusal = self._memory_target(policy, body)
        if refusal is not None:
            return refusal
        source, ref = target
        if source not in self.managed_stores(policy):
            return error_reply(403, "forbidden", "forbidden")
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            record, refusal = self._manage_record(policy, source, ref, self.clock() + MANAGE_DEADLINE)
        finally:
            if key:
                self.tenant_budget.release(key)
        if refusal is not None:
            return refusal
        item = None if record is None else self._manage_item(policy, self._redactor(policy), source, record, True)
        if item is None:
            return error_reply(404, "unknown_memory", "unknown memory")
        item.pop("source")
        item["source"] = source
        return Reply(200, {"memory": item}, "memory=1")

    def _set_memory_cues(self, name, body, bound_tenant):
        policy = self.clients[name]
        tenant_id = self._manage_start(policy, body, bound_tenant)
        if isinstance(tenant_id, Reply):
            return tenant_id
        target, refusal = self._memory_target(policy, body)
        if refusal is not None:
            return refusal
        source, ref = target
        asked = body.get("cues")
        if not isinstance(asked, list):
            return error_reply(400, "bad_cues", "bad cues")
        cues = [] if not asked else clean_cues(asked)
        if cues is None:
            return error_reply(400, "bad_cues", "bad cues")
        if source not in self.managed_stores(policy):
            return error_reply(403, "forbidden", "forbidden")
        store = self.stores[source]
        if policies.cues_reason(store) is not None:
            return error_reply(409, "unsupported", "unsupported")
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            deadline = self.clock() + MANAGE_WRITE_DEADLINE
            record, refusal = self._manage_record(policy, source, ref, deadline)
            if refusal is not None:
                return refusal
            if record is None:
                return error_reply(404, "unknown_memory", "unknown memory")
            redact = self._redactor(policy)
            cleaned = [shown for shown in (redact(cue) for cue in cues) if isinstance(shown, str) and shown.strip()]
            if cleaned:  # the redactor may have made a cue longer or split it: the stores' own rule decides
                cleaned = clean_cues(cleaned)
                if cleaned is None:
                    return error_reply(400, "bad_cues", "bad cues")
            outcome, result = call(self.pool, lambda t: self._call_set_cues(store, ref, cleaned, deadline, t),
                                   self.clock, deadline, wait=MAX_WAIT, keep=self._keep(policy),
                                   slots=self.store_slots, store=store)
        finally:
            if key:
                self.tenant_budget.release(key)
        if outcome == BUSY:  # never started: nothing reached the store
            return error_reply(503, "busy", "busy")
        if outcome != OK:
            if isinstance(result, PermissionError):
                return error_reply(409, "unsupported", "unsupported")
            if result is not None:  # the exception the store raised (None: it ran out of time)
                self._piece_error(policy.name, "store=%s where=set_cues error=%s" % (source, type(result).__name__))
            return error_reply(502, "backend_unavailable", "memory backend unavailable")
        if not result:  # gone while the cues were being made
            return error_reply(404, "unknown_memory", "unknown memory")
        return Reply(200, {"status": "ok", "cues": list(cleaned)}, "cues=%d" % len(cleaned))

    def _set_memory_replaced(self, name, body, bound_tenant):
        policy = self.clients[name]
        tenant_id = self._manage_start(policy, body, bound_tenant)
        if isinstance(tenant_id, Reply):
            return tenant_id
        target, refusal = self._memory_target(policy, body)
        if refusal is not None:
            return refusal
        source, ref = target
        by = body.get("by", ...)
        if by is not None and (not _valid_manage_id(by) or by == ref):
            return error_reply(400, "bad_id", "bad id")
        if source not in self.managed_stores(policy):
            return error_reply(403, "forbidden", "forbidden")
        store = self.stores[source]
        if policies.replace_reason(store) is not None:
            return error_reply(409, "unsupported", "unsupported")
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            deadline = self.clock() + MANAGE_WRITE_DEADLINE
            for wanted in (ref,) if by is None else (ref, by):  # both memories have to be there, and visible
                record, refusal = self._manage_record(policy, source, wanted, deadline)
                if refusal is not None:
                    return refusal
                if record is None:
                    return error_reply(404, "unknown_memory", "unknown memory")
            outcome, result = call(self.pool, lambda t: self._call_method(store.set_fields, (ref, {MARK_FIELD: by}),
                                                                         deadline, t),
                                   self.clock, deadline, wait=MAX_WAIT, keep=self._keep(policy),
                                   slots=self.store_slots, store=store)
        finally:
            if key:
                self.tenant_budget.release(key)
        if outcome == BUSY:  # never started: nothing reached the store
            return error_reply(503, "busy", "busy")
        if outcome != OK:
            if isinstance(result, PermissionError):
                return error_reply(409, "unsupported", "unsupported")
            if result is not None:  # the exception the store raised (None: it ran out of time)
                self._piece_error(policy.name, "store=%s where=set_fields error=%s" % (source, type(result).__name__))
            return error_reply(502, "backend_unavailable", "memory backend unavailable")
        if not result:  # gone while it was being marked
            return error_reply(404, "unknown_memory", "unknown memory")
        return Reply(200, {"status": "ok", "superseded_by": by}, "replaced=%d" % (by is not None))

    def _call_set_cues(self, store, ref, cues, deadline, ctl):
        """store.set_cues(ref, cues), with the time left and the control object for a store whose method takes them."""
        return self._call_method(store.set_cues, (ref, cues), deadline, ctl)

    def _call_method(self, method, args, deadline, ctl):
        """method(*args), with the time left and the control object for a method that takes them."""
        try:
            names = set(inspect.signature(method).parameters)
        except (TypeError, ValueError):
            names = set()
        extra = {}
        if "timeout" in names:
            extra["timeout"] = max(deadline - self.clock(), 0.05)
        if "ctl" in names:
            extra["ctl"] = ctl
        return method(*args, **extra)

    # ---------------------------------------------------------------- remember

    def remember(self, name, body, bound_tenant=None):
        """Store {"messages": [{"role", "content", "time"?, "speaker"?, "channel"?, "origin"?, "event_date"?,
        "kind"?, "mood"?, "audience"?, "cues"?}], "tenant_id": str, "context": {...}} for the client `name`.
        bound_tenant: as for recall().

        Six of the keys are record fields (gateway/fields.py): a store that keeps fields stores them,
        together with the audience of every record; the guards see them as the message key "fields". "cues"
        (1 to 6 short phrases, 400 bad_cues when they break the rules) stay a message key: the guards clean
        them, and only a store that declares `stores_cues` is given them; for any other they are dropped."""
        return self._guarded(self._remember, name, body, bound_tenant)

    def _remember(self, name, body, bound_tenant):
        policy = self.clients[name]
        if not policy.can_write:
            return error_reply(403, "forbidden", "forbidden")
        tenant = self._tenant(policy, body, bound_tenant)
        if isinstance(tenant, Reply):
            return tenant
        tenant_id, tenant_store = tenant
        try:
            messages = _valid_messages(body.get("messages"), accounts=self.identity is not None)
        except BadCues:
            return error_reply(400, "bad_cues", "bad cues")
        except BadReplaces:
            return error_reply(400, "bad_replaces", "bad replaces")
        if messages is None:
            return error_reply(400, "bad_messages", "bad messages")
        context = _valid_context(body.get("context"))
        if context is None:
            return error_reply(400, "bad_context", "bad context")
        store = tenant_store if policy.write == TENANT_STORE else self.stores[policy.write]
        try:
            messages = request_fields(messages, level=self.audiences[self._write_source(policy)], policy=policy,
                                      context=context, keeps=getattr(store, "stores_fields", False) is True,
                                      keeps_cues=getattr(store, "stores_cues", False) is True,
                                      identity=self.identity, scope=self._scope(policy, tenant_id, policy.write))
        except Refused as refused:
            return error_reply(refused.status, refused.code, refused.text)
        asked = policy.replace and any("replaces" in m for m in messages)  # the answer says how many were marked
        capable = policy.replace and self._can_replace(store)
        if not capable and any("replaces" in m for m in messages):
            messages = [{k: v for k, v in m.items() if k != "replaces"} for m in messages]  # dropped: as before
        key = self._admit_tenant(policy, tenant_id)
        if key is False:
            return error_reply(503, "busy", "busy", "tenant-budget")
        try:
            ctx = write_module.WriteContext(policy, tenant_id, self._redactor(policy), context)
            return self._write(policy, store, messages, ctx, asked)
        finally:
            if key:
                self.tenant_budget.release(key)

    @staticmethod
    def _can_replace(store):
        """True when the write store can take the marks of `replaces`: it keeps record fields and offers find and
        set_fields (and so can say which memory a write made, see receipt_refs)."""
        return policies.replace_write_reason(store) is None

    def _write(self, policy, store, messages, ctx, asked=False):
        done = []  # the guards whose before() completed, for rollback
        guard = None
        try:
            for guard in self.guards:
                messages = guard.before(messages, ctx)
                done.append(guard)
                if not _check_shape(messages):
                    break  # nothing left worth keeping: the later guards have nothing to look at
        except WriteRejected as refused:
            self._rollback(done, ctx)
            if isinstance(refused.status, int) and 400 <= refused.status < 600:
                return error_reply(refused.status, refused.code, refused.error, refused.note)
            return self._guard_failed(policy, guard, "where=before error=bad-status")
        except Exception as error:  # noqa: BLE001 - fail closed: nothing is written
            self._rollback(done, ctx)
            what = "bad-messages" if isinstance(error, _BadMessages) else type(error).__name__
            return self._guard_failed(policy, guard, "where=before error=%s" % what)
        if not messages:
            self._rollback(done, ctx)
            return Reply(200, {"status": "skipped"}, "skipped")
        deadline = self.clock() + self.remember_deadline
        quotes = {i: m["replaces"] for i, m in enumerate(messages) if "replaces" in m}
        if quotes:  # the store gets the messages as it always did: the quotes are for the gateway
            messages = [{k: v for k, v in m.items() if k != "replaces"} for m in messages]
        outcome, result = call(self.pool, lambda t: store.remember(messages, self.remember_deadline, t),
                               self.clock, deadline, wait=min(MAX_WAIT, self.remember_deadline / 4),
                               keep=self._keep(policy), slots=self.store_slots, store=store)
        if outcome != OK:
            self._rollback(done, ctx)
            if outcome == BUSY:  # never started: nothing reached the store
                return error_reply(503, "busy", "busy")
            if result is not None:  # the exception the backend raised (None: it ran out of time)
                self._piece_error(policy.name, "store=%s where=remember error=%s" % (
                    self._write_source(policy), type(result).__name__))
            return error_reply(502, "backend_unavailable", "memory backend unavailable")
        receipt = result
        if receipt is None:
            # The backend looked at it and kept nothing: a result, not a success.
            self._rollback(done, ctx)
            return Reply(200, {"status": "skipped"}, "skipped")
        for guard in done:
            try:
                guard.after(receipt, ctx)
            except Exception as error:  # noqa: BLE001 - the write happened; bookkeeping must not undo it
                self._piece_error(policy.name, "guard-error:%s where=after error=%s" % (
                    piece_name(guard), type(error).__name__))
        on_saved = self._pin_write(policy, store, ctx.tenant_id, receipt)
        if getattr(store, "tracks_writes", False):
            self.writes.track(receipt, store, on_saved)
        answer = {"status": "ok", "receipt": receipt}
        if not asked:
            return Reply(200, answer)
        replaced = self._replace(policy, store, quotes, receipt, deadline)
        answer["replaced"] = replaced
        return Reply(200, answer, "replaced=%d" % replaced)

    def _store_call(self, policy, store, deadline, fn):
        """(ok, result) of fn(ctl) on the worker pool within `deadline`. Never raises; a store that is busy, fails or
        runs out of time is (False, the exception or None)."""
        if self.clock() >= deadline:
            return False, None
        outcome, result = call(self.pool, fn, self.clock, deadline, wait=MAX_WAIT, keep=self._keep(policy),
                               slots=self.store_slots, store=store)
        return outcome == OK, result

    def _replace(self, policy, store, quotes, receipt, deadline):
        """The memories the quotes of `replaces` named, marked as replaced by the memory their message made. Returns
        how many were marked. `quotes` is {index of a message in the write: its quotes}. A message whose new memory
        the store does not report (receipt_refs: not yet, not at all, or under another name) marks nothing. For each
        quote the best match among the five memories the store finds for it is marked: one that is not the new memory,
        is not marked already, is visible to this client, and whose text overlaps the quote by at least
        REPLACE_OVERLAP. A failure or a timeout skips that quote; nothing here ever fails the write, and no log line
        holds a text, a quote or a ref."""
        source = self._write_source(policy)
        ok, refs = self._store_call(policy, store, deadline, lambda t: store.receipt_refs(receipt)
                                    if callable(getattr(store, "receipt_refs", None)) else None)
        if not ok or not isinstance(refs, (list, tuple)):
            return 0
        reported = set(refs)
        marked: set[str] = set()
        for index, asked in quotes.items():
            new = receipt_ref(receipt, index)
            if new not in reported:
                continue
            for quote in asked:
                found = self._best_match(policy, store, quote, new, marked, deadline, source)
                if found is None:
                    continue
                ok, result = self._store_call(policy, store, deadline, lambda t, r=found: self._call_method(
                    store.set_fields, (r, {MARK_FIELD: new}), deadline, t))
                if ok and result is True:
                    marked.add(found)
                elif not ok and isinstance(result, BaseException):
                    self._piece_error(policy.name, "store=%s where=set_fields error=%s" % (
                        source, type(result).__name__))
        return len(marked)

    def _best_match(self, policy, store, quote, new, marked, deadline, source):
        """The ref of the stored memory `quote` names, or None: see _replace."""
        ok, result = self._store_call(policy, store, deadline, lambda t: store.find(
            quote, REPLACE_FIND, max(deadline - self.clock(), 0.05), t))
        hits = _hits(result) if ok else None
        if hits is None:
            if isinstance(result, BaseException) or ok:
                self._piece_error(policy.name, "store=%s where=find error=%s" % (
                    source, type(result).__name__ if isinstance(result, BaseException) else "bad-result"))
            return None
        best, best_overlap = None, 0.0
        for hit in sorted(hits, key=lambda h: -h.score):  # stable: a tie keeps the better-ranked hit
            if hit.ref == new or hit.ref in marked or hit.fields.get(MARK_FIELD) or not hit.text:
                continue
            if not stages_module.record_visible(hit.fields, policy.reach):
                continue
            overlap = bigram_overlap(quote, hit.text)
            if overlap >= REPLACE_OVERLAP and overlap > best_overlap:
                best, best_overlap = hit.ref, overlap
        return best

    def _guard_failed(self, policy, guard, detail):
        note = "guard-error:%s" % piece_name(guard)
        self._piece_error(policy.name, "%s %s" % (note, detail))
        return error_reply(500, "guard_error", "guard error", note)

    def _rollback(self, done, ctx):
        """Undo the guards that let the write through, newest first."""
        for guard in reversed(done):
            rollback = getattr(guard, "rollback", None)
            if rollback is None:
                continue
            try:
                rollback(ctx)
            except Exception as error:  # noqa: BLE001 - one failed rollback must not stop the others
                self._piece_error(ctx.client, "guard-error:%s where=rollback error=%s" % (
                    piece_name(guard), type(error).__name__))

    @staticmethod
    def _write_source(policy):
        return policy.tenants if policy.write == TENANT_STORE else policy.write

    @staticmethod
    def _scope(policy, tenant_id, entry):
        """The scope of the stand-in codes for the store a policy entry names: the store's name, and for the
        tenant's own store the provider's name, ":" and the tenant id."""
        return "%s:%s" % (policy.tenants, tenant_id) if entry == TENANT_STORE else entry

    def _asker(self, policy, tenant_id, body):
        """The resolved speaker of a recall or explain body (None when it names none), or a Reply to refuse
        it. Only with an identity table: the body's "speaker" must be an account of a platform the client
        lists, and a client with only_for must name one of those people. A speaker nobody listed is the
        stand-in code for the store the client writes to, else the first it recalls from ("anon" when there
        is none, or no key)."""
        asked = body.get("speaker")
        if asked is not None and not valid_account(asked):
            return error_reply(400, "bad_speaker", "bad speaker")
        if asked is not None and platform_of(asked) not in policy.platforms:
            return error_reply(403, "forbidden", "forbidden")
        person = None if asked is None else self.identity.resolve(asked)
        if policy.only_for and (person is None or person not in policy.only_for):
            return error_reply(403, "forbidden", "forbidden")
        if asked is None or person is not None:
            return person
        entry = policy.write if policy.can_write else (policy.recall or (None,))[0]
        if entry is None or not self.identity.has_key:
            return "anon"
        return self.identity.code(asked, self._scope(policy, tenant_id, entry))

    def _pin_write(self, policy, store, tenant_id, receipt):
        """Pin what a pin_writes client just wrote. Returns a callback for the write watch
        when the store cannot name the memories yet, else None. Never raises."""
        if self.forgetting is None or not policy.pin_writes:
            return None
        tenant = policy.write == TENANT_STORE
        source = self._write_source(policy)
        if not self.forgetting.manages(source):
            return None
        key = self.forgetting.key(source, tenant_id if tenant else None)
        try:
            if self.forgetting.pin_receipt(key, store, receipt) is not None:
                return None
        except Exception:  # noqa: BLE001 - a failed pin never fails the write
            self._log("pin of a write failed client=%s" % policy.name)
        if not getattr(store, "tracks_writes", False):
            return None
        forgetting = self.forgetting
        return lambda done_receipt, done_store: forgetting.pin_receipt(key, done_store, done_receipt)

    # ---------------------------------------------------------------- forgetting

    def sweep_targets(self):
        """{ledger key: store} of everything the forgetting task looks after: the managed shared
        stores, and every tenant of each managed tenants provider that can list its tenants."""
        targets: dict[Any, Any] = {}
        if self.forgetting is None:
            return targets
        for name, store in self.stores.items():
            if self.forgetting.manages(name):
                targets[self.forgetting.key(name)] = store
        for name, provider in self.tenants.items():
            if not self.forgetting.manages(name) or not callable(getattr(provider, "list", None)):
                continue
            for tenant_id in provider.list():
                store = self.tenant_store(name, tenant_id)
                if store is not None:
                    targets[self.forgetting.key(name, tenant_id)] = store
        return targets

    def sweep(self, dry_run=False):
        """Run the forgetting task now. Returns its report (numbers only), None without forgetting."""
        if self.forgetting is None:
            return None
        return self.forgetting.sweep(self.sweep_targets(), dry_run=dry_run)

    def _sweep_loop(self, interval):
        while not self._sweep_halt.wait(interval):
            try:
                report = self.sweep()
                rows = [v for k, v in report.items() if isinstance(v, dict)]
                self._log("forgetting sweep: stores=%d forgotten=%d held=%d failed=%d purged=%d" % (
                    len(rows), sum(r.get("forgotten", 0) for r in rows), sum(r.get("held", 0) for r in rows),
                    sum(r.get("failed", 0) for r in rows), report.get("purged", 0)))
            except Exception as error:  # noqa: BLE001 - the sweep thread must not die
                self._log("forgetting sweep failed: %s" % type(error).__name__)

    # ---------------------------------------------------------------- health and lifecycle

    def health(self, deep=False):
        """{"status": "ok"}; with deep, also whether each shared store answers and the
        failure counters. Numbers and names only, never content."""
        if not deep:
            return {"status": "ok"}
        return {
            "status": "ok",
            "stores": self._stores_health(),
            "recall_failed_1h": self.recall_failures.count(),
            "recall_busy_1h": self.recall_busy.count(),
            "writes_24h": self.writes.counts(),
        }

    def _stores_health(self, wait=3.0):
        """name -> "ok" | "down" for every shared store, asked at the same time so several
        dead stores do not add up. A store that has not answered within `wait` seconds is down."""
        answers = {}

        def ask(name, store):
            try:
                answers[name] = "ok" if store.health() else "down"
            except Exception:  # noqa: BLE001 - health() should not raise; a store that does is down
                answers[name] = "down"

        threads = [threading.Thread(target=ask, args=item, daemon=True) for item in self.stores.items()]
        for thread in threads:
            thread.start()
        end = time.monotonic() + wait
        for thread in threads:
            thread.join(max(end - time.monotonic(), 0))
        return {name: answers.get(name, "down") for name in self.stores}

    def _pieces(self):
        """(kind, piece) of every piece with a lifecycle, each object once, in start order."""
        seen, out = set(), []
        groups = (("store", self.stores.values()), ("tenants", self.tenants.values()),
                  ("stage", self.stages), ("guard", self.guards),
                  ("identity", [] if self.identity is None else [self.identity]))
        for kind, pieces in groups:
            for piece in pieces:
                if id(piece) not in seen:
                    seen.add(id(piece))
                    out.append((kind, piece))
        return out

    @staticmethod
    def _label(kind, piece):
        return piece_name(piece) if kind in ("stage", "guard") else type(piece).__name__

    def start(self):
        """Start every piece that has start(gateway), then the background watcher of write
        outcomes and, with forgetting, the sweep thread (first sweep after one interval, not
        at start-up). A piece that fails to start stops the start-up (logged by type)."""
        for kind, piece in self._pieces():
            start = getattr(piece, "start", None)
            if not callable(start) or any(p is piece for p in self._started):
                continue
            try:
                start(self)
            except Exception as error:
                self._log("piece-error start %s=%s error=%s" % (kind, self._label(kind, piece), type(error).__name__))
                raise
            self._started.append(piece)
        self.writes.start()
        if self.forgetting is not None and self.sweep_every_hours and self._sweep_thread is None:
            self._sweep_thread = threading.Thread(
                target=self._sweep_loop, args=(self.sweep_every_hours * 3600.0,), name="forgetting-sweep", daemon=True)
            self._sweep_thread.start()

    def close(self):
        """Stop the background threads and close every piece once. A piece that fails to
        close is logged by type and the others are still closed."""
        if self._closed:
            return
        self._closed = True
        self.writes.stop()
        self._sweep_halt.set()
        thread = self._sweep_thread
        if thread is not None:
            thread.join(5)
        pieces = self._pieces()
        for kind, piece in reversed([p for p in pieces if p[0] in ("stage", "guard")]):
            self._close_piece(kind, piece)
        if self.forgetting is not None:
            self.forgetting.close()
        if self.standing is not None:
            self.standing.close()
        self.pool.close()
        for kind, piece in reversed([p for p in pieces if p[0] in ("store", "tenants")]):
            self._close_piece(kind, piece)

    def _close_piece(self, kind, piece):
        close = getattr(piece, "close", None)
        if not callable(close):
            return
        try:
            close()
        except Exception as error:  # noqa: BLE001 - closing is never fatal
            self._log("piece-error close %s=%s error=%s" % (kind, self._label(kind, piece), type(error).__name__))

    def log(self, method, path, status, client, started, note=""):
        ms = int((time.monotonic() - started) * 1000)
        self._log("%s %s %d client=%s %dms%s" % (method, path, status, client or "-", ms, " " + note if note else ""))
