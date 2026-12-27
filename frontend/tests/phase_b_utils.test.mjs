import test from "node:test";
import assert from "node:assert/strict";

import {
  buildCitationLookup,
  normalizeCitations,
  splitTextWithCitations,
  truncateExcerpt,
} from "../src/utils/citations.js";
import {
  extractSubjectTokensFromQuestion,
  getEligibleRecentQuestions,
} from "../src/utils/recommendations.js";

test("normalizeCitations keeps valid server entries and rejects malformed ones", () => {
  const result = normalizeCitations([
    { citation_id: "C1", filename: "notes.pdf", page_number: 3, excerpt: "Hello world", score: 0.8 },
    { citation_id: "", filename: "notes.pdf", page_number: 1 },
    { citation_id: "C2", filename: "notes.pdf", page_number: 0 },
    { citation_id: "C3", filename: "notes.pdf", page_number: 1.5 },
    { citation_id: "C4", filename: "", page_number: 2 },
    null,
  ]);

  assert.equal(result.length, 1);
  assert.equal(result[0].citation_id, "C1");
  assert.equal(result[0].page_number, 3);
  assert.equal(result[0].excerpt, "Hello world");
});

test("splitTextWithCitations preserves valid markers and ignores unknown brackets", () => {
  const valid = new Set(["C1", "C2"]);
  const parts = splitTextWithCitations(
    "Hybrid search combines dense and lexical signals [C1]. Gate check [C1, C2]; note [0] and [C99].",
    valid
  );

  assert.deepEqual(
    parts.filter((p) => p.type === "citation").map((p) => p.id),
    ["C1", "C1", "C2"]
  );
  const textJoined = parts
    .filter((p) => p.type === "text")
    .map((p) => p.value)
    .join("");
  assert.ok(textJoined.includes("[0]"));
  assert.ok(textJoined.includes("[C99]"));
});

test("buildCitationLookup maps case-insensitively and truncateExcerpt clamps cleanly", () => {
  const lookup = buildCitationLookup([
    { citation_id: "C1", filename: "a.pdf", page_number: 2, excerpt: "One   two\nthree" },
  ]);
  assert.equal(lookup.get("C1").page_number, 2);
  assert.equal(truncateExcerpt("One   two\nthree", 50), "One two three");
  assert.ok(truncateExcerpt("a ".repeat(60), 20).endsWith("…"));
});

test("extractSubjectTokensFromQuestion strips generic instructions and keeps technical subjects", () => {
  assert.deepEqual(extractSubjectTokensFromQuestion("Can you summarise the whole document?"), []);
  assert.deepEqual(extractSubjectTokensFromQuestion("Please briefly explain everything"), []);
  assert.deepEqual(extractSubjectTokensFromQuestion("What are the key takeaways and recap?"), []);

  const subjects = extractSubjectTokensFromQuestion(
    "Compare shilling attacks and filler items in collaborative filtering"
  );
  assert.ok(subjects.includes("shilling"));
  assert.ok(subjects.includes("attacks"));
  assert.ok(subjects.includes("filler"));
  assert.ok(subjects.includes("items"));
  assert.ok(subjects.includes("collaborative"));
  assert.ok(subjects.includes("filtering"));
  assert.ok(!subjects.includes("compare"));
});

test("getEligibleRecentQuestions scopes to active document and rejects instruction-only prompts", () => {
  const entries = [
    { text: "summarise the whole document", documentId: "doc-1", filename: "recsys.pdf" },
    { text: "explain collaborative filtering", documentId: "doc-1", filename: "recsys.pdf" },
    { text: "explain gradient descent", documentId: "doc-2", filename: "ml.pdf" },
  ];

  const scoped = getEligibleRecentQuestions(entries, "doc-1");
  assert.equal(scoped[0].eligible, false);
  assert.equal(scoped[0].hasSubject, false);

  assert.equal(scoped[1].eligible, true);
  assert.equal(scoped[1].matchesDoc, true);
  assert.ok(scoped[1].subjectPreview.includes("collaborative"));

  assert.equal(scoped[2].eligible, false);
  assert.equal(scoped[2].matchesDoc, false);
});
