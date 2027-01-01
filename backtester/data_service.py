import os
import glob
import json
import logging
import urllib.parse
import urllib.request
from datetime import datetime, date, timedelta, timezone
from typing import Dict, Any, List, Optional
import polars as pl

logger = logging.getLogger(__name__)

# Standard canonical columns for yearly options parquet files
CANONICAL_COLUMNS = [
    "quote_date",
    "underlying_last",
    "expire_date",
    "dte",
    "strike",
    "bid",
    "ask",
    "last",
    "volume",
    "implied_volatility",
    "delta",
    "gamma",
    "vega",
    "theta",
    "rho",
    "option_type",
]

def normalize_date_column(df: pl.DataFrame, col_name: str, target_alias: Optional[str] = None) -> pl.DataFrame:
    """Robustly parses date / datetime columns from String, Int, Date, or Datetime into pl.Datetime(time_unit='ns')."""
    alias = target_alias or col_name
    dt = df[col_name].dtype
    if dt == pl.Date or str(dt).startswith("Datetime"):
        return df.with_columns(pl.col(col_name).cast(pl.Datetime(time_unit="ns")).alias(alias))

    return df.with_columns(
        pl.col(col_name).cast(pl.String).str.strip_chars()
        .str.to_datetime("%Y-%m-%d", strict=False)
        .fill_null(pl.col(col_name).cast(pl.String).str.strip_chars().str.to_datetime("%Y%m%d", strict=False))
        .fill_null(pl.col(col_name).cast(pl.String).str.strip_chars().str.to_datetime("%Y-%m-%d %H:%M:%S", strict=False))
        .cast(pl.Datetime(time_unit="ns"))
        .alias(alias)
    )


