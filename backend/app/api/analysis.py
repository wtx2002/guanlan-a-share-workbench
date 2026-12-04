"""AI picks, analysis card and research-report routes.

Board, card and report share one research moment + quote snapshot:
picks consume the collector's validated snapshot bundle captured
atomically here (ai_analysis never imports state), and all three
routes accept ?as_of= so evidence counts only from
max(published_at, first_seen_at) <= as_of under the same
snapshot_id.

Historical replay (?as_of=): quotes come from the nearest snapshot
with quote_time <= as_of — the collector's current bundle only when
its quote_time is at/before the cutoff, otherwise the persisted
market_snapshots bundle (collector persists ~1/minute). With no
snapshot at/before the cutoff the routes return explicit
insufficient_data; current quotes are never dressed up as
historical ones. Financial/institution sections keep their
current-disclosure basis and say so (as_of_note)."""
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from .. import database
from ..services import ai_analysis as ai
from ..services import analysis_card as card_svc
from ..services import capital as cap
from ..services import evidence as evidence_svc
from ..services import financial as fin
from ..services import llm_report, picks_history, stock_search
from ..services import trend as trend_svc
from ..state import state

logger = logging.getLogger(__name__)
router = APIRouter()


def _collector_bundle():
    """Atomic copy of the collector's validated snapshot, or None
    when the collector holds no usable snapshot yet."""
    with state.lock:
        report = state.snapshot
        if not state.stocks or not report or not report.get("ok") \
                or not report.get("snapshot_id"):
            return None
        return {"stocks": [dict(r) for r in state.stocks.values()],
                "sectors": {k: dict(v)
                            for k, v in state.sectors.items()},
                "snapshot": {**report,
                             "snapshot_source": "collector_snapshot"}}


def _bundle_quote_moment(bundle):
    if not bundle:
        return None
    return ai.parse_research_as_of(
        (bundle.get("snapshot") or {}).get("quote_time"))


def _historical_bundle(moment):
    """Persisted market_snapshots bundle nearest at/before moment."""
    try:
        return database.get_market_snapshot_as_of(moment)
    except Exception:
        logger.warning("historical snapshot lookup failed",
                       exc_info=True)
        return None


def _select_replay_bundle(moment):
    """Nearest usable snapshot at/before the cutoff, or None.

    Candidates: collector bundle (only when quote_time <= moment)
    and the persisted historical bundle; the later quote_time wins
    (ties keep the collector bundle). A post-cutoff collector
    snapshot is never a candidate."""
    candidates = []
    collector = _collector_bundle()
    collector_qt = _bundle_quote_moment(collector)
    if collector is not None and collector_qt is not None \
            and collector_qt <= moment:
        candidates.append((collector_qt, 1, collector))
    historical = _historical_bundle(moment)
    historical_qt = _bundle_quote_moment(historical)
    if historical is not None and historical_qt is not None \
            and historical_qt <= moment:
        candidates.append((historical_qt, 0, historical))
    if not candidates:
        return None
    return max(candidates, key=lambda c: (c[0], c[1]))[2]


# Other get_picks callers (save/daily, jobs) share the collector
# snapshot too, without ai_analysis importing state (no cycle).
ai.set_snapshot_provider(_collector_bundle)


def _parse_as_of(as_of):
    if as_of is None or as_of == "":
        return None
    moment = ai.parse_research_as_of(as_of)
    if moment is None:
        raise HTTPException(400, f"invalid as_of: {as_of!r}")
    return moment


def _get_picks(force=False, as_of=None):
    moment = _parse_as_of(as_of)
    if moment is None:
        bundle = _collector_bundle()
        if bundle is None:
            return ai.get_picks(force=force)
        return ai.get_picks(
            force=force,
            snapshot_id=bundle["snapshot"].get("snapshot_id"),
            collector_snapshot=bundle)
    # Replay: nearest snapshot at/before the cutoff, else explicit
    # insufficient_data (never the post-cutoff collector quotes).
    bundle = _select_replay_bundle(moment)
    if bundle is None:
        return ai.insufficient_data_picks(moment)
    return ai.get_picks(
        force=force, as_of=moment,
        snapshot_id=bundle["snapshot"].get("snapshot_id"),
        collector_snapshot=bundle, strict_as_of=True)


