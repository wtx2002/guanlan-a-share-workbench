import type { Note } from "../api";

export function NotesPage({ notes, title, setTitle, body, setBody,
  onSave, onDelete }: {
  notes: Note[]; title: string; setTitle: (v: string) => void;
  body: string; setBody: (v: string) => void;
  onSave: () => void; onDelete: (id: number) => void;
}) {
  return (
              <section className="card">
                <h3>研究笔记（本地保存）</h3>
                <input value={title} onChange={(e) => setTitle(e.target.value)}
                  placeholder="标题" className="input-full" />
                <textarea value={body} onChange={(e) => setBody(e.target.value)}
                  placeholder="记录计划、证伪条件、复盘……" rows={4} />
                <button className="mt-8" onClick={onSave}>保存笔记</button>
                {notes.map((n) => (
                  <div className="news-item" key={n.id}>
                    <b>{n.title}</b>
                    <span className="muted"> {new Date(n.ts * 1000).toLocaleString()}</span>
                    <button className="ml-8" onClick={() => onDelete(n.id)}>删除</button>
                    <div className="pre-wrap">{n.body}</div>
                  </div>
                ))}
              </section>
  );
}
