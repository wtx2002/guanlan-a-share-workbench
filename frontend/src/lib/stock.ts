/** Stock identity helpers shared by every clickable table.
 *  Mirrors backend services/symbols.py: 920/4/8 -> bj (never sh),
 *  6/9 -> sh, else sz; sh000xxx/sz399xxx are indices, not stocks. */
export function codeToSymbol(value: string): string {
  const raw = String(value ?? "").trim().toLowerCase();
  if (/^(sh000|sz399)\d{3}$/.test(raw)) return "";
  if (/^(sh|sz|bj)\d{6}$/.test(raw)) return raw;
  const code = raw.replace(/\D/g, "").slice(-6);
  if (code.length !== 6) return "";
  if (/^(920|4|8)/.test(code)) return `bj${code}`;
  if (code[0] === "6" || code[0] === "9") return `sh${code}`;
  return `sz${code}`;
}

export function stockHash(value: string): string {
  const symbol = codeToSymbol(value);
  return symbol ? `#/stock/${symbol}` : "#/stock";
}

/** "#/stock/sh600519" -> "sh600519"; "#/stock" -> "". */
export function symbolFromHash(hash: string): string {
  const m = String(hash ?? "").match(/^#\/stock\/([a-z]{2}\d{6})/i);
  return m ? codeToSymbol(m[1]) : "";
}

/** Ctrl/Cmd+K anywhere, or "/" outside a text field, opens search. */
export function isSearchHotkey(e: {
  key: string; ctrlKey?: boolean; metaKey?: boolean;
  target?: { tagName?: string; isContentEditable?: boolean } | null;
}): boolean {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") return true;
  if (e.key !== "/") return false;
  const t = e.target;
  const tag = (t?.tagName ?? "").toUpperCase();
  return !t?.isContentEditable
    && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT";
}

export function parseTags(text: string): string[] {
  return [...new Set(String(text ?? "")
    .split(/[,，、\s]+/).map((s) => s.trim()).filter(Boolean))];
}
