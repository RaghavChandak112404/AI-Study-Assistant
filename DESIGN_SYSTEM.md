# AI Study Assistant — Design System & Phase A Brief

> **Status:** Design Phase A brief (historical record). **Design Phase B finalized and shipped** Dark Archive (`:root`) as the default theme, Light Paper (`html.light`) as a first-class toggleable theme, and self-hosted Fontsource Variable fonts (`Fraunces`, `Inter`, `JetBrains Mono`) in `frontend/src/index.css` and `frontend/src/main.jsx`. See commit `9e4a818` and root `README.md` for the current implementation.

---

## 1. Design Philosophy (Translated into Project Decisions)

Three design-engineering disciplines shape this system. They are applied strictly according to `ANTIGRAVITY_STANDING_RULES.md`: **Taste** guides visual direction, **Impeccable** guides structure/tokens/critique/accessibility, and **Emil Kowalski's design engineering** guides purposeful interaction and motion.

### 1.1 Emil Kowalski — Purposeful, Interruptible Motion
- **Communication over decoration:** Every transition explains a state change:
  - Hover/focus → signals interactivity and keyboard position.
  - Press (`:active`) → subtle acknowledgement (`scale(0.985)` / background step-down).
  - Drawer open/close → spatial continuity between menu trigger and sidebar sheet.
  - Active nav indicator → signals current location in the workspace.
- **Compositor-friendly & snappy:** Durations are tight (`120ms` fast micro-interactions, `180ms` standard state shifts, `260ms` structural drawer movement) using asymmetric deceleration curves (`cubic-bezier(0.22, 1, 0.36, 1)`) — responsive, never theatrical.
- **Interruptible by construction:** Shell transitions use CSS transitions on `transform`, `opacity`, `color`, `background-color`, and `border-color` rather than blocking JS timelines or mount animations. Rapidly toggling the mobile drawer or switching routes immediately reverses direction mid-flight with zero stuck state.
- **Reduced motion:** A global `@media (prefers-reduced-motion: reduce)` rule disables spatial transforms and collapses durations to `0.01ms` while keeping color/focus/state changes intact. No critical information is conveyed by motion alone.

### 1.2 Impeccable — Visual Discipline & Structure
- **Deliberate typographic roles:** Serif display accents for product identity and editorial headings; crisp neutral sans-serif for controls, navigation, and reading prose; monospace for citation markers (`[C1]`), page references (`p. 12`), counters, file sizes, and technical metadata.
- **Consistent spacing rhythm:** All shell geometry follows a `4px` base grid (`--space-1` through `--space-16`) so controls, nav items, gutters, and headers align on predictable edges.
- **Contrast-verified hierarchy:** Every semantic text and accent pairing exceeds WCAG 2.1 AA (`>= 4.5:1`) across all three surface tiers in both Light (default) and Dark (toggle) themes (verified mathematically in Section 5.1).
- **Single token source:** `frontend/src/index.css` holds the locked CSS custom properties. Component primitives consume tokens rather than ad-hoc hex values.

### 1.3 Taste — Restraint & Distinctive Identity
- **Identity:** **STUDY / PAPER + PRECISION TOOL** — a calm digital reading desk paired with a sharp research instrument.
- **Palette restraint:** Warm paper surfaces, warm charcoal ink, hairline neutral rules, and **one** sharp accent color (**Oxblood / Burnt Terracotta** `#A63D24` on paper; `#DF7053` on archival dark). Zero blue/purple AI gradients, zero glassmorphism blur, zero floating glowing orbs.
- **Utilitarian where work happens:** Per standing rules, editorial composition is reserved for overview moments, section headings, and empty states. Library and AI Workspace remain dense, scannable, and utilitarian.

### 1.4 Reference Products (Principles Only — Never Templates)
| Product | Principle Adopted | What We Explicitly Avoid |
|---|---|---|
| **Linear** | Precision hairline rules, consistent control heights, calm information density | Dark-mode-by-default chrome, purple/indigo accents |
| **Raycast** | Keyboard-first clarity (`Ctrl+Enter`, `Escape`, crisp focus rings) | Command-palette visual mimicry |
| **NotebookLM** | Document-centric workflow anchored around active source ownership | Heavy decorative card grids |
| **Perplexity** | Visible inline citation markers paired closely with readable answers | Cluttered marketing chrome |
| **Readwise** | Warm paper reading ergonomics, serif editorial warmth, restrained metadata | Reader-app navigation templates |

