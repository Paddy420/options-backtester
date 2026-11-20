import os
import sys
import math
import argparse
from datetime import datetime, date, timedelta
import polars as pl
import numpy as np
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Try importing thetadatadx.
THETADATA_IMPORT_ERROR = None
try:
    from thetadatadx import Credentials, Config, MarketDataClient, Client
    ThetaDataDxClient = MarketDataClient
    THETADATA_AVAILABLE = True
except Exception as e:
    THETADATA_AVAILABLE = False
    THETADATA_IMPORT_ERROR = str(e)


# Standard Black-Scholes Greeks Engine with IV Solver
def _norm_cdf(x: float) -> float:
    return (1.0 + math.erf(x / 1.4142135623730951)) / 2.0

def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / 2.5066282746310002

class GreeksResult:
    __slots__ = ("iv", "delta", "gamma", "vega", "theta", "rho")
    def __init__(self, iv, delta, gamma, vega, theta, rho):
        self.iv = iv
        self.delta = delta
        self.gamma = gamma
        self.vega = vega
        self.theta = theta
        self.rho = rho

def bs_price(spot: float, strike: float, rate: float, div_yield: float, tte: float, vol: float, is_call: bool) -> float:
    if tte <= 0.0 or vol <= 0.0:
        return max(0.0, (spot - strike) if is_call else (strike - spot))
    sqrt_t = math.sqrt(tte)
    d1 = (math.log(spot / strike) + (rate - div_yield + 0.5 * vol * vol) * tte) / (vol * sqrt_t)
    d2 = d1 - vol * sqrt_t
    df_r = math.exp(-rate * tte)
    df_q = math.exp(-div_yield * tte)
    if is_call:
        return spot * df_q * _norm_cdf(d1) - strike * df_r * _norm_cdf(d2)
    else:
        return strike * df_r * _norm_cdf(-d2) - spot * df_q * _norm_cdf(-d1)

def all_greeks(spot, strike, rate, div_yield, tte, option_price, right):
    is_call = str(right).upper().startswith("C")
    if tte <= 0.0 or option_price <= 0.0 or spot <= 0.0 or strike <= 0.0:
        return GreeksResult(None, None, None, None, None, None)

    # Solve for Implied Volatility via Bisection
    low_vol, high_vol = 0.01, 4.0
    iv = 0.20
    for _ in range(35):
        mid_vol = (low_vol + high_vol) / 2.0
        p = bs_price(spot, strike, rate, div_yield, tte, mid_vol, is_call)
        if abs(p - option_price) < 1e-4:
            iv = mid_vol
            break
        if p > option_price:
            high_vol = mid_vol
        else:
            low_vol = mid_vol
        iv = mid_vol

    sqrt_t = math.sqrt(tte)
    d1 = (math.log(spot / strike) + (rate - div_yield + 0.5 * iv * iv) * tte) / (iv * sqrt_t)
    d2 = d1 - iv * sqrt_t
    df_r = math.exp(-rate * tte)
    df_q = math.exp(-div_yield * tte)
    pdf_d1 = _norm_pdf(d1)

    if is_call:
        delta = df_q * _norm_cdf(d1)
        theta = (-spot * df_q * pdf_d1 * iv / (2.0 * sqrt_t)
                 - rate * strike * df_r * _norm_cdf(d2)
                 + div_yield * spot * df_q * _norm_cdf(d1)) / 365.25
        rho = (strike * tte * df_r * _norm_cdf(d2)) / 100.0
    else:
        delta = -df_q * _norm_cdf(-d1)
        theta = (-spot * df_q * pdf_d1 * iv / (2.0 * sqrt_t)
                 + rate * strike * df_r * _norm_cdf(-d2)
                 - div_yield * spot * df_q * _norm_cdf(-d1)) / 365.25
        rho = (-strike * tte * df_r * _norm_cdf(-d2)) / 100.0

    gamma = (df_q * pdf_d1) / (spot * iv * sqrt_t)
    vega = (spot * df_q * pdf_d1 * sqrt_t) / 100.0

    return GreeksResult(iv, delta, gamma, vega, theta, rho)


def normalize_date_col(col_name):
    """
    Robustly parses and normalizes date/datetime columns to pl.Date.
    Handles integer YYYYMMDD, string YYYY-MM-DD, string YYYYMMDD, or native Dates.
    """
    return (
        pl.col(col_name)
        .cast(pl.String)
        .str.strptime(pl.Date, "%Y%m%d", strict=False)
        .fill_null(
            pl.col(col_name).cast(pl.String).str.strptime(pl.Date, "%Y-%m-%d", strict=False)
        )
        .fill_null(
            pl.col(col_name).cast(pl.Date, strict=False)
        )
    )


