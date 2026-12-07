"""The small data shapes that pieces hand to each other. Standard library only."""
import collections.abc
import datetime
import re
import unicodedata
from dataclasses import dataclass, field

TENANT_STORE = "@tenant"
# How a tenant client's tenant is known: named in each request body, or carried by the token itself.
TENANT_BINDINGS = ("request", "token")
# Who may see a store's content or a client's output, narrowest first: the order is the width.
AUDIENCES = ("owner", "group", "public")
# The facts a memory may carry beside its text and date; each a short string, all optional. The last one,
# `superseded_by`, is the ref of the memory that replaced this one (a mark made after the fact, never a request field).
FIELDS = ("speaker", "about", "channel", "audience", "origin", "event_date", "kind", "mood", "superseded_by")
MAX_FIELD = 128  # characters in one field value
# Where a memory came from, as the host says it (a record of what was claimed, never a grant of anything),
# and what sort of fact it is. A request may carry these two, and the channel, event_date and audience.
ORIGINS = ("said", "tool", "curated", "derived")
KINDS = ("identity", "preference", "event", "plan", "entity")
# The mood of the owner a memory is for (at most one): it is worth recalling when the owner is in that mood. The
# gateway never guesses a mood; the writer names the memory's and the recall request names the owner's.
MOODS = ("sad", "angry", "anxious", "tired", "lonely", "happy")
DEFAULT_ORIGINS = ("said", "tool")  # the origins a client may write unless its policy says otherwise

# Who is speaking, as a host reports it: an account "<platform>:<id>" (see identity.py). One definition, used by
# the request checks, the configuration and the identity table alike.
MAX_ACCOUNT_CHARS = 64
PLATFORM = re.compile(r"[a-z0-9][a-z0-9_.-]{0,31}")
PERSON = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")  # a name the operator gives someone in the identity table
RESERVED_PEOPLE = ("self", "anon")  # "self" speaks for the assistant, "anon" marks an account nobody listed


def valid_platform(value):
    """True when `value` is a platform name: [a-z0-9][a-z0-9_.-]{0,31}."""
    return isinstance(value, str) and PLATFORM.fullmatch(value) is not None


def valid_person(value):
    """True when `value` can name a person: [a-z0-9][a-z0-9_-]{0,31}, and is not reserved."""
    return isinstance(value, str) and PERSON.fullmatch(value) is not None and value not in RESERVED_PEOPLE


def valid_account(value):
    """True when `value` is an account: a platform, ":", then an id of at least one character without
    whitespace or control characters; at most MAX_ACCOUNT_CHARS characters in all."""
    if not isinstance(value, str) or len(value) > MAX_ACCOUNT_CHARS:
        return False
    platform, colon, ident = value.partition(":")
    if not colon or not ident or PLATFORM.fullmatch(platform) is None:
        return False
    return not any(ch.isspace() or unicodedata.category(ch) == "Cc" for ch in ident)


def platform_of(account):
    """The platform part of an account (the text before the first ":")."""
    return account.partition(":")[0]


# The optional keys of a message in a remember request that become record fields of the memory. One rule
# for each, used by the gateway (gateway.validate) and by the clients, so that they cannot disagree.
REQUEST_FIELDS = ("channel", "origin", "event_date", "kind", "audience", "mood")
_CHANNEL = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,63}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def valid_channel(value):
    """True when `value` is a channel name: lower-case letters, digits and _ . : -, at most 64 characters."""
    return isinstance(value, str) and _CHANNEL.fullmatch(value) is not None


def valid_event_date(value):
    """True when `value` is a real calendar date written YYYY-MM-DD and nothing else."""
    if not isinstance(value, str) or _DATE.fullmatch(value) is None:
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def memory_day(date, fields):
    """The day a memory belongs to, "YYYY-MM-DD", or None: its `event_date` field when that is a real date, else its
    `date` when that is one (both strictly YYYY-MM-DD). A memory with neither has no day. One rule for the stores'
    `dated()` and for the `date_range` recall stage."""
    event = fields.get("event_date") if isinstance(fields, collections.abc.Mapping) else None
    if valid_event_date(event):
        return event
    return date if valid_event_date(date) else None


