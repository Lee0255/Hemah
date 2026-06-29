"""
Hemah — همة  Backend API
FastAPI · Deploys to Railway
All third-party keys stay server-side. Frontend never sees them.
"""

import asyncio, os, time, hashlib, json
from typing import Optional
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
from dotenv import load_dotenv
from cachetools import TTLCache
import anthropic
from openai import OpenAI
from google import genai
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
OPENAI_API_KEY      = os.getenv("OPENAI_API_KEY", "")
GEMINI_API_KEY      = os.getenv("GEMINI_API_KEY", "")

AI_PROVIDER         = os.getenv("AI_PROVIDER", "gemini")
# ── CACHE (TTL = 15 min for jobs, 1 hr for salaries) ─────────────────────────
job_cache    = TTLCache(maxsize=200, ttl=900)
salary_cache = TTLCache(maxsize=50,  ttl=3600)
ai_cache     = TTLCache(maxsize=100, ttl=600)

# Gemini Client──────────────────────────────────────────────────────────────────

gemini = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# OpenAI client──────────────────────────────────────────────────────────────────
client = OpenAI(api_key=OPENAI_API_KEY)
# ── APP ────────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Hemah API",
    description="Saudi career platform backend — همة",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET","POST","DELETE"],
    allow_headers=["*"],
)

claude = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY) if ANTHROPIC_API_KEY else None
gemini = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# ── HELPERS ────────────────────────────────────────────────────────────────────
def cache_key(*args) -> str:
    return hashlib.md5("|".join(str(a) for a in args).encode()).hexdigest()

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
        "id":       f"{source[:2]}-{job.get('id',hash(job.get('title','')))}",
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
    {"id":"f6","title":"Cloud Solutions Intern","company":"AWS Saudi Arabia","location":"Riyadh","type":"intern","tags":["AWS","Cloud"],"salary":"5,000 SAR/mo","posted":"6h ago","url":"https://www.amazon.jobs/en/locations/riyadh-saudi-arabia","source":"Amazon Jobs","snippet":"Join AWS cloud team supporting the Saudi market expansion.","isNew":True},
    {"id":"f7","title":"Data Analyst","company":"Al Rajhi Bank","location":"Riyadh","type":"fulltime","tags":["SQL","Python"],"salary":"14,000–18,000 SAR","posted":"1d ago","url":"https://www.alrajhibank.com.sa/ar/about-us/careers","source":"Al Rajhi","snippet":"Drive data-informed decisions at Saudi Arabia's largest Islamic bank.","isNew":False},
    {"id":"f8","title":"NLP Engineer","company":"SDAIA","location":"Riyadh · Hybrid","type":"fulltime","tags":["NLP","Python","AI"],"salary":"20,000–26,000 SAR","posted":"1h ago","url":"https://sdaia.gov.sa","source":"SDAIA","snippet":"Build Arabic NLP models for national AI programs.","isNew":True},
    {"id":"f9","title":"Product Manager","company":"Noon","location":"Riyadh","type":"fulltime","tags":["Product","E-commerce"],"salary":"20,000–28,000 SAR","posted":"4d ago","url":"https://www.noon.com","source":"Noon Careers","snippet":"Lead product strategy for Saudi Arabia's leading e-commerce platform.","isNew":False},
    {"id":"f10","title":"Cybersecurity Intern","company":"Saudi National Bank","location":"Riyadh","type":"intern","tags":["Security","Banking"],"salary":"4,000 SAR/mo","posted":"3h ago","url":"https://www.alahli.com/en-us/Careers","source":"SNB","snippet":"Develop cybersecurity skills at Saudi Arabia's largest bank.","isNew":True},
    {"id":"f11","title":"Renewable Energy Engineer","company":"ACWA Power","location":"Riyadh","type":"fulltime","tags":["Engineering","Solar"],"salary":"16,000–22,000 SAR","posted":"5d ago","url":"https://www.acwapower.com/en/career/","source":"ACWA","snippet":"Engineer large-scale solar and wind projects across Saudi Arabia.","isNew":False},
    {"id":"f12","title":"Government Relations Specialist","company":"NEOM","location":"Tabuk","type":"neom","tags":["Government","Relations"],"salary":"18,000–24,000 SAR","posted":"2d ago","url":"https://www.neom.com/en-us/careers","source":"NEOM","snippet":"Navigate Saudi regulatory landscape for NEOM's giga-projects.","isNew":False},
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

