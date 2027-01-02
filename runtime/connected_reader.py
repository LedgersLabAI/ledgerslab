"""The status screens read a client repository through the GitHub connection its owner made.

``LEDGERSLAB_TOWER_TOKEN`` covers one GitHub owner only, and a fine-grained token can't read
checks in a private repository. A repository connected on the Projects page is read with a
short-lived, read-only token for that one repository instead. Disconnecting it there ends
the reads at once: the connection is looked up before every read, cached answers included."""
from __future__ import annotations

import threading
import time

from .jarvis import PublicReader

TOKEN_S = 45 * 60      # GitHub's installation tokens last an hour
RETRY_S = 60           # after GitHub refused a token, before asking again

# Where a repository was before it moved, for reading only: a host still set to the old
# address finds the connection made under the new one. History keeps its own names.
MOVED = {"aj78607860/caliber": "caliber-ai-work/caliber"}


class NotConnected(LookupError):
    """The repository isn't connected on the Projects page."""


class _Connection(PublicReader):
    def __init__(self, missions, repository, opener=None, clock=time.time):
        super().__init__(opener, clock, reserve=0)
        self._missions, self.repository = missions, repository.lower()
        self._minted = None            # (connection, token, when)
        self._refused = None           # (connection, when)
        self._cached_for = None        # the connection the kept answers came through
        self._minting = threading.Lock()

    def __repr__(self):
        return f"_Connection({self.repository})"

    def where(self) -> tuple[int, str, int, int]:
        """The connection: the one active installation that made it, the name it is under, and what
        last switched it on or off, so the same repository switched off and on again is a new one."""
        from .tenancy import TenantError
        from .project_settings import settings_for
        for name in dict.fromkeys((self.repository, MOVED.get(self.repository, self.repository))):
            try:
                iid = self._missions.registry.installation_for(name)
            except TenantError:
                continue
            settings = settings_for(self._missions.root, iid)
            if settings.get(name).get("enabled"):
                return iid, name, settings.switched(name), self._missions.registry.last_ended(iid)
        raise NotConnected("the repository is not connected")

    def get(self, path):
        if self._missions is None or self._missions._broker is None:
            raise NotConnected("the GitHub app is not set up on this host")
        with self._minting:
            at = self.where()              # inside: a read can have waited here while it was disconnected
            iid, name = at[:2]
            now = self.clock()
            held = self._minted
            if not held or held[0] != at or now - held[2] >= TOKEN_S:
                if self._refused and self._refused[0] == at and now - self._refused[1] < RETRY_S:
                    raise LookupError("GitHub refused a token for this repository")
                try:
                    client = self._missions._broker.reader(iid, name)
                except Exception:
                    self._refused = (at, now)
                    raise
                with self._lock:
                    if self._cached_for != at:     # outlives the token, which a 401 drops
                        self._cache, self._moved = {}, {}   # new ones: a read still on its way keeps to the old
                        self._cached_for = at
                    held = self._minted = (at, client._token, now)
                    self._refused = None
                if self.where() != at:     # asking GitHub for a token can take a while
                    raise LookupError("the connection changed during this read")
            kept = self._cache, self._moved
        try:
            found = super().get(f"/repos/{name}" + path[len("/repos/" + self.repository):],
                                {"Authorization": f"token {held[1]}"}, kept)
        except LookupError as exc:
            if "HTTP 401" in str(exc):     # GitHub ended the token early: the next read asks for another
                with self._minting:
                    if self._minted is held:
                        self._minted = None
            raise
        if self.where() != at:        # GitHub can take a while to answer, too
            raise LookupError("the connection changed during this read")
        return found


class ConnectedReader:
    """``base`` for everything, except the client repositories given: each of those is read
    through its own connection, or with ``base`` while there is none."""

    def __init__(self, base, repositories, opener=None, clock=time.time):
        self.base = base
        self._opener, self._clock = opener, clock
        self._repositories = {r.lower() for r in repositories if r}
        self._connections: dict[str, _Connection] = {}

    def __getattr__(self, name):       # the allowance and the rest are the host's own reader's
        if name == "base":
            raise AttributeError(name)
        return getattr(self.base, name)

    def __repr__(self):
        return "ConnectedReader(<redacted>)"

    def use(self, missions) -> None:
        self._connections = {} if missions is None else {
            r: _Connection(missions, r, self._opener, self._clock) for r in self._repositories}

    def get(self, path):
        repository = "/".join(path.split("?")[0].split("/")[2:4]).lower()
        connection = self._connections.get(repository)
        if connection is not None and path.startswith("/repos/"):
            try:
                return connection.get(path)
            except NotConnected:
                pass
        return self.base.get(path)
