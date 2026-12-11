# 🎫 Ticket Triage Assistant

**An LLM-powered web app that reads customer support tickets, classifies and prioritizes them, routes them to the right team, and drafts the first reply.**

🔗 **Live demo:** https://ticket-triage-skilllab-1.onrender.com/
*(Hosted on Render's free tier. If the page is asleep, give it about a minute to wake up, then click **Load sample tickets**.)*

![Accuracy](https://img.shields.io/badge/accuracy-94%25%20on%2020%20labeled%20tickets-2ea44f)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![FastAPI](https://img.shields.io/badge/FastAPI-009688)
![SQLite](https://img.shields.io/badge/SQLite-003B57)

---

## The problem

Support teams at fast-food chains, e-commerce shops and fintech companies lose hours reading, categorizing and routing tickets by hand. Slow triage means slow replies and unhappy customers.

## The solution

Paste a ticket (or upload a CSV batch) and the app returns, in about 2 seconds per ticket:

| Output | Values |
|---|---|
| **Category** | Billing · Bug report · Account · Other |
| **Priority** | P1 Critical · P2 High · P3 Medium · P4 Low |
| **Sentiment** | Frustrated · Neutral · Positive |
| **Team** | Payments team · Engineering team · Account support · General support |
| **Reply** | A polite, actionable first reply that references the customer's order or ticket details |

## Features

- **Single-ticket triage** with one click, shown in a featured result card with colored badges, a "Route to" line, and an editable drafted reply.
- **Batch CSV upload** with drag-and-drop and a progress bar. It accepts a column named `ticket`, `text`, `message` or `description`, or a single-column CSV.
- **Live analytics** with Chart.js: ticket volume by category and by priority, updating as tickets arrive.
- **Searchable, filterable table** of every ticket, with filters for category, priority, sentiment and team.
- **Copy and edit replies**, with clipboard feedback and saved edits.
- **35 pre-triaged sample tickets** (fast food, e-commerce, fintech) so the dashboard works instantly without API calls.
- **Reliable JSON from the LLM:** strict schema, Pydantic validation, and up to 3 automatic retries.
- **Built-in evaluation:** `evaluate.py` scores the model on 20 hand-labeled tickets (**94% overall accuracy**).

## How it works

```mermaid
flowchart LR
    A[Agent pastes ticket<br/>or uploads CSV] --> B[FastAPI backend]
    B --> C[Groq LLM<br/>one prompt, strict JSON]
    C --> D{Pydantic<br/>valid?}
    D -- no, up to 3 tries --> C
    D -- yes --> E[(SQLite<br/>tickets.db)]
    E --> F[Result card, table<br/>and Chart.js dashboard]
```

1. The frontend sends the ticket text to `POST /api/triage` (or the file to `POST /api/triage-csv`).
2. The backend sends one prompt to the Groq API and asks for a JSON object with `category`, `priority`, `sentiment`, `team` and `reply`.
3. Every response is validated with a Pydantic v2 model. Malformed output or an API error triggers a retry (max 3 attempts), and a clear HTTP error is returned only if all attempts fail.
4. The ticket is saved to SQLite and the UI refreshes the card, table and charts.

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python, FastAPI, Uvicorn, Pydantic v2 |
| AI | Groq API (`llama-3.3-70b-versatile`, with automatic fallback to other models) |
| Database | SQLite (`sqlite3`) |
| Frontend | HTML5, CSS3, vanilla JavaScript, Chart.js (CDN) |
| Hosting | GitHub + Render |

No Node.js, React or build step.

## Run it locally

**Prerequisites:** Python 3.10+ and a free Groq API key from https://console.groq.com/keys

```bash
git clone https://github.com/Keerthi-Vardhan-M/Ticket-Triage-SkillLab.git
cd Ticket-Triage-SkillLab

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Set your API key as an environment variable (never put it in the code):

```bash
export GROQ_API_KEY="your-key"     # Windows PowerShell: $env:GROQ_API_KEY="your-key"
```

Start the server:

```bash
uvicorn main:app --reload
```

Open http://127.0.0.1:8000. The database is created automatically on first run.

### Optional settings

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY` | **Required.** Your Groq API key |
| `GROQ_MODEL` | Optional. Force a specific model; otherwise the default chain is used |

## Try it in 60 seconds

1. Click **Load sample tickets** to fill the charts and table with 35 tickets.
2. Paste a message such as *"Hi, I was charged twice for my March subscription. Please refund one payment today, this is urgent. Order #10482"* and click **Triage Ticket**.
3. Upload `sample_tickets.csv` (15 tickets) into the **Drop tickets.csv here** zone.
4. Filter the table, then open a reply to copy or edit it.

## Measuring accuracy

```bash
python evaluate.py
```

Runs the 20 hand-labeled tickets in `eval_dataset.json` through the same `triage_text` function the API uses. It prints per-field and overall accuracy plus every mismatch, and saves `eval_results.json`, which the header badge reads.

**Result: 94% accuracy on 20 hand-labeled tickets.**

## API reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Serves the web UI |
| `GET` | `/api/status` | Key status, model, ticket count, last eval accuracy |
| `POST` | `/api/triage` | Body `{"text": "..."}`. Triages one ticket and returns the saved record |
| `POST` | `/api/triage-csv` | Multipart `.csv` upload (max 200 rows). Returns `{processed, failed, results, errors}` |
| `GET` | `/api/tickets` | Optional filters: `category`, `priority`, `sentiment`, `team`, `search`. Newest first |
| `GET` | `/api/stats` | Counts by category and by priority for the charts |
| `POST` | `/api/load-samples` | Inserts 35 pre-triaged sample tickets (skips ones already loaded) |
| `PUT` | `/api/tickets/{id}` | Body `{"reply": "..."}`. Saves an edited reply |

Interactive docs are available at `/docs` (FastAPI's built-in Swagger UI).

**Example**

```bash
curl -X POST http://127.0.0.1:8000/api/triage \
  -H "Content-Type: application/json" \
  -d '{"text": "I was charged twice for order #10482. Please refund one today."}'
```

## Data schema

**Triage output (Pydantic):**

```python
class TicketTriageResult(BaseModel):
    category:  Literal["Billing", "Bug report", "Account", "Other"]
    priority:  Literal["P1", "P2", "P3", "P4"]
    sentiment: Literal["Frustrated", "Neutral", "Positive"]
    team:      Literal["Payments team", "Engineering team", "Account support", "General support"]
    reply:     str
```

**SQLite table `tickets`:**

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | Auto-increment |
| `ticket_code` | TEXT | e.g. `#10482`, taken from the text or generated |
| `raw_text` | TEXT | Original customer message |
| `category` | TEXT | |
| `priority` | TEXT | P1 to P4 |
| `sentiment` | TEXT | |
| `team` | TEXT | |
| `reply` | TEXT | Drafted (and editable) reply |
| `created_at` | TEXT | UTC ISO 8601 timestamp |

## Project structure

```
├── main.py              # FastAPI app: API, Groq triage, SQLite, serves the UI
├── static/
│   └── index.html       # Frontend (HTML, CSS, JavaScript, Chart.js)
├── sample_tickets.csv   # 15 tickets for testing CSV upload
├── eval_dataset.json    # 20 hand-labeled tickets
├── evaluate.py          # Accuracy report
├── eval_results.json    # Latest accuracy result
└── requirements.txt
```

## Deploy on Render

1. Push the repo to GitHub.
2. On Render: **New → Web Service**, connect the repo, and choose the **Free** instance type.
3. Build command: `pip install -r requirements.txt`
4. Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
5. Under **Environment**, add `GROQ_API_KEY` (the name goes in Key, your secret in Value).

> **Note:** On Render's free tier the service sleeps after inactivity and the SQLite file resets on redeploy. Click **Load sample tickets** after a restart.

## API key safety

- The key is read only from the `GROQ_API_KEY` environment variable.
- It is never hard-coded and never committed to Git.
- On Render it's stored as a secret environment variable; locally it's set in your terminal session.

## Troubleshooting

| Problem | Fix |
|---|---|
| Badge says **API key missing** | Set `GROQ_API_KEY` in the same terminal that runs uvicorn, then restart |
| `ImportError` on start | Run `python -m pip install -r requirements.txt` with the same Python you use for uvicorn |
| CSV rows fail | Free-tier rate limits: upload fewer rows or wait a minute and retry |
| Charts are blank | Chart.js loads from a CDN, so check your internet connection |
| First page load is slow online | Render's free instance is waking up (up to about 1 minute) |

## License

Built for educational and hackathon use.
