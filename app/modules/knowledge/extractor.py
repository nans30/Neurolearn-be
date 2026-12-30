import re
from collections import Counter
from dataclasses import dataclass

STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "are",
    "was",
    "were",
    "have",
    "has",
    "had",
    "not",
    "but",
    "can",
    "will",
    "into",
    "using",
    "used",
    "page",
    "slide",
    "sheet",
    "table",
    "document",
    "content",
    "manual",
    "note",
    "chapter",
    "section",
    "introduction",
    "overview",
    "summary",
    "yang",
    "dan",
    "untuk",
    "dengan",
    "dari",
    "pada",
    "adalah",
    "dalam",
    "sebagai",
    "atau",
}

DEFINITION_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9\-/ ]{2,42}?)\s+(?:is|are|refers to|means|adalah)\s+([^.\n]{15,200}\.?)"
)
TITLE_PHRASE_RE = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b")
GENERIC_SECTION_RE = re.compile(r"^(Page|Slide|Table|Sheet)\s*[:#]?\s*\d*$", re.IGNORECASE)


@dataclass(slots=True)
class ExtractedConceptDraft:
    name: str
    slug: str
    definition: str | None
    importance_score: float
    mention_count: int
    chunk_indices: list[int]


@dataclass(slots=True)
class ExtractedRelationDraft:
    source_slug: str
    target_slug: str
    relation_type: str
    weight: float
    evidence_chunk_index: int | None


def slugify_concept(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return cleaned[:160] or "concept"


def _is_valid_concept_name(name: str) -> bool:
    cleaned = name.strip()
    if len(cleaned) < 3 or len(cleaned) > 60:
        return False
    if GENERIC_SECTION_RE.match(cleaned):
        return False
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", cleaned)]
    if not words:
        return False
    return not all(w in STOPWORDS or len(w) <= 2 for w in words)


def extract_concepts_and_relations(
    *,
    document_title: str,
    chunks: list[tuple[int, str | None, str]],
    max_concepts: int = 12,
) -> tuple[str, list[ExtractedConceptDraft], list[ExtractedRelationDraft]]:
    """Deterministic concept & co-occurrence relation extractor from document chunks.

    Inputs: list of (chunk_index, section_title, content).
    Returns: (topic_name, concepts, relations).
    """
    topic_name = document_title.strip()[:120] or "General Study"

    definitions: dict[str, str] = {}
    display_names: dict[str, str] = {}
    scores: Counter[str] = Counter()
    mentions: Counter[str] = Counter()
    chunk_hits: dict[str, set[int]] = {}

    def _register(name: str, chunk_idx: int, weight: int, definition: str | None = None) -> None:
        if not _is_valid_concept_name(name):
            return
        slug = slugify_concept(name)
        display_names.setdefault(slug, name.strip())
        scores[slug] += weight
        mentions[slug] += 1
        chunk_hits.setdefault(slug, set()).add(chunk_idx)
        if definition and slug not in definitions:
            definitions[slug] = definition.strip()[:300]

    for chunk_idx, section_title, content in chunks:
        if section_title and not GENERIC_SECTION_RE.match(section_title.strip()):
            clean_heading = re.sub(r"^Sheet:\s*", "", section_title.strip(), flags=re.IGNORECASE)
            _register(clean_heading, chunk_idx, weight=4)

        for match in DEFINITION_RE.finditer(content):
            term = match.group(1).strip()
            desc = f"{term} — {match.group(2).strip()}"
            _register(term, chunk_idx, weight=5, definition=desc)

        for match in TITLE_PHRASE_RE.finditer(content):
            phrase = match.group(1).strip()
            if len(phrase.split()) >= 2 or len(phrase) >= 5:
                _register(phrase, chunk_idx, weight=2)

    # Fallback: top domain keywords if very few structured terms were found
    if len(scores) < 3:
        word_counts: Counter[str] = Counter()
        word_chunks: dict[str, set[int]] = {}
        for chunk_idx, _, content in chunks:
            for tok in re.findall(r"[A-Za-z][A-Za-z0-9\-]{3,}", content):
                low = tok.lower()
                if low in STOPWORDS:
                    continue
                word_counts[low] += 1
                word_chunks.setdefault(low, set()).add(chunk_idx)
        for word, count in word_counts.most_common(6):
            slug = slugify_concept(word)
            if slug not in scores:
                display_names[slug] = word.title()
                scores[slug] = count
                mentions[slug] = count
                chunk_hits[slug] = word_chunks[word]

    top_slugs = [slug for slug, _ in scores.most_common(max_concepts)]
    max_score = max((scores[s] for s in top_slugs), default=1)

    concepts = [
        ExtractedConceptDraft(
            name=display_names[slug],
            slug=slug,
            definition=definitions.get(slug),
            importance_score=round(min(1.0, max(0.15, scores[slug] / max_score)), 2),
            mention_count=mentions[slug],
            chunk_indices=sorted(chunk_hits.get(slug, set())),
        )
        for slug in top_slugs
    ]

    # Build co-occurrence relations between concepts sharing chunks
    relations: list[ExtractedRelationDraft] = []
    seen_pairs: set[tuple[str, str]] = set()
    for i, src in enumerate(concepts):
        src_set = set(src.chunk_indices)
        for tgt in concepts[i + 1 :]:
            overlap = src_set.intersection(tgt.chunk_indices)
            if not overlap:
                continue
            pair = (src.slug, tgt.slug)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            relations.append(
                ExtractedRelationDraft(
                    source_slug=src.slug,
                    target_slug=tgt.slug,
                    relation_type="related_to",
                    weight=float(len(overlap)),
                    evidence_chunk_index=min(overlap),
                )
            )

    return topic_name, concepts, relations
