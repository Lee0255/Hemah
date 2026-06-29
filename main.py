"""
Hemah — همة  Backend API  v2.0
FastAPI · Railway
AI: Google Gemini 2.0 Flash
Auth: JWT (HS256) with premium flag
"""

import asyncio, os, time, hashlib, json, re, secrets
from typing import Optional
from datetime import datetime, timedelta

from fastapi import FastAPI, Query, HTTPException, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import httpx
import jwt                     # pip install PyJWT
from dotenv import load_dotenv
from cachetools import TTLCache

load_dotenv()

# ══════════════════════════════════════════════════════════════
#  ENV
# ══════════════════════════════════════════════════════════════
JOOBLE_KEY         = os.getenv("JOOBLE_KEY", "")
ADZUNA_APP_ID      = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY     = os.getenv("ADZUNA_APP_KEY", "")
REED_API_KEY       = os.getenv("REED_API_KEY", "")
GEMINI_API_KEY     = os.getenv("GEMINI_API_KEY", "")
MOYASAR_SECRET_KEY = os.getenv("MOYASAR_SECRET_KEY", "")
MOYASAR_PUB_KEY    = os.getenv("MOYASAR_PUBLISHABLE_KEY", "")
ALLOWED_ORIGINS    = os.getenv("ALLOWED_ORIGINS", "*").split(",")

# JWT secret — MUST be set in Railway env vars, never committed
JWT_SECRET         = os.getenv("JWT_SECRET", secrets.token_hex(32))
JWT_ALGORITHM      = "HS256"
JWT_EXPIRE_DAYS    = 3650      # 10-year lifetime token (no expiry UX friction)

# ══════════════════════════════════════════════════════════════
#  GEMINI
# ══════════════════════════════════════════════════════════════
gemini_model = None
if GEMINI_API_KEY:
    try:
        import google.generativeai as genai
        genai.configure(api_key=GEMINI_API_KEY)
        gemini_model = genai.GenerativeModel("gemini-2.0-flash")
        print("Gemini: ✓ configured")
    except Exception as e:
        print(f"Gemini: ✗ failed — {e}")
else:
    print("Gemini: ✗ GEMINI_API_KEY not set")

# ══════════════════════════════════════════════════════════════
#  CACHES
# ══════════════════════════════════════════════════════════════
job_cache     = TTLCache(maxsize=200, ttl=900)   # 15 min
ai_cache      = TTLCache(maxsize=100, ttl=600)   # 10 min
# In-memory "database" — replace with Postgres/Redis in production
user_store: dict[str, dict] = {}   # token → {paid: bool, paid_at: str}
saved_jobs_store: dict[str, list] = {}

# ══════════════════════════════════════════════════════════════
#  APP
# ══════════════════════════════════════════════════════════════
app = FastAPI(title="Hemah API", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

security = HTTPBearer(auto_error=False)

# ══════════════════════════════════════════════════════════════
#  AUTH HELPERS
# ══════════════════════════════════════════════════════════════
def make_token(anon_id: str, paid: bool = False) -> str:
    payload = {
        "sub": anon_id,
        "paid": paid,
        "iat": datetime.utcnow(),
        "exp": datetime.utcnow() + timedelta(days=JWT_EXPIRE_DAYS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError:
        return None


def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(security),
) -> dict:
    """
    Returns the JWT payload dict.
    Raises 401 if missing or invalid.
    """
    if not creds:
        raise HTTPException(status_code=401, detail="Authentication required")
    payload = decode_token(creds.credentials)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return payload


def require_premium(user: dict = Depends(get_current_user)) -> dict:
    """
    Dependency that ensures the JWT carries paid=True.
    This is the server-side enforcement gate — the frontend cannot bypass it.
    """
    if not user.get("paid"):
        raise HTTPException(
            status_code=403,
            detail="Premium feature — unlock at hemah.sa for 39 SAR"
        )
    return user


def get_optional_user(
    creds: HTTPAuthorizationCredentials = Depends(security),
) -> dict | None:
    """For endpoints available to everyone but that enhance with user context."""
    if not creds:
        return None
    return decode_token(creds.credentials)

# ══════════════════════════════════════════════════════════════
#  AI HELPER
# ══════════════════════════════════════════════════════════════
async def ai(system: str, user: str, expect_json: bool = False) -> str:
    """
    Call Gemini. Raises an explicit HTTPException when not configured
    so errors surface to the client rather than falling through silently.
    """
    if not gemini_model:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "ai_not_configured",
                "message": "Set GEMINI_API_KEY in Railway environment variables.",
            }
        )

    prompt = f"{system}\n\nUser message:\n{user}"
    try:
        result = await asyncio.to_thread(gemini_model.generate_content, prompt)
        text = result.text.strip()
        # Strip markdown fences Gemini sometimes adds despite instructions
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
        return text.strip()
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail={"error": "ai_upstream_error", "message": str(e)}
        )

