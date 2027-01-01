import os
from datetime import date
from typing import Set, List
import polars as pl
import logging
from backtester.config import EntryFilters

logger = logging.getLogger(__name__)

def add_standard_indicators(df: pl.DataFrame) -> pl.DataFrame:
    """
    Precomputes standard technical indicators on an index DataFrame:
      - SMAs: sma_20, sma_50, sma_100, sma_200
      - EMAs: ema_9, ema_21, ema_50
      - ATRs: atr_14, atr_20 (if high and low exist)
      - Returns: return_1d, return_5d
    """
    if "underlying_last" not in df.columns:
        return df

    with_cols = []
    
    # SMAs
    for p in [20, 50, 100, 200]:
        col = f"sma_{p}"
        if col not in df.columns:
            with_cols.append(pl.col("underlying_last").rolling_mean(window_size=p).alias(col))

    # EMAs
    for p in [9, 21, 50]:
        col = f"ema_{p}"
        if col not in df.columns:
            with_cols.append(pl.col("underlying_last").ewm_mean(span=p, adjust=False).alias(col))

    # Returns
    if "return_1d" not in df.columns:
        with_cols.append((pl.col("underlying_last") / pl.col("underlying_last").shift(1) - 1.0).alias("return_1d"))
    if "return_5d" not in df.columns:
        with_cols.append((pl.col("underlying_last") / pl.col("underlying_last").shift(5) - 1.0).alias("return_5d"))

    # ATRs (Wilder True Range)
    if "high" in df.columns and "low" in df.columns:
        prev_close = pl.col("underlying_last").shift(1)
        tr_expr = pl.max_horizontal(
            pl.col("high") - pl.col("low"),
            (pl.col("high") - prev_close).abs(),
            (pl.col("low") - prev_close).abs()
        ).fill_null(pl.col("high") - pl.col("low"))

        for p in [14, 20]:
            col = f"atr_{p}"
            if col not in df.columns:
                atr_col = (
                    tr_expr.rolling_mean(window_size=p, min_samples=1)
                    .forward_fill()
                    .fill_null(1.0)
                )
                atr_col = pl.when(atr_col <= 1e-6).then(1.0).otherwise(atr_col).alias(col)
                with_cols.append(atr_col)

    if with_cols:
        df = df.with_columns(with_cols)

    return df

