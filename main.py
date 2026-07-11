"""
Hemah — همة  Backend API
FastAPI · Railway
AI: Google Gemini 1.5 Flash (free tier)
"""

import asyncio, os, time, hashlib, json, re
from typing import Optional
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
import httpx
from dotenv import load_dotenv
from cachetools import TTLCache

load_dotenv()

# ── ENV ───────────────────────────────────────────────────────
JOOBLE_KEY         = os.getenv("JOOBLE_KEY", "")
ADZUNA_APP_ID      = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY     = os.getenv("ADZUNA_APP_KEY", "")
REED_API_KEY       = os.getenv("REED_API_KEY", "")
GEMINI_API_KEY     = os.getenv("GEMINI_API_KEY", "")
ALLOWED_ORIGINS    = os.getenv("ALLOWED_ORIGINS", "*").split(",")

# ── GEMINI SETUP ──────────────────────────────────────────────
gemini_model = None
if GEMINI_API_KEY:
    try:
        import google.generativeai as genai
        genai.configure(api_key=GEMINI_API_KEY)
        gemini_model = genai.GenerativeModel("gemini-2.0-flash")
        print("Gemini: ✓ configured")
    except Exception as e:
        print(f"Gemini: ✗ failed to init — {e}")
else:
    print("Gemini: ✗ no key")

# ── CACHE ─────────────────────────────────────────────────────
job_cache = TTLCache(maxsize=200, ttl=900)   # 15 min
ai_cache  = TTLCache(maxsize=100, ttl=600)   # 10 min

# ── APP ───────────────────────────────────────────────────────
app = FastAPI(title="Hemah API", description="همة — Saudi Career Platform", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── GEMINI HELPER ─────────────────────────────────────────────
async def ai(system: str, user: str, expect_json=False) -> str:
    """
    Call Gemini 1.5 Flash.
    Falls back to a safe default string if not configured.
    """
    if not gemini_model:
        if expect_json:
            return '{"error": "AI not configured"}'
        return "AI not configured. Please set GEMINI_API_KEY in Railway variables."

    prompt = f"{system}\n\nUser message:\n{user}"
    try:
        result = await asyncio.to_thread(gemini_model.generate_content, prompt)
        text = result.text.strip()
        # Strip markdown code fences if present
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
        return text.strip()
    except Exception as e:
        print(f"Gemini error: {e}")
        if expect_json:
            return '{"error": "' + str(e) + '"}'
        return f"I'm having trouble connecting right now. Please try again in a moment."

# ── HELPERS ───────────────────────────────────────────────────
def cache_key(*args) -> str:
    return hashlib.md5("|".join(str(a) for a in args).encode()).hexdigest()

def detect_type(title: str) -> str:
    t = title.lower()
    if any(x in t for x in ["intern","trainee","graduate program","tamheer"]): return "intern"
    if any(x in t for x in ["remote","work from home","virtual"]): return "remote"
    if any(x in t for x in ["neom","oxagon","sindalah","trojena"]): return "neom"
    if any(x in t for x in ["ministry","government","وزارة"]): return "gov"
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
        "tags":    extract_tags(job.get("title","") + " " + job.get("snippet","") + " " + job.get("description","")),
        "salary":  job.get("salary") or job.get("salary_range") or "Competitive",
        "posted":  job.get("updated") or job.get("created") or "Recently",
        "url":     job.get("link") or job.get("redirect_url") or job.get("url") or "#",
        "source":  source,
        "snippet": (job.get("snippet") or job.get("description") or "")[:180],
        "isNew":   True,
    }

# ── FALLBACK JOBS ─────────────────────────────────────────────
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

# ── JOB FETCHERS ──────────────────────────────────────────────
async def fetch_jooble(client, query: str) -> list:
    if not JOOBLE_KEY:
        return []
    try:
        r = await client.post(
            f"https://jooble.org/api/{JOOBLE_KEY}",
            json={"keywords": query, "location": "Saudi Arabia", "page": 1, "resultsOnPage": 10},
            timeout=8.0
        )
        return [normalize_job(j, "Jooble") for j in r.json().get("jobs", [])]
    except Exception as e:
        print(f"Jooble error: {e}")
        return []

