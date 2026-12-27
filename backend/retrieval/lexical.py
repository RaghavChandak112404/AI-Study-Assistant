"""Deterministic, zero-dependency BM25-style lexical scorer for single-document chunks."""

from dataclasses import dataclass
import math
import re
from typing import Any, Sequence

DEFAULT_BM25_K1 = 1.2
DEFAULT_BM25_B = 0.75
_EXACT_MATCH_WEIGHT = 1.0
_MORPH_MATCH_WEIGHT = 0.85
_SYNONYM_MATCH_WEIGHT = 0.50

# Conservative English function-word and conversational-filler list removed only
# from lexical query scoring when at least one content token remains.
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
        "can", "could", "did", "do", "does", "for", "from", "give", "had", "has",
        "have", "he", "her", "hers", "herself", "him", "himself", "his", "how",
        "i", "in", "is", "it", "its", "know", "knows", "list", "listed", "may",
        "me", "mention", "mentioned", "might", "must", "my", "of", "on", "or",
        "our", "person", "individual", "candidate", "applicant", "author",
        "possess", "possesses", "demonstrate", "demonstrates", "include",
        "includes", "including", "say", "shall", "she", "should", "show", "tell",
        "that", "the", "their", "them", "themselves", "there", "they", "this",
        "to", "us", "was", "we", "were", "what", "when", "where", "which", "who",
        "why", "will", "with", "would", "you", "your", "about", "explain",
        "describe", "happen", "happened", "long", "many", "much", "really",
        "please",
    }
)

# Framing words stripped ONLY for skill-presence queries (never when depth/years/
# expert/duration tokens appear, and only when a distinct named subject remains).
_SKILL_PRESENCE_FRAMING = frozenset(
    {
        "knowledge", "knowledgeable", "familiar", "familiarity", "aware",
        "capable", "ability", "able", "proficient", "proficiency", "expertise",
        "skill", "skills", "skillset", "set", "background", "experience",
        "experienced", "part", "good", "any",
    }
)
_SKILL_DEPTH_MARKERS = frozenset(
    {
        "year", "years", "month", "months", "duration", "expert", "advanced",
        "beginner", "intermediate", "senior", "junior", "mastery", "level",
        "production", "commercial", "industry", "salary", "pay", "degree",
    }
)
_SECTION_GENERIC_TERMS = frozenset(
    {
        "technical", "programming", "language", "languages", "framework",
        "frameworks", "tool", "tools", "technology", "technologies", "stack",
        "education", "project", "projects", "internship", "intern", "dates",
        "date", "company", "work", "history", "certification", "certifications",
    }
)

# Narrow suffix list for conservative morphological matching (e.g., intern <-> internship,
# date <-> dates) without damaging proper nouns, acronyms, numbers, or identifiers.
_CONSERVATIVE_SUFFIXES = ("ship", "ment", "ing", "ed", "es", "s")

# Small, domain-general synonym groups (weighted lower than exact/suffix matches).
# Contains zero document-specific entities or hardcoded answers.
_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"experience", "work", "history", "employment", "career", "role", "position", "intern", "internship", "job", "company"}),
    frozenset({"education", "academic", "study", "studied", "degree", "university", "college", "school", "coursework"}),
    frozenset({"skills", "skill", "technologies", "technology", "tools", "tool", "stack", "frameworks", "technical"}),
    frozenset({"projects", "project", "built", "developed", "engineered"}),
)

_SYNONYM_MAP: dict[str, frozenset[str]] = {}
for _grp in _SYNONYM_GROUPS:
    for _tok in _grp:
        _SYNONYM_MAP[_tok] = _grp - {_tok}

# Preserves acronyms, numbers, C++, C#, .NET, and dotted runtime tokens like Node.js.
_POSSESSIVE_RE = re.compile(r"(?:'s|\u2019s)\b")
_TOKEN_RE = re.compile(r"\.net\b|[a-z0-9]+(?:\.(?:js|ts|py|io|net|ai))?[+#]*")


@dataclass(frozen=True)
class LexicalScore:
    bm25_score: float
    matched_terms: int
    total_query_terms: int
    coverage: float
    # Phase 4.3 split direct-vs-synonym evidence (backward-compatible defaults).
    direct_bm25_score: float = 0.0
    norm_direct_bm25: float = 0.0
    direct_coverage: float = 0.0
    synonym_bm25_score: float = 0.0
    norm_synonym_bm25: float = 0.0
    rank_bm25_score: float = 0.0
    expanded_coverage: float = 0.0
    matched_direct_terms: int = 0
    matched_synonym_terms: int = 0


def max_single_term_idf(n_docs: int) -> float:
    """Maximum possible BM25+ IDF for a unique term (df=1) in a document of n_docs chunks."""
    if n_docs <= 1:
        return 1.0
    return math.log((n_docs - 0.5) / 1.5 + 1.0)