@router.get("/api/v1/analysis/picks")
def analysis_picks(force: bool = False,
                   as_of: str = Query(default=None)):
    try:
        return _get_picks(force=force, as_of=as_of)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}") from e


@router.post("/api/v1/analysis/picks/save")
def picks_save():
    try:
        return picks_history.save_all(_get_picks())
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}") from e


@router.get("/api/v1/analysis/picks/dates")
def picks_dates():
    return {"items": database.picks_dates()}


@router.get("/api/v1/analysis/picks/history")
def picks_history_items(date: str = "", board: str = "short",
                        version: int = None):
    if board not in picks_history.BOARDS:
        raise HTTPException(400, "unknown board")
    date = date or (database.picks_dates(limit=1) or [""])[0]
    meta = (database.get_picks_snapshot_meta(date, board,
                                             version=version)
            if date else None)
    if meta is None:
        raise HTTPException(404, "no snapshot for date/board")
    return {"date": date, "board": board, "items": meta["items"],
            "version": meta["version"],
            "version_id": meta["version_id"],
            "versions": database.list_picks_versions(date, board)}


@router.get("/api/v1/analysis/picks/compare")
def picks_compare(board: str = "short", date_from: str = "",
                  date_to: str = "", version_from: int = None,
                  version_to: int = None):
    if board not in picks_history.BOARDS:
        raise HTTPException(400, "unknown board")
    dates = database.picks_dates(limit=2)
    date_to = date_to or (dates[0] if dates else "")
    date_from = date_from or (dates[1] if len(dates) > 1 else "")
    result = picks_history.compare(
        board, date_from, date_to, version_from=version_from,
        version_to=version_to)
    if result is None:
        raise HTTPException(404, "snapshot not found for compare dates")
    return result


@router.post("/api/v1/analysis/picks/daily")
def picks_daily():
    try:
        picks_history.save_all(_get_picks())
    except Exception as e:
        raise HTTPException(502, f"analysis data failed: {e}") from e
    return picks_history.bulletin()


@router.get("/api/v1/analysis/picks/bulletin")
def picks_bulletin(date: str = ""):
    result = picks_history.bulletin(date or None)
    if result is None:
        raise HTTPException(404, "no picks snapshot yet")
    return result


def _card_context(code, name, moment):
    """Related anomalies/news from state, as-of filtered (news by
    max(published, first_seen) inside build_card / ev.as_of_filter)."""
    with state.lock:
        from zoneinfo import ZoneInfo
        day = (moment.astimezone(ZoneInfo("Asia/Shanghai")).date()
               if moment is not None else None)
        anomalies = [a for a in database.filter_day_anomalies(
                         state.anomalies, day=day)
                     if a.get("code") == code
                     and (moment is None
                          or a["ts"] <= moment.timestamp())]
        from ..services.symbols import linked_stock_codes
        news = [n for n in state.news
                if code in linked_stock_codes(n)
                or (name and len(name) >= 3
                    and name in (n.get("text") or ""))]
    return anomalies, news


def _imported_docs(news, moment=None):
    """Imported-document chapters matched by the stock's news
    keywords (as-of filtered first, so a future headline cannot
    pull a chapter into an earlier replay). Failure degrades to
    no citations, never blocks the card."""
    items = (evidence_svc.as_of_filter(news or [], moment)
             if moment is not None else (news or []))
    text = " ".join((n.get("text") or "") for n in items[:8])
    if not text.strip():
        return []
    try:
        return database.kb_match_imported(text, limit=3)
    except Exception:
        logger.warning("imported doc match failed", exc_info=True)
        return []