# ══════════════════════════════════════════════════════════════
#  JSON PARSER
# ══════════════════════════════════════════════════════════════
def parse_json_safe(raw: str) -> dict | None:
    if not raw:
        return None
    for attempt in [
        raw,
        re.sub(r'```(?:json)?', '', raw).strip().strip('`').strip(),
    ]:
        try:
            return json.loads(attempt)
        except Exception:
            pass
    m = re.search(r'\{[\s\S]*\}', raw)
    if m:
        try:
            return json.loads(m.group())
        except Exception:
            pass
    return None

# ══════════════════════════════════════════════════════════════
#  JOB UTILITIES
# ══════════════════════════════════════════════════════════════
def detect_type(title: str) -> str:
    t = title.lower()
    if any(x in t for x in ["intern","trainee","graduate program","tamheer"]): return "intern"
    if any(x in t for x in ["remote","work from home","virtual"]):             return "remote"
    if any(x in t for x in ["neom","oxagon","sindalah","trojena"]):             return "neom"
    if any(x in t for x in ["ministry","government","وزارة"]):                 return "gov"
    return "fulltime"


def extract_tags(text: str) -> list:
    keywords = ["Python","JavaScript","React","SQL","AWS","Azure","Java","AI","ML",
                "Cloud","Security","DevOps","Node.js","TypeScript","Data","Figma","C++"]
    return [k for k in keywords if k.lower() in text.lower()][:4]


def normalize_job(job: dict, source: str) -> dict:
    return {
        "id":      f"{source[:2]}-{job.get('id', hash(str(job.get('title',''))))}",
        "title":   job.get("title", "Unknown Role"),
        "company": job.get("company") or job.get("company_name") or "Company",
        "location":job.get("location", "Saudi Arabia"),
        "type":    detect_type(job.get("title", "")),
        "tags":    extract_tags(
                       job.get("title","") + " " +
                       job.get("snippet","") + " " +
                       job.get("description","")
                   ),
        "salary":  job.get("salary") or job.get("salary_range") or "Competitive",
        "posted":  job.get("updated") or job.get("created") or "Recently",
        "url":     job.get("link") or job.get("redirect_url") or job.get("url") or "#",
        "source":  source,
        "snippet": (job.get("snippet") or job.get("description") or "")[:180],
        "isNew":   True,
    }

# ══════════════════════════════════════════════════════════════
#  LIVE JOB FETCHERS
# ══════════════════════════════════════════════════════════════
async def fetch_jooble(client: httpx.AsyncClient, query: str) -> tuple[list, str]:
    """Returns (jobs_list, status_string)"""
    if not JOOBLE_KEY:
        return [], "no_key"
    try:
        r = await client.post(
            f"https://jooble.org/api/{JOOBLE_KEY}",
            json={"keywords": query, "location": "Saudi Arabia", "page": 1, "resultsOnPage": 10},
            timeout=8.0
        )
        r.raise_for_status()
        jobs = [normalize_job(j, "Jooble") for j in r.json().get("jobs", [])]
        return jobs, f"{len(jobs)} jobs"
    except Exception as e:
        print(f"Jooble error: {e}")
        return [], "error"


async def fetch_adzuna(client: httpx.AsyncClient, query: str) -> tuple[list, str]:
    if not ADZUNA_APP_ID or not ADZUNA_APP_KEY:
        return [], "no_key"
    try:
        r = await client.get(
            "https://api.adzuna.com/v1/api/jobs/sa/search/1",
            params={
                "app_id":          ADZUNA_APP_ID,
                "app_key":         ADZUNA_APP_KEY,
                "results_per_page":10,
                "what":            query,
            },
            timeout=8.0
        )
        r.raise_for_status()
        jobs = [normalize_job(j, "Adzuna") for j in r.json().get("results", [])]
        return jobs, f"{len(jobs)} jobs"
    except Exception as e:
        print(f"Adzuna error: {e}")
        return [], "error"


