# Hemah — همة · Deployment Guide

## What you have
```
hemah-backend/
├── main.py          ← FastAPI backend (all API keys live here)
├── index.html       ← Frontend (calls the backend, no keys exposed)
├── requirements.txt
├── railway.toml
├── Procfile
└── .env.example
```

## Step 1 — Get your API keys (15 minutes)

| Service | What it does | Where to get it | Cost |
|---------|-------------|-----------------|------|
| **Anthropic** | CV analysis, AI chat, AI job search | console.anthropic.com | Pay per token |
| **Jooble** | Live job feed, best Saudi coverage | jooble.org/api/about | Free tier |
| **Adzuna** | Live job feed, 250 req/day free | developer.adzuna.com | Free tier |
| **Reed** | Live job feed, international companies | reed.co.uk/developers | Free |
| **Moyasar** | Saudi payment (Mada, Apple Pay, STC Pay) | moyasar.com | % per transaction |

## Step 2 — Deploy backend to Railway (5 minutes)

```bash
# Install Railway CLI
npm install -g @railway/cli

# Login
railway login

# Create project and deploy
cd hemah-backend
railway init
railway up

# Set environment variables in Railway dashboard:
# Settings → Variables → Add each one from .env.example
```

After deploy, Railway gives you a URL like:
`https://hemah-backend-production.up.railway.app`

## Step 3 — Update frontend with your Railway URL

In `index.html`, find this line (around line 560):
```js
: 'https://hemah-backend.up.railway.app'  // ← replace with your Railway URL
```
Replace with your actual Railway URL.

Also set your Moyasar publishable key:
```js
const MOYASAR_PUB_KEY = 'pk_live_YOUR_KEY_HERE';
```

## Step 4 — Deploy frontend

Option A — Serve from Railway (simplest):
Add this to main.py (already structured for it):
```python
from fastapi.staticfiles import StaticFiles
app.mount("/", StaticFiles(directory=".", html=True), name="static")
```

Option B — Vercel (fastest CDN):
```bash
npm install -g vercel
vercel --prod
```

Option C — Just open index.html locally to test.

## Step 5 — Test everything

```bash
# Health check
curl https://your-railway-url.up.railway.app/api/health

# Check which APIs are connected
curl https://your-railway-url.up.railway.app/

# Test job fetch
curl "https://your-railway-url.up.railway.app/api/jobs?q=software+engineer+saudi"

# Test AI search
curl -X POST https://your-railway-url.up.railway.app/api/ai/jobs \
  -H "Content-Type: application/json" \
  -d '{"query":"Python intern Riyadh","prefs":{}}'
```

## Local development

```bash
pip install -r requirements.txt
cp .env.example .env
# Fill in your keys in .env
uvicorn main:app --reload --port 8000
# Open index.html in browser
```

## How it works

```
Browser (index.html)
    │
    ├─ GET /api/jobs?q=...          ← backend fetches Jooble + Adzuna + Reed in parallel
    ├─ POST /api/ai/jobs             ← Claude interprets query, fetches jobs, returns interpretation
    ├─ POST /api/cv/analyze          ← Claude analyzes CV with Saudi HR context
    ├─ POST /api/ai/chat             ← Claude chat with live job search capability
    ├─ POST /api/payment/initiate    ← Creates Moyasar payment intent
    └─ GET /api/payment/verify/{id}  ← Confirms payment before unlocking

FastAPI (Railway)
    │
    ├─ Jooble API  (best Saudi job coverage)
    ├─ Adzuna API  (international companies in KSA)
    ├─ Reed API    (additional listings)
    ├─ Anthropic   (Claude for all AI features)
    └─ Moyasar     (Mada, Apple Pay, STC Pay, Visa/MC)
```

API keys never leave the Railway server. Frontend only hits your own backend.
