"""Connecting a repository, and starting QA on it, by asking (docs/qa-deploy.md).

"Connect to my Caliber repository", "run QA on acme/app", "pause QA on acme/app". Asked in
words, Quadrahelm does the steps of the QA page itself: it asks GitHub what it may see, finds
the repository that was meant, reads what QA would wait for, and proposes one order with the
most it can spend. Nothing is sent until the operator confirms, and ``QADeployments`` checks
the order again. Where only a person can go on (GitHub's own page, a missing permission, the
commands for fixing), it opens the QA page at that step and says what to press.

This is matched before the language model: it costs nothing, works when no model answers, and
a repository's name isn't sent to a model to find it. Anything it isn't sure is about this
returns None and is answered as before.
"""
from __future__ import annotations

import difflib
import re
import secrets

from .qa_deploy import DeployError, whole_cents

ACTOR = "administrator via Quadrahelm"
WHICH = "Which repository should QA check?"
WAITS_S = 1800
WAITING = 20            # questions kept for one person
ASKED = re.compile(re.escape(WHICH) + r"\s*$")

_JUST_QA = r"(?:q\.?\s?(?:&|and)?\s?a\.?|quality assurance)"
_QA = _JUST_QA + r"(?:\s+(?:agent|reviews?|checks?))?"
_NAME = r"[\w.-]+(?:/[\w.-]+)?(?:\s+[\w.-]+(?:/[\w.-]+)?){0,4}"
# "$5/week" and "5 dollars/week" are amounts, not names.
_FULL = re.compile(r"(?<![\w./$€£-])(?!(?:dollars?|cents?|bucks?)/)[\w-][\w.-]*/[\w.-]*[\w-]")
_FILL = r"(?:(?:my|the|a|an|our|your|this|that|another|new|any|one|some|own|git ?hub|called|named|for|from|in|of)\s+)*"
_REPO = r"(?:git ?hub\s+)?(?:repo(?:sitor(?:y|ies))?s?)\b"
_LINK = r"\b(?:connect|link|hook up|add)(?:\s+(?:up|me|you|yourself|us|it))?(?:\s+(?:to|with))?\s+"
CONNECT = (re.compile(_LINK + _FILL + _REPO + r"\s+(?:called|named)?\s*(?P<name>" + _NAME + ")", re.I),
           re.compile(_LINK + _FILL + r"(?P<name>" + _NAME + r"?)\s+" + _REPO, re.I),
           re.compile(_LINK + _FILL + _REPO, re.I),
           re.compile(_LINK + r"(?:(?:my|the|our)\s+)?git ?hub(?:\s+account)?\b(?!\s+[\w-])", re.I))
# "Connect Caliber" says neither GitHub nor repository, so it counts only for a repository GitHub shares.
# "Add the app to my favourites" is about something else: a bare "add" or "link" never counts.
BARE = re.compile(_LINK.replace("connect|link|hook up|add", "connect|hook up") + _FILL + r"(?P<name>" + _NAME + ")", re.I)
START = re.compile(r"\b(?:run|start|do|begin|deploy|launch|turn on|set up|use|put)\s+(?:doing\s+|running\s+)?(?:the\s+|a\s+|your\s+)?" + _QA
                   + r"\s+(?:on|for|to|in|over)\s+(?P<name>.+)", re.I)
# "Can you get QA running on acme/app?", "have QA check acme/app".
START_TOO = re.compile(r"\b(?:(?:get|want|need|enable|activate|switch on|kick off|trigger|perform)\s+(?:me\s+|to have\s+)?(?:the\s+|a\s+|your\s+)?" + _QA
                       + r"(?:\s+(?:to\s+)?(?:running|run|going|started|start|working|set up|deployed|check|review|look at))?(?:\s+(?:on|for|to|in|over))?"
                       r"|(?:have|let|ask|tell|get)\s+(?:the\s+|your\s+)?" + _JUST_QA + r"\s+(?:to\s+)?(?:run|start|check|review|look at)(?:\s+(?:on|for|in))?)\s+(?P<name>.+)", re.I)
