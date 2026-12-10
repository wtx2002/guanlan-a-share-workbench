import json as _json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.sources import news as news_mod
from app.sources.news import score_item


def item(text, stocks=None):
    return {"source": "sina", "time": "2026-12-03 09:35:00",
            "text": text, "stocks": stocks or []}


def test_positive_catalyst_scores():
    scored = score_item(item("公司公告业绩预增，净利润同比增长80%，"
                             "并签订重大合同"))
    assert scored["score"] >= 6


def test_negative_veto():
    scored = score_item(item("公司股东计划减持不超过3%股份"))
    assert scored["score"] == 0
    assert "减持" in scored["negative_keywords"]


def test_a_share_association_boost_only():
    base = score_item(item("发布新产品"))["score"]
    boosted = score_item(item("发布新产品", stocks=[
        {"symbol": "sh600519", "name": "贵州茅台"}]))["score"]
    us_only = score_item(item("发布新产品", stocks=[
        {"symbol": "nvda", "name": "英伟达"}]))["score"]
    assert boosted == base + 2
    assert us_only == base


# --- Extra public channels: announcements / IRM replies / rumors / social ---



def _fake_fetch_factory(responses):
    def fake(url, timeout=10, headers=None, data=None, **kwargs):
        for key, payload in responses.items():
            if key in url:
                return _json.dumps(payload, ensure_ascii=False)
        raise AssertionError(f"unexpected url {url}")
    return fake


def test_ths_parser_and_credibility(monkeypatch):
    monkeypatch.setattr(news_mod, "_fetch", _fake_fetch_factory({
        "10jqka": {"data": {"list": [{
            "id": 1, "title": "公司中标重大合同", "digest": "金额10亿元",
            "ctime": "2026-12-03 09:40:00",
            "stock": [{"stockCode": "600519", "name": "贵州茅台"}]}]}}}))
    items = news_mod.fetch_ths_news()
    assert items[0]["credibility"] == "media"
    assert items[0]["stocks"][0]["symbol"] == "600519"
    # 6-digit code counts as A-share association boost
    assert news_mod.score_item(items[0])["score"] >= 3 + 2 + 2


def test_announcement_official_with_codes(monkeypatch):
    monkeypatch.setattr(news_mod, "_fetch", _fake_fetch_factory({
        "np-anotice": {"data": {"list": [{
            "art_code": "AN1", "title": "关于回购公司股份的公告",
            "notice_date": "2026-12-03",
            "codes": [{"stock_code": "000001", "short_name": "平安银行"}]}]}}}))
    items = news_mod.fetch_announcements()
    assert items[0]["credibility"] == "official"
    assert items[0]["stocks"][0]["name"] == "平安银行"
    scored = news_mod.score_item(items[0])
    assert scored["score"] >= 5  # 回购3 + 关联A股2
    assert scored["hash"]  # stable dedupe by art_code


def test_irm_scores_reply_not_question_and_boilerplate(monkeypatch):
    monkeypatch.setattr(news_mod, "_fetch", _fake_fetch_factory({
        "irm.cninfo": {"results": [
            {"indexId": "a", "companyShortName": "某公司", "stockCode": "002001",
             "attachedContent": "公司新产品已获批，订单充足",
             "mainContent": "请问是否减持？",
             "attachedPubDate": "2026-12-03 10:00:00"},
            {"indexId": "b", "companyShortName": "某公司", "stockCode": "002001",
             "attachedContent": "如有相关事项公司将按规定披露，请查阅公告",
             "mainContent": "有重大合同吗？",
             "attachedPubDate": "2026-12-03 10:01:00"}]}}))
    items = news_mod.fetch_irm_replies()
    assert all(i["credibility"] == "company" for i in items)
    good = news_mod.score_item(items[0])
    assert good["score"] >= 4 and not good["negative_keywords"]
    boiler = news_mod.score_item(items[1])
    assert boiler["score"] < 4  # 套话降权，提问里的重大合同不计分


def test_rumor_labeled_unverified(monkeypatch):
    monkeypatch.setattr(news_mod, "_fetch", _fake_fetch_factory({
        "search-api-web": {"result": {"cmsArticleWebOld": [{
            "code": "r1", "title": "网传某公司将获重大订单",
            "content": "传闻称…", "date": "2026-12-03 09:50:00"}]}}}))
    items = news_mod.fetch_rumor_articles()
    assert items and all(i["credibility"] == "rumor_unverified" for i in items)


def test_weibo_hot_social(monkeypatch):
    monkeypatch.setattr(news_mod, "_fetch", _fake_fetch_factory({
        "hotSearch": {"data": {"realtime": [{"word": "国产芯片突破"}]}}}))
    items = news_mod.fetch_weibo_hot()
    assert items[0]["credibility"] == "social"
    assert "国产芯片突破" in items[0]["text"]