---

## 2. Discovery Findings & Current Product Reality

Verified directly from the repository (`master` at commit `687c5ea`, clean tree prior to Phase A):

- **Stack:** React `18.2`, Vite `5`, React Router `7.9.5`, Axios `1.13.1`, `lucide-react` `0.552.0` (installed, previously unused), `framer-motion` `12.23.24` (installed, previously unused).
- **Styling reality:** `tailwindcss` `3.4.18`, `postcss`, and `autoprefixer` are installed and configured in `tailwind.config.js`, but **zero Tailwind utility classes** are used anywhere in `src/` and `index.css` omits `@tailwind` directives. `src/index.css` is pure CSS custom properties + classes. Therefore, CSS custom properties in `frontend/src/index.css` are the canonical single token layer (no competing system introduced, no dependencies added).
- **Dead starter assets found:** `src/App.css` (unimported Vite boilerplate), `src/assets/react.svg`, `public/vite.svg`, and `devDependencies` entries `css` and `post` (leftover typos). Retained untouched in Phase A; flagged for future review.
- **External font leak found:** `frontend/index.html` loaded Google Fonts `Inter` externally — conflicting with our local-first privacy posture and anti-generic rule ("avoid generic Inter default"). Removed in Phase A in favor of reliable zero-network system stacks (see Section 5.2).
- **Generic visual debt found:** Prior CSS defaulted to a dark navy gradient (`#071028 → #0b1220`), 3 blurred radial orbs (`Background.jsx`), `backdrop-filter: blur(8px)` heavy drop-shadow `.glass` cards, emoji sidebar icons (`📄 💬 📚 🎓 📘 🌗`), and a bright `#ff7a7a → #ff5a5a` gradient logout button.
- **Backend contracts preserved (read-only inspected):**
  - Auth: `POST /auth/google` (GIS ID token → app JWT), `GET /me`.
  - Documents: `POST /documents`, `GET /documents`, `GET /documents/<id>`, `DELETE /documents/<id>`.
  - Grounded Chat: `POST /documents/<id>/chat` (single-document, citations + abstention).
  - Recommendations: `POST /recommend` (YouTube + Tavily, privacy-safe short phrases, `recent_questions` optional).

### Primary User Journey
1. Sign in with Google (`LoginPage`) → verified app JWT session.
2. Arrive at **Dashboard** → inspect honest document counts/recent docs, or upload a PDF (≤ 10 MB, ≤ 100 pages).
3. Manage PDFs in **My Library** → inspect extraction/index readiness, refresh, delete safely, jump to chat.
4. Open **Ask AI** (AI Workspace) → select an indexed document, ask questions, read grounded answers with inline citations and excerpts (or honest abstentions).
5. Explore **Recommendations** → discover YouTube/web study resources derived from document/manual/recent-question context with `"why this"` reasons.
6. View **Account** → inspect Google profile identity and sign out.

---

## 3. Information Architecture & Future Citation-First Direction

### 3.1 Existing & Intended Route Structure
| Section | Route | Role in App Shell | Phase A Status |
|---|---|---|---|
| Sign In | `/login` | Unauthenticated entry (outside shell) | Untouched page; inherits warm paper tokens |
| Dashboard | `/` | Overview metrics, recent docs, PDF upload | Untouched page; shell frame & tokens applied |
| AI Workspace | `/chat` | Single-document grounded Q&A (`?doc=<id>`) | Untouched page; shell frame & tokens applied |
| My Library | `/library` | Document inventory, upload, status, delete | Untouched page; shell frame & tokens applied |
| Recommendations | `/recommend` | YouTube + Tavily study resource discovery | Untouched page; shell frame & tokens applied |
| Account | `/account` | Profile identity and sign-out | Untouched page; shell frame & tokens applied |
| Fallback | `*` | Useful navigation recovery inside shell | Minimal token styling preserved |

