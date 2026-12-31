"""The signed list of sites that may be checked. No valid list, no requests."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import asdict, dataclass, fields
from datetime import date

HOST = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*")


class Refused(PermissionError):
    """The gateway did not send this."""


@dataclass(frozen=True)
class Site:
    host: str            # one exact name: never a pattern
    authorised_by: str   # who gave permission for the site's owner
    permission: str      # where that written permission is kept
    hosting: str         # who hosts it, and that their testing rules were checked
    since: str           # first and last day, as YYYY-MM-DD
    until: str
    https_port: int = 443
    http_port: int = 80
    seconds_between: float = 1.0
    daily_requests: int = 100
    mail_domain: str = ""  # checked for email protection when set

    def __post_init__(self):
        texts = (self.host, self.authorised_by, self.permission, self.hosting, self.since, self.until)
        if not all(isinstance(t, str) and t.strip() for t in texts) or not isinstance(self.mail_domain, str):
            raise ValueError("a site needs a host, who authorised it, the permission, its hosting and dates")
        if not all(HOST.fullmatch(name) for name in (self.host, self.mail_domain or self.host)):
            raise ValueError("a site is one exact host name, in lower case")
        if date.fromisoformat(self.since) > date.fromisoformat(self.until):
            raise ValueError("the last day is before the first")
        if any(type(p) is not int or not 0 < p < 65536 for p in (self.https_port, self.http_port)):
            raise ValueError("not a port")
        # Ceilings that a signed list can't lift, so that no check is ever heavy.
        if type(self.seconds_between) not in (int, float) or not 1 <= self.seconds_between <= 3600:
            raise ValueError("at most one request a second")
        if type(self.daily_requests) is not int or not 1 <= self.daily_requests <= 500:
            raise ValueError("at most 500 requests a day")


def _signature(sites: list, key: bytes) -> str:
    if len(key) < 32:
        raise ValueError("the signing key needs at least 32 bytes")
    text = json.dumps(sites, sort_keys=True, separators=(",", ":"))
    return hmac.new(key, b"website-check sites v1\0" + text.encode(), hashlib.sha256).hexdigest()


def sign(sites: list[Site], key: bytes) -> str:
    rows = [asdict(site) for site in sites]
    return json.dumps({"sites": rows, "signature": _signature(rows, key)}, indent=1)


def allowed(text: str, key: bytes, host: str, today: date) -> Site:
    """The entry for ``host``, or Refused. Anything wrong anywhere in the list refuses all of it."""
    try:
        data = json.loads(text)
        if set(data) != {"sites", "signature"} or not hmac.compare_digest(
                data["signature"], _signature(data["sites"], key)):
            raise Refused("the site list is not signed, or was changed")
        names = {f.name for f in fields(Site)}
        if any(set(row) != names for row in data["sites"]):
            raise Refused("the site list has missing or unknown fields")
        sites = [Site(**row) for row in data["sites"]]
    except (ValueError, TypeError, AttributeError, KeyError):
        raise Refused("the site list can't be read") from None
    if len({site.host for site in sites}) != len(sites):
        raise Refused("the site list names a site twice")
    for site in sites:
        if site.host == host:
            if not date.fromisoformat(site.since) <= today <= date.fromisoformat(site.until):
                raise Refused("the permission for this site is not in date")
            return site
    raise Refused("this site is not on the list")