async def fetch_adzuna(client: httpx.AsyncClient, query: str) -> list[dict]:
    if not ADZUNA_APP_ID or not ADZUNA_APP_KEY:
        return []
    try:
        r = await client.get(
            "https://api.adzuna.com/v1/api/jobs/sa/search/1",
            params={
                "app_id": ADZUNA_APP_ID,
                "app_key": ADZUNA_APP_KEY,
                "results_per_page": 10,
                "what": query,
                "content-type": "application/json"
            },
            timeout=8.0
        )
        data = r.json()
        jobs = []
        for j in data.get("results", []):
            normalized = normalize_job(j, "Adzuna")
            # Adzuna salary is annual in GBP/local — convert if present
            if j.get("salary_min"):
                monthly_sar = int(j["salary_min"] * 0.047 / 12)  # rough USD→SAR monthly
                normalized["salary"] = f"{monthly_sar:,}+ SAR/mo"
            jobs.append(normalized)
        return jobs
    except Exception as e:
        print(f"Adzuna error: {e}")
        return []

async def fetch_reed(client: httpx.AsyncClient, query: str) -> list[dict]:
    if not REED_API_KEY:
        return []
    try:
        import base64
        auth = base64.b64encode(f"{REED_API_KEY}:".encode()).decode()
        r = await client.get(
            "https://www.reed.co.uk/api/1.0/search",
            params={
                "keywords": query,
                "locationName": "Saudi Arabia",
                "resultsToTake": 10,
                "fullTime": True
            },
            headers={"Authorization": f"Basic {auth}"},
            timeout=8.0
        )
        data = r.json()
        return [normalize_job(j, "Reed") for j in data.get("results", [])]
    except Exception as e:
        print(f"Reed error: {e}")
        return []

# ── ROUTES ─────────────────────────────────────────────────────────────────────

@app.get("/")
async def root():
    return {
        "service": "Hemah API — همة",
        "version": "1.0.0",
        "status": "running",
        "sources_configured": {
            "jooble":   bool(JOOBLE_KEY),
            "adzuna":   bool(ADZUNA_APP_ID and ADZUNA_APP_KEY),
            "reed":     bool(REED_API_KEY),
            "claude":   bool(ANTHROPIC_API_KEY),
            "gemini":   bool(GEMINI_API_KEY),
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
        # Fetch all sources in parallel
        results = await asyncio.gather(
            fetch_jooble(client, search_query),
            fetch_adzuna(client, q),
            fetch_reed(client, search_query),
            return_exceptions=True
        )

    live_jobs = []
    sources_status = {}
    source_names = ["jooble", "adzuna", "reed"]

    for name, result in zip(source_names, results):
        if isinstance(result, Exception):
            sources_status[name] = "error"
        elif isinstance(result, list):
            live_jobs.extend(result)
            sources_status[name] = f"{len(result)} jobs"
        else:
            sources_status[name] = "no_key"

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


@app.post("/api/ai/jobs")
async def ai_job_search(body: dict):
    """
    AI interprets natural language job query,
    extracts structured params, returns interpretation + jobs.
    """
    query = body.get("query", "")
    prefs = body.get("prefs", {})
    if not query:
        raise HTTPException(400, "Query required")

    if not claude:
        raise HTTPException(503, "Claude API not configured")

    ck = cache_key("ai_jobs", query, json.dumps(prefs))
    if ck in ai_cache:
        return ai_cache[ck]

    # Extract structured search params from natural language
    extraction = claude.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=300,
        system="""Extract job search parameters from the user's query. 
Return ONLY valid JSON with keys: search_query (string for API), type (intern|fulltime|remote|neom|gov|null), city (string|null), interpretation (1 sentence describing what they want in Arabic job market context).
No markdown, no explanation, just the JSON object.""",
        messages=[{"role":"user","content":f"Query: {query}\nUser prefs: {json.dumps(prefs)}"}]
    )

    try:
        params = json.loads(extraction.content[0].text)
    except:
        params = {"search_query": query, "type": None, "city": None, "interpretation": "Searching for matching roles in Saudi Arabia."}

    # Fetch jobs with extracted params
    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            fetch_jooble(client, params.get("search_query", query), params.get("city") or "Saudi Arabia"),
            fetch_adzuna(client, params.get("search_query", query)),
            return_exceptions=True
        )

    live_jobs = []
    for r in results:
        if isinstance(r, list):
            live_jobs.extend(r)

    # Fallback merge
    seen = set()
    merged = []
    for job in live_jobs + FALLBACK_JOBS:
        k = f"{job['title'].lower()}|{job['company'].lower()}"
        if k not in seen:
            seen.add(k)
            merged.append(job)

    if params.get("type"):
        filtered = [j for j in merged if j.get("type") == params["type"]]
        if filtered:
            merged = filtered

    response = {
        "interpretation": params.get("interpretation",""),
        "params": params,
        "jobs": merged[:15],
        "total": len(merged[:15])
    }

    ai_cache[ck] = response
    return response


