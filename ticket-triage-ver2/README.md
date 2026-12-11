# Ticket Triage Assistant

Paste a customer support message (or upload a CSV) and Groq classifies it, routes it to a team and drafts a first reply. Results are stored in SQLite and shown in a filterable table with live Chart.js analytics.

**Stack:** FastAPI, Uvicorn, Pydantic v2, SQLite, `groq` (`llama-3.3-70b-versatile`, with automatic fallback models), vanilla HTML/CSS/JS, Chart.js via CDN. No build tools.

## Project layout

```
main.py              FastAPI app (API + serves the UI)
static/index.html    Frontend (HTML, CSS, JS)
sample_tickets.csv   15 tickets to test CSV upload
eval_dataset.json    20 hand-labeled tickets
evaluate.py          Accuracy report
requirements.txt
tickets.db           Created automatically on first run
```

## Setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export GROQ_API_KEY="your-key"   # Windows PowerShell: $env:GROQ_API_KEY="your-key"
uvicorn main:app --reload
```

Open http://127.0.0.1:8000. Click **Load sample tickets** to fill the dashboard without using any API calls. Get a key at https://console.groq.com/keys.

## API

| Method | Path | Description |
|---|---|---|
| GET | `/` | Serves the UI |
| GET | `/api/status` | `{api_key_configured, model, total, accuracy}` for the header badge |
| POST | `/api/triage` | Body `{"text": "..."}`. Triages with Groq, saves, returns the ticket record |
| POST | `/api/triage-csv` | Multipart upload (`file`, `.csv`). Column named `ticket`, `text`, `message` or `description`, or a single-column CSV. Returns `{processed, failed, results, errors}` (max 200 rows) |
| GET | `/api/tickets` | Optional query params `category`, `priority`, `sentiment`, `team`, `search`. Newest first |
| GET | `/api/stats` | `{category: {...}, priority: {P1..P4}, total}` |
| POST | `/api/load-samples` | Inserts 35 pre-triaged sample tickets (skips ones already loaded) |
| PUT | `/api/tickets/{id}` | Body `{"reply": "..."}`. Saves an edited reply |

### Triage output schema

```json
{
  "category": "Billing | Bug report | Account | Other",
  "priority": "P1 | P2 | P3 | P4",
  "sentiment": "Frustrated | Neutral | Positive",
  "team": "Payments team | Engineering team | Account support | General support",
  "reply": "string"
}
```

Every Groq response is requested in JSON mode (the schema is included in the prompt) and validated with `TicketTriageResult.model_validate_json`. On malformed output or an API error the call is retried up to 3 times; if all fail, the endpoint returns HTTP 502 with a clear message.

## Database (`tickets.db`)

```sql
CREATE TABLE tickets (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket_code TEXT NOT NULL,   -- e.g. #10482 (taken from the text, or generated as #T10001)
  raw_text    TEXT NOT NULL,
  category    TEXT NOT NULL,
  priority    TEXT NOT NULL,
  sentiment   TEXT NOT NULL,
  team        TEXT NOT NULL,
  reply       TEXT NOT NULL,
  created_at  TEXT NOT NULL    -- UTC ISO 8601
);
```

## Measuring accuracy

```bash
python evaluate.py
```

Runs the 20 hand-labeled tickets through the same `triage_text` function the API uses, prints per-field and overall accuracy plus every mismatch, and writes `eval_results.json` so the header badge shows the score.

## Deploy (Render or Railway)

1. Push this folder to a GitHub repo.
2. Create a new **Web Service** from the repo.
3. Build command: `pip install -r requirements.txt`
4. Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
5. Add the environment variable `GROQ_API_KEY`.

SQLite lives on the instance disk. On free tiers it resets on redeploy, so attach a persistent disk (Render) or volume (Railway) and point `DB_PATH` in `main.py` at it if you need the data to survive.

## Troubleshooting

- **"GROQ_API_KEY is not set"**: export the key in the same terminal that runs uvicorn.
- **429 or quota errors**: the free tier is rate limited. Retries back off automatically; for big CSVs use fewer rows or load the samples instead.
- **Charts blank**: Chart.js loads from a CDN, so check your internet connection.