### 3.2 Citation-First AI Workspace Direction (For Design Phase B — NOT Implemented in Phase A)
The shell uses a flexible main region (`--content-max-width` overrideable per page) so Phase B can transform `/chat` into a true three-zone evidence workspace instead of a stacked single-column chatbot:
1. **Document Rail** — Compact active-document context strip or left sub-rail showing filename, page count, chunk count, and index readiness, with clear single-document switcher (disabled unindexed docs with reason).
2. **Answer Area** — Comfortable reading column (`max-width: 68ch`) rendering **safe formatted Markdown** (no raw syntax, no unsafe HTML) with clickable/focusable inline monospace citation markers (`[C1]`, `[C2]`).
3. **Source Panel** — Dedicated side panel on desktop (collapsible drawer/accordion on tablet/mobile) showing verbatim retrieved excerpts, filename, and physical page numbers (`p. X`).
4. **Citation Interaction** — Hovering or activating inline `[C1]` scrolls/highlights the matching source card in the panel (and vice versa), making answer-to-evidence verification effortless.
5. **Honest State Distinction** — Visually separate **Grounded Answer** (accent/neutral paper), **Abstained — Insufficient Evidence** (quiet amber hairline banner), and **Technical Error** (error hairline alert with retry).

---

## 4. Responsive & Accessibility Strategy

- **Desktop (`> 880px`):** Fixed left sidebar (`248px`, `1px` right hairline border), sticky slim topbar (`56px`), fluid main content region with predictable padding (`--space-8`).
- **Tablet & Mobile (`≤ 880px`):** Sidebar transforms into a slide-in off-canvas drawer (`transform: translateX(-100%) → 0`) toggled from the topbar hamburger button (`aria-expanded`, `aria-controls="workspace-sidebar"`), paired with a muted clickable backdrop. Drawer closes automatically on route navigation or pressing `Escape`, returning focus to the toggle button. Zero horizontal overflow and zero blocked content.
- **Keyboard Navigation:**
  - Persistent `Skip to main content` link targeting `<main id="main-content" tabIndex={-1}>`.
  - Logical tab order across sidebar nav, theme toggle, account link, logout, topbar, and page content.
  - Consistent `2px` `--color-focus-ring` outline with `2px` offset on `:focus-visible`.
- **Assistive Technology:** Proper `<aside>`, `<nav aria-label="Main navigation">`, `<header>`, `<main>` landmarks; `aria-current="page"` on active nav items; `aria-hidden="true"` on decorative icons; screen-reader text labels for icon-only controls; `role="status"` / `role="alert"` preserved for async feedback.
- **Contrast & Reduced Motion:** All shell token pairs verified WCAG 2.1 AA (`>= 4.5:1`). Global `@media (prefers-reduced-motion: reduce)` removes motion transforms.

---

## 5. Locked Design System Tokens (`frontend/src/index.css`)

> **Governance:** These tokens are **locked** once approved. Design Phase B must consume these exact names rather than introducing ad-hoc colors, radii, fonts, or competing token files. Any future token change requires documented rationale and explicit approval.

### 5.1 Color Tokens

**Warm Paper Light — Canonical Default (`:root`)**
| Token | Value | Role / Verified Contrast |
|---|---|---|
| `--color-bg` | `#F7F4EE` | Primary warm paper canvas |
| `--color-surface` | `#FDFBF7` | Cards, panels, sidebar, topbar |
| `--color-surface-elevated` | `#FFFFFF` | Elevated menus, drawers, inputs |
| `--color-surface-subtle` | `#EFEAE0` | Hover states, active nav backing, table stripes |
| `--color-text-primary` | `#1E1B18` | Primary ink (`15.61:1` on bg, `16.58:1` on surface) |
| `--color-text-secondary` | `#4A453E` | Secondary body (`8.65:1` on bg, `9.19:1` on surface) |
| `--color-text-muted` | `#686157` | Labels/metadata (`5.57:1` on bg, `5.91:1` on surface, `5.10:1` on subtle) |
| `--color-border` | `#DDD6C9` | Hairline structural borders |
| `--color-border-strong` | `#C5BCAC` | Focused/emphasized neutral borders |
| `--color-separator` | `#E6E0D5` | Quiet internal horizontal/vertical dividers |
| `--color-accent` | `#A63D24` | Oxblood / Burnt Terracotta (`5.77:1` on bg, `6.13:1` on surface) |
| `--color-accent-hover` | `#8C321C` | Accent hover/press (`7.39:1` on bg) |
| `--color-accent-subtle` | `rgba(166, 61, 36, 0.08)` | Selected/active tint, citation badge fill |
| `--color-accent-border` | `rgba(166, 61, 36, 0.28)` | Subtle accent border (citations, drag target) |
| `--color-accent-fg` | `#FDFBF7` | Text on solid accent (`6.13:1` on accent, `7.85:1` on hover) |
| `--color-focus-ring` | `#A63D24` | `:focus-visible` ring (2px solid, 2px offset) |
| `--color-success` | `#235E3A` | Grounded/indexed text (`7.00:1` on bg) |
| `--color-success-subtle` | `rgba(35, 94, 58, 0.09)` | Grounded/indexed tint |
| `--color-warning` | `#8A5408` | Abstention/partial warning text (`5.71:1` on bg) |
| `--color-warning-subtle` | `rgba(138, 84, 8, 0.10)` | Abstention/warning tint |
| `--color-error` | `#A32727` | Destructive/error text (`6.65:1` on bg) |
| `--color-error-subtle` | `rgba(163, 39, 39, 0.09)` | Error alert/hover tint |
| `--color-disabled-bg` | `#ECE7DD` | Disabled control background |
| `--color-disabled-fg` | `#8C8478` | Disabled control text/icon |

