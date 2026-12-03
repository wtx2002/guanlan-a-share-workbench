"""Picks snapshot history: save daily short/long boards, compare two
dates, and render a daily bulletin (new entries / dropouts / rank moves).
Merged concept from the turn21 package; implemented against this
package's picks payload and SQLite layer.
"""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import database

BOARDS = ("short", "long")
BOARD_LABEL = {"short": "短线榜", "long": "长线榜"}


def today_str():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def save_all(picks, date=None):
    date = date or today_str()
    saved = {}
    for board in BOARDS:
        items = picks.get(board) or []
        database.save_picks_snapshot(date, board, items)
        saved[board] = len(items)
    return {"date": date, "saved": saved}


def _ranked(items):
    return {it.get("code"): (i + 1, it) for i, it in enumerate(items or [])
            if it.get("code")}


def compare_items(before, after):
    b, a = _ranked(before), _ranked(after)
    new = [{"code": c, "name": a[c][1].get("name"), "rank": a[c][0],
            "score": a[c][1].get("score")} for c in a if c not in b]
    dropped = [{"code": c, "name": b[c][1].get("name"), "rank": b[c][0],
                "score": b[c][1].get("score")} for c in b if c not in a]
    moved = [{"code": c, "name": a[c][1].get("name"),
              "from_rank": b[c][0], "to_rank": a[c][0],
              "score": a[c][1].get("score"),
              "score_delta": round((a[c][1].get("score") or 0)
                                   - (b[c][1].get("score") or 0), 1)}
             for c in a if c in b and a[c][0] != b[c][0]]
    new.sort(key=lambda x: x["rank"])
    dropped.sort(key=lambda x: x["rank"])
    moved.sort(key=lambda x: x["to_rank"])
    return {"new": new, "dropped": dropped, "moved": moved}


def compare(board, date_from, date_to):
    before = database.get_picks_snapshot(date_from, board)
    after = database.get_picks_snapshot(date_to, board)
    if before is None or after is None:
        return None
    return {"board": board, "from": date_from, "to": date_to,
            **compare_items(before, after)}


def bulletin(date=None):
    dates = database.picks_dates(limit=60)
    if not dates:
        return None
    date = date or dates[0]
    if date not in dates:
        return None
    idx = dates.index(date)
    prev = dates[idx + 1] if idx + 1 < len(dates) else None
    lines = [f"观澜每日选股播报 {date}"]
    boards = {}
    for board in BOARDS:
        items = database.get_picks_snapshot(date, board) or []
        boards[board] = items
        lines.append(f"\n【{BOARD_LABEL[board]}】前5：")
        for i, it in enumerate(items[:5], 1):
            lines.append(f"{i}. {it.get('name')}({it.get('code')}) "
                         f"分{it.get('score')} 涨跌{it.get('pct')}%")
        if prev:
            diff = compare_items(
                database.get_picks_snapshot(prev, board) or [], items)
            if diff["new"]:
                lines.append("新进榜：" + "、".join(
                    f"{x['name']}({x['code']})#{x['rank']}"
                    for x in diff["new"][:8]))
            if diff["dropped"]:
                lines.append("跌出榜：" + "、".join(
                    f"{x['name']}({x['code']})" for x in diff["dropped"][:8]))
            big = [x for x in diff["moved"]
                   if abs(x["from_rank"] - x["to_rank"]) >= 3]
            if big:
                lines.append("名次大变：" + "、".join(
                    f"{x['name']} {x['from_rank']}->{x['to_rank']}"
                    for x in big[:8]))
    if not prev:
        lines.append("\n（首个快照日，无上一期可比）")
    lines.append("\n注：规则评分榜单，非投资建议；传闻类催化已标注未证实，"
                 "澄清否认不作利好。")
    return {"date": date, "prev_date": prev, "text": "\n".join(lines),
            "boards": boards, "generated_at": int(time.time())}
