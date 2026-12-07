"""Feature routes added 2026-12-05: discipline/calibration/auction/
sentiment/announcement-pdf. Kept in one router to avoid touching
the established route modules for each addition."""
from fastapi import APIRouter, Body, HTTPException

from .. import database
from ..services import discipline
from ..state import state

router = APIRouter()


def _stocks():
    with state.lock:
        return dict(state.stocks)


def _evaluate():
    temperature = None
    try:
        row = database.latest_sentiment_row()
        if row:
            temperature = row.get("temperature")
    except Exception:  # noqa: BLE001 - cap labelled no-data
        temperature = None
    return discipline.evaluate(stocks=_stocks(),
                               sentiment_temperature=temperature,
                               persist_peak=True)


# ---- 1) trading-discipline engine (manual positions, no broker) ----

@router.get("/api/v1/positions")
def list_positions():
    return _evaluate()


@router.post("/api/v1/positions")
def create_position(payload: dict = Body(...)):
    try:
        row = discipline.create(payload, stocks=_stocks())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"item": row, **_evaluate()}


@router.patch("/api/v1/positions/{position_id}")
def update_position(position_id: int, payload: dict = Body(...)):
    try:
        row = discipline.update(position_id, payload)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if row is None:
        raise HTTPException(404, "position not found")
    return {"item": row, **_evaluate()}


@router.delete("/api/v1/positions/{position_id}")
def delete_position(position_id: int):
    if not database.delete_position(position_id):
        raise HTTPException(404, "position not found")
    return {"ok": True, **_evaluate()}


@router.post("/api/v1/positions/{position_id}/close")
def close_position(position_id: int, payload: dict = Body(...)):
    try:
        row = discipline.close(position_id, payload)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if row is None:
        raise HTTPException(404, "position not found")
    return {"item": row, **_evaluate()}


@router.get("/api/v1/positions/closed")
def closed_positions():
    return {"items": database.list_positions(status="closed")}


@router.put("/api/v1/positions/settings")
def position_settings(payload: dict = Body(...)):
    try:
        discipline.set_total_assets(payload.get("total_assets"))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return _evaluate()


# ---- 2) pick win-rate self-calibration (advisory only) ----

@router.get("/api/v1/research/picks/calibration")
def picks_calibration(board: str = "short", date_from: str = "",
                      date_to: str = ""):
    from ..services import calibration
    try:
        return calibration.evaluate(board=board, date_from=date_from,
                                    date_to=date_to)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# ---- 3) pre-open auction analysis ----

@router.get("/api/v1/auction/latest")
def auction_latest():
    from ..services import auction
    return auction.latest(state_stocks=_stocks())


# ---- 4) sentiment temperature history ----

@router.get("/api/v1/sentiment/history")
def sentiment_history(days: int = 60):
    from ..services import sentiment
    return sentiment.history(days=days)


# ---- 5) announcement PDF parsing ----

@router.get("/api/v1/stock/{code}/announcements/pdf")
def announcement_pdf(code: str, limit: int = 3):
    from ..services import announcement_pdf as pdf_service
    return pdf_service.parse_latest(code, limit=max(1, min(limit, 5)))