**Warm Archival Dark — Optional Theme Toggle (`html.dark`)**
| Token | Value | Notes / Contrast |
|---|---|---|
| `--color-bg` | `#171512` | Deep warm espresso charcoal |
| `--color-surface` | `#1F1C18` | Panels, sidebar, topbar |
| `--color-surface-elevated` | `#27231E` | Drawers, popovers |
| `--color-surface-subtle` | `#2B2621` | Hover/active fills |
| `--color-text-primary` | `#F0EBE1` | `15.34:1` on bg |
| `--color-text-secondary` | `#C8C0B4` | `10.11:1` on bg |
| `--color-text-muted` | `#9E9588` | `6.17:1` on bg |
| `--color-border` | `#38322B` | Subtle warm hairline |
| `--color-border-strong` | `#4E463C` | Emphasized border |
| `--color-separator` | `#2E2923` | Internal dividers |
| `--color-accent` | `#DF7053` | Lightened terracotta (`5.71:1` on bg, `5.32:1` on surface) |
| `--color-accent-hover` | `#E8856B` | `6.94:1` on bg |
| `--color-accent-subtle` | `rgba(223, 112, 83, 0.14)` | Selected/citation fill |
| `--color-accent-border` | `rgba(223, 112, 83, 0.34)` | Citation/drag border |
| `--color-accent-fg` | `#171512` | `5.71:1` on accent |
| `--color-success` | `#6CC28A` | `8.44:1` on bg |
| `--color-warning` | `#E3AE4E` | `9.05:1` on bg |
| `--color-error` | `#F0837E` | `7.16:1` on bg |
| `--color-disabled-bg` | `#24201C` | Disabled control fill |
| `--color-disabled-fg` | `#6D665C` | Disabled text/icon |

> **Temporary Phase A→B bridge aliases** (`--bg`, `--fg`, `--muted`, `--card`, `--glass-border`, `--accent`) remain mapped to `--color-*` in `:root` solely so untouched page components keep functioning until Phase B migrates them. Remove after Phase B.

### 5.2 Typography Tokens

**External Font Decision (Privacy, Performance & Offline Availability):**
The previous Google Fonts `Inter` `<link>` was removed from `frontend/index.html`. External font CDNs leak user IP addresses to third parties, add render-blocking latency, and break offline/local-first rendering. This system uses carefully tuned **local/system font stacks** with zero external network calls. *(Optional future decision for user: self-host open-licensed fonts such as `Newsreader` or `Source Serif 4` in Phase B if desired.)*