@app.post("/api/cv/analyze")
async def analyze_cv(body: dict):
    """
    AI CV analysis with Saudi HR context.
    Returns structured score, strengths, improvements, tips.
    """
    cv_text = body.get("cv_text","")
    prefs   = body.get("prefs", {})

    if not cv_text or len(cv_text) < 50:
        raise HTTPException(400, "CV text too short")
    if not claude:
        raise HTTPException(503, "Claude API not configured")

    msg = claude.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1200,
        system=f"""You are a senior Saudi HR consultant with 15 years hiring experience across tech, finance, and government in Saudi Arabia.
User context: field="{prefs.get('field','unknown')}", city="{prefs.get('city','unknown')}", level="{prefs.get('level','unknown')}".
No emojis. Return ONLY a JSON object with these exact keys:
- score: integer 0-100
- verdict: one sentence summary
- strengths: array of 3 strings
- improvements: array of 3 strings  
- saudi_tips: array of 2 strings referencing real Saudi programs (HRDF, SDA, Takamol, Vision 2030)
- target_roles: array of 3 specific Saudi job titles to apply for
- vision2030_fit: integer 0-100
No markdown, no explanation, just JSON.""",
        messages=[{"role":"user","content":f"Analyze this CV:\n\n{cv_text[:3000]}"}]
    )

    try:
        result = json.loads(msg.content[0].text)
    except:
        result = {
            "score": 68,
            "verdict": "Solid foundation with clear improvements needed for the Saudi market.",
            "strengths": ["Technical skills clearly presented","Education section well-structured","Relevant experience listed"],
            "improvements": ["Add Arabic translation","Include professional photo","Quantify all achievements with metrics"],
            "saudi_tips": ["Complete an HRDF-funded certification to boost Saudization appeal","Add a Vision 2030 alignment statement in your summary"],
            "target_roles": ["Junior Software Developer","Technology Analyst Intern","IT Support Specialist"],
            "vision2030_fit": 72
        }

    # Also find matching jobs
    async with httpx.AsyncClient() as client:
        role = result.get("target_roles",["software developer"])[0]
        jobs = await fetch_jooble(client, role + " Saudi Arabia")
        if not jobs:
            jobs = [j for j in FALLBACK_JOBS if any(
                t.lower() in role.lower() or role.lower() in j["title"].lower()
                for t in [j["title"]] + j.get("tags",[])
            )][:3]

    result["matched_jobs"] = jobs[:3]
    return result