def tokenize_text(text: str) -> list[str]:
    """Lowercase and split into alphanumeric/tech tokens while preserving names, dates, and acronyms."""
    if not isinstance(text, str) or not text:
        return []
    cleaned = _POSSESSIVE_RE.sub("", text.lower())
    return _TOKEN_RE.findall(cleaned)


def extract_query_terms(query: str) -> list[str]:
    """Return unique normalized content terms from the query (preserving deterministic order).

    Applies general framing-word removal for skill-presence paraphrases (e.g.
    'Does he have knowledge of Python?' -> ['python'], 'Can he work with Python?' -> ['python'])
    while preserving depth/duration terms ('years', 'expert', 'duration') and section
    queries ('skills', 'languages', 'work history', 'Which company did I work at?').
    """
    if not isinstance(query, str) or not query:
        return []
    # Neutralize idiomatic 'work with <skill>' phrasing without removing 'work' globally.
    prepped = re.sub(r"\bwork(?:s|ed|ing)?\s+with\b", " ", query.lower())
    raw_tokens = tokenize_text(prepped)
    if not raw_tokens:
        raw_tokens = tokenize_text(query)
    if not raw_tokens:
        return []
    content = [tok for tok in raw_tokens if tok not in _STOPWORDS]
    selected = content if content else raw_tokens
    deduped = list(dict.fromkeys(selected))

    # Only strip skill-presence framing if NO depth/duration marker is present AND
    # at least one specific named non-section subject token remains.
    has_depth_marker = any(t in _SKILL_DEPTH_MARKERS for t in deduped)
    if not has_depth_marker:
        named_subjects = [
            t for t in deduped
            if t not in _SKILL_PRESENCE_FRAMING and t not in _SECTION_GENERIC_TERMS
        ]
        if named_subjects and any(t in _SKILL_PRESENCE_FRAMING for t in deduped):
            return named_subjects

    return deduped


def _token_match_weight(query_term: str, doc_term: str) -> float:
    """Return 1.0 for exact, 0.85 for conservative suffix, 0.65 for general synonym, else 0.0."""
    if query_term == doc_term:
        return _EXACT_MATCH_WEIGHT

    if len(query_term) >= 4 and len(doc_term) >= 4:
        shorter, longer = (
            (query_term, doc_term) if len(query_term) < len(doc_term) else (doc_term, query_term)
        )
        if longer.startswith(shorter) and longer[len(shorter) :] in _CONSERVATIVE_SUFFIXES:
            return _MORPH_MATCH_WEIGHT

    # Check conservative concept synonym group (weighted strictly below exact/suffix).
    syns = _SYNONYM_MAP.get(query_term)
    if syns is not None and doc_term in syns:
        return _SYNONYM_MATCH_WEIGHT
    return 0.0


