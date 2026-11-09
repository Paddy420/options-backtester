import os
import shutil
import tempfile
from datetime import date, datetime
import polars as pl
import pytest
from backtester.data_service import DataService

@pytest.fixture
def temp_data_dir():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)

def test_data_service_empty_status(temp_data_dir):
    service = DataService(base_data_dir=temp_data_dir)
    status = service.get_status("SPX")
    assert status["symbol"] == "SPX"
    assert status["total_files"] == 0
    assert status["total_rows"] == 0
    assert status["index_file"]["exists"] is False

def test_process_standard_options_parquet(temp_data_dir):
    service = DataService(base_data_dir=temp_data_dir)
    
    # Create synthetic options dataframe with 2 years
    df = pl.DataFrame({
        "quote_date": [datetime(2023, 5, 10), datetime(2024, 6, 12)],
        "underlying_last": [4100.0, 5200.0],
        "expire_date": [datetime(2023, 6, 16), datetime(2024, 7, 19)],
        "dte": [37.0, 37.0],
        "strike": [4000.0, 5100.0],
        "bid": [12.0, 15.0],
        "ask": [12.5, 15.5],
        "last": [12.2, 15.2],
        "volume": [100, 200],
        "implied_volatility": [0.18, 0.15],
        "delta": [-0.20, -0.20],
        "gamma": [0.001, 0.001],
        "vega": [0.05, 0.05],
        "theta": [-0.10, -0.10],
        "rho": [-0.02, -0.02],
        "option_type": ["P", "P"]
    })
    
    buf = tempfile.NamedTemporaryFile(suffix=".parquet", delete=False)
    df.write_parquet(buf.name)
    buf.close()

    res = service.process_and_merge_parquet(buf.name, "synthetic_upload.parquet", symbol="SPX", auto_extract_index=True)
    os.remove(buf.name)

    assert res["status"] == "SUCCESS"
    assert res["symbol"] == "SPX"
    assert set(res["years_affected"]) == {2023, 2024}
    assert res["index_auto_extracted"] is True

    # Check status
    status = service.get_status("SPX")
    assert status["total_files"] == 2
    assert status["total_rows"] == 2
    assert status["index_file"]["exists"] is True
    assert status["index_file"]["trading_days"] == 2

def test_process_optionsdx_wide_parquet(temp_data_dir):
    service = DataService(base_data_dir=temp_data_dir)
    
    # Create OptionsDX wide format dataframe
    df = pl.DataFrame({
        "[QUOTE_DATE]": ["2023-01-05"],
        "[UNDERLYING_LAST]": [3800.0],
        "[EXPIRE_DATE]": ["2023-02-17"],
        "[DTE]": [43.0],
        "[STRIKE]": [3750.0],
        "[C_BID]": [70.0],
        "[C_ASK]": [72.0],
        "[C_LAST]": [71.0],
        "[C_VOLUME]": [50],
        "[C_IV]": [0.20],
        "[C_DELTA]": [0.60],
        "[C_GAMMA]": [0.002],
        "[C_VEGA]": [0.08],
        "[C_THETA]": [-0.15],
        "[C_RHO]": [0.05],
        "[P_BID]": [25.0],
        "[P_ASK]": [26.0],
        "[P_LAST]": [25.5],
        "[P_VOLUME]": [80],
        "[P_IV]": [0.22],
        "[P_DELTA]": [-0.40],
        "[P_GAMMA]": [0.002],
        "[P_VEGA]": [0.08],
        "[P_THETA]": [-0.12],
        "[P_RHO]": [-0.04],
    })

    buf = tempfile.NamedTemporaryFile(suffix=".parquet", delete=False)
    df.write_parquet(buf.name)
    buf.close()

    res = service.process_and_merge_parquet(buf.name, "optionsdx_2023.parquet", symbol="SPX")
    os.remove(buf.name)

    assert res["status"] == "SUCCESS"
    assert res["rows_uploaded"] == 2  # 1 Call + 1 Put
    assert res["years_affected"] == [2023]

    status = service.get_status("SPX")
    assert status["total_rows"] == 2

