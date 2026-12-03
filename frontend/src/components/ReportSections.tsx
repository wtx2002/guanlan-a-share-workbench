import type { ResearchReport } from "../api";

/** 研报段落：分析段在前，大白话总结紧随其后，风控提醒收尾。
 *
 * 规则版 plain_summary 字段与「大白话总结」段同文，只展示一次；
 * LLM 版正文内已含其大白话段（提示词强制），不重复展示规则版，
 * 仅当 LLM 正文缺失该段时回退展示 plain_summary。
 */
export function ReportSections({ report }: { report: ResearchReport }) {
  const plainSection = report.sections.find(
    (s) => s.title.startsWith("大白话总结"));
  const riskSection = report.sections.find((s) => s.title === "风控提醒");
  const mainSections = report.sections.filter(
    (s) => s !== plainSection && s !== riskSection);
  const plainText = report.plain_summary || plainSection?.body;
  const llmHasPlain = report.engine === "llm" && report.sections.some(
    (s) => s.body.includes("大白话总结"));
  return (
    <>
      {mainSections.map((s) => (
        <div key={s.title}><b>{s.title}</b>：{s.body}</div>))}
      {plainText && !llmHasPlain && (
        <div><b>大白话总结</b>：{plainText}</div>)}
      {riskSection && (
        <div><b>{riskSection.title}</b>：{riskSection.body}</div>)}
    </>
  );
}
