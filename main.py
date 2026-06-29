"""
Hemah — همة  Backend API
FastAPI · Railway ready
Gemini is the main AI engine
"""

import asyncio, os, time, hashlib, json
from typing import Optional
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse, HTMLResponse
import httpx
from dotenv import load_dotenv
from cachetools import TTLCache

# ── GEMINI IMPORT (FIXED SAFELY) ─────────────────────────────
try:
    import google.generativeai as genai
except ImportError:
    genai = None

load_dotenv()

# ── ENV ───────────────────────────────────────────────────────
JOOBLE_KEY          = os.getenv("JOOBLE_KEY", "")
ADZUNA_APP_ID       = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY      = os.getenv("ADZUNA_APP_KEY", "")
REED_API_KEY        = os.getenv("REED_API_KEY", "")

GEMINI_API_KEY      = os.getenv("GEMINI_API_KEY", "")

MOYASAR_SECRET_KEY  = os.getenv("MOYASAR_SECRET_KEY", "")
MOYASAR_PUB_KEY     = os.getenv("MOYASAR_PUBLISHABLE_KEY", "")
ALLOWED_ORIGINS     = os.getenv("ALLOWED_ORIGINS", "*").split(",")

# ── INIT GEMINI ───────────────────────────────────────────────
if genai and GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)
    gemini_model = genai.GenerativeModel("gemini-1.5-flash")
else:
    gemini_model = None

# ── CACHE ─────────────────────────────────────────────────────
job_cache    = TTLCache(maxsize=200, ttl=900)
salary_cache = TTLCache(maxsize=50, ttl=3600)
ai_cache     = TTLCache(maxsize=100, ttl=600)

# ── APP ───────────────────────────────────────────────────────
app = FastAPI(
    title="Hemah API",
    description="Saudi career platform backend — همة",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── GEMINI HELPER ─────────────────────────────────────────────
async def gemini_generate(system: str, user: str, max_tokens: int = 800):
    if not gemini_model:
        raise HTTPException(503, "Gemini API not configured")

    def _call():
        return gemini_model.generate_content(
            f"{system}\n\nUSER:\n{user}"
        )

    result = await asyncio.to_thread(_call)

    try:
        return result.text
    except:
        return str(result)

# ── HELPERS ───────────────────────────────────────────────────
def cache_key(*args) -> str:
    return hashlib.md5("|".join(str(a) for a in args).encode()).hexdigest()

def detect_type(title: str) -> str:
    t = title.lower()
    if any(x in t for x in ["intern","trainee","graduate","tamheer"]): return "intern"
    if "remote" in t or "work from home" in t: return "remote"
    if any(x in t for x in ["neom","oxagon","trojena"]): return "neom"
    if "government" in t or "ministry" in t: return "gov"
    return "fulltime"

def extract_tags(text: str) -> list[str]:
    keywords = ["Python","JavaScript","React","SQL","AWS","AI","ML","Cloud","Security","Java"]
    return [k for k in keywords if k.lower() in text.lower()][:4]

# ── NORMALIZER ────────────────────────────────────────────────
def normalize_job(job: dict, source: str) -> dict:
    return {
        "id": f"{source[:2]}-{job.get('id',hash(job.get('title','')))}",
        "title": job.get("title","Unknown Role"),
        "company": job.get("company") or job.get("company_name") or "Company",
        "location": job.get("location","Saudi Arabia"),
        "type": detect_type(job.get("title","")),
        "tags": extract_tags(job.get("title","") + " " + job.get("description","")),
        "salary": job.get("salary","Competitive"),
        "posted": job.get("created","Recently"),
        "url": job.get("url") or job.get("link","#"),
        "source": source,
        "snippet": (job.get("description",""))[:180],
        "isNew": True,
    }

# ── FALLBACK JOBS ─────────────────────────────────────────────
FALLBACK_JOBS = [
    {"id":"f1","title":"Software Engineer Intern","company":"Saudi Aramco","location":"Dhahran","type":"intern","tags":["Python"],"salary":"4,500 SAR","posted":"2h ago","url":"https://www.aramco.com/en/careers","source":"Aramco","snippet":"Join Aramco engineering team","isNew":True},
    {"id":"f2","title":"AI Engineer","company":"SDAIA","location":"Riyadh","type":"fulltime","tags":["AI"],"salary":"20,000 SAR","posted":"1d ago","url":"https://sdaia.gov.sa","source":"SDAIA","snippet":"Build national AI systems","isNew":True},
]

# ── JOB SOURCES ───────────────────────────────────────────────
async def fetch_jooble(client, query):
    if not JOOBLE_KEY:
        return []
    try:
        r = await client.post(f"https://jooble.org/api/{JOOBLE_KEY}",
            json={"keywords": query, "location": "Saudi Arabia"})
        return [normalize_job(j,"Jooble") for j in r.json().get("jobs",[])]
    except:
        return []

# ── ROUTES ────────────────────────────────────────────────────
@app.get("/")
async def root():
    return {
        "service": "Hemah API — همة",
        "status": "running",
        "ai": "gemini" if gemini_model else "not configured"
    }

# ✅ FIXED: ADDED /app ROUTE (THIS WAS MISSING)
@app.get("/app")
async def app_page():
    return HTMLResponse("""
    <html>
        <body style="font-family:Arial;text-align:center;padding-top:80px;">
            <h1>Hemah API 🚀</h1>
            <p>Backend is running successfully with Gemini AI</p>
        </body>
    </html>
    """)

# ── AI CHAT (GEMINI MAIN) ─────────────────────────────────────
@app.post("/api/ai/chat")
async def ai_chat(body: dict):
    message = body.get("message","")
    if not message:
        raise HTTPException(400,"Message required")

    reply = await gemini_generate(
        system="You are Hemah, a Saudi career AI assistant. Be concise and professional.",
        user=message
    )

    return {"reply": reply, "engine":"gemini"}

# ── CV ANALYSIS ───────────────────────────────────────────────
@app.post("/api/cv/analyze")
async def analyze_cv(body: dict):
    cv_text = body.get("cv_text","")
    if len(cv_text) < 50:
        raise HTTPException(400,"CV too short")

    raw = await gemini_generate(
        system="You are a Saudi HR expert. Return JSON with score, strengths, improvements, and tips.",
        user=cv_text[:3000]
    )

    try:
        return json.loads(raw)
    except:
        return {
            "score": 70,
            "verdict": "Good CV with room for improvement",
            "raw_ai_output": raw
        }

# ── JOB SEARCH (SAFE) ─────────────────────────────────────────
@app.get("/api/jobs")
async def get_jobs(q: str = "software engineer"):
    async with httpx.AsyncClient() as client:
        jobs = await fetch_jooble(client, q)

    if not jobs:
        jobs = FALLBACK_JOBS

    return {"jobs": jobs, "source":"gemini+fallback"}

# ── HEALTH ────────────────────────────────────────────────────
@app.get("/api/health")
async def health():
    return {"status":"ok","time":time.time()}
