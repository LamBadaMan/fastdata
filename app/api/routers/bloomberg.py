"""Bloomberg endpoints. Plain `def` on purpose: FastAPI runs them in its thread pool, so a slow
Bloomberg request does not block the others."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.bloomberg import BloombergConnectionError, BQuery

from .. import models
from ..errors import call
from ..responses import OPENAPI_FRAME, bql_response, frame_response
from ..warnings import collect

router = APIRouter(prefix="/bloomberg", tags=["Bloomberg"])


def get_bquery(request: Request) -> BQuery:
    bquery = getattr(request.app.state, "bquery", None)
    if bquery is None:
        reason = getattr(request.app.state, "bloomberg_unavailable", None)
        raise BloombergConnectionError(reason or "Bloomberg is not available on this server.")
    return bquery


BQ = Annotated[BQuery, Depends(get_bquery)]


@router.post("/bdp", summary="Current values (BDP)", responses=OPENAPI_FRAME)
def bdp(body: models.BdpRequest, request: Request, bq: BQ) -> Response:
    with collect() as warnings:
        df = call(bq.bdp, body.securities, body.fields, body.overrides, body.options)
    return frame_response(df, request, warnings)


@router.post("/bdh", summary="Time series (BDH)", responses=OPENAPI_FRAME)
def bdh(body: models.BdhRequest, request: Request, bq: BQ) -> Response:
    with collect() as warnings:
        df = call(
            bq.bdh,
            body.securities,
            body.fields,
            body.start_date,
            body.end_date,
            body.overrides,
            body.options,
        )
    return frame_response(df, request, warnings)


@router.post("/bds", summary="Bulk data (BDS)", responses=OPENAPI_FRAME)
def bds(body: models.BdsRequest, request: Request, bq: BQ) -> Response:
    with collect() as warnings:
        df = call(bq.bds, body.securities, body.fields, body.overrides, body.options)
    return frame_response(df, request, warnings)


@router.post("/bdib", summary="Intraday bars (BDIB)", responses=OPENAPI_FRAME)
def bdib(body: models.BdibRequest, request: Request, bq: BQ) -> Response:
    with collect() as warnings:
        df = call(
            bq.bdib,
            body.security,
            body.event_type,
            body.interval,
            body.start_datetime,
            body.end_datetime,
            body.options,
        )
    return frame_response(df, request, warnings)


@router.post("/bsrch", summary="Bloomberg search (BSRCH)", responses=OPENAPI_FRAME)
def bsrch(body: models.BsrchRequest, request: Request, bq: BQ) -> Response:
    with collect() as warnings:
        df = call(bq.bsrch, body.domain, body.overrides, body.options)
    return frame_response(df, request, warnings)


@router.post("/bfld", summary="Find fields (FLDS)", responses=OPENAPI_FRAME)
def bfld(body: models.BfldRequest, request: Request, bq: BQ) -> Response:
    with collect() as warnings:
        df = call(
            bq.bfld,
            body.search,
            fields=body.fields,
            documentation=body.documentation,
            options=body.options,
        )
    return frame_response(df, request, warnings)


@router.post("/bql", summary="BQL query")
def bql(body: models.BqlRequest, request: Request, bq: BQ) -> Response:
    with collect() as warnings:
        result = call(bq.bql, body.expression)
    return bql_response(result, request, warnings)