class DataService:
    def __init__(self, base_data_dir: str = "historical_data"):
        self.base_data_dir = os.path.abspath(base_data_dir)

    def get_status(self, symbol: str = "SPX") -> Dict[str, Any]:
        """Returns the status of options parquet files, underlying index files, and ThetaData configuration."""
        sym = symbol.upper()
        symbol_dir = os.path.join(self.base_data_dir, sym)
        parquet_dir = os.path.join(symbol_dir, "parquet")
        os.makedirs(parquet_dir, exist_ok=True)

        parquet_files_info: List[Dict[str, Any]] = []
        total_rows = 0
        total_bytes = 0
        overall_min_date: Optional[str] = None
        overall_max_date: Optional[str] = None

        if os.path.exists(parquet_dir):
            file_paths = glob.glob(os.path.join(parquet_dir, "*.parquet"))
            file_paths.sort()

            for fp in file_paths:
                file_size = os.path.getsize(fp)
                mtime = os.path.getmtime(fp)
                mod_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")

                try:
                    # Quick metadata scan
                    scan = pl.scan_parquet(fp)
                    schema = scan.collect_schema()
                    row_count = scan.select(pl.len()).collect().item()
                    
                    min_date_str = None
                    max_date_str = None
                    if "quote_date" in schema:
                        date_bounds = scan.select([
                            pl.col("quote_date").min().alias("min_d"),
                            pl.col("quote_date").max().alias("max_d")
                        ]).collect()
                        min_d = date_bounds["min_d"][0]
                        max_d = date_bounds["max_d"][0]
                        min_date_str = str(min_d).split("T")[0] if min_d is not None else None
                        max_date_str = str(max_d).split("T")[0] if max_d is not None else None

                        if min_date_str and (overall_min_date is None or min_date_str < overall_min_date):
                            overall_min_date = min_date_str
                        if max_date_str and (overall_max_date is None or max_date_str > overall_max_date):
                            overall_max_date = max_date_str

                    total_rows += row_count
                    total_bytes += file_size

                    # Infer year from filename or min date
                    basename = os.path.basename(fp)
                    year_val = None
                    for part in basename.replace(".parquet", "").split("_"):
                        if part.isdigit() and len(part) == 4:
                            year_val = int(part)
                            break
                    if not year_val and min_date_str:
                        year_val = int(min_date_str[:4])

                    parquet_files_info.append({
                        "filename": basename,
                        "year": year_val,
                        "rows": row_count,
                        "size_bytes": file_size,
                        "size_mb": round(file_size / (1024 * 1024), 2),
                        "min_date": min_date_str,
                        "max_date": max_date_str,
                        "modified_at": mod_str,
                    })
                except Exception as ex:
                    logger.warning(f"Error inspecting {fp}: {ex}")
                    parquet_files_info.append({
                        "filename": os.path.basename(fp),
                        "error": str(ex),
                        "size_bytes": file_size,
                        "size_mb": round(file_size / (1024 * 1024), 2),
                    })

        # Check index file
        index_file_path = os.path.join(symbol_dir, f"{sym.lower()}_index_history.parquet")
        index_info: Dict[str, Any] = {"exists": False, "filename": os.path.basename(index_file_path)}
        if os.path.exists(index_file_path):
            try:
                idx_scan = pl.scan_parquet(index_file_path)
                idx_schema = idx_scan.collect_schema()
                idx_rows = idx_scan.select(pl.len()).collect().item()
                idx_bounds = idx_scan.select([
                    pl.col("quote_date").min().alias("min_d"),
                    pl.col("quote_date").max().alias("max_d")
                ]).collect()
                has_ohlc = ("high" in idx_schema and "low" in idx_schema)
                index_info = {
                    "exists": True,
                    "filename": os.path.basename(index_file_path),
                    "trading_days": idx_rows,
                    "min_date": str(idx_bounds["min_d"][0]).split("T")[0] if idx_bounds["min_d"][0] else None,
                    "max_date": str(idx_bounds["max_d"][0]).split("T")[0] if idx_bounds["max_d"][0] else None,
                    "size_mb": round(os.path.getsize(index_file_path) / (1024 * 1024), 2),
                    "has_ohlc": has_ohlc,
                }
            except Exception as ex:
                index_info["error"] = str(ex)

        # Check ThetaData credentials
        thetadata_email = os.getenv("THETADATA_EMAIL", "")
        has_thetadata_creds = bool(thetadata_email and os.getenv("THETADATA_PASSWORD"))
        creds_file = os.path.join(os.path.dirname(self.base_data_dir), "creds.txt")
        if not has_thetadata_creds and os.path.exists(creds_file):
            has_thetadata_creds = True

        thetadata_available = False
        try:
            import thetadatadx
            thetadata_available = True
        except ImportError:
            pass

        return {
            "symbol": sym,
            "data_directory": parquet_dir,
            "parquet_files": parquet_files_info,
            "total_files": len(parquet_files_info),
            "total_rows": total_rows,
            "total_size_mb": round(total_bytes / (1024 * 1024), 2),
            "date_range": {
                "start": overall_min_date,
                "end": overall_max_date
            },
            "index_file": index_info,
            "thetadata": {
                "installed": thetadata_available,
                "has_credentials": has_thetadata_creds,
                "email": thetadata_email if thetadata_email else None
            }
        }

    def process_and_merge_parquet(
        self,
        file_source,
        original_filename: str,
        symbol: str = "SPX",
        auto_extract_index: bool = True,
        data_type: str = "AUTO",
        clean_overwrite: bool = False
    ) -> Dict[str, Any]:
        """
        Processes an uploaded parquet file (or bytes/buffer), normalizes columns,
        merges it into yearly partitioned files `{symbol.lower()}_eod_{year}.parquet`,
        and automatically updates the underlying index history if requested.
        Supports data_type: 'AUTO', 'OPTIONS' (Option EOD), or 'INDEX' (Index EOD).
        If clean_overwrite is True, existing yearly files for affected years are replaced completely.
        """
        sym = symbol.upper()
        symbol_dir = os.path.join(self.base_data_dir, sym)
        dest_dir = os.path.join(symbol_dir, "parquet")
        os.makedirs(dest_dir, exist_ok=True)

        # Read parquet into polars
        df = pl.read_parquet(file_source)
        if df.height == 0:
            return {"status": "EMPTY", "message": "Uploaded parquet file contains 0 rows."}

        # Normalize column names (strip brackets, whitespace, uppercase/lowercase)
        clean_cols = [c.strip().replace("[", "").replace("]", "") for c in df.columns]
        df.columns = clean_cols

        lower_cols = [c.lower() for c in clean_cols]

        mode = (data_type or "AUTO").upper()
        if mode == "INDEX":
            is_index_file = True
        elif mode == "OPTIONS":
            is_index_file = False
        else:  # AUTO detection
            is_index_file = (
                ("quote_date" in lower_cols or "date" in lower_cols)
                and ("underlying_last" in lower_cols or "close" in lower_cols or "price" in lower_cols)
                and ("strike" not in lower_cols and "c_bid" not in lower_cols)
            )

        if is_index_file:
            date_col = next((c for c in lower_cols if c in ["quote_date", "date", "time"]), None)
            if not date_col:
                # Fallback to the first date-like column
                for col in clean_cols:
                    if df[col].dtype == pl.Date or str(df[col].dtype).startswith("Datetime"):
                        date_col = col.lower()
                        break
            if not date_col:
                raise ValueError(f"Datumsspalte ('quote_date', 'date' oder 'time') in Index-Datei '{original_filename}' nicht gefunden.")

            price_col = next((c for c in lower_cols if c in ["underlying_last", "close", "price"]), None)
            if not price_col:
                # Fallback to first numeric column
                for col in clean_cols:
                    if col.lower() != date_col and df[col].dtype in [pl.Float64, pl.Float32, pl.Int64, pl.Int32]:
                        price_col = col.lower()
                        break
            if not price_col:
                raise ValueError(f"Schlusskurs-Spalte ('underlying_last', 'close', 'price') in Index-Datei '{original_filename}' nicht gefunden.")

            # Find actual casing
            real_date_col = clean_cols[lower_cols.index(date_col)]
            real_price_col = clean_cols[lower_cols.index(price_col)]

            idx_df = normalize_date_column(df, real_date_col, "quote_date")
            select_cols = [
                pl.col("quote_date").cast(pl.Date),
                pl.col(real_price_col).cast(pl.Float64).alias("underlying_last")
            ]
            for col_name, target_alias, col_type in [
                ("open", "open", pl.Float64),
                ("high", "high", pl.Float64),
                ("low", "low", pl.Float64),
                ("volume", "volume", pl.Int64)
            ]:
                if col_name in lower_cols:
                    actual_col = clean_cols[lower_cols.index(col_name)]
                    select_cols.append(pl.col(actual_col).cast(col_type).alias(target_alias))

            idx_df = idx_df.select(select_cols).drop_nulls(subset=["quote_date", "underlying_last"]).unique(subset=["quote_date"]).sort("quote_date")

            index_file_path = os.path.join(symbol_dir, f"{sym.lower()}_index_history.parquet")
            if os.path.exists(index_file_path):
                existing_idx = pl.read_parquet(index_file_path)
                idx_df = pl.concat([existing_idx, idx_df], how="diagonal").unique(subset=["quote_date"], keep="last").sort("quote_date")

            from backtester.signal_engine import add_standard_indicators
            idx_df = add_standard_indicators(idx_df)

            idx_df.write_parquet(index_file_path, compression="snappy")
            # Also save csv
            csv_path = os.path.join(symbol_dir, f"{sym.lower()}_index_history.csv")
            idx_df.write_csv(csv_path)

            return {
                "status": "SUCCESS",
                "file_type": "index",
                "data_type": "INDEX_EOD",
                "symbol": sym,
                "filename": original_filename,
                "rows_processed": idx_df.height,
                "trading_days": idx_df.height,
                "min_date": str(idx_df["quote_date"].min()),
                "max_date": str(idx_df["quote_date"].max()),
                "message": f"Successfully updated index history with {idx_df.height} trading days."
            }

        # Validate options file if explicitly requested
        if mode == "OPTIONS" and ("strike" not in lower_cols and "c_bid" not in lower_cols):
            raise ValueError(f"Datei '{original_filename}' enthält keine Options-Daten (Spalte 'strike' oder 'c_bid' fehlt).")

        # Case 2: Wide OptionsDX format (C_BID, P_BID, etc.)
        if "c_bid" in lower_cols and "p_bid" in lower_cols:
            df = self._normalize_optionsdx_wide(df)
        else:
            # Case 3: Long options format
            df = self._normalize_standard_options(df)


        # Ensure all canonical columns exist
        for col in CANONICAL_COLUMNS:
            if col not in df.columns:
                if col in ["volume"]:
                    df = df.with_columns(pl.lit(0).cast(pl.Int64).alias(col))
                elif col in ["option_type"]:
                    df = df.with_columns(pl.lit("P").cast(pl.Categorical).alias(col))
                else:
                    df = df.with_columns(pl.lit(None).cast(pl.Float64).alias(col))

        # Cast to exact canonical schema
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

        # Group by quote_date's year and merge
        df_with_year = df.with_columns(pl.col("quote_date").dt.year().alias("year"))
        years = df_with_year["year"].unique().to_list()
        years.sort()

        years_updated = []
        total_rows_after = 0

        for year in years:
            year_df = df_with_year.filter(pl.col("year") == year).drop("year")
            file_path = os.path.join(dest_dir, f"{sym.lower()}_eod_{year}.parquet")

            if os.path.exists(file_path) and not clean_overwrite:
                existing_df = pl.read_parquet(file_path)
                existing_df = existing_df.select(year_df.columns)
                combined_df = pl.concat([existing_df, year_df], how="vertical")
                # Deduplicate based on quote_date, strike, expire_date, option_type, keeping latest uploaded values
                combined_df = combined_df.unique(subset=["quote_date", "strike", "expire_date", "option_type"], keep="last")
            else:
                combined_df = year_df

            combined_df = combined_df.sort("quote_date", "expire_date", "strike", "option_type")
            combined_df.write_parquet(file_path, compression="snappy")
            years_updated.append(year)
            total_rows_after += combined_df.height

        # Automatically extract index if requested
        index_updated = False
        trading_days = 0
        if auto_extract_index:
            try:
                idx_res = self.extract_underlying_index(symbol=sym)
                index_updated = True
                trading_days = idx_res.get("trading_days", 0)
            except Exception as e:
                logger.error(f"Failed to auto-extract index: {e}")

        return {
            "status": "SUCCESS",
            "file_type": "options",
            "data_type": "OPTION_EOD",
            "symbol": sym,
            "filename": original_filename,
            "rows_uploaded": df.height,
            "years_affected": years_updated,
            "total_rows_in_affected_years": total_rows_after,
            "index_auto_extracted": index_updated,
            "total_index_trading_days": trading_days,
            "message": f"Successfully merged {df.height:,} option rows across year(s) {years_updated}."
        }

    def _normalize_optionsdx_wide(self, df: pl.DataFrame) -> pl.DataFrame:

        """Transforms OptionsDX wide format (calls and puts on same row) to standard long format."""
        col_map = {c.lower(): c for c in df.columns}
        
        quote_col = col_map.get("quote_date", "quote_date")
        spot_col = col_map.get("underlying_last", "underlying_last")
        expire_col = col_map.get("expire_date", "expire_date")
        dte_col = col_map.get("dte", "dte")
        strike_col = col_map.get("strike", "strike")

        # Normalize dates
        df = normalize_date_column(df, quote_col, "quote_date")
        df = normalize_date_column(df, expire_col, "expire_date")

        common_select = [
            pl.col("quote_date"),
            pl.col(spot_col).cast(pl.Float64).alias("underlying_last"),
            pl.col("expire_date"),
            pl.col(dte_col).cast(pl.Float64).alias("dte"),
            pl.col(strike_col).cast(pl.Float64).alias("strike")
        ]

        def get_sub_df(prefix: str, opt_type: str) -> pl.DataFrame:
            sub = df.select(common_select + [
                pl.col(col_map.get(f"{prefix}_bid", f"{prefix}_bid")).cast(pl.Float64, strict=False).alias("bid"),
                pl.col(col_map.get(f"{prefix}_ask", f"{prefix}_ask")).cast(pl.Float64, strict=False).alias("ask"),
                pl.col(col_map.get(f"{prefix}_last", f"{prefix}_last")).cast(pl.Float64, strict=False).alias("last"),
                pl.col(col_map.get(f"{prefix}_volume", f"{prefix}_volume")).cast(pl.Float64, strict=False).fill_null(0).cast(pl.Int64).alias("volume"),
                pl.col(col_map.get(f"{prefix}_iv", f"{prefix}_iv")).cast(pl.Float64, strict=False).alias("implied_volatility"),
                pl.col(col_map.get(f"{prefix}_delta", f"{prefix}_delta")).cast(pl.Float64, strict=False).alias("delta"),
                pl.col(col_map.get(f"{prefix}_gamma", f"{prefix}_gamma")).cast(pl.Float64, strict=False).alias("gamma"),
                pl.col(col_map.get(f"{prefix}_vega", f"{prefix}_vega")).cast(pl.Float64, strict=False).alias("vega"),
                pl.col(col_map.get(f"{prefix}_theta", f"{prefix}_theta")).cast(pl.Float64, strict=False).alias("theta"),
                pl.col(col_map.get(f"{prefix}_rho", f"{prefix}_rho")).cast(pl.Float64, strict=False).alias("rho"),
            ])
            return sub.with_columns(pl.lit(opt_type).cast(pl.Categorical).alias("option_type"))

        calls = get_sub_df("c", "C")
        puts = get_sub_df("p", "P")
        return pl.concat([calls, puts])

    def _normalize_standard_options(self, df: pl.DataFrame) -> pl.DataFrame:
        """Normalizes standard options dataframe to required schema."""
        lower_cols = {c.lower(): c for c in df.columns}
        
        # Rename aliases if present
        rename_map = {}
        if "date" in lower_cols and "quote_date" not in lower_cols:
            rename_map[lower_cols["date"]] = "quote_date"
        if "expiration" in lower_cols and "expire_date" not in lower_cols:
            rename_map[lower_cols["expiration"]] = "expire_date"
        if "right" in lower_cols and "option_type" not in lower_cols:
            rename_map[lower_cols["right"]] = "option_type"
        if "close" in lower_cols and "last" not in lower_cols:
            rename_map[lower_cols["close"]] = "last"

        if rename_map:
            df = df.rename(rename_map)
            lower_cols = {c.lower(): c for c in df.columns}

        # Normalize dates
        if "quote_date" in lower_cols:
            df = normalize_date_column(df, lower_cols["quote_date"], "quote_date")
        if "expire_date" in lower_cols:
            df = normalize_date_column(df, lower_cols["expire_date"], "expire_date")

        # Calculate DTE if missing
        if "dte" not in lower_cols and "quote_date" in df.columns and "expire_date" in df.columns:
            df = df.with_columns(
                ((pl.col("expire_date").cast(pl.Date) - pl.col("quote_date").cast(pl.Date)).dt.total_days()).cast(pl.Float64).alias("dte")
            )


        # Standardize option_type to 'C' or 'P'
        if "option_type" in lower_cols:
            df = df.with_columns(
                pl.col(lower_cols["option_type"])
                .cast(pl.String)
                .str.to_uppercase()
                .str.slice(0, 1)
                .cast(pl.Categorical)
                .alias("option_type")
            )

        return df

    def extract_underlying_index(self, symbol: str = "SPX") -> Dict[str, Any]:
        """
        Scans all options parquet files in `historical_data/{symbol}/parquet/`
        and extracts the daily EOD underlying price history to `historical_data/{symbol}/{symbol.lower()}_index_history.parquet`.
        """
        sym = symbol.upper()
        symbol_dir = os.path.join(self.base_data_dir, sym)
        parquet_dir = os.path.join(symbol_dir, "parquet")
        output_file = os.path.join(symbol_dir, f"{sym.lower()}_index_history.parquet")

        if not os.path.exists(parquet_dir):
            raise FileNotFoundError(f"Options directory not found: {parquet_dir}")

        parquet_files = glob.glob(os.path.join(parquet_dir, "*.parquet"))
        parquet_files.sort()

        if not parquet_files:
            return {
                "status": "NO_FILES",
                "trading_days": 0,
                "message": f"No parquet files found in {parquet_dir} to extract index from."
            }

        dfs = []
        for f in parquet_files:
            try:
                df_year = (
                    pl.scan_parquet(f)
                    .select(["quote_date", "underlying_last"])
                    .drop_nulls()
                    .unique(subset=["quote_date"])
                    .collect()
                )
                df_year = df_year.with_columns(pl.col("quote_date").cast(pl.Date))
                dfs.append(df_year)
            except Exception as e:
                logger.warning(f"Skipping {f} for index extraction: {e}")

        if not dfs:
            return {"status": "FAILED", "trading_days": 0, "message": "Failed to extract index from options files."}

        df_combined = (
            pl.concat(dfs)
            .unique(subset=["quote_date"])
            .sort("quote_date")
        )

        df_combined.write_parquet(output_file)
        csv_output = os.path.splitext(output_file)[0] + ".csv"
        df_combined.write_csv(csv_output)

        min_d = str(df_combined["quote_date"].min())
        max_d = str(df_combined["quote_date"].max())

        return {
            "status": "SUCCESS",
            "symbol": sym,
            "output_file": output_file,
            "trading_days": df_combined.height,
            "min_date": min_d,
            "max_date": max_d,
            "message": f"Extracted {df_combined.height} trading days ({min_d} to {max_d}) to {os.path.basename(output_file)}"
        }

    def sync_thetadata(
        self,
        symbol: str = "SPX",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        mock: bool = False,
        sync_target: str = "all"
    ) -> Dict[str, Any]:
        """
        Executes the ThetaData EOD data pull and Greeks calculation engine,
        merging with existing Parquet files and updating the index history.
        sync_target: 'all' (Options + Index), 'index' (Index EOD only), 'options' (Option EOD only).
        """
        import sys
        import subprocess

        sym = symbol.upper()
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        script_path = os.path.join(root_dir, "pull_thetadata.py")

        if not os.path.exists(script_path):
            raise FileNotFoundError(f"pull_thetadata.py script not found at {script_path}")

        dest_dir = os.path.join(self.base_data_dir, sym, "parquet")
        os.makedirs(dest_dir, exist_ok=True)

        target = (sync_target or "all").lower()
        cmd = [sys.executable, script_path, "--symbol", sym, "--dest-dir", dest_dir, "--sync-target", target]

        if mock:
            cmd.append("--mock")
        if start_date:
            cmd.extend(["--start-date", start_date])
        if end_date:
            cmd.extend(["--end-date", end_date])

        logger.info(f"Running ThetaData sync: {' '.join(cmd)}")
        result = subprocess.run(
            cmd,
            cwd=root_dir,
            capture_output=True,
            text=True
        )

        log_output = (result.stdout or "") + "\n" + (result.stderr or "")

        if result.returncode != 0:
            return {
                "status": "ERROR",
                "symbol": sym,
                "sync_target": target,
                "exit_code": result.returncode,
                "log": log_output,
                "message": f"ThetaData sync failed with exit code {result.returncode}."
            }

        # Auto-extract index history if options were updated and not index-only
        index_res = None
        if target in ["all", "options"]:
            index_res = self.extract_underlying_index(symbol=sym)

        return {
            "status": "SUCCESS",
            "symbol": sym,
            "sync_target": target,
            "log": log_output,
            "index_result": index_res,
            "message": f"ThetaData sync completed successfully for {sym} (Target: {target})."
        }

    def delete_parquet_file(self, symbol: str, filename: str) -> Dict[str, Any]:
        """
        Safely deletes a specific parquet file for a symbol and refreshes the underlying index.
        """
        sym = symbol.upper()
        clean_name = os.path.basename(filename)
        if not clean_name.endswith(".parquet"):
            raise ValueError(f"Ungültiger Dateiname: {clean_name}")

        target_path = os.path.join(self.base_data_dir, sym, "parquet", clean_name)
        if not os.path.exists(target_path):
            target_path = os.path.join(self.base_data_dir, sym, clean_name)
            if not os.path.exists(target_path):
                raise FileNotFoundError(f"Datei '{clean_name}' für Symbol {sym} nicht gefunden.")

        os.remove(target_path)
        logger.info(f"Deleted parquet file: {target_path}")

        index_status = None
        if "eod" in clean_name.lower():
            try:
                index_status = self.extract_underlying_index(symbol=sym)
            except Exception as e:
                logger.warning(f"Could not refresh index after deleting {clean_name}: {e}")

        return {
            "status": "SUCCESS",
            "symbol": sym,
            "filename": clean_name,
            "message": f"Datei '{clean_name}' erfolgreich gelöscht.",
            "index_refreshed": index_status is not None
        }

    def prune_incomplete_days(self, symbol: str = "SPX", min_contracts: int = 100) -> Dict[str, Any]:
        """
        Detects and removes dummy or corrupted days (e.g. days with < min_contracts contracts,
        such as the 10 mock rows generated during offline testing) from the options archive.
        Also refreshes the underlying index.
        """
        sym = symbol.upper()
        parquet_dir = os.path.join(self.base_data_dir, sym, "parquet")
        if not os.path.exists(parquet_dir):
            return {"status": "NO_DIR", "symbol": sym, "removed_days": [], "message": "Options directory not found."}

        parquet_files = sorted(glob.glob(os.path.join(parquet_dir, "*.parquet")))
        total_rows_removed = 0
        pruned_days = []

        for fp in parquet_files:
            try:
                df = pl.read_parquet(fp)
                if "quote_date" not in df.columns:
                    continue

                # Count rows per date
                counts = df.group_by("quote_date").len()
                bad_dates = counts.filter(pl.col("len") < min_contracts)["quote_date"].to_list()

                if bad_dates:
                    initial_count = df.height
                    df_clean = df.filter(~pl.col("quote_date").is_in(bad_dates))
                    diff = initial_count - df_clean.height
                    total_rows_removed += diff
                    for bd in bad_dates:
                        pruned_days.append(str(bd).split("T")[0])

                    df_clean.write_parquet(fp, compression="snappy")
                    logger.info(f"Pruned {diff} rows for {len(bad_dates)} incomplete days in {os.path.basename(fp)}")
            except Exception as e:
                logger.error(f"Error scanning {fp} for prune: {e}")

        idx_info = self.extract_underlying_index(symbol=sym)

        return {
            "status": "SUCCESS",
            "symbol": sym,
            "total_rows_pruned": total_rows_removed,
            "pruned_dates": sorted(list(set(pruned_days))),
            "index_trading_days": idx_info.get("trading_days", 0),
            "message": f"{total_rows_removed} Dummy/Incomplete Zeilen an {len(pruned_days)} Tagen erfolgreich bereinigt."
        }

    def download_index_from_yahoo(self, symbol: str = "SPX", start_date: str = "2010-01-01") -> Dict[str, Any]:
        """Downloads historical daily OHLCV index bars from Yahoo Finance API and saves them to parquet and csv."""
        sym = symbol.upper()
        ticker_map = {
            "SPX": "^GSPC",
            "QQQ": "QQQ",
            "SPY": "SPY",
            "NDX": "^NDX",
            "RUT": "^RUT",
            "VIX": "^VIX",
            "VIX3M": "^VIX3M",
            "RFR": "^IRX"
        }
        ticker = ticker_map.get(sym, sym)

        try:
            start_dt = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            period1 = int(start_dt.timestamp())
        except Exception:
            period1 = 1262304000  # Default: 2010-01-01

        now_ts = int(datetime.now(timezone.utc).timestamp())
        encoded_ticker = urllib.parse.quote(ticker)
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded_ticker}?period1={period1}&period2={now_ts}&interval=1d"

        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        if not data.get("chart", {}).get("result"):
            err_msg = data.get("chart", {}).get("error", {}).get("description", "Unknown error")
            raise ValueError(f"Yahoo Finance returned error for {ticker}: {err_msg}")

        res = data["chart"]["result"][0]
        timestamps = res.get("timestamp", [])
        quote_dict = res.get("indicators", {}).get("quote", [{}])[0]

        opens = quote_dict.get("open", [])
        highs = quote_dict.get("high", [])
        lows = quote_dict.get("low", [])
        closes = quote_dict.get("close", [])
        volumes = quote_dict.get("volume", [])

        records = []
        for ts, o, h, l, c, v in zip(timestamps, opens, highs, lows, closes, volumes):
            if ts and c is not None:
                close_val = float(c)
                open_val = float(o) if o is not None else close_val
                high_val = float(h) if h is not None else max(open_val, close_val)
                low_val = float(l) if l is not None else min(open_val, close_val)
                if sym == "RFR":
                    # Yahoo ^IRX is quoted in percentage points (e.g. 4.31 = 4.31% p.a.); store as decimal annualized rate
                    close_val = max(0.0, close_val / 100.0)
                    open_val = max(0.0, open_val / 100.0)
                    high_val = max(0.0, high_val / 100.0)
                    low_val = max(0.0, low_val / 100.0)
                vol_val = int(v) if v is not None else 0
                dt_val = datetime.fromtimestamp(ts, tz=timezone.utc).date()
                records.append({
                    "quote_date": dt_val,
                    "open": open_val,
                    "high": high_val,
                    "low": low_val,
                    "underlying_last": close_val,
                    "volume": vol_val
                })

        if not records:
            raise ValueError(f"No valid trading days returned for {ticker} from Yahoo Finance.")

        df = pl.DataFrame(records).unique(subset=["quote_date"]).sort("quote_date")

        from backtester.signal_engine import SignalEngine, add_standard_indicators
        df = add_standard_indicators(df)

        symbol_dir = os.path.join(self.base_data_dir, sym)
        os.makedirs(symbol_dir, exist_ok=True)
        parquet_path = os.path.join(symbol_dir, f"{sym.lower()}_index_history.parquet")
        csv_path = os.path.join(symbol_dir, f"{sym.lower()}_index_history.csv")

        df.write_parquet(parquet_path, compression="snappy")
        df.write_csv(csv_path)
        SignalEngine._GLOBAL_INDEX_CACHE.clear()

        logger.info(f"Successfully downloaded {df.height} OHLCV trading days for {sym} to {parquet_path}")

        return {
            "status": "SUCCESS",
            "symbol": sym,
            "ticker": ticker,
            "trading_days": df.height,
            "min_date": str(df["quote_date"].min()),
            "max_date": str(df["quote_date"].max()),
            "file_path": parquet_path,
            "has_ohlc": True,
            "message": f"{df.height} OHLCV-Handelstage für {sym} ({df['quote_date'].min()} bis {df['quote_date'].max()}) erfolgreich gespeichert."
        }

    def get_option_chain(
        self,
        quote_date: str,
        symbol: str = "SPX",
        expire_date: Optional[str] = None,
        option_type: Optional[str] = None,
        min_strike: Optional[float] = None,
        max_strike: Optional[float] = None,
        limit: int = 200,
    ) -> Dict[str, Any]:
        """Read-only inspection of raw option chain contracts for a specific quote_date."""
        import math
        from datetime import date as dt_date
        from backtester.data_manager import DataManager

        sym = symbol.upper()
        target_date = dt_date.fromisoformat(quote_date.strip())
        target_expire = dt_date.fromisoformat(expire_date.strip()) if expire_date else None
        opt_filter = option_type.strip().upper()[:1] if option_type else None
        if opt_filter and opt_filter not in ("C", "P"):
            raise ValueError(f"Invalid option_type '{option_type}'. Expected 'C' or 'P'.")

        safe_limit = max(1, min(int(limit), 2000))
        parquet_dir = os.path.join(self.base_data_dir, sym, "parquet")
        file_path = DataManager(parquet_dir)._find_parquet_file(target_date.year)

        df_lazy = pl.scan_parquet(file_path)
        schema = df_lazy.collect_schema()

        for date_col in ("quote_date", "expire_date"):
            if date_col not in schema:
                continue
            col_type = schema.get(date_col)
            if col_type == pl.Date or str(col_type).startswith("Datetime"):
                df_lazy = df_lazy.with_columns(pl.col(date_col).cast(pl.Date))
            elif col_type in (pl.Utf8, pl.String):
                df_lazy = df_lazy.with_columns(
                    pl.col(date_col).str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                    .fill_null(pl.col(date_col).str.strptime(pl.Date, "%Y%m%d", strict=False))
                    .alias(date_col)
                )
            else:
                df_lazy = df_lazy.with_columns(
                    pl.col(date_col).cast(pl.String).str.strptime(pl.Date, "%Y%m%d", strict=False).alias(date_col)
                )

        if "option_type" in schema:
            df_lazy = df_lazy.with_columns(
                pl.col("option_type").cast(pl.String).str.to_uppercase().str.slice(0, 1).alias("option_type")
            )

        df_day = df_lazy.filter(pl.col("quote_date") == target_date).collect()
        if df_day.height == 0:
            return {
                "symbol": sym,
                "quote_date": target_date.isoformat(),
                "underlying_last": None,
                "expirations": [],
                "total_matching_rows": 0,
                "returned_rows": 0,
                "contracts": [],
            }

        underlying_last = None
        if "underlying_last" in df_day.columns:
            val = df_day["underlying_last"].drop_nulls().head(1)
            if len(val) > 0:
                u = float(val[0])
                underlying_last = None if math.isnan(u) else u

        expirations = []
        if "expire_date" in df_day.columns:
            expirations = [
                d.isoformat() if hasattr(d, "isoformat") else str(d)
                for d in df_day["expire_date"].drop_nulls().unique().sort().to_list()
            ]

        df_filtered = df_day
        if target_expire is not None and "expire_date" in df_filtered.columns:
            df_filtered = df_filtered.filter(pl.col("expire_date") == target_expire)
        if opt_filter is not None and "option_type" in df_filtered.columns:
            df_filtered = df_filtered.filter(pl.col("option_type") == opt_filter)
        if min_strike is not None and "strike" in df_filtered.columns:
            df_filtered = df_filtered.filter(pl.col("strike") >= float(min_strike))
        if max_strike is not None and "strike" in df_filtered.columns:
            df_filtered = df_filtered.filter(pl.col("strike") <= float(max_strike))

        sort_cols = [c for c in ("expire_date", "option_type", "strike") if c in df_filtered.columns]
        if sort_cols:
            df_filtered = df_filtered.sort(sort_cols)

        total_matching = df_filtered.height
        rows = df_filtered.head(safe_limit).to_dicts()

        clean_rows = []
        for row in rows:
            clean_row = {}
            for k, v in row.items():
                if hasattr(v, "isoformat"):
                    clean_row[k] = v.isoformat()
                elif isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                    clean_row[k] = None
                else:
                    clean_row[k] = v
            clean_rows.append(clean_row)

        return {
            "symbol": sym,
            "quote_date": target_date.isoformat(),
            "underlying_last": underlying_last,
            "expirations": expirations,
            "total_matching_rows": total_matching,
            "returned_rows": len(clean_rows),
            "contracts": clean_rows,
        }




