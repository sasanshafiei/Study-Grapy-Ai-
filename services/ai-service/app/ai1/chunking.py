import re


def chunk_section(text: str, max_words: int = 220, overlap: int = 40, min_words: int = 1) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    cur: list[str] = []
    for p in paras:
        words = p.split()
        if len(words) > max_words:
            if cur:
                chunks.append(" ".join(cur))
                cur = []
            step = max_words - overlap
            for i in range(0, len(words), step):
                chunks.append(" ".join(words[i:i + max_words]))
                if i + max_words >= len(words):
                    break
            continue
        if len(cur) + len(words) > max_words:
            chunks.append(" ".join(cur))
            cur = cur[-overlap:]
        cur += words
    if cur:
        chunks.append(" ".join(cur))
    return [c for c in chunks if len(c.split()) >= min_words]
