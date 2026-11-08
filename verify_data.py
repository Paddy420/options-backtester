import os
import glob
import time
import sys
import argparse
import polars as pl
import pyarrow.parquet as pq

# Force UTF-8 stdout encoding for Windows terminal box-drawing characters
if sys.stdout.encoding.lower() != 'utf-8':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')


def verify_dataset(symbol):
    symbol = symbol.upper()
    print(f"=== Options Database Verification: {symbol} (Polars) ===")
    
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    DEST_DIR = os.path.join(BASE_DIR, "historical_data", symbol, "parquet")
    
    parquet_files = glob.glob(os.path.join(DEST_DIR, f"{symbol.lower()}_eod_*.parquet"))
    parquet_files.sort()
    
    if not parquet_files:
        print(f"Error: No Parquet files found in the destination directory: {DEST_DIR}!")
        return
        
    print(f"Found {len(parquet_files)} Parquet files.")
    
    # 1. Row counts via Metadata (ultra-fast)
    total_rows = 0
    for f in parquet_files:
        meta = pq.read_metadata(f)
        f_rows = meta.num_rows
        f_size_mb = os.path.getsize(f) / (1024 * 1024)
        print(f"  {os.path.basename(f)}: {f_rows:,} rows, {f_size_mb:.2f} MB")
        total_rows += f_rows
        
    print(f"Total rows in database: {total_rows:,}")
    
    # 2. Performance & Query verification
    # Find any year to test query performance
    test_year_file = None
    for f in parquet_files:
        if "2023" in f:
            test_year_file = f
            break
    if not test_year_file and parquet_files:
        test_year_file = parquet_files[-1]
        
    if test_year_file and os.path.exists(test_year_file):
        print(f"\nTesting Query Performance on {os.path.basename(test_year_file)}...")
        
        # Benchmark 1: In-Memory Read and Filter
        start_time = time.time()
        df = pl.read_parquet(test_year_file)
        
        # Get a sample date from the file
        test_date = df["quote_date"].head(1)[0]
        import datetime as dt
        if isinstance(test_date, dt.datetime):
            test_date = test_date.date()
        elif hasattr(test_date, "date"):
            test_date = test_date.date()
            
        df_date = df.filter(pl.col("quote_date").cast(pl.Date) == test_date)
        elapsed = (time.time() - start_time) * 1000
        print(f"  Polars Full Load + Filter: Loaded entire file ({len(df):,} rows) and filtered in {elapsed:.2f} ms")
        print(f"  Option contracts on {test_date}: {len(df_date):,}")
        
        # Benchmark 2: Lazy Scan with Filter Pushdown (Zero-RAM load)
        start_lazy = time.time()
        lazy_df = pl.scan_parquet(test_year_file)
        df_date_lazy = lazy_df.filter(pl.col("quote_date").cast(pl.Date) == test_date).collect()
        elapsed_lazy = (time.time() - start_lazy) * 1000
        print(f"  Polars Lazy Scan + Filter pushdown: Loaded matching rows in {elapsed_lazy:.2f} ms")
        
        # Print sample option chain details
        print(f"\nSample Option Chain for {test_date} (Underlying: ${df_date['underlying_last'][0]:.2f}):")
        sample = df_date.sort(["expire_date", "strike", "option_type"]).head(10)
        # Select what columns exist
        cols_to_select = ["quote_date", "expire_date", "strike", "option_type", "bid", "ask", "delta", "gamma", "theta", "implied_volatility"]
        available_cols = [c for c in cols_to_select if c in df.columns]
        print(sample.select(available_cols))
        
        # Check for valid greeks
        if "delta" in df_date.columns:
            valid_greeks = df_date["delta"].is_not_null().sum()
            print(f"\nValidation Checks:")
            print(f"  Greeks coverage on test date: {valid_greeks / len(df_date) * 100:.1f}% of contracts have valid Delta")
        print(f"  option_type column datatype: {df['option_type'].dtype}")
    else:
        print("\nNo files available to test query performance.")


def main():
    parser = argparse.ArgumentParser(description="Verify Parquet database files.")
    parser.add_argument("--symbol", type=str, default="SPX", help="Underlying ticker (default: SPX)")
    args = parser.parse_args()
    
    verify_dataset(args.symbol)


if __name__ == "__main__":
    main()
