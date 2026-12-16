# Ava Motors: voice car-sales assistant

Talk or type to Ava, an AI sales assistant that searches, compares and shows cars on the page while you chat.
FastAPI + SQLite backend, Next.js frontend, OpenAI Realtime voice. "Ava Motors" is a fictional retailer.

## You need

- Git, Python 3.12+, Node.js 22+
- An [OpenAI API key](https://platform.openai.com/api-keys) (voice and chat; usage is billed)
- A [Mistral API key](https://console.mistral.ai/api-keys) (search embeddings and safety checks)

## 1. Fork and clone

Click **Fork** on GitHub, then:

```bash
git clone https://github.com/KirtiPriya07/carsale
cd carsale
```

## 2. Configure

```bash
cp .env.example .env        # works in PowerShell too
```

Fill in these four values in `.env`:

| Variable | Value |
|---|---|
| `OPENAI_API_KEY` | your OpenAI key |
| `MISTRAL_API_KEY` | your Mistral key |
| `SESSION_SIGNING_SECRET` | a random string (see step 3) |
| `ADMIN_TOKEN` | a second random string (see step 3) |

## 3. Create the admin token

The admin token is the password for the dashboard. You generate it yourself. Run this **twice**: once for
`ADMIN_TOKEN` and once for `SESSION_SIGNING_SECRET`.

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Paste it into `.env`:

```
ADMIN_TOKEN=<generated string>
```

After the backend is running (step 4), open <http://127.0.0.1:8010/admin> and sign in with the token as the
password (any username). There you can read transcripts, callback requests, usage and cost, and security events.

- Restart the backend after changing the token.
- If `ADMIN_TOKEN` is empty, admin login is disabled.
- Never commit `.env`.

## 4. Start the backend (terminal 1)

Windows (PowerShell):

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
```

macOS / Linux:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
```

Then, on either:

```bash
pip install -e .
alembic upgrade head        # creates the SQLite database
python scripts/seed.py      # loads 242 cars
python -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```

Check <http://127.0.0.1:8010/readyz>.

## 5. Start the frontend (terminal 2, from the repo root)

```bash
cd frontend
npm ci
npm run dev
```

Open <http://localhost:3000>. Use exactly this address: other origins are rejected unless you add them to
`FRONTEND_ORIGINS`.

## 6. Your first conversation

Click **Talk to Ava** and allow the microphone. To type instead, use the search bar or the assistant panel.

Ava greets you, says it is an AI and asks your name. Then try these in order:

| You say | What happens |
|---|---|
| "Hi, I'm Sam." | Ava uses your name |
| "I need a family SUV under twenty-five thousand pounds." | The cars and filters on screen update |
| "Actually, make it petrol." | Only the fuel filter changes |
| "Compare the first two." | A side-by-side comparison opens |
| "Show me inside the second one." | The photo gallery opens |
| "Save that one to my favourites." | It is added to your shortlist |
| "I'll take it. Can someone call me?" | An illustrative finance example and a callback form |

Callback requests then appear in the admin dashboard.

## Tests and evals

```bash
cd backend && pip install -e ".[dev]" && pytest      # needs the database from step 4
cd frontend && npm test                              # unit tests
cd frontend && npx playwright install chromium && npx playwright test   # browser journeys; needs both servers running
```

The browser journeys read `ADMIN_TOKEN` from the environment. Agent evals (golden set, red team, spoken cases,
guard accuracy) call the real APIs and cost money: see [evals/README.md](evals/README.md), with results in
[evals/RESULTS.md](evals/RESULTS.md).

## Troubleshooting

| Problem | Fix |
|---|---|
| Voice does not start | Check `OPENAI_API_KEY`, allow the microphone, or type instead |
| Page loads but shows no cars | Make sure the backend is on port 8010 and `python scripts/seed.py` has run |
| Chat replies but the screen never changes | The address in your browser must match `FRONTEND_ORIGINS` |
| PowerShell blocks `Activate.ps1` | Run `Set-ExecutionPolicy -Scope Process RemoteSigned`, then activate again |
| "Daily budget" or session limit reached | Raise `DAILY_BUDGET_USD` or `SESSION_BUDGET_USD` in `.env` and restart |

All other settings are documented in [.env.example](.env.example).
