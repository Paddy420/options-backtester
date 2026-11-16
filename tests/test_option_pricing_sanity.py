from datetime import date
import polars as pl

from backtester.engine import _resolve_valid_mid, _filter_plausible_contracts


def test_resolve_valid_mid_rejects_zero_bid_ask_and_falls_back_to_last():
    # When bid=0.0 and ask=0.0, must not compute mid=0.0; should fall back to last > 0
    row = {"strike": 5600.0, "bid": 0.0, "ask": 0.0, "last": 521.25}
    assert _resolve_valid_mid(row, "C", spot_price=6040.04) == 521.25

    # When bid=0.0, ask=0.0, last=0.0 -> None
    row_zero = {"strike": 5600.0, "bid": 0.0, "ask": 0.0, "last": 0.0}
    assert _resolve_valid_mid(row_zero, "C", spot_price=6040.04) is None


def test_resolve_valid_mid_rejects_corrupt_deep_itm_but_allows_otm_wings():
    # Corrupt deep ITM call: intrinsic = 2040.04, quote mid = 0.05 -> must be rejected
    corrupt_itm = {"strike": 4000.0, "bid": 0.0, "ask": 0.10, "last": 0.0}
    assert _resolve_valid_mid(corrupt_itm, "C", spot_price=6040.04) is None

    # Legitimate OTM put wing: intrinsic = 0.0, bid=0.0, ask=0.10 -> allowed (0.05)
    otm_wing = {"strike": 5500.0, "bid": 0.0, "ask": 0.10, "last": 0.0}
    assert _resolve_valid_mid(otm_wing, "P", spot_price=6040.04) == 0.05


def test_filter_plausible_contracts_excludes_corrupt_itm_keeps_otm():
    df = pl.DataFrame({
        "quote_date": [date(2024, 12, 24)] * 3,
        "expire_date": [date(2025, 3, 21)] * 3,
        "option_type": ["C", "C", "C"],
        "strike": [4000.0, 5660.0, 6200.0],
        "bid": [0.0, 470.0, 0.0],
        "ask": [0.10, 480.0, 0.10],
        "last": [0.0, 475.0, 0.0],
        "delta": [0.973, 0.76, 0.05],
    })
    filtered = _filter_plausible_contracts(df, "C", spot_price=6040.04)
    assert filtered["strike"].to_list() == [5660.0, 6200.0]
