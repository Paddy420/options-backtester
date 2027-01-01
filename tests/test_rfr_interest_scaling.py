import io
import json
from datetime import date, datetime, timezone
from unittest.mock import patch

import polars as pl
import pytest

from backtester.data_service import DataService
from backtester.signal_engine import SignalEngine


class _DummyResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_download_rfr_converts_irx_percentage_to_decimal_and_clears_cache(tmp_path):
    ds = DataService(base_data_dir=str(tmp_path))
    ts1 = int(datetime(2024, 1, 2, 16, 0, tzinfo=timezone.utc).timestamp())
    ts2 = int(datetime(2024, 1, 3, 16, 0, tzinfo=timezone.utc).timestamp())
    ts3 = int(datetime(2024, 1, 4, 16, 0, tzinfo=timezone.utc).timestamp())
    yahoo_payload = {
        "chart": {
            "result": [
                {
                    "timestamp": [ts1, ts2, ts3],
                    "indicators": {
                        "quote": [
                            {
                                "open": [4.30, -0.02, 0.15],
                                "high": [4.35, 0.01, 0.20],
                                "low": [4.25, -0.05, 0.10],
                                "close": [4.31, -0.02, 0.15],
                                "volume": [0, 0, 0],
                            }
                        ]
                    },
                }
            ]
        }
    }

    SignalEngine._GLOBAL_INDEX_CACHE[("dummy", 0.0)] = pl.DataFrame({"a": [1]})

    with patch("urllib.request.urlopen", return_value=_DummyResponse(yahoo_payload)):
        res = ds.download_index_from_yahoo(symbol="RFR", start_date="2024-01-01")

    assert res["status"] == "SUCCESS"
    assert res["ticker"] == "^IRX"
    assert len(SignalEngine._GLOBAL_INDEX_CACHE) == 0

    df = pl.read_parquet(res["file_path"]).sort("quote_date")
    vals = df["underlying_last"].to_list()
    assert vals[0] == pytest.approx(0.0431, abs=1e-6)
    assert vals[1] == pytest.approx(0.0, abs=1e-6)
    assert vals[2] == pytest.approx(0.0015, abs=1e-6)


def test_signal_engine_normalizes_percentage_and_preserves_decimal_rfr(tmp_path):
    spx_dir = tmp_path / "SPX"
    rfr_dir = tmp_path / "RFR"
    spx_dir.mkdir(parents=True)
    rfr_dir.mkdir(parents=True)

    spx_path = spx_dir / "spx_index_history.parquet"
    pl.DataFrame(
        {
            "quote_date": [date(2024, 1, 2), date(2024, 1, 3)],
            "underlying_last": [4700.0, 4720.0],
        }
    ).write_parquet(spx_path)

    rfr_path = rfr_dir / "rfr_index_history.parquet"

    # Case 1: percentage points (e.g. raw ^IRX = 4.31) -> divided by 100
    pl.DataFrame(
        {
            "quote_date": [date(2024, 1, 2), date(2024, 1, 3)],
            "underlying_last": [4.31, -0.05],
        }
    ).write_parquet(rfr_path)
    SignalEngine._GLOBAL_INDEX_CACHE.clear()
    se1 = SignalEngine(index_file_path=str(spx_path))
    df1 = se1.load_index_data()
    assert df1["rfr"].to_list() == pytest.approx([0.0431, 0.0], abs=1e-6)

    # Case 2: already decimal (0.0431) -> preserved as-is
    pl.DataFrame(
        {
            "quote_date": [date(2024, 1, 2), date(2024, 1, 3)],
            "underlying_last": [0.0431, 0.0512],
        }
    ).write_parquet(rfr_path)
    SignalEngine._GLOBAL_INDEX_CACHE.clear()
    se2 = SignalEngine(index_file_path=str(spx_path))
    df2 = se2.load_index_data()
    assert df2["rfr"].to_list() == pytest.approx([0.0431, 0.0512], abs=1e-6)
