import type { EvidenceItem } from "../api";

/** [f1..fn] evidence footnote table for analysis card / report,
 *  including imported-document chapter + page citations. */
export function EvidenceTable({ evidence, title = "证据脚注" }: {
  evidence: EvidenceItem[]; title?: string;
}) {
  if (!evidence?.length)
    return <div className="muted">{title}：无证据条目（未编造）</div>;
  return (
    <div className="mt-12">
      <b>{title}（{evidence.length}）</b>
      <table><thead><tr><th>编号</th><th>类型</th><th>内容</th>
        <th>引用出处</th></tr></thead>
        <tbody>
          {evidence.map((e) => (
            <tr key={e.id}>
              <td>[{e.id}]</td>
              <td className="muted">{e.kind}</td>
              <td>{e.text}</td>
              <td className="muted">{e.citation
                ? `《${e.citation.document ?? "导入文档"}》` +
                  (e.citation.chapter ? ` · ${e.citation.chapter}` : "") +
                  (e.citation.page != null
                    ? ` · 第${e.citation.page}页` : " · 页码缺失") +
                  (e.citation.doc_version != null
                    ? ` · 文档v${e.citation.doc_version}` : "") +
                  (e.citation.index_version != null
                    ? ` · 索引v${e.citation.index_version}` : "")
                : "-"}</td>
            </tr>))}
        </tbody></table>
    </div>
  );
}
