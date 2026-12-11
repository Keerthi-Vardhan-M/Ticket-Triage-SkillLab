"""Ticket Triage Assistant - FastAPI backend.

Run:  uvicorn main:app --reload
Needs the GROQ_API_KEY environment variable.
"""
import csv
import io
import json
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from groq import Groq
from pydantic import BaseModel, Field, ValidationError

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "tickets.db"
STATIC_DIR = BASE_DIR / "static"
EVAL_RESULTS_PATH = BASE_DIR / "eval_results.json"
MODEL_CHAIN = [m for m in [os.environ.get("GROQ_MODEL"), "llama-3.3-70b-versatile", "openai/gpt-oss-20b", "openai/gpt-oss-120b"] if m]
MODEL = MODEL_CHAIN[0]
_model_idx = 0
MAX_ATTEMPTS = 3
MAX_CSV_ROWS = 200

CATEGORIES = ["Billing", "Bug report", "Account", "Other"]
PRIORITIES = ["P1", "P2", "P3", "P4"]
TEAM_BY_CATEGORY = {
    "Billing": "Payments team",
    "Bug report": "Engineering team",
    "Account": "Account support",
    "Other": "General support",
}


# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------
class TicketTriageResult(BaseModel):
    category: Literal["Billing", "Bug report", "Account", "Other"]
    priority: Literal["P1", "P2", "P3", "P4"]
    sentiment: Literal["Frustrated", "Neutral", "Positive"]
    team: Literal["Payments team", "Engineering team", "Account support", "General support"]
    reply: str = Field(min_length=1)


class TriageRequest(BaseModel):
    text: str = Field(min_length=3, max_length=8000)


class ReplyUpdate(BaseModel):
    reply: str = Field(min_length=1, max_length=8000)


class TriageError(Exception):
    pass


# --------------------------------------------------------------------------
# Gemini triage with validation + retry
# --------------------------------------------------------------------------
SYSTEM_PROMPT = """You are a senior customer support triage agent. Read the customer's support \
ticket, classify it, and draft a first reply. Return ONLY a JSON object with exactly these fields:

- category: "Billing" (charges, refunds, invoices, payments), "Bug report" (something in the app/site/product is broken), \
"Account" (login, password, locked or hacked account, profile, data deletion), or "Other" (everything else, including delivery, \
food quality, general questions and compliments).
- priority: "P1" = critical: outage, security breach, double/unauthorised charge or other immediate financial loss, or a safety issue. \
"P2" = high: serious problem with a clear impact on the customer, e.g. missing refund, broken core feature, locked out. \
"P3" = medium: a real but non-blocking problem. "P4" = low: general inquiry, feedback or praise.
- sentiment: "Frustrated", "Neutral" or "Positive", judged from the customer's tone.
- team: "Payments team" for Billing, "Engineering team" for Bug report, "Account support" for Account, \
"General support" for Other.
- reply: a polite, empathetic, actionable first reply (2-5 sentences) written to the customer. Reference any order, ticket or \
amount details they mention, state the concrete next step and a realistic timeframe that matches the priority. \
Never promise anything you cannot know (for example a guaranteed refund amount). No placeholders such as [Name]; \
sign off as "Support Team"."""


_client = None


def get_client():
    global _client
    if _client is None:
        if not os.environ.get("GROQ_API_KEY"):
            raise TriageError("GROQ_API_KEY is not set. Set it and restart the server.")
        _client = Groq()
    return _client


def _model_missing(exc) -> bool:
    msg = str(exc).lower()
    return any(k in msg for k in ("404", "not_found", "decommissioned", "does not exist", "no longer supported"))