def _financial_capital(code, quote_row, moment=None):
    """Financial check + cached institution map. With a research
    moment, financials are the version disclosed by then
    (NOTICE_DATE <= as_of) and institution records disclosed after
    as_of exit; quote_row is the replay/live row the card cites."""
    financial, financial_state = None, "missing"
    try:
        if moment is not None:
            try:
                financial = fin.get_financial_check(
                    code, quote=quote_row, as_of=moment)
            except TypeError:
                financial = fin.get_financial_check(
                    code, quote=quote_row)
                if financial and str(
                        financial.get("notice_date") or "")[:10] \
                        > moment.date().isoformat():
                    financial = None
        else:
            financial = fin.get_financial_check(code, quote=quote_row)
        financial_state = "ok" if financial else "no_match"
    except Exception:
        financial_state = "source_down" if moment is None \
            else "missing"
    capital, capital_state = None, "cold_cache"
    # Only use institution maps when already cached fresh; never make
    # the card wait on a cold capital fetch.
    if cap._maps_cache["data"] and \
            time.time() - cap._maps_cache["ts"] < cap.CACHE_TTL:
        maps = cap._maps_cache["data"]
        inst = (maps.get("institution") or {}).get(code)
        if inst is not None and moment is not None:
            _ok, _reason = ai.capital_available_at(
                maps, moment, historical=True)
            if not _ok:
                inst, capital_state = None, "missing"
        if inst is not None:
            capital = {"institution_net_yi": inst.get("net_yi"),
                       "trade_date": maps.get("trade_date")}
            capital_state = "ok"
        elif capital_state == "missing":
            pass  # disclosed after as_of: exits, labelled missing
        elif (maps.get("errors") or {}).get("billboard"):
            capital_state = "source_down"
        else:
            capital_state = "no_match"
    return financial, financial_state, capital, capital_state


def _insufficient_card(identity, moment, reason):
    """Explicit no-data card: identity only, quote fields null,
    snapshot_id None. Financial/institution keep the
    current-disclosure note; no current price anywhere."""
    code = identity["code"]
    anomalies, news = _card_context(code, identity.get("name"), moment)
    financial, financial_state, capital, capital_state = \
        _financial_capital(code, None, moment)
    # Reuse build_card only for its section normalisation, on an
    # identity-only quote with null price fields; score/verdict/
    # plain_summary are then replaced with the no-data statement.
    quote = {"symbol": identity.get("symbol"), "code": code,
             "name": identity.get("name"), "price": None,
             "pct": None, "amount": None, "high": None, "low": None,
             "open": None, "prev_close": None, "quote_time": None}
    card = card_svc.build_card(
        quote, financial, news, anomalies, capital, as_of=moment,
        capital_state=capital_state, financial_state=financial_state,
        snapshot_id=None, imported_docs=_imported_docs(news, moment))
    card["quote"] = quote
    card["score"] = None
    card["verdict"] = "无历史行情快照，无法回放（insufficient_data）"
    card["plain_summary"] = (
        "无as_of截点及之前的历史行情快照，行情无数据"
        "（insufficient_data），不以当前行情冒充、不编价位；"
        "等快照落库后再回放。")
    _doc_ev = [e for e in card.get("evidence") or []
               if e.get("kind") == "imported_document"]
    card["evidence"] = [{"id": "f1", "kind": "missing_data",
                         "text": reason}] + [
        {**e, "id": f"f{i + 2}"} for i, e in enumerate(_doc_ev)]
    card["risks"] = [reason]
    card["insufficient_data"] = True
    card["data_status"] = "insufficient_data"
    card["message"] = reason
    card["snapshot_id"] = None
    card["snapshot_source"] = None
    card["quote_time"] = None
    card["research_as_of"] = moment.isoformat(timespec="seconds")
    card["as_of_note"] = (
        reason + "；新闻/异动按as_of过滤（可用时间="
        "max(发布时间,首次见到)）；财报按披露日、机构按盘后披露"
        "时点取证，晚于as_of或缺历史版本则退出并标注无数据")
    return card


