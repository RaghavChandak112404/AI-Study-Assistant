"""Privacy-preserving, quota-bounded enhanced recommendations (YouTube Data API v3 + Tavily Search).

PRIVACY BOUNDARY (strictly enforced):
  External providers (YouTube Data API v3, Tavily Search API) receive ONLY short,
  sanitized derived phrase/query strings (<= 80 chars, <= 8 terms) plus minimal API
  parameters. Never sent externally:
    - Full documents, extracted text, pages, or chunks
    - Chat transcripts or raw user questions
    - Personal filenames, emails, names, Google IDs (google_sub), JWTs, or document IDs
    - Citation excerpts or raw API keys in responses/logs

In-memory caching and per-user rate limiting are intentionally lightweight (no Redis
dependency) and therefore per-process only — they reset on restart and are not shared
across multiple WSGI worker processes.

Google Custom Search JSON API was replaced in Phase 5.5.1 because Google returned
403 PERMISSION_DENIED ("This project does not have the access to Custom Search JSON API")
for the project even with the API enabled.
"""

from collections import Counter, OrderedDict
from dataclasses import dataclass, field
import html
import logging
import re
import threading
import time
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit

import requests

logger = logging.getLogger(__name__)

# Hard privacy & request bounds
MAX_MANUAL_TOPIC_CHARS = 120
MAX_RECENT_QUESTIONS = 5
MAX_RECENT_QUESTION_CHARS = 300
MAX_OUTBOUND_QUERY_CHARS = 80
MAX_OUTBOUND_QUERY_TERMS = 8
MAX_EXTRACTED_TOPICS = 6
MAX_TITLE_CHARS = 160
MAX_DESCRIPTION_CHARS = 280
VALID_FILTERS = frozenset({"all", "video", "web"})

_YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
_TAVILY_SEARCH_URL = "https://api.tavily.com/search"
_YOUTUBE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")

# Curated educational/reference domain allowlist passed to Tavily include_domains.
CURATED_STUDY_DOMAINS: tuple[str, ...] = (
    "wikipedia.org",
    "geeksforgeeks.org",
    "tutorialspoint.com",
    "khanacademy.org",
    "developer.mozilla.org",
    "w3schools.com",
    "freecodecamp.org",
    "towardsdatascience.com",
    "arxiv.org",
    "stackoverflow.com",
    "javatpoint.com",
    "programiz.com",
    "realpython.com",
    "docs.python.org",
    "pytorch.org",
    "tensorflow.org",
    "scikit-learn.org",
    "huggingface.co",
    "ocw.mit.edu",
    "coursera.org",
    "udemy.com",
    "nptel.ac.in",
    "educative.io",
    "datacamp.com",
    "kaggle.com",
    "machinelearningmastery.com",
    "analyticsvidhya.com",
    "distill.pub",
    "deeplearning.ai",
    "edx.org",
    "udacity.com",
    "brilliant.org",
    "openstax.org",
    "britannica.com",
    "nature.com",
    "react.dev",
    "nodejs.org",
    "postgresql.org",
    "mongodb.com",
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE_OR_ID_RE = re.compile(r"\b(?:\+?\d[\d\s().-]{6,}\d|\d{5,})\b")
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#.]*(?:-[A-Za-z0-9+#.]+)?")
_HEADING_UPPER_RE = re.compile(r"^[A-Z][A-Z0-9\s&/:-]{2,64}$")
_HEADING_MD_RE = re.compile(r"^#{1,4}\s+(.{2,64})$")
_HEADING_TITLE_RE = re.compile(
    r"^(?:[A-Z][a-zA-Z0-9+#-]+(?:\s+(?:of|and|for|in|on|to|the|a|an|with|by|[A-Z][a-zA-Z0-9+#-]+)){0,6})$"
)
_SCHEME_IN_TOPIC_RE = re.compile(r"(?:https?|javascript|data|file)\s*:", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"[\n\r.!?;:()\[\]{}|/]+")

_NON_TOPICAL_FILENAME_TOKENS = frozenset(
    {
        "private", "secret", "confidential", "transcript", "resume", "cv",
        "passport", "salary", "contract", "invoice", "receipt", "bank",
        "student", "personal", "report", "document", "scan", "copy", "final",
        "draft", "untitled", "download", "export", "temp", "backup",
    }
)

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
        "can", "could", "did", "do", "does", "done", "each", "for", "from", "get",
        "give", "got", "had", "has", "have", "having", "he", "her", "here", "his",
        "how", "i", "if", "in", "into", "is", "it", "its", "just", "know", "like",
        "list", "made", "make", "many", "may", "me", "more", "most", "much", "my",
        "new", "no", "not", "of", "on", "one", "only", "or", "other", "our", "out",
        "over", "own", "please", "same", "say", "see", "she", "should", "show",
        "so", "some", "such", "tell", "than", "that", "the", "their", "them",
        "then", "there", "these", "they", "this", "those", "through", "to", "too",
        "under", "up", "use", "used", "using", "very", "was", "way", "we", "were",
        "what", "when", "where", "which", "while", "who", "whom", "why", "will",
        "with", "would", "you", "your", "about", "explain", "describe", "page",
        "pdf", "document", "resume", "note", "notes", "section", "summary",
        "overview", "details", "example", "examples", "also", "etc", "via", "per",
        "all", "any", "both", "work", "worked", "working", "built", "build",
        "intern", "internship", "company", "date", "dates", "duration", "year",
        "years", "month", "months", "jan", "feb", "mar", "apr", "jun", "jul",
        "aug", "sep", "sept", "oct", "nov", "dec", "remote", "hybrid", "india",
        "texas", "available", "request", "number", "numbers", "passport", "name",
        "email", "phone", "address", "github", "linkedin", "portfolio", "http",
        "https", "www", "com", "org", "test", "net", "io",
    }
)

# Generic nouns/verbs that are meaningful INSIDE a multiword domain phrase
# (e.g. "shilling attack", "recommender systems", "filler items", "profile injection")
# but must NEVER be sent alone as standalone search terms.
_GENERIC_STANDALONE_TERMS = frozenset(
    {
        "attack", "attacks", "item", "items", "target", "targets", "rating", "ratings",
        "movie", "movies", "profile", "profiles", "user", "users", "system", "systems",
        "data", "model", "models", "method", "methods", "approach", "approaches",
        "result", "results", "paper", "study", "algorithm", "algorithms", "value",
        "values", "score", "scores", "type", "types", "case", "cases", "base", "based",
        "time", "level", "high", "low", "set", "table", "figure", "chapter", "problem",
        "solution", "analysis", "evaluation", "performance", "error", "accuracy",
        "rate", "feature", "features", "input", "output", "process", "task", "tasks",
        "query", "search", "testing", "train", "training", "fake", "real", "average",
        "mean", "group", "different", "given", "order", "point", "change", "effect",
        "step", "part", "form", "large", "small", "first", "second", "third", "well",
        "resistant", "robust", "popular", "common", "simple", "main", "general",
        "number", "count", "size", "list", "information", "content", "object", "record",
        "event", "state", "source", "check", "rule", "rules", "design", "factor",
    }
)

# Document/instructional meta-language that describes packaging rather than subject matter.
_INSTRUCTIONAL_TERMS = frozenset(
    {
        "course", "courses", "slide", "slides", "lecture", "lectures", "module",
        "modules", "week", "weeks", "session", "sessions", "handout", "handouts",
        "syllabus", "assignment", "assignments", "homework", "exam", "exams",
        "quiz", "quizzes", "tutorial", "tutorials", "guide", "guides", "video",
        "videos", "book", "books", "textbook", "edition", "page", "pages",
        "appendix", "abstract", "references", "conclusion", "introduction",
        "overview", "prerequisites", "objectives", "worksheet", "exercise",
        "exercises", "lab", "labs", "unit", "units", "lesson", "lessons",
        "chapter", "chapters", "reading", "readings", "material", "materials",
        "curriculum", "outline", "topic", "topics", "section", "sections",
        "background", "motivation", "acknowledgements", "glossary", "index",
    }
)

