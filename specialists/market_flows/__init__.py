"""Market flows: estimates how much crypto moves in and out of companies, from public blockchains.

Company level only. The agent reads public transfers that touch wallets already labelled as a
company's, keeps daily totals and throws the rest away. It never stores, lists or follows the
people on the other side. See docs/market-flows.md.
"""