def _trend_context(row, moment, sectors=None, indices=None):
    """走势对照 before card/report: daily bars + intraday segment +
    sector + benchmark, cut at the research moment. Any leg failing
    is labelled missing inside the context; never blocks the card."""
    sector = None
    if row.get("sector_pct") is not None or row.get("sector_name"):
        sector = {"name": row.get("sector_name") or "",
                  "pct": row.get("sector_pct"),
                  "source": "quote_sector_fields"}
    else:
        # Locate via already-cached board constituents only; scanning
        # every sector node per card would be far too heavy, and an
        # unlocated sector is labelled missing, not guessed.
        try:
            from ..services import boards as boards_svc
            for board_code, (_ts, payload) in list(
                    boards_svc._cache.items()):
                if any(str(it.get("code") or "") == str(row.get("code"))
                       for it in payload.get("items") or []):
                    meta = (sectors or {}).get(board_code) or {}
                    sector = {"name": meta.get("name")
                              or payload.get("name") or board_code,
                              "pct": meta.get("pct"),
                              "source": "cached_board_constituents"}
                    break
        except Exception:
            logger.warning("sector locate failed", exc_info=True)
    index_quote = None
    for idx in indices or []:
        if str(idx.get("code") or "") == "000001":
            stamp = ai.parse_research_as_of(idx.get("quote_time"))
            if moment is None or stamp is None or stamp <= moment:
                index_quote = {"name": idx.get("name") or "上证指数",
                               "price": idx.get("price"),
                               "pct": idx.get("pct"),
                               "source": "snapshot_indices"}
            break
    try:
        return trend_svc.fetch_trend_context(
            row, moment=moment, sector=sector,
            index_quote=index_quote)
    except Exception:
        logger.warning("trend context failed", exc_info=True)
        return trend_svc.compute_trend_context(
            row, moment=moment, sector=sector,
            index_quote=index_quote)


def _build_card(symbol, as_of=None):
    moment = _parse_as_of(as_of)
    try:
        identity = stock_search.resolve_stock(state, symbol)
    except Exception as e:
        raise HTTPException(502, f"stock search failed: {e}") from e
    if not identity:
        raise HTTPException(404, "stock not found in full-market listing")
    code = identity["code"]
    bundle_sectors, bundle_indices = {}, []
    if moment is not None:
        # Replay: quote row from the nearest snapshot at/before the
        # cutoff (collector only if its quote_time <= as_of, else
        # persisted market_snapshots). No such snapshot -> explicit
        # insufficient_data, never the current collector row.
        bundle = _select_replay_bundle(moment)
        if bundle is None:
            return _insufficient_card(
                identity, moment,
                "无as_of截点及之前的历史行情快照，无法回放"
                "（insufficient_data）；不以当前行情冒充")
        report = bundle["snapshot"]
        bundle_sectors = bundle.get("sectors") or {}
        bundle_indices = bundle.get("indices") or []
        snapshot_id = report.get("snapshot_id")
        snapshot_source = report.get("snapshot_source") \
            or "collector_snapshot"
        quote_time = report.get("quote_time")
        row = next((dict(r) for r in bundle["stocks"]
                    if str(r.get("code") or "") == code), None)
        if row is None:
            return _insufficient_card(
                identity, moment,
                "as_of截点快照中无该股行情（insufficient_data）；"
                "不以当前行情冒充")
    else:
        with state.lock:
            # Quote row + snapshot_id from the same collector
            # snapshot, so the card cites the board's snapshot.
            bundle_sectors = {k: dict(v)
                              for k, v in state.sectors.items()}
            bundle_indices = [dict(i) for i in state.indices]
            report = state.snapshot or {}
            snapshot_id = report.get("snapshot_id")
            snapshot_source = "collector_snapshot" \
                if snapshot_id else None
            quote_time = report.get("quote_time")
            row = dict(state.stocks[code]) \
                if code in state.stocks else dict(identity)
    anomalies, news = _card_context(code, row.get("name"), moment)
    financial, financial_state, capital, capital_state = \
        _financial_capital(code, row, moment)
    trend = _trend_context(row, moment, sectors=bundle_sectors,
                           indices=bundle_indices)
    # Stamp field provenance without filling: batch-shaped rows lack
    # turnover/PE/PB/mktcap and replay must not fill them from
    # post-cutoff supplement data; they stay labelled missing.
    row = ai.enrich_missing_fields(
        [row], None, primary_source=snapshot_source,
        primary_as_of=quote_time, snapshot_id=snapshot_id)[0]
    # News evidence is as-of filtered inside build_card by
    # max(published, first_seen); same snapshot_id as the board.
    card = card_svc.build_card(
        row, financial, news, anomalies, capital, as_of=moment,
        capital_state=capital_state, financial_state=financial_state,
        snapshot_id=snapshot_id, trend=trend,
        imported_docs=_imported_docs(news, moment))
    research_as_of = (moment or datetime.now(
        ZoneInfo("Asia/Shanghai"))).isoformat(timespec="seconds")
    card["research_as_of"] = research_as_of
    card["snapshot_id"] = snapshot_id
    card["snapshot_source"] = snapshot_source
    card["quote_time"] = quote_time
    card["insufficient_data"] = False
    card["data_status"] = "ok"
    if moment is not None:
        card["as_of_note"] = (
            f"行情取as_of截点及之前最近快照（snapshot_id="
            f"{snapshot_id}，quote_time={quote_time}，"
            f"source={snapshot_source}），补齐字段不使用截点后"
            "supplement数据、缺失标注missing；新闻/异动按as_of"
            "过滤（可用时间=max(发布时间,首次见到)）；财报按披露日、"
            "机构按盘后披露时点取证，晚于as_of或缺历史版本则"
            "退出并标注无数据；板块取截点快照、无则退出")
    return card


