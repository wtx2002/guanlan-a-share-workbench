"""Book/document import for the knowledge base.

User-supplied local files only (md/txt, PDF text layer when
extractable). Imported text lives in the user's own SQLite DB,
never in the repo. Chunks keep page/chapter citations; documents
and the inverted index are versioned and rebuildable.
"""
import base64
import hashlib
import logging
import re
import zlib

logger = logging.getLogger(__name__)

CHUNK_CHARS = 800
# Phase 3 decompression-bomb / memory caps. A book PDF is far below
# these; anything past them is rejected or skipped, never inflated
# unbounded into memory.
MAX_PDF_BYTES = 64 * 1024 * 1024        # decoded upload
MAX_TEXT_CHARS = 32 * 1024 * 1024       # md/txt upload
MAX_STREAM_BYTES = 16 * 1024 * 1024     # one FlateDecode stream
MAX_EXTRACTED_CHARS = 32 * 1024 * 1024  # total extracted text
MAX_PDF_PAGES = 5000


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


def _inflate_capped(raw, max_bytes=MAX_STREAM_BYTES):
    """zlib inflate with a hard output cap (max_length): a crafted
    stream expanding past the cap raises instead of OOMing."""
    obj = zlib.decompressobj()
    out = obj.decompress(raw, max_bytes + 1)
    if len(out) > max_bytes or obj.unconsumed_tail:
        raise ValueError("pdf stream exceeds decompression cap")
    return out


def parse_pdf(data):
    """Best-effort PDF text-layer extraction.

    Uses pypdf (formal dependency, Phase 3) for correct CJK text;
    if pypdf is missing or fails on the file, falls back to
    inflating FlateDecode streams (capped) and pulling Tj/TJ
    strings page by page. Scanned/image PDFs yield no chunks and
    the caller reports that honestly."""
    if len(data) > MAX_PDF_BYTES:
        raise ValueError(
            f"pdf too large: {len(data)} bytes > cap {MAX_PDF_BYTES}")
    try:
        import io

        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ValueError(
                f"pdf has {len(reader.pages)} pages"
                f" > cap {MAX_PDF_PAGES}")
        chunks, total = [], 0
        for i, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            total += len(text)
            if total > MAX_EXTRACTED_CHARS:
                raise ValueError("pdf extracted text exceeds cap")
            _chunk_text(text, i, "", chunks)
        return chunks
    except ImportError:
        pass  # stdlib fallback below
    except ValueError:
        raise
    except Exception:
        logger.warning("pypdf extraction failed; stdlib fallback",
                       exc_info=True)
    chunks = []
    page = 0
    total = 0
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        raw = m.group(1).strip(b"\r\n")
        try:
            content = _inflate_capped(raw)
        except (zlib.error, ValueError):
            continue  # corrupt or bomb stream: skip, never inflate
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
        text = " ".join(parts)
        total += len(text)
        if total > MAX_EXTRACTED_CHARS:
            raise ValueError("pdf extracted text exceeds cap")
        _chunk_text(text, page, "", chunks)
    return chunks


def parse_document(filename, content_text=None, content_base64=None):
    """-> (format, chunks, content_hash). Raises ValueError on
    unsupported/empty input instead of importing nothing silently."""
    name = str(filename or "").lower()
    if name.endswith(".pdf"):
        if not content_base64:
            raise ValueError("pdf import needs content_base64")
        # Reject before decoding when the encoded size already
        # proves the payload is over cap (base64 inflates ~4/3).
        if len(content_base64) > MAX_PDF_BYTES * 4 // 3 + 1024:
            raise ValueError("pdf import exceeds size cap")
        data = base64.b64decode(content_base64)
        chunks, fmt = parse_pdf(data), "pdf"
        digest = hashlib.sha256(data).hexdigest()
    elif name.endswith((".md", ".markdown")):
        text = content_text or ""
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError("document text exceeds size cap")
        chunks, fmt = parse_markdown(text), "md"
        digest = hashlib.sha256(text.encode()).hexdigest()
    elif name.endswith(".txt"):
        text = content_text or ""
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError("document text exceeds size cap")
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
