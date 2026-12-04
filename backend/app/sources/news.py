"""Financial news from public channels beyond mainstream media.

Sources (all public, no key): Sina 7x24, Wallstreetcn A-share channel,
THS flash, listed-company announcements (Eastmoney notice API), SZSE
互动易 company replies (cninfo IRM), rumor/clarification articles
(Eastmoney search, explicitly unverified) and Weibo hot search (舆情).

Every item carries a credibility tag:
  official         上市公司公告
  company          公司互动易回复
  media            财经媒体快讯
  rumor_unverified 传闻/网传，未证实
  social           微博热搜等社交舆情

Only positive-catalyst items are surfaced: keyword scoring for policy /
earnings / orders / approvals / buybacks etc., negative keywords veto.
Sources are fetched in parallel; one source failing does not affect others.
"""
import hashlib
import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 Chrome/126 Safari/537.36"),
    "Referer": "https://finance.sina.com.cn/",
    "Accept": "*/*",
}
POSITIVE = [
    (3, ["降息", "降准", "证监会", "国务院", "重大利好", "业绩预增",
         "净利润同比增长", "净利润增长", "重大合同", "中标", "获批",
         "回购", "增持", "关税豁免", "解除制裁"]),
    (2, ["政策", "补贴", "订单", "收购", "重组", "提价", "涨价", "突破",
         "合作", "股权激励", "限制性股票", "产能", "客户", "供应链",
         "传闻", "网传", "据传", "小道消息", "扩产", "新产品", "发布",
         "投资", "出口增长", "需求增长", "价格上涨"]),
    (1, ["芯片", "算力", "人工智能", "机器人", "新能源", "光伏", "锂电",
         "医药", "军工", "航天", "低空经济", "半导体", "消费",
         "房地产", "数据中心"]),
]
NEGATIVE = ["减持", "业绩预减", "净利润下降", "净利润下滑", "亏损扩大",
            "被处罚", "立案调查", "退市", "暴跌", "下调评级", "关税上调",
            "加征关税", "出口管制", "加息"]
# Negated catalysts are not catalysts: 暂无回购计划 / 未开展相关业务 must
# not score as 回购/合作利好.
NEGATED = ["暂无回购", "无回购", "没有回购", "暂无增持", "无增持计划",
           "未开展", "尚未开展", "暂未开展", "未涉及", "不涉及",
           "无相关业务", "未取得"]
# Broker rating language is not a buyback/增持 catalyst: 维持“增持”评级
# must not score the 增持 keyword. Strip rating phrases before scoring so
# other real catalysts in the same item still count.
RATING_RE = re.compile(
    r"[“\"「]增持[”\"」]评级|增持评级"
    r"|(维持|重申|给予|首予|上调至|下调至)[“\"「]?增持[”\"」]?")


def _fetch(url, timeout=10, headers=None, data=None, retries=0):
    from .. import http_client
    last = None
    for _ in range(retries + 1):
        try:
            return http_client.request_text(
                "POST" if data is not None else "GET", url,
                timeout=timeout,
                headers={**HEADERS, **(headers or {})}, data=data)
        except Exception as e:  # cninfo IRM truncates ~half of responses
            last = e
    raise last


def _clean(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(text or ""))).strip()


def _now_str():
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_time(value):
    """Normalize epoch s/ms or date strings to 'YYYY-MM-DD HH:MM:SS'."""
    if value is None or value == "":
        return _now_str()
    if isinstance(value, (int, float)) or str(value).isdigit():
        ts = int(value)
        if ts > 10_000_000_000:
            ts //= 1000
        try:
            return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return _now_str()
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return text


def score_item(item):
    # 互动易 items embed the investor question after （问：…）; score only
    # the company reply, never the question.
    text = RATING_RE.sub("", item["text"].split("（问：")[0])
    score, hits = 0, []
    for weight, words in POSITIVE:
        for w in words:
            if w in text:
                score += weight
                hits.append(w)
    a_share = [s for s in item.get("stocks") or []
               if str(s.get("symbol", "")).lower().startswith(("sh", "sz", "bj"))
               or re.fullmatch(r"\d{6}", str(s.get("symbol", "")))]
    if a_share:
        score += 2
        hits.append("关联A股个股")
    if item.get("source") == "irm" and "披露" in text and (
            "如有" in text or "查阅" in text):
        score -= 4  # boilerplate non-answer: 查阅公告 / 如有…将披露
    negative = [w for w in NEGATIVE if w in text]
    if negative and score < 6:
        score = 0
    negated = [w for w in NEGATED if w in text]
    if negated:
        score = min(score, 0)
        negative = negative + negated
    item["score"] = score
    item["keywords"] = hits[:8]
    item["negative_keywords"] = negative
    if item.get("id"):
        item["hash"] = hashlib.md5(
            (item["source"] + ":" + str(item["id"])).encode()).hexdigest()
    else:
        item["hash"] = hashlib.md5(
            (item["time"][:16] + item["text"][:80]).encode()).hexdigest()
    return item


