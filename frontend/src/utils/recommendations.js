/**
 * Pure client-side helpers for deliberate, contamination-free recent-question
 * scoping in Recommendations. Mirrors the backend's general task-vs-subject
 * separation without hardcoding narrow word lists.
 */

const STOPWORDS = new Set([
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
  "with", "would", "you", "your",
]);

const CONVERSATIONAL_TASK_TERMS = new Set([
  "whole", "entire", "everything", "anything", "something", "nothing", "every",
  "both", "neither", "either", "rest", "summarise", "summarize", "summarising",
  "summarizing", "summarised", "summarized", "summary", "summaries", "recap",
  "tldr", "gist", "takeaway", "takeaways", "highlight", "highlights", "outline",
  "paraphrase", "rewrite", "rephrase", "translate", "clarify", "elaborate",
  "simplify", "condense", "shorten", "expand", "explain", "explaining",
  "explained", "explanation", "describe", "describing", "described",
  "description", "compare", "comparing", "contrast", "contrasting",
  "difference", "differences", "discuss", "discussing", "mention", "mentioned",
  "cover", "covers", "covered", "covering", "include", "meaning", "means",
  "mean", "define", "defined", "definition", "understand", "learn", "teach",
  "help", "walk", "break", "down", "step", "steps", "bullet", "bullets",
  "point", "points", "briefly", "simply", "clearly", "concisely", "completely",
  "fully", "totally", "easily", "quickly", "basically", "essentially",
  "specifically", "exactly", "about", "regarding", "document", "doc", "pdf",
  "file", "text", "article", "report", "paper", "chapter", "section", "page",
  "pages", "slide", "slides", "deck", "book", "paragraph", "notes", "note",
  "overview", "details", "detail", "info", "information", "thing", "things",
  "stuff", "idea", "ideas", "concept", "concepts", "topic", "topics", "key",
  "main", "major", "minor", "core", "important", "brief", "short", "quick",
  "simple", "detailed", "overall", "general", "question", "answer", "read",
  "write", "review", "check", "find", "kindly", "thanks", "thank", "want",
  "need", "okay", "sure",
]);

const TASK_PREFIXES = [
  "summariz", "summaris", "paraphras", "elaborat", "simplif", "clarif",
  "explai", "describ", "translat", "rewrit", "rephras", "outlin",
  "condens", "compar", "contrast", "analyz", "analys", "understand",
  "recap", "highligh", "takeaway",
];

function isTaskOrStopToken(tok) {
  if (tok.length < 3) return true;
  if (STOPWORDS.has(tok) || CONVERSATIONAL_TASK_TERMS.has(tok)) return true;
  if (!tok.includes("-") && tok.length >= 5) {
    return TASK_PREFIXES.some((prefix) => tok.startsWith(prefix));
  }
  return false;
}

/**
 * Extract substantive subject tokens from a recent study question.
 * Returns [] for pure instructions like "summarise the whole document".
 */
export function extractSubjectTokensFromQuestion(questionText) {
  if (typeof questionText !== "string") return [];
  const matches = questionText.toLowerCase().match(/[a-z][a-z0-9+#-]{1,30}/g) || [];
  const seen = new Set();
  const subjects = [];
  for (const raw of matches) {
    const tok = raw.replace(/^[.-]+|[.-]+$/g, "");
    if (!tok || /^\d+$/.test(tok) || isTaskOrStopToken(tok)) continue;
    if (!seen.has(tok)) {
      seen.add(tok);
      subjects.push(tok);
    }
  }
  return subjects;
}

/**
 * Normalize recent-question entries stored in memory (supports plain strings
 * or scoped objects `{ text, documentId, filename }`).
 */
export function normalizeRecentQuestions(entries) {
  if (!Array.isArray(entries)) return [];
  return entries
    .map((entry) => {
      if (typeof entry === "string") {
        return { text: entry.trim(), documentId: null, filename: "" };
      }
      if (entry && typeof entry === "object" && typeof entry.text === "string") {
        return {
          text: entry.text.trim(),
          documentId: entry.documentId || null,
          filename: typeof entry.filename === "string" ? entry.filename : "",
        };
      }
      return null;
    })
    .filter((entry) => entry && entry.text.length > 0);
}

/**
 * Scope recent questions deliberately for the active recommendation context:
 * - When a document is selected, only questions asked about THAT document
 *   with substantive non-instructional subject terms are eligible.
 * - Pure instructional prompts (e.g. "summarise the whole doc") are excluded.
 */
export function getEligibleRecentQuestions(entries, selectedDocId = "") {
  const normalized = normalizeRecentQuestions(entries);
  return normalized
    .map((entry, idx) => {
      const subjectTokens = extractSubjectTokensFromQuestion(entry.text);
      const matchesDoc = !selectedDocId || !entry.documentId || entry.documentId === selectedDocId;
      const hasSubject = subjectTokens.length > 0;
      return {
        id: `${idx}:${entry.text.toLowerCase()}`,
        ...entry,
        subjectTokens,
        subjectPreview: subjectTokens.slice(0, 4).join(", "),
        matchesDoc,
        hasSubject,
        eligible: matchesDoc && hasSubject,
      };
    });
}
