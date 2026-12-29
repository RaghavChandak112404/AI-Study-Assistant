# AI Study Assistant

I built this to study from my own PDFs instead of pasting chunks into a chatbot and hoping the answers were right. You upload a PDF, ask questions about it, and the answers cite the exact passages they came from. If the document does not have the answer, it says that instead of making something up.

Live here: https://ai-study-assistant-atw.pages.dev

![Dashboard, dark theme](docs/screenshots/dashboard-dark.png)

![Workspace, light theme, with a cited summary](docs/screenshots/workspace-paper.png)

## What it does

- Ask questions about a PDF and get answers with inline citations you can click to see the source passage
- Summary, notes, quiz, flashcards, comparison and step-by-step explanation modes. It picks the mode from how you phrase the question
- Chat history is saved per document, so refreshing or switching PDFs does not lose the conversation
- A library for your PDFs with upload status, duplicate detection, download and delete
- Recommendations: YouTube lectures and web articles matched to topics from your document. Only short topic phrases are sent out for search, never the document text
- Google sign-in. Your documents are only visible to your account
- Dark and light themes (Dark Archive and Light Paper)

## How it works

When you upload a PDF, the backend extracts text page by page with PyMuPDF and splits it into chunks of about 900 characters. Each chunk is turned into a vector locally with the MiniLM embedding model and stored in a FAISS index made for that document. Embeddings run on the server itself, so document text does not go to any embedding API.

For a question, retrieval runs two searches and merges the results. Vector search finds passages with similar meaning, BM25 finds passages with the exact words (useful for acronyms and technical terms). The merged passages go to Gemini with instructions to answer only from them. Citations in the reply are checked on the server before you see them, and there is a gate that makes the assistant refuse when the retrieved evidence is too weak.

## Stack

- Frontend: React, Vite, React Router
- Backend: Flask with Gunicorn
- Retrieval: sentence-transformers (MiniLM), FAISS, custom BM25 and rank fusion. No LangChain
- Answers: Gemini through the google-genai SDK
- Database: SQLite for users, documents, chunks and chat history
- Recommendations: YouTube Data API and Tavily
- Hosting: Cloudflare Pages for the frontend, AWS EC2 with Docker Compose and Caddy for the backend
- CI: GitHub Actions runs the offline test suites and build checks

## Running it locally

You need Python 3.12, Node 18 or newer, a Google OAuth web client ID and a Gemini API key.

Backend:

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate        # Windows. On Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # add JWT_SECRET, GOOGLE_CLIENT_ID, GEMINI_API_KEY
python app.py
```

Frontend:

```bash
cd frontend
npm install
cp .env.example .env          # add VITE_GOOGLE_CLIENT_ID
npm run dev
```

Then open http://localhost:5173. Remember to add that address to the authorized JavaScript origins of your Google OAuth client, otherwise sign-in will fail.

## Tests

```bash
cd backend && python -m pytest    # offline, no API keys needed
cd frontend && npm test
```

## Deployment

The backend runs as a Docker Compose stack: Flask behind Caddy, which handles HTTPS certificates on its own. Data (database, uploads, indexes) lives in a persistent volume.

```bash
cp .env.docker.example .env       # set BACKEND_DOMAIN
# create backend/.env with production secrets and chmod 600 it
docker compose up -d --build
```

The frontend is a static build on Cloudflare Pages. It needs `VITE_API_BASE_URL` set to the backend domain and `VITE_GOOGLE_CLIENT_ID` set to the same client ID the backend expects.

## Known limits

- Scanned PDFs do not work yet because there is no OCR
- One document at a time in chat, no cross-document questions
- Answers are not streamed
- Uploads are capped at 10 MB and 100 pages

## Next

- OCR for scanned PDFs
- Multi-document chat
- Streaming answers