def extract_close_price(df):
    """
    Robustly extracts the closing price of the underlying asset from stock/index data.
    """
    if "close" in df.columns:
        return df.select([
            normalize_date_col("date").alias("quote_date"),
            pl.col("close").cast(pl.Float64).alias("underlying_last")
        ])
    elif "price" in df.columns:
        return df.select([
            normalize_date_col("date").alias("quote_date"),
            pl.col("price").cast(pl.Float64).alias("underlying_last")
        ])
    else:
        # Fallback to the first float column
        for col in df.columns:
            if col != "date" and df[col].dtype in [pl.Float64, pl.Float32]:
                print(f"  [Info] Using column '{col}' as underlying close price.")
                return df.select([
                    normalize_date_col("date").alias("quote_date"),
                    pl.col(col).cast(pl.Float64).alias("underlying_last")
                ])
        raise ValueError(f"Could not find close price column in underlying data. Columns: {df.columns}")


def compute_row_greeks(row):
    """
    Row-by-row worker function for mapping row values to thetadatadx.all_greeks calculator.
    Tuple format: (underlying_last, strike, rate, div_yield, dte, bid, ask, option_type)
    """
    spot, strike, rate, div, dte, bid, ask, op_type = row
    
    if bid is None or ask is None:
        return (None, None, None, None, None, None)
    
    price = (bid + ask) / 2.0
    
    # Validation filters
    if bid <= 0.0 and ask <= 0.0:
        return (None, None, None, None, None, None)
    if price <= 0.0 or dte <= 0 or spot <= 0.0 or strike <= 0.0:
        return (None, None, None, None, None, None)
        
    try:
        g = all_greeks(
            spot=float(spot),
            strike=float(strike),
            rate=float(rate),
            div_yield=float(div),
            tte=float(dte) / 365.25,
            option_price=float(price),
            right=str(op_type)
        )
        return (g.iv, g.delta, g.gamma, g.vega, g.theta, g.rho)
    except Exception:
        return (None, None, None, None, None, None)


def calculate_greeks(df, rate_df, div_yield=0.0):
    """
    Combines options data with interest rates and computes EOD Greeks locally using all_greeks.
    """
    # Join the SOFR rates
    df = df.join(rate_df, on="quote_date", how="left")
    
    # Fill missing SOFR rates with 4.5% default
    df = df.with_columns(
        pl.col("rate").fill_null(0.045),
        pl.lit(div_yield).alias("div_yield")
    )
    
    # Extract the necessary columns for the calculation
    calc_cols = ['underlying_last', 'strike', 'rate', 'div_yield', 'dte', 'bid', 'ask', 'option_type']
    
    schema = {
        'implied_volatility': pl.Float64,
        'delta': pl.Float64,
        'gamma': pl.Float64,
        'vega': pl.Float64,
        'theta': pl.Float64,
        'rho': pl.Float64
    }
    
    print("  Calculating Greeks locally...")
    greeks_df = df.select(calc_cols).map_rows(compute_row_greeks, return_dtype=pl.Struct(schema))
    
    # Merge unnested results back to df
    df = df.with_columns(greeks_df.unnest("map"))
    
    # Scale Vega and Rho to match the 1% change convention of the existing database (divide by 100)
    df = df.with_columns([
        (pl.col("vega") / 100.0).alias("vega"),
        (pl.col("rho") / 100.0).alias("rho")
    ])
    
    # Drop temp columns
    return df.drop(["rate", "div_yield"])


