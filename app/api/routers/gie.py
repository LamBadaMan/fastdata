"""GIE endpoints: POST /gie/<dataset> for data, GET /gie/<dataset>/targets for valid targets."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.gie.service import DATASETS, Dataset, GieService, GieUnavailable, targets

from .. import models
from ..errors import call
from ..responses import OPENAPI_FRAME, frame_response
from ..warnings import collect

router = APIRouter(prefix="/gie", tags=["GIE"])


def get_gie(request: Request) -> GieService:
    service = getattr(request.app.state, "gie", None)
    if service is None:
        raise GieUnavailable("GIE is not set up on this server: GIE_KEY is missing.")
    return service


Gie = Annotated[GieService, Depends(get_gie)]


def _add_query_route(dataset: str, description: str) -> None:
    def endpoint(body: models.GieRequest, request: Request, gie: Gie) -> Response:
        with collect() as warnings:
            df = call(gie.query, dataset, body.target, body.start_date, body.end_date)
        return frame_response(df, request, warnings)

    router.add_api_route(
        f"/{dataset}",
        endpoint,
        methods=["POST"],
        name=dataset,
        summary=description,
        responses=OPENAPI_FRAME,
    )


for _dataset, (_, _, _description) in DATASETS.items():
    _add_query_route(_dataset, _description)


@router.get("/{dataset}/targets", summary="Valid targets for a dataset", responses=OPENAPI_FRAME)
def list_targets(dataset: Dataset, request: Request) -> Response:
    return frame_response(targets(dataset.value), request, [])