def valid_mood(value):
    """True when `value` is one of MOODS."""
    return isinstance(value, str) and value in MOODS


def valid_request_field(key, value):
    """True when `value` is a valid value of the request key `key` (one of REQUEST_FIELDS)."""
    if key == "channel":
        return valid_channel(value)
    if key == "event_date":
        return valid_event_date(value)
    choices = {"origin": ORIGINS, "kind": KINDS, "audience": AUDIENCES, "mood": MOODS}[key]
    return isinstance(value, str) and value in choices


MAX_CUES = 6        # recall cues one memory may carry
MAX_CUE_CHARS = 60  # characters in one cue, after stripping


def clean_cues(value):
    """The recall cues of one memory as a new list, or None when `value` breaks the rules. A cue is a short phrase
    that says when the memory should come to mind. `value` must be a list of 1 to MAX_CUES strings (counted as
    given); each is stripped and then has 1 to MAX_CUE_CHARS characters and no line break; an exact repeat of an
    earlier cue is dropped, the first stays. One definition, used by the gateway, the stores and the clients,
    so that they cannot disagree."""
    if not isinstance(value, list) or not 0 < len(value) <= MAX_CUES:
        return None
    clean = []
    for item in value:
        if not isinstance(item, str):
            return None
        text = item.strip()
        if not 0 < len(text) <= MAX_CUE_CHARS or len(text.splitlines()) != 1:
            return None
        if text not in clean:
            clean.append(text)
    return clean


MAX_HISTORY = 6          # recent turns a recall request may carry
MAX_HISTORY_CHARS = 500  # characters in one turn
HISTORY_ROLES = ("user", "assistant")


def clean_history(value):
    """The "history" of a recall request as a new list of {"role", "content"} dicts, or None when it breaks the
    rules. None (the key absent or null) is no history: []. Otherwise a list of at most MAX_HISTORY items, each an
    object whose "role" is "user" or "assistant" and whose "content" is a string of 1 to MAX_HISTORY_CHARS
    characters that is not blank; other keys of an item are dropped. One definition, used by the gateway and by
    the clients, so that they cannot disagree."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_HISTORY:
        return None
    clean = []
    for item in value:
        if not isinstance(item, dict):
            return None
        role, content = item.get("role"), item.get("content")
        if not isinstance(role, str) or role not in HISTORY_ROLES:
            return None
        if not isinstance(content, str) or not content.strip() or len(content) > MAX_HISTORY_CHARS:
            return None
        clean.append({"role": role, "content": content})
    return clean


MANAGE_QUERY_CHARS = 200     # characters in the search text of POST /v1/memories/list, after trimming
MANAGE_MAX_OFFSET = 1000000  # the largest "offset" of that route
MANAGE_DEFAULT_LIMIT = 20    # its default page size
MANAGE_MAX_LIMIT = 50        # and the largest
MANAGE_SOURCE_CHARS = 128    # characters in a store name ("source") of the management routes
MANAGE_ID_CHARS = 512        # characters in a memory's "id" there


def clean_manage_query(value):
    """The search text of the memory list: `value` trimmed, or None when it is not a string of 1 to
    MANAGE_QUERY_CHARS characters after trimming. (A caller that has no query does not call this.) One definition,
    used by the gateway and by the clients, so that they cannot disagree."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 0 < len(text) <= MANAGE_QUERY_CHARS else None


def valid_manage_offset(value):
    """True for an integer (a bool is not one) from 0 to MANAGE_MAX_OFFSET."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MANAGE_MAX_OFFSET


def valid_manage_limit(value):
    """True for an integer (a bool is not one) from 1 to MANAGE_MAX_LIMIT."""
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MANAGE_MAX_LIMIT


def valid_manage_source(value):
    """True for a non-empty string of at most MANAGE_SOURCE_CHARS characters (the limit of "used")."""
    return isinstance(value, str) and 0 < len(value) <= MANAGE_SOURCE_CHARS


def valid_manage_id(value):
    """True for a non-empty string of at most MANAGE_ID_CHARS characters (the limit of "used")."""
    return isinstance(value, str) and 0 < len(value) <= MANAGE_ID_CHARS


MARK_FIELD = "superseded_by"  # the field that says a newer memory replaced this one
MAX_REPLACES = 3         # quotes one message may carry in "replaces"
MAX_REPLACE_CHARS = 500  # characters in one quote, after stripping


def clean_replaces(value):
    """The "replaces" of a message as a new list of stripped quotes, or None when it breaks the rules. A single
    string counts as a list of one; otherwise a list of 1 to MAX_REPLACES strings, each of 1 to MAX_REPLACE_CHARS
    characters after stripping. An exact repeat of an earlier quote is dropped. One definition, used by the gateway
    and by the clients, so that they cannot disagree."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not 0 < len(value) <= MAX_REPLACES:
        return None
    clean = []
    for item in value:
        if not isinstance(item, str):
            return None
        text = item.strip()
        if not 0 < len(text) <= MAX_REPLACE_CHARS:
            return None
        if text not in clean:
            clean.append(text)
    return clean