def fetch_underlying_history(tdx, symbol, start_date_str, end_date_str):
    """
    Fetches historical underlying closing prices, supporting stock, index queries,
    and fallback to yfinance if ThetaData gRPC history is restricted (e.g. Free tier).
    """
    is_index = symbol.upper() in ["SPX", "NDX", "RUT", "VIX", "DJX"]
    
    if is_index:
        try:
            print(f"  Fetching index EOD history for {symbol} from ThetaData...")
            return tdx.index_history_eod(symbol, start_date_str, end_date_str).to_polars()
        except Exception as e:
            print(f"  [Warning] Index EOD fetch failed ({e}). Trying yfinance fallback...")
    else:
        try:
            print(f"  Fetching stock EOD history for {symbol} from ThetaData...")
            return tdx.stock_history_eod(symbol, start_date_str, end_date_str).to_polars()
        except Exception as e:
            print(f"  [Warning] Stock EOD fetch failed ({e}). Trying yfinance fallback...")
            
    # yfinance fallback
    try:
        yf_symbol = f"^{symbol}" if is_index else symbol
        print(f"  Fetching underlying close for {yf_symbol} via yfinance...")
        start_dt = datetime.strptime(start_date_str, "%Y%m%d").date()
        end_dt = datetime.strptime(end_date_str, "%Y%m%d").date()
        
        # Pull a slightly wider range to guarantee we capture the dates
        import yfinance as yf
        hist = yf.download(yf_symbol, start=start_dt - timedelta(days=3), end=end_dt + timedelta(days=3), progress=False)
        
        # Reset index and convert to Polars
        hist = hist.reset_index()
        pl_hist = pl.from_pandas(hist)
        
        # Select and format
        pl_hist = pl_hist.select([
            pl.col("Date").cast(pl.Date).alias("date"),
            pl.col("Close").cast(pl.Float64).alias("close")
        ])
        
        # Filter within requested range
        pl_hist = pl_hist.filter((pl.col("date") >= start_dt) & (pl.col("date") <= end_dt))
        return pl_hist
    except Exception as ex:
        print(f"  [Error] yfinance fallback failed: {ex}")
        raise ex


def generate_mock_data(start_date, end_date, symbol):
    """
    Generates synthetic options data and index price to run Greeks calculation offline.
    """
    print("  Generating mock EOD data for offline testing...")
    
    # 1. Generate dates in range
    date_list = []
    curr = start_date
    while curr <= end_date:
        if curr.weekday() < 5:  # Mon-Fri
            date_list.append(curr)
        curr += timedelta(days=1)
        
    if not date_list:
        date_list = [start_date]
        
    # 2. Mock index price
    index_records = []
    for d in date_list:
        index_records.append({
            "quote_date": d,
            "underlying_last": 4100.0 + (d - start_date).days * 1.5
        })
    index_df = pl.DataFrame(index_records)
    
    # 3. Mock interest rates
    rate_records = []
    for d in date_list:
        rate_records.append({
            "quote_date": d,
            "rate": 0.0525  # 5.25%
        })
    rate_df = pl.DataFrame(rate_records)
    
    # 4. Mock options chain for each date
    options_records = []
    for d in date_list:
        spot = 4100.0 + (d - start_date).days * 1.5
        # 1 expiration (e.g., in 10 days)
        expiration = d + timedelta(days=10)
        
        # Strikes around spot
        for strike in [4080.0, 4090.0, 4100.0, 4110.0, 4120.0]:
            # Calls
            options_records.append({
                "quote_date": d,
                "expire_date": expiration,
                "strike": strike,
                "option_type": "C",
                "bid": max(0.1, spot - strike + 5.0),
                "ask": max(0.2, spot - strike + 5.5),
                "last": max(0.15, spot - strike + 5.2),
                "volume": 100
            })
            # Puts
            options_records.append({
                "quote_date": d,
                "expire_date": expiration,
                "strike": strike,
                "option_type": "P",
                "bid": max(0.1, strike - spot + 5.0),
                "ask": max(0.2, strike - spot + 5.5),
                "last": max(0.15, strike - spot + 5.2),
                "volume": 50
            })
            
    options_df = pl.DataFrame(options_records)
    options_df = options_df.with_columns([
        pl.col("quote_date").cast(pl.Date),
        pl.col("expire_date").cast(pl.Date),
        pl.col("option_type").cast(pl.Categorical)
    ])
    
    # Join with index
    df = options_df.join(index_df, on="quote_date", how="left")
    
    # Compute DTE
    df = df.with_columns(
        ((pl.col("expire_date") - pl.col("quote_date")).dt.total_days()).cast(pl.Float64).alias("dte")
    )
    
    return df, rate_df