class SignalEngine:
    _GLOBAL_INDEX_CACHE = {}

    def __init__(self, index_file_path: str, filters: EntryFilters):
        self.index_file_path = os.path.abspath(index_file_path)
        self.filters = filters
        self.df_index = None
        self._cached_index_df = None

    @staticmethod
    def _file_mtime(path: str) -> float:
        try:
            return os.path.getmtime(path) if os.path.exists(path) else 0.0
        except OSError:
            return 0.0

    def _get_cache_key(self) -> tuple:
        base_dir = os.path.dirname(os.path.dirname(self.index_file_path))
        vix_pq = os.path.join(base_dir, "VIX", "vix_index_history.parquet")
        vix_csv = os.path.join(base_dir, "VIX", "vix_index_history.csv")
        vix3m_pq = os.path.join(base_dir, "VIX3M", "vix3m_index_history.parquet")
        vix3m_csv = os.path.join(base_dir, "VIX3M", "vix3m_index_history.csv")
        rfr_pq = os.path.join(base_dir, "RFR", "rfr_index_history.parquet")
        rfr_csv = os.path.join(base_dir, "RFR", "rfr_index_history.csv")
        return (
            self.index_file_path,
            self._file_mtime(self.index_file_path),
            max(self._file_mtime(vix_pq), self._file_mtime(vix_csv)),
            max(self._file_mtime(vix3m_pq), self._file_mtime(vix3m_csv)),
            max(self._file_mtime(rfr_pq), self._file_mtime(rfr_csv)),
        )

    def _merge_vix_data(self, df: pl.DataFrame) -> pl.DataFrame:
        """Loads VIX history from the sibling VIX directory and merges 'vix' onto `df`."""
        try:
            base_dir = os.path.dirname(os.path.dirname(self.index_file_path))
            vix_parquet = os.path.join(base_dir, "VIX", "vix_index_history.parquet")
            vix_csv = os.path.join(base_dir, "VIX", "vix_index_history.csv")

            df_vix = None
            if os.path.exists(vix_parquet):
                df_vix = pl.read_parquet(vix_parquet)
            elif os.path.exists(vix_csv):
                df_vix = pl.read_csv(vix_csv)

            if df_vix is None:
                logger.info("No separate VIX dataset found. Rules referencing 'vix' may trigger auto-download.")
                return df

            vix_date_col = None
            for col in ["quote_date", "date", "Date", "QUOTE_DATE"]:
                if col in df_vix.columns:
                    vix_date_col = col
                    break
            if vix_date_col and vix_date_col != "quote_date":
                df_vix = df_vix.rename({vix_date_col: "quote_date"})

            if df_vix.schema["quote_date"] not in (pl.Date,):
                if df_vix.schema["quote_date"] in (pl.Utf8, pl.String):
                    df_vix = df_vix.with_columns(
                        pl.col("quote_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                        .fill_null(pl.col("quote_date").str.strptime(pl.Date, "%Y%m%d", strict=False))
                    )
                else:
                    df_vix = df_vix.with_columns(
                        pl.col("quote_date").cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False)
                    )

            vix_col = None
            for col in ["vix", "underlying_last", "Close", "close", "VIX"]:
                if col in df_vix.columns:
                    vix_col = col
                    break
            if vix_col:
                df_vix = df_vix.select([
                    pl.col("quote_date"),
                    pl.col(vix_col).cast(pl.Float64).alias("vix")
                ]).unique(subset=["quote_date"], keep="last").sort("quote_date")
                if "vix" in df.columns:
                    df = df.drop("vix")
                df = df.join(df_vix, on="quote_date", how="left")
                df = df.with_columns(pl.col("vix").forward_fill())
                logger.info("Successfully merged VIX data into index history.")
            else:
                logger.warning("VIX data found but no close/vix column identified.")
        except Exception as e:
            logger.warning(f"Failed to load separate VIX dataset: {e}")
        return df

    def _merge_vix3m_data(self, df: pl.DataFrame) -> pl.DataFrame:
        """Loads VIX3M history from the sibling VIX3M directory and merges 'vix3m' onto `df`."""
        try:
            base_dir = os.path.dirname(os.path.dirname(self.index_file_path))
            vix3m_parquet = os.path.join(base_dir, "VIX3M", "vix3m_index_history.parquet")
            vix3m_csv = os.path.join(base_dir, "VIX3M", "vix3m_index_history.csv")

            df_vix3m = None
            if os.path.exists(vix3m_parquet):
                df_vix3m = pl.read_parquet(vix3m_parquet)
            elif os.path.exists(vix3m_csv):
                df_vix3m = pl.read_csv(vix3m_csv)

            if df_vix3m is None:
                logger.info("No separate VIX3M dataset found. Rules referencing 'vix3m' may trigger auto-download.")
                return df

            vix3m_date_col = None
            for col in ["quote_date", "date", "Date", "QUOTE_DATE"]:
                if col in df_vix3m.columns:
                    vix3m_date_col = col
                    break
            if vix3m_date_col and vix3m_date_col != "quote_date":
                df_vix3m = df_vix3m.rename({vix3m_date_col: "quote_date"})

            if df_vix3m.schema["quote_date"] not in (pl.Date,):
                if df_vix3m.schema["quote_date"] in (pl.Utf8, pl.String):
                    df_vix3m = df_vix3m.with_columns(
                        pl.col("quote_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                        .fill_null(pl.col("quote_date").str.strptime(pl.Date, "%Y%m%d", strict=False))
                    )
                else:
                    df_vix3m = df_vix3m.with_columns(
                        pl.col("quote_date").cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False)
                    )

            vix3m_col = None
            for col in ["vix3m", "underlying_last", "Close", "close", "VIX3M"]:
                if col in df_vix3m.columns:
                    vix3m_col = col
                    break
            if vix3m_col:
                df_vix3m = df_vix3m.select([
                    pl.col("quote_date"),
                    pl.col(vix3m_col).cast(pl.Float64).alias("vix3m")
                ]).unique(subset=["quote_date"], keep="last").sort("quote_date")
                if "vix3m" in df.columns:
                    df = df.drop("vix3m")
                df = df.join(df_vix3m, on="quote_date", how="left")
                df = df.with_columns(pl.col("vix3m").forward_fill())
                logger.info("Successfully merged VIX3M data into index history.")
            else:
                logger.warning("VIX3M data found but no close/vix3m column identified.")
        except Exception as e:
            logger.warning(f"Failed to load separate VIX3M dataset: {e}")
        return df

    def _load_index_data(self) -> pl.DataFrame:
        if self._cached_index_df is not None:
            return self._cached_index_df.clone()

        if not os.path.exists(self.index_file_path):
            raise FileNotFoundError(f"Underlying index price file not found: {self.index_file_path}")

        cache_key = self._get_cache_key()
        if cache_key in SignalEngine._GLOBAL_INDEX_CACHE:
            self._cached_index_df = SignalEngine._GLOBAL_INDEX_CACHE[cache_key]
            return self._cached_index_df.clone()

        logger.info(f"Loading underlying index data from {self.index_file_path}...")
        
        ext = os.path.splitext(self.index_file_path)[1].lower()
        if ext == ".parquet":
            df = pl.read_parquet(self.index_file_path)
        elif ext == ".csv":
            df = pl.read_csv(self.index_file_path)
        else:
            raise ValueError(f"Unsupported index file format '{ext}'. Must be .csv or .parquet")

        # Normalize date column
        date_col = None
        for col in ["quote_date", "date", "Date", "QUOTE_DATE"]:
            if col in df.columns:
                date_col = col
                break

        if not date_col:
            raise ValueError(f"Could not find a valid date column in index file. Columns: {df.columns}")

        # Rename date column to quote_date
        if date_col != "quote_date":
            df = df.rename({date_col: "quote_date"})

        # Normalize date column type
        quote_date_type = df.schema["quote_date"]
        if quote_date_type not in (pl.Date,):
            if quote_date_type in (pl.Utf8, pl.String):
                df = df.with_columns([
                    pl.col("quote_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                    .fill_null(pl.col("quote_date").str.strptime(pl.Date, "%Y%m%d", strict=False))
                    .alias("quote_date")
                ])
            else:
                df = df.with_columns([
                    pl.col("quote_date").cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False).alias("quote_date")
                ])

        # Normalize price column (e.g. underlying_last or close)
        price_col = None
        for col in ["underlying_last", "close", "Close", "underlying_price"]:
            if col in df.columns:
                price_col = col
                break
        
        if price_col and price_col != "underlying_last":
            df = df.rename({price_col: "underlying_last"})
        elif not price_col:
            logger.warning("No price column found in index file. Custom price filters might fail.")

        # Normalize high, low, open columns casing if present
        rename_cols = {}
        for c in df.columns:
            cl = c.lower()
            if cl in ("high", "low", "open", "volume") and c != cl:
                rename_cols[c] = cl
        if rename_cols:
            df = df.rename(rename_cols)

        # Sort chronologically BEFORE merging & forward-filling external series to prevent lookahead bias
        df = df.sort("quote_date")

        df = self._merge_vix_data(df)
        df = self._merge_vix3m_data(df)

        # Try loading RFR data separately
        try:
            base_dir = os.path.dirname(os.path.dirname(self.index_file_path))
            rfr_parquet = os.path.join(base_dir, "RFR", "rfr_index_history.parquet")
            rfr_csv = os.path.join(base_dir, "RFR", "rfr_index_history.csv")
            
            df_rfr = None
            if os.path.exists(rfr_parquet):
                df_rfr = pl.read_parquet(rfr_parquet)
            elif os.path.exists(rfr_csv):
                df_rfr = pl.read_csv(rfr_csv)
                
            if df_rfr is not None:
                # Normalize quote_date column in RFR
                rfr_date_col = None
                for col in ["quote_date", "date", "Date", "QUOTE_DATE"]:
                    if col in df_rfr.columns:
                        rfr_date_col = col
                        break
                if rfr_date_col and rfr_date_col != "quote_date":
                    df_rfr = df_rfr.rename({rfr_date_col: "quote_date"})
                
                # Cast quote_date in RFR to Date
                if df_rfr.schema["quote_date"] not in (pl.Date,):
                    if df_rfr.schema["quote_date"] in (pl.Utf8, pl.String):
                        df_rfr = df_rfr.with_columns(
                            pl.col("quote_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                            .fill_null(pl.col("quote_date").str.strptime(pl.Date, "%Y%m%d", strict=False))
                        )
                    else:
                        df_rfr = df_rfr.with_columns(
                            pl.col("quote_date").cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False)
                        )
                
                # Keep only quote_date and rfr columns
                rfr_col = None
                for col in ["rfr", "underlying_last", "Close", "close", "RFR"]:
                    if col in df_rfr.columns:
                        rfr_col = col
                        break
                if rfr_col:
                    df_rfr = df_rfr.select([
                        pl.col("quote_date"),
                        pl.col(rfr_col).cast(pl.Float64).alias("rfr")
                    ]).unique(subset=["quote_date"], keep="last").sort("quote_date")
                    # Defensive normalization: if RFR values are in percentage points (e.g. ^IRX 4.31), convert to decimal
                    max_rfr = df_rfr["rfr"].max()
                    if max_rfr is not None and max_rfr > 0.5:
                        logger.warning(f"RFR dataset appears to be in percentage points (max={max_rfr:.2f}); dividing by 100.0.")
                        df_rfr = df_rfr.with_columns((pl.col("rfr") / 100.0).alias("rfr"))
                    df_rfr = df_rfr.with_columns(pl.col("rfr").clip(lower_bound=0.0).alias("rfr"))
                    # Join with main index df
                    df = df.join(df_rfr, on="quote_date", how="left")
                    # Forward-fill RFR only (no backward_fill lookahead), defaulting early missing values to 0.0
                    df = df.with_columns(pl.col("rfr").forward_fill().fill_null(0.0))
                    logger.info("Successfully merged RFR data into index history.")
                else:
                    logger.warning("RFR data found but no close/rfr column identified.")
            else:
                # Fallback: create rfr column filled with 0.0
                df = df.with_columns(pl.lit(0.0).alias("rfr"))
                logger.info("No separate RFR dataset found. Defaulting RFR to 0%.")
        except Exception as e:
            df = df.with_columns(pl.lit(0.0).alias("rfr"))
            logger.warning(f"Failed to load separate RFR dataset: {e}. Defaulting RFR to 0%.")

        sorted_df = df.sort("quote_date")
        self._cached_index_df = sorted_df
        SignalEngine._GLOBAL_INDEX_CACHE[cache_key] = sorted_df
        return sorted_df.clone()

    def precalculate_indicators(self, rules: List[str]) -> pl.DataFrame:
        """
        Loads index data, parses custom rules for technical indicators,
        and dynamically computes SMA, EMA, and ATR columns in Polars.
        """
        df = self._load_index_data()
        
        from backtester.rule_parser import parse_and_rewrite_rule
        
        all_indicators = {
            "sma": set(),
            "ema": set(),
            "atr": set(),
            "sma_vix": set(),
            "ema_vix": set(),
            "sma_vix3m": set(),
            "ema_vix3m": set(),
        }
        needs_vix = False
        needs_vix3m = False
        for rule in rules:
            try:
                if not rule.strip():
                    continue
                pl_expr_str, _, indicators = parse_and_rewrite_rule(rule)
                if "pl.col('vix')" in pl_expr_str or "pl.col('vix_rank')" in pl_expr_str or "pl.col('vix_ratio')" in pl_expr_str:
                    needs_vix = True
                if "pl.col('vix3m')" in pl_expr_str or "pl.col('vix_ratio')" in pl_expr_str:
                    needs_vix3m = True
                for key in all_indicators:
                    if key in indicators:
                        all_indicators[key].update(indicators[key])
                        if key in ("sma_vix", "ema_vix") and indicators[key]:
                            needs_vix = True
                        if key in ("sma_vix3m", "ema_vix3m") and indicators[key]:
                            needs_vix3m = True
            except Exception as e:
                logger.error(f"Failed to parse rule '{rule}': {e}")
                
        # Include SMA/ATR from standard filters if configured
        if self.filters.distance_to_sma_atr_min is not None or self.filters.distance_to_sma_atr_max is not None:
            all_indicators["sma"].add(self.filters.sma_period)
            all_indicators["atr"].add(self.filters.atr_period)
            
        # 1. Attach standard precomputed indicators if not yet present
        df = add_standard_indicators(df)

        # 2. Check if any requested ATRs are missing from df
        needed_atrs = [p for p in all_indicators["atr"] if f"atr_{p}" not in df.columns]
        tr_expr = None
        if needed_atrs:
            if "high" not in df.columns or "low" not in df.columns or "underlying_last" not in df.columns:
                logger.info(f"ATR requested but high/low missing in index dataset {self.index_file_path}. Attempting automatic download from Yahoo Finance...")
                try:
                    from backtester.data_service import DataService
                    base_name = os.path.basename(self.index_file_path).lower()
                    sym = "SPX"
                    for s in ["spx", "qqq", "spy", "ndx", "rut", "vix"]:
                        if s in base_name:
                            sym = s.upper()
                            break
                    data_dir = os.path.dirname(os.path.dirname(self.index_file_path))
                    ds = DataService(data_dir)
                    ds.download_index_from_yahoo(symbol=sym, start_date="2010-01-01")
                    if os.path.exists(self.index_file_path):
                        reloaded_df = pl.read_parquet(self.index_file_path)
                        rename_cols = {}
                        for c in reloaded_df.columns:
                            cl = c.lower()
                            if cl in ("high", "low", "open", "volume", "underlying_last") and c != cl:
                                rename_cols[c] = cl
                        if rename_cols:
                            reloaded_df = reloaded_df.rename(rename_cols)
                        reloaded_df = add_standard_indicators(reloaded_df)
                        for col in reloaded_df.columns:
                            if col not in df.columns:
                                df = df.join(reloaded_df.select(["quote_date", col]), on="quote_date", how="left")
                        self.df_index = df
                        needed_atrs = [p for p in all_indicators["atr"] if f"atr_{p}" not in df.columns]
                except Exception as auto_err:
                    logger.warning(f"Could not automatically download index OHLC data: {auto_err}")

            if needed_atrs:
                if "high" in df.columns and "low" in df.columns and "underlying_last" in df.columns:
                    prev_close = pl.col("underlying_last").shift(1)
                    tr_expr = pl.max_horizontal(
                        pl.col("high") - pl.col("low"),
                        (pl.col("high") - prev_close).abs(),
                        (pl.col("low") - prev_close).abs()
                    ).fill_null(pl.col("high") - pl.col("low"))
                else:
                    missing = [col for col in ["high", "low", "underlying_last"] if col not in df.columns]
                    raise ValueError(
                        f"ATR-Indikator erfordert echte 'high' und 'low' Spalten in der Index-Datei ({self.index_file_path}). "
                        f"Fehlende Spalten: {missing}. Bitte synchronisiere vollständige OHLC-Indexdaten "
                        "(z.B. via 'Yahoo Finance OHLC laden' im Data-Tab oder lade eine TradingView/Yahoo CSV hoch)."
                    )
            
        with_cols = []
        
        # SMAs (only compute missing periods)
        for p in all_indicators["sma"]:
            if f"sma_{p}" not in df.columns:
                with_cols.append(pl.col("underlying_last").rolling_mean(window_size=p).alias(f"sma_{p}"))
            
        # EMAs (only compute missing periods)
        for p in all_indicators["ema"]:
            if f"ema_{p}" not in df.columns:
                with_cols.append(pl.col("underlying_last").ewm_mean(span=p, adjust=False).alias(f"ema_{p}"))
            
        # ATRs (only compute missing periods; min_samples=1 avoids lookahead backward_fill)
        if tr_expr is not None and needed_atrs:
            for p in needed_atrs:
                atr_col = (
                    tr_expr.rolling_mean(window_size=p, min_samples=1)
                    .forward_fill()
                    .fill_null(1.0)
                )
                atr_col = pl.when(atr_col <= 1e-6).then(1.0).otherwise(atr_col).alias(f"atr_{p}")
                with_cols.append(atr_col)
                
        # VIX indicators
        if needs_vix and "vix" not in df.columns:
            logger.info("VIX requested in rules but 'vix' column is missing. Attempting automatic download from Yahoo Finance...")
            try:
                from backtester.data_service import DataService
                data_dir = os.path.dirname(os.path.dirname(self.index_file_path))
                ds = DataService(data_dir)
                ds.download_index_from_yahoo(symbol="VIX", start_date="2010-01-01")
                df = self._merge_vix_data(df)
                self._cached_index_df = df.clone()
                self.df_index = df
            except Exception as auto_err:
                logger.warning(f"Could not automatically download VIX data: {auto_err}")

            if "vix" not in df.columns:
                data_dir = os.path.dirname(os.path.dirname(self.index_file_path))
                raise ValueError(
                    f"VIX-Daten fehlen für Regelauswertung ({os.path.join(data_dir, 'VIX')}). "
                    "Bitte lade 'VIX' im Data-Tab (Yahoo Finance) herunter."
                )

        if "vix" in df.columns:
            vix_min = pl.col("vix").rolling_min(window_size=252)
            vix_max = pl.col("vix").rolling_max(window_size=252)
            vix_rank_expr = (
                pl.when(vix_min.is_not_null() & vix_max.is_not_null())
                .then(
                    pl.when(vix_max > vix_min)
                    .then((pl.col("vix") - vix_min) / (vix_max - vix_min))
                    .otherwise(0.0)
                )
                .otherwise(None)
                .alias("vix_rank")
            )
            with_cols.append(vix_rank_expr)
            
            # VIX SMAs
            for p in all_indicators.get("sma_vix", []):
                with_cols.append(pl.col("vix").rolling_mean(window_size=p).alias(f"sma_vix_{p}"))
                
            # VIX EMAs
            for p in all_indicators.get("ema_vix", []):
                with_cols.append(pl.col("vix").ewm_mean(span=p, adjust=False).alias(f"ema_vix_{p}"))

        # VIX3M indicators & VIX/VIX3M term structure ratio
        if needs_vix3m and "vix3m" not in df.columns:
            logger.info("VIX3M requested in rules but 'vix3m' column is missing. Attempting automatic download from Yahoo Finance...")
            try:
                from backtester.data_service import DataService
                data_dir = os.path.dirname(os.path.dirname(self.index_file_path))
                ds = DataService(data_dir)
                ds.download_index_from_yahoo(symbol="VIX3M", start_date="2010-01-01")
                df = self._merge_vix3m_data(df)
                self._cached_index_df = df.clone()
                self.df_index = df
            except Exception as auto_err:
                logger.warning(f"Could not automatically download VIX3M data: {auto_err}")

            if "vix3m" not in df.columns:
                data_dir = os.path.dirname(os.path.dirname(self.index_file_path))
                raise ValueError(
                    f"VIX3M-Daten fehlen für Regelauswertung ({os.path.join(data_dir, 'VIX3M')}). "
                    "Bitte lade 'VIX3M' im Data-Tab (Yahoo Finance) herunter."
                )

        if "vix3m" in df.columns:
            for p in all_indicators.get("sma_vix3m", []):
                with_cols.append(pl.col("vix3m").rolling_mean(window_size=p).alias(f"sma_vix3m_{p}"))
            for p in all_indicators.get("ema_vix3m", []):
                with_cols.append(pl.col("vix3m").ewm_mean(span=p, adjust=False).alias(f"ema_vix3m_{p}"))
            if "vix" in df.columns:
                vix_ratio_expr = (
                    pl.when(pl.col("vix3m") > 0)
                    .then(pl.col("vix") / pl.col("vix3m"))
                    .otherwise(None)
                    .alias("vix_ratio")
                )
                with_cols.append(vix_ratio_expr)
                
        if with_cols:
            df = df.with_columns(with_cols)
            
        self.df_index = df
        return df

    def generate_entry_signals(self) -> Set[date]:
        """
        Processes index data and returns a set of dates where entry signals are triggered.
        """
        # Ensure indicators are calculated
        if self.df_index is None:
            self.precalculate_indicators(self.filters.custom_entry_rules)
            
        df = self.df_index
        
        # We start with all dates
        exprs = []
        
        # 1. Weekday Filter
        if self.filters.weekdays:
            polars_weekdays = [w + 1 for w in self.filters.weekdays]
            exprs.append(pl.col("quote_date").dt.weekday().is_in(polars_weekdays))
            
        # 2. Minimum Underlying Price Filter
        if self.filters.min_underlying_price is not None and "underlying_last" in df.columns:
            exprs.append(pl.col("underlying_last") >= self.filters.min_underlying_price)

        # 3. Standard SMA/ATR Distance Filters (backward compatibility)
        if (self.filters.distance_to_sma_atr_min is not None or self.filters.distance_to_sma_atr_max is not None):
            sma_col = f"sma_{self.filters.sma_period}"
            atr_col = f"atr_{self.filters.atr_period}"
            
            if sma_col in df.columns and atr_col in df.columns:
                df = df.with_columns(
                    ((pl.col("underlying_last") - pl.col(sma_col)) / pl.col(atr_col)).alias("distance_to_sma_atr")
                )
                if self.filters.distance_to_sma_atr_min is not None:
                    exprs.append(pl.col("distance_to_sma_atr") >= self.filters.distance_to_sma_atr_min)
                if self.filters.distance_to_sma_atr_max is not None:
                    exprs.append(pl.col("distance_to_sma_atr") <= self.filters.distance_to_sma_atr_max)

        # 4. Custom Entry Rules
        from backtester.rule_parser import parse_and_rewrite_rule

        def _pl_abs(x):
            return x.abs() if isinstance(x, pl.Expr) else abs(x)

        def _pl_round(x, ndigits=0):
            return x.round(int(ndigits)) if isinstance(x, pl.Expr) else round(x, int(ndigits))

        def _pl_min(*args):
            if any(isinstance(a, pl.Expr) for a in args):
                return pl.min_horizontal(*[a if isinstance(a, pl.Expr) else pl.lit(a) for a in args])
            return min(*args)

        def _pl_max(*args):
            if any(isinstance(a, pl.Expr) for a in args):
                return pl.max_horizontal(*[a if isinstance(a, pl.Expr) else pl.lit(a) for a in args])
            return max(*args)

        pl_eval_env = {
            "__builtins__": {},
            "pl": pl,
            "abs": _pl_abs,
            "round": _pl_round,
            "min": _pl_min,
            "max": _pl_max,
        }
        for rule in self.filters.custom_entry_rules:
            if not rule.strip():
                continue
            try:
                pl_expr_str, _, _ = parse_and_rewrite_rule(rule)
                expr = eval(pl_expr_str, pl_eval_env)
                if isinstance(expr, tuple):
                    raise ValueError(f"Rule evaluated to a tuple: {expr}. Ensure you did not use a comma (,) instead of a period (.) for a decimal number.")
                exprs.append(expr)
            except Exception as e:
                logger.error(f"Error evaluating custom entry rule '{rule}': {e}")

        # Apply basic filters
        if exprs:
            # Combine filters with logical AND
            combined_filter = exprs[0]
            for expr in exprs[1:]:
                combined_filter = combined_filter & expr
            df_filtered = df.filter(combined_filter)
        else:
            df_filtered = df

        # Extract signal dates
        signal_dates = set(df_filtered["quote_date"].to_list())
        logger.info(f"Signal Engine generated {len(signal_dates)} entry signal dates.")
        return signal_dates