def clean_fields(fields):
    """The fields of one memory as a new dict, or ValueError.

    None or an empty mapping gives {}. Entries whose value is None are dropped. A key that is not in
    FIELDS, or a value that is not a non-empty string of at most MAX_FIELD characters, raises ValueError
    naming the key. Stores keep what they are given; what a value may be is the gateway's rule.
    """
    if not fields:
        return {}
    if not isinstance(fields, collections.abc.Mapping):
        raise ValueError("fields must be a mapping")
    out = {}
    for key, value in fields.items():
        if key not in FIELDS:
            raise ValueError("unknown field: %r" % (key,))
        if value is None:
            continue
        if not isinstance(value, str) or not value or len(value) > MAX_FIELD:
            raise ValueError("field %s must be a non-empty string of at most %d characters" % (key, MAX_FIELD))
        out[key] = value
    return out


@dataclass
class Hit:
    """One search result from a backend.

    `ref` identifies the memory inside its backend (a URI, a row id); `score` is a
    similarity in 0..1, higher is better; `text` may be empty when the backend only
    returns it through read(); `date` is "YYYY-MM-DD" when the backend knows when the
    memory is from; `meta` is anything the backend wants the recall stages to see
    (where the memory came from, who said it). It is copied into Candidate.meta and
    never returned to clients. `fields` holds the memory's recorded facts (see FIELDS), only the ones
    that are set; {} for a memory without any and for a backend that keeps none.
    """
    ref: str
    score: float
    text: str = ""
    date: str | None = None
    meta: dict = field(default_factory=dict)
    fields: dict = field(default_factory=dict)


@dataclass
class Candidate:
    """A hit on its way through the recall stages. Stages may change score, text and meta.
    `fields` is a copy of the hit's recorded facts (see FIELDS). `excerpt` is None while `text` is the whole
    memory; the `budget` stage sets it to {"start", "end", "of"} when it cut `text` down to a piece of a memory
    longer than the whole budget (offsets and length count characters of the text the earlier stages left)."""
    score: float
    source: str
    store: object
    ref: str
    text: str = ""
    date: str | None = None
    meta: dict = field(default_factory=dict)
    fields: dict = field(default_factory=dict)
    excerpt: dict | None = None

    def as_item(self):
        # "id" is the memory's ref in its store: opaque to clients, stable for one memory.
        item = {"id": self.ref, "source": self.source, "text": self.text, "score": self.score}
        if self.date:
            item["date"] = self.date
        if self.excerpt:
            item["excerpt"] = dict(self.excerpt)
        return item