def save_to_parquet(df, dest_dir, symbol):
    """
    Groups options by year and saves to yearly parquet files, updating/appending existing files.
    """
    os.makedirs(dest_dir, exist_ok=True)
    
    # Cast schema to align exactly with OptionsDX parquet files
    df = df.select([
        pl.col("quote_date").cast(pl.Datetime(time_unit="ns")),
        pl.col("underlying_last").cast(pl.Float64),
        pl.col("expire_date").cast(pl.Datetime(time_unit="ns")),
        pl.col("dte").cast(pl.Float64),
        pl.col("strike").cast(pl.Float64),
        pl.col("bid").cast(pl.Float64),
        pl.col("ask").cast(pl.Float64),
        pl.col("last").cast(pl.Float64),
        pl.col("volume").cast(pl.Int64),
        pl.col("implied_volatility").cast(pl.Float64),
        pl.col("delta").cast(pl.Float64),
        pl.col("gamma").cast(pl.Float64),
        pl.col("vega").cast(pl.Float64),
        pl.col("theta").cast(pl.Float64),
        pl.col("rho").cast(pl.Float64),
        pl.col("option_type").cast(pl.Categorical)
    ])
    
    # Group by quote_date's year
    df_with_year = df.with_columns(pl.col("quote_date").dt.year().alias("year"))
    years = df_with_year["year"].unique().to_list()
    
    for year in years:
        year_df = df_with_year.filter(pl.col("year") == year).drop("year")
        file_path = os.path.join(dest_dir, f"{symbol.lower()}_eod_{year}.parquet")
        
        if os.path.exists(file_path):
            existing_df = pl.read_parquet(file_path)
            # Align schema of existing to be safe
            existing_df = existing_df.select(year_df.columns)
            # Concatenate
            combined_df = pl.concat([existing_df, year_df], how="vertical")
            # Drop duplicates based on quote_date, strike, expire_date, option_type, keeping latest pulled values
            combined_df = combined_df.unique(subset=["quote_date", "strike", "expire_date", "option_type"], keep="last")
        else:
            combined_df = year_df
            
        # Sort chronologically and by strike/type
        combined_df = combined_df.sort("quote_date", "expire_date", "strike", "option_type")
        
        # Write Snappy compressed Parquet
        combined_df.write_parquet(file_path, compression="snappy")
        print(f"  Saved {year_df.height:,} rows to {os.path.basename(file_path)} (Total: {combined_df.height:,} rows)")