| Token | Value | Intended Role |
|---|---|---|
| `--font-display` | `'Iowan Old Style', 'Palatino Linotype', 'Book Antiqua', Palatino, Georgia, 'Times New Roman', serif` | Brand wordmark, page titles, editorial empty states |
| `--font-sans` | `'Segoe UI Variable Text', 'Segoe UI', ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, Roboto, 'Helvetica Neue', Arial, sans-serif` | Navigation, controls, body prose, answers |
| `--font-mono` | `'Cascadia Mono', 'SFMono-Regular', ui-monospace, 'Segoe UI Mono', Consolas, 'Liberation Mono', Menlo, monospace` | Citation markers `[C1]`, page refs `p. 4`, counts, sizes, IDs |
| `--text-xs` | `0.75rem` (12px) | Metadata, monospace labels, hints |
| `--text-sm` | `0.8125rem` (13px) | Compact nav items, secondary controls |
| `--text-base` | `0.9375rem` (15px) | Default reading prose & inputs |
| `--text-lg` | `1.125rem` (18px) | Card/section headings |
| `--text-xl` | `1.375rem` (22px) | Secondary page titles |
| `--text-2xl` | `1.75rem` (28px) | Primary `PageHeader` serif title |
| `--text-display` | `2.25rem` (36px) | Editorial hero/login moments |
| `--leading-tight` | `1.2` | Display & headings |
| `--leading-snug` | `1.35` | Compact UI labels |
| `--leading-normal` | `1.5` | Controls & metadata |
| `--leading-relaxed` | `1.65` | Study prose & grounded answers |
| `--font-regular` / `--font-medium` / `--font-semibold` / `--font-bold` | `400` / `500` / `600` / `700` | Weight hierarchy |
| `--tracking-tight` / `--tracking-normal` / `--tracking-wide` | `-0.015em` / `0` / `0.04em` | Display tightening, uppercase metadata tracking |

### 5.3 Spacing & Layout Tokens (`4px` Base Grid)
| Token | Value | Use |
|---|---|---|
| `--space-1` | `4px` | Micro gaps (icon-text nudges, tight label-input) |
| `--space-2` | `8px` | Compact control gaps, badge padding |
| `--space-3` | `12px` | Nav item vertical padding, list item spacing |
| `--space-4` | `16px` | Standard panel padding, form stack gaps |
| `--space-5` | `20px` | Sidebar horizontal padding, medium gaps |
| `--space-6` | `24px` | Desktop page gutters (tablet), section gaps |
| `--space-8` | `32px` | Desktop content padding, major section breaks |
| `--space-10` | `40px` | Large editorial breathing room |
| `--space-12` | `48px` | Empty-state vertical framing |
| `--space-16` | `64px` | Top-level vertical rhythm |
| `--sidebar-width` | `248px` | Desktop fixed sidebar |
| `--topbar-height` | `56px` | Topbar strip |
| `--content-max-width` | `1080px` | Shared page container ceiling |

### 5.4 Radius & Elevation Tokens
| Token | Value | Use |
|---|---|---|
| `--radius-xs` | `2px` | Active indicator bars, tiny code highlights |
| `--radius-sm` | `4px` | Citation badges, compact tags |
| `--radius-md` | `6px` | Buttons, inputs, nav items |
| `--radius-lg` | `8px` | Panels, surfaces, document rows, dialogs |
| `--radius-pill` | `9999px` | Avatars & true toggle pills only |
| `--shadow-none` | `none` | Default flat paper surfaces |
| `--shadow-xs` | `0 1px 2px rgba(30, 27, 24, 0.05)` | Subtle interactive control lift where needed |
| `--shadow-sm` | `0 8px 24px rgba(30, 27, 24, 0.12)` | Mobile off-canvas drawer / future popovers only |

### 5.5 Motion Tokens
| Token | Value | Trigger / Purpose | Reduced-Motion Behavior |
|---|---|---|---|
| `--duration-fast` | `120ms` | Hover colors, border shifts, button `:active` press feedback | `0.01ms`, instant color state |
| `--duration-base` | `180ms` | Focus transitions, backdrop fade, nav indicator shifts | `0.01ms`, instant state |
| `--duration-slow` | `260ms` | Mobile sidebar drawer slide-in/out (`transform`) | `0.01ms`, instant open/close |
| `--ease-out` | `cubic-bezier(0.22, 1, 0.36, 1)` | Entering/decelerating elements & drawer | Disabled under reduced motion |
| `--ease-in-out` | `cubic-bezier(0.4, 0, 0.2, 1)` | Symmetrical fade/color transitions | Disabled under reduced motion |
| `--ease-press` | `cubic-bezier(0.2, 0, 0, 1)` | Tactile button/nav press acknowledgement | Transform disabled; color retained |

