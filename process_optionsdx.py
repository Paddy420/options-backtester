import os
import glob
import subprocess
import shutil
import argparse
import polars as pl

# Schema column definitions
COMMON_COLS = ["quote_date", "underlying_last", "expire_date", "dte", "strike"]
NUMERIC_COLS = ["underlying_last", "dte", "strike", "bid", "ask", "last", "volume", "implied_volatility", "delta", "gamma", "vega", "theta", "rho"]

# Globals configured in main
SYMBOL = "SPX"
SRC_DIR = ""
DEST_DIR = ""
TEMP_EXTRACT_DIR = ""


def clean_and_normalize(txt_file):
    # Read CSV with Polars, parsing empty spaces as nulls
    df = pl.read_csv(txt_file, infer_schema_length=10000, null_values=["", " "])
    
    # Strip brackets and whitespace from column names
    clean_cols = [c.strip().replace("[", "").replace("]", "") for c in df.columns]
    df.columns = clean_cols
    
    # Rename common columns to standard naming
    df = df.rename({
        "QUOTE_DATE": "quote_date",
        "UNDERLYING_LAST": "underlying_last",
        "EXPIRE_DATE": "expire_date",
        "DTE": "dte",
        "STRIKE": "strike"
    })
    
    # Extract Call columns
    call_cols = {
        "C_BID": "bid", "C_ASK": "ask", "C_LAST": "last", "C_VOLUME": "volume", "C_IV": "implied_volatility",
        "C_DELTA": "delta", "C_GAMMA": "gamma", "C_VEGA": "vega", "C_THETA": "theta", "C_RHO": "rho"
    }
    calls = df.select(COMMON_COLS + list(call_cols.keys())).rename(call_cols)
    calls = calls.with_columns(pl.lit("C").alias("option_type"))
    
    # Extract Put columns
    put_cols = {
        "P_BID": "bid", "P_ASK": "ask", "P_LAST": "last", "P_VOLUME": "volume", "P_IV": "implied_volatility",
        "P_DELTA": "delta", "P_GAMMA": "gamma", "P_VEGA": "vega", "P_THETA": "theta", "P_RHO": "rho"
    }
    puts = df.select(COMMON_COLS + list(put_cols.keys())).rename(put_cols)
    puts = puts.with_columns(pl.lit("P").alias("option_type"))
    
    # Combine Calls and Puts
    normalized = pl.concat([calls, puts])
    
    # Convert dates and categories
    normalized = normalized.with_columns([
        pl.col("quote_date").str.strip_chars().str.to_datetime("%Y-%m-%d"),
        pl.col("expire_date").str.strip_chars().str.to_datetime("%Y-%m-%d"),
        pl.col("option_type").cast(pl.Categorical)
    ])
    
    # Cast numeric columns to float/int
    cast_exprs = []
    for col in NUMERIC_COLS:
        if col in normalized.columns:
            expr = pl.col(col)
            # If the column was parsed as String/Utf8, strip spaces first
            if normalized[col].dtype in [pl.String, pl.Utf8]:
                expr = expr.str.strip_chars()
            
            if col == "volume":
                cast_exprs.append(expr.cast(pl.Float64, strict=False).fill_null(0.0).cast(pl.Int64))
            else:
                cast_exprs.append(expr.cast(pl.Float64, strict=False))
                
    normalized = normalized.with_columns(cast_exprs)
    return normalized


def save_to_parquet(df):
    # Group by quote_date's year to write to respective yearly Parquet files
    df_with_year = df.with_columns(pl.col("quote_date").dt.year().alias("year"))
    years = df_with_year["year"].unique().to_list()
    
    for year in years:
        year_df = df_with_year.filter(pl.col("year") == year).drop("year")
        file_path = os.path.join(DEST_DIR, f"{SYMBOL.lower()}_eod_{year}.parquet")
        
        if os.path.exists(file_path):
            existing_df = pl.read_parquet(file_path)
            # Align schemas
            existing_df = existing_df.select(year_df.columns)
            combined_df = pl.concat([existing_df, year_df])
            # Drop duplicates
            combined_df = combined_df.unique(subset=["quote_date", "strike", "expire_date", "option_type"])
        else:
            combined_df = year_df
            
        # Sort values
        combined_df = combined_df.sort(["quote_date", "expire_date", "strike", "option_type"])
        
        # Save to Parquet
        combined_df.write_parquet(file_path, compression="snappy")
        print(f"  Saved {len(year_df):,} rows to {os.path.basename(file_path)} (Total: {len(combined_df):,} rows)")


def process_archive(archive_path):
    print(f"Processing archive: {os.path.basename(archive_path)}")
    os.makedirs(TEMP_EXTRACT_DIR, exist_ok=True)
    
    # Extract using native tar
    subprocess.run(["tar", "-xf", archive_path, "-C", TEMP_EXTRACT_DIR], check=True)
    
    # Process files
    txt_files = glob.glob(os.path.join(TEMP_EXTRACT_DIR, f"{SYMBOL.lower()}_eod_*.txt"))
    txt_files.sort()
    
    for txt_file in txt_files:
        print(f" Parsing EOD file (Polars): {os.path.basename(txt_file)}")
        try:
            normalized = clean_and_normalize(txt_file)
            save_to_parquet(normalized)
        except Exception as e:
            print(f"  Error processing {os.path.basename(txt_file)}: {e}")
            
    # Clean up temp
    shutil.rmtree(TEMP_EXTRACT_DIR)
    print(f"Cleaned up temp files for {os.path.basename(archive_path)}")


def main():
    global SYMBOL, SRC_DIR, DEST_DIR, TEMP_EXTRACT_DIR
    
    parser = argparse.ArgumentParser(description="Process OptionsDX Archives and convert them to yearly Parquet files.")
    parser.add_argument("--symbol", type=str, default="SPX", help="Underlying ticker (default: SPX)")
    args = parser.parse_args()
    
    SYMBOL = args.symbol.upper()
    
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    SRC_DIR = os.path.join(BASE_DIR, "historical_data", SYMBOL, "OptionsDX")
    DEST_DIR = os.path.join(BASE_DIR, "historical_data", SYMBOL, "parquet")
    TEMP_EXTRACT_DIR = os.path.join(BASE_DIR, "temp_extract")
    
    os.makedirs(DEST_DIR, exist_ok=True)
    
    archives = glob.glob(os.path.join(SRC_DIR, f"{SYMBOL.lower()}_eod_*.7z"))
    archives.sort()
    
    print(f"=== OptionsDX Archive Processor ===")
    print(f"Symbol:      {SYMBOL}")
    print(f"Src Dir:     {SRC_DIR}")
    print(f"Dest Dir:    {DEST_DIR}")
    print(f"===================================")
    
    print(f"Found {len(archives)} archives to process.")
    for archive in archives:
        process_archive(archive)
        
    print("\nProcessing complete! All archives processed with Polars.")


if __name__ == "__main__":
    main()
