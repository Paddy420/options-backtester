import os
import sys
import argparse
import time
import calendar
from datetime import datetime, date, timedelta
import polars as pl
import numpy as np
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Import thetadatadx
try:
    from thetadatadx import Credentials, Config, MarketDataClient, Client
    ThetaDataDxClient = MarketDataClient
    THETADATA_AVAILABLE = True
except Exception:
    THETADATA_AVAILABLE = False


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
    import math
    is_call = str(right).upper().startswith("C")
    if tte <= 0.0 or option_price <= 0.0 or spot <= 0.0 or strike <= 0.0:
        return GreeksResult(None, None, None, None, None, None)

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
        for col in df.columns:
            if col != "date" and df[col].dtype in [pl.Float64, pl.Float32]:
                return df.select([
                    normalize_date_col("date").alias("quote_date"),
                    pl.col(col).cast(pl.Float64).alias("underlying_last")
                ])
        raise ValueError(f"Could not find close price column in underlying data. Columns: {df.columns}")


def fetch_underlying_history_with_retry(tdx, symbol, start_str, end_str, retries=3):
    """
    Fetches underlying EOD history with retries and yfinance fallback.
    """
    is_index = symbol.upper() in ["SPX", "NDX", "RUT", "VIX", "DJX"]
    
    for attempt in range(retries):
        try:
            if is_index:
                print(f"  Fetching index EOD history for {symbol} ({start_str} to {end_str})...")
                return tdx.index_history_eod(symbol, start_str, end_str).to_polars()
            else:
                print(f"  Fetching stock EOD history for {symbol} ({start_str} to {end_str})...")
                return tdx.stock_history_eod(symbol, start_str, end_str).to_polars()
        except Exception as e:
            print(f"  [Warning] Attempt {attempt+1}/{retries} failed to fetch underlying history from ThetaData: {e}")
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
            
    # yfinance fallback
    try:
        yf_symbol = f"^{symbol}" if is_index else symbol
        print(f"  [Info] Falling back to yfinance for {yf_symbol}...")
        start_dt = datetime.strptime(start_str, "%Y%m%d").date()
        end_dt = datetime.strptime(end_str, "%Y%m%d").date()
        
        import pandas as pd
        import yfinance as yf
        hist = yf.download(yf_symbol, start=start_dt - timedelta(days=3), end=end_dt + timedelta(days=3), progress=False)
        hist = hist.reset_index()
        
        # Flatten MultiIndex columns if present
        if isinstance(hist.columns, pd.MultiIndex):
            hist.columns = hist.columns.get_level_values(0)
        elif hasattr(hist.columns, 'levels'):
            hist.columns = hist.columns.get_level_values(0)
            
        pl_hist = pl.from_pandas(hist)
        pl_hist = pl_hist.select([
            pl.col("Date").cast(pl.Date).alias("date"),
            pl.col("Close").cast(pl.Float64).alias("close")
        ])
        return pl_hist.filter((pl.col("date") >= start_dt) & (pl.col("date") <= end_dt))
    except Exception as ex:
        print(f"  [Error] yfinance fallback failed: {ex}")
        raise ex


def compute_row_greeks(row):
    spot, strike, rate, div, dte, bid, ask, op_type = row
    if any(val is None for val in [spot, strike, rate, div, dte, bid, ask, op_type]):
        return (None, None, None, None, None, None)
    price = (bid + ask) / 2.0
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
        return (g.iv, g.delta, g.gamma, g.vega / 100.0, g.theta, g.rho / 100.0)
    except Exception:
        return (None, None, None, None, None, None)


def calculate_greeks(df, rate_df, div_yield=0.0):
    df = df.join(rate_df, on="quote_date", how="left")
    df = df.with_columns(
        pl.col("rate").fill_null(0.045),
        pl.lit(div_yield).alias("div_yield")
    )
    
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
    df = df.with_columns(greeks_df.unnest("map"))
    return df.drop(["rate", "div_yield"])


def get_stored_dates(dest_dir, symbol, year):
    """
    Scans the yearly parquet file to count rows per quote date.
    Returns a dictionary of {date: row_count}.
    """
    file_path = os.path.join(dest_dir, f"{symbol.lower()}_eod_{year}.parquet")
    if not os.path.exists(file_path):
        return {}
        
    try:
        # Load only quote_date and option_type (cheap scan) to count rows per date
        df = pl.scan_parquet(file_path).select("quote_date").collect()
        # Ensure quote_date is parsed as Date for consistency
        df = df.with_columns(normalize_date_col("quote_date"))
        
        counts = df.group_by("quote_date").len().sort("quote_date")
        
        stored_dict = {}
        for row in counts.iter_rows():
            d_val = row[0]
            if isinstance(d_val, datetime):
                d_val = d_val.date()
            stored_dict[d_val] = row[1]
            
        return stored_dict
    except Exception as e:
        print(f"  [Warning] Failed to scan existing file {os.path.basename(file_path)}: {e}")
        print("  Treating this year's file as missing or corrupt.")
        return {}