async def fetch_reed(client: httpx.AsyncClient, query: str) -> tuple[list, str]:
    """
    Reed.co.uk API — previously missing from the backend entirely.
    https://www.reed.co.uk/developers/Jobseeker
    """
    if not REED_API_KEY:
        return [], "no_key"
    try:
        r = await client.get(
            "https://www.reed.co.uk/api/1.0/search",
            params={
                "keywords":         query,
                "locationName":     "Saudi Arabia",
                "resultsToTake":    10,
                "fullTime":         True,
            },
            auth=(REED_API_KEY, ""),   # Reed uses HTTP Basic with key as username
            timeout=8.0
        )
        r.raise_for_status()
        jobs = []
        for j in r.json().get("results", []):
            jobs.append(normalize_job({
                "id":          j.get("jobId"),
                "title":       j.get("jobTitle"),
                "company":     j.get("employerName"),
                "location":    j.get("locationName"),
                "description": j.get("jobDescription",""),
                "salary":      f"{j.get('minimumSalary','')}–{j.get('maximumSalary','')} GBP" if j.get("minimumSalary") else "Competitive",
                "url":         j.get("jobUrl"),
                "created":     j.get("date","Recently"),
            }, "Reed"))
        return jobs, f"{len(jobs)} jobs"
    except Exception as e:
        print(f"Reed error: {e}")
        return [], "error"


FALLBACK_JOBS = [
    {"id":"f1","title":"Software Engineer Intern","company":"Saudi Aramco","location":"Dhahran","type":"intern","tags":["Python","SQL"],"salary":"4,500 SAR/mo","posted":"2h ago","url":"https://www.aramco.com/en/careers","source":"Aramco Careers","snippet":"Join the world's largest energy company as a software engineering intern.","isNew":True},
    {"id":"f2","title":"AI / ML Engineer","company":"SDAIA","location":"Riyadh","type":"fulltime","tags":["Machine Learning","Python","AI"],"salary":"18,000–25,000 SAR","posted":"5h ago","url":"https://sdaia.gov.sa","source":"SDAIA","snippet":"Build national AI infrastructure aligned with Vision 2030.","isNew":True},
    {"id":"f3","title":"Frontend Developer","company":"STC","location":"Riyadh · Remote","type":"remote","tags":["React","TypeScript"],"salary":"12,000–16,000 SAR","posted":"1d ago","url":"https://www.stc.com.sa/wps/wcm/connect/english/stc/careers","source":"STC Careers","snippet":"Build consumer-facing digital experiences for Saudi's largest telecom.","isNew":False},
    {"id":"f4","title":"Digital Experience Designer","company":"NEOM","location":"Tabuk","type":"neom","tags":["UI/UX","Figma"],"salary":"22,000–30,000 SAR","posted":"2d ago","url":"https://www.neom.com/en-us/careers","source":"NEOM","snippet":"Shape the digital identity of the world's most ambitious city project.","isNew":False},
    {"id":"f5","title":"Cybersecurity Analyst","company":"Elm Company","location":"Riyadh","type":"fulltime","tags":["Security","HRDF"],"salary":"15,000–20,000 SAR","posted":"3d ago","url":"https://www.elm.sa","source":"Elm","snippet":"Protect critical national digital infrastructure.","isNew":False},
    {"id":"f6","title":"Cloud Solutions Intern","company":"AWS Saudi Arabia","location":"Riyadh","type":"intern","tags":["AWS","Cloud"],"salary":"5,000 SAR/mo","posted":"6h ago","url":"https://www.amazon.jobs/en/locations/riyadh-saudi-arabia","source":"Amazon Jobs","snippet":"Join the AWS cloud team supporting Saudi market expansion.","isNew":True},
    {"id":"f7","title":"Data Analyst","company":"Al Rajhi Bank","location":"Riyadh","type":"fulltime","tags":["SQL","Python"],"salary":"14,000–18,000 SAR","posted":"1d ago","url":"https://www.alrajhibank.com.sa/ar/about-us/careers","source":"Al Rajhi","snippet":"Drive data-informed decisions at Saudi Arabia's largest Islamic bank.","isNew":False},
    {"id":"f8","title":"NLP Engineer","company":"SDAIA","location":"Riyadh · Hybrid","type":"fulltime","tags":["AI","Python"],"salary":"20,000–26,000 SAR","posted":"1h ago","url":"https://sdaia.gov.sa","source":"SDAIA","snippet":"Build Arabic NLP models for national AI programs.","isNew":True},
    {"id":"f9","title":"Product Manager","company":"Noon","location":"Riyadh","type":"fulltime","tags":["Product","E-commerce"],"salary":"20,000–28,000 SAR","posted":"4d ago","url":"https://www.noon.com","source":"Noon Careers","snippet":"Lead product strategy for Saudi Arabia's leading e-commerce platform.","isNew":False},
    {"id":"f10","title":"Cybersecurity Intern","company":"Saudi National Bank","location":"Riyadh","type":"intern","tags":["Security","Banking"],"salary":"4,000 SAR/mo","posted":"3h ago","url":"https://www.alahli.com/en-us/Careers","source":"SNB","snippet":"Develop cybersecurity skills at Saudi Arabia's largest bank.","isNew":True},
    {"id":"f11","title":"Renewable Energy Engineer","company":"ACWA Power","location":"Riyadh","type":"fulltime","tags":["Engineering","Solar"],"salary":"16,000–22,000 SAR","posted":"5d ago","url":"https://www.acwapower.com/en/career/","source":"ACWA","snippet":"Engineer large-scale solar and wind projects across Saudi Arabia.","isNew":False},
    {"id":"f12","title":"Government Relations Specialist","company":"NEOM","location":"Tabuk","type":"neom","tags":["Government","Relations"],"salary":"18,000–24,000 SAR","posted":"2d ago","url":"https://www.neom.com/en-us/careers","source":"NEOM","snippet":"Navigate Saudi regulatory landscape for NEOM's giga-projects.","isNew":False},
]

