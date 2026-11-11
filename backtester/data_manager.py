import os
import glob
from datetime import date
import polars as pl
import logging

logger = logging.getLogger(__name__)

class DataManager:
    # Process-wide LRU cache of loaded year DataFrames and day partitions
    # Keyed by (abs_file_path, file_mtime, year) -> (df_year, day_cache_dict)
    _GLOBAL_YEAR_CACHE = {}
    _MAX_CACHED_YEARS = 12

    def __init__(self, options_dir: str):
        self.options_dir = os.path.abspath(options_dir)
        self.active_year = None
        self.active_month = None
        self.df_year = None
        self.df_month = pl.DataFrame()
        self.cached_file = None
        self._day_cache = {}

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

    def load_year(self, year: int) -> None:
        """
        Loads and caches options data for an entire year once, avoiding repetitive
        scans and decompressions of multi-gigabyte parquet files.
        """
        if self.active_year == year and self.df_year is not None:
            return

        file_path = os.path.abspath(self._find_parquet_file(year))
        try:
            mtime = os.path.getmtime(file_path)
        except OSError:
            mtime = 0.0
        cache_key = (file_path, mtime, year)

        if cache_key in DataManager._GLOBAL_YEAR_CACHE:
            cached_df, cached_days = DataManager._GLOBAL_YEAR_CACHE[cache_key]
            self.df_year = cached_df
            self._day_cache = cached_days
            self.active_year = year
            self.active_month = None
            self.cached_file = file_path
            return

        logger.info(f"Loading and caching options data for year {year} from {os.path.basename(file_path)}...")

        df_lazy = pl.scan_parquet(file_path)
        schema = df_lazy.collect_schema()
        quote_date_type = schema.get("quote_date")

        # 1. Normalize quote_date to Date
        if quote_date_type == pl.Date or str(quote_date_type).startswith("Datetime"):
            df_lazy = df_lazy.with_columns(pl.col("quote_date").cast(pl.Date))
        elif quote_date_type in (pl.Utf8, pl.String):
            df_lazy = df_lazy.with_columns([
                pl.col("quote_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                .fill_null(pl.col("quote_date").str.strptime(pl.Date, "%Y%m%d", strict=False))
                .alias("quote_date")
            ])
        else:
            df_lazy = df_lazy.with_columns([
                pl.col("quote_date").cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False).alias("quote_date")
            ])

        # 2. Normalize expire_date to Date
        expire_date_type = schema.get("expire_date")
        if expire_date_type == pl.Date or str(expire_date_type).startswith("Datetime"):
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

        # 3. Normalize option_type to clean 1-char uppercase ('C', 'P')
        if "option_type" in schema:
            df_lazy = df_lazy.with_columns(
                pl.col("option_type").cast(pl.String).str.to_uppercase().str.slice(0, 1).alias("option_type")
            )

        # Collect full year into memory once
        df_year = df_lazy.collect()

        # Free previous year
        self.df_year = None
        self._day_cache = {}

        # Build day partition cache for instant O(1) daily lookups
        if df_year.height > 0:
            raw_parts = df_year.partition_by("quote_date", as_dict=True)
            self._day_cache = {k[0]: v for k, v in raw_parts.items()}
        else:
            self._day_cache = {}

        if len(DataManager._GLOBAL_YEAR_CACHE) >= DataManager._MAX_CACHED_YEARS:
            oldest_key = next(iter(DataManager._GLOBAL_YEAR_CACHE))
            DataManager._GLOBAL_YEAR_CACHE.pop(oldest_key, None)
        DataManager._GLOBAL_YEAR_CACHE[cache_key] = (df_year, self._day_cache)

        self.df_year = df_year
        self.active_year = year
        self.active_month = None
        self.cached_file = file_path
        logger.info(f"Loaded {df_year.height:,} option contracts for year {year} ({len(self._day_cache)} trading days cached).")

    def load_month(self, year: int, month: int) -> None:
        """
        Loads the specified month from the cached year DataFrame.
        """
        if self.active_year != year or self.df_year is None:
            self.load_year(year)
        
        self.df_month = self.df_year.filter(pl.col("quote_date").dt.month() == month)
        self.active_month = month
        logger.info(f"Loaded {self.df_month.height:,} option contracts for {year}-{month:02d}.")

    def get_day_chain(self, date_val: date) -> pl.DataFrame:
        """
        Retrieves the options chain for a specific day from the in-memory partition cache.
        """
        if self.active_year != date_val.year or self.df_year is None:
            self.load_year(date_val.year)
            
        return self._day_cache.get(date_val, pl.DataFrame())