UNSURE = re.compile(r"\b" + _QA + r"\s[^.?!,]{0,30}?" + "(?P<name>" + _FULL.pattern + ")", re.I)
# A question about QA, which the rest of Quadrahelm answers.
ABOUT = re.compile(r"^\s*(?:what|how|which|where|when|show|list|tell me|open)\b", re.I)
START_ANY = re.compile(r"\b(?:run|start|begin|deploy|launch|set up)\s+(?:doing\s+|running\s+)?(?:the\s+|your\s+)?" + _QA + r"\s*(?:please)?[.!?]*$", re.I)
_NUMBERS = {w: str(i) for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_WORD = (r"(?:zero|" + "|".join(_NUMBERS) + r"|(?:thir|four|fif|six|seven|eigh|nine)teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand|dozen)")
# "… on pull request 12 of acme/app": the repository comes after it.
_WHICH_PULLS = re.compile(r"^(?:(?:every|all|each|any|the|its|my|open|new|of|latest|newest|last|most recent)\s+)*(?:#[0-9]+|(?:pull requests?|prs?)(?:\s+(?:number\s+)?(?:#?[0-9]+|" + _WORD + r"(?:[\s-]+" + _WORD + r")*))?)"
                          r"\s+(?:of|in|on|for|from)\s+", re.I)
STATE = re.compile(r"\b(?P<verb>pause|stop|halt|resume|restart|unpause)\s+(?:the\s+)?" + _QA + r"\s+(?:on|for|in)\s+(?P<name>.+)", re.I)
# An order begins the sentence, or follows a polite way in: "yesterday we had to run QA on …" isn't one.
LEAD = re.compile(r"(?:^|[,.;:!?]|\s-+)\s*(?:(?:please|ok(?:ay)?|hey|hi|hello|yes|right|so|now|then|and|also|just|quickly|can|could|would|will|you|we|i|i['’]?(?:d|ll|m)|like|love|"
                  r"want(?:ed)?|wanna|need|have|going|gonna|to|go|ahead|let['’]?s|let|us|me|help|try|how|do|quadra\s?\w*|jarvis)[\s,]+)*$", re.I)
# What QA did or found, not what it should do.
TOLD = re.compile(r"\b(?:had|yesterday|last|was|were|did|if|whether|results?|status|findings?|reports?|found|said|says|passed|failed|finished|costs?)\b", re.I)
# Not an order: told not to, asked about it, or the words of a new task.
NOT_NOW = re.compile(r"\b(?:don['’]?t|do not|never|disconnect|why|(?:can|could|would|did|should)n['’]?t|when (?:did|was|will)|who"
                     r"|rather (?:you |we |it )?(?:not|didn['’]?t)|no need|not to|should (?:i|we|you)|what (?:happens|would happen|if))\b"
                     r"|^\s*(?:a\s+)?new task\b|^\s*(?:did|has|have(?!\s+(?:the\s+|your\s+)?q)|was|were|is|are)\b(?! you able)", re.I)
# Where a name ends and the rest of the sentence begins. A word inside a name ("acme/add-on") doesn't end it.
CUT = re.compile(r"\s*(?:[,;:!?]|\.(?:\s|$)|\s-+\s|#|\$|(?<![\w./-])(?:and|not|then|but|so|if|because|for|instead|rather|please|now|today|right|with|only|just|review|reviews|"
                 r"pull|prs?|every|all|at most|up to|limit|number|except|excluding|skip|without|using|via|through|on|to|are|can|is)(?![\w/-])).*$", re.I | re.S)
_LOOSE = re.compile(r"(?<![\w./-])(?:the|my|our|a|an|this|that|git ?hub|repo(?:sitor(?:y|ies))?s?|projects?|called|named|code|it|them|one)(?![\w/-])", re.I)
# "Pull request four", but not the start of "one hundred" or of "one and two".
_SPELT = re.compile(r"(\b(?:pull requests?|prs?)\s+(?:numbers?\s+)?)(" + "|".join(_NUMBERS) + r")\b(?!(?:[\s,&-]|\b(?:and|or|to)\b)+(?:#?[0-9]|" + _WORD + r"\b)(?!\S*\s*(?:dollars?|cents?|¢)))", re.I)
_MONEY = r"(?!\s*(?:us\s+)?(?:dollars?|cents?|¢)|\.[0-9])"
PULL = re.compile(r"(?:#|\b(?:pull requests?|prs?)\s+(?:numbers?\s+)?#?)([0-9]{1,7})\b(?P<more>(?:\s*(?:,|and|or|&|to|-)+\s*(?:#|prs?\s+)?(?:[0-9]{1,7}|" + _WORD + r")\b" + _MONEY + ")*)", re.I)
# A pull request is meant, and not simply the latest.
SOME_PULL = re.compile(r"\b(?:pull requests?|prs?)\b|#[0-9]|\bnot\s+(?:on\s+)?(?:the\s+)?(?:latest|newest|last|most recent)\b", re.I)
LATEST = re.compile(r"\b(?:the|its|a|an|one|my)\s+(?:(?:latest|newest|last|most recent|single|open)\s+)*(?:pull request|pr)\b(?!\s+(?:number|#|" + _WORD + r"\b))", re.I)
NOT_LATEST = re.compile(r"\bnot\s+(?:on\s+)?(?:the\s+)?(?:latest|newest|last|most recent)\b", re.I)
EVERY = re.compile(r"\b(?:every|all|each|any)\s+(?:of\s+)?(?:the\s+|its\s+|open\s+|new\s+)*(?:pull requests?|prs?)\b|\bevery(?:thing)?\s*[.!?]*$", re.I)
NOT_EVERY = re.compile(r"\b(?:not|never|instead of|rather than)\s+(?:on\s+|for\s+|of\s+)?(?:every|all|each|any)\b(?:\s+(?:of|the|its|open|new|one|single))*(?:\s+(?:pull requests?|prs?)\b)?", re.I)
FIX = re.compile(r"\b(?:and|also|can|may|to|let it)\s+(?:also\s+)?fix\b|\breview and fix\b", re.I)
# An amount is a limit, unless it is about the past: "it cost $7 last time" isn't one.
_SUM = re.compile(r"(?:\$\s?(?:[0-9][0-9,]*(?:\.[0-9]+)?|\.[0-9]+)|(?:[0-9][0-9,]*(?:\.[0-9]+)?|(?<![0-9])\.[0-9]+)\s*(?:(?:us\s+)?dollars?\b|cents?\b|¢))", re.I)
# An amount that isn't read: "fifty cents", "€5", "20 quid".
_UNREAD = re.compile(r"\b(?:" + _WORD + r"|half|an?|few|couple(?: of)?)[\s-]+(?:us\s+)?(?:dollars?|cents?|bucks?)\b|[€£]\s?[0-9]|\b[0-9][0-9.,]*\s*(?:bucks?|euros?|pounds?|quid|pence)\b", re.I)
_PAST = (re.compile(r"\b(?:cost|costs|spent|was|were|wasn['’]?t|weren['’]?t|used|charged|paid)\b[^,.;]{0,30}$", re.I),
         re.compile(r"^[^,.;$]{0,20}\b(?:last (?:time|week|month|night|year)|yesterday|before|previously|already|so far|ago)\b", re.I))
# What follows an amount says what it is for; what stands before it counts only within the same part of the sentence.
_EACH = re.compile(r"^\s*(?:on\s+|for\s+)?(?:each\b(?!\s+week)|apiece\b|(?:/|(?:per|a|an|every|one)\s)\s*(?:open\s+)?(?:pull request|pr)\b)", re.I)
_SAME = r"(?:(?!\b(?:and|but|or|then|with)\b)[^,.;$])"
_WEEKLY = (re.compile(r"\bweekly\b" + _SAME + r"{0,25}$|\b(?:a|per|each|every) week\b(?:(?![0-9])" + _SAME + r"){0,15}$", re.I), re.compile(r"^\s*(?:(?:a|per|each|every|/)\s*week\b|weekly\b)", re.I))
# Words for a limit, whatever amount follows: one that can't be read is asked about, never replaced by the usual one.
LIMITED = re.compile(r"\b(?:at most|up to(?! date\b| speed\b| now\b)|limit(?:ed)?|max(?:imum)?|(?:no|not) more than|less than|budget|cap(?:ped)?|spend(?:ing)?)\b", re.I)
# "At most two each": a limit with no "$" to read it by.
_BARE_LIMIT = re.compile(LIMITED.pattern + r"\s+(?:(?:of|to|at|is)\s+)?(?:[0-9]|" + _WORD + r"\b)", re.I)
# "… but not on pull request 3": QA can't leave one out, so it is never the one proposed.
LEFT_OUT = re.compile(r"\b(?:not|except|excluding|skip(?:ping)?|without|ignor(?:e|ing)|apart from|other than|leav(?:e|ing) out)\b[^.;!?]{0,30}?" + PULL.pattern, re.I)


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _parts(name: str) -> list[str]:
    return [p for p in re.split(r"[^a-z0-9]+", name.lower()) if p]


def _said(name: str | None) -> str:
    """The repository's name alone, out of the words that came with it. A full name is taken as it
    is: "acme/reviews" is a name, though "reviews" alone would end one."""
    name = re.sub(r"^(?:(?:the|my|our|a|an|this|that|git ?hub|repo(?:sitory)?|project|called|named)\s+)+", "", (name or "").strip(), flags=re.I)
    if full := _FULL.match(name):
        return full[0]
    return re.sub(r"\s+", " ", _LOOSE.sub(" ", CUT.sub("", (name or "").strip()))).strip(" .-'\"“”")


def _around(text: str, name: str = "") -> str:
    """The sentence without the repository's name: "acme/everything" doesn't ask for everything, and
    "acme/why" isn't a question."""
    text = _FULL.sub("x/x", text)
    return re.sub(r"(?<![\w./-])" + re.escape(name) + r"(?![\w/-])", "x/x", text, count=1, flags=re.I) if name else text


def _limits(text: str) -> tuple[float | None, float | None]:
    """The limits asked for in dollars, for one pull request and for a week, each None when it
    wasn't said. Raises ValueError on one that can't be read, even beside one that can, and on two
    that differ."""
    found: dict[bool, set] = {False: set(), True: set()}
    for m in _SUM.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        if _PAST[0].search(before) or _PAST[1].search(after):
            continue
        amount = re.search(r"[0-9][0-9,]*(?:\.[0-9]+)?|\.[0-9]+", m[0])[0].replace(",", "")
        cents = bool(re.search(r"cents?|¢", m[0], re.I))
        if len(amount.partition(".")[2]) > (0 if cents else 2):
            raise ValueError("The limit must be in whole cents")
        found[bool(_WEEKLY[1].search(after) or not _EACH.search(after) and _WEEKLY[0].search(before))].add(float(amount) / (100 if cents else 1))
    if max(len(found[False]), len(found[True])) > 1:
        raise ValueError("I heard two different limits")
    past = lambda m: _PAST[0].search(text[:m.start()]) or _PAST[1].search(text[m.end():])  # noqa: E731
    if (any(not past(m) for p in (_UNREAD, _BARE_LIMIT) for m in p.finditer(_SUM.sub(lambda m: "$" * len(m[0]), text)))
            or not found[False] and not found[True] and LIMITED.search(text)):
        raise ValueError("I couldn't read that limit")
    return next(iter(found[False]), None), next(iter(found[True]), None)


def _pull(text: str) -> int | None:
    """The one pull request named, or None for the latest. Raises ValueError when it isn't clear which."""
    numbers = {int(m[1]) for m in PULL.finditer(text)}
    if len(numbers) > 1 or 0 in numbers or any(m["more"] for m in PULL.finditer(text)):
        raise ValueError("QA can take one pull request, or every one")
    if not numbers and (NOT_LATEST.search(text) or SOME_PULL.search(text) and not LATEST.search(text)):
        raise ValueError("I'm not sure which pull request you mean")
    return numbers.pop() if numbers else None


def _sound(name: str) -> str:
    """Roughly how a name sounds, so that "site" finds "sight" and "fish" finds "phish"."""
    key = _plain(name)
    for spelt, sound in (("ough", "o"), ("igh", "i"), ("ph", "f"), ("ck", "k"), ("wh", "w"), ("sch", "sk"), ("qu", "kw"), ("x", "ks")):
        key = key.replace(spelt, sound)
    key = re.sub(r"^(?:kn|gn)", "n", re.sub(r"^wr", "r", re.sub(r"c(?=[eiy])", "s", key))).replace("c", "k").replace("z", "s").replace("y", "i")
    key = re.sub(r"(?<=[^aeiou])e$", "", re.sub(r"ee|ea|ie|ei", "e", re.sub(r"ai|ei", "a", key)))
    return re.sub(r"(.)\1+", r"\1", key)


def _alike(a: str, b: str) -> bool:
    return a == b or len(a) > 2 and _sound(a) == _sound(b) or len(a) > 3 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def find(said: str, repos: list[dict]) -> list[dict]:
    """The repositories ``said`` can mean, by the closest way that fits any: the exact name, then
    the same words, then words that only sound alike ("Calibre"). Never a guess between two."""
    want, words = _plain(said), _parts(said)
    if not want:
        return []
    short = lambda r: r["repository"].split("/", 1)[1]  # noqa: E731
    if "/" in said:
        return [r for r in repos if r["repository"].lower() == said.lower().replace(" ", "")]
    for fits in (lambda r: _plain(short(r)) == want,
                 lambda r: all(w in _parts(short(r)) for w in words),
                 lambda r: words[-1] in _parts(short(r)) and all(w in _parts(r["repository"]) for w in words),
                 lambda r: _alike(want, _plain(short(r))) or all(any(_alike(w, p) for p in _parts(short(r))) for w in words)):
        if hits := [r for r in repos if fits(r)]:
            # Short of the whole name, one that sounds like the whole of it may be what was meant.
            return hits if _plain(short(hits[0])) == want else [r for r in repos if r in hits or _alike(want, _plain(short(r)))]
    return []


def _meant(asked: dict, repos: list[dict]) -> list[dict]:
    """The repositories asked about. After the question which one, the ones it named come first, and an
    owner is enough to tell them apart."""
    named = [r for r in repos if r["repository"].lower() in _FULL.findall(asked.get("among", "").lower())]
    owner = [r for r in named if _plain(r["repository"].split("/", 1)[0]) == _plain(asked["name"])]
    return find(asked["name"], named) or owner or find(asked["name"], repos)


def _and(names: list[str], word: str = "and") -> str:
    return names[0] if len(names) < 2 else ", ".join(names[:-1]) + f" {word} " + names[-1]


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _waiting(jarvis, owner) -> dict:
    """The orders ``owner`` has waiting for the answer to "Which repository should QA check?", each by
    its question's own id, which comes back with the answer: a second tab has its own question.
    They are kept here, whole: the page cuts long messages, and the words may have been a model's."""
    held, now = jarvis.__dict__.setdefault("_qa_waiting", {}), jarvis.clock()
    for who, orders in list(held.items()):
        for question in [q for q, order in list(orders.items()) if now - order["at"] > WAITS_S]:
            orders.pop(question, None)
        if not orders and who != owner:
            held.pop(who, None)
    return held.setdefault(owner, {})


def _clarified(text: str, context: dict, waiting: dict | None) -> dict | None:
    """The answer to "Which repository should QA check?": the order that led to the question goes on,
    with everything it asked for. Pausing stays pausing. An order that is no longer known is asked
    for again, never taken for a start."""
    recent = [t for t in context.get("recent") or [] if isinstance(t, dict) and isinstance(t.get("text"), str)]
    if not recent or recent[-1].get("who") != "it" or not ASKED.search(recent[-1]["text"]) or len(text.split()) > 8:
        return None
    full = _FULL.findall(text)
    name = full[0] if len(full) == 1 else _said(re.sub(r"^\s*(?:let['’]?s\s+(?:do|use|try)|use|try|it['’]?s|check)\s+", "", text, flags=re.I))
    question = recent[-1].get("question")
    order = (waiting or {}).get(question) if isinstance(question, str) else None
    if order is None:
        return {"do": "repeat", "name": name, "sure": False, "among": recent[-1]["text"]}
    return {"do": order["do"], "name": name, "sure": False, "among": order["names"], "order": order["text"],
            "text": f"{_around(text, name)}, {order['text']}", "question": question}


def _order(m, text: str) -> bool:
    return bool(m) and bool(LEAD.search(text[:m.start()]))


def understood(text: str, context: dict, waiting: dict | None = None) -> dict | None:
    """What was asked, or None when it isn't about this. No reads, no guesses. ``text`` comes back
    without the repository's name, so that the name is never read as part of the order."""
    asked = _understood(text, context, waiting)
    if asked is None:
        return None
    if NOT_NOW.search(_around(text)):
        # "Run QA on why": a question, unless a repository has that name.
        if NOT_NOW.search(_around(text, asked["name"])):
            return None
        asked["sure"] = False
    return {"text": _around(text, asked["name"]), **asked}


def _understood(text: str, context: dict, waiting: dict | None) -> dict | None:
    if _order(m := STATE.search(text), text):
        return {"do": "paused" if m["verb"].lower() in ("pause", "stop", "halt") else "on", "name": _said(m["name"])}
    if _order(m := START.search(text), text) or _order(m := START_TOO.search(text), text):
        name = _said(_WHICH_PULLS.sub("", m["name"]))
        return {"do": "start", "name": name} if name else None
    if m := next((m for p in CONNECT for m in p.finditer(text) if "name" in m.groupdict() and _said(m["name"])), None):
        return {"do": "connect", "name": _said(m["name"])}
    if any(p.search(text) for p in CONNECT[2:]):
        return {"do": "connect", "name": ""}
    if _order(START_ANY.search(text), text):
        return {"do": "start", "name": ""}
    if m := BARE.search(text):
        return {"do": "connect", "name": _said(m["name"]), "sure": False}
    if answered := _clarified(text, context, waiting):
        return answered
    # An order for QA on a repository that says neither start nor pause: ask, rather than pay a model to read it.
    if (m := UNSURE.search(text)) and not ABOUT.search(text) and not TOLD.search(_around(text)):
        return {"do": "unsure", "name": m["name"], "sure": False}
    return None


def _refresh(jarvis, qa) -> bool:
    """Ask GitHub again what it shares. False when it didn't answer, so what is known may be old."""
    if hasattr(qa, "shared"):
        return True                          # a customer's own list is read when it is asked for
    try:
        jarvis.missions.sync(ACTOR)
    except Exception:  # noqa: BLE001  what is already known can still do, and the order checks GitHub again
        return False
    return True


def _shared(jarvis, qa) -> list[dict]:
    if hasattr(qa, "shared"):
        return qa.shared()                   # a customer's own, proved by GitHub (runtime/qa_customers.py)
    return [{"repository": repo, "installation": t.installation_id, "private": None}
            for t in jarvis.missions.registry.tenants() if t.active for repo in t.repositories]


def answer(jarvis, text: str, context: dict, can_write: bool, ui, propose, out: dict, qa=None, owner=None) -> dict | None:
    """The reply, or None to let the message go on as before. ``qa`` is a customer's own view of
    QA; without it, the operator's."""
    held = _waiting(jarvis, owner)
    asked = understood(text, context, held)
    if asked is None:
        return None
    qa, sure = qa or getattr(jarvis, "qa_deploy", None), asked.get("sure", True)
    ready = qa is not None and getattr(jarvis, "missions", None) is not None
    if not sure and not (ready and can_write and _meant(asked, _shared(jarvis, qa))):
        return None

    def page(step=0, repository=None):
        ui("qa", step=step, repo=repository)

    def say(reply):
        out["reply"] = reply
        return out

    def which(reply, names=()):
        out["question"] = secrets.token_hex(8)
        while len(held) >= WAITING:
            held.pop(next(iter(held)))
        held[out["question"]] = {"do": asked["do"], "text": asked.get("order", asked["text"]), "names": " ".join(names), "at": jarvis.clock()}
        return say(reply + WHICH)

    if not can_write:
        return say("I'm afraid you need to be signed in as the administrator for me to do that.")
    if customer(qa) and (not ready or jarvis.missions.app is None or qa.channel is None):
        return say("QA isn't available just now. Please try again later.")
    if not ready or jarvis.missions.app is None:
        return say("This host isn't set up to connect GitHub repositories yet: it needs Quadrahelm's GitHub app. "
                   "The guide to setting it up is docs/qa-deploy.md.")
    held.pop(asked.get("question"), None)    # answered: asked again, it is a new question
    try:
        return _go(jarvis, qa, asked, say, page, propose, ui, which)
    except Exception as exc:  # noqa: BLE001
        from .jarvis_missions import MissionsError, TenantError
        page(1)
        known = isinstance(exc, (DeployError, MissionsError, TenantError))
        return say((str(exc).rstrip(".") if known else "GitHub didn't answer just now") + ". Nothing was started.")


def customer(qa) -> bool:
    return bool(getattr(qa, "workspace", ""))


def _go(jarvis, qa, asked, say, page, propose, ui, which):
    from .qa_deploy import LEDGERSLAB_REPOS, MAX_PR_USD, MAX_WEEK_USD, PR_USD, WEEK_USD
    sure = _refresh(jarvis, qa)
    repos = _shared(jarvis, qa)
    hits = _meant(asked, repos)
    if not sure and not hits:
        return say("GitHub didn't answer just now, so I can't tell what it shares with me. Nothing was started. Ask me again in a minute.")
    if not repos:
        page(1)
        return say("GitHub isn't connected yet, and only you can allow it. I've opened the page: press Connect GitHub, "
                   "choose the repositories there, then ask me again.")
    if asked["do"] == "repeat":
        return say("I no longer have the order that was for. Please say it again in full, such as “run QA on” and the repository's full name.")
    if not asked["name"]:
        page(2)
        return which(f"GitHub is connected, and it shares {_count(len(repos), 'repository', 'repositories')} with me. ")
    if not hits:
        page(1)
        return say(f"GitHub doesn't share a repository called {asked['name'][:60]} with me. I've opened the page: press "
                   "Change on GitHub, add it there, then ask me again.")
    if len(hits) > 1:
        page(2)
        names = [r["repository"] for r in hits]
        return which(f"I can see {_and(names, 'and')}. " if len(names) <= 3 and len("".join(names)) < 250 else f"{len(names)} repositories fit that name. ", names)
    repo, iid = hits[0]["repository"], hits[0]["installation"]
    if repo.lower() in LEDGERSLAB_REPOS:
        return say("QA already reviews my own repository, so there's nothing to connect.")
    if qa.channel is None:
        page(2, repo)
        return say(f"{repo} is connected, but this host can't send QA its orders yet. The page lists the "
                   f"{_count(len(qa.missing), 'setting', 'settings')} it still needs.")
    # "Not every pull request" asks for one; "pull request four" is a number like any other.
    text = _SPELT.sub(lambda m: m[1] + _NUMBERS[m[2].lower()], NOT_EVERY.sub(" ", asked["text"]))
    now = qa.records(fresh=True).get(repo.lower())
    now = now if now and now["state"] != "removed" else None
    others = ""
    if customer(qa) and now and not qa.set_up(now):
        from .qa_customers import OTHERS as others

    if asked["do"] == "unsure":
        return say(f"I'm not sure what QA should do. Say “run QA on {repo}”, or “pause QA on {repo}”.")
    if asked["do"] in ("paused", "on"):
        if now is None:
            return say(f"QA isn't deployed on {repo}.")
        if now["state"] == asked["do"]:
            return say(f"QA is already {'paused' if now['state'] == 'paused' else 'running'} on {repo}.")
        if asked["do"] == "on" and (_SUM.search(text) or LIMITED.search(text)):
            return say(f"Resuming keeps the limits it has: QA on {repo} is {_scope(now)}. Say “resume QA on {repo}” for that, or "
                       f"“run QA on every pull request of {repo}” with the limit you want.")
        if asked["do"] == "on" and (why := _stopped(jarvis, qa, ui)):
            return say(why)
        if asked["do"] == "on" and others:
            return say(f"{repo}: {others}")
        return propose({"kind": "qa_state", "repository": repo, "state": asked["do"], "seen": now["issued_at"]},
                       f"This pauses QA on {repo}. A review that is running stops within a minute." if asked["do"] == "paused" else
                       f"This resumes QA on {repo}, {_scope(now)}.")
    if customer(qa) and not qa.may_spend:
        page(2, repo)
        return say(f"{repo} is connected. QA isn't switched on for your account yet, so I can't start it. "
                   "The page is open if you want to look around.")
    if why := _stopped(jarvis, qa, ui):
        return say(why)
    if others:
        return say(f"{repo}: {others}")
    if LEFT_OUT.search(text):
        return say("QA can't leave out a single pull request. It reviews every one, or just the one you name. "
                   f"Say “run QA on pull request” with its number and “of {repo}”.")
    every = bool(EVERY.search(text))
    if FIX.search(text) and customer(qa):
        from .qa_customers import REVIEW_ONLY
        return say(f"{REVIEW_ONLY} Say “run QA on {repo}” to have it reviewed.")
    if FIX.search(text):
        page(2, repo)
        return say(f"{repo} is connected. To fix things as well, QA needs the command that runs your tests, so I've opened "
                   "the page with it chosen. Press Next, then choose Review and fix.")
    try:
        limit, weekly = _limits(text)
    except ValueError as exc:
        return say(f"{exc}, so nothing was started. Say it in dollars, such as “at most $2.50”.")
    try:
        number = None if every else _pull(text)
    except ValueError as exc:
        return say(f"{exc}, so nothing was started. Say “run QA on pull request” with its number, or “run QA on every pull request”, and “of {repo}”.")
    if now and not every and not number:
        # Which pull requests was not said, so the order it has isn't changed, nor started again unasked.
        page()
        paused = now["state"] == "paused"
        return say(f"QA is {'paused' if paused else 'already running'} on {repo}, {_scope(now)}. "
                   + (f"Say “resume QA on {repo}” to go on with that. " if paused else "")
                   + f"For something else, say “run QA on pull request” with its number, or “run QA on every pull request”, and “of {repo}”"
                   + (", with the limit you want." if limit is not None or weekly is not None else "."))
    about = qa.inspect(iid, repo)
    if about["lacks"]["review"]:
        page(2, repo)
        return say(f"{repo} is connected, but QA needs more access on GitHub: {_and(about['lacks']['review'])}. "
                   "I've opened the page: press Allow it on GitHub, then ask me again.")
    base = now["base"] if now else about["base"]
    pulls = [p["number"] for p in about["pulls"] if p["base"] == base]
    if number and number not in pulls:
        return say(f"{repo} has no open pull request {number} that QA can review. It leaves out drafts and forks.")
    if not pulls and not every:
        return say(f"{repo} is connected, and it has no open pull request that QA can review yet. It leaves out drafts and forks. "
                   f"Ask me again when there is one, or say “run QA on every pull request of {repo}” and QA waits for them.")
    only = number if number else None if every else pulls[0]
    usual = min(now["per_pr_usd"], float(PR_USD)) if now else float(PR_USD)
    each = usual if limit is None else limit
    if not 0 < each <= MAX_PR_USD:
        return say(f"The limit for one pull request must be more than $0 and at most {_usd(MAX_PR_USD)}. How much may QA spend?")
    if weekly is not None and not 0 < weekly <= MAX_WEEK_USD:
        return say(f"The limit for a week must be more than $0 and at most {_usd(MAX_WEEK_USD)}. How much may QA spend?")
    each = min(each, weekly or each)
    week = each if only else weekly or min(MAX_WEEK_USD, max(each, now["weekly_usd"] if now and not now["only"] else float(WEEK_USD)))
    first = about["checks"][0] if about["checks"] else {"name": "", "app": "github-actions"}
    item = {"repository": repo, "installation": iid, "mode": "review", "base": base, "only": only,
            "check": now["check"] if now else first["name"], "check_app": now["check_app"] if now else first["app"],
            "per_pr_usd": each, "weekly_usd": week, "test_command": "", "setup_command": ""}
    waits = "" if item["check"] else " It has no test check, so QA only reads the change."
    if only:
        what = (f"{repo} is connected. This starts QA on one pull request, number {only}"
                + ("" if number else f", the latest of {len(pulls)}" if len(pulls) > 1 else "") + f". It can spend at most {_usd(each)}.")
    else:
        what = (f"{repo} is connected. This starts QA on every pull request into {base}"
                + (f", beginning with the {len(pulls)} open now" if len(pulls) > 1 else "")
                + f". It can spend at most {_usd(each)} on each, and {_usd(week)} a week.")
    return propose({"kind": "qa_deploy", "item": item}, what + waits + " It only comments: it changes and merges nothing.")


def _stopped(jarvis, qa, ui) -> str:
    """Why nothing can be started or resumed now. It opens the page where that changes."""
    if not jarvis.stop_switch()["on"]:
        return ""
    if customer(qa):
        return "QA is paused for everyone just now. Please try again later."
    ui("section", section="admin")
    return "The kill switch is on, so QA can't start. I've opened the Control Centre: press Resume development there, then ask me again."


def _scope(rec: dict) -> str:
    """What a deployment covers, and the most it can spend."""
    if rec["only"]:
        return f"on pull request {rec['only']} only, at most {_usd(min(rec['per_pr_usd'], rec['weekly_usd']))}"
    return f"on every pull request into {rec['base']}, at most {_usd(rec['per_pr_usd'])} on each and {_usd(rec['weekly_usd'])} a week"


def _usd(value) -> str:
    return f"${value:.2f}".removesuffix(".00")


HELP = ("I can connect a GitHub repository and run QA on its pull requests. Try “connect a repository”, "
        "“run QA on” and its name, or “pause QA on” and its name.")


def customer_asks(jarvis, qa, text, recent, owner) -> dict:
    """A customer's message. It is only ever about QA on their own repositories: no model reads it,
    and none of the operator's orders, tasks or state is behind it."""
    text = str(text or "").strip()[:1000]
    out = {"reply": HELP, "ui": [], "proposal": None, "heard": text}

    def propose(action, summary):
        action.update(summary_text=summary, workspace=qa.workspace)
        out["proposal"] = jarvis.propose(action, summary, owner)
        out["reply"] = summary + " Shall I proceed?"
        return out
    context = {"recent": recent[-10:] if isinstance(recent, list) else []}
    return answer(jarvis, text, context, True, lambda kind, **kw: out["ui"].append({"do": kind, **kw}), propose, out, qa, owner) or out


def carry_out(jarvis, action: dict, qa=None) -> dict:
    """The confirmed order. What was confirmed is exactly what is sent, by the same customer
    (``qa``, made afresh for this request) or by the operator."""
    from .jarvis_missions import MissionsError, TenantError
    if action.get("workspace", "") != getattr(qa, "workspace", ""):
        raise PermissionError("That confirmation belongs to another account. Ask again.")
    qa = qa or jarvis.qa_deploy
    try:
        if action["kind"] == "qa_deploy":
            item = action["item"]
            done = qa.deploy([item], whole_cents(item["weekly_usd"]) / 100, ACTOR)
            message = f"QA is deployed to {item['repository']}. It starts within a few minutes, and the QA page shows it."
        else:
            # Resuming is for the limits that were shown, so not for a deployment that was changed since.
            done = qa.set_state(action["repository"], action["state"], ACTOR, action["seen"] if action["state"] == "on" else None)
            message = f"QA is {'paused' if action['state'] == 'paused' else 'running again'} on {action['repository']}."
    except (DeployError, MissionsError, TenantError) as exc:
        return {"ok": False, "message": f"Not done: {str(exc).rstrip('.')}."}
    if done["failed"]:
        return {"ok": False, "message": f"That wasn't confirmed: {done['failed'][0]['error']}. Look at the QA page before you try again."}
    started = {"repository": action["item"]["repository"], "only": action["item"].get("only")} if action["kind"] == "qa_deploy" else {}
    return {"ok": True, "message": message, **started}