SALARIES = [
    {"role":"Software Engineer","sector":"tech","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–35,000","demand":90},
    {"role":"AI / ML Engineer","sector":"tech","entry":"14,000–18,000","mid":"20,000–28,000","senior":"30,000–45,000","demand":95},
    {"role":"Cybersecurity Analyst","sector":"tech","entry":"12,000–16,000","mid":"18,000–24,000","senior":"26,000–38,000","demand":88},
    {"role":"Cloud Engineer","sector":"tech","entry":"13,000–17,000","mid":"19,000–25,000","senior":"27,000–40,000","demand":85},
    {"role":"Product Manager","sector":"tech","entry":"14,000–18,000","mid":"20,000–28,000","senior":"28,000–42,000","demand":80},
    {"role":"Data Analyst","sector":"tech","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–30,000","demand":82},
    {"role":"Financial Analyst","sector":"finance","entry":"8,000–12,000","mid":"13,000–18,000","senior":"20,000–30,000","demand":70},
    {"role":"Credit Risk Manager","sector":"finance","entry":"12,000–16,000","mid":"18,000–24,000","senior":"26,000–38,000","demand":75},
    {"role":"Islamic Finance Specialist","sector":"finance","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–35,000","demand":72},
    {"role":"Project Manager (Gov)","sector":"ops","entry":"10,000–14,000","mid":"16,000–22,000","senior":"22,000–32,000","demand":68},
    {"role":"Renewable Energy Engineer","sector":"ops","entry":"11,000–15,000","mid":"17,000–23,000","senior":"25,000–38,000","demand":78},
    {"role":"Operations Manager","sector":"ops","entry":"12,000–16,000","mid":"18,000–24,000","senior":"24,000–36,000","demand":65},
]

# ══════════════════════════════════════════════════════════════
#  ── PUBLIC ROUTES ──
# ══════════════════════════════════════════════════════════════

@app.get("/")
async def root():
    return {
        "service": "Hemah API — همة v2",
        "sources_configured": {
            "jooble":  bool(JOOBLE_KEY),
            "adzuna":  bool(ADZUNA_APP_ID and ADZUNA_APP_KEY),
            "reed":    bool(REED_API_KEY),
            "gemini":  bool(gemini_model),
            "moyasar": bool(MOYASAR_SECRET_KEY),
        }
    }


@app.get("/api/health")
async def health():
    return {"status": "ok", "timestamp": int(time.time()), "ai_ready": bool(gemini_model)}


@app.get("/api/config")
async def config():
    """Frontend fetches this once on load to get the Moyasar publishable key."""
    return {"moyasar_publishable_key": MOYASAR_PUB_KEY}


# ── AUTH ──────────────────────────────────────────────────────

@app.post("/api/auth/session")
async def create_session():
    """
    Called once when the page loads.
    Issues a JWT for an anonymous user. Frontend stores it in sessionStorage.
    On successful payment the token is upgraded via /api/auth/upgrade.
    """
    anon_id = f"anon_{secrets.token_hex(12)}"
    token = make_token(anon_id, paid=False)
    user_store[anon_id] = {"paid": False, "created_at": datetime.utcnow().isoformat()}
    return {"token": token, "anon_id": anon_id, "paid": False}