@app.post("/api/ai/chat")
async def ai_chat(body: dict):
    """
    Stateless AI career chat with live job search capability.
    """
    message = body.get("message","")
    history = body.get("history",[])  # [{role,content}]
    prefs   = body.get("prefs",{})

    if not message:
        raise HTTPException(400, "Message required")
    if not claude:
        raise HTTPException(503, "Claude API not configured")

    # Detect if user wants live jobs
    wants_jobs = any(w in message.lower() for w in ["find","search","job","opening","vacancy","hiring","intern","work at","jobs in"])

    live_jobs_context = ""
    if wants_jobs:
        async with httpx.AsyncClient() as client:
            jobs = await fetch_jooble(client, message + " Saudi Arabia")
            if not jobs:
                jobs = FALLBACK_JOBS[:4]
            live_jobs_context = "\n\nLive jobs currently available:\n" + "\n".join(
                f"- {j['title']} at {j['company']} ({j['location']}) — {j['salary']} [{j['source']}]"
                for j in jobs[:5]
            )

    messages = history[-6:] + [{"role":"user","content":message + live_jobs_context}]

    response = claude.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=800,
        system=f"""You are Hemah (همة), a Saudi career AI guide. You have real-time job search capability.
User context: field="{prefs.get('field','unknown')}", city="{prefs.get('city','unknown')}", level="{prefs.get('level','unknown')}".
Be direct, specific, and professional. No emojis. Max 5 sentences unless detail is needed.
Reference real Saudi companies: Saudi Aramco, SDAIA, NEOM, STC, Elm, Al Rajhi, SNB, SABIC, ACWA Power, Noon.
Salaries in SAR. Mention HRDF/SDA funding when relevant. Occasional Arabic phrase where natural.""",
        messages=messages
    )

    return {
        "reply": response.content[0].text,
        "searched_jobs": wants_jobs
    }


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
                    "callback_url": body.get("callback_url","https://xn--mgbcd4bkd3a.site/payment-result"),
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
        {"role":"Data Analyst","sector":"tech","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–30,000","demand":82,"currency":"SAR/mo"},
        {"role":"Financial Analyst","sector":"finance","entry":"8,000–12,000","mid":"13,000–18,000","senior":"20,000–30,000","demand":70,"currency":"SAR/mo"},
        {"role":"Credit Risk Manager","sector":"finance","entry":"12,000–16,000","mid":"18,000–24,000","senior":"26,000–38,000","demand":75,"currency":"SAR/mo"},
        {"role":"Islamic Finance Specialist","sector":"finance","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–35,000","demand":72,"currency":"SAR/mo"},
        {"role":"Project Manager (Gov)","sector":"ops","entry":"10,000–14,000","mid":"16,000–22,000","senior":"22,000–32,000","demand":68,"currency":"SAR/mo"},
        {"role":"Renewable Energy Engineer","sector":"ops","entry":"11,000–15,000","mid":"17,000–23,000","senior":"25,000–38,000","demand":78,"currency":"SAR/mo"},
        {"role":"Operations Manager","sector":"ops","entry":"12,000–16,000","mid":"18,000–24,000","senior":"24,000–36,000","demand":65,"currency":"SAR/mo"},
    ]
    if sector and sector != "all":
        data = [s for s in data if s["sector"] == sector]
    return {"salaries": data, "currency": "SAR", "year": 2025, "baseline": "Riyadh"}


@app.get("/api/health")
async def health():
    return {"status":"ok","timestamp":int(time.time())}


@app.get("/api/config")
async def get_config():
    """Expose safe public keys to frontend."""
    return {
        "moyasar_publishable_key": MOYASAR_PUB_KEY,
        "payment_enabled": bool(MOYASAR_SECRET_KEY and MOYASAR_PUB_KEY),
    }



# ── APPLE PAY MERCHANT VALIDATION ────────────────────────────────────────────
@app.post("/api/payment/apple-validate")
async def apple_pay_validate(body: dict):
    """
    Moyasar calls this to validate the Apple Pay merchant session.
    Required for Apple Pay to work on Safari / iOS.
    """
    validation_url = body.get("validation_url","")
    if not validation_url or not MOYASAR_SECRET_KEY:
        raise HTTPException(400, "Missing validation_url or payment not configured")
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://api.moyasar.com/v1/applepay/initiate",
                auth=(MOYASAR_SECRET_KEY, ""),
                json={"validation_url": validation_url},
                timeout=10.0
            )
        return r.json()
    except Exception as e:
        raise HTTPException(500, str(e))