def test_process_index_parquet(temp_data_dir):
    service = DataService(base_data_dir=temp_data_dir)
    
    df = pl.DataFrame({
        "quote_date": [date(2023, 1, 3), date(2023, 1, 4)],
        "underlying_last": [3824.14, 3852.97]
    })

    buf = tempfile.NamedTemporaryFile(suffix=".parquet", delete=False)
    df.write_parquet(buf.name)
    buf.close()

    res = service.process_and_merge_parquet(buf.name, "spx_index_history.parquet", symbol="SPX")
    os.remove(buf.name)

    assert res["status"] == "SUCCESS"
    assert res["file_type"] == "index"
    assert res["rows_processed"] == 2

    status = service.get_status("SPX")
    assert status["index_file"]["exists"] is True
    assert status["index_file"]["trading_days"] == 2

def test_sync_thetadata_mock(temp_data_dir):
    service = DataService(base_data_dir=temp_data_dir)
    res = service.sync_thetadata(symbol="SPX", mock=True)
    assert res["status"] == "SUCCESS"
    assert "Mock test complete" in res["log"]

    status = service.get_status("SPX")
    assert status["total_files"] == 1
    assert status["total_rows"] == 10
    assert status["index_file"]["exists"] is True
    assert status["index_file"]["trading_days"] == 1