---

## 6. Design Critique Pass (Against Anti-Generic Rules)

| Critique Question | Honest Assessment | Action Taken |
|---|---|---|
| Does it look like a generic AI-generated SaaS dashboard? | **No.** Warm paper (`#F7F4EE`), serif identity, Oxblood accent (`#A63D24`), hairline rules, flat surfaces, and monospace metadata reject the dark-navy/indigo/glassmorphic cliché. | Removed Google Fonts `Inter`, neutralized `Background.jsx` glowing orbs, stripped `backdrop-filter` blur & heavy shadows, replaced emoji icons with `lucide-react`. |
| Is the accent color overused? | **No.** Reserved strictly for brand mark, active nav bar, primary CTA, focus ring, and (in Phase B) inline citation markers. | Logout button switched from screaming red gradient to quiet ghost/border control shifting to `--color-error` on hover. |
| Are typography and whitespace doing real work? | **Yes.** Serif display distinguishes editorial moments (`Study Assistant`, `PageHeader`) from utilitarian sans controls and monospace precision labels. | System stacks require zero network calls; spacing follows a strict 4px grid. |
| Are there temporary Phase A visual seams? | **Yes — honestly flagged.** Unedited pages still carry inline dark-mode hex colors (`#ff9b9b`, `#86efac`, `#fbbf24`, `rgba(255,255,255,0.04)`, `#3b82f6` avatar) that have reduced contrast on warm paper until Phase B replaces inline styles with `--color-*` tokens. | Documented transparently in Section 8; no unapproved page redesigns made in Phase A. |

---

## 7. Component Inventory (`frontend/src/`)