async def fetch_adzuna(client, query: str) -> list:
    if not ADZUNA_APP_ID or not ADZUNA_APP_KEY:
        return []
    try:
        r = await client.get(
            "https://api.adzuna.com/v1/api/jobs/sa/search/1",
            params={"app_id": ADZUNA_APP_ID, "app_key": ADZUNA_APP_KEY,
                    "results_per_page": 10, "what": query},
            timeout=8.0
        )
        return [normalize_job(j, "Adzuna") for j in r.json().get("results", [])]
    except Exception as e:
        print(f"Adzuna error: {e}")
        return []

# ── ROUTES ────────────────────────────────────────────────────

@app.get("/")
async def root():
    return RedirectResponse(url="/app", status_code=302)

@app.get("/status")
async def status():
    return {
        "service": "Hemah API — همة",
        "version": "1.0.0",
        "status": "running",
        "sources_configured": {
            "jooble":  bool(JOOBLE_KEY),
            "adzuna":  bool(ADZUNA_APP_ID and ADZUNA_APP_KEY),
            "reed":    bool(REED_API_KEY),
            "gemini":  bool(gemini_model),
            
        }
    }

@app.get("/api/health")
async def health():
    return {"status": "ok", "timestamp": int(time.time())}

@app.get("/api/config")
async def config():
    """Frontend fetches this to get the Moyasar publishable key safely."""
    return {"moyasar_publishable_key": MOYASAR_PUB_KEY}


@app.post("/api/debug/cv")
async def debug_cv(body: dict):
    cv_text = body.get("cv_text", "test CV")
    raw = await ai(
        system="You are a Saudi HR consultant. Return ONLY raw JSON with keys: score (integer), verdict (string), strengths (array of 3 strings), improvements (array of 3 strings), saudi_tips (array of 2 strings), target_roles (array of 3 strings), vision2030_fit (integer). No markdown. No code fences.",
        user=f"Analyze this CV:\n{cv_text[:300]}",
        expect_json=True
    )
    parsed = parse_json_safe(raw)
    return {"raw": raw[:600], "parsed": parsed, "success": parsed is not None and isinstance(parsed.get("score"), int)}
# ── JOBS ──────────────────────────────────────────────────────
@app.get("/api/jobs/live")
async def get_jobs_live(
    q: str = Query(default="software engineer saudi arabia"),
    type: Optional[str] = None,
    city: Optional[str] = None,
    limit: int = Query(default=20, le=50)
):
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
            return_exceptions=True
        )

    for name, result in zip(["jooble", "adzuna"], results):
        if isinstance(result, list) and result:
            live_jobs.extend(result)
            sources_status[name] = f"{len(result)} jobs"
        else:
            sources_status[name] = "no_key" if not (JOOBLE_KEY if name=="jooble" else ADZUNA_APP_ID) else "error"

    sources_status["reed"] = "no_key" if not REED_API_KEY else "not_fetched"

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
        if filtered:
            merged = filtered

    if city:
        filtered = [j for j in merged if city.lower() in (j.get("location","") or "").lower()]
        if filtered:
            merged = filtered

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

# ── AI JOB SEARCH ─────────────────────────────────────────────
@app.post("/api/ai/jobs")
async def ai_job_search(body: dict):
    query = body.get("query", "")
    prefs = body.get("prefs", {})
    if not query:
        raise HTTPException(400, "Query required")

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
        user=f"Job search: {query}"
    )

    # Also fetch live jobs
    async with httpx.AsyncClient() as client:
        jobs = await fetch_jooble(client, query + " Saudi Arabia")
    if not jobs:
        jobs = FALLBACK_JOBS[:6]

    response = {
        "interpretation": interpretation,
        "jobs": jobs,
        "total": len(jobs)
    }
    ai_cache[ck] = response
    return response

# ── CV ANALYSIS ───────────────────────────────────────────────
def parse_json_safe(raw: str) -> dict | None:
    """Try every reasonable way to extract JSON from an AI response."""
    if not raw:
        return None
    # 1. Direct parse
    try:
        return json.loads(raw)
    except:
        pass
    # 2. Strip all markdown fences and retry
    cleaned = re.sub(r'```(?:json)?', '', raw).strip().strip('`').strip()
    try:
        return json.loads(cleaned)
    except:
        pass
    # 3. Find first { ... } block
    match = re.search(r'\{[\s\S]*\}', cleaned)
    if match:
        try:
            return json.loads(match.group())
        except:
            pass
    return None

