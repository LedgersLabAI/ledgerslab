"""Finding a song on YouTube, so Quadrahelm can play it in YouTube's own player.

Only the search goes through this server, because it needs a key:

  JARVIS_YOUTUBE_KEY   a Google API key limited to the YouTube Data API v3

Google allows 100 searches a day by default, so an answer is kept for a day. What was asked for is sent to
YouTube and kept in memory only. The video itself goes from YouTube to the browser, never through here.
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import time
import urllib.parse

log = logging.getLogger("ledgerslab.jarvis.songs")

SEARCH = "https://www.googleapis.com/youtube/v3/search"
PLAYER = "https://www.youtube.com"       # the one other site Quadrahelm's page may show inside itself
KEEP_S, KEPT = 24 * 3600, 300
VIDEO = re.compile(r"[A-Za-z0-9_-]{11}")


class SongError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Songs:
    def __init__(self, transport, env=os.environ, clock=time.time):
        self.transport, self.env, self.clock = transport, env, clock
        self._kept: dict = {}      # what was asked for -> (when, what was found), oldest first

    def _key(self) -> str:
        return (self.env.get("JARVIS_YOUTUBE_KEY") or "").strip()

    def enabled(self) -> bool:
        return bool(self._key())

    def find(self, asked) -> list[dict]:
        """Up to five videos that may be played on other sites, best match first."""
        if not self.enabled():
            raise SongError(409, "playing songs is not set up on this server")
        what = re.sub(r"\s+", " ", str(asked or "")).strip()
        if not 0 < len(what) <= 200:
            raise SongError(400, "say which song, in up to 200 characters")
        kept = self._kept.get(what.lower())
        if kept and self.clock() - kept[0] < KEEP_S:
            return kept[1]
        query = urllib.parse.urlencode({"part": "snippet", "type": "video", "maxResults": 5, "videoCategoryId": "10",
                                        "videoEmbeddable": "true", "videoSyndicated": "true", "q": what})
        try:
            # The key goes in a header, so it is never part of an address that could be logged.
            status, raw = self.transport("GET", f"{SEARCH}?{query}", {"X-Goog-Api-Key": self._key(), "Accept": "application/json"}, None, 10.0)
            data = json.loads(raw)
            data = data if isinstance(data, dict) else {}
        except Exception as exc:
            log.warning("song search failed: %s", type(exc).__name__)
            raise SongError(502, "YouTube didn't answer") from None
        if status != 200:
            error = data.get("error") if isinstance(data.get("error"), dict) else {}
            reasons = {e.get("reason") for e in error.get("errors") or [] if isinstance(e, dict)}
            log.warning("song search failed: HTTP %s", status)
            if status == 429 or reasons & {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"}:
                raise SongError(429, "today's YouTube searches are used up")
            if status in (400, 401, 403):
                raise SongError(502, "YouTube refused the key: check JARVIS_YOUTUBE_KEY on the host")
            raise SongError(502, "YouTube didn't answer")
        found = []
        for item in data.get("items") or []:
            video = ((item or {}).get("id") or {}).get("videoId")
            if isinstance(video, str) and VIDEO.fullmatch(video):
                about = item.get("snippet") or {}
                found.append({"id": video, "title": html.unescape(str(about.get("title") or ""))[:120],
                              "by": html.unescape(str(about.get("channelTitle") or ""))[:80]})
        self._kept.pop(what.lower(), None)
        self._kept[what.lower()] = (self.clock(), found)
        while len(self._kept) > KEPT:
            self._kept.pop(next(iter(self._kept)))
        return found