def fetch_sina_news():
    data = json.loads(_fetch(
        "https://zhibo.sina.com.cn/api/zhibo/feed"
        "?zhibo_id=152&page_size=30&dire=f"))
    feed = (((data.get("result") or {}).get("data") or {}).get("feed") or {})
    items = []
    for it in feed.get("list") or []:
        body = _clean(it.get("rich_text") or it.get("text") or it.get("title"))
        if not body:
            continue
        ext = it.get("ext") or {}
        if isinstance(ext, str):
            try:
                ext = json.loads(ext)
            except (json.JSONDecodeError, TypeError):
                ext = {}
        stocks = [{"symbol": s.get("symbol") or s.get("code") or "",
                   "name": s.get("name") or s.get("key") or ""}
                  for s in (ext.get("stocks") or []) if isinstance(s, dict)]
        items.append({"source": "sina", "credibility": "media",
                      "id": str(it.get("id") or ""),
                      "time": _fmt_time(it.get("create_time")),
                      "text": body[:500], "stocks": stocks})
    return items


def fetch_wscn_news():
    data = json.loads(_fetch(
        "https://api-one-wscn.awtmt.com/apiv1/content/lives"
        "?channel=a-stock-channel&client=pc&limit=30"))
    items = []
    for it in ((data.get("data") or {}).get("items") or []):
        body = _clean(it.get("content_text") or it.get("content")
                      or it.get("title"))
        if not body:
            continue
        items.append({"source": "wallstreetcn", "credibility": "media",
                      "id": str(it.get("id") or ""),
                      "time": _fmt_time(it.get("display_time")),
                      "text": body[:500], "stocks": []})
    return items


def fetch_ths_news():
    """同花顺快讯; stock field carries associated stocks."""
    data = json.loads(_fetch(
        "https://news.10jqka.com.cn/tapp/news/push/stock/"
        "?page=1&tag=&track=website&pagesize=30",
        headers={"Referer": "https://news.10jqka.com.cn/"}))
    items = []
    for it in ((data.get("data") or {}).get("list") or []):
        body = _clean((it.get("title") or "") + " " + (it.get("digest") or ""))
        if not body:
            continue
        stocks = [{"symbol": str(s.get("stockCode") or ""),
                   "name": s.get("name") or ""}
                  for s in (it.get("stock") or []) if isinstance(s, dict)]
        items.append({"source": "ths", "credibility": "media",
                      "id": str(it.get("id") or ""),
                      "time": _fmt_time(it.get("ctime")),
                      "text": body[:500], "stocks": stocks})
    return items


def fetch_announcements():
    """上市公司公告 (official). notice_date is date-only, so the item time
    is first-seen time; dedupe by art_code keeps it stable afterwards."""
    data = json.loads(_fetch(
        "https://np-anotice-stock.eastmoney.com/api/security/ann"
        "?sr=-1&page_size=50&page_index=1&ann_type=A"
        "&client_source=web&f_node=0&s_node=0",
        headers={"Referer": "https://data.eastmoney.com/notices/"}))
    items = []
    for it in ((data.get("data") or {}).get("list") or []):
        title = _clean(it.get("title"))
        if not title:
            continue
        stocks = [{"symbol": str(c.get("stock_code") or ""),
                   "name": c.get("short_name") or ""}
                  for c in (it.get("codes") or []) if isinstance(c, dict)]
        items.append({"source": "announcement", "credibility": "official",
                      "id": str(it.get("art_code") or ""),
                      "time": _now_str(),
                      "text": title[:500], "stocks": stocks})
    return items


