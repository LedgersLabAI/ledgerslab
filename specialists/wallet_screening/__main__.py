"""python -m specialists.wallet_screening: the made-up demo, free and offline.

With the key check on, it runs that instead, or a test of the listed public wallets.
"""
import os

from .demo import main
from .key_check import check
from .try_wallets import try_wallets

if os.environ.get("WALLET_SCREENING_KEY_CHECK") == "on":
    print("\n".join(check(dict(os.environ))))
elif os.environ.get("WALLET_SCREENING_TRY"):
    print("\n".join(try_wallets(dict(os.environ))))
else:
    main()