@router.get("/api/v1/stocks/{symbol}/analysis-card")
def analysis_card(symbol: str, as_of: str = Query(default=None)):
    return _build_card(symbol, as_of=as_of)


@router.get("/api/v1/stocks/{symbol}/research-report")
def research_report(symbol: str, as_of: str = Query(default=None)):
    # Rule engine by default; LLM only when explicitly configured
    # (see services/llm_report.py and README outbound-scope note).
    # The report's quotes are the card's: cutoff snapshot in replay,
    # explicit insufficient_data when no such snapshot exists.
    card = _build_card(symbol, as_of=as_of)
    if card.get("insufficient_data"):
        return {
            "symbol": card.get("symbol"), "code": card.get("code"),
            "name": card.get("name"), "engine": "insufficient_data",
            "engine_note": "无历史行情快照，未生成行情研报",
            "score": None, "verdict": card.get("verdict"),
            "plain_summary": card.get("plain_summary"),
            "sections": [{"title": "无历史行情快照",
                          "body": card.get("as_of_note") or ""}],
            "evidence": card.get("evidence") or [],
            "knowledge": card.get("knowledge") or {},
            "risks": card.get("risks") or [],
            "insufficient_data": True,
            "data_status": "insufficient_data",
            "message": card.get("message"),
            "research_as_of": card["research_as_of"],
            "as_of": card.get("as_of"),
            "snapshot_id": None, "snapshot_source": None,
            "quote_time": None,
            "as_of_note": card.get("as_of_note"),
            "disclaimer": "概率与情景判断，非投资建议，不构成买卖指令。",
        }
    report = llm_report.build_report(card)
    report["research_as_of"] = card["research_as_of"]
    report["as_of"] = card.get("as_of")
    report["snapshot_id"] = card["snapshot_id"]
    report["snapshot_source"] = card.get("snapshot_source")
    report["quote_time"] = card.get("quote_time")
    report["insufficient_data"] = False
    report["data_status"] = "ok"
    # Evidence archive: reopening this report later must show the
    # quotes/rules/evidence it was generated from (hash-verifiable).
    try:
        from ..services import evidence_archive
        from ..services.ai_analysis import SCORING_VERSION
        report["archive"] = evidence_archive.archive(
            "research_report",
            {"report": {k: report.get(k) for k in
                        ("engine", "score", "verdict", "sections",
                         "evidence", "risks", "plain_summary")},
             "card_evidence": card.get("evidence") or [],
             "trend": (card.get("sections") or {}).get("trend") or {},
             "quote_time": card.get("quote_time")},
            symbol=card.get("symbol") or symbol,
            research_as_of=card.get("research_as_of"),
            snapshot_id=card.get("snapshot_id"),
            score_version=SCORING_VERSION)
    except Exception:
        logger.warning("evidence archive failed", exc_info=True)
        report["archive"] = None
    if card.get("as_of_note"):
        report["as_of_note"] = card["as_of_note"]
    return report