def fetch_irm_replies():
    """深交所互动易公司回复 (company voice). attachedContent is the reply;
    the investor question is kept for context but never scored."""
    payload = urllib.parse.urlencode(
        {"pageNo": 1, "pageSize": 30, "keyWord": "", "searchTypes": "11"}).encode()  # 11=已回复问答(attachedContent)
    data = json.loads(_fetch(
        "https://irm.cninfo.com.cn/newircs/index/search", data=payload,
        headers={"Referer": "https://irm.cninfo.com.cn/",
                 "Content-Type": "application/x-www-form-urlencoded"},
        retries=2))
    items = []
    for it in (data.get("results") or []):
        reply = _clean(it.get("attachedContent"))
        if not reply:
            continue
        body = (f"{it.get('companyShortName') or ''}互动易回复：{reply}"
                f"（问：{_clean(it.get('mainContent'))[:120]}）")
        items.append({"source": "irm", "credibility": "company",
                      "id": str(it.get("indexId") or ""),
                      "time": _fmt_time(it.get("attachedPubDate")
                                        or it.get("pubDate")),
                      "text": body[:500],
                      "stocks": [{"symbol": str(it.get("stockCode") or ""),
                                  "name": it.get("companyShortName") or ""}]})
    return items


def fetch_rumor_articles():
    """传闻/网传 articles: surfaced early but always labeled unverified."""
    items = []
    for kw in ("传闻", "网传"):
        param = {"uid": "", "keyword": kw, "type": ["cmsArticleWebOld"],
                 "client": "web", "clientType": "web", "clientVersion": "curr",
                 "param": {"cmsArticleWebOld": {
                     "searchScope": "default", "sort": "time",
                     "pageIndex": 1, "pageSize": 20}}}
        url = ("https://search-api-web.eastmoney.com/search/jsonp?cb=&param="
               + urllib.parse.quote(json.dumps(param, ensure_ascii=False)))
        data = json.loads(_fetch(url, headers={"Referer": "https://so.eastmoney.com/"}))
        for it in ((data.get("result") or {}).get("cmsArticleWebOld") or []):
            body = _clean((it.get("title") or "") + " " + (it.get("content") or ""))
            if not body:
                continue
            items.append({"source": "rumor",
                          "credibility": "rumor_unverified",
                          "id": str(it.get("code") or ""),
                          "time": _fmt_time(it.get("date")),
                          "text": body[:500], "stocks": []})
    return items


def fetch_weibo_hot():
    """微博热搜舆情."""
    data = json.loads(_fetch("https://weibo.com/ajax/side/hotSearch",
                             headers={"Referer": "https://weibo.com/"}))
    items = []
    for it in ((data.get("data") or {}).get("realtime") or [])[:30]:
        word = _clean(it.get("word"))
        if not word:
            continue
        items.append({"source": "weibo_hot", "credibility": "social",
                      "id": word, "time": _now_str(),
                      "text": f"微博热搜：{word}", "stocks": []})
    return items


def _sources():
    # Resolved at call time so tests can monkeypatch individual fetchers.
    return (("sina", fetch_sina_news), ("wallstreetcn", fetch_wscn_news),
            ("ths", fetch_ths_news), ("announcement", fetch_announcements),
            ("irm", fetch_irm_replies), ("rumor", fetch_rumor_articles),
            ("weibo_hot", fetch_weibo_hot))


def fetch_all_news(min_score=4):
    """Merged, deduped, scored; only positive catalysts at/above min_score.

    All sources fetch in parallel; a failing source is reported in errors
    and never blocks the others.
    """
    items, errors = [], {}
    sources = _sources()
    from ..resilience import ContractValidator, default_registry

    def run_channel(name, fn):
        # Per-channel breaker + contract validator; fallback is
        # an empty list so one dead channel never blocks others.
        return default_registry.execute_with_resilience(
            f"news_{name}", fn,
            validator=lambda data: ContractValidator
            .validate_news_channel_items(data, name),
            fallback_fn=lambda: [])

    with ThreadPoolExecutor(max_workers=len(sources)) as ex:
        futures = {name: ex.submit(run_channel, name, fn)
                   for name, fn in sources}
        for name, fut in futures.items():
            try:
                channel_items, meta = fut.result(timeout=20)
                items.extend(channel_items)
                if meta["degraded"]:
                    errors[name] = (
                        "CircuitOpenError: breaker OPEN"
                        if meta["short_circuited"] else
                        meta.get("reason") or "degraded")
            except Exception as e:  # timeout etc: isolate channel
                errors[name] = f"{type(e).__name__}: {e}"
    from ..services.evidence import is_clarification_denial, story_key
    seen, out = set(), []
    for it in items:
        key = story_key(it)
        if key in seen:
            continue
        seen.add(key)
        scored = score_item(it)
        # Clarification denials score <=0 by design but must still
        # be stored: downstream evidence rules subtract points and
        # link them to the rumor they deny (diagnosis P0-6).
        if scored["score"] >= min_score or \
                is_clarification_denial(scored.get("text")):
            out.append(scored)
    out.sort(key=lambda x: x["time"], reverse=True)
    return out, errors