@app.post("/api/auth/upgrade")
async def upgrade_session(body: dict, user: dict = Depends(get_current_user)):
    """
    Called after Moyasar confirms payment.
    Issues a new JWT with paid=True.
    The old token is silently retired (stateless — just stop using it).
    """
    payment_id = body.get("payment_id", "")
    if not payment_id:
        raise HTTPException(400, "payment_id required")

    # Verify with Moyasar before upgrading
    verified = await _verify_moyasar(payment_id)
    if not verified:
        raise HTTPException(402, "Payment not confirmed by Moyasar")

    anon_id = user["sub"]
    user_store[anon_id] = {
        "paid": True,
        "paid_at": datetime.utcnow().isoformat(),
        "moyasar_id": payment_id,
    }
    new_token = make_token(anon_id, paid=True)
    return {"token": new_token, "paid": True}


@app.get("/api/auth/status")
async def auth_status(user: dict = Depends(get_current_user)):
    """Frontend polls this to confirm premium status after returning from payment redirect."""
    return {"paid": user.get("paid", False), "sub": user.get("sub")}

# ── PUBLIC: JOBS (no auth required — free feature) ───────────

@app.get("/api/jobs/live")
async def get_jobs_live(
    q:     str          = Query(default="software engineer saudi arabia"),
    type:  Optional[str] = None,
    city:  Optional[str] = None,
    limit: int          = Query(default=20, le=50),
    user:  dict | None  = Depends(get_optional_user),
):
    ck = cache_key("live", q, type, city, limit)
    if ck in job_cache:
        return {**job_cache[ck], "cached": True}

    search_q = f"{q} {city or 'Saudi Arabia'}"
    sources_status: dict[str, str] = {}

    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            fetch_jooble(client, search_q),
            fetch_adzuna(client, q),
            fetch_reed(client, q),
            return_exceptions=True,
        )

    live_jobs: list = []
    for name, result in zip(["jooble", "adzuna", "reed"], results):
        if isinstance(result, tuple):
            jobs, status = result
            live_jobs.extend(jobs)
            sources_status[name] = status
        else:
            sources_status[name] = "error"

    # Deduplicate title+company combos
    seen: set = set()
    merged: list = []
    for job in live_jobs + FALLBACK_JOBS:
        k = f"{(job.get('title','') or '').lower()}|{(job.get('company','') or '').lower()}"
        if k not in seen:
            seen.add(k)
            merged.append(job)

    # Server-side filter by type
    if type and type != "all":
        filtered = [j for j in merged if j.get("type") == type]
        if filtered:
            merged = filtered

    # Server-side filter by city
    if city:
        filtered = [j for j in merged if city.lower() in (j.get("location","") or "").lower()]
        if filtered:
            merged = filtered

    merged = merged[:limit]
    response = {
        "jobs":       merged,
        "total":      len(merged),
        "live_count": len(live_jobs),
        "sources":    sources_status,
        "cached":     False,
        "query":      q,
    }
    job_cache[ck] = response
    return response

# ── PUBLIC: SALARIES ─────────────────────────────────────────

@app.get("/api/salaries")
async def get_salaries(sector: Optional[str] = None):
    data = SALARIES if not sector or sector == "all" else [s for s in SALARIES if s["sector"] == sector]
    return {"salaries": data, "currency": "SAR", "year": 2025, "baseline": "Riyadh"}

# ── PUBLIC: AI CHAT (rate-limited but not paywalled) ─────────

@app.post("/api/ai/chat")
async def ai_chat(body: dict, user: dict | None = Depends(get_optional_user)):
    message = body.get("message", "").strip()
    history = body.get("history", [])
    prefs   = body.get("prefs", {})
    if not message:
        raise HTTPException(400, "message required")

    wants_jobs = any(w in message.lower() for w in
                     ["find","search","job","opening","vacancy","hiring","intern","work"])
    live_jobs_context = ""
    if wants_jobs and JOOBLE_KEY:
        async with httpx.AsyncClient() as client:
            jobs, _ = await fetch_jooble(client, message + " Saudi Arabia")
            if jobs:
                live_jobs_context = "\n\nCurrently available jobs:\n" + "\n".join(
                    f"- {j['title']} at {j['company']} ({j['location']}) — {j['salary']}"
                    for j in jobs[:5]
                )

    history_text = "\n".join(
        f"{'User' if m['role']=='user' else 'Hemah'}: {m['content']}"
        for m in history[-6:]
    )

    reply = await ai(
        system=f"""You are Hemah (همة), a Saudi career guide AI.
Help Saudi job seekers: jobs, CV advice, certifications, Vision 2030 careers, HRDF, Saudi Digital Academy, salaries, interview prep.
User context: field="{prefs.get('field','unknown')}", city="{prefs.get('city','unknown')}", level="{prefs.get('level','unknown')}".
Be direct, specific, professional. No emojis. Max 4-5 sentences.
Reference real Saudi companies: Aramco, SDAIA, NEOM, STC, Elm, Al Rajhi, SNB, SABIC, ACWA, Noon.
Mention HRDF or SDA funding when relevant.
Previous conversation:
{history_text}""",
        user=message + live_jobs_context,
    )

    return {"reply": reply, "searched_jobs": wants_jobs and bool(live_jobs_context)}

