from fastapi import APIRouter, Request

from app.bloomberg import BloombergConnectionError

router = APIRouter(tags=["Health"])


@router.get("/health", summary="Is the server, Bloomberg and GIE ready?")
def health(request: Request) -> dict:
    state = request.app.state
    session = getattr(state, "session", None)
    bloomberg = {
        "available": session is not None,
        "connected": False,
        "detail": getattr(state, "bloomberg_unavailable", None),
    }
    if session is not None:
        try:
            session.start()  # no-op when connected; otherwise one attempt to (re)connect
            bloomberg["connected"] = session.connected
        except BloombergConnectionError as exc:
            bloomberg["detail"] = str(exc)

    gie = {"configured": getattr(state, "gie", None) is not None}
    status = "ok" if bloomberg["connected"] and gie["configured"] else "degraded"
    return {"status": status, "bloomberg": bloomberg, "gie": gie}