def test_api_upload_endpoint(temp_data_dir, monkeypatch):
    import io
    from fastapi.testclient import TestClient
    from server.main import app, data_service

    monkeypatch.setattr(data_service, "base_data_dir", temp_data_dir)

    df = pl.DataFrame({
        "quote_date": [datetime(2023, 6, 1)],
        "underlying_last": [4200.0],
        "expire_date": [datetime(2023, 6, 30)],
        "dte": [29.0],
        "strike": [4150.0],
        "bid": [15.0],
        "ask": [15.5],
        "last": [15.2],
        "volume": [50],
        "implied_volatility": [0.16],
        "delta": [-0.20],
        "gamma": [0.001],
        "vega": [0.05],
        "theta": [-0.10],
        "rho": [-0.02],
        "option_type": ["P"]
    })

    buf = io.BytesIO()
    df.write_parquet(buf)
    buf.seek(0)

    import base64
    auth_b64 = base64.b64encode(b"admin:options2026").decode("utf-8")
    client = TestClient(app, headers={"Authorization": f"Basic {auth_b64}"})
    res = client.post(
        "/api/data/upload",
        files={"files": ("test_options_2023.parquet", buf, "application/octet-stream")},
        data={"symbol": "SPX", "auto_extract_index": "true"}
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "SUCCESS"
    assert data["files_processed"] == 1
    assert data["years_affected"] == [2023]

    # Verify status
    status_res = client.get("/api/data/status?symbol=SPX")
    assert status_res.status_code == 200
    status = status_res.json()
    assert status["total_rows"] == 1
    assert status["index_file"]["exists"] is True

def test_data_type_explicit_distinction(temp_data_dir):
    service = DataService(base_data_dir=temp_data_dir)

    # 1. Upload index file explicitly
    idx_df = pl.DataFrame({
        "quote_date": [date(2023, 1, 3), date(2023, 1, 4)],
        "underlying_last": [3824.14, 3852.97]
    })
    buf1 = tempfile.NamedTemporaryFile(suffix=".parquet", delete=False)
    idx_df.write_parquet(buf1.name)
    buf1.close()

    res_idx = service.process_and_merge_parquet(buf1.name, "spx_index.parquet", symbol="SPX", data_type="INDEX")
    os.remove(buf1.name)
    assert res_idx["status"] == "SUCCESS"
    assert res_idx["data_type"] == "INDEX_EOD"
    assert res_idx["file_type"] == "index"

    # 2. Upload options file explicitly
    opt_df = pl.DataFrame({
        "quote_date": [datetime(2023, 5, 10)],
        "underlying_last": [4100.0],
        "expire_date": [datetime(2023, 6, 16)],
        "dte": [37.0],
        "strike": [4000.0],
        "bid": [12.0],
        "ask": [12.5],
        "last": [12.2],
        "volume": [100],
        "implied_volatility": [0.18],
        "delta": [-0.20],
        "gamma": [0.001],
        "vega": [0.05],
        "theta": [-0.10],
        "rho": [-0.02],
        "option_type": ["P"]
    })
    buf2 = tempfile.NamedTemporaryFile(suffix=".parquet", delete=False)
    opt_df.write_parquet(buf2.name)
    buf2.close()

    res_opt = service.process_and_merge_parquet(buf2.name, "spx_opt.parquet", symbol="SPX", data_type="OPTIONS")
    os.remove(buf2.name)
    assert res_opt["status"] == "SUCCESS"
    assert res_opt["data_type"] == "OPTION_EOD"
    assert res_opt["file_type"] == "options"

    # 3. Test sync_target="index" in mock mode
    sync_idx = service.sync_thetadata(symbol="SPX", mock=True, sync_target="index")
    assert sync_idx["status"] == "SUCCESS"
    assert "Mock index saved" in sync_idx["log"]


def test_merge_overwrites_with_keep_last(tmp_path):
    base_dir = tmp_path / "data"
    service = DataService(base_data_dir=str(base_dir))

    # Initial row: bid = 10.0 (dummy)
    df1 = pl.DataFrame({
        "quote_date": [datetime(2023, 5, 10)],
        "underlying_last": [4100.0],
        "expire_date": [datetime(2023, 6, 16)],
        "dte": [37.0],
        "strike": [4000.0],
        "bid": [10.0],
        "ask": [11.0],
        "last": [10.5],
        "volume": [100],
        "implied_volatility": [0.18],
        "delta": [-0.20],
        "gamma": [0.001],
        "vega": [0.05],
        "theta": [-0.10],
        "rho": [-0.02],
        "option_type": ["P"]
    })
    p1 = tmp_path / "init.parquet"
    df1.write_parquet(p1)
    service.process_and_merge_parquet(str(p1), "init.parquet", symbol="SPX")

    # New row with exact same key but real price: bid = 25.0
    df2 = pl.DataFrame({
        "quote_date": [datetime(2023, 5, 10)],
        "underlying_last": [4100.0],
        "expire_date": [datetime(2023, 6, 16)],
        "dte": [37.0],
        "strike": [4000.0],
        "bid": [25.0],
        "ask": [26.0],
        "last": [25.5],
        "volume": [200],
        "implied_volatility": [0.22],
        "delta": [-0.25],
        "gamma": [0.002],
        "vega": [0.06],
        "theta": [-0.12],
        "rho": [-0.03],
        "option_type": ["P"]
    })
    p2 = tmp_path / "update.parquet"
    df2.write_parquet(p2)
    service.process_and_merge_parquet(str(p2), "update.parquet", symbol="SPX")

    target_file = base_dir / "SPX" / "parquet" / "spx_eod_2023.parquet"
    saved = pl.read_parquet(target_file)
    assert saved.height == 1
    assert saved["bid"][0] == 25.0  # Newer data overwrote the older dummy data!


def test_delete_and_prune_data(tmp_path):
    base_dir = tmp_path / "data"
    service = DataService(base_data_dir=str(base_dir))

    # Create dummy data with 10 rows on 2026-11-07
    mock_res = service.sync_thetadata(symbol="SPX", mock=True)
    assert mock_res["status"] == "SUCCESS"

    status = service.get_status("SPX")
    assert status["total_files"] == 1
    assert status["total_rows"] == 10

    # Prune incomplete days (< 100 contracts)
    prune_res = service.prune_incomplete_days(symbol="SPX", min_contracts=100)
    assert prune_res["status"] == "SUCCESS"
    assert prune_res["total_rows_pruned"] == 10

    status_after = service.get_status("SPX")
    assert status_after["total_rows"] == 0

    # Delete file
    del_res = service.delete_parquet_file("SPX", "spx_eod_2026.parquet")
    assert del_res["status"] == "SUCCESS"

    status_final = service.get_status("SPX")
    assert status_final["total_files"] == 0