| Category | Name | Location | Current Purpose & Usage | Reusable? | Phase B Action | Visual / A11y Concerns |
|---|---|---|---|---|---|---|
| **Authentication** | `LoginPage` | `src/pages/LoginPage.jsx` | GIS sign-in button, session notice, error display | Page | **Refine** | Hardcoded `#fbbf24` / `#ff9b9b` inline colors; opportunity for editorial split/paper framing |
| **Authentication** | `AccountPage` | `src/pages/AccountPage.jsx` | Profile card (avatar/name/email), dashboard link, logout | Page | **Refine** | Hardcoded `#3b82f6` avatar fallback; duplicate `<h2>Account</h2>` with Topbar (Issue 2) |
| **App Shell & Nav** | `App` / `AuthenticatedShell` / `NotFoundPage` | `src/App.jsx` | Auth gating, `/me` check, routing, shell layout, mobile drawer state | Shell | **Retain** | Theme init updated to warm paper default; `<Background />` removed |
| **App Shell & Nav** | `Sidebar` | `src/components/Sidebar.jsx` | Fixed rail (desktop) / drawer (mobile), nav, theme toggle, account, logout | Yes | **Retain** (refine email in Phase B) | Long email truncation UX (Issue 3) mitigated with `ellipsis` + `title`; fuller treatment deferred to Phase B |
| **App Shell & Nav** | `Topbar` | `src/components/Topbar.jsx` | Slim header, mobile menu trigger, current route title, user label | Yes | **Refine** | Duplicated title with page `<h2>` (Issue 2) — reconcile with `PageHeader` in Phase B |
| **App Shell & Nav** | `PageHeader` | `src/components/PageHeader.jsx` | *New Phase A foundation primitive* — serif title, subtitle, actions slot | Yes | **Adopt** | Unused by pages in Phase A; ready to solve Issue 2 across all pages in Phase B |
| **Decorative (Legacy)** | `Background` | `src/components/Background.jsx` | 3 glowing radial gradient blur orbs | No | **Retire / Remove** | Violates anti-generic rules; unmounted from `App.jsx` and `.bg-shape` hidden |
| **Document & Library** | `Dashboard` | `src/pages/Dashboard.jsx` | Summary metrics, recent docs list, drag-drop PDF uploader | Page | **Refine** | Duplicate `<h2>`, inline colors (`#ff9b9b`, `#fbbf24`), oversized centered dropzone |
| **Document & Library** | `LibraryPage` | `src/pages/LibraryPage.jsx` | Upload bar, document list, readiness badges, inline delete confirm | Page | **Refine** | Duplicate `<h2>`, inline status colors, needs utilitarian table/row rhythm + `StatusBadge` |
| **Chat & AI Workspace** | `ChatPage` | `src/pages/ChatPage.jsx` | Single-doc select, question form, grounded/abstained/error output, citations | Page | **Replace layout** (keep logic) | **Issue 1** (raw Markdown rendered literally), duplicate `<h2>`, single-column card instead of doc-rail + answer + source panel |
| **Citations & Sources** | Inline citation cards | Inside `src/pages/ChatPage.jsx` | Renders `[C1] filename — Page N` + excerpt inside chat result | Embedded | **Extract** | Extract into reusable `CitationMarker` + `SourcePanel` / `SourceCard` in Phase B |
| **Recommendations** | `RecommendPage` + `ResourceCard` | `src/pages/RecommendPage.jsx` | Context form, YouTube/Tavily results, `"why this"` tags, partial notices | Page + local | **Refine** | Duplicate `<h2>`, inline `#86efac`/`#fbbf24`/`#ff9b9b`, **Issue 4** (recent-question context scoping) |
| **Buttons & Controls** | `.btn`, `.btn-primary`, `.btn-ghost`, `.btn-danger` | `src/index.css` | Shared button classes across all pages & shell | Yes (CSS) | **Refine / Wrap** | Consider thin React `<Button>` primitive in Phase B |
| **Forms & Inputs** | `.input`, native `<input>`, `<select>`, `<textarea>` | `src/index.css` + pages | Used across Chat, Library, Dashboard, Recommend | Yes (CSS) | **Refine / Wrap** | Standardize native file-upload trigger & field helper/error primitives in Phase B |
| **Feedback & Status** | Inline `role="status"` / `role="alert"` banners | Scattered across pages | Loading, error, duplicate, abstention, partial notices | Ad-hoc | **Extract** | Extract `StatusBadge`, `AlertBanner`, `EmptyState`, `LoadingState` in Phase B |
| **Layout Primitives** | `.glass`, `.dropzone`, `.page-container`, `.page-header` | `src/index.css` | Flat paper panel surface, dropzone, max-width container, heading slot | Yes (CSS) | **Retain / Expand** | Rename `.glass` → `.panel` / `.card` gradually in Phase B once pages migrate |
| **Utility / API** | `api.js` | `src/api.js` | Axios client, 401 handler, `describeDocumentReadiness`, PDF validation | Yes | **Retain** | Clean; no changes needed in Phase A/B |
| **Unused Boilerplate** | `App.css`, `react.svg`, `vite.svg` | `src/App.css`, `src/assets/`, `public/` | Leftover Vite starter files (unimported) | No | **Review / Remove** | Flagged only; not deleted in Phase A |

### Recommended Reusable Primitives for Design Phase B
`Button` (variants: primary, secondary, ghost, danger), `IconButton`, `Input` / `Textarea` / `Select` field wrappers, `NavItem`, `PageHeader` *(created in Phase A)*, `StatusBadge` (ready, indexing, failed, abstained), `AlertBanner`, `Tooltip`, `Dialog` / `ConfirmPopover` (replaces inline delete buttons), `Panel`, `CitationMarker` (`[C1]` interactive monospace pill), `SourcePanel` / `SourceCard`, `EmptyState`, `LoadingState`, and a safe `MarkdownAnswer` renderer (no `dangerouslySetInnerHTML`).

---

## 8. Known Issues Recorded for Design Phase B (NOT Fixed in Phase A)

