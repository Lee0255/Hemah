"""
Hemah — همة  Backend API
FastAPI · Deploys to Railway
All third-party keys stay server-side. Frontend never sees them.
"""

import asyncio, os, time, hashlib, json, secrets
from typing import Optional
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
from dotenv import load_dotenv
from cachetools import TTLCache
import anthropic

load_dotenv()

# ── ENV VARS (set in Railway dashboard) ──────────────────────────────────────
JOOBLE_KEY          = os.getenv("JOOBLE_KEY", "")
ADZUNA_APP_ID       = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY      = os.getenv("ADZUNA_APP_KEY", "")
REED_API_KEY        = os.getenv("REED_API_KEY", "")
ANTHROPIC_API_KEY   = os.getenv("ANTHROPIC_API_KEY", "")
MOYASAR_SECRET_KEY  = os.getenv("MOYASAR_SECRET_KEY", "")
MOYASAR_PUB_KEY     = os.getenv("MOYASAR_PUBLISHABLE_KEY", "")
ALLOWED_ORIGINS     = os.getenv("ALLOWED_ORIGINS", "*").split(",")

# ── CACHE (TTL = 15 min for jobs, 1 hr for salaries) ─────────────────────────
job_cache    = TTLCache(maxsize=200, ttl=900)
salary_cache = TTLCache(maxsize=50,  ttl=3600)
ai_cache     = TTLCache(maxsize=100, ttl=600)
users_db     = {}  # Simple in-memory user store (use real DB in production)
sessions     = {}  # Simple session store

# ── APP ────────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Hemah API",
    description="Saudi career platform backend — همة",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET","POST","OPTIONS"],
    allow_headers=["*"],
)

claude = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY) if ANTHROPIC_API_KEY else None

# ── HELPERS ────────────────────────────────────────────────────────────────────
def cache_key(*args) -> str:
    return hashlib.md5("|".join(str(a) for a in args).encode()).hexdigest()

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()

def detect_type(title: str) -> str:
    t = title.lower()
    if any(x in t for x in ["intern","trainee","graduate program","tamheer"]): return "intern"
    if any(x in t for x in ["remote","work from home","virtual"]): return "remote"
    if any(x in t for x in ["neom","oxagon","sindalah","trojena"]): return "neom"
    if any(x in t for x in ["ministry","government","وزارة","municipal"]): return "gov"
    return "fulltime"

def extract_tags(text: str) -> list[str]:
    keywords = [
        "Python","JavaScript","React","SQL","AWS","Azure","GCP","Figma",
        "Java","C++","Machine Learning","Data","Cloud","Security","AI",
        "NLP","DevOps","Node.js","TypeScript","Power BI","Tableau",
        "SAP","Oracle","Cybersecurity","Blockchain","IOT"
    ]
    return [k for k in keywords if k.lower() in text.lower()][:4]

def normalize_job(job: dict, source: str) -> dict:
    """Normalize any job source into Hemah's unified schema."""
    return {
        "id":       f"{source[:2]}-{job.get('id',hash(job.get('title','')))}" ,
        "title":    job.get("title","Unknown Role"),
        "company":  job.get("company") or job.get("company_name") or "Company",
        "location": job.get("location","Saudi Arabia"),
        "type":     detect_type(job.get("title","")),
        "tags":     extract_tags(job.get("title","") + " " + job.get("description","") + " " + job.get("snippet","")),
        "salary":   job.get("salary") or job.get("salary_range","Competitive"),
        "posted":   job.get("updated") or job.get("created","Recently"),
        "url":      job.get("link") or job.get("redirect_url") or job.get("url","#"),
        "source":   source,
        "snippet":  (job.get("snippet") or job.get("description",""))[:180],
        "isNew":    True,
    }

