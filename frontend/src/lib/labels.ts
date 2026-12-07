/** Display labels for anomaly kinds / news sources / credibility. */
export const KIND_LABEL: Record<string, string> = {
  new_limit_up: "新涨停", surge: "急涨", volume_surge_up: "放量上涨",
  uptrend: "上升趋势", sector_surge: "板块急涨",
  sector_day_extreme: "板块日内强势",
  plunge: "急跌", volume_plunge_down: "放量下跌",
  new_limit_down: "新跌停", broken_board: "炸板",
  sector_plunge: "板块急跌", sector_day_extreme_down: "板块日内弱势",
};
export const DOWN_KINDS = new Set(["plunge", "volume_plunge_down",
  "new_limit_down", "broken_board", "sector_plunge",
  "sector_day_extreme_down"]);
export const SOURCE_LABEL: Record<string, string> = {
  sina: "新浪7x24", wallstreetcn: "华尔街见闻", ths: "同花顺快讯",
  announcement: "上市公司公告", irm: "互动易公司回复",
  rumor: "传闻/澄清", weibo_hot: "微博热搜",
  cctv_policy: "央视政策新闻", local_policy: "各地本地新闻",
};
export const CREDIBILITY_LABEL: Record<string, string> = {
  official: "官方公告", policy: "政策方向", local_policy: "地方政策",
  company: "公司回复", media: "媒体",
  rumor_unverified: "传闻·未证实", social: "社交舆情",
};
export const kindLabel = (k: string) => KIND_LABEL[k] ?? k;
export const sourceLabel = (s: string) => SOURCE_LABEL[s] ?? s;
export const credibilityLabel = (c?: string) =>
  c ? (CREDIBILITY_LABEL[c] ?? c) : "";
export const isDownKind = (k: string) => DOWN_KINDS.has(k);