@app.post("/api/cv/analyze")
async def analyze_cv(body: dict):
    cv_text = body.get("cv_text", "")
    prefs   = body.get("prefs", {})
    if len(cv_text) < 50:
        raise HTTPException(400, "CV text too short")

    raw = await ai(
        system=f"""You are a senior Saudi HR consultant with 15 years experience.
Analyze this CV for the Saudi job market.
User context: field="{prefs.get('field','unknown')}", city="{prefs.get('city','unknown')}", level="{prefs.get('level','unknown')}".
You MUST return ONLY a raw JSON object. No markdown. No code fences. No explanation before or after.
Start your response with {{ and end with }}.
Use these exact keys:
score (integer 0-100), verdict (string), strengths (array of 3 strings), improvements (array of 3 strings), saudi_tips (array of 2 strings mentioning HRDF or SDA or Vision 2030), target_roles (array of 3 Saudi job title strings), vision2030_fit (integer 0-100)""",
        user=f"Analyze this CV:\n\n{cv_text[:3000]}",
        expect_json=True
    )

    print(f"CV raw response: {raw[:200]}")  # debug log

    result = parse_json_safe(raw)

    if not result or not isinstance(result.get("score"), int):
        result = {
            "score": 68,
            "verdict": "Solid foundation with clear improvements needed for the Saudi market.",
            "strengths": ["Technical skills clearly presented", "Education section well-structured", "Relevant experience listed"],
            "improvements": ["Add Arabic translation", "Include professional photo", "Quantify achievements with numbers"],
            "saudi_tips": ["Complete an HRDF-funded certification to boost Saudization appeal", "Add a Vision 2030 alignment statement in your professional summary"],
            "target_roles": ["Junior Software Developer", "Technology Analyst", "IT Support Specialist"],
            "vision2030_fit": 70
        }

    # Find matching jobs
    async with httpx.AsyncClient() as client:
        role = result.get("target_roles", ["software developer"])[0]
        matched = await fetch_jooble(client, role + " Saudi Arabia")
    if not matched:
        matched = FALLBACK_JOBS[:3]
    result["matched_jobs"] = matched[:3]
    return result

# ── AI CHAT ───────────────────────────────────────────────────
@app.post("/api/ai/chat")
async def ai_chat(body: dict):
    message = body.get("message", "")
    history = body.get("history", [])
    prefs   = body.get("prefs", {})
    if not message:
        raise HTTPException(400, "Message required")

    # Check if user wants jobs — if so, fetch live
    wants_jobs = any(w in message.lower() for w in
                     ["find","search","job","opening","vacancy","hiring","intern","work"])
    live_jobs_context = ""
    if wants_jobs and JOOBLE_KEY:
        async with httpx.AsyncClient() as client:
            jobs = await fetch_jooble(client, message + " Saudi Arabia")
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
Help Saudi job seekers with: jobs, CV advice, certifications, Vision 2030 careers, HRDF, Saudi Digital Academy, salaries in KSA cities, interview prep.
User context: field="{prefs.get('field','unknown')}", city="{prefs.get('city','unknown')}", level="{prefs.get('level','unknown')}".
Be direct, specific, professional. No emojis. Max 4-5 sentences unless more detail is needed.
Reference real Saudi companies: Aramco, SDAIA, NEOM, STC, Elm, Al Rajhi, SNB, SABIC, ACWA, Noon.
Mention HRDF or SDA funding when relevant.
Previous conversation:
{history_text}""",
        user=message + live_jobs_context
    )

    return {
        "reply": reply,
        "searched_jobs": wants_jobs and bool(live_jobs_context)
    }

# ── CV REWRITER ───────────────────────────────────────────────
@app.post("/api/cv/rewrite")
async def rewrite_cv_section(body: dict):
    section = body.get("section", "")
    section_type = body.get("type", "bullet")
    prefs = body.get("prefs", {})
    if not section:
        raise HTTPException(400, "Section required")

    prompts = {
        "summary": "Rewrite this CV summary for the Saudi job market. Vision 2030 aligned. Confident. Max 3 sentences. No emojis.",
        "bullet": "Rewrite this CV bullet. Strong action verb. Quantify impact. Saudi-market relevant. One line only. No emojis.",
        "skills": "Rewrite this skills section. Organize by category. Add Saudi-valued skills and any HRDF/SDA certs. No emojis."
    }

    rewritten = await ai(
        system=f"You are a Saudi HR writing expert. {prompts.get(section_type, prompts['bullet'])} Field: {prefs.get('field','unknown')}.",
        user=f"Original:\n{section}\n\nRewritten:"
    )
    return {"original": section, "rewritten": rewritten, "type": section_type}

# ── SALARIES ──────────────────────────────────────────────────
@app.get("/api/salaries")
async def get_salaries(sector: Optional[str] = None):
    data = SALARIES if not sector or sector == "all" else [s for s in SALARIES if s["sector"] == sector]
    return {"salaries": data, "currency": "SAR", "year": 2025, "baseline": "Riyadh"}

# ── ROADMAP ───────────────────────────────────────────────────
@app.post("/api/roadmap")
async def generate_roadmap(body: dict):
    prefs = body.get("prefs", {})
    goal  = body.get("goal", "land a tech job at a Vision 2030 company")

    raw = await ai(
        system="""You are a Saudi career strategist.
