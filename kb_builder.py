# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data" / "kb"
CHUNKS_PATH = DATA_DIR / "chunks.json"

DEFAULT_PDFS = [
    Path(r"D:\谷歌下载\魔鬼聊天术-电子版-下载.pdf"),
    Path(r"D:\谷歌下载\2023-03《魔鬼沟通学》.pdf"),
]


@dataclass(frozen=True)
class Chunk:
    id: str
    source: str
    page_start: int
    page_end: int
    text: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "source": self.source,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "text": self.text,
        }


def clean_text(text: str) -> str:
    text = text.replace("\x00", "")
    text = "".join(ch for ch in text if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pdf_pages(pdf_path: Path) -> list[tuple[int, str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("缺少 pypdf。请先安装：py -m pip install pypdf") from exc

    reader = PdfReader(str(pdf_path))
    pages: list[tuple[int, str]] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            text = clean_text(page.extract_text() or "")
        except Exception:
            text = ""
        if text:
            pages.append((idx, text))
    return pages


def make_chunks(
    pdf_paths: Iterable[Path],
    chunk_size: int = 900,
    overlap: int = 180,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for pdf_path in pdf_paths:
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF 不存在：{pdf_path}")
        source = pdf_path.name
        pages = extract_pdf_pages(pdf_path)
        for page_num, page_text in pages:
            start = 0
            chunk_index = 0
            while start < len(page_text):
                end = min(len(page_text), start + chunk_size)
                text = page_text[start:end].strip()
                if len(text) >= 80:
                    chunks.append(
                        Chunk(
                            id=f"{pdf_path.stem}-p{page_num}-{chunk_index}",
                            source=source,
                            page_start=page_num,
                            page_end=page_num,
                            text=text,
                        )
                    )
                if end == len(page_text):
                    break
                start = max(0, end - overlap)
                chunk_index += 1
    return chunks


def build_knowledge_base(pdf_paths: Iterable[Path] | None = None, force: bool = False) -> list[dict]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CHUNKS_PATH.exists() and not force:
        return load_chunks()

    chunks = make_chunks(pdf_paths or DEFAULT_PDFS)
    payload = {
        "version": 1,
        "sources": [str(p) for p in (pdf_paths or DEFAULT_PDFS)],
        "chunks": [chunk.to_dict() for chunk in chunks],
    }
    CHUNKS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload["chunks"]


def load_chunks() -> list[dict]:
    if not CHUNKS_PATH.exists():
        return build_knowledge_base(force=True)
    payload = json.loads(CHUNKS_PATH.read_text(encoding="utf-8"))
    return payload.get("chunks", [])


def tokenize(text: str) -> list[str]:
    text = text.lower()
    tokens: list[str] = []
    tokens.extend(re.findall(r"[a-z0-9_]{2,}", text))

    cjk_runs = re.findall(r"[\u4e00-\u9fff]{1,}", text)
    for run in cjk_runs:
        tokens.extend(list(run))
        if len(run) >= 2:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
        if len(run) >= 3:
            tokens.extend(run[i : i + 3] for i in range(len(run) - 2))

    if "?" in text or "？" in text:
        tokens.append("__question__")
    if "!" in text or "！" in text:
        tokens.append("__emphasis__")
    if "..." in text or "……" in text:
        tokens.append("__ellipsis__")
    return tokens


class KnowledgeBase:
    def __init__(self, chunks: list[dict] | None = None) -> None:
        self.chunks = chunks if chunks is not None else load_chunks()
        self._chunk_terms: list[Counter[str]] = []
        self._idf: dict[str, float] = {}
        self._norms: list[float] = []
        self._index()

    def _index(self) -> None:
        doc_freq: defaultdict[str, int] = defaultdict(int)
        self._chunk_terms = []
        for chunk in self.chunks:
            counts = Counter(tokenize(chunk.get("text", "")))
            self._chunk_terms.append(counts)
            for term in counts:
                doc_freq[term] += 1

        total = max(1, len(self.chunks))
        self._idf = {
            term: math.log((1 + total) / (1 + freq)) + 1.0 for term, freq in doc_freq.items()
        }
        self._norms = []
        for counts in self._chunk_terms:
            norm = math.sqrt(sum((tf * self._idf.get(term, 0.0)) ** 2 for term, tf in counts.items()))
            self._norms.append(norm or 1.0)

    def search(self, query: str, limit: int = 6) -> list[dict]:
        query_counts = Counter(tokenize(query))
        if not query_counts:
            return []

        query_norm = math.sqrt(
            sum((tf * self._idf.get(term, 0.0)) ** 2 for term, tf in query_counts.items())
        ) or 1.0

        scored: list[tuple[float, int]] = []
        for idx, counts in enumerate(self._chunk_terms):
            score = 0.0
            for term, query_tf in query_counts.items():
                if term in counts:
                    idf = self._idf.get(term, 0.0)
                    score += query_tf * idf * counts[term] * idf
            if score:
                scored.append((score / (query_norm * self._norms[idx]), idx))

        scored.sort(reverse=True)
        results: list[dict] = []
        for score, idx in scored[:limit]:
            chunk = dict(self.chunks[idx])
            chunk["score"] = round(score, 4)
            results.append(chunk)
        return results


if __name__ == "__main__":
    chunks = build_knowledge_base(force=True)
    print(f"built {len(chunks)} chunks -> {CHUNKS_PATH}")
