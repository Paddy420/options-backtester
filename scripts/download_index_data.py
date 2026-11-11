import os
import sys
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backtester.data_service import DataService


def main():
    parser = argparse.ArgumentParser(description="Download OHLCV index historical data from Yahoo Finance via DataService.")
    parser.add_argument("--symbol", type=str, default="SPX", help="Symbol to download (SPX, QQQ, SPY, NDX, RUT, or ALL)")
    parser.add_argument("--start", type=str, default="2010-01-01", help="Start date (YYYY-MM-DD)")
    args = parser.parse_args()

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    service = DataService(base_data_dir=os.path.join(base_dir, "historical_data"))
    target_symbol = args.symbol.upper()
    symbols_to_run = ["SPX", "QQQ", "SPY", "NDX", "RUT"] if target_symbol == "ALL" else [target_symbol]

    for sym in symbols_to_run:
        try:
            res = service.download_index_from_yahoo(symbol=sym, start_date=args.start)
            print(f"[{sym}] Downloaded {res['rows']:,} trading days ({res['min_date']} to {res['max_date']}) -> {res['file']}")
        except Exception as e:
            print(f"Error downloading {sym}: {e}")


if __name__ == "__main__":
    main()