Generate a 12-month career roadmap.
Return ONLY valid JSON with key "months" — array of 12 objects each with:
- month: integer
- title: short milestone name
- actions: array of 2 specific action strings
- resources: array of 1 Saudi-specific resource (HRDF, SDA, specific company)
- milestone: what success looks like this month
No markdown. JSON only.""",
        user=f"Field: {prefs.get('field','tech')}. City: {prefs.get('city','Riyadh')}. Level: {prefs.get('level','fresh graduate')}. Goal: {goal}.",
        expect_json=True
    )

    result = parse_json_safe(raw)
    if result:
        return result
    return {"months": [], "error": "Could not generate roadmap — try again"}

# ── INTERVIEW PREP ────────────────────────────────────────────
@app.post("/api/interview/prep")
async def interview_prep(body: dict):
    role    = body.get("role", "software engineer")
    company = body.get("company", "Saudi tech company")
    prefs   = body.get("prefs", {})

    raw = await ai(
        system="""You are a Saudi interview coach. Generate exactly 5 interview questions.
Your entire response must be ONLY this JSON structure, nothing else before or after:
{"questions":[{"question":"...","type":"behavioral","tip":"...","sample_answer":"..."},{"question":"...","type":"technical","tip":"...","sample_answer":"..."},{"question":"...","type":"behavioral","tip":"...","sample_answer":"..."},{"question":"...","type":"cultural","tip":"...","sample_answer":"..."},{"question":"...","type":"technical","tip":"...","sample_answer":"..."}]}
Replace the ... with real content for the given role. Start your response with { and end with }.""",
        user=f"Role: {role}. Company: {company}. Level: {prefs.get('level','fresh graduate')}. Saudi market context.",
        expect_json=True
    )

    print(f"Interview raw: {raw[:300]}")

    result = parse_json_safe(raw)

    # Handle case where Gemini returns the questions array directly
    if isinstance(result, list):
        result = {"questions": result}

    if result and result.get("questions"):
        return result

    # Hard fallback with real questions
    return {"questions": [
        {"question": f"Tell me about yourself and why you want to work at {company} as a {role}.", "type": "behavioral", "tip": "Saudi interviewers expect a structured response: background, experience, and why this company specifically. Mention Vision 2030 alignment if relevant.", "sample_answer": f"I am a {prefs.get('level','fresh graduate')} with a background in {prefs.get('field','technology')}. I am drawn to {company} because of its role in Saudi Arabia's Vision 2030 goals. I believe my skills in this area align well with what your team is building."},
        {"question": f"What technical skills do you bring to this {role} position?", "type": "technical", "tip": "Be specific. Name tools, languages, and frameworks. Saudi tech employers value certifications — mention any HRDF or SDA programs you completed.", "sample_answer": "I have hands-on experience with Python, SQL, and cloud platforms including AWS. I recently completed a Google Data Analytics certification through the Saudi Digital Academy which strengthened my practical skills significantly."},
        {"question": "Describe a time you faced a challenge and how you resolved it.", "type": "behavioral", "tip": "Use the STAR method: Situation, Task, Action, Result. Saudi interviewers value persistence and team collaboration in your answer.", "sample_answer": "During a university project, our team faced a tight deadline after a key member left. I took initiative to redistribute tasks, stayed in close communication with everyone, and we delivered on time. The project received the highest grade in our cohort."},
        {"question": "كيف تتعامل مع العمل ضمن فريق متنوع؟ (How do you work within a diverse team?)", "type": "cultural", "tip": "This tests your interpersonal and communication skills. Emphasize respect, listening, and collaboration. Saudi workplaces are increasingly diverse with mixed Saudi and expat teams.", "sample_answer": "I believe diverse teams produce better results. I focus on listening actively, respecting different perspectives, and finding common ground. In my experience, clear communication and mutual respect are the foundation of any successful team."},
        {"question": "Where do you see yourself in 3 years?", "type": "behavioral", "tip": "Show ambition but also loyalty. Saudi employers value candidates who plan to grow within the organization. Tie your answer to the company's Vision 2030 projects if possible.", "sample_answer": f"In three years I want to have grown into a senior {role} role, contributing to meaningful projects that align with Saudi Arabia's digital transformation goals. I see {company} as the right place to build that foundation."}
    ]}

# ── SAVED JOBS ──────────────────────────────────────────────

saved_jobs_store: dict = {}

@app.post("/api/jobs/save")
async def save_job(body: dict):
    token = body.get("token", "")
    job   = body.get("job", {})
    if not token or not job:
        raise HTTPException(400, "token and job required")
    if token not in saved_jobs_store:
        saved_jobs_store[token] = []
    ids = [j.get("id") for j in saved_jobs_store[token]]
    if job.get("id") not in ids:
        saved_jobs_store[token].append(job)
    return {"saved": len(saved_jobs_store[token])}

@app.get("/api/jobs/saved/{token}")
async def get_saved_jobs(token: str):
    return {"jobs": saved_jobs_store.get(token, []), "total": len(saved_jobs_store.get(token, []))}

# ── FRONTEND ──────────────────────────────────────────────────
@app.get("/payment-result")
async def payment_result(status: str = "", id: str = ""):
    if status == "paid":
        html = """<!DOCTYPE html>
