# AI Study Assistant — Standing Rules

## Source of truth
- Inspect the actual local workspace before making decisions. The local files and runtime configuration are authoritative for the implementation.
- Treat public GitHub as a comparison target, not proof of the current local state.
- Never claim a framework, library, feature, test, or deployment capability exists unless verified in source files or by running it.
- Mark unverified facts as assumptions. Distinguish current implementation, proposed design, and completed work.
- Resolve Flask vs FastAPI based on the actual project. Keep one backend framework for the MVP unless a migration is justified by concrete technical evidence. Do not migrate just to make the resume look consistent.

## Approval gates
- Work on exactly one phase at a time.
- Do not proceed to the next phase until I explicitly approve it.
- At the end of every phase, stop and report:
  1. Files created, modified, and deleted.
  2. Commands and tests run, with actual results.
  3. Screenshots or recordings for UI work, where relevant.
  4. Known defects, unresolved risks, assumptions, and skipped tests.
  5. The exact next phase and what it will change.
- Do not commit, push, merge, deploy, install dependencies, or begin another phase unless I explicitly approve that action.
- Do not overwrite or discard my existing changes. Inspect `git status` before editing. Preserve unrelated uncommitted work.
- Ask before destructive data migrations or deletion of existing user data.

## Engineering standards
- Prefer small, reviewable changes over rewrites.
- Reuse existing working code when reasonable.
- Keep secrets out of source control. Never print secret values in logs or reports.
- Add or update tests with every meaningful behavior change.
- Run relevant tests after changes. Never claim a test passed unless it was actually executed.
- Avoid unrelated refactoring, dependency upgrades, and feature additions.
- Keep API contracts, README, environment examples, and resume claims aligned with the actual shipped implementation.
- Do not silently suppress errors or downgrade security to make tests pass.

## MVP boundary
The MVP includes secure authentication, safe PDF upload, page-aware extraction, chunking, embeddings, FAISS retrieval, grounded chat, server-validated citations, document list/delete, a minimal working frontend, and automated/retrieval evaluation.

Do not implement quizzes, flashcards, cross-document chat, citation highlighting, or an Explore/recommendations redesign in this MVP. Record them as v2.1 backlog items.

## Design skill usage
- Taste: visual-direction exploration only.
- Impeccable: product structure, information architecture, design system, critique, accessibility, and visual audit.
- Emil: final interaction and motion polish only.
- Do not force all three skills onto every component.
- Keep Library and AI Workspace utilitarian and scannable. Use editorial composition mainly in overview, section headings, and empty states.

## Definition of done
A phase is complete only when its stated acceptance criteria are evidenced. If blocked, report the blocker and stop rather than faking completion.