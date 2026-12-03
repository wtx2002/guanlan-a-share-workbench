import type { Note } from "../api";
import { NotesEditor } from "../components/NotesEditor";

export function NotesPage({ notes, onChanged }: {
  notes: Note[]; onChanged: () => void;
}) {
  return (
    <section className="card">
      <h3>研究笔记（本地保存，可编辑/标签/绑股票）</h3>
      <NotesEditor notes={notes} onChanged={onChanged} />
    </section>
  );
}
