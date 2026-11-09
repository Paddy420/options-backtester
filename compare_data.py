import os
import sys
import argparse
from datetime import datetime, date, timedelta
import polars as pl
from dotenv import load_dotenv
import yfinance as yf

# Force UTF-8 stdout encoding for Windows terminal box-drawing characters
if sys.stdout.encoding.lower() != 'utf-8':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

load_dotenv()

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


def compute_row_greeks(row):
    spot, strike, rate, div, dte, bid, ask, op_type = row
    if bid is None or ask is None or bid <= 0.0 or ask <= 0.0:
        return (None, None, None, None, None, None)
    price = (bid + ask) / 2.0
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
        # Scale Vega and Rho by dividing by 100.0 to match the 1% change database convention
        return (g.iv, g.delta, g.gamma, g.vega / 100.0, g.theta, g.rho / 100.0)
    except Exception:
        return (None, None, None, None, None, None)


def calculate_greeks(df, rate_df, div_yield=0.0):
    df = df.join(rate_df, on="quote_date", how="left")
    df = df.with_columns(
        pl.col("rate").fill_null(0.053),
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
    greeks_df = df.select(calc_cols).map_rows(compute_row_greeks, return_dtype=pl.Struct(schema))
    df = df.with_columns(greeks_df.unnest("map"))
    return df.drop(["rate", "div_yield"])


def main():
    parser = argparse.ArgumentParser(description="Compare database option files against live/pulled ThetaData quotes.")
    parser.add_argument("--date", type=str, default="2023-08-16", help="Target quote date to compare (YYYY-MM-DD or YYYYMMDD)")
    parser.add_argument("--symbol", type=str, default="SPX", help="Underlying ticker (default: SPX)")
    parser.add_argument("--div-yield", type=float, default=0.015, help="Dividend yield for Greeks calculation (default: 0.015)")
    args = parser.parse_args()

    if not THETADATA_AVAILABLE:
        print("Error: thetadatadx library is not installed.")
        sys.exit(1)

    # Parse target date
    target_date = None
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            target_date = datetime.strptime(args.date, fmt).date()
            break
        except ValueError:
            continue
    if not target_date:
        print(f"Error: Invalid date format '{args.date}'. Use YYYY-MM-DD or YYYYMMDD.")
        sys.exit(1)

    target_str = target_date.strftime("%Y%m%d")
    year = target_date.year

    # Load Credentials
    email = os.getenv("THETADATA_EMAIL")
    password = os.getenv("THETADATA_PASSWORD")
    if not email or not password:
        print("Error: No credentials found in environment or .env file.")
        sys.exit(1)

    print(f"=== Running Data Comparison for {args.symbol} on {target_date} ===")

    # 1. Load existing database record for this day
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    db_file = os.path.join(BASE_DIR, "historical_data", args.symbol.upper(), "parquet", f"{args.symbol.lower()}_eod_{year}.parquet")
    if not os.path.exists(db_file):
        print(f"Error: Database file {db_file} not found.")
        sys.exit(1)

    db_all = pl.read_parquet(db_file)
    db_day = db_all.filter(pl.col("quote_date").dt.date() == target_date)
    print(f"Database records found: {db_day.height}")
    if db_day.height == 0:
        print(f"Error: No database records found for date {target_date} in {os.path.basename(db_file)}.")
        sys.exit(1)

    # 2. Extract spot price from DB to align timing
    db_spot = db_day["underlying_last"][0]
    print(f"Underlying price (from DB): ${db_spot:.2f}")

    # Create single-day underlying DF
    index_df = pl.DataFrame({
        "quote_date": [target_date],
        "underlying_last": [float(db_spot)]
    })

    # 3. Connect to ThetaData and fetch option chain
    creds = Credentials(email, password)
    tdx = ThetaDataDxClient(creds, Config.production())

    print(f"Fetching {args.symbol} options EOD from ThetaData...")
    try:
        ticks = tdx.option_history_eod(args.symbol.upper(), "*", target_str, target_str)
        pulled_df = ticks.to_polars()
        print(f"  Standard contracts found: {pulled_df.height}")
    except Exception as e:
        print(f"  [Error] Failed to fetch {args.symbol} options: {e}")
        pulled_df = pl.DataFrame()

    # Fetch weekly options (SPXW) if symbol is SPX
    if args.symbol.upper() == "SPX":
        try:
            print("Fetching SPXW weekly options EOD from ThetaData...")
            spxw_ticks = tdx.option_history_eod("SPXW", "*", target_str, target_str)
            spxw_df = spxw_ticks.to_polars()
            print(f"  SPXW weekly contracts found: {spxw_df.height}")
            pulled_df = pl.concat([pulled_df, spxw_df], how="vertical")
        except Exception as e:
            print(f"  [Warning] Failed to fetch SPXW options: {e}")

    print(f"Total ThetaData contracts pulled: {pulled_df.height}")
    if pulled_df.height == 0:
        print("Error: No contracts pulled from ThetaData.")
        sys.exit(1)

    # Normalize pulled option fields
    pulled_df = pulled_df.select([
        normalize_date_col("date").alias("quote_date"),
        normalize_date_col("expiration").alias("expire_date"),
        pl.col("strike").cast(pl.Float64),
        pl.col("right").cast(pl.String).alias("option_type"),
        pl.col("close").cast(pl.Float64).alias("last"),
        pl.col("bid").cast(pl.Float64),
        pl.col("ask").cast(pl.Float64),
        pl.col("volume").cast(pl.Int64)
    ])

    pulled_df = pulled_df.with_columns(
        pl.col("option_type").str.to_uppercase().str.slice(0, 1)
    )

    pulled_df = pulled_df.with_columns(
        ((pl.col("expire_date") - pl.col("quote_date")).dt.total_days()).cast(pl.Float64).alias("dte")
    )
    pulled_df = pulled_df.filter(pl.col("dte") > 0)

    # Drop overlaps
    pulled_df = pulled_df.unique(subset=["quote_date", "expire_date", "strike", "option_type"], keep="first")
    print(f"Pulled contracts after dropping overlaps: {pulled_df.height}")

    # Join with index
    pulled_df = pulled_df.join(index_df, on="quote_date", how="left")

    # Fetch interest rates (SOFR)
    print("Fetching SOFR interest rates...")
    try:
        sofr_ticks = tdx.interest_rate_history_eod("SOFR", target_str, target_str)
        rate_df = sofr_ticks.to_polars()
        date_col = "created" if "created" in rate_df.columns else "date"
        rate_df = rate_df.select([
            normalize_date_col(date_col).alias("quote_date"),
            (pl.col("rate").cast(pl.Float64) / 100.0).alias("rate")
        ])
    except Exception as e:
        print(f"  [Warning] Failed to fetch SOFR rate: {e}. Fallback to 5.3% rate.")
        rate_df = pl.DataFrame({"quote_date": [target_date], "rate": [0.053]})

    # Calculate Greeks
    pulled_df = calculate_greeks(pulled_df, rate_df, div_yield=args.div_yield)

    # Align datatypes in db_day to simplify join
    db_day_aligned = db_day.with_columns([
        pl.col("quote_date").cast(pl.Date),
        pl.col("expire_date").cast(pl.Date),
        pl.col("option_type").cast(pl.String)
    ])

    pulled_aligned = pulled_df.with_columns([
        pl.col("option_type").cast(pl.String)
    ])

    compare_df = db_day_aligned.join(
        pulled_aligned,
        on=["quote_date", "expire_date", "strike", "option_type"],
        how="inner",
        suffix="_pulled"
    )

    print(f"\nMatched Overlapping Contracts: {compare_df.height}")
    if compare_df.height == 0:
        print("Error: No overlapping contracts found. Cannot perform comparison.")
        return

    # Comparison stats helper
    def analyze_diff(df, col_db, col_pulled, name):
        sub = df.select([col_db, col_pulled]).drop_nulls()
        sub = sub.filter(pl.col(col_db).is_not_nan() & pl.col(col_pulled).is_not_nan())
        if sub.height > 0:
            diff = (sub[col_db] - sub[col_pulled]).abs()
            print(f"  {name:18} -> Max Diff: {diff.max():.4f} | Mean Abs Diff: {diff.mean():.4f} | Std Dev: {diff.std():.4f}")
        else:
            print(f"  {name:18} -> No valid data for comparison.")

    # 1. Full Comparison
    print("\n--- 1. Full Dataset Comparison (All matched contracts) ---")
    analyze_diff(compare_df, "bid", "bid_pulled", "Bid")
    analyze_diff(compare_df, "ask", "ask_pulled", "Ask")
    analyze_diff(compare_df, "last", "last_pulled", "Close/Last")
    analyze_diff(compare_df, "implied_volatility", "implied_volatility_pulled", "Implied Vol")
    analyze_diff(compare_df, "delta", "delta_pulled", "Delta")
    analyze_diff(compare_df, "gamma", "gamma_pulled", "Gamma")
    analyze_diff(compare_df, "vega", "vega_pulled", "Vega")
    analyze_diff(compare_df, "theta", "theta_pulled", "Theta")
    analyze_diff(compare_df, "rho", "rho_pulled", "Rho")

    # 2. Filtered Comparison (non-zero liquid bids/asks, valid solved IVs)
    liquid_df = compare_df.filter(
        (pl.col("bid") > 0) & (pl.col("bid_pulled") > 0) &
        (pl.col("ask") > 0) & (pl.col("ask_pulled") > 0) &
        pl.col("implied_volatility").is_not_null() &
        pl.col("implied_volatility_pulled").is_not_null() &
        (pl.col("implied_volatility") > 0.005) & (pl.col("implied_volatility") < 1.0) &
        (pl.col("implied_volatility_pulled") > 0.005) & (pl.col("implied_volatility_pulled") < 1.0)
    )

    print(f"\n--- 2. Liquid Options Comparison (Non-zero quotes, realistic IVs) (Count: {liquid_df.height}) ---")
    if liquid_df.height > 0:
        analyze_diff(liquid_df, "bid", "bid_pulled", "Bid")
        analyze_diff(liquid_df, "ask", "ask_pulled", "Ask")
        analyze_diff(liquid_df, "implied_volatility", "implied_volatility_pulled", "Implied Vol")
        analyze_diff(liquid_df, "delta", "delta_pulled", "Delta")
        analyze_diff(liquid_df, "gamma", "gamma_pulled", "Gamma")
        analyze_diff(liquid_df, "vega", "vega_pulled", "Vega")
        analyze_diff(liquid_df, "theta", "theta_pulled", "Theta")
        analyze_diff(liquid_df, "rho", "rho_pulled", "Rho")
    else:
        print("  No liquid options available for comparison.")

    # 3. Near-the-Money & Near Expiration Comparison
    ntm_df = liquid_df.filter(
        (pl.col("strike") >= db_spot * 0.99) &
        (pl.col("strike") <= db_spot * 1.01) &
        (pl.col("dte") <= 30)
    )
    print(f"\n--- 3. Near-the-Money (NTM) Short-term Options (DTE <= 30, Strike +/-1%) (Count: {ntm_df.height}) ---")
    if ntm_df.height > 0:
        analyze_diff(ntm_df, "bid", "bid_pulled", "Bid")
        analyze_diff(ntm_df, "ask", "ask_pulled", "Ask")
        analyze_diff(ntm_df, "implied_volatility", "implied_volatility_pulled", "Implied Vol")
        analyze_diff(ntm_df, "delta", "delta_pulled", "Delta")
        analyze_diff(ntm_df, "gamma", "gamma_pulled", "Gamma")
        analyze_diff(ntm_df, "vega", "vega_pulled", "Vega")
        analyze_diff(ntm_df, "theta", "theta_pulled", "Theta")
        analyze_diff(ntm_df, "rho", "rho_pulled", "Rho")
    else:
        print("  No near-the-money short-term options found.")

    print("\nValidation complete!")


if __name__ == "__main__":
    main()