1. **Raw Markdown in chat answers (`ChatPage.jsx`):** Assistant answers currently render via `whiteSpace: "pre-wrap"` inside a plain `<div>`, showing literal `**bold**`, `- lists`, headings, inline code, and code blocks. **Phase B requirement:** Render headings, paragraphs, lists, inline code, code blocks, tables (where supported), and inline citation markers safely using a declarative React renderer or vetted Markdown AST library (**requires explicit approval if adding a dependency** — zero `dangerouslySetInnerHTML` on untrusted text).
2. **Duplicated page headings (`Topbar.jsx` + all pages):** `Topbar` displays the active page title (`Dashboard`, `My Library`, `Ask AI`, `Recommendations`, `Account`) while every page component renders its own `<h2>` with the exact same text directly underneath. **Phase B requirement:** Adopt the new `PageHeader` primitive as the single canonical heading location (either slim breadcrumb in `Topbar` + `<h1>` in `PageHeader`, or unified header slot).
3. **Truncated sidebar email (`Sidebar.jsx`):** Long email addresses clip awkwardly in the narrow sidebar account row. Phase A adds safe `overflow: hidden; text-overflow: ellipsis; white-space: nowrap;` and `title={email}` so layout width cannot break, **but Phase B must design a graceful final treatment** (e.g., compact handle/tooltip, popover profile card, or dedicated account-row layout on narrow widths).
4. **Recommendation query contamination (`App.jsx` + `RecommendPage.jsx` + `backend/recommend_service.py`):** Two distinct layers cause off-topic recent questions to contaminate search queries:
   - **Frontend/state layer:** `App.jsx` stores `recentQuestions` as a flat global array (not scoped per `document_id`), and `RecommendPage.jsx` defaults `includeRecent` to `true` even when a user switches to a different document. UI also lacks per-question display/removal controls.
   - **Backend selection layer (`recommend_service.py:871, 926`):** `all_context_topics = list(dict.fromkeys([*question_topics, *document_topics]))` places `question_topics` **ahead of** `document_topics`, letting noisy recent-question phrases occupy primary `web_primary`/`query_terms` slots ahead of document headings/phrases.
   - **Phase B requirement:** Address UI scoping/transparency separately from backend topic prioritization/relevance filtering (backend change requires explicit user approval since Phase B is primarily frontend).
5. **Temporary legacy inline-color contrast debt (Phase A→B transition):** Untouched page files (`Dashboard`, `LibraryPage`, `ChatPage`, `RecommendPage`, `AccountPage`, `LoginPage`) contain hardcoded dark-mode inline hex values (`#ff9b9b`, `#86efac`, `#fbbf24`, `rgba(255,255,255,0.04)`, `#3b82f6`). These will be replaced with locked `--color-error`, `--color-success`, `--color-warning`, `--color-surface-subtle`, and `--color-accent` tokens in Phase B. *(Users can temporarily toggle Dark Archive mode via the sidebar if needed while reviewing legacy page text.)*

---

## 9. Phase A App Shell Implementation Scope

### Changed in Phase A
- `DESIGN_SYSTEM.md` — this brief, locked token tables, critique, and component inventory.
- `frontend/index.html` — removed external Google Fonts `Inter` link; added warm paper `theme-color`.
- `frontend/src/index.css` — implemented full locked token layer (`:root` Warm Paper Light + `html.dark` Warm Archival Dark), temporary legacy bridge aliases, global reduced-motion rule, neutralized `.bg-shape`, flat paper `.glass`, tokenized button/input/focus/skip-link primitives, and responsive app shell styles.
- `frontend/src/App.jsx` — unmounted `<Background />`, switched default theme initialization to Warm Paper Light (`html.dark` only if saved as `"dark"`), added interruptible mobile drawer state (`mobileNavOpen`, closes on Escape & route change), wrapped `<main>` in `.main-region` + `.page-container`.
- `frontend/src/components/Sidebar.jsx` — replaced emoji icons with crisp `lucide-react` icons, serif brand wordmark, subtle left-edge active bar, accessible theme toggle (`Light Paper` / `Dark Archive`), safe account row truncation foundation, restrained logout control, mobile drawer semantics & Escape handling.
- `frontend/src/components/Topbar.jsx` — slim hairline header with mobile menu trigger (`aria-expanded`, `aria-controls="workspace-sidebar"`), title, and restrained user label.
- `frontend/src/components/PageHeader.jsx` — new reusable serif heading foundation primitive (ready for Phase B adoption).

### Intentionally Untouched in Phase A
- All 6 page components (`Dashboard.jsx`, `LibraryPage.jsx`, `ChatPage.jsx`, `RecommendPage.jsx`, `AccountPage.jsx`, `LoginPage.jsx`).
- `src/api.js`, all backend files, database schema, API contracts, `package.json`, `package-lock.json`, and `vite.config.mjs`.
- `src/components/Background.jsx` and `src/App.css` remain on disk (flagged in inventory).