def triage_text(text: str) -> TicketTriageResult:
    """Classify one ticket and draft a reply. Retries up to MAX_ATTEMPTS times;
    a missing/retired model moves on to the next model without using an attempt."""
    global _model_idx
    client = get_client()
    system = SYSTEM_PROMPT + "\n\nJSON schema to follow:\n" + json.dumps(TicketTriageResult.model_json_schema())
    last_error = "unknown error"
    attempt = 0
    while attempt < MAX_ATTEMPTS:
        model = MODEL_CHAIN[min(_model_idx, len(MODEL_CHAIN) - 1)]
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": f'Customer support ticket:\n"""\n{text.strip()}\n"""\n\nRespond with the JSON object only.'},
                ],
                response_format={"type": "json_object"},
                temperature=0.2,
            )
            raw = (response.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw).strip()
            return TicketTriageResult.model_validate_json(raw)
        except (ValidationError, ValueError) as exc:
            last_error = f"model returned invalid JSON: {exc}"
        except Exception as exc:
            last_error = f"Groq API error ({model}): {exc}"
            if _model_missing(exc) and _model_idx < len(MODEL_CHAIN) - 1:
                _model_idx += 1
                continue
        attempt += 1
        if attempt < MAX_ATTEMPTS:
            time.sleep(attempt * 2)
    raise TriageError(f"Triage failed after {MAX_ATTEMPTS} attempts. Last error: {last_error}")


# --------------------------------------------------------------------------
# SQLite helpers
# --------------------------------------------------------------------------
@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_code TEXT NOT NULL,
                raw_text TEXT NOT NULL,
                category TEXT NOT NULL,
                priority TEXT NOT NULL,
                sentiment TEXT NOT NULL,
                team TEXT NOT NULL,
                reply TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_created ON tickets(created_at DESC, id DESC)")


def make_code(conn, text: str) -> str:
    match = re.search(r"#\s?(\d{3,})", text)
    if match:
        return f"#{match.group(1)}"
    next_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM tickets").fetchone()[0]
    return f"#T{10000 + next_id}"


def insert_ticket(conn, text, code, category, priority, sentiment, team, reply) -> dict:
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cur = conn.execute(
        """INSERT INTO tickets (ticket_code, raw_text, category, priority, sentiment, team, reply, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (code, text, category, priority, sentiment, team, reply, created),
    )
    row = conn.execute("SELECT * FROM tickets WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def save_result(conn, text: str, result: TicketTriageResult) -> dict:
    return insert_ticket(
        conn, text, make_code(conn, text),
        result.category, result.priority, result.sentiment, result.team, result.reply,
    )


# --------------------------------------------------------------------------
# Sample data (pre-triaged) - text, category, priority, sentiment
# --------------------------------------------------------------------------
SAMPLES = [
    # Fast food
    ("My Zinger burger combo order #55021 never arrived and the app says delivered. I'm starving and want a refund now.", "Billing", "P2", "Frustrated"),
    ("Delivery driver left my meal outside in the rain for an hour, the fries were cold and soggy. Order #55034.", "Other", "P3", "Frustrated"),
    ("The mobile app crashes every time I try to apply the BOGO coupon at checkout.", "Bug report", "P3", "Neutral"),
    ("I was charged $24.50 twice for order #55102 but only received one meal. Please refund the duplicate.", "Billing", "P1", "Frustrated"),
    ("Loved the new spicy chicken wrap and delivery was super quick. Will it join the lunch menu permanently?", "Other", "P4", "Positive"),
    ("I can't log into my rewards account, it says my points balance is zero after the latest update.", "Account", "P2", "Frustrated"),
    ("Order #55190 had the regular bun instead of the allergy-safe one I requested. This is a safety issue!", "Other", "P1", "Frustrated"),
    ("How do I change the delivery address for my scheduled weekly lunch order?", "Account", "P4", "Neutral"),
    ("The in-app tracking map froze at 'preparing' for 40 minutes on order #55233, but the food arrived fine.", "Bug report", "P3", "Neutral"),
    ("Your promo code SUMMER20 was rejected even though it hasn't expired. Can you check?", "Bug report", "P3", "Neutral"),
    ("Please send an invoice for my catering order #55277 to our accounts team for the office party.", "Billing", "P4", "Neutral"),
    ("The cashier at the Main Street branch was rude and refused to honour my coupon. Very disappointed.", "Other", "P3", "Frustrated"),
    # E-commerce
    ("I returned my headphones two weeks ago (order #78211) and still haven't received my refund.", "Billing", "P2", "Frustrated"),
    ("The checkout page throws a 500 error whenever I pay with a saved card. I've tried three times.", "Bug report", "P1", "Frustrated"),
    ("Package for order #78305 shows delivered but nothing arrived. Please investigate.", "Other", "P2", "Frustrated"),
    ("Great service! Order #78340 arrived a day early and was packed beautifully.", "Other", "P4", "Positive"),
    ("I forgot my password and the reset email never arrives. Please help me get back into my account.", "Account", "P3", "Neutral"),
    ("Wrong size shipped for order #78402. How do I exchange it for a medium?", "Other", "P3", "Neutral"),
    ("The size filter on the shoes category shows no results, search seems broken on mobile Safari.", "Bug report", "P3", "Neutral"),
    ("Someone placed orders on my account that I did not make. Please lock the account immediately!", "Account", "P1", "Frustrated"),
    ("I was charged full price for order #78466 even though the sale banner showed 30% off.", "Billing", "P2", "Frustrated"),
    ("Can you tell me if the standing desk will be restocked this month?", "Other", "P4", "Neutral"),
    ("The gift card code from order #78512 says invalid when I apply it at checkout.", "Bug report", "P2", "Neutral"),
    ("Please delete my account and all my personal data under GDPR.", "Account", "P3", "Neutral"),
    # Fintech
    ("I was charged twice for my March subscription. Please refund one payment today, this is urgent. Order #10482", "Billing", "P1", "Frustrated"),
    ("My account got locked after a wrong PIN and now I can't pay rent that is due tomorrow.", "Account", "P1", "Frustrated"),
    ("The $1,200 transfer to my savings has been pending for five days with no update. Ref #90417.", "Billing", "P2", "Frustrated"),
    ("Transaction history won't load in the iOS app after the latest update, just a blank screen.", "Bug report", "P2", "Neutral"),
    ("Thanks for the quick help yesterday, my replacement card arrived. How do I activate it?", "Account", "P4", "Positive"),
    ("There is an $89 charge from a merchant I don't recognise on my card ending 4417. Is this fraud?", "Billing", "P1", "Frustrated"),
    ("Two-factor codes aren't arriving by SMS, so I can't sign in to approve my payment.", "Account", "P2", "Frustrated"),
    ("The currency converter showed a different rate than what I was charged on international transfer #90533.", "Billing", "P2", "Neutral"),
    ("Could you explain the difference between the Plus and Premium plans?", "Other", "P4", "Neutral"),
    ("The export to CSV button on the statements page does nothing when I click it.", "Bug report", "P3", "Neutral"),
    ("Love the new budgeting feature! Can I set weekly limits per category?", "Other", "P4", "Positive"),
]

_OPENERS = {
    "Frustrated": "I'm really sorry for the trouble this has caused.",
    "Neutral": "Thanks for reaching out.",
    "Positive": "Thank you for the kind words and for getting in touch.",
}
_ACTIONS = {
    "Billing": "We'll review the charges on your account and confirm any correction or refund in writing.",
    "Bug report": "Our engineers are reproducing the issue and will share a fix or workaround as soon as we have one.",
    "Account": "We'll verify your identity securely and restore the right access to your account.",
    "Other": "A specialist will review your message and reply with the details you need.",
}
_ETA = {"P1": "within 1 hour", "P2": "within 4 hours", "P3": "within 1 business day", "P4": "within 2 business days"}
_PRIORITY_LABEL = {"P1": "P1 (critical)", "P2": "P2 (high)", "P3": "P3 (medium)", "P4": "P4 (low)"}


def sample_reply(code, category, priority, sentiment, team):
    return (
        f"Hi there, {_OPENERS[sentiment]} I've logged this as ticket {code} and passed it to our {team} "
        f"as {_PRIORITY_LABEL[priority]}. {_ACTIONS[category]} You'll get an update {_ETA[priority]}.\n\nSupport Team"
    )


# --------------------------------------------------------------------------
# CSV parsing
# --------------------------------------------------------------------------
HEADER_NAMES = {"ticket", "text", "message", "description"}


def parse_csv_tickets(content: bytes) -> list:
    text = content.decode("utf-8-sig", errors="replace")
    rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    if not rows:
        return []
    header = [c.strip().lower() for c in rows[0]]
    col = next((i for i, name in enumerate(header) if name in HEADER_NAMES), None)
    if col is not None:
        body = rows[1:]
    else:
        body = rows
        width = max(len(r) for r in rows)
        # No known header: pick the column with the longest text on average.
        col = max(range(width), key=lambda i: sum(len(r[i]) for r in rows if i < len(r)))
        if len(rows[0]) == 1 and rows[0][0].strip().lower() in HEADER_NAMES | {"tickets", "messages"}:
            body = rows[1:]
    tickets = [r[col].strip() for r in body if col < len(r) and len(r[col].strip()) >= 3]
    return tickets[:MAX_CSV_ROWS]


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Ticket Triage Assistant", lifespan=lifespan)
STATIC_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def status():
    with db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    accuracy = None
    if EVAL_RESULTS_PATH.exists():
        try:
            accuracy = json.loads(EVAL_RESULTS_PATH.read_text()).get("overall_accuracy")
        except (ValueError, OSError):
            accuracy = None
    return {
        "api_key_configured": bool(os.environ.get("GROQ_API_KEY")),
        "model": MODEL_CHAIN[min(_model_idx, len(MODEL_CHAIN) - 1)],
        "total": total,
        "accuracy": accuracy,
    }


@app.post("/api/triage")
def triage(req: TriageRequest):
    text = req.text.strip()
    try:
        result = triage_text(text)
    except TriageError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    with db() as conn:
        return save_result(conn, text, result)


@app.post("/api/triage-csv")
def triage_csv(file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Please upload a .csv file.")
    tickets = parse_csv_tickets(file.file.read())
    if not tickets:
        raise HTTPException(status_code=400, detail="No tickets found. Use a column named ticket, text, message or description, or a single-column CSV.")
    try:
        get_client()
    except TriageError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    def run(text):
        try:
            return triage_text(text), None
        except TriageError as exc:
            return None, str(exc)

    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = list(pool.map(run, tickets))

    results, errors = [], []
    with db() as conn:
        for text, (result, error) in zip(tickets, outcomes):
            if result is not None:
                results.append(save_result(conn, text, result))
            else:
                errors.append({"text": text[:120], "error": error})
    if not results:
        raise HTTPException(status_code=502, detail=errors[0]["error"])
    return {"processed": len(results), "failed": len(errors), "results": results, "errors": errors}


@app.get("/api/tickets")
def list_tickets(
    category: Optional[str] = Query(None),
    priority: Optional[str] = Query(None),
    sentiment: Optional[str] = Query(None),
    team: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
):
    clauses, params = [], []
    for column, value in (("category", category), ("priority", priority), ("sentiment", sentiment), ("team", team)):
        if value:
            clauses.append(f"{column} = ?")
            params.append(value)
    if search and search.strip():
        like = f"%{search.strip()}%"
        clauses.append("(raw_text LIKE ? OR ticket_code LIKE ? OR reply LIKE ?)")
        params.extend([like, like, like])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db() as conn:
        rows = conn.execute(f"SELECT * FROM tickets {where} ORDER BY created_at DESC, id DESC", params).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/stats")
def stats():
    with db() as conn:
        cat = {r["category"]: r["n"] for r in conn.execute("SELECT category, COUNT(*) AS n FROM tickets GROUP BY category")}
        pri = {r["priority"]: r["n"] for r in conn.execute("SELECT priority, COUNT(*) AS n FROM tickets GROUP BY priority")}
        total = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    return {
        "category": {c: cat.get(c, 0) for c in CATEGORIES},
        "priority": {p: pri.get(p, 0) for p in PRIORITIES},
        "total": total,
    }


@app.post("/api/load-samples")
def load_samples():
    inserted = 0
    with db() as conn:
        for text, category, priority, sentiment in SAMPLES:
            exists = conn.execute("SELECT 1 FROM tickets WHERE raw_text = ?", (text,)).fetchone()
            if exists:
                continue
            team = TEAM_BY_CATEGORY[category]
            code = make_code(conn, text)
            reply = sample_reply(code, category, priority, sentiment, team)
            insert_ticket(conn, text, code, category, priority, sentiment, team, reply)
            inserted += 1
    return {"inserted": inserted, "already_loaded": len(SAMPLES) - inserted, "total_samples": len(SAMPLES)}


@app.put("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: int, body: ReplyUpdate):
    with db() as conn:
        cur = conn.execute("UPDATE tickets SET reply = ? WHERE id = ?", (body.reply.strip(), ticket_id))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        return dict(conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone())
