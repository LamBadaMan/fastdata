"""DataFrames -> HTTP responses: Arrow IPC for the client, JSON for Swagger and curl.

The caller picks Arrow with `Accept: application/vnd.apache.arrow.stream`; everything else
gets JSON (a list of records, dates as ISO strings, NaN as null). Arrow keeps the column types.
BQL results are a JSON envelope: {"names", "errors", "format", "frames"}, where each frame is
a list of records (json) or a base64 Arrow IPC stream (arrow).
"""

import base64
import io

import polars as pl
import polars.selectors as cs
from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.bloomberg import BqlResult

from .warnings import HEADER, header_value

ARROW = "application/vnd.apache.arrow.stream"

OPENAPI_FRAME = {
    200: {
        "description": f"A list of records as JSON, or an Arrow IPC stream with `Accept: {ARROW}`.",
        "content": {ARROW: {}},
    }
}


def wants_arrow(request: Request) -> bool:
    return ARROW in request.headers.get("accept", "")


def to_arrow(df: pl.DataFrame) -> bytes:
    buffer = io.BytesIO()
    df.write_ipc_stream(buffer)
    return buffer.getvalue()


def to_records(df: pl.DataFrame) -> list:
    return jsonable_encoder(df.with_columns(cs.float().fill_nan(None)).to_dicts())


def _headers(warnings: list[str]) -> dict[str, str]:
    value = header_value(warnings)
    return {HEADER: value} if value else {}


def frame_response(df: pl.DataFrame, request: Request, warnings: list[str]) -> Response:
    if wants_arrow(request):
        return Response(to_arrow(df), media_type=ARROW, headers=_headers(warnings))
    return JSONResponse(to_records(df), headers=_headers(warnings))


def bql_response(result: BqlResult, request: Request, warnings: list[str]) -> Response:
    if wants_arrow(request):
        fmt = "arrow"
        frames = [base64.b64encode(to_arrow(df)).decode("ascii") for df in result]
    else:
        fmt = "json"
        frames = [to_records(df) for df in result]
    body = {"names": result.names, "errors": result.errors, "format": fmt, "frames": frames}
    return JSONResponse(body, headers=_headers(warnings))