# ── WEB-SEARCH FALLBACK JOB SCRAPER ──────────────────────────────────────────
# When no Jooble/Adzuna/Reed keys are set, use Claude's web_search tool
# to find real live jobs. Slower but works with zero API keys.
async def fetch_jobs_via_claude_search(query: str) -> list[dict]:
    """
    Uses Claude with web_search tool to find live Saudi jobs.
    Fallback when no job board API keys are configured.
    """
    if not claude:
        return []
    try:
        msg = claude.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1500,
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
            system="""You are a job scraper for Saudi Arabia. 
Search for current job openings and return ONLY a JSON array (no markdown) of up to 8 jobs.
Each job object must have: title, company, location, salary (SAR or "Competitive"), url, type (intern/fulltime/remote/neom/gov), tags (array of up to 3 skills), snippet (1 sentence description), posted ("Recently").
Only include real current jobs from real Saudi companies.""",
            messages=[{
                "role": "user",
                "content": f"Search for: {query} jobs in Saudi Arabia 2025. Return JSON array only."
            }]
        )
        # Extract text content from response (may include tool use blocks)
        text = ""
        for block in msg.content:
            if hasattr(block, 'text'):
                text += block.text
        # Parse JSON
        import re
        match = re.search(r'\[.*\]', text, re.DOTALL)
        if match:
            jobs = json.loads(match.group())
            return [normalize_job(j, "Web Search") for j in jobs]
    except Exception as e:
        print(f"Claude search fallback error: {e}")
    return []


# ── UPGRADED /api/jobs with web-search fallback ───────────────────────────────
# Override the original with a version that falls back to Claude web search
_original_get_jobs = app.routes[-3].endpoint if len(app.routes) > 3 else None

@app.get("/api/jobs/live")
async def get_jobs_live(
    q: str = Query(default="software engineer saudi arabia"),
    type: Optional[str] = None,
    city: Optional[str] = None,
    limit: int = Query(default=20, le=50)
):
    """
    Enhanced job fetch: tries all 3 APIs in parallel,
    falls back to Claude web search if none are configured,
    always merges with curated KSA fallback.
    """
    ck = cache_key("live", q, type, city, limit)
    if ck in job_cache:
        cached = job_cache[ck]
        cached["cached"] = True
        return cached

    search_q = f"{q} {city or 'Saudi Arabia'}"
    live_jobs = []
    sources_status = {}

    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            fetch_jooble(client, search_q),
            fetch_adzuna(client, q),
            fetch_reed(client, search_q),
            return_exceptions=True
        )

    for name, result in zip(["jooble","adzuna","reed"], results):
        if isinstance(result, list) and result:
            live_jobs.extend(result)
            sources_status[name] = f"{len(result)} jobs"
        elif isinstance(result, Exception):
            sources_status[name] = "error"
        else:
            sources_status[name] = "no_key"

    # If no live APIs configured, fall back to Claude web search
    if not live_jobs and claude:
        print("No job API keys configured — using Claude web search fallback")
        live_jobs = await fetch_jobs_via_claude_search(q)
        sources_status["claude_search"] = f"{len(live_jobs)} jobs"

    # Merge and deduplicate
    seen = set()
    merged = []
    for job in live_jobs + FALLBACK_JOBS:
        k = f"{(job.get('title','') or '').lower()}|{(job.get('company','') or '').lower()}"
        if k not in seen:
            seen.add(k)
            merged.append(job)

    if type and type != "all":
        filtered = [j for j in merged if j.get("type") == type]
        merged = filtered if filtered else merged

    if city:
        filtered = [j for j in merged if city.lower() in (j.get("location","") or "").lower()]
        merged = filtered if filtered else merged

    merged = merged[:limit]

    response = {
        "jobs": merged,
        "total": len(merged),
        "live_count": len(live_jobs),
        "sources": sources_status,
        "cached": False,
        "query": q
    }
    job_cache[ck] = response
    return response


# ── SAVED JOBS (server-side, keyed by anonymous session token) ───────────────
saved_jobs_store: dict[str, list] = {}  # token → list of job dicts

