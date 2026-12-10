"""RAG-движок для поиска по учебному корпусу ПромТеха (module_08/data/corpus).

Использует реальное векторное хранилище Qdrant (встроенный режим embedded, без Docker)
и локальную мультиязычную модель эмбеддингов paraphrase-multilingual-MiniLM-L12-v2.
При первом запуске или изменении корпуса индекс пересобирается автоматически.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import re
import threading
import uuid
from pathlib import Path

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams
from sentence_transformers import SentenceTransformer

BASE_DIR = Path(__file__).parent
CORPUS_DIR = BASE_DIR / "data" / "corpus"
DB_PATH = BASE_DIR / "qdrant_db"
MANIFEST_PATH = DB_PATH / "manifest.json"
COLLECTION_NAME = "promtech_m08_chunks"
MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"

CHUNK_SIZE = 600
OVERLAP = 150
NAMESPACE = uuid.UUID("7a9b1c3d-4e52-4c8b-9f11-3d5e7f9a1b24")

# Порог косинусной близости: отсекает нерелевантные вопросы (например, кадры/отпуск/зарплату)
MIN_SCORE = 0.58
_LAT_TO_CYR = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")

_MODEL: SentenceTransformer | None = None
_CLIENT: QdrantClient | None = None
_LOCK = threading.Lock()


def _get_model() -> SentenceTransformer:
    global _MODEL
    if _MODEL is None:
        try:
            _MODEL = SentenceTransformer(MODEL_NAME, local_files_only=True)
        except Exception:
            _MODEL = SentenceTransformer(MODEL_NAME)
    return _MODEL


def _close_client() -> None:
    global _CLIENT
    if _CLIENT is not None:
        try:
            _CLIENT.close()
        except Exception:
            pass
        _CLIENT = None


atexit.register(_close_client)


def _get_client() -> QdrantClient:
    global _CLIENT
    if _CLIENT is None:
        DB_PATH.mkdir(parents=True, exist_ok=True)
        _CLIENT = QdrantClient(path=str(DB_PATH))
    return _CLIENT


def _corpus_fingerprint() -> str:
    h = hashlib.sha256()
    for path in sorted(CORPUS_DIR.glob("*.json")):
        h.update(path.name.encode("utf-8"))
        h.update(path.read_bytes())
    return h.hexdigest()[:16]


def _chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = OVERLAP) -> list[str]:
    step = size - overlap
    chunks: list[str] = []
    start = 0
    while start < len(text):
        piece = text[start:start + size].strip()
        if piece:
            chunks.append(piece)
        start += step
    return chunks


def _load_chunks() -> list[dict]:
    chunks: list[dict] = []
    for path in sorted(CORPUS_DIR.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for rec_no, rec in enumerate(doc.get("records", [])):
            pieces = _chunk_text(rec.get("text", ""))
            for chunk_no, piece in enumerate(pieces):
                key = f"{doc['doc_id']}|{rec_no}|{rec.get('section')}|{chunk_no}"
                chunks.append({
                    "id": str(uuid.uuid5(NAMESPACE, key)),
                    "payload": {
                        "doc_id": doc["doc_id"],
                        "type": doc.get("type", ""),
                        "title": doc.get("title", ""),
                        "equipment": doc.get("equipment", []),
                        "date": doc.get("date", ""),
                        "section": rec.get("section") or "",
                        "page": rec.get("page"),
                        "text": piece,
                    },
                })
    return chunks


def ensure_index(force: bool = False) -> None:
    """Проверяет актуальность индекса Qdrant и при необходимости пересобирает его."""
    with _LOCK:
        client = _get_client()
        fingerprint = _corpus_fingerprint()

        if not force and MANIFEST_PATH.exists():
            manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            existing = {c.name for c in client.get_collections().collections}
            if (
                manifest.get("fingerprint") == fingerprint
                and manifest.get("model") == MODEL_NAME
                and COLLECTION_NAME in existing
            ):
                return

        chunks = _load_chunks()
        model = _get_model()
        vectors = model.encode([c["payload"]["text"] for c in chunks], normalize_embeddings=True)
        dim = int(vectors.shape[1])

        existing = {c.name for c in client.get_collections().collections}
        if COLLECTION_NAME in existing:
            client.delete_collection(COLLECTION_NAME)

        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )
        points = [
            PointStruct(id=c["id"], vector=vec.tolist(), payload=c["payload"])
            for c, vec in zip(chunks, vectors)
        ]
        client.upsert(collection_name=COLLECTION_NAME, points=points)

        MANIFEST_PATH.write_text(
            json.dumps(
                {
                    "fingerprint": fingerprint,
                    "model": MODEL_NAME,
                    "chunks_count": len(chunks),
                    "min_score": MIN_SCORE,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )


def _extract_query_codes(question: str) -> set[str]:
    """Извлекает промышленные коды/идентификаторы из вопроса для гибридного бустинга."""
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+(?:[-.][A-Za-zА-Яа-яЁё0-9]+)+", question)
    codes: set[str] = set()
    for tok in tokens:
        up = tok.upper()
        codes.add(up)
        codes.add(up.translate(_LAT_TO_CYR))
    return codes


def search_docs(question: str, top_k: int = 4, min_score: float = MIN_SCORE) -> dict:
    """Гибридный поиск (Qdrant cosine + совпадение кодов оборудования/документов)."""
    ensure_index()
    with _LOCK:
        model = _get_model()
        client = _get_client()

        q_vec = model.encode([question], normalize_embeddings=True)[0].tolist()
        response = client.query_points(
            collection_name=COLLECTION_NAME,
            query=q_vec,
            limit=25,
            with_payload=True,
        )

    query_codes = _extract_query_codes(question)
    scored: list[tuple[float, dict]] = []
    best_score = 0.0

    for pt in response.points:
        vec_score = float(pt.score)
        p = pt.payload or {}
        doc_id = str(p.get("doc_id", "")).upper()
        eq_list = {str(e).upper().translate(_LAT_TO_CYR) for e in (p.get("equipment") or [])}

        boost = 0.0
        if query_codes:
            if any(code in doc_id or code in eq_list for code in query_codes):
                boost = 0.25

        final_score = min(1.0, vec_score + boost)
        best_score = max(best_score, final_score)
        if final_score >= min_score:
            scored.append((final_score, p))

    scored.sort(key=lambda item: item[0], reverse=True)

    hits: list[dict] = []
    sources: list[str] = []
    seen_sources: set[str] = set()

    for score, p in scored[:top_k]:
        doc_id = p.get("doc_id", "")
        section = p.get("section", "")
        src_label = f"{doc_id} ({section})" if section else doc_id
        if src_label and src_label not in seen_sources:
            seen_sources.add(src_label)
            sources.append(src_label)
        hits.append({
            "doc_id": doc_id,
            "type": p.get("type", ""),
            "title": p.get("title", ""),
            "section": section,
            "date": p.get("date", ""),
            "score": round(score, 4),
            "text": p.get("text", ""),
        })

    if not hits:
        return {
            "found": False,
            "best_score": round(best_score, 4),
            "hits": [],
            "sources": [],
            "message": "В базе документации ПромТеха релевантных материалов не найдено.",
        }

    return {
        "found": True,
        "best_score": round(best_score, 4),
        "hits": hits,
        "sources": sources,
    }


if __name__ == "__main__":
    ensure_index(force=True)
    test_queries = [
        "Какой срок устранения критичных неисправностей насосов?",
        "Что случилось по журналу инцидентов с реле давления насоса НМ-205?",
        "Карточка оборудования НМ-205 статус и характеристики",
        "Как оформить отпуск и кому подать заявление?",
        "Когда выплачивается зарплата мастера смены?",
    ]
    for q in test_queries:
        res = search_docs(q)
        print(f"\nQ: {q}")
        print(f"  found={res['found']} best_score={res['best_score']} sources={res['sources']}")
        for h in res["hits"][:2]:
            print(f"    [{h['score']}] {h['doc_id']} | {h['section']}")
