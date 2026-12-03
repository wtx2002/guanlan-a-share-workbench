"""Single source of truth for A-share symbol normalisation.

Diagnosis fixes (2026-12-03 audit):
- Beijing 920xxx must map to bj, never sh (the old
  ``code[0] in "69"`` test matched '9' first, making the bj branch
  unreachable in watchlist/alerts code).
- Index symbols sh000xxx / sz399xxx share their 6 digits with real
  stocks (sh000001 上证指数 vs sz000001 平安银行); news linking must
  never attribute an index item to the colliding stock.
"""
import re

_EXCHANGES = ("sh", "sz", "bj")


def is_index_symbol(symbol):
    """True for sh000xxx / sz399xxx index symbols (not stocks)."""
    s = str(symbol or "").strip().lower()
    return bool(re.fullmatch(r"sh000\d{3}|sz399\d{3}", s))


def code_to_symbol(code):
    """Bare 6-digit stock code -> prefixed symbol (920/4/8 -> bj)."""
    code = "".join(c for c in str(code or "") if c.isdigit())[-6:]
    if len(code) != 6:
        return ""
    if code.startswith(("920", "4", "8")):
        return "bj" + code
    if code[0] in "69":
        return "sh" + code
    return "sz" + code


def normalize_ashare_symbol(value):
    """'sh600519' / '600519' / '920001' -> canonical symbol or ''.

    Index symbols return '' (they are not stocks); callers that
    legitimately handle indices must check is_index_symbol first.
    """
    raw = str(value or "").strip().lower()
    if is_index_symbol(raw):
        return ""
    if re.fullmatch(r"(sh|sz|bj)\d{6}", raw):
        return raw
    return code_to_symbol(raw)


def linked_stock_codes(item):
    """Stock codes a news item is associated with, index-safe.

    Prefixed symbols keep their exchange identity: sh000001 (index)
    yields nothing, sz000001 yields 000001. Bare 6-digit codes are
    accepted as stock codes (some feeds omit the prefix).
    """
    codes = set()
    for s in (item or {}).get("stocks") or []:
        sym = str((s or {}).get("symbol") or "").strip().lower()
        if is_index_symbol(sym):
            continue
        m = re.fullmatch(r"(?:sh|sz|bj)?(\d{6})", sym)
        if m:
            codes.add(m.group(1))
    return codes