# Weak participle/determiner-like modifiers that form low-signal phrases when paired
# with generic nouns (e.g., "selected items", "detailed notes", "given values").
# Legitimate technical modifiers (e.g., "filler" in "filler items", "shilling" in
# "shilling attacks", "profile" in "profile injection") are intentionally NOT here.
_WEAK_MODIFIERS = frozenset(
    {
        "selected", "detailed", "chosen", "picked", "following", "various",
        "different", "several", "specific", "certain", "general", "basic",
        "simple", "common", "typical", "actual", "given", "existing", "current",
        "previous", "next", "above", "below", "shown", "related", "important",
        "main", "key", "major", "minor", "new", "old", "first", "second", "third",
        "other", "possible", "similar", "corresponding", "respective", "total",
        "final", "initial", "normal", "standard", "regular", "additional",
        "further", "remaining", "proposed", "potential", "effective", "efficient",
        "high", "low", "large", "small", "good", "bad", "best", "better", "full",
        "empty", "single", "multiple", "several", "certain", "entire", "overall",
        "brief", "short", "long", "quick", "complete", "comprehensive", "advanced",
        "intermediate", "introductory", "relevant", "appropriate", "applicable",
        "particular", "individual", "overall", "primary", "secondary", "original",
    }
)

# Generic standalone heading labels that are structural rather than topical.
# Conversational task verbs, scope quantifiers, and discourse words common in
# user questions (e.g. "summarise the whole doc", "walk me through everything").
# These describe the *task*, never the study subject, and must not become
# standalone recommendation topics or contaminate outbound provider queries.
_CONVERSATIONAL_INSTRUCTION_TERMS = frozenset(
    {
        "whole", "entire", "everything", "anything", "something", "nothing",
        "everyone", "anyone", "every", "both", "neither", "either", "rest",
        "summarise", "summarize", "summarising", "summarizing", "summarised",
        "summarized", "summary", "summaries", "recap", "tldr", "gist",
        "takeaway", "takeaways", "highlight", "highlights", "outline",
        "paraphrase", "rewrite", "rephrase", "translate", "clarify",
        "elaborate", "simplify", "condense", "shorten", "expand", "explain",
        "explaining", "explained", "explanation", "describe", "describing",
        "described", "description", "compare", "comparing", "contrast",
        "contrasting", "difference", "differences", "similarity", "similarities",
        "discuss", "discussing", "mention", "mentioned", "mentions", "cover",
        "covers", "covered", "covering", "include", "includes", "included",
        "meaning", "means", "mean", "define", "defined", "definition",
        "understand", "understanding", "learn", "learning", "teach", "teaching",
        "help", "helping", "walk", "break", "down", "through", "step", "steps",
        "bullet", "bullets", "point", "points", "briefly", "simply", "clearly",
        "concisely", "completely", "fully", "totally", "easily", "quickly",
        "properly", "basically", "essentially", "specifically", "exactly",
        "talk", "talking", "about", "regarding", "concerning", "relating",
        "related", "give", "tell", "show", "find", "list", "read", "write",
        "draft", "review", "check", "answer", "answers", "question", "questions",
        "ask", "asked", "want", "need", "would", "could", "should", "might",
        "please", "kindly", "thanks", "thank", "file", "files", "text", "texts",
        "article", "articles", "report", "reports", "paper", "papers", "essay",
        "deck", "paragraph", "paragraphs", "sentence", "sentences", "passage",
        "passages", "word", "words", "thing", "things", "stuff", "idea", "ideas",
        "concept", "concepts", "info", "information", "detail", "details",
        "begin", "beginning", "start", "starting", "end", "ending", "above",
        "below", "here", "there", "inside", "within", "across", "overall",
        "general", "particular", "main", "major", "minor", "core", "key",
        "important", "essential", "relevant", "useful", "worth", "focus",
        "mentioned", "stated", "said", "written", "present", "available",
        "contained", "found", "listed", "shown", "given", "okay", "sure",
    }
)

# Prefixes for morphological families of conversational task verbs.
_CONVERSATIONAL_VERB_PREFIXES = (
    "summariz", "summaris", "paraphras", "elaborat", "simplif", "clarif",
    "explai", "describ", "translat", "rewrit", "rephras", "outlin",
    "condens", "compar", "contrast", "analyz", "analys", "understand",
    "recap", "highligh", "takeaway",
)


def _is_conversational_task_token(tok: str) -> bool:
    if tok in _CONVERSATIONAL_INSTRUCTION_TERMS:
        return True
    if "-" in tok:
        return False
    return len(tok) >= 5 and tok.startswith(_CONVERSATIONAL_VERB_PREFIXES)


def _is_substantive_question_topic(topic: str) -> bool:
    """Return True only when a derived question topic carries real subject matter."""
    if not isinstance(topic, str) or not topic.strip():
        return False
    tokens = [t.strip(".-").lower() for t in topic.split() if t.strip(".-")]
    if not tokens:
        return False
    meaningful = [
        t for t in tokens
        if t not in _STOPWORDS
        and t not in _INSTRUCTIONAL_TERMS
        and t not in _WEAK_MODIFIERS
        and not _is_conversational_task_token(t)
    ]
    if not meaningful:
        return False
    if len(meaningful) == 1 and meaningful[0] in _GENERIC_STANDALONE_TERMS:
        return False
    return _phrase_has_distinctive_term(meaningful)


_GENERIC_HEADINGS = frozenset(
    {
        "overview", "introduction", "abstract", "conclusion", "conclusions",
        "references", "summary", "objectives", "background", "motivation",
        "contents", "table contents", "appendix", "acknowledgements", "methodology",
        "discussion", "future work", "related work", "results", "evaluation",
        "experiments", "experimental setup", "implementation", "problem statement",
    }
)

_PLURAL_CANON_SKIP = frozenset(
    {
        "analysis", "basis", "class", "loss", "bias", "series", "process", "status",
        "redis", "postgres", "kubernetes", "aws", "css", "js", "ts", "os", "dns",
        "https", "faiss", "numpy", "pandas", "keras", "devops", "mlops", "systems",
        "robustness",
    }
)

_EDU_KEYWORDS = (
    "tutorial", "course", "guide", "lecture", "explained", "documentation",
    "docs", "handbook", "introduction", "intro", "fundamentals", "basics",
    "deep dive", "crash course", "lesson", "learn", "study", "roadmap",
    "overview", "paper", "survey", "research", "algorithm",
)

_EDU_HOSTS = tuple(CURATED_STUDY_DOMAINS)

_PERMANENT_OR_RETRY_BLOCKED_STATUSES = frozenset(
    {
        "not_configured", "quota_exceeded", "rate_limited",
        "provider_timeout", "network_error", "provider_error", "skipped",
    }
)