def score_chunks_bm25(
    query: str,
    chunk_texts: Sequence[str],
    *,
    k1: float = DEFAULT_BM25_K1,
    b: float = DEFAULT_BM25_B,
) -> list[LexicalScore]:
    """Compute split direct-vs-synonym BM25+ scores strictly over single-document chunks.

    Direct evidence (exact + conservative morphological matches) computes its own
    uncontaminated document frequency (direct_dfs), IDF, bm25_score, and coverage so
    synonym expansion can never collapse the IDF of exact terms or inflate coverage.

    Synonym-only matches receive a capped, damped weight (_SYNONYM_MATCH_WEIGHT) and
    contribute strictly to synonym_bm25_score / expanded_coverage / rank_bm25_score.
    """
    n_docs = len(chunk_texts)
    if n_docs == 0:
        return []

    query_terms = extract_query_terms(query)
    if not query_terms:
        return [
            LexicalScore(bm25_score=0.0, matched_terms=0, total_query_terms=0, coverage=0.0)
            for _ in range(n_docs)
        ]

    doc_tokens_list = [tokenize_text(t) for t in chunk_texts]
    doc_lengths = [len(toks) for toks in doc_tokens_list]
    avgdl = sum(doc_lengths) / n_docs if n_docs > 0 else 0.0
    if avgdl <= 0.0:
        return [
            LexicalScore(
                bm25_score=0.0,
                matched_terms=0,
                total_query_terms=len(query_terms),
                coverage=0.0,
            )
            for _ in range(n_docs)
        ]

    direct_wtfs: list[list[float]] = []
    syn_flags: list[list[bool]] = []
    direct_dfs: list[int] = [0] * len(query_terms)
    expanded_dfs: list[int] = [0] * len(query_terms)

    for tokens in doc_tokens_list:
        term_counts: dict[str, int] = {}
        for tok in tokens:
            term_counts[tok] = term_counts.get(tok, 0) + 1

        row_direct: list[float] = []
        row_syn: list[bool] = []
        for q_idx, q_term in enumerate(query_terms):
            direct_w_tf = 0.0
            syn_matched = False
            for d_tok, cnt in term_counts.items():
                w = _token_match_weight(q_term, d_tok)
                if w >= _MORPH_MATCH_WEIGHT:
                    direct_w_tf += w * cnt
                elif w > 0.0:
                    syn_matched = True
            row_direct.append(direct_w_tf)
            # Only record synonym-only flag when no direct match exists for this term.
            row_syn.append(direct_w_tf == 0.0 and syn_matched)
            if direct_w_tf > 0.0:
                direct_dfs[q_idx] += 1
            if direct_w_tf > 0.0 or syn_matched:
                expanded_dfs[q_idx] += 1
        direct_wtfs.append(row_direct)
        syn_flags.append(row_syn)

    direct_idfs = [
        math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
        for df in direct_dfs
    ]
    expanded_idfs = [
        math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
        for df in expanded_dfs
    ]
    idf_cap = max_single_term_idf(n_docs)
    n_q = len(query_terms)

    results: list[LexicalScore] = []
    for doc_idx in range(n_docs):
        dl = doc_lengths[doc_idx]
        norm = k1 * (1.0 - b + b * (dl / avgdl))
        direct_score = 0.0
        syn_score = 0.0
        matched_direct = 0
        matched_syn = 0

        for q_idx in range(n_q):
            dw = direct_wtfs[doc_idx][q_idx]
            if dw > 0.0:
                matched_direct += 1
                direct_score += direct_idfs[q_idx] * ((dw * (k1 + 1.0)) / (dw + norm))
            elif syn_flags[doc_idx][q_idx]:
                matched_syn += 1
                syn_score += expanded_idfs[q_idx] * (
                    (_SYNONYM_MATCH_WEIGHT * (k1 + 1.0)) / (_SYNONYM_MATCH_WEIGHT + norm)
                )

        direct_cov = matched_direct / n_q
        exp_cov = (matched_direct + matched_syn) / n_q
        norm_direct = direct_score / idf_cap if idf_cap > 0.0 else 0.0
        norm_syn = syn_score / idf_cap if idf_cap > 0.0 else 0.0
        rank_score = direct_score + syn_score

        results.append(
            LexicalScore(
                bm25_score=round(direct_score, 6),
                matched_terms=matched_direct,
                total_query_terms=n_q,
                coverage=round(direct_cov, 6),
                direct_bm25_score=round(direct_score, 6),
                norm_direct_bm25=round(norm_direct, 6),
                direct_coverage=round(direct_cov, 6),
                synonym_bm25_score=round(syn_score, 6),
                norm_synonym_bm25=round(norm_syn, 6),
                rank_bm25_score=round(rank_score, 6),
                expanded_coverage=round(exp_cov, 6),
                matched_direct_terms=matched_direct,
                matched_synonym_terms=matched_syn,
            )
        )
    return results


def compute_rrf_scores(
    dense_scores: Sequence[float],
    lexical_scores: Sequence[LexicalScore],
    chunk_sort_keys: Sequence[tuple[Any, ...]],
    *,
    rrf_k: int = 60,
    dense_weight: float = 0.5,
    lexical_weight: float = 0.5,
) -> list[float]:
    """Combine dense and lexical rankings using weighted Reciprocal Rank Fusion (RRF).

    Only chunks with bm25_score > 0 receive a lexical rank contribution, so zero-match
    chunks never gain an artificial lexical boost. Ties break deterministically via
    chunk_sort_keys (e.g., (page_number, chunk_index, chunk_id)).
    """
    n = len(dense_scores)
    if n == 0:
        return []
    if len(lexical_scores) != n or len(chunk_sort_keys) != n:
        raise ValueError("Score and sort-key sequences must have equal length.")

    dense_order = sorted(
        range(n),
        key=lambda i: (-dense_scores[i], chunk_sort_keys[i]),
    )
    dense_ranks = {idx: rank for rank, idx in enumerate(dense_order, start=1)}

    lexical_candidates = [
        i for i in range(n)
        if max(lexical_scores[i].rank_bm25_score, lexical_scores[i].bm25_score) > 0.0
    ]
    lexical_order = sorted(
        lexical_candidates,
        key=lambda i: (
            -(lexical_scores[i].direct_bm25_score > 0.0),
            -max(lexical_scores[i].rank_bm25_score, lexical_scores[i].bm25_score),
            -dense_scores[i],
            chunk_sort_keys[i],
        ),
    )
    lexical_ranks = {idx: rank for rank, idx in enumerate(lexical_order, start=1)}

    fused: list[float] = []
    for i in range(n):
        score = dense_weight / (rrf_k + dense_ranks[i])
        lex_rank = lexical_ranks.get(i)
        if lex_rank is not None:
            score += lexical_weight / (rrf_k + lex_rank)
        fused.append(round(score, 8))
    return fused
