import os
import glob
import argparse
import polars as pl

def main():
    parser = argparse.ArgumentParser(description="Extract EOD underlying price history from options parquet files.")
    parser.add_argument("--options-dir", type=str, default="historical_data/SPX/parquet", help="Path to options parquet files")
    parser.add_argument("--output-file", type=str, default="historical_data/SPX/spx_index_history.parquet", help="Path to write the extracted index history")
    args = parser.parse_args()

    options_dir = os.path.abspath(args.options_dir)
    output_file = os.path.abspath(args.output_file)

    if not os.path.exists(options_dir):
        print(f"Error: Options directory not found: {options_dir}")
        return

    print(f"Scanning {options_dir} for parquet files...")
    parquet_files = glob.glob(os.path.join(options_dir, "*.parquet"))
    parquet_files.sort()

    if not parquet_files:
        print("Error: No parquet files found in the directory.")
        return

    dfs = []
    for f in parquet_files:
        print(f"Scanning {os.path.basename(f)}...")
        # Lazily scan, select quote_date and underlying_last, drop duplicates, and collect
        df_year = (
            pl.scan_parquet(f)
            .select(["quote_date", "underlying_last"])
            .drop_nulls()
            .unique(subset=["quote_date"])
            .collect()
        )
        # Cast quote_date to Date type just in case it is Datetime
        df_year = df_year.with_columns(pl.col("quote_date").cast(pl.Date))
        dfs.append(df_year)

    print("Aggregating historical index data...")
    df_combined = pl.concat(dfs)
    
    # Sort and remove duplicates (in case of overlaps between yearly files)
    df_combined = (
        df_combined
        .unique(subset=["quote_date"])
        .sort("quote_date")
    )

    print(f"Extracted {df_combined.height} trading days.")
    
    # Create output directory if it doesn't exist
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    
    # Save as parquet
    df_combined.write_parquet(output_file)
    print(f"Successfully saved underlying index history to: {output_file}")
    
    # Also save as CSV for easy inspection
    csv_output = os.path.splitext(output_file)[0] + ".csv"
    df_combined.write_csv(csv_output)
    print(f"Successfully saved underlying index history copy to: {csv_output}")

if __name__ == "__main__":
    main()
