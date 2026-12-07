"""Financial news from public channels beyond mainstream media.

Sources (all public, no key): Sina 7x24, Wallstreetcn A-share channel,
THS flash, listed-company announcements (Eastmoney notice API), SZSE
互动易 company replies (cninfo IRM), rumor/clarification articles
(Eastmoney search, explicitly unverified), Weibo hot search (舆情)
CCTV economy/china policy news (央视政策方向) and Chinanews
local policy/industry news filtered by region (各地本地新闻).

Every item carries a credibility tag:
  official         上市公司公告
  policy           央视新闻政策方向
  local_policy     各地本地政策/产业新闻（中新网RSS地区过滤）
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
            (str(item.get("source") or "") + ":"
             + str(item["id"])).encode()).hexdigest()
    else:
        # Missing time/text must degrade to a hashable empty
        # string, never KeyError the whole news round.
        item["hash"] = hashlib.md5(
            (str(item.get("time") or "")[:16]
             + str(item.get("text") or "")[:80]).encode()).hexdigest()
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


def fetch_cctv_policy():
    """央视新闻经济+国内频道 (policy): JSONP feeds, deduped by article
    id, newest 40 kept. Title/summary/url/policy_keywords preserved
    alongside the common text field for analysis context."""
    by_id = {}
    for channel in ("economy", "china"):
        text = _fetch(
            "https://news.cctv.com/2019/07/gaiban/cmsdatainterface/page/"
            f"{channel}_1.jsonp", timeout=8,
            headers={"Referer": "https://news.cctv.com/"})
        m = re.search(r"\((\{.*\})\)\s*;?\s*$", text, re.S)
        data = json.loads(m.group(1) if m else text)
        for it in ((data.get("data") or {}).get("list") or []):
            title = _clean(it.get("title"))
            if not title:
                continue
            summary = _clean(it.get("brief"))
            item_id = str(it.get("id") or it.get("url") or title)
            by_id[item_id] = {
                "source": "cctv_policy", "credibility": "policy",
                "id": item_id, "time": _fmt_time(it.get("focus_date")),
                "title": title, "summary": summary,
                "url": str(it.get("url") or ""),
                "policy_keywords": _clean(it.get("keywords")),
                "text": _clean(title + " " + summary)[:500], "stocks": []}
    return sorted(by_id.values(), key=lambda x: x["time"], reverse=True)[:40]


LOCAL_REGIONS = ["北京","天津","河北","山西","内蒙古","辽宁","吉林","黑龙江","上海","江苏","浙江","安徽","福建","江西","山东","河南","湖北","湖南","广东","广西","海南","重庆","四川","贵州","云南","西藏","陕西","甘肃","青海","宁夏","新疆","深圳","广州","杭州","南京","苏州","成都","武汉","西安","长沙","郑州","青岛","宁波","东莞","佛山","合肥","福州","厦门","济南","沈阳","大连","哈尔滨","长春","昆明","贵阳","南昌","太原","石家庄","无锡","常州","南通","徐州","扬州","温州","绍兴","嘉兴","珠海","中山","惠州","泉州","烟台","潍坊","洛阳","襄阳","宜昌","株洲","湘潭","绵阳","德阳","宜宾","遵义","曲靖","包头","鄂尔多斯","榆林","大庆","鞍山","唐山","秦皇岛","保定","廊坊","沧州","邯郸","临沂","济宁","泰安","淄博","盐城","淮安","连云港","镇江","泰州","湖州","金华","台州","芜湖","蚌埠","马鞍山","漳州","莆田","龙岩","南平","三明","宁德","赣州","九江","上饶","宜春","吉安","景德镇","新乡","南阳","商丘","周口","驻马店","信阳","平顶山","安阳","焦作","许昌","漯河","三门峡","开封","鹤壁","濮阳","黄石","十堰","荆州","荆门","孝感","黄冈","咸宁","随州","衡阳","邵阳","岳阳","常德","张家界","益阳","郴州","永州","怀化","娄底","汕头","韶关","江门","湛江","茂名","肇庆","梅州","汕尾","河源","阳江","清远","潮州","揭阳","云浮","南宁","柳州","桂林","梧州","北海","防城港","钦州","贵港","玉林","百色","贺州","河池","来宾","崇左","海口","三亚","儋州","自贡","攀枝花","泸州","广元","遂宁","内江","乐山","南充","眉山","广安","达州","雅安","巴中","资阳","六盘水","安顺","毕节","铜仁","玉溪","保山","昭通","丽江","普洱","临沧","拉萨","日喀则","昌都","林芝","山南","那曲","阿里","宝鸡","咸阳","渭南","延安","汉中","安康","商洛","铜川","兰州","嘉峪关","金昌","白银","天水","武威","张掖","平凉","酒泉","庆阳","定西","陇南","临夏","甘南","西宁","海东","海北","黄南","海南州","果洛","玉树","海西","银川","石嘴山","吴忠","固原","中卫","乌鲁木齐","克拉玛依","吐鲁番","哈密","昌吉","伊犁","塔城","阿勒泰","博尔塔拉","巴音郭楞","阿克苏","克孜勒苏","喀什","和田","石河子","阿拉尔","图木舒克","五家渠","北屯","铁门关","双河","可克达拉","昆玉","胡杨河","新星"]
LOCAL_RELEVANT = ["政策","产业","项目","投资","规划","补贴","试点","园区","制造","新能源","芯片","半导体","人工智能","算力","机器人","消费","文旅","旅游","农业","交通运输","交通建设","电网","能源","光伏","锂电","医药","生物","低空","航天","军工","数据","数字","科技","创新","企业","工厂","基地","集群","产业链","招商","营商","财政","金融","贷款","债券","基金","基建","水利","高铁","机场","港口","物流","房地产","住房","汽车产业","新能源汽车","装备","材料","化工","钢铁","煤炭","油气","油田","矿山","粮食","种业","畜牧","渔业","林业","生态","环保","碳","就业","民生","教育","医疗","养老","体育","赛事","展会","航展","出口","外贸","跨境","自贸","开发区","高新区","示范区","试验区","新区","城市更新","旧改","棚改","保障房","公积金","税","费","价格","电价","水价","燃气","供暖","供水","污水","垃圾","回收","以旧换新","家电","零售","餐饮","酒店","景区","票房","电影","游戏","直播","电商","快递","冷链","仓储","算力网","通信","5G","6G","卫星","火箭","船舶","海工","风电","储能","氢能","核电","水电","火电","特高压","充电桩","电池","电机","传感器","软件","信息","网络安全","量子","脑机","基因","疫苗","器械","养老金","医保","社保","生育","托育","学校","医院","大学","实验室","研究院","人才","落户","购房","限购","土地","矿产","稀土","有色","黄金","铜","铝","锌","镍","钴","锂","硅","磷","钾肥","化肥","农药","水泥","玻璃","陶瓷","纺织","服装","食品","饮料","白酒","啤酒","乳业","肉类","水产","茶叶","中药","烟草","造纸","包装","印刷","家具","建材","工程机械","挖掘机","起重机","叉车","电梯","空调","冰箱","洗衣机","电视","手机","电脑","显示","面板","镜头","摄像头","雷达","无人机","机器人","数控","机床","轴承","齿轮","泵","阀门","电缆","光纤","光缆","基站","天线","服务器","存储","云计算","大数据","区块链","元宇宙","虚拟现实","增强现实"]

def _local_region(text):
    m = re.search(r"中新[网社]([\u4e00-\u9fa5]{2,12}?)(?:\d+月\d+日电|电[（(])", text)
    if m:
        cand = m.group(1)
        for r in LOCAL_REGIONS:
            if cand.startswith(r) or r in cand:
                return r
    hits = [(text.find(r), r) for r in LOCAL_REGIONS if r in text]
    return min(hits)[1] if hits else ""


def fetch_local_policy():
    """各地本地/地方政策产业新闻 (local_policy): Chinanews RSS
    finance/china/society/scroll-news, filtered to items naming a
    province/city with policy/industry relevance, newest 40.
    No dedicated local RSS exists (Chinanews local.xml 404; Xinhua
    local RSS stale since 2011; People RSS stale 2025-06), hence
    the region+relevance filter. Context only, never a push trigger
    by itself in the chat monitor."""
    import xml.etree.ElementTree as ET
    from datetime import timedelta
    from email.utils import parsedate_to_datetime
    now = datetime.now(TZ)
    by_id = {}
    for channel in ("finance", "china", "society", "scroll-news"):
        text = _fetch(f"https://www.chinanews.com.cn/rss/{channel}.xml",
                      timeout=8,
                      headers={"Referer": "https://www.chinanews.com.cn/"})
        root = ET.fromstring(text.encode("utf-8"))
        for it in root.findall(".//item"):
            title = _clean(it.findtext("title"))
            summary = _clean(it.findtext("description"))
            url = _clean(it.findtext("link"))
            if not title or not url:
                continue
            body = title + " " + summary
            region = _local_region(body)
            if not region or not any(k in body for k in LOCAL_RELEVANT):
                continue
            try:
                when = parsedate_to_datetime(it.findtext("pubDate") or "")
                if when.tzinfo is None:
                    when = when.replace(tzinfo=TZ)
                when = when.astimezone(TZ)
            except Exception:
                when = now
            if now - when > timedelta(days=3):
                continue
            item_id = url.rstrip("/").rsplit("/", 1)[-1].replace(
                ".shtml", "") or url
            by_id[item_id] = {
                "source": "local_policy", "credibility": "local_policy",
                "id": item_id,
                "time": when.strftime("%Y-%m-%d %H:%M:%S"),
                "region": region, "title": title, "summary": summary,
                "url": url, "channel": channel,
                "text": _clean(f"【{region}】{title} {summary}")[:500],
                "stocks": []}
    return sorted(by_id.values(), key=lambda x: x["time"], reverse=True)[:40]


def _sources():
    # Resolved at call time so tests can monkeypatch individual fetchers.
    return (("sina", fetch_sina_news), ("wallstreetcn", fetch_wscn_news),
            ("ths", fetch_ths_news), ("announcement", fetch_announcements),
            ("irm", fetch_irm_replies), ("rumor", fetch_rumor_articles),
            ("weibo_hot", fetch_weibo_hot),
            ("cctv_policy", fetch_cctv_policy),
            ("local_policy", fetch_local_policy))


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