def main():
    parser = argparse.ArgumentParser(description="Pull ThetaData EOD Option Prices and Calculate Greeks locally in Polars.")
    parser.add_argument("--start-date", type=str, help="Start Date in YYYY-MM-DD or YYYYMMDD format (default: 1 day ago)")
    parser.add_argument("--end-date", type=str, help="End Date in YYYY-MM-DD or YYYYMMDD format (default: same as start-date)")
    parser.add_argument("--symbol", type=str, default="SPX", help="Underlying ticker (default: SPX)")
    parser.add_argument("--creds-file", type=str, default="creds.txt", help="Path to credentials file (default: creds.txt)")
    parser.add_argument("--dest-dir", type=str, default=None, help="Destination directory for parquet files (default: historical_data/<symbol>/parquet)")
    parser.add_argument("--sync-target", type=str, choices=["all", "index", "options"], default="all", help="Data to sync: 'all', 'index', or 'options' (default: all)")
    parser.add_argument("--div-yield", type=float, default=0.015, help="Annual dividend yield to use in Greeks calculation (default: 0.015 for SPX)")

    parser.add_argument("--mock", action="store_true", help="Run in mock mode to verify calculations and parquet schema offline")
    
    args = parser.parse_args()
    
    # Parse dates
    today = date.today()
    if today.weekday() == 0:  # Monday -> Friday was 3 days ago
        default_start = today - timedelta(days=3)
    elif today.weekday() == 6:  # Sunday -> Friday was 2 days ago
        default_start = today - timedelta(days=2)
    elif today.weekday() == 5:  # Saturday -> Friday was 1 day ago
        default_start = today - timedelta(days=1)
    else:
        default_start = today - timedelta(days=1)
    
    if args.start_date:
        for fmt in ("%Y-%m-%d", "%Y%m%d"):
            try:
                start_dt = datetime.strptime(args.start_date, fmt).date()
                break
            except ValueError:
                continue
        else:
            print(f"Error: Invalid start-date format '{args.start_date}'. Use YYYY-MM-DD or YYYYMMDD.")
            sys.exit(1)
    else:
        start_dt = default_start
        
    if args.end_date:
        for fmt in ("%Y-%m-%d", "%Y%m%d"):
            try:
                end_dt = datetime.strptime(args.end_date, fmt).date()
                break
            except ValueError:
                continue
        else:
            print(f"Error: Invalid end-date format '{args.end_date}'. Use YYYY-MM-DD or YYYYMMDD.")
            sys.exit(1)
    else:
        end_dt = start_dt
        
    if start_dt > end_dt:
        print("Error: Start date must be before or equal to end date.")
        sys.exit(1)
        
    # Check library availability
    if not THETADATA_AVAILABLE and not args.mock:
        err_detail = f" ({THETADATA_IMPORT_ERROR})" if THETADATA_IMPORT_ERROR else ""
        print(f"Error: 'thetadatadx' package is not available{err_detail}. Please run with --mock or install the package first.")
        sys.exit(1)
        
    base_dir = os.path.dirname(os.path.abspath(__file__))
    if args.dest_dir:
        dest_dir = os.path.abspath(args.dest_dir)
    else:
        dest_dir = os.path.join(base_dir, "historical_data", args.symbol.upper(), "parquet")

    
    print(f"=== ThetaData EOD Data Pull & Greeks Engine ===")
    print(f"Symbol:      {args.symbol.upper()}")
    print(f"Sync Target: {args.sync_target.upper()}")
    print(f"Date Range:  {start_dt} to {end_dt}")
    print(f"Dest Dir:    {dest_dir}")
    print(f"Mock Mode:   {args.mock}")
    
    if args.mock:
        df, rate_df = generate_mock_data(start_dt, end_dt, args.symbol)
        if args.sync_target in ["all", "index"]:
            index_df = df.select(["quote_date", "underlying_last"]).unique(subset=["quote_date"]).sort("quote_date")
            index_file = os.path.join(os.path.dirname(dest_dir), f"{args.symbol.lower()}_index_history.parquet")
            os.makedirs(os.path.dirname(index_file), exist_ok=True)
            index_df.write_parquet(index_file)
            print(f"Mock index saved to {os.path.basename(index_file)} ({index_df.height} days)")
            if args.sync_target == "index":
                print("Mock test complete! Index history written successfully.")
                sys.exit(0)

        if args.sync_target in ["all", "options"]:
            df_greeks = calculate_greeks(df, rate_df, args.div_yield)
            save_to_parquet(df_greeks, dest_dir, args.symbol)
            print("Mock test complete! Options parquet file written successfully.")
            sys.exit(0)
        
    # Real Mode Execution

    # Load Credentials
    email = os.getenv("THETADATA_EMAIL")
    password = os.getenv("THETADATA_PASSWORD")
    
    if email and password:
        print("Loading credentials from environment variables...")
        creds = Credentials(email, password)
    elif os.path.exists(args.creds_file):
        print(f"Loading credentials from file: {args.creds_file}...")
        creds = Credentials.from_file(args.creds_file)
    else:
        print(f"Error: No credentials found! Create a {args.creds_file} or set THETADATA_EMAIL/PASSWORD environment variables.")
        sys.exit(1)
        
    # Start Client
    print("Connecting to ThetaData...")
    tdx = ThetaDataDxClient(creds, Config.production())
    
    start_str = start_dt.strftime("%Y%m%d")
    end_str = end_dt.strftime("%Y%m%d")
    
    # 1. Fetch interest rates (SOFR)
    print(f"Fetching SOFR interest rate history...")
    try:
        sofr_ticks = tdx.interest_rate_history_eod("SOFR", start_str, end_str)
        rate_df = sofr_ticks.to_polars()
        date_col = "created" if "created" in rate_df.columns else "date"
        rate_df = rate_df.select([
            normalize_date_col(date_col).alias("quote_date"),
            (pl.col("rate").cast(pl.Float64) / 100.0).alias("rate")
        ])
    except Exception as e:
        print(f"  [Warning] Failed to fetch SOFR rate: {e}. Fallback to 4.5% rate.")
        rate_df = pl.DataFrame(schema={"quote_date": pl.Date, "rate": pl.Float64})
        
    # 2. Fetch underlying index close prices
    try:
        underlying_ticks = fetch_underlying_history(tdx, args.symbol, start_str, end_str)
        index_df = extract_close_price(underlying_ticks)

        # Save index if target is "all" or "index"
        if args.sync_target in ["all", "index"]:
            index_file = os.path.join(os.path.dirname(dest_dir), f"{args.symbol.lower()}_index_history.parquet")
            os.makedirs(os.path.dirname(index_file), exist_ok=True)
            if os.path.exists(index_file):
                existing_idx = pl.read_parquet(index_file)
                combined_idx = pl.concat([existing_idx, index_df], how="diagonal_relaxed").unique(subset=["quote_date"], keep="last").sort("quote_date")
            else:
                combined_idx = index_df
            combined_idx.write_parquet(index_file)
            csv_path = os.path.splitext(index_file)[0] + ".csv"
            combined_idx.write_csv(csv_path)
            print(f"Saved {combined_idx.height:,} index trading days to {os.path.basename(index_file)}")

        if args.sync_target == "index":
            print("\nProcessing complete! Index history fetched and saved successfully.")
            sys.exit(0)
    except Exception as e:
        print(f"Error: Failed to fetch underlying index closing prices: {e}")
        sys.exit(1)

        
    # 3. Pull options EOD date-by-date
    # Since expiration="*" is restricted to single-day queries EOD, we loop through dates
    print(f"Fetching options EOD chain for symbol {args.symbol}...")
    
    # Generate dates list
    curr = start_dt
    date_list = []
    while curr <= end_dt:
        if curr.weekday() < 5:  # Monday-Friday
            date_list.append(curr)
        curr += timedelta(days=1)
        
    all_days_data = []
    
    for d in date_list:
        d_str = d.strftime("%Y%m%d")
        print(f"  Processing date {d}...")
        
        # Check if underlying price exists for this date
        day_index = index_df.filter(pl.col("quote_date") == d)
        if day_index.height == 0:
            print(f"    No underlying index price for {d}. Skipping options pull.")
            continue
            
        try:
            # expiration="*" for all options on this day
            ticks = tdx.option_history_eod(args.symbol, "*", d_str, d_str)
            day_df = ticks.to_polars()
            
            # Fetch weekly options (SPXW) if symbol is SPX to ensure full weekly options coverage
            if args.symbol.upper() == "SPX":
                try:
                    print(f"    Fetching weekly options (SPXW) for {d}...")
                    spxw_ticks = tdx.option_history_eod("SPXW", "*", d_str, d_str)
                    spxw_df = spxw_ticks.to_polars()
                    day_df = pl.concat([day_df, spxw_df], how="vertical")
                except Exception as ex:
                    print(f"    [Warning] Failed to fetch SPXW weekly options: {ex}")
            
            if day_df.height == 0:
                print(f"    No option data found for {d}.")
                continue
                
            # Cast and rename options fields
            day_df = day_df.select([
                normalize_date_col("date").alias("quote_date"),
                normalize_date_col("expiration").alias("expire_date"),
                pl.col("strike").cast(pl.Float64),
                pl.col("right").cast(pl.String).alias("option_type"),
                pl.col("close").cast(pl.Float64).alias("last"),
                pl.col("bid").cast(pl.Float64),
                pl.col("ask").cast(pl.Float64),
                pl.col("volume").cast(pl.Int64)
            ])
            
            # Map option_type to C or P category
            day_df = day_df.with_columns(
                pl.col("option_type")
                .str.to_uppercase()
                .str.slice(0, 1)
                .cast(pl.Categorical)
            )
            
            # Join with index price for this day
            day_df = day_df.join(day_index, on="quote_date", how="left")
            
            # Compute DTE
            day_df = day_df.with_columns(
                ((pl.col("expire_date") - pl.col("quote_date")).dt.total_days()).cast(pl.Float64).alias("dte")
            )
            
            # Filter out 0 DTE or negative DTE to avoid Greeks division by zero
            day_df = day_df.filter(pl.col("dte") > 0)
            
            if day_df.height == 0:
                continue
                
            # Drop duplicate monthly Friday overlaps (prefer monthly SPX standard over SPXW weeklies)
            day_df = day_df.unique(subset=["quote_date", "expire_date", "strike", "option_type"], keep="first")
            
            # Calculate Greeks locally for this day
            day_df = calculate_greeks(day_df, rate_df.filter(pl.col("quote_date") == d), args.div_yield)
            
            all_days_data.append(day_df)
            
        except Exception as e:
            print(f"    Error processing option chain on {d}: {e}")
            continue
            
    if not all_days_data:
        print("Error: No data pulled successfully for the given date range.")
        sys.exit(1)
        
    # Combine all trading days
    full_df = pl.concat(all_days_data, how="vertical")
    
    # Save to Parquet
    save_to_parquet(full_df, dest_dir, args.symbol)
    
    print("\nProcessing complete! Data fetched and saved to Parquet successfully.")


if __name__ == "__main__":
    main()
