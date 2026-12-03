import { useState } from "react";
import type { PriceAlert, Quote } from "../api";

/** 价格预警（turn32合并）：大白话支撑/压力位一键建预警，只提醒不下单。 */
export function alertDirectionLabel(direction: string): string {
  return direction === "down" ? "跌破" : "突破";
}

export function PriceAlertsPanel({ stock, alerts, msg, onCreate, onRemove }: {
  stock: Quote | null;
  alerts: PriceAlert[];
  msg?: string;
  onCreate?: (direction: "up" | "down", price: number, note: string) => void;
  onRemove?: (id: number) => void;
}) {
  const [customPrice, setCustomPrice] = useState("");
  const [customDir, setCustomDir] = useState<"up" | "down">("down");
  const [note, setNote] = useState("");
  return (
    <div style={{ marginTop: 16 }}>
      <h4>价格预警（只提醒，不自动下单）</h4>
      {stock && onCreate && (
        <div>
          {stock.high > 0 && (
            <button onClick={() => onCreate("up", stock.high,
              "大白话压力位：突破日内高点")}>
              突破日内高点 {stock.high} 预警</button>)}
          {stock.low > 0 && (
            <button style={{ marginLeft: 8 }} onClick={() =>
              onCreate("down", stock.low, "大白话支撑位：跌破日内低点")}>
              跌破日内低点 {stock.low} 预警</button>)}
          <div style={{ marginTop: 8 }}>
            <select value={customDir}
              onChange={(e) => setCustomDir(e.target.value as "up" | "down")}>
              <option value="down">跌破</option>
              <option value="up">突破</option>
            </select>
            <input value={customPrice} placeholder="自定义价位"
              inputMode="decimal" style={{ marginLeft: 8, width: 110 }}
              onChange={(e) => setCustomPrice(e.target.value)} />
            <input value={note} placeholder="备注（可选）"
              style={{ marginLeft: 8 }}
              onChange={(e) => setNote(e.target.value)} />
            <button style={{ marginLeft: 8 }} onClick={() => {
              const p = Number(customPrice);
              if (p > 0) onCreate(customDir, p, note);
            }}>创建预警</button>
          </div>
        </div>)}
      {!stock && <div className="muted">查询个股后可按支撑/压力位创建预警</div>}
      {msg && <div className="muted" style={{ marginTop: 8 }}>{msg}</div>}
      {alerts.map((a) => (
        <div className="news-item" key={a.id}>
          <b>{a.name || a.symbol}</b>
          <span className="muted"> {a.symbol}</span>
          {` ${alertDirectionLabel(a.direction)} ${a.price}`}
          {a.current_price != null &&
            <span className="muted"> · 现价 {a.current_price}</span>}
          {a.triggered
            ? <span className="tag">已触发 {a.triggered_at}
                {a.triggered_price != null && ` @${a.triggered_price}`}</span>
            : <span className="tag">待触发</span>}
          {a.note && <span className="muted"> · {a.note}</span>}
          {onRemove && (
            <button style={{ marginLeft: 8 }}
              onClick={() => onRemove(a.id)}>删除</button>)}
        </div>))}
      {!alerts.length && <div className="muted">暂无价格预警</div>}
    </div>
  );
}
