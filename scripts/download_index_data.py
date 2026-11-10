import os
import argparse
import json
import urllib.request
import urllib.parse
from datetime import datetime, timezone
import polars as pl

TICKER_MAP = {
    "SPX": "^GSPC",
    "QQQ": "QQQ",
    "SPY": "SPY",
    "NDX": "^NDX",
    "RUT": "^RUT",
    "VIX": "^VIX",
    "RFR": "^IRX"
}

def download_ticker_ohlcv(ticker_symbol: str, start_date_str: str, output_parquet: str):
    """
    Downloads historical daily OHLCV bars directly from Yahoo Finance JSON Chart API.
    Does not require external pip dependencies like yfinance or pandas.
    """
    print(f"Downloading historical OHLCV data for {ticker_symbol} starting from {start_date_str}...")

    try:
        start_dt = datetime.strptime(start_date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        period1 = int(start_dt.timestamp())
    except Exception:
        period1 = 1262304000  # 2010-01-01

    now_ts = int(datetime.now(timezone.utc).timestamp())
    encoded_ticker = urllib.parse.quote(ticker_symbol)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded_ticker}?period1={period1}&period2={now_ts}&interval=1d"

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    if not data.get("chart", {}).get("result"):
        err_msg = data.get("chart", {}).get("error", {}).get("description", "Unknown error")
        raise ValueError(f"Yahoo Finance returned error for {ticker_symbol}: {err_msg}")

    res = data["chart"]["result"][0]
    timestamps = res.get("timestamp", [])
    quote_dict = res.get("indicators", {}).get("quote", [{}])[0]

    opens = quote_dict.get("open", [])
    highs = quote_dict.get("high", [])
    lows = quote_dict.get("low", [])
    closes = quote_dict.get("close", [])
    volumes = quote_dict.get("volume", [])

    records = []
    for ts, o, h, l, c, v in zip(timestamps, opens, highs, lows, closes, volumes):
        if ts and c is not None:
            close_val = float(c)
            open_val = float(o) if o is not None else close_val
            high_val = float(h) if h is not None else max(open_val, close_val)
            low_val = float(l) if l is not None else min(open_val, close_val)
            vol_val = int(v) if v is not None else 0
            dt_val = datetime.fromtimestamp(ts, tz=timezone.utc).date()
            records.append({
                "quote_date": dt_val,
                "open": open_val,
                "high": high_val,
                "low": low_val,
                "underlying_last": close_val,
                "volume": vol_val
            })

    if not records:
        raise ValueError(f"No valid trading days returned for {ticker_symbol} from Yahoo Finance.")

    df_pl = pl.DataFrame(records).unique(subset=["quote_date"]).sort("quote_date")

    # If it's RFR (^IRX), convert yield percentage to decimal
    if ticker_symbol == "^IRX":
        df_pl = df_pl.with_columns([
            (pl.col("underlying_last") / 100.0).alias("rfr")
        ])
    else:
        try:
            from backtester.signal_engine import add_standard_indicators
            df_pl = add_standard_indicators(df_pl)
        except Exception as e:
            print(f"Warning: could not add standard indicators: {e}")

    os.makedirs(os.path.dirname(output_parquet), exist_ok=True)
    df_pl.write_parquet(output_parquet, compression="snappy")
    print(f"Saved {df_pl.height:,} rows ({df_pl['quote_date'].min()} to {df_pl['quote_date'].max()}) to {output_parquet}")

    csv_output = os.path.splitext(output_parquet)[0] + ".csv"
    df_pl.write_csv(csv_output)
    print(f"Saved CSV copy to {csv_output}")
    return df_pl

def main():
    parser = argparse.ArgumentParser(description="Download OHLCV index historical data from Yahoo Finance.")
    parser.add_argument("--symbol", type=str, default="SPX", help="Symbol to download (SPX, QQQ, SPY, VIX, RFR, or ALL)")
    parser.add_argument("--start", type=str, default="2010-01-01", help="Start date (YYYY-MM-DD)")
    args = parser.parse_args()

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    target_symbol = args.symbol.upper()

    if target_symbol == "ALL":
        symbols_to_run = ["SPX", "QQQ", "SPY", "VIX", "RFR"]
    else:
        symbols_to_run = [target_symbol]

    for sym in symbols_to_run:
        ticker = TICKER_MAP.get(sym, sym)
        folder = "SPX" if sym == "SPX" else sym
        parquet_filename = f"{sym.lower()}_index_history.parquet"
        out_parquet = os.path.join(base_dir, "historical_data", folder, parquet_filename)
        try:
            download_ticker_ohlcv(ticker, args.start, out_parquet)
        except Exception as e:
            print(f"Error downloading {sym} ({ticker}): {e}")

    print("\nDownload finished.")

if __name__ == "__main__":
    main()
