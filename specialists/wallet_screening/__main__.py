"""python -m specialists.wallet_screening: the made-up demo, free and offline, or the key check if it is on."""
import os

from .demo import main
from .key_check import check

if os.environ.get("WALLET_SCREENING_KEY_CHECK") == "on":
    print("\n".join(check(dict(os.environ))))
else:
    main()
