import asyncio
import logging
import os
import tempfile
from typing import Any, Callable, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

logger = logging.getLogger(__name__)


class ThetaDataSyncRequest(BaseModel):
    symbol: str = "SPX"
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    mock: bool = False
    sync_target: str = "all"  # 'all', 'index', or 'options'


class ExtractIndexRequest(BaseModel):
    symbol: str = "SPX"


def create_data_router(get_data_service: Callable[[], Any]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/data/status")
    def get_data_status(symbol: str = "SPX"):
        try:
            return get_data_service().get_status(symbol)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @router.get("/api/data/chain")
    def get_data_chain(
        quote_date: str,
        symbol: str = "SPX",
        expire_date: Optional[str] = None,
        option_type: Optional[str] = None,
        min_strike: Optional[float] = None,
        max_strike: Optional[float] = None,
        limit: int = 200,
    ):
        try:
            return get_data_service().get_option_chain(
                quote_date=quote_date,
                symbol=symbol,
                expire_date=expire_date,
                option_type=option_type,
                min_strike=min_strike,
                max_strike=max_strike,
                limit=limit,
            )
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error(f"Error reading option chain for {symbol} on {quote_date}: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/api/data/download-index")
    def download_index_data(symbol: str = "SPX", start_date: str = "2010-01-01"):
        try:
            return get_data_service().download_index_from_yahoo(symbol=symbol, start_date=start_date)
        except Exception as e:
            logger.error(f"Error downloading index data for {symbol}: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/api/data/upload")
    async def upload_parquet_files(
        files: List[UploadFile] = File(...),
        symbol: str = Form("SPX"),
        auto_extract_index: bool = Form(True),
        data_type: str = Form("AUTO"),
        clean_overwrite: bool = Form(False),
    ):
        data_service = get_data_service()
        try:
            results = []
            total_rows = 0
            all_years = set()

            for file in files:
                filename = file.filename or "unknown.parquet"
                suffix = os.path.splitext(filename)[1] or ".parquet"
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    while chunk := await file.read(1024 * 1024):
                        tmp.write(chunk)
                    tmp_path = tmp.name

                try:
                    res = await asyncio.to_thread(
                        data_service.process_and_merge_parquet,
                        file_source=tmp_path,
                        original_filename=filename,
                        symbol=symbol,
                        auto_extract_index=auto_extract_index,
                        data_type=data_type,
                        clean_overwrite=clean_overwrite,
                    )
                    results.append(res)
                    total_rows += res.get("rows_uploaded", res.get("rows_processed", 0))
                    for y in res.get("years_affected", []):
                        all_years.add(y)
                finally:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)

            return {
                "status": "SUCCESS",
                "files_processed": len(files),
                "data_type_requested": data_type,
                "clean_overwrite": clean_overwrite,
                "total_rows_uploaded": total_rows,
                "years_affected": sorted(list(all_years)),
                "details": results,
            }
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.delete("/api/data/file")
    def delete_parquet_file_endpoint(symbol: str = "SPX", filename: str = Query(...)):
        try:
            return get_data_service().delete_parquet_file(symbol=symbol, filename=filename)
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.post("/api/data/prune-mock")
    def prune_mock_days_endpoint(symbol: str = "SPX", min_contracts: int = 100):
        try:
            return get_data_service().prune_incomplete_days(symbol=symbol, min_contracts=min_contracts)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/api/data/sync-thetadata")
    def sync_thetadata_endpoint(req: ThetaDataSyncRequest):
        try:
            return get_data_service().sync_thetadata(
                symbol=req.symbol,
                start_date=req.start_date,
                end_date=req.end_date,
                mock=req.mock,
                sync_target=req.sync_target,
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/api/data/extract-index")
    def extract_index_endpoint(req: ExtractIndexRequest):
        try:
            return get_data_service().extract_underlying_index(symbol=req.symbol)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    return router
