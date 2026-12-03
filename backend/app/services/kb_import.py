"""Book/document import for the knowledge base.

User-supplied local files only (md/txt, PDF text layer when
extractable). Imported text lives in the user's own SQLite DB,
never in the repo. Chunks keep page/chapter citations; documents
and the inverted index are versioned and rebuildable.
"""
import base64
import hashlib
import re
import zlib

CHUNK_CHARS = 800


def _chunk_text(text, page, chapter, out):
    text = re.sub(r"\n{3,}", "\n\n", text or "").strip()
    while len(text) > CHUNK_CHARS:
        cut = text.rfind("\n", 0, CHUNK_CHARS)
        if cut < CHUNK_CHARS // 2:
            cut = CHUNK_CHARS
        out.append({"page": page, "chapter": chapter,
                    "text": text[:cut].strip()})
        text = text[cut:].strip()
    if text:
        out.append({"page": page, "chapter": chapter, "text": text})


def parse_markdown(text):
    """Headings become chapters; \\f page breaks become pages."""
    chunks, chapter, buf = [], "", []
    page = 1

    def flush():
        if buf:
            _chunk_text("\n".join(buf), page, chapter, chunks)
            buf.clear()

    for line in (text or "").split("\n"):  # keep \f page breaks
        if "\f" in line:
            flush()
            page += line.count("\f")
            line = line.replace("\f", "")
        m = re.match(r"^#{1,6}\s+(.*)", line)
        if m:
            flush()
            chapter = m.group(1).strip()
            continue
        buf.append(line)
    flush()
    return chunks


def parse_text(text):
    chunks = []
    for i, part in enumerate((text or "").split("\f"), start=1):
        _chunk_text(part, i, "", chunks)
    return chunks


def _pdf_unescape(s):
    return (s.replace(r"\(", "(").replace(r"\)", ")")
             .replace(r"\\", "\\"))


def parse_pdf(data):
    """Best-effort PDF text-layer extraction (stdlib only).

    Uses pypdf when installed; otherwise inflates FlateDecode
    streams and pulls Tj/TJ strings page by page. Scanned/image
    PDFs yield no chunks and the caller reports that honestly."""
    try:
        import io
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        chunks = []
        for i, page in enumerate(reader.pages, start=1):
            _chunk_text(page.extract_text() or "", i, "", chunks)
        return chunks
    except ImportError:
        pass
    chunks = []
    page = 0
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        raw = m.group(1).strip(b"\r\n")
        try:
            content = zlib.decompress(raw)
        except zlib.error:
            continue
        if b"Tj" not in content and b"TJ" not in content:
            continue
        page += 1
        parts = []
        for tm in re.finditer(rb"\((?:[^()\\]|\\.)*\)\s*Tj", content):
            parts.append(_pdf_unescape(
                tm.group(0)[1:tm.group(0).rfind(b")")].decode(
                    "latin-1", "replace")))
        for tm in re.finditer(rb"\[(.*?)\]\s*TJ", content, re.S):
            for sm in re.finditer(rb"\((?:[^()\\]|\\.)*\)", tm.group(1)):
                parts.append(_pdf_unescape(
                    sm.group(0)[1:-1].decode("latin-1", "replace")))
        _chunk_text(" ".join(parts), page, "", chunks)
    return chunks


def parse_document(filename, content_text=None, content_base64=None):
    """-> (format, chunks, content_hash). Raises ValueError on
    unsupported/empty input instead of importing nothing silently."""
    name = str(filename or "").lower()
    if name.endswith(".pdf"):
        if not content_base64:
            raise ValueError("pdf import needs content_base64")
        data = base64.b64decode(content_base64)
        chunks, fmt = parse_pdf(data), "pdf"
        digest = hashlib.sha256(data).hexdigest()
    elif name.endswith((".md", ".markdown")):
        text = content_text or ""
        chunks, fmt = parse_markdown(text), "md"
        digest = hashlib.sha256(text.encode()).hexdigest()
    elif name.endswith(".txt"):
        text = content_text or ""
        chunks, fmt = parse_text(text), "txt"
        digest = hashlib.sha256(text.encode()).hexdigest()
    else:
        raise ValueError("only .md/.txt/.pdf import is supported")
    chunks = [c for c in chunks if c["text"]]
    if not chunks:
        raise ValueError("no extractable text (scanned PDF?)")
    return fmt, chunks, digest


def index_terms(text):
    """CJK bigrams + latin words for the inverted index."""
    terms = set(re.findall(r"[a-z0-9]{2,}", (text or "").lower()))
    cjk = re.sub(r"[^一-鿿]", "", text or "")
    terms.update(cjk[i:i + 2] for i in range(len(cjk) - 1))
    return terms