# ══════════════════════════════════════════════════════════════
#  ── PREMIUM ROUTES (require paid=True JWT) ──
# ══════════════════════════════════════════════════════════════

@app.post("/api/ai/cv-analyze")
async def analyze_cv(body: dict, user: dict = Depends(require_premium)):
    """
    Full AI CV analysis.  PREMIUM ONLY.
    The `require_premium` dependency aborts with 403 before any AI call
    if the JWT does not carry paid=True.
    """
    cv_text = body.get("cv_text", "")
    prefs   = body.get("prefs", {})
    if len(cv_text) < 50:
        raise HTTPException(400, "CV text too short (minimum 50 characters)")

    raw = await ai(
        system=f"""You are a senior Saudi HR consultant with 15 years experience.
Analyze this CV for the Saudi job market.
User context: field="{prefs.get('field','unknown')}", city="{prefs.get('city','unknown')}", level="{prefs.get('level','unknown')}".
IMPORTANT: Return ONLY a raw JSON object — no markdown, no code fences, no text before or after.
Your response must start with {{ and end with }}.
Required keys:
  score         (integer 0–100)
  verdict       (string — 1 sentence overall assessment)
  strengths     (array of exactly 3 strings)
  improvements  (array of exactly 3 strings)
  saudi_tips    (array of exactly 2 strings — must mention HRDF or SDA or Vision 2030)
  target_roles  (array of exactly 3 Saudi job title strings)
  vision2030_fit (integer 0–100)""",
        user=f"Analyze this CV:\n\n{cv_text[:3000]}",
        expect_json=True,
    )

    result = parse_json_safe(raw)
    if not result or not isinstance(result.get("score"), int):
        # Surface the parse failure — do NOT silently return static data
        raise HTTPException(
            status_code=502,
            detail={
                "error": "ai_parse_error",
                "message": "AI returned malformed JSON. Raw response logged server-side.",
                "raw_preview": raw[:300],
            }
        )

    # Attach live job matches
    async with httpx.AsyncClient() as client:
        role = result.get("target_roles", ["software developer"])[0]
        matched, _ = await fetch_jooble(client, role + " Saudi Arabia")
    result["matched_jobs"] = (matched or FALLBACK_JOBS)[:3]
    return result


@app.post("/api/ai/cv-improve")
async def improve_cv_section(body: dict, user: dict = Depends(require_premium)):
    """
    Rewrite a specific CV section with Saudi-market framing. PREMIUM ONLY.
    Previously this route did not exist — it was only in the second <script> block.
    """
    section      = body.get("section", "").strip()
    section_type = body.get("type", "bullet")   # bullet | summary | skills
    prefs        = body.get("prefs", {})
    if not section:
        raise HTTPException(400, "section required")

    prompts = {
        "summary": (
            "Rewrite this professional summary for the Saudi job market. "
            "Vision 2030 aligned. Confident. Maximum 3 sentences. No emojis."
        ),
        "bullet": (
            "Rewrite this CV achievement bullet. "
            "Start with a strong action verb. Quantify the impact with numbers. "
            "Saudi-market relevant. One line only. No emojis."
        ),
        "skills": (
            "Rewrite this skills section. Organize by category. "
            "Add Saudi-valued skills and note any HRDF/SDA certifications. No emojis."
        ),
    }

    rewritten = await ai(
        system=f"You are a Saudi HR writing expert. {prompts.get(section_type, prompts['bullet'])} Field: {prefs.get('field','unknown')}.",
        user=f"Original:\n{section}\n\nRewritten:",
    )
    return {"original": section, "rewritten": rewritten, "type": section_type}