@dataclass(frozen=True)
class ClientPolicy:
    """What one token may do.

    recall      the stores it may search, in this order: names of shared stores, and
                "@tenant" for the tenant's own store. None means it may not recall at all;
                an empty tuple means "may ask, searches nothing" (useful before a store exists).
    write       name of the store its writes go to, "@tenant" for the tenant's own store,
                None when it may not write.
    tenants     name of a tenants provider: every request is then for one tenant. The
                tenant's own store is only searched when "@tenant" is in recall.
    tenant_binding  how a tenant client's tenant is known. "request" (default): every request
                carries tenant_id, asserted by whoever holds the one shared token. "token": the
                configured secret only mints tokens, each bound to one tenant by an HMAC; a request
                is for the tenant its token names (tenant_id may be left out or repeated, never
                changed). Only valid with tenants.
    tenant_token_generation  part of every minted token of a "token" client: raising it
                invalidates all of them at once.
    public      True when what it reads or writes is shown to other people: the public
                redactor is used instead of the private one.
    daily_writes  writes allowed per day (per tenant for a tenant client); None is no cap.
    daily_writes_total  writes allowed per day for the whole client, all tenants together;
                None is no cap.
    rate_limit  requests per minute (per tenant for a tenant client).
    rate_limit_total  requests per minute for the whole client, all tenants together;
                None means 10 x rate_limit. Only used for a tenant client: rotating tenant
                ids cannot go around it.
    pin_writes  True when what this client writes is pinned: the forgetting curve never forgets it.
    audience    who sees what this client shows: "owner", "group" or "public" (see AUDIENCES). None
                means "not declared": see reach. A client may only recall from stores at least as
                wide as its audience.
    explain     True when this client may ask for an explained recall (POST /v1/explain): the
                candidates a recall left out, with their scores and the step that removed them.
                Off by default; only for owner-level clients.
    origins     the origins (see ORIGINS) a message this client writes may name; a message naming
                another one is refused (403). Default ("said", "tool"). An origin is a record of what the
                host says, nothing more: nothing is granted because of it.
    fields      the record fields (see FIELDS) added to every item this client recalls, "fields": {...},
                for the ones the memory has. Empty by default: items carry no fields. A client whose
                audience is not "owner" may not list "speaker" or "about".
    platforms   the platforms (the part of an account before ":") whose accounts this client may name as the
                speaker or subject of a message, or as the speaker of a recall. Empty by default: it can name
                none. Needs an identity table (see identity.py).
    only_for    names of people in the identity table: when set, every request this client makes is on behalf
                of one of them (every user message, every recall names a speaker who is one of them).
    standing    True when this client may fetch the core memories (POST /v1/standing): a few of the owner's
                memories a host always puts in front of the chat model. Off by default. Only for an
                owner-level client of a gateway that has a [standing] section and an identity table, and
                that lists platforms; a request whose speaker is not the owner gets no core memories.
    standing_edit  True when this client may also add and remove core memories by hand
                (POST /v1/standing/core). Off by default; needs standing.
    manage      True when this client may let the owner in person look through, search and export the stored
                memories, change the recall cues of one and mark one as replaced by another (POST /v1/memories/list,
                /get, /cues, /replaced). Off by default. Only for an owner-level client of a gateway that has an
                identity table, and that lists platforms.
    replace     True when a message this client writes may carry "replaces" (quotes of stored memories the new one
                makes out of date): the gateway then marks the best match of each quote in the write store as
                replaced by the new memory (the field `superseded_by`). Off by default: the key is dropped and the
                write goes on as before. It only takes effect when the write store offers set_fields and find and
                keeps record fields. Such a client can hide a memory of its write store that it can see, nothing more.
    """
    name: str
    recall: tuple | None = None
    write: str | None = None
    tenants: str | None = None
    public: bool = False
    daily_writes: int | None = None
    rate_limit: int = 60
    pin_writes: bool = False
    daily_writes_total: int | None = None
    rate_limit_total: int | None = None
    tenant_binding: str = "request"
    tenant_token_generation: int = 1
    audience: str | None = None
    explain: bool = False
    origins: tuple = DEFAULT_ORIGINS
    fields: tuple = ()
    standing: bool = False
    standing_edit: bool = False
    manage: bool = False
    replace: bool = False
    platforms: tuple = ()
    only_for: tuple = ()

    @property
    def reach(self):
        """The resolved audience: the declared one, else owner for a private client, group for a
        public tenant client and public for any other public client."""
        if self.audience is not None:
            return self.audience
        if not self.public:
            return "owner"
        return "group" if self.tenants is not None else "public"

    @property
    def token_bound(self):
        """True when this client's tokens are minted per tenant and carry their tenant."""
        return self.tenants is not None and self.tenant_binding == "token"

    @property
    def can_recall(self):
        return self.recall is not None

    @property
    def can_write(self):
        return self.write is not None

    @property
    def total_rate_limit(self):
        return self.rate_limit_total if self.rate_limit_total is not None else self.rate_limit * 10