def test_fetch_all_parallel_one_source_fails(monkeypatch):
    def boom():
        raise RuntimeError("down")

    def ok():
        return [{"source": "announcement", "credibility": "official",
                 "id": "x", "time": "2026-12-03 09:35:00",
                 "text": "公司公告业绩预增并回购股份",
                 "stocks": [{"symbol": "600519", "name": "贵州茅台"}]}]

    for name in ("fetch_sina_news", "fetch_wscn_news", "fetch_ths_news",
                 "fetch_irm_replies", "fetch_rumor_articles",
                 "fetch_weibo_hot", "fetch_cctv_policy",
                 "fetch_local_policy"):
        monkeypatch.setattr(news_mod, name, boom)
    monkeypatch.setattr(news_mod, "fetch_announcements", ok)
    items, errors = news_mod.fetch_all_news()
    assert len(items) == 1 and items[0]["credibility"] == "official"
    assert len(errors) == 8  # failures isolated, reported not fatal


def test_negated_catalyst_not_bullish():
    # 2026-12-03 实测: 德尔未来暂无回购计划被打利好5分.
    scored = score_item(item(
        "德尔未来在互动平台表示，公司目前暂无回购相关计划，"
        "后续如有回购安排将披露",
        stocks=[{"symbol": "sz002631", "name": "德尔未来"}]))
    assert scored["score"] <= 0
    scored2 = score_item(item("公司截至目前未开展6G相关业务，"
                              "亦未取得实质性订单"))
    assert scored2["score"] <= 0


def test_broker_rating_not_a_catalyst():
    scored = score_item(item("浙商证券：维持福莱新材“增持”评级"))
    assert "增持" not in scored["keywords"]
    real = score_item(item("公司控股股东计划增持股份，增持金额不低于1亿元"))
    assert "增持" in real["keywords"]


def test_cctv_policy_jsonp_dedupe_and_fields(monkeypatch):
    payload = {"data": {"total": 2, "list": [
        {"id": "A1", "title": "人工智能政策加力", "brief": "国务院部署算力网建设",
         "keywords": "人工智能 算力", "focus_date": "2026-12-07 11:00:00",
         "url": "https://news.cctv.com/2026/12/07/A1.shtml"},
        {"id": "A2", "title": "扩内需促消费", "brief": "服务消费提质",
         "keywords": "消费", "focus_date": "2026-12-07 10:00:00",
         "url": "https://news.cctv.com/2026/12/07/A2.shtml"}]}}

    def fake(url, timeout=10, headers=None, data=None, **kwargs):
        channel = "economy" if "economy_1" in url else "china"
        return f"{channel}({_json.dumps(payload, ensure_ascii=False)});"

    monkeypatch.setattr(news_mod, "_fetch", fake)
    items = news_mod.fetch_cctv_policy()
    assert len(items) == 2  # economy+china same ids deduped
    assert items[0]["source"] == "cctv_policy"
    assert items[0]["credibility"] == "policy"
    assert items[0]["title"] == "人工智能政策加力"
    assert items[0]["summary"] == "国务院部署算力网建设"
    assert items[0]["url"].endswith("A1.shtml")
    assert items[0]["policy_keywords"] == "人工智能 算力"
    assert items[0]["time"] == "2026-12-07 11:00:00"


def test_local_policy_rss_region_filter_and_fields(monkeypatch):
    # 夹具日期相对现在生成：写死日期会在 3 天新鲜度过滤窗
    # 过后整条被滤掉，测试随日期失效。
    from datetime import datetime, timedelta
    from email.utils import format_datetime
    from zoneinfo import ZoneInfo
    when = datetime.now(ZoneInfo("Asia/Shanghai")) - timedelta(hours=1)
    pub = format_datetime(when)
    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item><title>广东出台人工智能产业补贴政策</title>
<link>https://www.chinanews.com.cn/cj/2026/12-07/1001.shtml</link>
<description>中新网广州12月7日电 广东省发布算力产业规划，支持企业投资。</description>
<pubDate>{pub}</pubDate></item>
<item><title>某地发生交通事故</title>
<link>https://www.chinanews.com.cn/sh/2026/12-07/1002.shtml</link>
<description>中新网成都12月7日电 一辆汽车发生追尾。</description>
<pubDate>{pub}</pubDate></item>
<item><title>国际油价上涨</title>
<link>https://www.chinanews.com.cn/gj/2026/12-07/1003.shtml</link>
<description>国际市场能源价格走高。</description>
<pubDate>{pub}</pubDate></item>
</channel></rss>"""
    monkeypatch.setattr(news_mod, "_fetch",
                        lambda url, **kw: rss)
    items = news_mod.fetch_local_policy()
    assert len(items) == 1  # deduped across channels; non-local/irrelevant dropped
    assert items[0]["source"] == "local_policy"
    assert items[0]["credibility"] == "local_policy"
    assert items[0]["region"] == "广州"
    assert items[0]["title"] == "广东出台人工智能产业补贴政策"
    assert items[0]["url"].endswith("1001.shtml")
    assert items[0]["time"] == when.strftime("%Y-%m-%d %H:%M:%S")
