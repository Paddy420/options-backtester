import os
import glob
from datetime import date
import polars as pl
import logging

logger = logging.getLogger(__name__)

class DataManager:
    def __init__(self, options_dir: str):
        self.options_dir = os.path.abspath(options_dir)
        self.active_year = None
        self.active_month = None
        self.df_month = pl.DataFrame()
        self.cached_file = None

    def _find_parquet_file(self, year: int) -> str:
        # Look for any file matching *_eod_{year}.parquet or eod_{year}.parquet
        patterns = [
            f"*_eod_{year}.parquet",
            f"eod_{year}.parquet",
            f"*_eod_{year}.PARQUET",
            f"eod_{year}.PARQUET"
        ]
        for pattern in patterns:
            matches = glob.glob(os.path.join(self.options_dir, pattern))
            if matches:
                return matches[0]
        
        # If no direct match, check for case-insensitive matches in directory listing
        if os.path.exists(self.options_dir):
            for filename in os.listdir(self.options_dir):
                name_lower = filename.lower()
                if f"eod_{year}" in name_lower and name_lower.endswith(".parquet"):
                    return os.path.join(self.options_dir, filename)
                    
        raise FileNotFoundError(f"No options parquet file found for year {year} in directory: {self.options_dir}")

    def load_month(self, year: int, month: int) -> None:
        file_path = self._find_parquet_file(year)
        
        # If the file path is different or not loaded, load the full year DataFrame lazily or read it
        # Note: We can read the Parquet file and filter it using Polars for maximum speed.
        logger.info(f"Loading options data for {year}-{month:02d} from {os.path.basename(file_path)}...")
        
        # We read the file and filter immediately to the target month to keep memory footprint minimal.
        # Ensure we cast quote_date and expire_date to Date for consistency.
        df_lazy = pl.scan_parquet(file_path)
        
        # Normalize date column parsing if needed (in case they are stored as strings/ints)
        # Note: In our database they are stored as Dates or can be cast.
        # Let's write a robust filter that handles both Date type and String/Int representations.
        
        # We look at the schema first or just cast.
        schema = df_lazy.collect_schema()
        quote_date_type = schema.get("quote_date")
        
        filter_expr = None
        is_quote_date_temporal = quote_date_type == pl.Date or str(quote_date_type).startswith("Datetime")
        
        if is_quote_date_temporal:
            df_lazy = df_lazy.with_columns(pl.col("quote_date").cast(pl.Date))
            filter_expr = (pl.col("quote_date").dt.year() == year) & (pl.col("quote_date").dt.month() == month)
        elif quote_date_type in (pl.Utf8, pl.String):
            # Format: 'YYYY-MM-DD' or 'YYYYMMDD'
            df_lazy = df_lazy.with_columns([
                pl.col("quote_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                .fill_null(pl.col("quote_date").str.strptime(pl.Date, "%Y%m%d", strict=False))
                .alias("quote_date")
            ])
            filter_expr = (pl.col("quote_date").dt.year() == year) & (pl.col("quote_date").dt.month() == month)
        else:
            # Maybe integer? format YYYYMMDD
            df_lazy = df_lazy.with_columns([
                pl.col("quote_date").cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False).alias("quote_date")
            ])
            filter_expr = (pl.col("quote_date").dt.year() == year) & (pl.col("quote_date").dt.month() == month)

        # Do the same normalization for expire_date
        expire_date_type = schema.get("expire_date")
        is_expire_date_temporal = expire_date_type == pl.Date or str(expire_date_type).startswith("Datetime")
        
        if is_expire_date_temporal:
            df_lazy = df_lazy.with_columns(pl.col("expire_date").cast(pl.Date))
        elif expire_date_type in (pl.Utf8, pl.String):
            df_lazy = df_lazy.with_columns([
                pl.col("expire_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                .fill_null(pl.col("expire_date").str.strptime(pl.Date, "%Y%m%d", strict=False))
                .alias("expire_date")
            ])
        else:
            df_lazy = df_lazy.with_columns([
                pl.col("expire_date").cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False).alias("expire_date")
            ])

        # Cast option_type to String to avoid Categorical vs String expression errors in Polars
        if "option_type" in schema:
            df_lazy = df_lazy.with_columns(pl.col("option_type").cast(pl.String))

        # Execute filter and collect
        self.df_month = df_lazy.filter(filter_expr).collect()
        self.active_year = year
        self.active_month = month
        self.cached_file = file_path
        logger.info(f"Loaded {self.df_month.height:,} option contracts for {year}-{month:02d}.")

    def get_day_chain(self, date_val: date) -> pl.DataFrame:
        """
        Retrieves the options chain for a specific day. Loads the month if not already cached.
        """
        if self.active_year != date_val.year or self.active_month != date_val.month:
            self.load_month(date_val.year, date_val.month)
            
        # Filter in memory (extremely fast)
        df_day = self.df_month.filter(pl.col("quote_date") == date_val)
        return df_day
