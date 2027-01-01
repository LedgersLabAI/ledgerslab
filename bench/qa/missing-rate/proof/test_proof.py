from decimal import Decimal

import pytest

from treasury import fx


def test_a_balance_with_no_rate_is_refused():
    with pytest.raises(LookupError, match="JPY"):
        fx.total_in({"GBP": Decimal(1), "JPY": Decimal(1000)}, {"GBP": Decimal(1)}, "GBP")
