"""Knowledge base, event analysis, research-note routes."""
import time

from fastapi import APIRouter, Body, HTTPException, Query

from .. import database
from ..services import kb_import
from ..services import knowledge as kb
from ..state import state

router = APIRouter()


@router.get("/api/v1/knowledge")
def knowledge(category: str = "", q: str = ""):
    data = kb.load_kb()
    items = [dict(e, version=data.get("version", ""),
                  index_version=database.kb_index_version(),
                  citation=e.get("citation") or {
                      "document": "观澜知识库", "page": None,
                      "chapter": e.get("subject", ""), "chunk_id": e["id"]})
             for e in kb.entries(category, q)]
    if q and category in ("", "imported"):
        items = items + database.kb_search_imported(q)
    cats = dict(data["categories"])
    cats["imported"] = "导入文档"
    return {"categories": cats, "items": items,
            "kb_version": data.get("version", ""),
            "index_version": database.kb_index_version(),
            "documents": database.kb_documents()}


@router.post("/api/v1/knowledge/import")
def knowledge_import(payload: dict = Body(...)):
    """Import a user-supplied local book/document (md/txt/pdf).

    Body: {title?, filename, content_text? | content_base64?}.
    Text is stored only in the local DB, never in the repo."""
    filename = str(payload.get("filename") or "")
    try:
        fmt, chunks, digest = kb_import.parse_document(
            filename, payload.get("content_text"),
            payload.get("content_base64"))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    title = str(payload.get("title") or filename).strip()
    return database.kb_import_document(title, filename, fmt, digest,
                                       chunks)


@router.get("/api/v1/knowledge/documents")
def knowledge_documents():
    return {"items": database.kb_documents(),
            "index_version": database.kb_index_version()}


@router.post("/api/v1/knowledge/reindex")
def knowledge_reindex():
    return database.kb_rebuild_index()


@router.get("/api/v1/knowledge/{entry_id}")
def knowledge_detail(entry_id: str):
    entry = kb.get_entry(entry_id)
    if not entry:
        raise HTTPException(404, "knowledge entry not found")
    return entry


@router.get("/api/v1/events/analysis")
def events_analysis(limit: int = Query(50, ge=1, le=100)):
    with state.lock:
        news = list(state.news[:limit])
        anomalies = list(state.anomalies[:limit])
    out_news = []
    for n in news:
        tags, related = kb.tag_event(n.get("text", ""))
        out_news.append({**n, "tags": tags, "related_knowledge": related})
    out_anom = []
    for a in anomalies:
        tags, related = kb.tag_event(a.get("name", ""), a.get("kind", ""))
        out_anom.append({**a, "tags": tags, "related_knowledge": related})
    return {"news": out_news, "anomalies": out_anom}


@router.get("/api/v1/notes")
def notes(symbol: str = ""):
    return {"items": database.list_notes(symbol=symbol.lower())}


@router.post("/api/v1/notes")
def create_note(payload: dict = Body(...)):
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("body") or "").strip()
    if not title and not body:
        raise HTTPException(400, "title or body required")
    note_id = database.add_note(
        int(time.time()), title, body, payload.get("tags") or [],
        symbol=str(payload.get("symbol") or "").lower())
    return {"id": note_id}


@router.patch("/api/v1/notes/{note_id}")
def patch_note(note_id: int, payload: dict = Body(...)):
    ok = database.update_note(
        note_id,
        title=payload.get("title"), body=payload.get("body"),
        tags=payload.get("tags"),
        symbol=(str(payload["symbol"]).lower()
                if "symbol" in payload else None))
    if not ok:
        raise HTTPException(404, "note not found")
    return {"ok": True}


@router.delete("/api/v1/notes/{note_id}")
def remove_note(note_id: int):
    if not database.delete_note(note_id):
        raise HTTPException(404, "note not found")
    return {"ok": True}