def rewrite_parquet_removing_week(dest_dir, symbol, iso_year, iso_week, new_week_df):
    """
    Groups new_week_df by year of quote_date, and for each year:
      - Loads the existing parquet file for that year.
      - Filters out any rows whose quote_date falls in the current ISO week.
      - Appends the new data.
      - Saves it back.
    """
    # Group new_week_df by calendar year of quote_date
    new_week_df_with_year = new_week_df.with_columns(
        pl.col("quote_date").dt.year().alias("year")
    )
    years = new_week_df_with_year["year"].unique().to_list()
    
    for year in years:
        year_df = new_week_df_with_year.filter(pl.col("year") == year).drop("year")
        file_path = os.path.join(dest_dir, f"{symbol.lower()}_eod_{year}.parquet")
        
        # Cast schema to align exactly with standard database format
        year_df = year_df.select([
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
        
        if os.path.exists(file_path):
            print(f"  [Info] Loading existing database file {os.path.basename(file_path)}...")
            existing_df = pl.read_parquet(file_path)
            existing_df = existing_df.select(year_df.columns)
            
            # Filter out existing data for the target ISO week
            existing_df = existing_df.with_columns(
                pl.col("quote_date").cast(pl.Date).alias("_temp_date")
            )
            filtered_df = existing_df.filter(
                ~((pl.col("_temp_date").dt.iso_year() == iso_year) & (pl.col("_temp_date").dt.week() == iso_week))
            ).drop("_temp_date")
            
            rows_removed = existing_df.height - filtered_df.height
            if rows_removed > 0:
                print(f"  [Info] Removed {rows_removed:,} outdated/corrupt rows for week {iso_year}-W{iso_week:02d} from {os.path.basename(file_path)}.")
                
            combined_df = pl.concat([filtered_df, year_df], how="vertical")
        else:
            print(f"  [Info] Creating new year file: {os.path.basename(file_path)}")
            combined_df = year_df
            
        # Drop duplicates to ensure strict uniqueness
        combined_df = combined_df.unique(subset=["quote_date", "strike", "expire_date", "option_type"])
        combined_df = combined_df.sort("quote_date", "expire_date", "strike", "option_type")
        
        # Save parquet
        combined_df.write_parquet(file_path, compression="snappy")
        print(f"  [Success] Saved {year_df.height:,} rows to {os.path.basename(file_path)} (Total: {combined_df.height:,} rows)")


def main():
    parser = argparse.ArgumentParser(description="Week-Level Self-Healing Options Data Filler.")
    parser.add_argument("--symbol", type=str, default="SPX", help="Underlying ticker (default: SPX)")
    parser.add_argument("--start-year", type=int, default=2024, help="Year to start filling missing data (default: 2024)")
    parser.add_argument("--div-yield", type=float, default=0.015, help="Dividend yield for Greeks calculation (default: 0.015)")
    parser.add_argument("--limit-month", type=str, help="Limit filling to a single month formatted as YYYY-MM (e.g. 2024-01)")
    parser.add_argument("--mock", action="store_true", help="Run in mock mode (dry run to show missing/complete weeks)")
    
    args = parser.parse_args()
    
    if args.symbol.upper() == "QQQ" and args.div_yield == 0.015:
        print("[Info] Detected QQQ. Adjusting default dividend yield from 0.015 to 0.006.")
        args.div_yield = 0.006
        
    base_dir = os.path.dirname(os.path.abspath(__file__))
    dest_dir = os.path.join(base_dir, "historical_data", args.symbol.upper(), "parquet")
    
    print("==================================================")
    print("   WEEK-LEVEL SELF-HEALING OPTIONS DATA FILLER   ")
    print("==================================================")
    print(f"Symbol:      {args.symbol.upper()}")
    print(f"Start Year:  {args.start_year}")
    print(f"Dest Dir:    {dest_dir}")
    print(f"Mock Mode:   {args.mock}")
    if args.limit_month:
        print(f"Limit Month: {args.limit_month}")
    print("==================================================")
    
    # Initialize ThetaData Client (only if not mock)
    tdx = None
    if not args.mock:
        if not THETADATA_AVAILABLE:
            print("Error: 'thetadatadx' package is not installed. Run in mock mode or install package.")
            sys.exit(1)
            
        email = os.getenv("THETADATA_EMAIL")
        password = os.getenv("THETADATA_PASSWORD")
        if not email or not password:
            print("Error: THETADATA_EMAIL or THETADATA_PASSWORD environment variables not found.")
            sys.exit(1)
            
        print("Connecting to ThetaData...")
        tdx = ThetaDataDxClient(Credentials(email, password), Config.production())
        
    # 1. Fetch SPX trading days from start_year to today
    today = date.today()
    start_dt = date(args.start_year, 1, 1)
    end_dt = today
    
    print("Fetching trading calendar from underlying index close prices...")
    index_df = None
    if args.mock:
        # Dry-run calendar fallback: just business days
        curr = start_dt
        calendar_dates = []
        while curr <= end_dt:
            if curr.weekday() < 5:
                calendar_dates.append(curr)
            curr += timedelta(days=1)
    else:
        # Fetch underlying calendar year-by-year to bypass the 365-day ThetaData limit
        index_dfs = []
        for year in range(args.start_year, today.year + 1):
            y_start_str = f"{year}0101"
            y_end_str = f"{year}1231" if year < today.year else today.strftime("%Y%m%d")
            try:
                y_underlying = fetch_underlying_history_with_retry(tdx, args.symbol, y_start_str, y_end_str)
                y_index = extract_close_price(y_underlying)
                index_dfs.append(y_index)
            except Exception as e:
                print(f"Error fetching trading calendar for year {year}: {e}")
                sys.exit(1)
                
        index_df = pl.concat(index_dfs, how="vertical")
        calendar_dates = sorted(index_df["quote_date"].cast(pl.Date).to_list())
            
    print(f"Detected {len(calendar_dates)} trading days between {start_dt} and {end_dt}.")
    
    # Group trading calendar dates by ISO week: (iso_year, iso_week) -> list of dates
    calendar_weeks = {}
    for d in calendar_dates:
        # Support both date and datetime
        if isinstance(d, datetime):
            d = d.date()
        iso_year, iso_week, _ = d.isocalendar()
        key = (iso_year, iso_week)
        if key not in calendar_weeks:
            calendar_weeks[key] = []
        calendar_weeks[key].append(d)
        
    # 2. Scan local parquet files for present dates
    local_dates_counts = {}
    years_to_scan = sorted(list(set(key[0] for key in calendar_weeks.keys())))
    for y in years_to_scan:
        print(f"Scanning local parquet file for year {y}...")
        y_counts = get_stored_dates(dest_dir, args.symbol, y)
        local_dates_counts.update(y_counts)
        
    # 3. Analyze complete and incomplete weeks
    incomplete_weeks = []
    complete_weeks_count = 0
    
    sorted_week_keys = sorted(calendar_weeks.keys())
    for key in sorted_week_keys:
        iso_year, iso_week = key
        week_str = f"{iso_year}-W{iso_week:02d}"
        week_trading_days = calendar_weeks[key]
        
        # If limit_month is specified, check if any date in this week falls in that month (YYYY-MM)
        if args.limit_month:
            if not any(d.strftime("%Y-%m") == args.limit_month for d in week_trading_days):
                continue
                
        missing_days_in_week = []
        for d in week_trading_days:
            # A day is missing or invalid if it has <= 1000 rows in local counts
            row_count = local_dates_counts.get(d, 0)
            if row_count <= 1000:
                missing_days_in_week.append((d, row_count))
                
        if missing_days_in_week:
            print(f"  [INCOMPLETE] {week_str}: {len(missing_days_in_week)}/{len(week_trading_days)} days missing/mock. Sample missing date: {missing_days_in_week[0][0]} (rows: {missing_days_in_week[0][1]})")
            incomplete_weeks.append((iso_year, iso_week))
        else:
            print(f"  [COMPLETE]   {week_str}: All {len(week_trading_days)} trading days verified.")
            complete_weeks_count += 1
            
    print("--------------------------------------------------")
    print(f"Analysis summary:")
    print(f"  Complete Weeks:   {complete_weeks_count}")
    print(f"  Incomplete Weeks: {len(incomplete_weeks)}")
    print("==================================================")
    
    if not incomplete_weeks:
        print("All datasets are complete! No missing data to pull.")
        sys.exit(0)
        
    if args.mock:
        print("Mock execution complete. Exiting without pulling live data.")
        sys.exit(0)
        
    # 4. Pull and heal incomplete weeks
    print(f"Starting live EOD option data pull for {len(incomplete_weeks)} weeks...")
    
    for idx, (iso_year, iso_week) in enumerate(incomplete_weeks):
        week_str = f"{iso_year}-W{iso_week:02d}"
        week_dates = calendar_weeks[(iso_year, iso_week)]
        
        w_start = min(week_dates)
        w_end = max(week_dates)
        w_start_str = w_start.strftime("%Y%m%d")
        w_end_str = w_end.strftime("%Y%m%d")
        
        print(f"\n[{idx+1}/{len(incomplete_weeks)}] Processing week: {week_str} ({w_start_str} to {w_end_str})...")
        
        # Filter underlying closing prices for this week from calendar
        week_index_df = index_df.filter(
            pl.col("quote_date").is_in(week_dates)
        )
        if week_index_df.height == 0:
            print(f"  [Warning] No trading days in calendar for week {week_str}. Skipping options pull.")
            continue
            
        success = False
        retries = 3
        
        for attempt in range(retries):
            try:
                # A. Fetch SOFR interest rate history
                print(f"  Fetching SOFR interest rate history...")
                try:
                    sofr_ticks = tdx.interest_rate_history_eod("SOFR", w_start_str, w_end_str)
                    week_rate_df = sofr_ticks.to_polars()
                    date_col = "created" if "created" in week_rate_df.columns else "date"
                    week_rate_df = week_rate_df.select([
                        normalize_date_col(date_col).alias("quote_date"),
                        (pl.col("rate").cast(pl.Float64) / 100.0).alias("rate")
                    ])
                except Exception as e:
                    err_msg = str(e).lower()
                    if "transport error" in err_msg or "connection_closed" in err_msg or "connection closed" in err_msg or "connection reset" in err_msg:
                        raise e
                    print(f"    [Warning] Failed to fetch SOFR rate for week {week_str}: {e}. Fallback to 4.5% rate.")
                    week_rate_df = pl.DataFrame(schema={"quote_date": pl.Date, "rate": pl.Float64})
                    
                # B. Fetch SPX options
                print(f"  Fetching {args.symbol} options EOD...")
                ticks = tdx.option_history_eod(args.symbol, "*", w_start_str, w_end_str)
                week_df = ticks.to_polars()
                print(f"    Standard options: {week_df.height:,} contracts")
                
                # C. Fetch SPXW options if SPX
                if args.symbol.upper() == "SPX":
                    print(f"  Fetching SPXW weekly options EOD...")
                    spxw_ticks = tdx.option_history_eod("SPXW", "*", w_start_str, w_end_str)
                    spxw_df = spxw_ticks.to_polars()
                    print(f"    Weekly options: {spxw_df.height:,} contracts")
                    week_df = pl.concat([week_df, spxw_df], how="vertical")
                    
                if week_df.height == 0:
                    raise ValueError(f"No option data returned for week {week_str}")
                    
                # C. Normalize option data fields
                print("  Cleaning and normalizing weekly option chain...")
                week_df = week_df.select([
                    normalize_date_col("date").alias("quote_date"),
                    normalize_date_col("expiration").alias("expire_date"),
                    pl.col("strike").cast(pl.Float64),
                    pl.col("right").cast(pl.String).alias("option_type"),
                    pl.col("close").cast(pl.Float64).alias("last"),
                    pl.col("bid").cast(pl.Float64),
                    pl.col("ask").cast(pl.Float64),
                    pl.col("volume").cast(pl.Int64)
                ])
                
                week_df = week_df.with_columns(
                    pl.col("option_type")
                    .str.to_uppercase()
                    .str.slice(0, 1)
                    .cast(pl.Categorical)
                )
                
                # D. Join index close
                week_df = week_df.join(week_index_df, on="quote_date", how="left")
                week_df = week_df.filter(pl.col("underlying_last").is_not_null())
                
                # E. Calculate DTE and filter
                week_df = week_df.with_columns(
                    ((pl.col("expire_date") - pl.col("quote_date")).dt.total_days()).cast(pl.Float64).alias("dte")
                )
                week_df = week_df.filter(pl.col("dte") > 0)
                
                if week_df.height == 0:
                    raise ValueError(f"No valid option contracts after DTE filtering in week {week_str}")
                    
                # F. Drop duplicates (weekly vs standard overlap on standard Friday expirations)
                week_df = week_df.unique(subset=["quote_date", "expire_date", "strike", "option_type"], keep="first")
                
                # G. Calculate Greeks
                week_df = calculate_greeks(week_df, week_rate_df, args.div_yield)
                
                # H. Write/Rewrite to Parquet
                rewrite_parquet_removing_week(dest_dir, args.symbol, iso_year, iso_week, week_df)
                success = True
                break
                
            except Exception as e:
                print(f"  [Warning] Attempt {attempt+1}/{retries} failed for week {week_str}: {e}")
                if attempt < retries - 1:
                    time.sleep(5)
                else:
                    print(f"  [Error] Failed to process week {week_str} after {retries} attempts.")
                    
        if not success:
            print(f"\n[Fatal Error] Data filler aborted at week {week_str} due to repeated failures.")
            print("Please fix the connection/API issue and re-run the script to resume.")
            sys.exit(1)
            
        # Cooldown sleep to be polite to the server
        time.sleep(2.0)
        
    print("\nData filler execution complete! All incomplete weeks successfully filled.")


if __name__ == "__main__":
    main()
