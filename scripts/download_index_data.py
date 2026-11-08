import os
import argparse
from datetime import datetime, date
import polars as pl
import yfinance as yf

def download_ticker(ticker_symbol: str, start_date_str: str, output_parquet: str):
    print(f"Downloading historical data for {ticker_symbol} starting from {start_date_str}...")
    
    # Download from Yahoo Finance
    df_pd = yf.download(ticker_symbol, start=start_date_str, progress=False)
    
    if df_pd.empty:
        raise ValueError(f"No data returned for ticker {ticker_symbol} from yfinance.")
    
    # Reset index to bring Date as a column
    df_pd = df_pd.reset_index()
    
    # Flatten MultiIndex columns if present (sometimes yfinance returns a multi-index for columns)
    if hasattr(df_pd.columns, 'levels') or isinstance(df_pd.columns, type(pl.DataFrame)):
        # If columns is a MultiIndex, join levels or select the first level
        df_pd.columns = [col[0] if isinstance(col, tuple) else col for col in df_pd.columns]
    
    # Convert pandas DataFrame to Polars DataFrame
    df_pl = pl.from_pandas(df_pd)
    
    # Map and rename standard columns: Date, Open, High, Low, Close, Volume
    # Ensure they are case-insensitive or fallback
    col_mapping = {}
    for col in df_pl.columns:
        col_lower = col.lower()
        if col_lower == "date":
            col_mapping[col] = "quote_date"
        elif col_lower == "open":
            col_mapping[col] = "open"
        elif col_lower == "high":
            col_mapping[col] = "high"
        elif col_lower == "low":
            col_mapping[col] = "low"
        elif col_lower in ("close", "adj close"):
            # If both Close and Adj Close are present, "Close" is usually preferred for index level
            if col_lower == "close" or "close" not in col_mapping.values():
                col_mapping[col] = "underlying_last"
        elif col_lower == "volume":
            col_mapping[col] = "volume"
            
    df_pl = df_pl.rename(col_mapping)
    
    # Select only the columns we need
    required_cols = ["quote_date", "open", "high", "low", "underlying_last", "volume"]
    df_pl = df_pl.select(required_cols)
    
    # Ensure date column is parsed to pl.Date
    df_pl = df_pl.with_columns(pl.col("quote_date").cast(pl.Date))
    
    # Cast numeric columns to float64, volume to int64
    df_pl = df_pl.with_columns([
        pl.col("open").cast(pl.Float64),
        pl.col("high").cast(pl.Float64),
        pl.col("low").cast(pl.Float64),
        pl.col("underlying_last").cast(pl.Float64),
        pl.col("volume").cast(pl.Int64)
    ])
    
    # Sort chronologically and drop duplicates
    df_pl = df_pl.unique(subset=["quote_date"]).sort("quote_date")
    
    # Write to Parquet
    os.makedirs(os.path.dirname(output_parquet), exist_ok=True)
    df_pl.write_parquet(output_parquet, compression="snappy")
    print(f"Saved {df_pl.height:,} rows to {output_parquet}")
    
    # Write to CSV
    csv_output = os.path.splitext(output_parquet)[0] + ".csv"
    df_pl.write_csv(csv_output)
    print(f"Saved CSV copy to {csv_output}")

def main():
    parser = argparse.ArgumentParser(description="Download index historical data from Yahoo Finance.")
    parser.add_argument("--start", type=str, default="2000-01-01", help="Start date (YYYY-MM-DD)")
    args = parser.parse_args()
    
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    
    # SPX download
    spx_parquet = os.path.join(base_dir, "historical_data", "SPX", "spx_index_history.parquet")
    download_ticker("^SPX", args.start, spx_parquet)
    
    # QQQ download
    qqq_parquet = os.path.join(base_dir, "historical_data", "QQQ", "qqq_index_history.parquet")
    download_ticker("QQQ", args.start, qqq_parquet)
    
    # SPY download
    spy_parquet = os.path.join(base_dir, "historical_data", "SPY", "spy_index_history.parquet")
    download_ticker("SPY", args.start, spy_parquet)
    
    # VIX download
    vix_parquet = os.path.join(base_dir, "historical_data", "VIX", "vix_index_history.parquet")
    download_ticker("^VIX", args.start, vix_parquet)
    
    # RFR (Treasury yield) download
    rfr_parquet = os.path.join(base_dir, "historical_data", "RFR", "rfr_index_history.parquet")
    download_ticker("^IRX", args.start, rfr_parquet)
    
    # Post-process RFR to rename underlying_last to rfr and scale by 1/100
    if os.path.exists(rfr_parquet):
        print("Post-processing RFR data (converting percent to decimal and renaming column)...")
        df_rfr = pl.read_parquet(rfr_parquet)
        # Rename underlying_last to rfr
        df_rfr = df_rfr.rename({"underlying_last": "rfr"})
        # Divide by 100 to convert from percent (e.g. 5.2) to decimal (0.052)
        df_rfr = df_rfr.with_columns((pl.col("rfr") / 100.0).alias("rfr"))
        # Save back
        df_rfr.write_parquet(rfr_parquet, compression="snappy")
        df_rfr.write_csv(os.path.splitext(rfr_parquet)[0] + ".csv")
        print(f"Processed RFR saved to {rfr_parquet}")
        
    print("\nIndex historical data download complete!")

if __name__ == "__main__":
    main()
