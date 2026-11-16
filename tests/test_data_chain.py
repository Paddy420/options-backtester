import os
from datetime import date
import polars as pl
import pytest
from fastapi.testclient import TestClient

from backtester.data_service import DataService
from server.main import app


def _write_sample_parquet(base_dir: str, symbol: str = "SPX", year: int = 2024) -> None:
    parquet_dir = os.path.join(base_dir, symbol, "parquet")
    os.makedirs(parquet_dir, exist_ok=True)
    df = pl.DataFrame({
        "quote_date": [date(2024, 12, 24)] * 4 + [date(2024, 12, 26)],
        "expire_date": [
            date(2025, 3, 21),
            date(2025, 3, 21),
            date(2025, 3, 21),
            date(2025, 6, 20),
            date(2025, 3, 21),
        ],
        "option_type": ["C", "C", "P", "C", "C"],
        "strike": [4000.0, 5660.0, 5660.0, 5800.0, 5660.0],
        "bid": [0.0, 470.0, 120.0, 400.0, 475.0],
        "ask": [0.1, 480.0, 125.0, 410.0, 479.0],
        "delta": [0.973, 0.76, -0.24, float("nan"), 0.76],
        "underlying_last": [6040.04, 6040.04, 6040.04, 6040.04, 6037.59],
    })
    df.write_parquet(os.path.join(parquet_dir, f"{symbol.lower()}_eod_{year}.parquet"))


def test_get_option_chain_filters_and_nan(tmp_path):
    _write_sample_parquet(str(tmp_path))
    svc = DataService(base_data_dir=str(tmp_path))

    res = svc.get_option_chain(
        quote_date="2024-12-24",
        symbol="SPX",
        expire_date="2025-03-21",
        option_type="C",
        min_strike=4000.0,
        max_strike=6000.0,
    )
    assert res["underlying_last"] == 6040.04
    assert res["expirations"] == ["2025-03-21", "2025-06-20"]
    assert res["total_matching_rows"] == 2
    assert [c["strike"] for c in res["contracts"]] == [4000.0, 5660.0]

    # NaN delta must be converted to None for safe JSON serialization
    res_nan = svc.get_option_chain(quote_date="2024-12-24", expire_date="2025-06-20")
    assert res_nan["contracts"][0]["delta"] is None


def test_api_data_chain_endpoint(tmp_path, monkeypatch):
    _write_sample_parquet(str(tmp_path))
    svc = DataService(base_data_dir=str(tmp_path))
    monkeypatch.setattr("server.main.data_service", svc)

    client = TestClient(app)
    auth = ("admin", "options2026")

    resp = client.get("/api/data/chain?quote_date=2024-12-24&option_type=C&limit=1", auth=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_matching_rows"] == 3
    assert body["returned_rows"] == 1

    missing = client.get("/api/data/chain?quote_date=2020-01-02", auth=auth)
    assert missing.status_code == 404

    bad_opt = client.get("/api/data/chain?quote_date=2024-12-24&option_type=X", auth=auth)
    assert bad_opt.status_code == 400