# ── FALLBACK JOBS (always shown, Saudi-curated) ───────────────────────────────
FALLBACK_JOBS = [
    {"id":"f1","title":"Software Engineer Intern","company":"Saudi Aramco","location":"Dhahran","type":"intern","tags":["Python","SQL"],"salary":"4,500 SAR/mo","posted":"2h ago","url":"https://www.aramco.com/en/careers","source":"Aramco Careers","snippet":"Join the world's largest energy company as a software engineering intern.","isNew":True},
    {"id":"f2","title":"AI / ML Engineer","company":"SDAIA","location":"Riyadh","type":"fulltime","tags":["Machine Learning","Python","AI"],"salary":"18,000–25,000 SAR","posted":"5h ago","url":"https://sdaia.gov.sa","source":"SDAIA","snippet":"Build national AI infrastructure aligned with Vision 2030 goals.","isNew":True},
    {"id":"f3","title":"Frontend Developer","company":"STC","location":"Riyadh · Remote","type":"remote","tags":["React","TypeScript"],"salary":"12,000–16,000 SAR","posted":"1d ago","url":"https://www.stc.com.sa/wps/wcm/connect/english/stc/careers","source":"STC Careers","snippet":"Build consumer-facing digital experiences for Saudi's largest telecom.","isNew":False},
    {"id":"f4","title":"Digital Experience Designer","company":"NEOM","location":"Tabuk","type":"neom","tags":["UI/UX","Figma"],"salary":"22,000–30,000 SAR","posted":"2d ago","url":"https://www.neom.com/en-us/careers","source":"NEOM","snippet":"Shape the digital identity of the world's most ambitious city project.","isNew":False},
    {"id":"f5","title":"Cybersecurity Analyst","company":"Elm Company","location":"Riyadh","type":"fulltime","tags":["Security","HRDF"],"salary":"15,000–20,000 SAR","posted":"3d ago","url":"https://www.elm.sa","source":"Elm","snippet":"Protect critical national digital infrastructure for Saudi government.","isNew":False},
]

# ── JOB SOURCES ────────────────────────────────────────────────────────────────

async def fetch_jooble(client: httpx.AsyncClient, query: str, location: str = "Saudi Arabia") -> list[dict]:
    if not JOOBLE_KEY:
        return []
    try:
        r = await client.post(
            f"https://jooble.org/api/{JOOBLE_KEY}",
            json={"keywords": query, "location": location, "page": 1, "resultsOnPage": 10},
            timeout=8.0
        )
        data = r.json()
        return [normalize_job(j, "Jooble") for j in data.get("jobs", [])]
    except Exception as e:
        print(f"Jooble error: {e}")
        return []

# ── AUTH ROUTES ────────────────────────────────────────────────────────────────

@app.post("/signup")
async def signup(body: dict):
    """Create a new user account."""
    name = body.get("name", "").strip()
    email = body.get("email", "").strip().lower()
    password = body.get("password", "").strip()
    
    if not name or not email or not password:
        raise HTTPException(400, "Name, email, and password required")
    
    if len(password) < 6:
        raise HTTPException(400, "Password must be at least 6 characters")
    
    if email in users_db:
        raise HTTPException(409, "Email already registered")
    
    # Store user (in production, use a real database)
    users_db[email] = {
        "name": name,
        "email": email,
        "password_hash": hash_password(password),
        "created_at": time.time(),
        "paid": False
    }
    
    return {
        "success": True,
        "message": "Account created successfully",
        "user": {
            "name": name,
            "email": email
        }
    }

@app.post("/signin")
async def signin(body: dict):
    """Sign in with email and password."""
    email = body.get("email", "").strip().lower()
    password = body.get("password", "").strip()
    
    if not email or not password:
        raise HTTPException(400, "Email and password required")
    
    if email not in users_db:
        raise HTTPException(401, "Invalid email or password")
    
    user = users_db[email]
    if user["password_hash"] != hash_password(password):
        raise HTTPException(401, "Invalid email or password")
    
    # Create session token
    token = secrets.token_urlsafe(32)
    sessions[token] = {
        "email": email,
        "created_at": time.time(),
        "expires_at": time.time() + 86400 * 7  # 7 days
    }
    
    return {
        "success": True,
        "message": "Signed in successfully",
        "token": token,
        "user": {
            "name": user["name"],
            "email": user["email"],
            "paid": user["paid"]
        }
    }

@app.post("/verify-token")
async def verify_token(body: dict):
    """Verify if a session token is valid."""
    token = body.get("token", "").strip()
    
    if not token or token not in sessions:
        raise HTTPException(401, "Invalid or expired token")
    
    session = sessions[token]
    if session["expires_at"] < time.time():
        del sessions[token]
        raise HTTPException(401, "Token expired")
    
    user = users_db.get(session["email"])
    if not user:
        raise HTTPException(401, "User not found")
    
    return {
        "valid": True,
        "user": {
            "name": user["name"],
            "email": user["email"],
            "paid": user["paid"]
        }
    }

# ── ROUTES ─────────────────────────────────────────────────────────────────────

@app.get("/")
async def root():
    return {
        "service": "Hemah API — همة",
        "version": "1.0.0",
        "status": "running",
        "sources_configured": {
            "jooble":   bool(JOOBLE_KEY),
            "claude":   bool(ANTHROPIC_API_KEY),
            "moyasar":  bool(MOYASAR_SECRET_KEY),
        }
    }