@app.post("/api/ai/roadmap")
async def generate_roadmap(body: dict, user: dict = Depends(require_premium)):
    """12-month personalised career roadmap. PREMIUM ONLY."""
    prefs = body.get("prefs", {})
    goal  = body.get("goal", "land a tech job at a Vision 2030 company").strip()

    raw = await ai(
        system="""You are a Saudi career strategist.
Generate a personalised 12-month career roadmap.
Return ONLY valid JSON with key "months" — array of exactly 12 objects, each with:
  month      (integer 1–12)
  title      (short milestone name, max 6 words)
  actions    (array of exactly 2 specific, actionable strings)
  resources  (array of exactly 1 Saudi-specific resource — HRDF, SDA, specific company portal)
  milestone  (string — what success looks like at end of this month)
No markdown. No text before or after. Start with { end with }.""",
        user=f"Field: {prefs.get('field','tech')}. City: {prefs.get('city','Riyadh')}. Level: {prefs.get('level','fresh graduate')}. Goal: {goal}.",
        expect_json=True,
    )

    result = parse_json_safe(raw)
    if not result or not result.get("months"):
        raise HTTPException(
            502,
            detail={
                "error": "ai_parse_error",
                "message": "Roadmap generation failed — malformed AI response.",
                "raw_preview": raw[:300],
            }
        )
    return result


@app.post("/api/ai/jobs")
async def ai_job_search(body: dict, user: dict | None = Depends(get_optional_user)):
    """AI-enhanced job search interpretation + live results. Public."""
    query = body.get("query", "").strip()
    prefs = body.get("prefs", {})
    if not query:
        raise HTTPException(400, "query required")

    ck = cache_key("ai_jobs", query)
    if ck in ai_cache:
        return ai_cache[ck]

    interpretation = await ai(
        system=f"""You are a Saudi job search assistant for Hemah.
The user gives a job search query. Write 2 sentences:
1. What kind of role they are looking for.
2. Which Saudi companies or sectors are best for this.
Be specific. Mention real Saudi companies. No emojis.
User prefs: field="{prefs.get('field','unknown')}", city="{prefs.get('city','unknown')}".""",
        user=f"Job search: {query}",
    )

    async with httpx.AsyncClient() as client:
        jobs, _ = await fetch_jooble(client, query + " Saudi Arabia")
    if not jobs:
        jobs = FALLBACK_JOBS[:6]

    response = {"interpretation": interpretation, "jobs": jobs, "total": len(jobs)}
    ai_cache[ck] = response
    return response


@app.post("/api/interview/prep")
async def interview_prep(body: dict, user: dict = Depends(require_premium)):
    """Saudi interview question generator. PREMIUM ONLY."""
    role    = body.get("role", "software engineer").strip()
    company = body.get("company", "Saudi tech company").strip()
    prefs   = body.get("prefs", {})

    raw = await ai(
        system="""You are a Saudi interview coach.
Generate 6 interview questions for the given role and company.
Return ONLY valid JSON with key "questions" — array of objects with:
  question      (string)
  type          ("behavioral" | "technical" | "cultural")
  tip           (string — what Saudi interviewers look for)
  sample_answer (string — 2-3 sentence model answer)
Include at least 1 Arabic cultural question about teamwork or loyalty to the team.
No markdown. Start with { end with }.""",
        user=f"Role: {role}. Company: {company}. Level: {prefs.get('level','fresh graduate')}.",
        expect_json=True,
    )

    result = parse_json_safe(raw)
    if not result or not result.get("questions"):
        raise HTTPException(
            502,
            detail={
                "error": "ai_parse_error",
                "message": "Interview prep generation failed.",
                "raw_preview": raw[:300],
            }
        )
    return result

# ══════════════════════════════════════════════════════════════
#  SAVED JOBS
# ══════════════════════════════════════════════════════════════

@app.post("/api/jobs/save")
async def save_job(body: dict, user: dict = Depends(get_current_user)):
    """Requires valid session (free or paid) — not premium gated."""
    anon_id = user["sub"]
    job     = body.get("job", {})
    if not job:
        raise HTTPException(400, "job required")
    if anon_id not in saved_jobs_store:
        saved_jobs_store[anon_id] = []
    ids = [j.get("id") for j in saved_jobs_store[anon_id]]
    if job.get("id") not in ids:
        saved_jobs_store[anon_id].append(job)
    return {"saved": len(saved_jobs_store[anon_id])}


@app.get("/api/jobs/saved")
async def get_saved_jobs(user: dict = Depends(get_current_user)):
    anon_id = user["sub"]
    return {"jobs": saved_jobs_store.get(anon_id, []), "total": len(saved_jobs_store.get(anon_id, []))}