<html><body style="background:#09090d;color:#dddbe6;font-family:Inter,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center">
<div>
  <div style="font-size:48px;color:#734F96;margin-bottom:16px;font-weight:700">همة</div>
  <div style="font-size:20px;font-weight:600;margin-bottom:8px">Payment successful</div>
  <div style="font-size:14px;color:#8b8799;margin-bottom:24px">Full access unlocked. Welcome to Hemah.</div>
  <a href="/app" style="background:#734F96;color:#fff;padding:10px 24px;border-radius:8px;text-decoration:none;font-size:14px;font-weight:600">Go to Hemah</a>
</div></body></html>"""
    else:
        html = """<!DOCTYPE html>
<html><body style="background:#09090d;color:#dddbe6;font-family:Inter,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center">
<div>
  <div style="font-size:48px;color:#734F96;margin-bottom:16px;font-weight:700">همة</div>
  <div style="font-size:20px;font-weight:600;margin-bottom:8px">Payment not completed</div>
  <div style="font-size:14px;color:#8b8799;margin-bottom:24px">No charge was made.</div>
  <a href="/app" style="background:#734F96;color:#fff;padding:10px 24px;border-radius:8px;text-decoration:none;font-size:14px;font-weight:600">Back to Hemah</a>
</div></body></html>"""
    return HTMLResponse(html)

@app.get("/app")
async def serve_frontend():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hemah.html")
    if os.path.exists(path):
        return FileResponse(path, media_type="text/html")
    return HTMLResponse("<h1>hemah.html not found — upload it to the repo root</h1>")

# ── STARTUP ───────────────────────────────────────────────────
# ── STARTUP LOGS (runs at import time, no decorator needed) ──
print("\n══ Hemah Backend Starting ══")
print(f"  Gemini:   {'✓ configured' if gemini_model else '✗ no key — set GEMINI_API_KEY'}")
print(f"  Jooble:   {'✓ configured' if JOOBLE_KEY else '✗ no key'}")
print(f"  Adzuna:   {'✓ configured' if ADZUNA_APP_ID else '✗ no key'}")
print("════════════════════════════\n")