@app.post("/api/jobs/save")
async def save_job(body: dict):
    token = body.get("token","")
    job   = body.get("job", {})
    if not token or not job:
        raise HTTPException(400, "token and job required")
    if token not in saved_jobs_store:
        saved_jobs_store[token] = []
    # Avoid duplicates
    ids = [j.get("id") for j in saved_jobs_store[token]]
    if job.get("id") not in ids:
        saved_jobs_store[token].append(job)
    return {"saved": len(saved_jobs_store[token])}

@app.get("/api/jobs/saved/{token}")
async def get_saved_jobs(token: str):
    return {"jobs": saved_jobs_store.get(token, []), "total": len(saved_jobs_store.get(token, []))}

@app.delete("/api/jobs/saved/{token}/{job_id}")
async def remove_saved_job(token: str, job_id: str):
    if token in saved_jobs_store:
        saved_jobs_store[token] = [j for j in saved_jobs_store[token] if j.get("id") != job_id]
    return {"saved": len(saved_jobs_store.get(token, []))}


# ── CV IMPROVEMENT REWRITER ───────────────────────────────────────────────────
@app.post("/api/cv/rewrite")
async def rewrite_cv_section(body: dict):
    """
    Takes a CV section (summary, experience bullet, skills) and rewrites
    it to Saudi HR standards — stronger action verbs, quantified, Vision 2030 aligned.
    """
    section = body.get("section","")
    section_type = body.get("type","general")  # summary|bullet|skills
    prefs = body.get("prefs",{})

    if not section or not claude:
        raise HTTPException(400, "section required and Claude must be configured")

    prompts = {
        "summary": "Rewrite this CV summary for the Saudi job market. Make it Vision 2030 aligned, confident, specific. Max 3 sentences. No emojis.",
        "bullet": "Rewrite this CV bullet point. Add a strong action verb, quantify the impact (estimate if needed), and make it Saudi-market relevant. One line only. No emojis.",
        "skills": "Rewrite this skills section. Organize by category, add Saudi-valued skills (HRDF certs, Arabic proficiency, Saudi-specific tools). No emojis."
    }

    msg = claude.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=300,
        system=f"You are a Saudi HR writing expert. {prompts.get(section_type, prompts['bullet'])} User field: {prefs.get('field','unknown')}.",
        messages=[{"role":"user","content":f"Original:\n{section}\n\nRewritten version:"}]
    )
    return {
        "original": section,
        "rewritten": msg.content[0].text.strip(),
        "type": section_type
    }


# ── CAREER ROADMAP GENERATOR ─────────────────────────────────────────────────
@app.post("/api/roadmap")
async def generate_roadmap(body: dict):
    """
    Generates a personalised 12-month career roadmap for Saudi market.
    Returns structured milestones with months, actions, and resources.
    """
    prefs = body.get("prefs", {})
    goal  = body.get("goal", "")

    if not claude:
        raise HTTPException(503, "Claude not configured")

    msg = claude.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1200,
        system="""You are a Saudi career strategist. Generate a 12-month career roadmap.
Return ONLY a JSON object with key "months" — an array of 12 objects, each with:
- month: integer (1-12)
- title: string (short milestone name)
- actions: array of 2-3 specific action strings
- resources: array of 1-2 Saudi-specific resources (HRDF, SDA, specific companies, certs)
- milestone: string (what success looks like at end of this month)
No markdown. JSON only.""",
        messages=[{
            "role": "user",
            "content": f"Generate a Saudi career roadmap. Field: {prefs.get('field','tech')}. City: {prefs.get('city','Riyadh')}. Level: {prefs.get('level','fresh graduate')}. Goal: {goal or 'land a tech job at a Vision 2030 company'}."
        }]
    )

    try:
        data = json.loads(msg.content[0].text)
        return data
    except:
        return {"months": [], "error": "Failed to parse roadmap — try again"}