@app.get("/api/jobs")
async def get_jobs(
    q: str = Query(default="jobs saudi arabia tech", description="Search query"),
    type: Optional[str] = Query(default=None, description="intern|fulltime|remote|neom|gov"),
    city: Optional[str] = Query(default=None),
    limit: int = Query(default=20, le=50)
):
    """
    Fetch jobs from all configured sources in parallel.
    Falls back to curated jobs if no API keys configured.
    Results are cached 15 minutes per query.
    """
    ck = cache_key(q, type, city, limit)
    if ck in job_cache:
        cached = job_cache[ck]
        cached["cached"] = True
        return cached

    search_query = f"{q} {city or 'Saudi Arabia'}"

    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            fetch_jooble(client, search_query),
            return_exceptions=True
        )

    live_jobs = []
    sources_status = {}

    if isinstance(results[0], list):
        live_jobs.extend(results[0])
        sources_status["jooble"] = f"{len(results[0])} jobs"
    else:
        sources_status["jooble"] = "error"

    # Merge: live jobs first, then fallback (deduped by title+company)
    seen = set()
    merged = []
    for job in live_jobs + FALLBACK_JOBS:
        dedup_key = f"{job['title'].lower()}|{job['company'].lower()}"
        if dedup_key not in seen:
            seen.add(dedup_key)
            merged.append(job)

    # Filter by type
    if type and type != "all":
        merged = [j for j in merged if j.get("type") == type]

    # Filter by city
    if city:
        merged = [j for j in merged if city.lower() in j.get("location","").lower()] or merged

    merged = merged[:limit]

    response = {
        "jobs": merged,
        "total": len(merged),
        "sources": sources_status,
        "cached": False,
        "live_count": len(live_jobs),
        "fallback_count": len(FALLBACK_JOBS),
        "query": q
    }

    job_cache[ck] = response
    return response

@app.post("/api/payment/initiate")
async def initiate_payment(body: dict):
    """
    Create a Moyasar payment intent.
    Returns payment URL for redirect or token for JS SDK.
    """
    method = body.get("method","mada")
    amount = 3900  # 39 SAR in halalas

    if not MOYASAR_SECRET_KEY:
        raise HTTPException(503, "Payment not configured")

    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://api.moyasar.com/v1/payments",
                auth=(MOYASAR_SECRET_KEY, ""),
                json={
                    "amount": amount,
                    "currency": "SAR",
                    "description": "Hemah Full Access — همة",
                    "source": {
                        "type": method,
                        "name": body.get("name","Hemah User"),
                        "number": body.get("card_number",""),
                        "month": body.get("month",""),
                        "year": body.get("year",""),
                        "cvc": body.get("cvc",""),
                    },
                    "callback_url": body.get("callback_url","https://hemah.site/payment-result"),
                    "metadata": {"product":"hemah_lifetime"}
                },
                timeout=10.0
            )
        result = r.json()
        return {
            "payment_id": result.get("id"),
            "status": result.get("status"),
            "amount": amount,
            "url": result.get("source",{}).get("transaction_url"),
            "message": result.get("message","Payment initiated")
        }
    except Exception as e:
        raise HTTPException(500, f"Payment error: {str(e)}")

@app.get("/api/payment/verify/{payment_id}")
async def verify_payment(payment_id: str):
    """Verify payment status with Moyasar."""
    if not MOYASAR_SECRET_KEY:
        raise HTTPException(503, "Payment not configured")
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(
                f"https://api.moyasar.com/v1/payments/{payment_id}",
                auth=(MOYASAR_SECRET_KEY, ""),
                timeout=8.0
            )
        data = r.json()
        return {
            "payment_id": payment_id,
            "status": data.get("status"),
            "paid": data.get("status") == "paid",
            "amount": data.get("amount"),
            "currency": data.get("currency")
        }
    except Exception as e:
        raise HTTPException(500, str(e))

@app.get("/api/salaries")
async def get_salaries(sector: Optional[str] = None):
    """Saudi market salary benchmarks — 2025 data."""
    data = [
        {"role":"Software Engineer","sector":"tech","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–35,000","demand":90,"currency":"SAR/mo"},
        {"role":"AI / ML Engineer","sector":"tech","entry":"14,000–18,000","mid":"20,000–28,000","senior":"30,000–45,000","demand":95,"currency":"SAR/mo"},
        {"role":"Cybersecurity Analyst","sector":"tech","entry":"12,000–16,000","mid":"18,000–24,000","senior":"26,000–38,000","demand":88,"currency":"SAR/mo"},
        {"role":"Cloud Engineer","sector":"tech","entry":"13,000–17,000","mid":"19,000–25,000","senior":"27,000–40,000","demand":85,"currency":"SAR/mo"},
        {"role":"Product Manager","sector":"tech","entry":"14,000–18,000","mid":"20,000–28,000","senior":"28,000–42,000","demand":80,"currency":"SAR/mo"},
    ]
    
    if sector:
        data = [d for d in data if d["sector"] == sector]
    
    return {"salaries": data}

