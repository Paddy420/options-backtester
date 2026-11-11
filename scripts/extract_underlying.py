import os
import sys
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backtester.data_service import DataService


def main():
    parser = argparse.ArgumentParser(description="Extract EOD underlying price history from options parquet files via DataService.")
    parser.add_argument("--symbol", type=str, default="SPX", help="Symbol to extract (e.g. SPX, QQQ, SPY)")
    parser.add_argument("--data-dir", type=str, default=None, help="Base historical_data directory")
    args = parser.parse_args()

    base_dir = args.data_dir or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "historical_data")
    service = DataService(base_data_dir=base_dir)
    res = service.extract_underlying_index(symbol=args.symbol.upper())
    print(f"Extracted {res['trading_days']:,} trading days ({res['min_date']} to {res['max_date']}) -> {res['index_file']}")


if __name__ == "__main__":
    main()