class RecommendServiceError(Exception):
    """Safe, structured error for recommendation endpoint validation/failures."""

    def __init__(self, code: str, message: str, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class ProviderOutcome:
    configured: bool
    status: str
    items: list[dict[str, Any]] = field(default_factory=list)
    error_code: str | None = None
    message: str | None = None
    cached: bool = False
    fallback_used: bool = False


class RecommendationCache:
    """Thread-safe bounded in-memory TTL cache keyed strictly by (provider, query, filter).

    Never stores user IDs, document text, personalized rankings, or error responses.
    Per-process only; resets on restart and is not shared across multiple workers.
    """

    def __init__(self, ttl_seconds: int = 600, max_entries: int = 128) -> None:
        self.ttl_seconds = max(0, int(ttl_seconds))
        self.max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._store: OrderedDict[tuple[str, str, str], tuple[float, list[dict[str, Any]]]] = OrderedDict()

    def get(self, provider: str, normalized_query: str, content_filter: str) -> list[dict[str, Any]] | None:
        if self.ttl_seconds <= 0:
            return None
        key = (provider, normalized_query, content_filter)
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, items = entry
            if now >= expires_at:
                del self._store[key]
                return None
            self._store.move_to_end(key)
            return [dict(item) for item in items]

    def set(self, provider: str, normalized_query: str, content_filter: str, items: list[dict[str, Any]]) -> None:
        if self.ttl_seconds <= 0:
            return
        key = (provider, normalized_query, content_filter)
        expires_at = time.monotonic() + self.ttl_seconds
        copied = [dict(item) for item in items]
        with self._lock:
            self._store[key] = (expires_at, copied)
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


class UserRateLimiter:
    """Thread-safe in-memory per-user sliding-window rate limiter.

    Per-process only; resets on restart and is not shared across multiple workers.
    """

    def __init__(self, max_requests: int = 20, window_seconds: int = 60) -> None:
        self.max_requests = max(1, int(max_requests))
        self.window_seconds = max(1, int(window_seconds))
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}

    def allow(self, user_key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            timestamps = [t for t in self._hits.get(user_key, ()) if t > cutoff]
            if len(timestamps) >= self.max_requests:
                self._hits[user_key] = timestamps
                return False
            timestamps.append(now)
            self._hits[user_key] = timestamps
            if len(self._hits) > 512:
                stale = [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    del self._hits[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


# ---------- Text Scrubbing, Phrase Quality Filtering & Extraction ----------

def _strip_html_plain(raw: Any, max_len: int) -> str:
    if not isinstance(raw, str):
        return ""
    unescaped = html.unescape(raw)
    no_tags = _HTML_TAG_RE.sub(" ", unescaped)
    cleaned = _CONTROL_CHARS_RE.sub(" ", no_tags)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _scrub_pii_and_noise(text: str) -> str:
    s = _CONTROL_CHARS_RE.sub(" ", text)
    s = _EMAIL_RE.sub(" ", s)
    s = _URL_RE.sub(" ", s)
    s = _PHONE_OR_ID_RE.sub(" ", s)
    s = re.sub(r"(?:'s|\u2019s)\b", "", s)
    return s


def _canonical_token(tok: str) -> str:
    # For hyphenated compounds (e.g. attack-resistant), canonicalize each side.
    if "-" in tok:
        return "-".join(_canonical_token(part) for part in tok.split("-") if part)
    if tok in _PLURAL_CANON_SKIP or len(tok) <= 4:
        return tok
    if tok.endswith("ies") and len(tok) > 5:
        return tok[:-3] + "y"
    if tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        return tok[:-1]
    return tok


def _subtokens(tok: str) -> list[str]:
    return [p for p in tok.split("-") if p]


def _tokenize_concept_terms(text: str) -> list[str]:
    scrubbed = _scrub_pii_and_noise(text)
    out: list[str] = []
    for raw in _TOKEN_RE.findall(scrubbed):
        tok = raw.strip(".-").lower()
        if len(tok) < 2 or tok in _STOPWORDS or tok.isdigit():
            continue
        out.append(tok)
    return out


def _extract_runs(text: str) -> list[list[str]]:
    """Split scrubbed text into contiguous runs of non-stopword concept tokens."""
    scrubbed = _scrub_pii_and_noise(text)
    runs: list[list[str]] = []
    for segment in _SENTENCE_SPLIT_RE.split(scrubbed):
        cur: list[str] = []
        for raw in _TOKEN_RE.findall(segment):
            tok = raw.strip(".-").lower()
            if len(tok) < 2 or tok.isdigit() or tok in _STOPWORDS:
                if cur:
                    runs.append(cur)
                    cur = []
            else:
                cur.append(tok)
        if cur:
            runs.append(cur)
    return runs


def _phrase_has_distinctive_term(tokens: Sequence[str]) -> bool:
    for t in tokens:
        if t in _GENERIC_STANDALONE_TERMS or t in _WEAK_MODIFIERS or t in _INSTRUCTIONAL_TERMS:
            continue
        if len(t) >= 3:
            # For hyphenated compounds, at least one part must be distinctive or a domain noun.
            parts = _subtokens(t)
            if any(p not in _GENERIC_STANDALONE_TERMS and p not in _WEAK_MODIFIERS and len(p) >= 3 for p in parts):
                return True
    return False


def _reject_phrase_reason(tokens: Sequence[str]) -> str | None:
    """Return a concise general rejection reason if a candidate phrase is low-quality."""
    if not tokens:
        return "empty"
    if len(tokens) > 4:
        return "too_long"
    if len(set(tokens)) < len(tokens):
        return "duplicate_token"
    joined = " ".join(tokens)
    if joined in _GENERIC_HEADINGS:
        return "generic_heading"
    if any(t in _INSTRUCTIONAL_TERMS for t in tokens):
        return "instructional_language"
    if any(t in _NON_TOPICAL_FILENAME_TOKENS for t in tokens):
        return "non_topical_marker"
    if not _phrase_has_distinctive_term(tokens):
        return "no_distinctive_term"
    # Reject weak modifier + generic noun combos (e.g. "selected items", "detailed notes", "given values").
    if len(tokens) >= 2 and tokens[0] in _WEAK_MODIFIERS and all(
        t in _GENERIC_STANDALONE_TERMS or t in _WEAK_MODIFIERS for t in tokens
    ):
        return "weak_modifier_combo"
    return None


def _canonical_phrase_key(tokens: Sequence[str]) -> str:
    return " ".join(_canonical_token(t).replace("-", " ") for t in tokens)


def _extract_title_phrase(document_filename: str | None) -> list[list[str]]:
    """Derive clean title token run from a topical PDF filename, skipping personal/private names."""
    if not isinstance(document_filename, str) or not document_filename.strip():
        return []
    stem = re.sub(r"\.pdf$", "", document_filename.strip(), flags=re.IGNORECASE)
    stem = re.sub(r"[_]+", " ", stem)
    stem = _WHITESPACE_RE.sub(" ", stem).strip()
    if not stem or _EMAIL_RE.search(stem):
        return []
    raw_words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9+#-]{1,24}", stem)]
    if not raw_words or any(w in _NON_TOPICAL_FILENAME_TOKENS for w in raw_words):
        return []
    return [run for run in _extract_runs(stem) if run]


def normalize_manual_topic(raw: Any) -> str:
    """Validate and normalize optional manual topic input."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise RecommendServiceError("INVALID_INPUT", "Manual topic must be a text string.", 400)
    cleaned = _CONTROL_CHARS_RE.sub(" ", raw)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return ""
    if len(cleaned) > MAX_MANUAL_TOPIC_CHARS:
        raise RecommendServiceError(
            "INVALID_INPUT",
            f"Manual topic must not exceed {MAX_MANUAL_TOPIC_CHARS} characters.",
            400,
        )
    if _SCHEME_IN_TOPIC_RE.search(cleaned):
        raise RecommendServiceError(
            "INVALID_INPUT",
            "Manual topic must be plain study keywords, not a URL.",
            400,
        )
    scrubbed = _scrub_pii_and_noise(cleaned)
    normalized = _WHITESPACE_RE.sub(" ", scrubbed).strip()
    if not normalized:
        raise RecommendServiceError(
            "INVALID_INPUT",
            "Please enter a valid study topic using words or concepts.",
            400,
        )
    return normalized


def validate_recent_questions(raw: Any) -> list[str]:
    """Validate optional bounded list of recent in-memory study questions."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise RecommendServiceError("INVALID_INPUT", "recent_questions must be a list of strings.", 400)
    if len(raw) > MAX_RECENT_QUESTIONS:
        raise RecommendServiceError(
            "INVALID_INPUT",
            f"At most {MAX_RECENT_QUESTIONS} recent questions may be provided.",
            400,
        )
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise RecommendServiceError("INVALID_INPUT", "Each recent question must be a string.", 400)
        q = _WHITESPACE_RE.sub(" ", _CONTROL_CHARS_RE.sub(" ", item)).strip()
        if not q:
            continue
        if len(q) > MAX_RECENT_QUESTION_CHARS:
            raise RecommendServiceError(
                "INVALID_INPUT",
                f"Each recent question must not exceed {MAX_RECENT_QUESTION_CHARS} characters.",
                400,
            )
        cleaned.append(q)
    return cleaned


def extract_topics_with_diagnostics(
    pages: Sequence[Mapping[str, Any]],
    max_topics: int = MAX_EXTRACTED_TOPICS,
    *,
    document_filename: str | None = None,
) -> dict[str, Any]:
    """Deterministically extract ranked study phrases with full internal diagnostics.

    Source weights: title (10.0) > heading (6.0) > repeated body (2.5) > distinctive single.
    Never exposes private document text in returned topic strings.
    """
    title_counts: Counter[str] = Counter()
    heading_counts: Counter[str] = Counter()
    body_counts: Counter[str] = Counter()
    display_map: dict[str, str] = {}
    tokens_map: dict[str, tuple[str, ...]] = {}
    rejected: dict[str, str] = {}

    single_heading_counts: Counter[str] = Counter()
    single_body_counts: Counter[str] = Counter()

    def _add_phrase(gram: Sequence[str], *, source: str) -> None:
        reason = _reject_phrase_reason(gram)
        disp = " ".join(gram)
        if reason is not None:
            rejected[disp] = reason
            return
        ckey = _canonical_phrase_key(gram)
        # Prefer hyphenated/heading display form when available.
        if ckey not in display_map or (source in ("title", "heading") and "-" in disp and "-" not in display_map[ckey]):
            display_map[ckey] = disp
            tokens_map[ckey] = tuple(gram)
        if source == "title":
            title_counts[ckey] += 1
        elif source == "heading":
            heading_counts[ckey] += 1
        else:
            body_counts[ckey] += 1

    def _record_heading_or_title_run(run: list[str], *, source: str) -> None:
        if not run:
            return
        # Record the full clean heading/title phrase itself (up to 4 tokens)!
        if 2 <= len(run) <= 4:
            _add_phrase(run, source=source)
        # Also record bigrams/trigrams inside longer headings/titles.
        for n in (2, 3):
            if len(run) >= n:
                for i in range(len(run) - n + 1):
                    _add_phrase(run[i : i + n], source=source)
        for tok in run:
            single_heading_counts[_canonical_token(tok)] += 1

    # 1. Topical filename title (non-personal only)
    for run in _extract_title_phrase(document_filename):
        _record_heading_or_title_run(run, source="title")

    # 2. Extracted pages: detect document title, headings, and body runs
    for page_idx, page in enumerate(pages):
        text = page.get("extracted_text") or ""
        if not isinstance(text, str) or not text.strip():
            continue

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for line_idx, stripped in enumerate(lines):
            if _EMAIL_RE.search(stripped) or _URL_RE.search(stripped):
                continue
            low_words = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9+#-]{1,24}", stripped)}
            if low_words & _NON_TOPICAL_FILENAME_TOKENS:
                continue

            md_match = _HEADING_MD_RE.match(stripped)
            if md_match:
                for run in _extract_runs(md_match.group(1)):
                    _record_heading_or_title_run(run, source="heading")
            elif _HEADING_UPPER_RE.match(stripped):
                for run in _extract_runs(stripped):
                    _record_heading_or_title_run(run, source="heading")
            elif (
                page_idx == 0
                and line_idx == 0
                and len(stripped.split()) <= 8
                and not stripped.endswith(".")
            ):
                for run in _extract_runs(stripped):
                    _record_heading_or_title_run(run, source="title")
            elif _HEADING_TITLE_RE.match(stripped) and not stripped.endswith("."):
                for run in _extract_runs(stripped):
                    _record_heading_or_title_run(run, source="heading")

        for run in _extract_runs(text):
            for tok in run:
                single_body_counts[_canonical_token(tok)] += 1
            for n in (2, 3):
                if len(run) >= n:
                    for i in range(len(run) - n + 1):
                        _add_phrase(run[i : i + n], source="body")

    # Score candidate phrases deterministically: title > heading > repeated body.
    candidates: list[dict[str, Any]] = []
    all_keys = set(title_counts) | set(heading_counts) | set(body_counts)
    for ckey in all_keys:
        t_c = title_counts[ckey]
        h_c = heading_counts[ckey]
        b_c = body_counts[ckey]
        disp = display_map[ckey]
        if t_c == 0 and h_c == 0 and b_c < 2:
            rejected[disp] = "single_body_occurrence"
            continue
        words = ckey.split()
        distinctive_cnt = sum(
            1 for w in words
            if w not in _GENERIC_STANDALONE_TERMS and w not in _WEAK_MODIFIERS
        )
        score = (t_c * 10.0) + (h_c * 6.0) + (b_c * 2.5) + (distinctive_cnt * 1.0)
        # Keep authoritative multiword heading/title phrases ahead of arbitrary shorter fragments.
        if (t_c > 0 or h_c > 0) and len(words) in (2, 3):
            score += 1.5
        sources = []
        if t_c:
            sources.append("title")
        if h_c:
            sources.append("heading")
        if b_c:
            sources.append("body")
        candidates.append(
            {
                "key": ckey,
                "phrase": disp,
                "sources": sources,
                "title_count": t_c,
                "heading_count": h_c,
                "body_count": b_c,
                "score": round(score, 2),
                "word_count": len(words),
            }
        )

    candidates.sort(key=lambda c: (-c["score"], -c["word_count"], c["phrase"]))

    selected_entries: list[dict[str, Any]] = []
    selected_keys: list[str] = []
    for cand in candidates:
        ckey = cand["key"]
        # Suppress redundant fragment sub-phrases inside a higher-scoring parent phrase
        # UNLESS the sub-phrase is itself a real independent heading/title (e.g. keep BOTH
        # "attack-resistant recommender systems" AND "recommender systems").
        is_redundant = False
        for sk in selected_keys:
            if ckey != sk and ckey in sk:
                if cand["heading_count"] == 0 and cand["body_count"] < 3:
                    is_redundant = True
                    rejected[cand["phrase"]] = f"redundant_subphrase_of:{display_map[sk]}"
                    break
                # Suppress awkward middle/left-clipped fragments like "resistant recommender"
                if sk.startswith(ckey) or (not sk.endswith(ckey) and ckey in sk):
                    if cand["title_count"] == 0 and cand["heading_count"] == 0:
                        is_redundant = True
                        rejected[cand["phrase"]] = f"redundant_subphrase_of:{display_map[sk]}"
                        break
                    if ckey in sk and not sk.endswith(ckey):
                        # e.g., "attack-resistant recommender" inside "attack-resistant recommender systems"
                        is_redundant = True
                        rejected[cand["phrase"]] = f"redundant_variant_of:{display_map[sk]}"
                        break
            if sk != ckey and sk in ckey and cand["title_count"] == 0 and cand["heading_count"] == 0:
                is_redundant = True
                rejected[cand["phrase"]] = f"redundant_superphrase_of:{display_map[sk]}"
                break
        if is_redundant:
            continue
        selected_entries.append(cand)
        selected_keys.append(ckey)
        if len(selected_entries) >= max_topics:
            break

    # Dedupe near-identical heading variants (e.g. "attack resistant recommender" vs
    # "attack-resistant recommender systems" already handled above).
    selected = [e["phrase"] for e in selected_entries]
    covered_tokens = {w for k in selected_keys for w in k.split()}

    # Add distinctive non-generic single terms only if slots remain.
    if len(selected) < max_topics:
        single_scores: dict[str, float] = {}
        for tok in set(single_body_counts) | set(single_heading_counts):
            sub_parts = _subtokens(tok)
            if (
                tok in _GENERIC_STANDALONE_TERMS
                or tok in _WEAK_MODIFIERS
                or tok in _INSTRUCTIONAL_TERMS
                or tok in covered_tokens
                or (sub_parts and all(p in covered_tokens for p in sub_parts))
                or len(tok) < 3
            ):
                continue
            cnt = single_body_counts[tok]
            h_cnt = single_heading_counts[tok]
            if cnt < 2 and h_cnt == 0:
                continue
            single_scores[tok] = cnt + (h_cnt * 2.5)
        for tok, _ in sorted(single_scores.items(), key=lambda p: (-p[1], p[0])):
            selected.append(tok)
            if len(selected) >= max_topics:
                break

    return {
        "selected": selected[:max_topics],
        "selected_details": selected_entries,
        "candidates": candidates,
        "rejected": rejected,
    }


def extract_topics_from_pages(
    pages: Sequence[Mapping[str, Any]],
    max_topics: int = MAX_EXTRACTED_TOPICS,
    *,
    document_filename: str | None = None,
) -> list[str]:
    return extract_topics_with_diagnostics(
        pages,
        max_topics=max_topics,
        document_filename=document_filename,
    )["selected"]


def _extract_question_runs(text: str) -> list[list[str]]:
    """Split a user question into contiguous subject token runs, stripping task/instruction words."""
    scrubbed = _scrub_pii_and_noise(text)
    runs: list[list[str]] = []
    for segment in _SENTENCE_SPLIT_RE.split(scrubbed):
        cur: list[str] = []
        for raw in _TOKEN_RE.findall(segment):
            tok = raw.strip(".-").lower()
            if (
                len(tok) < 2
                or tok.isdigit()
                or tok in _STOPWORDS
                or tok in _INSTRUCTIONAL_TERMS
                or tok in _WEAK_MODIFIERS
                or _is_conversational_task_token(tok)
            ):
                if cur:
                    runs.append(cur)
                    cur = []
            else:
                cur.append(tok)
        if cur:
            runs.append(cur)
    return runs


def extract_topics_from_questions(questions: Sequence[str], max_topics: int = 4) -> list[str]:
    """Extract short conceptual phrases (and distinctive single terms) from recent questions.

    Conversational instructions and scope qualifiers (e.g. "summarise", "whole",
    "explain briefly", "entire chapter") are stripped so only genuine subject
    matter survives.
    """
    phrase_counts: Counter[str] = Counter()
    phrase_display: dict[str, str] = {}
    single_counts: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    pos = 0

    for q in questions:
        for run in _extract_question_runs(q):
            for n in (2, 3):
                if len(run) < n:
                    continue
                for i in range(len(run) - n + 1):
                    gram = run[i : i + n]
                    if _reject_phrase_reason(gram) is not None:
                        continue
                    ckey = _canonical_phrase_key(gram)
                    phrase_counts[ckey] += 1
                    phrase_display.setdefault(ckey, " ".join(gram))
                    if ckey not in first_seen:
                        first_seen[ckey] = pos
                        pos += 1
            for tok in run:
                if (
                    tok in _GENERIC_STANDALONE_TERMS
                    or tok in _WEAK_MODIFIERS
                    or tok in _INSTRUCTIONAL_TERMS
                    or _is_conversational_task_token(tok)
                    or len(tok) < 3
                ):
                    continue
                single_counts[tok] += 1
                if tok not in first_seen:
                    first_seen[tok] = pos
                    pos += 1

    results: list[str] = []
    covered: set[str] = set()
    for ckey, _ in sorted(phrase_counts.items(), key=lambda p: (-p[1], first_seen.get(p[0], 0), p[0])):
        candidate = phrase_display[ckey]
        if not _is_substantive_question_topic(candidate):
            continue
        results.append(candidate)
        covered.update(ckey.split())
        if len(results) >= max_topics:
            return results

    for tok, _ in sorted(single_counts.items(), key=lambda p: (-p[1], first_seen.get(p[0], 0), p[0])):
        if tok in covered or not _is_substantive_question_topic(tok):
            continue
        results.append(tok)
        if len(results) >= max_topics:
            break
    return results


# ---------- Provider-Specific Query Construction & Broader Fallbacks ----------

def _pick_parent_broad_topic(topics: Sequence[str]) -> str:
    """Select the broadest authoritative subject phrase (prefer concise 2-word topic contained in longer topics)."""
    if not topics:
        return ""
    multiword = [t for t in topics if len(t.split()) >= 2]
    if not multiword:
        return topics[0]
    canon_map = {t: _canonical_phrase_key(t.split()) for t in multiword}
    # Prefer a phrase that appears as a suffix/subset of another longer topic (e.g., "recommender systems" inside "attack-resistant recommender systems").
    best = None
    best_key = None
    for t in multiword:
        ck = canon_map[t]
        parent_hits = sum(1 for other in multiword if other != t and ck in canon_map[other])
        score_key = (-parent_hits, len(t.split()), topics.index(t))
        if best_key is None or score_key < best_key:
            best_key = score_key
            best = t
    return best or multiword[0]


def _clamp_query(text: str) -> str:
    words = text.split()
    if len(words) > MAX_OUTBOUND_QUERY_TERMS:
        words = words[:MAX_OUTBOUND_QUERY_TERMS]
    q = " ".join(words)
    while len(q) > MAX_OUTBOUND_QUERY_CHARS and len(words) > 1:
        words.pop()
        q = " ".join(words)
    return q[:MAX_OUTBOUND_QUERY_CHARS].rstrip()


def _with_edu_suffix(base: str, suffix: str) -> str:
    base_words = {w.lower() for w in base.split()}
    if base_words & {"tutorial", "guide", "course", "explained"}:
        return _clamp_query(base)
    candidate = f"{base} {suffix}".strip()
    if len(candidate) <= MAX_OUTBOUND_QUERY_CHARS and len(candidate.split()) <= MAX_OUTBOUND_QUERY_TERMS:
        return candidate
    return _clamp_query(base)


def build_provider_queries(
    manual_topic: str,
    question_topics: Sequence[str],
    document_topics: Sequence[str],
) -> dict[str, Any]:
    """Construct provider-specific primary queries and ONE broader fallback per provider.

    - YouTube favors broad, discoverable subject + educational intent (e.g.
      "recommender systems tutorial"); niche phrases are kept for ranking/why_this,
      never required as the only search term.
    - Web (Tavily) favors precise multiword technical phrases (e.g.
      "attack-resistant recommender systems filler items"), falling back to the
      broad parent topic if zero usable results return.
    """
    manual_clean = " ".join(_tokenize_concept_terms(manual_topic)) if manual_topic else ""
    clean_q_topics = [t for t in question_topics if _is_substantive_question_topic(t)]
    # Document title/headings/concepts always take priority over recent questions
    # when a document is selected; substantive question subjects may only supplement
    # a secondary slot without displacing the document's primary subject.
    all_context_topics = (
        list(dict.fromkeys([*document_topics, *clean_q_topics]))
        if document_topics
        else list(dict.fromkeys(clean_q_topics))
    )

    if manual_clean:
        yt_primary = _with_edu_suffix(manual_clean, "tutorial")
        yt_fallback = _with_edu_suffix(manual_clean, "explained")
        if yt_fallback.lower() == yt_primary.lower():
            yt_fallback = _clamp_query(manual_clean) if manual_clean.lower() != yt_primary.lower() else ""

        web_primary = _clamp_query(manual_clean)
        broad_parent = _pick_parent_broad_topic(document_topics) if document_topics else ""
        web_fallback = ""
        if broad_parent and broad_parent.lower() not in manual_clean.lower():
            web_fallback = _clamp_query(f"{manual_clean} {broad_parent}")
        elif len(manual_clean.split()) >= 3:
            web_fallback = _clamp_query(" ".join(manual_clean.split()[:2]))
        if web_fallback.lower() == web_primary.lower():
            web_fallback = ""
        return {
            "youtube_primary": yt_primary,
            "youtube_fallback": yt_fallback,
            "web_primary": web_primary,
            "web_fallback": web_fallback,
            "query_terms": [manual_clean],
            "broad_topic": manual_clean,
        }

    if not all_context_topics:
        return {
            "youtube_primary": "",
            "youtube_fallback": "",
            "web_primary": "",
            "web_fallback": "",
            "query_terms": [],
            "broad_topic": "",
        }

    broad_topic = _pick_parent_broad_topic(document_topics) if document_topics else all_context_topics[0]
    # YouTube primary: broad parent subject + educational intent (most discoverable on YouTube).
    yt_base = broad_topic if broad_topic else all_context_topics[0]
    yt_primary = _with_edu_suffix(yt_base, "tutorial")

    # YouTube fallback: if a longer specific phrase was used, simplify to its last 2 words;
    # otherwise swap educational intent to "explained".
    yt_words = yt_base.split()
    if len(yt_words) >= 3:
        yt_fallback = _with_edu_suffix(" ".join(yt_words[-2:]), "tutorial")
    else:
        yt_fallback = _with_edu_suffix(yt_base, "explained")
    if yt_fallback.lower() == yt_primary.lower():
        yt_fallback = _clamp_query(yt_base) if yt_base.lower() != yt_primary.lower() else ""

    # Web primary: precise technical phrase(s) without repeating distinctive words.
    web_chosen: list[str] = []
    seen_dist: set[str] = set()
    used_words = 0
    for topic in all_context_topics:
        words = topic.split()
        if not words:
            continue
        if len(words) == 1 and words[0] in _GENERIC_STANDALONE_TERMS:
            continue
        canon_parts = {p for w in words for p in _subtokens(_canonical_token(w))}
        if web_chosen and any(
            p in seen_dist and p not in _GENERIC_STANDALONE_TERMS and p not in _WEAK_MODIFIERS
            for p in canon_parts
        ):
            continue
        if used_words + len(words) > MAX_OUTBOUND_QUERY_TERMS:
            continue
        cand = " ".join([*web_chosen, topic])
        if len(cand) > MAX_OUTBOUND_QUERY_CHARS:
            continue
        web_chosen.append(topic)
        seen_dist.update(canon_parts)
        used_words += len(words)
        if len(web_chosen) >= 2:
            break

    web_primary = _clamp_query(" ".join(web_chosen)) if web_chosen else _clamp_query(broad_topic)
    web_fallback = _with_edu_suffix(broad_topic, "guide") if broad_topic else ""
    if web_fallback.lower() == web_primary.lower():
        web_fallback = _clamp_query(broad_topic) if broad_topic.lower() != web_primary.lower() else ""

    return {
        "youtube_primary": yt_primary,
        "youtube_fallback": yt_fallback,
        "web_primary": web_primary,
        "web_fallback": web_fallback,
        "query_terms": list(dict.fromkeys([broad_topic, *web_chosen])) if broad_topic else web_chosen,
        "broad_topic": broad_topic,
    }


def build_safe_outbound_query(
    manual_topic: str,
    question_topics: Sequence[str],
    document_topics: Sequence[str],
    *,
    educational_suffix: bool = True,
) -> tuple[str, list[str]]:
    """Backward-compatible helper returning the primary web phrase query + terms."""
    qinfo = build_provider_queries(manual_topic, question_topics, document_topics)
    return qinfo["web_primary"], qinfo["query_terms"]


# ---------- URL & Item Safety ----------

def _safe_http_url(raw: Any, *, https_only: bool = False) -> str | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        parts = urlsplit(s)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if https_only and scheme != "https":
        return None
    if scheme not in ("http", "https"):
        return None
    if not parts.netloc:
        return None
    return urlunsplit((scheme, parts.netloc, parts.path, parts.query, ""))


def _normalize_url_key(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    return f"{host}{path}" + (f"?{parts.query}" if parts.query else "")


def _classify_provider_http_error(provider: str, status_code: int, payload: Any) -> tuple[str, str]:
    err_reason = ""
    if isinstance(payload, dict):
        err_obj = payload.get("error")
        if isinstance(err_obj, dict):
            errors_list = err_obj.get("errors")
            if isinstance(errors_list, list) and errors_list and isinstance(errors_list[0], dict):
                err_reason = str(errors_list[0].get("reason") or "").lower()
            if not err_reason:
                err_reason = str(err_obj.get("status") or "").lower()
        elif isinstance(err_obj, str):
            err_reason = err_obj.lower()
        detail = payload.get("detail")
        if isinstance(detail, dict):
            err_reason = err_reason or str(detail.get("error") or "").lower()
        elif isinstance(detail, str):
            err_reason = err_reason or detail.lower()

    if status_code == 429 or "ratelimit" in err_reason or "rate limit" in err_reason:
        return "RATE_LIMITED", f"{provider} rate limit reached. Please try again shortly."
    if status_code in (432, 433) or any(
        k in err_reason for k in ("quota", "dailylimit", "usagelimits", "limit exceeded", "credit")
    ):
        return "QUOTA_EXCEEDED", f"{provider} quota exceeded. Please try again later."
    if status_code in (401, 403):
        return "PROVIDER_ERROR", f"{provider} rejected the request configuration."
    return "PROVIDER_ERROR", f"{provider} could not complete the search right now."


# ---------- Provider Fetchers (single call each; bounded 1-step fallback in orchestrator) ----------

def _fetch_youtube(
    query: str,
    api_key: str | None,
    *,
    max_results: int,
    timeout_seconds: float,
    cache: RecommendationCache,
    http_get: Callable[..., Any],
) -> ProviderOutcome:
    if not api_key or not api_key.strip():
        return ProviderOutcome(
            configured=False,
            status="not_configured",
            error_code="NOT_CONFIGURED",
            message="YouTube recommendations are not configured on the server.",
        )

    norm_q = query.lower().strip()
    cached = cache.get("youtube", norm_q, "video")
    if cached is not None:
        return ProviderOutcome(
            configured=True,
            status="ok" if cached else "no_results",
            items=cached,
            cached=True,
        )

    params = {
        "part": "snippet",
        "q": query,
        "type": "video",
        "maxResults": max_results,
        "relevanceLanguage": "en",
        "safeSearch": "strict",
        "key": api_key.strip(),
    }
    try:
        resp = http_get(_YOUTUBE_SEARCH_URL, params=params, timeout=(3.0, timeout_seconds))
    except requests.Timeout:
        logger.warning("Recommendation provider timeout: provider=youtube")
        return ProviderOutcome(
            configured=True,
            status="provider_timeout",
            error_code="PROVIDER_TIMEOUT",
            message="YouTube search timed out. Please try again.",
        )
    except requests.RequestException as exc:
        logger.warning("Recommendation provider network failure: provider=youtube error_class=%s", type(exc).__name__)
        return ProviderOutcome(
            configured=True,
            status="network_error",
            error_code="NETWORK_ERROR",
            message="Unable to reach YouTube right now.",
        )

    status_code = getattr(resp, "status_code", 0)
    try:
        payload = resp.json()
    except (ValueError, TypeError):
        payload = None

    if status_code != 200:
        logger.warning("Recommendation provider HTTP error: provider=youtube status=%s", status_code)
        code, msg = _classify_provider_http_error("YouTube", status_code, payload)
        return ProviderOutcome(
            configured=True,
            status=code.lower(),
            error_code=code,
            message=msg,
        )

    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        logger.warning("Recommendation provider malformed payload: provider=youtube")
        return ProviderOutcome(
            configured=True,
            status="provider_error",
            error_code="PROVIDER_ERROR",
            message="YouTube returned an unexpected response.",
        )

    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in payload["items"]:
        if not isinstance(raw, dict):
            continue
        vid = raw.get("id", {}).get("videoId") if isinstance(raw.get("id"), dict) else None
        if not isinstance(vid, str) or not _YOUTUBE_VIDEO_ID_RE.match(vid) or vid in seen_ids:
            continue
        sn = raw.get("snippet") if isinstance(raw.get("snippet"), dict) else {}
        title = _strip_html_plain(sn.get("title"), MAX_TITLE_CHARS)
        if not title:
            continue
        description = _strip_html_plain(sn.get("description"), MAX_DESCRIPTION_CHARS)
        channel = _strip_html_plain(sn.get("channelTitle"), 80)
        thumbs = sn.get("thumbnails") if isinstance(sn.get("thumbnails"), dict) else {}
        thumb_url = None
        for size_key in ("medium", "high", "default"):
            t_obj = thumbs.get(size_key)
            if isinstance(t_obj, dict):
                safe_t = _safe_http_url(t_obj.get("url"), https_only=True)
                if safe_t:
                    thumb_url = safe_t
                    break
        seen_ids.add(vid)
        items.append(
            {
                "id": vid,
                "provider": "youtube",
                "source": channel or "YouTube",
                "title": title,
                "description": description,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "thumbnail": thumb_url,
            }
        )
        if len(items) >= max_results:
            break

    cache.set("youtube", norm_q, "video", items)
    return ProviderOutcome(
        configured=True,
        status="ok" if items else "no_results",
        items=items,
        cached=False,
    )


def _fetch_tavily(
    query: str,
    api_key: str | None,
    *,
    max_results: int,
    timeout_seconds: float,
    cache: RecommendationCache,
    http_post: Callable[..., Any],
) -> ProviderOutcome:
    """Fetch educational web resources via Tavily Search API (Bearer auth, basic depth)."""
    if not api_key or not api_key.strip():
        return ProviderOutcome(
            configured=False,
            status="not_configured",
            error_code="NOT_CONFIGURED",
            message="Web search recommendations are not configured on the server.",
        )

    norm_q = query.lower().strip()
    cached = cache.get("web", norm_q, "web")
    if cached is not None:
        return ProviderOutcome(
            configured=True,
            status="ok" if cached else "no_results",
            items=cached,
            cached=True,
        )

    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
    }
    body = {
        "query": query,
        "search_depth": "basic",
        "max_results": max_results,
        "include_domains": list(CURATED_STUDY_DOMAINS),
    }
    try:
        resp = http_post(_TAVILY_SEARCH_URL, headers=headers, json=body, timeout=(3.0, timeout_seconds))
    except requests.Timeout:
        logger.warning("Recommendation provider timeout: provider=web")
        return ProviderOutcome(
            configured=True,
            status="provider_timeout",
            error_code="PROVIDER_TIMEOUT",
            message="Web search timed out. Please try again.",
        )
    except requests.RequestException as exc:
        logger.warning("Recommendation provider network failure: provider=web error_class=%s", type(exc).__name__)
        return ProviderOutcome(
            configured=True,
            status="network_error",
            error_code="NETWORK_ERROR",
            message="Unable to reach Web Search right now.",
        )

    status_code = getattr(resp, "status_code", 0)
    try:
        payload = resp.json()
    except (ValueError, TypeError):
        payload = None

    if status_code != 200:
        logger.warning("Recommendation provider HTTP error: provider=web status=%s", status_code)
        code, msg = _classify_provider_http_error("Web Search", status_code, payload)
        return ProviderOutcome(
            configured=True,
            status=code.lower(),
            error_code=code,
            message=msg,
        )

    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        logger.warning("Recommendation provider malformed payload: provider=web")
        return ProviderOutcome(
            configured=True,
            status="provider_error",
            error_code="PROVIDER_ERROR",
            message="Web Search returned an unexpected response.",
        )

    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for raw in payload["results"]:
        if not isinstance(raw, dict):
            continue
        safe_url = _safe_http_url(raw.get("url"))
        if not safe_url:
            continue
        norm_key = _normalize_url_key(safe_url)
        if norm_key in seen_urls:
            continue
        title = _strip_html_plain(raw.get("title"), MAX_TITLE_CHARS)
        if not title:
            continue
        description = _strip_html_plain(raw.get("content"), MAX_DESCRIPTION_CHARS)
        host = urlsplit(safe_url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        seen_urls.add(norm_key)
        items.append(
            {
                "id": norm_key,
                "provider": "web",
                "source": host or "Web",
                "title": title,
                "description": description,
                "url": safe_url,
                "thumbnail": None,
            }
        )
        if len(items) >= max_results:
            break

    cache.set("web", norm_q, "web", items)
    return ProviderOutcome(
        configured=True,
        status="ok" if items else "no_results",
        items=items,
        cached=False,
    )


# ---------- Phrase-Aware Ranking & Grounded "Why This" ----------

def _matches_phrase(phrase: str, text_blob: str) -> bool:
    words = [w for w in re.split(r"[\s\-_/]+", phrase.lower()) if w]
    if not words:
        return False
    if len(words) == 1:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(words[0])}(?![a-z0-9])", text_blob))
    parts = [rf"{re.escape(_canonical_token(w))}(?:s|es)?" for w in words]
    pattern = r"(?<![a-z0-9])" + r"[\s\-_/]+".join(parts) + r"(?![a-z0-9])"
    return bool(re.search(pattern, text_blob))


def _matches_distinctive_term(term: str, text_blob: str) -> bool:
    ct = _canonical_token(term)
    pattern = rf"(?<![a-z0-9]){re.escape(ct)}(?:s|es)?(?![a-z0-9])"
    return bool(re.search(pattern, text_blob))


def _rank_and_explain(
    items: list[dict[str, Any]],
    *,
    manual_phrases: Sequence[str],
    question_phrases: Sequence[str],
    document_phrases: Sequence[str],
    broad_topic: str = "",
) -> list[dict[str, Any]]:
    """Rank items preferring ordering over aggressive exclusion.

    Strictly excludes only malformed/unsafe/duplicate items (already dropped during
    fetch) and clearly irrelevant items with zero distinctive domain overlap (e.g.
    gaming videos matching only 'attack'/'target'/'items').
    Valid-but-imperfect educational matches survive with honest, lower-ranked reasons.
    """
    m_list = list(dict.fromkeys(manual_phrases))
    q_list = list(dict.fromkeys(question_phrases))
    d_list = list(dict.fromkeys(document_phrases))

    all_distinctive: list[str] = []
    seen_dist: set[str] = set()
    for p in (*m_list, *q_list, *d_list):
        for raw_w in re.split(r"[\s\-_/]+", p.lower()):
            cw = _canonical_token(raw_w)
            if (
                raw_w not in _GENERIC_STANDALONE_TERMS
                and raw_w not in _WEAK_MODIFIERS
                and raw_w not in _INSTRUCTIONAL_TERMS
                and cw not in _GENERIC_STANDALONE_TERMS
                and len(raw_w) >= 3
                and cw not in seen_dist
            ):
                seen_dist.add(cw)
                all_distinctive.append(raw_w)

    ranked: list[tuple[float, int, dict[str, Any]]] = []
    for idx, item in enumerate(items):
        safe_url = _safe_http_url(item.get("url"))
        title = item.get("title") or ""
        if not safe_url or not title:
            continue
        desc = item.get("description") or ""
        text_blob = f"{title} {desc}".lower()
        host = urlsplit(safe_url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]

        matched_m_phrases = [p for p in m_list if _matches_phrase(p, text_blob)]
        matched_q_phrases = [p for p in q_list if _matches_phrase(p, text_blob)]
        matched_d_phrases = [p for p in d_list if _matches_phrase(p, text_blob)]
        matched_dist_terms = [t for t in all_distinctive if _matches_distinctive_term(t, text_blob)]

        has_phrase_match = bool(matched_m_phrases or matched_q_phrases or matched_d_phrases)
        is_edu_signal = any(k in text_blob for k in _EDU_KEYWORDS) or any(
            host == h or host.endswith(f".{h}") for h in _EDU_HOSTS
        )

        # Exclude clearly irrelevant items (zero phrase match AND zero distinctive term overlap).
        # Valid-but-imperfect educational items matching >= 1 distinctive domain term survive!
        if (m_list or q_list or d_list) and not has_phrase_match and len(matched_dist_terms) == 0:
            continue

        # If a hit only matched 1 distinctive term (no phrase match) without educational intent,
        # keep it only when no stronger context-free gaming noise pattern dominates.
        if (m_list or q_list or d_list) and not has_phrase_match and len(matched_dist_terms) == 1 and not is_edu_signal:
            # Allow single-word manual queries directly; otherwise drop weak non-educational single-term hits.
            single_manual_only = bool(m_list) and all(len(p.split()) == 1 for p in m_list) and not q_list and not d_list
            if not single_manual_only:
                continue

        score = 0.0
        score += len(matched_m_phrases) * 5.0
        score += len(matched_q_phrases) * 3.5
        score += len(matched_d_phrases) * 3.0
        score += len(matched_dist_terms) * 1.2
        if is_edu_signal:
            score += 0.4

        reasons: list[str] = []
        if matched_m_phrases:
            reasons.append(f"matches your topic ({', '.join(matched_m_phrases[:2])})")
        if matched_q_phrases:
            reasons.append(f"related to recent questions ({', '.join(matched_q_phrases[:2])})")
        if matched_d_phrases:
            reasons.append(f"related to document topics ({', '.join(matched_d_phrases[:2])})")
        if not reasons and matched_dist_terms:
            if broad_topic and len(matched_dist_terms) == 1:
                reasons.append(f"broad educational match related to {broad_topic} ({matched_dist_terms[0]})")
            else:
                reasons.append(f"covers related concepts ({', '.join(matched_dist_terms[:3])})")

        why_this = "; ".join(reasons).capitalize() if reasons else "Related study resource"
        matched_topics = list(
            dict.fromkeys([*matched_m_phrases, *matched_q_phrases, *matched_d_phrases, *matched_dist_terms])
        )[:5]

        enriched = {
            "provider": item["provider"],
            "source": item.get("source") or ("YouTube" if item["provider"] == "youtube" else "Web"),
            "title": title,
            "description": desc,
            "url": safe_url,
            "thumbnail": item.get("thumbnail"),
            "why_this": why_this,
            "matched_topics": matched_topics,
            "relevance_score": round(score, 2),
        }
        ranked.append((score, idx, enriched))

    ranked.sort(key=lambda t: (-t[0], t[1]))
    return [entry[2] for entry in ranked]


def _merge_dedupe_items(primary: list[dict[str, Any]], fallback: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = {it.get("id") or _normalize_url_key(it["url"]) for it in primary}
    merged = list(primary)
    for it in fallback:
        key = it.get("id") or _normalize_url_key(it["url"])
        if key not in seen:
            seen.add(key)
            merged.append(it)
    return merged


def _run_provider_with_fallback(
    fetch_fn: Callable[[str], ProviderOutcome],
    rank_fn: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
    primary_query: str,
    fallback_query: str,
) -> tuple[ProviderOutcome, list[dict[str, Any]]]:
    """Run primary query and AT MOST ONE broader fallback when zero usable results are found."""
    outcome = fetch_fn(primary_query)
    if outcome.status in _PERMANENT_OR_RETRY_BLOCKED_STATUSES:
        return outcome, []

    ranked = rank_fn(outcome.items) if outcome.items else []
    if ranked:
        return outcome, ranked

    # Bounded single fallback: only if fallback query exists and differs from primary.
    if not fallback_query or fallback_query.strip().lower() == primary_query.strip().lower():
        final_status = "no_results" if outcome.status == "ok" else outcome.status
        outcome.status = final_status
        return outcome, []

    fb_outcome = fetch_fn(fallback_query)
    if fb_outcome.status in _PERMANENT_OR_RETRY_BLOCKED_STATUSES:
        # Preserve error status cleanly; never cache or mask permanent/quota/rate failure.
        fb_outcome.fallback_used = True
        return fb_outcome, []

    merged = _merge_dedupe_items(outcome.items, fb_outcome.items)
    fb_ranked = rank_fn(merged) if merged else []
    fb_outcome.fallback_used = True
    fb_outcome.status = "ok" if fb_ranked else "no_results"
    fb_outcome.cached = bool(outcome.cached and fb_outcome.cached) or (not outcome.items and fb_outcome.cached)
    return fb_outcome, fb_ranked


# ---------- Public Orchestrator ----------

def generate_recommendations(
    *,
    owner_google_sub: str,
    manual_topic: str,
    recent_questions: Sequence[str],
    document: Mapping[str, Any] | None,
    document_pages: Sequence[Mapping[str, Any]] | None,
    content_filter: str,
    youtube_api_key: str | None,
    tavily_api_key: str | None,
    max_results_per_provider: int = 5,
    timeout_seconds: float = 8.0,
    cache: RecommendationCache | None = None,
    rate_limiter: UserRateLimiter | None = None,
    http_get: Callable[..., Any] | None = None,
    http_post: Callable[..., Any] | None = None,
) -> tuple[dict[str, Any], int]:
    """Build privacy-safe provider-specific queries, fetch with 1-step fallback, rank, and return."""
    if content_filter not in VALID_FILTERS:
        raise RecommendServiceError(
            "INVALID_INPUT",
            "filter must be one of: all, video, web.",
            400,
        )

    doc_filename = document.get("original_filename") if document else None
    doc_topics = (
        extract_topics_from_pages(document_pages, document_filename=doc_filename)
        if document_pages
        else []
    )
    q_topics = extract_topics_from_questions(recent_questions) if recent_questions else []
    manual_clean = " ".join(_tokenize_concept_terms(manual_topic)) if manual_topic else ""
    manual_phrases = [manual_clean] if manual_clean else []

    qinfo = build_provider_queries(
        manual_topic=manual_topic,
        question_topics=q_topics,
        document_topics=doc_topics,
    )
    if not qinfo["youtube_primary"] and not qinfo["web_primary"]:
        raise RecommendServiceError(
            "INVALID_INPUT",
            "Provide a manual topic, select a document with extracted text, or include recent study questions.",
            400,
        )

    if rate_limiter is not None and not rate_limiter.allow(owner_google_sub):
        raise RecommendServiceError(
            "RATE_LIMITED",
            "Too many recommendation requests. Please wait a moment and try again.",
            429,
        )

    active_cache = cache if cache is not None else RecommendationCache()
    getter = http_get if http_get is not None else requests.get
    poster = http_post if http_post is not None else requests.post

    rank_fn = lambda items: _rank_and_explain(
        items,
        manual_phrases=manual_phrases,
        question_phrases=q_topics,
        document_phrases=doc_topics,
        broad_topic=qinfo["broad_topic"],
    )

    want_yt = content_filter in ("all", "video")
    want_web = content_filter in ("all", "web")

    if want_yt:
        yt_outcome, yt_ranked = _run_provider_with_fallback(
            lambda q: _fetch_youtube(
                q,
                youtube_api_key,
                max_results=max_results_per_provider,
                timeout_seconds=timeout_seconds,
                cache=active_cache,
                http_get=getter,
            ),
            rank_fn,
            qinfo["youtube_primary"],
            qinfo["youtube_fallback"],
        )
    else:
        yt_outcome, yt_ranked = ProviderOutcome(configured=True, status="skipped"), []

    if want_web:
        web_outcome, web_ranked = _run_provider_with_fallback(
            lambda q: _fetch_tavily(
                q,
                tavily_api_key,
                max_results=max_results_per_provider,
                timeout_seconds=timeout_seconds,
                cache=active_cache,
                http_post=poster,
            ),
            rank_fn,
            qinfo["web_primary"],
            qinfo["web_fallback"],
        )
    else:
        web_outcome, web_ranked = ProviderOutcome(configured=True, status="skipped"), []

    active_outcomes = [o for o in (yt_outcome, web_outcome) if o.status != "skipped"]
    configured_outcomes = [o for o in active_outcomes if o.configured]
    total_items = len(yt_ranked) + len(web_ranked)
    error_outcomes = [
        o for o in configured_outcomes if o.status not in ("ok", "no_results")
    ]

    if not configured_outcomes:
        overall_status = "not_configured"
        http_status = 200
    elif total_items > 0 and (error_outcomes or len(configured_outcomes) < len(active_outcomes)):
        overall_status = "partial"
        http_status = 200
    elif total_items > 0:
        overall_status = "ok"
        http_status = 200
    elif error_outcomes and len(error_outcomes) == len(configured_outcomes):
        overall_status = "error"
        first_code = error_outcomes[0].error_code or "PROVIDER_ERROR"
        http_status = {
            "PROVIDER_TIMEOUT": 504,
            "RATE_LIMITED": 429,
            "QUOTA_EXCEEDED": 429,
            "NETWORK_ERROR": 502,
        }.get(first_code, 502)
    else:
        overall_status = "no_results"
        http_status = 200

    def _serialize_provider(outcome: ProviderOutcome, final_count: int) -> dict[str, Any]:
        return {
            "configured": outcome.configured,
            "status": outcome.status,
            "error_code": outcome.error_code,
            "message": outcome.message,
            "cached": outcome.cached,
            "fallback_used": outcome.fallback_used,
            "count": final_count,
        }

    payload = {
        "overall_status": overall_status,
        "youtube": yt_ranked,
        "web": web_ranked,
        "providers": {
            "youtube": _serialize_provider(yt_outcome, len(yt_ranked)),
            "web": _serialize_provider(web_outcome, len(web_ranked)),
        },
        "context_used": {
            "document_id": document["id"] if document else None,
            "document_filename": document["original_filename"] if document else None,
            "document_topics": doc_topics,
            "question_topics": q_topics,
            "manual_topic": manual_topic or None,
            "query_terms": qinfo["query_terms"],
        },
    }

    if overall_status == "error":
        first_err = error_outcomes[0]
        return {
            "success": False,
            "error": {
                "code": first_err.error_code or "PROVIDER_ERROR",
                "message": first_err.message or "Recommendation providers are currently unavailable.",
            },
            "data": payload,
        }, http_status

    return {"success": True, "data": payload}, http_status
