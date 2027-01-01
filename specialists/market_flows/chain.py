"""Reads Ethereum from the AWS Public Blockchain Data set: free, daily, no key and no account.

https://registry.opendata.aws/aws-public-blockchain/ . Only the needed columns are read, and only
rows touching the wanted wallets leave this module. It needs pyarrow, which the rest of the
package does not.
"""
from __future__ import annotations

import re
import time
import urllib.request
from collections.abc import Collection, Iterator
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from typing import NamedTuple

BUCKET = "https://aws-public-blockchain.s3.us-east-2.amazonaws.com/"
CHAIN = "ethereum"
# Contract: coin and decimals. Anything else is ignored, which also drops look-alike scam tokens.
TOKENS = {
    "0xdac17f958d2ee523a2206206994597c13d831ec7": ("USDT", 6),
    "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": ("USDC", 6),
    "0x6b175474e89094c44da98b954eedeac495271d0f": ("DAI", 18),
    "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2": ("ETH", 18),  # wrapped ETH, counted as ETH
}
# A large USDC and ETH trading pool, whose swaps give the day's price.
POOL = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


class Transfer(NamedTuple):
    coin: str
    sender: str
    receiver: str
    amount: float


class Unavailable(Exception):
    """The day could not be read in full. It is unknown, not zero."""


def short(address: str) -> str:
    """Token rows pad addresses to 32 bytes; transactions do not."""
    return "0x" + address[-40:].lower() if address else ""


def padded(address: str) -> str:
    return "0x" + "0" * 24 + address[2:]


def middle_price(legs: list[tuple[int, int, str, bool, float]]) -> float | None:
    """ETH in dollars: the middle price of the pool's swaps.

    Each leg is (block, position in block, coin, into the pool, amount). A swap is one coin in and
    the other out, side by side. Money added to or taken from the pool moves both coins the same
    way, in any proportion, so it says nothing about the price and is left out.
    """
    legs = sorted(legs)
    prices = []
    for a, b in zip(legs, legs[1:]):
        if a[0] == b[0] and b[1] - a[1] <= 2 and {a[2], b[2]} == {"USDC", "ETH"} and a[3] != b[3]:
            usd, eth = (a[4], b[4]) if a[2] == "USDC" else (b[4], a[4])
            if usd >= 100 and eth > 0:
                prices.append(usd / eth)
    return median(prices) if len(prices) >= 50 else None  # too thin a day to trust


def _open(url: str, headers: dict | None = None, method: str = "GET"):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}, method=method),
                                        timeout=120) as r:
                return r.read(), r.headers
        except OSError as e:
            if attempt == 3:
                raise Unavailable(f"could not read {url.split('?')[0]}: {e}") from e
            time.sleep(2 ** attempt)


class _Remote:
    """A seekable remote file, so that only the wanted columns are fetched."""
    closed = False

    def __init__(self, key: str):
        self.url, self.at = BUCKET + key, 0
        self.size = int(_open(self.url, method="HEAD")[1]["Content-Length"])

    def seek(self, offset: int, whence: int = 0) -> int:
        self.at = offset + (0, self.at, self.size)[whence]
        return self.at

    def tell(self) -> int:
        return self.at

    def read(self, n: int = -1) -> bytes:
        n = self.size - self.at if n is None or n < 0 else min(n, self.size - self.at)
        if n <= 0:
            return b""
        data = _open(self.url, {"Range": f"bytes={self.at}-{self.at + n - 1}"})[0]
        self.at += len(data)
        return data

    def readable(self): return True
    def seekable(self): return True
    def writable(self): return False
    def flush(self): pass
    def close(self): self.closed = True


def _rows(table: str, day: str, columns: list[str], keep) -> Iterator[dict]:
    import pyarrow.parquet as pq
    listing = _open(f"{BUCKET}?list-type=2&prefix=v1.0/eth/{table}/date={day}/")[0].decode()
    keys = re.findall(r"<Key>([^<]+\.parquet)</Key>", listing)
    if not keys:
        raise Unavailable(f"no {table} published for {day}")
    for key in keys:
        groups = pq.ParquetFile(_Remote(key)).metadata.num_row_groups
        with ThreadPoolExecutor(4) as pool:
            for part in pool.map(lambda i: keep(pq.ParquetFile(_Remote(key)).read_row_group(i, columns=columns)),
                                 range(groups)):
                yield from part.to_pylist()


def read_day(day: str, wallets: Collection[str]) -> tuple[list[Transfer], float | None]:
    """Every counted transfer touching these wallets on a UTC day, and that day's ETH price."""
    import pyarrow as pa
    import pyarrow.compute as pc
    if not DAY.fullmatch(day):
        raise ValueError("a day looks like 2026-01-31")
    plain = pa.array(sorted(wallets))
    wide = pa.array(sorted(padded(a) for a in {*wallets, POOL}))
    coins = pa.array(list(TOKENS))

    def tokens(t):
        t = t.filter(pc.is_in(t["token_address"], coins))
        return t.filter(pc.or_(pc.is_in(t["from_address"], wide), pc.is_in(t["to_address"], wide)))

    def native(t):
        t = t.filter(pc.and_(pc.equal(t["receipt_status"], 1), pc.greater(t["value"], 0)))
        return t.filter(pc.or_(pc.is_in(t["from_address"], plain), pc.is_in(t["to_address"], plain)))

    found, pool = [], []
    for r in _rows("token_transfers", day, ["token_address", "from_address", "to_address", "value",
                                              "block_number", "log_index"], tokens):
        coin, decimals = TOKENS[r["token_address"]]
        t = Transfer(coin, short(r["from_address"]), short(r["to_address"]), r["value"] / 10 ** decimals)
        if POOL in (t.sender, t.receiver):
            pool.append((r["block_number"], r["log_index"], coin, t.receiver == POOL, t.amount))
        if t.sender in wallets or t.receiver in wallets:
            found.append(t)
    for r in _rows("transactions", day, ["from_address", "to_address", "value", "receipt_status"], native):
        found.append(Transfer("ETH", short(r["from_address"]), short(r["to_address"]), r["value"] / 1e18))
    return found, middle_price(pool)