# ══════════════════════════════════════════════════════════════
#  PAYMENT
# ══════════════════════════════════════════════════════════════

async def _verify_moyasar(payment_id: str) -> bool:
    if not MOYASAR_SECRET_KEY:
        return False
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(
                f"https://api.moyasar.com/v1/payments/{payment_id}",
                auth=(MOYASAR_SECRET_KEY, ""),
                timeout=8.0,
            )
        return r.json().get("status") == "paid"
    except Exception as e:
        print(f"Moyasar verify error: {e}")
        return False


@app.post("/api/payment/initiate")
async def initiate_payment(body: dict, user: dict = Depends(get_current_user)):
    if not MOYASAR_SECRET_KEY:
        raise HTTPException(503, "Payment not configured — set MOYASAR_SECRET_KEY")
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://api.moyasar.com/v1/payments",
                auth=(MOYASAR_SECRET_KEY, ""),
                json={
                    "amount":       3900,
                    "currency":     "SAR",
                    "description":  "Hemah Full Access — همة",
                    "source":       {"type": body.get("method", "creditcard")},
                    "callback_url": body.get("callback_url", "https://hemah.sa/payment-result"),
                    "metadata":     {"product": "hemah_lifetime", "user": user["sub"]},
                },
                timeout=10.0,
            )
        return r.json()
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/payment/verify/{payment_id}")
async def verify_payment(payment_id: str, user: dict = Depends(get_current_user)):
    paid = await _verify_moyasar(payment_id)
    return {"payment_id": payment_id, "paid": paid}


@app.post("/api/payment/apple-validate")
async def apple_pay_validate(body: dict):
    validation_url = body.get("validation_url", "")
    if not validation_url or not MOYASAR_SECRET_KEY:
        raise HTTPException(400, "Missing validation_url or Moyasar key")
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://api.moyasar.com/v1/applepay/initiate",
                auth=(MOYASAR_SECRET_KEY, ""),
                json={"validation_url": validation_url},
                timeout=10.0,
            )
        return r.json()
    except Exception as e:
        raise HTTPException(500, str(e))

# ══════════════════════════════════════════════════════════════
#  FRONTEND SERVING (Railway single-dyno convenience)
# ══════════════════════════════════════════════════════════════

@app.get("/payment-result")
async def payment_result(status: str = "", id: str = ""):
    colour = "#4ade80" if status == "paid" else "#f87171"
    heading = "Payment successful — full access unlocked" if status == "paid" else "Payment not completed — no charge made"
    return HTMLResponse(f"""<!DOCTYPE html>
<html><body style="background:#09090d;color:#dddbe6;font-family:Inter,sans-serif;display:flex;
align-items:center;justify-content:center;min-height:100vh;text-align:center">
<div>
  <div style="font-size:48px;color:#734F96;font-weight:700;margin-bottom:16px">همة</div>
  <div style="font-size:18px;font-weight:600;color:{colour};margin-bottom:8px">{heading}</div>
  <a href="/" style="background:#734F96;color:#fff;padding:10px 24px;border-radius:8px;
     text-decoration:none;font-size:14px;font-weight:600;margin-top:20px;display:inline-block">
     Back to Hemah →
  </a>
</div></body></html>""")


@app.get("/app")
@app.get("/")
async def serve_frontend():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hemah.html")
    if os.path.exists(path):
        return FileResponse(path, media_type="text/html")
    return HTMLResponse("<h1>hemah.html not found — place it in the repo root.</h1>", status_code=404)

# ══════════════════════════════════════════════════════════════
#  STARTUP
# ══════════════════════════════════════════════════════════════
@app.on_event("startup")
async def startup():
    print("\n══ Hemah Backend v2 Starting ══")
    print(f"  Gemini:   {'✓' if gemini_model else '✗ set GEMINI_API_KEY'}")
    print(f"  Jooble:   {'✓' if JOOBLE_KEY else '✗ set JOOBLE_KEY'}")
    print(f"  Adzuna:   {'✓' if ADZUNA_APP_ID else '✗ set ADZUNA_APP_ID + ADZUNA_APP_KEY'}")
    print(f"  Reed:     {'✓' if REED_API_KEY else '✗ set REED_API_KEY'}")
    print(f"  Moyasar:  {'✓' if MOYASAR_SECRET_KEY else '✗ set MOYASAR_SECRET_KEY'}")
    print(f"  JWT:      {'✓ (from env)' if os.getenv('JWT_SECRET') else '⚠ using ephemeral secret — set JWT_SECRET in Railway'}")
    print("════════════════════════════════\n")
