import os
import glob
from datetime import date
import polars as pl
import logging

logger = logging.getLogger(__name__)

class DataManager:
    # Process-wide LRU cache of loaded year day-partition dicts
    # Keyed by (abs_file_path, file_mtime, year) -> day_cache_dict
    _GLOBAL_YEAR_CACHE = {}
    _MAX_CACHED_YEARS = 1

    def __init__(self, options_dir: str):
        self.options_dir = os.path.abspath(options_dir)
        self.active_year = None
        self.df_year = None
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
        if self.active_year == year and self.cached_file is not None:
            return

        file_path = os.path.abspath(self._find_parquet_file(year))
        try:
            mtime = os.path.getmtime(file_path)
        except OSError:
            mtime = 0.0
        cache_key = (file_path, mtime, year)

        if cache_key in DataManager._GLOBAL_YEAR_CACHE:
            cached_days = DataManager._GLOBAL_YEAR_CACHE[cache_key]
            self.df_year = None
            self._day_cache = cached_days
            self.active_year = year
            self.cached_file = file_path
            return

        # Free previous year & evict cache BEFORE collecting the next year to avoid 2-3x RAM spikes
        self.df_year = None
        self._day_cache = {}
        self.active_year = None
        self.cached_file = None
        evicted = False
        while len(DataManager._GLOBAL_YEAR_CACHE) >= DataManager._MAX_CACHED_YEARS:
            oldest_key = next(iter(DataManager._GLOBAL_YEAR_CACHE))
            DataManager._GLOBAL_YEAR_CACHE.pop(oldest_key, None)
            evicted = True
        if evicted:
            try:
                import gc
                gc.collect()
            except Exception:
                pass

        logger.info(f"Loading and caching options data for year {year} from {os.path.basename(file_path)}...")

        df_lazy = pl.scan_parquet(file_path)
        schema = df_lazy.collect_schema()

        # 1. Normalize quote_date and expire_date to pl.Date
        for date_col in ("quote_date", "expire_date"):
            col_type = schema.get(date_col)
            if col_type == pl.Date or str(col_type).startswith("Datetime"):
                df_lazy = df_lazy.with_columns(pl.col(date_col).cast(pl.Date))
            elif col_type in (pl.Utf8, pl.String):
                df_lazy = df_lazy.with_columns([
                    pl.col(date_col).str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                    .fill_null(pl.col(date_col).str.strptime(pl.Date, "%Y%m%d", strict=False))
                    .alias(date_col)
                ])
            else:
                df_lazy = df_lazy.with_columns([
                    pl.col(date_col).cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False).alias(date_col)
                ])

        # 2. Normalize option_type to clean 1-char uppercase ('C', 'P')
        if "option_type" in schema:
            df_lazy = df_lazy.with_columns(
                pl.col("option_type").cast(pl.String).str.to_uppercase().str.slice(0, 1).alias("option_type")
            )

        # Collect full year into memory once, partition by day, and release df_year immediately
        df_year = df_lazy.collect()
        total_rows = df_year.height

        if total_rows > 0:
            raw_parts = df_year.partition_by("quote_date", as_dict=True)
            self._day_cache = {k[0]: v for k, v in raw_parts.items()}
            del raw_parts
        else:
            self._day_cache = {}
        del df_year
        self.df_year = None

        DataManager._GLOBAL_YEAR_CACHE[cache_key] = self._day_cache
        self.active_year = year
        self.cached_file = file_path
        logger.info(f"Loaded {total_rows:,} option contracts for year {year} ({len(self._day_cache)} trading days cached).")

    def get_day_chain(self, date_val: date) -> pl.DataFrame:
        """
        Retrieves the options chain for a specific day from the in-memory partition cache.
        """
        if self.active_year != date_val.year or self.cached_file is None:
            self.load_year(date_val.year)
            
        return self._day_cache.get(date_val, pl.DataFrame())
