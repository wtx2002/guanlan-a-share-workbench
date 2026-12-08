import { useEffect, useState } from "react";
import { api9, type StockEvidence } from "../api";

const num = (v: number | null | undefined) =>
  v == null ? "无数据（空缺）" : v.toLocaleString("zh-CN");

/** 股东户数 + 券商研报: display only, never feeds scoring. */
export function StockEvidenceView({ data }: { data: StockEvidence }) {
  const h = data.holder;
  const r = data.broker_reports;
  return (
    <div className="mt-12">
      <h4>股东户数与券商研报（只展示，不进评分和护栏）</h4>
      <div className="muted">
        股东户数来源：{h.source} · 抓取 {h.fetched_at}
        {h.cached && !h.stale ? " · 这次显示的是缓存，没有重新去抓" : ""}
        {h.stale ? " · 没抓到新数据，显示的是旧缓存" : ""}
      </div>
      {h.latest ? (
        <div>
          最新报告期 {h.latest.report_date ?? "无数据（空缺）"}
          {h.latest.notice_date
            ? `（披露 ${h.latest.notice_date}）` : ""}
          {" · "}股东户数 {num(h.latest.holder_num)} 户
          {h.previous && (
            <> · 对照上期 {h.previous.report_date ?? "日期无数据（空缺）"}
              {" "}{num(h.previous.holder_num)} 户
              {h.change != null && h.change_pct != null
                ? ` · 变化 ${h.change > 0 ? "+" : ""}${num(h.change)} 户` +
                  `（${h.change_pct > 0 ? "+" : ""}${h.change_pct}%）`
                : ""}</>)}
          {!h.previous && " · 上期户数无数据（空缺），不算变化"}
        </div>
      ) : (
        <div className="down">
          股东户数无数据（空缺），没有编数。
          {h.error ? ` 失败原因：${h.error}` : ""}
        </div>
      )}
      <div className="muted">{h.note}</div>
      <div className="muted mt-8">
        券商研报来源：{r.source} · 抓取 {r.fetched_at}
        {r.cached && !r.stale ? " · 这次显示的是缓存，没有重新去抓" : ""}
        {r.stale ? " · 没抓到新数据，显示的是旧缓存" : ""}
      </div>
      {r.items.length ? r.items.map((item, i) => (
        <div className="news-item" key={i}>
          <span className="muted">
            {item.publish_date ?? "发布日无数据（空缺）"} ·{" "}
            {item.org_name || "机构无数据（空缺）"}
            {item.rating ? ` · 评级 ${item.rating}` : " · 评级无数据（空缺）"}
          </span>
          <div>{item.title || "标题无数据（空缺）"}</div>
          {(item.forecast_eps.this_year != null
            || item.forecast_eps.next_year != null
            || item.forecast_eps.next_two_year != null) && (
            <div className="muted">
              机构预测每股收益（机构观点，不是事实）：
              本年 {num(item.forecast_eps.this_year)} ·{" "}
              下一年 {num(item.forecast_eps.next_year)} ·{" "}
              下下年 {num(item.forecast_eps.next_two_year)}
            </div>)}
        </div>
      )) : (
        <div className="down">
          券商研报无数据（空缺），没有编数。
          {r.error ? ` 失败原因：${r.error}` : ""}
        </div>
      )}
      <div className="muted">{r.note}</div>
      <div className="muted">{data.disclaimer}</div>
    </div>
  );
}

export function StockEvidencePanel({ code, fetcher }: {
  code: string;
  fetcher?: (code: string) => Promise<StockEvidence>;
}) {
  const [data, setData] = useState<StockEvidence | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    setData(null);
    setError("");
    (fetcher ?? api9.holderReports)(code)
      .then((d) => alive && setData(d))
      .catch((e) => alive && setError(String(e)));
    return () => { alive = false; };
  }, [code, fetcher]);
  if (error)
    return <div className="down mt-12">
      股东户数与券商研报加载失败（空缺），没有编数：{error}</div>;
  if (!data)
    return <div className="muted mt-12">股东户数与券商研报加载中…</div>;
  return <StockEvidenceView data={data} />;
}