# ── INTERVIEW PREP ────────────────────────────────────────────────────────────
@app.post("/api/interview/prep")
async def interview_prep(body: dict):
    """
    Generates Saudi-specific interview questions and model answers
    for a given role and company.
    """
    role    = body.get("role","")
    company = body.get("company","")
    prefs   = body.get("prefs",{})

    if not claude:
        raise HTTPException(503, "Claude not configured")

    msg = claude.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1000,
        system="""You are a Saudi interview coach. Generate interview prep for the given role.
Return ONLY JSON with key "questions" — array of 6 objects, each with:
- question: string (the interview question)
- type: "behavioral"|"technical"|"cultural"
- tip: string (what Saudi interviewers look for in this answer)
- sample_answer: string (2-3 sentence model answer)
No markdown. JSON only. Include 1 Arabic cultural question about teamwork or loyalty.""",
        messages=[{
            "role": "user",
            "content": f"Role: {role or 'software engineer'}. Company: {company or 'Saudi tech company'}. Candidate level: {prefs.get('level','fresh graduate')}. Field: {prefs.get('field','tech')}."
        }]
    )

    try:
        return json.loads(msg.content[0].text)
    except:
        return {"questions": [], "error": "Failed to generate questions"}


# ── STARTUP: test all connections ─────────────────────────────────────────────
@app.on_event("startup")
async def startup_check():
    print("\n══ Hemah Backend Starting ══")
    print(f"  Jooble:   {'✓ configured' if JOOBLE_KEY else '✗ no key'}")
    print(f"  Adzuna:   {'✓ configured' if ADZUNA_APP_ID else '✗ no key'}")
    print(f"  Reed:     {'✓ configured' if REED_API_KEY else '✗ no key'}")
    print(f"  Claude:   {'✓ configured' if ANTHROPIC_API_KEY else '✗ no key'}")
    print(f"  Moyasar:  {'✓ configured' if MOYASAR_SECRET_KEY else '✗ no key'}")
    if not any([JOOBLE_KEY, ADZUNA_APP_ID, REED_API_KEY]):
        if ANTHROPIC_API_KEY:
            print("  → No job APIs — will use Claude web search fallback")
        else:
            print("  → No job APIs and no Claude — serving curated fallback only")
    print("══════════════════════════\n")


# ── SERVE FRONTEND (optional: mount index.html from same directory) ───────────
# Uncomment if you want Railway to serve both backend + frontend from one service:
# from fastapi.staticfiles import StaticFiles
# app.mount("/", StaticFiles(directory=".", html=True), name="static")

# ── SERVE FRONTEND ────────────────────────────────────────────────────────────
from fastapi.responses import FileResponse, HTMLResponse
import os

@app.get("/payment-result")
async def payment_result(status: str = "", message: str = "", id: str = ""):
    if status == "paid":
        html = """<!DOCTYPE html>
<html><body style="background:#09090d;color:#dddbe6;font-family:Inter,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center">
<div>
  <div style="font-size:48px;color:#734F96;margin-bottom:16px;font-weight:700">همة</div>
  <div style="font-size:20px;font-weight:600;margin-bottom:8px">Payment successful</div>
  <div style="font-size:14px;color:#8b8799;margin-bottom:24px">Full access unlocked. Welcome to Hemah.</div>
  <a href="/" style="background:#734F96;color:#fff;padding:10px 24px;border-radius:8px;text-decoration:none;font-size:14px;font-weight:600">Go to Hemah</a>
</div></body></html>"""
    else:
        html = """<!DOCTYPE html>
<html><body style="background:#09090d;color:#dddbe6;font-family:Inter,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center">
<div>
  <div style="font-size:48px;color:#734F96;margin-bottom:16px;font-weight:700">همة</div>
  <div style="font-size:20px;font-weight:600;margin-bottom:8px">Payment not completed</div>
  <div style="font-size:14px;color:#8b8799;margin-bottom:24px">No charge was made. You can try again.</div>
  <a href="/" style="background:#734F96;color:#fff;padding:10px 24px;border-radius:8px;text-decoration:none;font-size:14px;font-weight:600">Back to Hemah</a>
</div></body></html>"""
    return HTMLResponse(html)

@app.get("/app")
async def serve_frontend():
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hemah.html")):
        return FileResponse(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hemah.html"), media_type="text/html")
    return HTMLResponse("<h1>hemah.html not found in repo</h1>")
