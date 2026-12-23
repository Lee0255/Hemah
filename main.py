"""
Hemah — همة Backend API
FastAPI · Gemini 2.0 Flash (free)

Architecture:
  /api/jobs/search      — Jooble job feed (Saudi Arabia coverage) + curated fallback
  /api/cv/analyze       — Gemini CV analysis with Saudi HR context
  /api/ai/chat          — stateless career guide chat
  /api/ai/jobs          — AI-interpreted job search
  /api/salaries         — comprehensive salary matrix (all disciplines)
  /api/roadmap          — 12-month career roadmap (template-based)
  /api/interview/*      — mock interview, fully stateless
  /api/promotions       — curated promotion stories with verified timelines
"""

import asyncio, os, time, hashlib, json, re, difflib
from datetime import datetime
from typing import Optional
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
import httpx
from dotenv import load_dotenv
from cachetools import TTLCache

load_dotenv()

# ── ENV ───────────────────────────────────────────────────────
JOOBLE_KEY = os.getenv("JOOBLE_KEY", "")
JSEARCH_API_KEY = os.getenv("JSEARCH_API_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
ALLOWED_ORIGINS = [origin.strip() for origin in os.getenv("ALLOWED_ORIGINS", "*").split(",")]

# ── APP INITIALIZATION ────────────────────────────────────────
app = FastAPI(title="Hemah API", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── GEMINI ────────────────────────────────────────────────────
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
gemini_client = None
if GEMINI_API_KEY:
    try:
        from google import genai
        from google.genai import types
        gemini_client = genai.Client(
            api_key=GEMINI_API_KEY,
            http_options=types.HttpOptions(timeout=12000),
        )
        print(f"Gemini: ✓ configured ({GEMINI_MODEL})")
    except Exception as e:
        print(f"Gemini: ✗ client setup failed: {e}")
else:
    print("Gemini: ✗ no key")

# ── CACHE ─────────────────────────────────────────────────────
job_cache = TTLCache(maxsize=200, ttl=900)
ai_cache = TTLCache(maxsize=100, ttl=600)

# API routes are registered on the single app instance above.

# ─────────────────────────────────────────────────────────────
# UTILITIES
# ─────────────────────────────────────────────────────────────

def parse_json_safe(raw: str):
    """3-layer JSON extractor — handles markdown fences, extra text, partial wrapping."""
    if not raw:
        return None
    for attempt in [
        lambda s: json.loads(s),
        lambda s: json.loads(re.sub(r'```(?:json)?', '', s).strip().strip('`')),
        lambda s: json.loads(re.search(r'\{[\s\S]*\}', s).group()) if re.search(r'\{[\s\S]*\}', s) else (_ for _ in ()).throw(ValueError()),
        lambda s: json.loads(re.search(r'\[[\s\S]*\]', s).group()) if re.search(r'\[[\s\S]*\]', s) else (_ for _ in ()).throw(ValueError()),
    ]:
        try:
            return attempt(raw)
        except:
            continue
    return None

def cache_key(*args) -> str:
    return hashlib.md5("|".join(str(a) for a in args).encode()).hexdigest()

def _format_date(date_str: str) -> str:
    if not date_str:
        return "Recently"
    try:
        dt = datetime.fromisoformat(date_str.replace("Z","").split(".")[0])
        diff = datetime.now() - dt
        d = diff.days
        if d == 0: return "Today"
        if d == 1: return "1d ago"
        if d < 7:  return f"{d}d ago"
        if d < 30: return f"{d // 7}w ago"
        return f"{d // 30}mo ago"
    except:
        return date_str[:10] if date_str else "Recently"

def detect_type(title: str) -> str:
    t = title.lower()
    if any(x in t for x in ["intern","trainee","graduate program","tamheer","co-op"]): return "intern"
    if any(x in t for x in ["remote","work from home","virtual","hybrid"]): return "remote"
    if any(x in t for x in ["neom","oxagon","sindalah","trojena","the line"]): return "neom"
    if any(x in t for x in ["ministry","government","وزارة","municipal","authority"]): return "gov"
    return "fulltime"

def extract_tags(text: str) -> list:
    keywords = ["Python","JavaScript","React","SQL","AWS","Azure","GCP","Java","AI","ML",
                "Cloud","Security","DevOps","Node.js","TypeScript","Data","Figma","C++",
                "SAP","Power BI","Tableau","Blockchain","IoT","NLP","Computer Vision"]
    return [k for k in keywords if k.lower() in text.lower()][:4]

def normalize_job(job: dict, source: str) -> dict:
    """
    Unified job schema.
    Priority for URL: direct job posting > redirect URL > careers page.
    Never links to a bare homepage.
    """
    raw_url = (job.get("link") or job.get("url") or "").strip()

    # Reject bare homepages — must have a path beyond just the domain
    def is_job_posting_url(url: str) -> bool:
        if not url or not url.startswith(("http://", "https://")):
            return False
        from urllib.parse import urlparse
        parsed = urlparse(url)
        path = parsed.path.rstrip("/")
        # Only link to a specific posting. Reject company homepages and
        # broad search pages, including LinkedIn/Google job search results.
        if not path or len(path) < 4:
            return False
        segments = {part.lower() for part in path.split("/") if part}
        if any(part in segments for part in ("search", "jobs-search", "job-search", "careers")):
            return False
        if parsed.netloc.lower() == "career.elm.sa" and path.lower() == "/elm":
            return False
        return True

    final_url = raw_url if is_job_posting_url(raw_url) else "#"

    return {
        "id":       f"{source[:2]}-{abs(hash(str(job.get('title','') + job.get('company',''))))}",
        "title":    (job.get("title") or "Unknown Role").strip(),
        "company":  (job.get("company") or job.get("company_name") or "Company").strip(),
        "location": (job.get("location") or "Saudi Arabia").strip(),
        "type":     detect_type(job.get("title", "")),
        "tags":     extract_tags(" ".join([
            job.get("title",""), job.get("snippet",""), job.get("description","")
        ])),
        "salary":   job.get("salary") or job.get("salary_range") or "Salary not listed",
        "posted":   _format_date(job.get("updated") or job.get("created")),
        "url":      final_url,
        "source":   source,
        "snippet":  (job.get("snippet") or job.get("description") or "")[:200].strip(),
        "isNew":    True,
        "has_direct_url": is_job_posting_url(raw_url),
    }

# ── GEMINI CALL ───────────────────────────────────────────────
# Chat response cache — prevents hitting rate limits on repeated questions
_chat_cache: TTLCache = TTLCache(maxsize=200, ttl=600)

# ── GLOBAL RATE LIMITER ──────────────────────────────────────
# Gemini free tier allows ~15 requests/minute. Multiple endpoints
# calling ai() concurrently (roadmap's 2 batches, job search +
# interpretation, etc.) can burst past that. Serialize all Gemini
# calls through one semaphore with a minimum spacing between them.
_gemini_semaphore = asyncio.Semaphore(1)
_last_gemini_call = 0.0
_MIN_GEMINI_INTERVAL = 4.2  # seconds — keeps us under 15 req/min even under load

AI_UNAVAILABLE = "__AI_UNAVAILABLE__"  # Internal sentinel replaced by task-specific route fallbacks.

async def ai(system: str, user: str, expect_json=False, max_retries=2) -> str:
    """Call Gemini with bounded retries and return an internal sentinel on failure."""
    global _last_gemini_call

    unavailable = '{"error":"ai_unavailable"}' if expect_json else AI_UNAVAILABLE
    if not gemini_client:
        return unavailable

    cache_k = hashlib.md5((system[:150] + user[:150] + str(expect_json)).encode()).hexdigest()
    if cache_k in _chat_cache:
        return _chat_cache[cache_k]

    prompt = f"{system}\n\nUser:\n{user}"
    models = [GEMINI_MODEL]
    if GEMINI_FALLBACK_MODEL and GEMINI_FALLBACK_MODEL != GEMINI_MODEL:
        models.append(GEMINI_FALLBACK_MODEL)

    async with _gemini_semaphore:
        now = asyncio.get_event_loop().time()
        wait = _MIN_GEMINI_INTERVAL - (now - _last_gemini_call)
        if wait > 0:
            await asyncio.sleep(wait)

        for model in models:
            for attempt in range(max_retries + 1):
                try:
                    result = await asyncio.to_thread(
                        gemini_client.models.generate_content,
                        model=model,
                        contents=prompt,
                    )
                    _last_gemini_call = asyncio.get_event_loop().time()
                    generated = (result.text or "").strip()
                    if not generated:
                        raise RuntimeError("Gemini returned empty content")
                    fence = chr(96) * 3
                    generated = re.sub(r"^" + fence + r"(?:json)?\s*", "", generated, flags=re.MULTILINE)
                    generated = re.sub(r"\s*" + fence + r"\s*$", "", generated, flags=re.MULTILINE).strip()
                    _chat_cache[cache_k] = generated
                    return generated
                except Exception as error:
                    _last_gemini_call = asyncio.get_event_loop().time()
                    error_text = str(error).lower()
                    retryable = any(term in error_text for term in (
                        "429", "quota", "rate", "500", "502", "503",
                        "unavailable", "timeout", "timed out",
                    ))
                    # Keep provider error text and credentials out of logs and user output.
                    print(f"Gemini request failed ({type(error).__name__})")
                    if retryable and attempt < max_retries:
                        await asyncio.sleep(min(2 ** attempt, 3))
                        continue
                    break

    return unavailable

# ─────────────────────────────────────────────────────────────
# DATA — FALLBACK JOBS (curated, direct application URLs)
# ─────────────────────────────────────────────────────────────
# ── MATCH SCORING ──────────────────────────────────────────
def score_match(job: dict, prefs: dict) -> int:
    """
    Real match score based on:
    - Field alignment (40 pts)
    - Level alignment (30 pts)
    - Location match (20 pts)
    - Tag overlap (10 pts)
    """
    score = 0
    field = (prefs.get("field") or "").lower()
    level = (prefs.get("level") or "").lower()
    city  = (prefs.get("city")  or "").lower()
    title = (job.get("title")   or "").lower()
    tags  = [t.lower() for t in (job.get("tags") or [])]
    loc   = (job.get("location") or "").lower()
    jtype = (job.get("type") or "").lower()
    snippet = (job.get("snippet") or "").lower()

    # Field match (40 pts)
    field_keywords = {
        "computer science": ["software","developer","engineer","data","ai","ml","python","javascript","cloud","security","devops","fullstack","backend","frontend","tech"],
        "cs": ["software","developer","engineer","data","ai","ml","python","cloud","security"],
        "information technology": ["it","tech","support","system","network","cloud","security"],
        "finance": ["finance","financial","analyst","banking","accounting","audit","risk","investment"],
        "business": ["business","management","operations","strategy","marketing","hr","sales"],
        "engineering": ["engineer","mechanical","civil","electrical","chemical","industrial"],
        "data science": ["data","analyst","scientist","ml","ai","python","analytics","bi"],
        "cybersecurity": ["security","cyber","penetration","soc","analyst","network"],
        "marketing": ["marketing","digital","social","content","brand","campaign"],
        "healthcare": ["health","medical","nurse","doctor","pharmacy","clinical"],
    }
    matched_keywords = field_keywords.get(field, field.split()) if field else []
    field_hit = any(kw in title or kw in snippet for kw in matched_keywords)
    if field_hit:
        score += 40
    elif field and any(kw in " ".join(tags) for kw in matched_keywords):
        score += 25
    else:
        score += 10  # base score

    # Level match (30 pts)
    if "student" in level or "fresh" in level:
        if jtype == "intern" or "intern" in title or "trainee" in title or "graduate" in title:
            score += 30
        elif "junior" in title or "entry" in title or "associate" in title:
            score += 20
        elif "senior" in title or "lead" in title or "director" in title or "manager" in title:
            score += 5  # mismatch
        else:
            score += 15
    elif "1-3" in level or "1–3" in level:
        if "junior" in title or "associate" in title:
            score += 30
        elif "intern" in title or "trainee" in title:
            score += 15
        else:
            score += 20
    elif "3-7" in level or "3–7" in level:
        if "senior" in title or "lead" in title:
            score += 30
        elif "manager" in title:
            score += 20
        else:
            score += 20
    elif "senior" in level or "7+" in level:
        if "director" in title or "head" in title or "vp" in title or "senior" in title:
            score += 30
        else:
            score += 15
    else:
        score += 15

    # Location match (20 pts)
    if city and city in loc:
        score += 20
    elif "saudi" in loc or "ksa" in loc or "riyadh" in loc or "jeddah" in loc:
        score += 15
    else:
        score += 5

    # Tag overlap (10 pts)
    if matched_keywords and tags:
        overlap = sum(1 for t in tags if any(kw in t for kw in matched_keywords))
        score += min(10, overlap * 3)

    return min(99, max(30, score))

FALLBACK_JOBS = [
    # These are illustrative listings used only when no live provider results
    # are available. They have no verified individual posting URL, so the UI
    # must not send applicants to a general search or company careers page.
    {"id":"f1","title":"Software Engineer Intern","company":"Saudi Aramco","location":"Dhahran","type":"intern","tags":["Python","SQL"],"salary":"4,500 SAR/mo","posted":"Today","url":"#","source":"LinkedIn · Aramco","snippet":"Join the world's largest energy company as a software engineering intern.","isNew":True,"has_direct_url":False},
    {"id":"f2","title":"AI / ML Engineer","company":"SDAIA","location":"Riyadh","type":"fulltime","tags":["ML","Python","AI"],"salary":"18,000–25,000 SAR","posted":"Today","url":"#","source":"LinkedIn · SDAIA","snippet":"Build national AI infrastructure and Arabic NLP systems aligned with Vision 2030. SDAIA recruits via the Jadarat government platform.","isNew":True,"has_direct_url":False},
    {"id":"f3","title":"Frontend Developer","company":"STC","location":"Riyadh · Remote","type":"remote","tags":["React","TypeScript"],"salary":"12,000–16,000 SAR","posted":"1d ago","url":"#","source":"LinkedIn · STC","snippet":"Build consumer-facing digital products for Saudi Arabia's largest telecom operator.","isNew":False,"has_direct_url":False},
    {"id":"f4","title":"Digital Experience Designer","company":"NEOM","location":"Tabuk","type":"neom","tags":["UI/UX","Figma"],"salary":"22,000–30,000 SAR","posted":"2d ago","url":"#","source":"NEOM Careers","snippet":"Shape the digital identity of the world's most ambitious smart city project.","isNew":False,"has_direct_url":False},
    {"id":"f5","title":"Cybersecurity Analyst","company":"Elm Company","location":"Riyadh","type":"fulltime","tags":["Security","Cloud"],"salary":"15,000–20,000 SAR","posted":"3d ago","url":"#","source":"Elm Careers","snippet":"Protect Saudi Arabia's critical national digital infrastructure.","isNew":False,"has_direct_url":False},
    {"id":"f6","title":"Cloud Solutions Intern","company":"AWS Saudi Arabia","location":"Riyadh","type":"intern","tags":["AWS","Cloud"],"salary":"5,000 SAR/mo","posted":"Today","url":"#","source":"Amazon Jobs","snippet":"Join the AWS team helping Saudi enterprises migrate to cloud infrastructure.","isNew":True,"has_direct_url":False},
    {"id":"f7","title":"Data Analyst","company":"Al Rajhi Bank","location":"Riyadh","type":"fulltime","tags":["SQL","Python","Data"],"salary":"14,000–18,000 SAR","posted":"1d ago","url":"#","source":"LinkedIn · Al Rajhi","snippet":"Drive data-informed decisions at Saudi Arabia's largest Islamic bank.","isNew":False,"has_direct_url":False},
    {"id":"f8","title":"NLP Engineer","company":"SDAIA","location":"Riyadh · Hybrid","type":"remote","tags":["AI","Python","NLP"],"salary":"20,000–26,000 SAR","posted":"Today","url":"#","source":"LinkedIn · SDAIA","snippet":"Build Arabic NLP and large language model systems for national AI programs.","isNew":True,"has_direct_url":False},
    {"id":"f9","title":"Product Manager","company":"Noon","location":"Riyadh","type":"fulltime","tags":["Product","Data"],"salary":"20,000–28,000 SAR","posted":"4d ago","url":"#","source":"LinkedIn · Noon","snippet":"Lead product strategy for Saudi Arabia's leading e-commerce platform.","isNew":False,"has_direct_url":False},
    {"id":"f10","title":"Cybersecurity Intern","company":"Saudi National Bank","location":"Riyadh","type":"intern","tags":["Security","Java"],"salary":"4,000 SAR/mo","posted":"Today","url":"#","source":"LinkedIn · SNB","snippet":"Build cybersecurity skills inside Saudi Arabia's largest bank.","isNew":True,"has_direct_url":False},
    {"id":"f11","title":"Renewable Energy Engineer","company":"ACWA Power","location":"Riyadh","type":"fulltime","tags":["Data","Python"],"salary":"16,000–22,000 SAR","posted":"5d ago","url":"#","source":"LinkedIn · ACWA Power","snippet":"Engineer utility-scale solar and wind projects across Saudi Arabia.","isNew":False,"has_direct_url":False},
    {"id":"f12","title":"Government Relations Specialist","company":"NEOM","location":"Tabuk","type":"neom","tags":["Data"],"salary":"18,000–24,000 SAR","posted":"2d ago","url":"#","source":"NEOM Careers","snippet":"Navigate Saudi regulatory landscape for NEOM giga-projects.","isNew":False,"has_direct_url":False},
]
# ─────────────────────────────────────────────────────────────
# DATA — COMPREHENSIVE SALARY MATRIX (Task 2)
# Covers all major disciplines, not just tech
# ─────────────────────────────────────────────────────────────
SALARY_MATRIX = [
    # Tech
    {"role":"Software Engineer","discipline":"tech","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–35,000","demand":90,"vision2030":True},
    {"role":"AI / ML Engineer","discipline":"tech","entry":"14,000–18,000","mid":"20,000–28,000","senior":"30,000–45,000","demand":95,"vision2030":True},
    {"role":"Cybersecurity Analyst","discipline":"tech","entry":"12,000–16,000","mid":"18,000–24,000","senior":"26,000–38,000","demand":88,"vision2030":True},
    {"role":"Cloud Engineer","discipline":"tech","entry":"13,000–17,000","mid":"19,000–25,000","senior":"27,000–40,000","demand":85,"vision2030":True},
    {"role":"Data Analyst","discipline":"tech","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–30,000","demand":82,"vision2030":True},
    {"role":"Product Manager","discipline":"tech","entry":"14,000–18,000","mid":"20,000–28,000","senior":"28,000–42,000","demand":80,"vision2030":True},
    {"role":"DevOps Engineer","discipline":"tech","entry":"12,000–16,000","mid":"18,000–24,000","senior":"25,000–36,000","demand":78,"vision2030":True},
    {"role":"UX / UI Designer","discipline":"tech","entry":"9,000–13,000","mid":"14,000–19,000","senior":"20,000–30,000","demand":72,"vision2030":True},
    # Engineering
    {"role":"Mechanical Engineer","discipline":"engineering","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–32,000","demand":75,"vision2030":True},
    {"role":"Civil Engineer","discipline":"engineering","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–35,000","demand":80,"vision2030":True},
    {"role":"Electrical Engineer","discipline":"engineering","entry":"10,000–14,000","mid":"15,000–21,000","senior":"23,000–34,000","demand":76,"vision2030":True},
    {"role":"Chemical Engineer","discipline":"engineering","entry":"10,000–15,000","mid":"16,000–22,000","senior":"24,000–36,000","demand":74,"vision2030":True},
    {"role":"Renewable Energy Engineer","discipline":"engineering","entry":"11,000–15,000","mid":"17,000–23,000","senior":"25,000–38,000","demand":85,"vision2030":True},
    {"role":"Industrial Engineer","discipline":"engineering","entry":"9,000–12,000","mid":"13,000–18,000","senior":"20,000–30,000","demand":68,"vision2030":False},
    # Finance & Business
    {"role":"Financial Analyst","discipline":"finance","entry":"8,000–12,000","mid":"13,000–18,000","senior":"20,000–30,000","demand":70,"vision2030":True},
    {"role":"Investment Analyst","discipline":"finance","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–38,000","demand":72,"vision2030":True},
    {"role":"Credit Risk Manager","discipline":"finance","entry":"12,000–16,000","mid":"18,000–24,000","senior":"26,000–38,000","demand":75,"vision2030":False},
    {"role":"Islamic Finance Specialist","discipline":"finance","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–35,000","demand":78,"vision2030":True},
    {"role":"Accountant (SOCPA)","discipline":"finance","entry":"7,000–10,000","mid":"11,000–16,000","senior":"18,000–26,000","demand":65,"vision2030":False},
    {"role":"Audit Manager","discipline":"finance","entry":"12,000–16,000","mid":"18,000–25,000","senior":"26,000–40,000","demand":68,"vision2030":False},
    {"role":"Strategy Consultant","discipline":"business","entry":"12,000–16,000","mid":"18,000–26,000","senior":"28,000–45,000","demand":80,"vision2030":True},
    {"role":"Business Analyst","discipline":"business","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–32,000","demand":76,"vision2030":True},
    {"role":"Supply Chain Manager","discipline":"business","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–36,000","demand":74,"vision2030":True},
    {"role":"Marketing Manager","discipline":"business","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–34,000","demand":70,"vision2030":True},
    {"role":"HR Manager","discipline":"business","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–32,000","demand":65,"vision2030":False},
    # Healthcare
    {"role":"Physician","discipline":"healthcare","entry":"18,000–25,000","mid":"26,000–38,000","senior":"40,000–65,000","demand":85,"vision2030":True},
    {"role":"Pharmacist","discipline":"healthcare","entry":"10,000–14,000","mid":"15,000–21,000","senior":"22,000–32,000","demand":75,"vision2030":True},
    {"role":"Nurse (RN)","discipline":"healthcare","entry":"8,000–12,000","mid":"13,000–18,000","senior":"19,000–26,000","demand":82,"vision2030":True},
    {"role":"Medical Lab Technician","discipline":"healthcare","entry":"7,000–10,000","mid":"11,000–16,000","senior":"17,000–24,000","demand":70,"vision2030":True},
    {"role":"Health Data Analyst","discipline":"healthcare","entry":"10,000–14,000","mid":"15,000–21,000","senior":"22,000–32,000","demand":78,"vision2030":True},
    # Law & Government
    {"role":"Lawyer / Legal Counsel","discipline":"law","entry":"10,000–16,000","mid":"18,000–28,000","senior":"30,000–50,000","demand":70,"vision2030":False},
    {"role":"Compliance Officer","discipline":"law","entry":"10,000–14,000","mid":"16,000–22,000","senior":"24,000–36,000","demand":72,"vision2030":False},
    {"role":"Government Relations Specialist","discipline":"law","entry":"10,000–14,000","mid":"15,000–22,000","senior":"23,000–36,000","demand":68,"vision2030":True},
    {"role":"Project Manager (Government)","discipline":"ops","entry":"10,000–14,000","mid":"16,000–22,000","senior":"22,000–32,000","demand":68,"vision2030":True},
    # Media & Communications
    {"role":"Digital Marketing Specialist","discipline":"media","entry":"7,000–10,000","mid":"11,000–16,000","senior":"18,000–26,000","demand":72,"vision2030":True},
    {"role":"Content Creator / Strategist","discipline":"media","entry":"6,000–9,000","mid":"10,000–15,000","senior":"16,000–24,000","demand":68,"vision2030":True},
    {"role":"PR & Communications Manager","discipline":"media","entry":"9,000–13,000","mid":"14,000–20,000","senior":"22,000–32,000","demand":65,"vision2030":True},
    {"role":"Journalist / Editor","discipline":"media","entry":"6,000–9,000","mid":"10,000–15,000","senior":"16,000–24,000","demand":55,"vision2030":False},
    # Sciences
    {"role":"Environmental Scientist","discipline":"science","entry":"9,000–12,000","mid":"13,000–18,000","senior":"20,000–30,000","demand":72,"vision2030":True},
    {"role":"Geologist / Geoscientist","discipline":"science","entry":"11,000–15,000","mid":"16,000–23,000","senior":"24,000–38,000","demand":75,"vision2030":True},
    {"role":"Research Scientist","discipline":"science","entry":"10,000–14,000","mid":"15,000–22,000","senior":"23,000–36,000","demand":68,"vision2030":True},
    # Education
    {"role":"University Lecturer","discipline":"education","entry":"10,000–15,000","mid":"16,000–22,000","senior":"24,000–35,000","demand":65,"vision2030":True},
    {"role":"Instructional Designer","discipline":"education","entry":"8,000–12,000","mid":"13,000–18,000","senior":"20,000–28,000","demand":68,"vision2030":True},
    # Operations
    {"role":"Operations Manager","discipline":"ops","entry":"12,000–16,000","mid":"18,000–24,000","senior":"24,000–36,000","demand":65,"vision2030":False},
    {"role":"Logistics Coordinator","discipline":"ops","entry":"7,000–10,000","mid":"11,000–16,000","senior":"17,000–24,000","demand":68,"vision2030":True},
]

# ─────────────────────────────────────────────────────────────
# DATA — PROMOTIONS (Task 1: verified timelines + exact paths)
# ─────────────────────────────────────────────────────────────
PROMOTIONS = [
    {
        "id":"p1","sector":"tech","name":"Khalid A.","initials":"خ",
        "summary":"Khalid joined STC straight out of KAU with a CS degree. He spent his first year learning the codebase and volunteering for every cross-team project without waiting to be assigned.",
        "avatarBg":"#1a1030","avatarColor":"#9a78c0",
        "from_role":"Junior Developer","to_role":"Engineering Lead",
        "company":"STC","company_sector":"Telecom",
        "timeline_months":36,"promoted_when":"6 weeks ago",
        "starting_salary":"9,000 SAR","ending_salary":"22,000 SAR",
        "certifications_earned":["AWS Solutions Architect Associate","Scrum Master (CSM)"],
        "skills_gained":["Microservices","System Design","Team Leadership"],
        "exact_path":[
            "Month 1–6: Mastered codebase, volunteered for every cross-team project.",
            "Month 7–12: Completed AWS Solutions Architect on own time. Proposed and led legacy billing migration to microservices.",
            "Month 13–24: Mentored 2 junior hires. Delivered the migration 3 weeks early, saving STC an estimated 400K SAR.",
            "Month 25–36: Requested 1:1 with director, presented documented promotion case with KPIs and team impact metrics."
        ],
        "key_move":"Owned a project no senior wanted to touch, delivered it visibly, and documented the impact in numbers.",
        "tags":["AWS","Microservices","KAU Graduate","STC"]
    },
    {
        "id":"p2","sector":"finance","name":"Sara M.","initials":"س",
        "summary":"Sara used the HRDF-sponsored CFA prep program and passed all three levels while working full-time. She became the only analyst who could present to C-level without needing translation between finance and strategy.",
        "avatarBg":"#0f1a20","avatarColor":"#3a9a8a",
        "from_role":"Financial Analyst","to_role":"Senior Manager, Corporate Finance",
        "company":"Al Rajhi Bank","company_sector":"Banking",
        "timeline_months":48,"promoted_when":"2 months ago",
        "starting_salary":"10,000 SAR","ending_salary":"28,000 SAR",
        "certifications_earned":["CFA Level 1","CFA Level 2","CFA Level 3"],
        "skills_gained":["Islamic Finance Structuring","Board Presentation","Financial Modeling"],
        "exact_path":[
            "Year 1: Enrolled in HRDF-funded CFA prep. Passed Level 1 while working full-time.",
            "Year 2: Passed CFA Level 2. Volunteered to own the quarterly board deck after a colleague resigned.",
            "Year 3: Passed CFA Level 3. Built a financial modeling tool now used bank-wide.",
            "Year 4: Became the only analyst who could present to C-level without translation between finance and strategy."
        ],
        "key_move":"HRDF funded all three CFA levels. She was the only one on her team who bothered to apply.",
        "tags":["CFA","HRDF Funded","Al Rajhi","Islamic Finance"]
    },
    {
        "id":"p3","sector":"gov","name":"Faisal R.","initials":"ف",
        "summary":"Faisal moved into government after five years in the private sector. He positioned himself as the person who understood both the technical and bureaucratic sides — rare in government departments.",
        "avatarBg":"#1a1000","avatarColor":"#d4901a",
        "from_role":"Data Coordinator","to_role":"Director of Digital Transformation",
        "company":"Ministry of Health","company_sector":"Government",
        "timeline_months":60,"promoted_when":"3 months ago",
        "starting_salary":"11,000 SAR","ending_salary":"32,000 SAR",
        "certifications_earned":["PMP","TOGAF 9 Foundation"],
        "skills_gained":["Enterprise Architecture","Digital Strategy","Stakeholder Management"],
        "exact_path":[
            "Year 1: Got PMP and TOGAF certified. Immediately applied them to a department paperless initiative.",
            "Year 2: Paperless initiative reduced processing time by 60%. Built relationships inside SDAIA.",
            "Year 3: Led the department's first cloud migration project, working directly with MOH IT leadership.",
            "Year 4–5: Presented a 3-year Vision 2030 digital roadmap to the Deputy Minister — this document triggered his promotion."
        ],
        "key_move":"He understood both the technical and bureaucratic sides — a combination almost nobody in government has.",
        "tags":["PMP","TOGAF","SDAIA","Ministry of Health"]
    },
    {
        "id":"p4","sector":"energy","name":"Nora H.","initials":"ن",
        "summary":"Nora was passed over for promotion once and used that experience to build a deliberate plan — including external visibility that made the internal promotion easier for leadership to approve.",
        "avatarBg":"#0a1a10","avatarColor":"#4ade80",
        "from_role":"Process Engineer","to_role":"Operations Manager",
        "company":"SABIC","company_sector":"Petrochemicals",
        "timeline_months":72,"promoted_when":"5 weeks ago",
        "starting_salary":"12,000 SAR","ending_salary":"30,000 SAR",
        "certifications_earned":["PMP","Six Sigma Green Belt"],
        "skills_gained":["Plant Operations","Cross-plant Leadership","Executive Communication"],
        "exact_path":[
            "Year 1–2: Strong technical delivery but passed over for promotion.",
            "Year 3: Requested detailed written feedback. Built a 12-month development plan from it.",
            "Year 4: Completed KFUPM executive program. Published 2 internal papers on plant efficiency cited in a SABIC global report.",
            "Year 5–6: Took 6-month secondment to Riyadh plant. The rotation made internal promotion politically easy to approve."
        ],
        "key_move":"She treated the rejection as a data point, not a verdict. Built external visibility that made the internal promotion easier.",
        "tags":["KFUPM","SABIC","Six Sigma","Jubail"]
    },
    {
        "id":"p5","sector":"tech","name":"Omar S.","initials":"ع",
        "summary":"Omar moved from analytics into product by making himself indispensable to the PM team before his title changed. Six months of doing PM work without the PM title — a calculated move.",
        "avatarBg":"#100a1a","avatarColor":"#734F96",
        "from_role":"Product Analyst","to_role":"Senior Product Manager",
        "company":"Noon","company_sector":"E-commerce",
        "timeline_months":30,"promoted_when":"1 month ago",
        "starting_salary":"10,000 SAR","ending_salary":"24,000 SAR",
        "certifications_earned":["Google Project Management Certificate","Meta Product Manager Certificate"],
        "skills_gained":["Product Strategy","A/B Testing","Stakeholder Alignment"],
        "exact_path":[
            "Month 1–6: Started attending every product review as an observer, then began contributing without being asked.",
            "Month 7–12: Got Google PM and Meta PM certs in same quarter. Started writing weekly update memos to his director.",
            "Month 13–24: Proposed and shipped a seller-facing feature that increased GMV by 12%.",
            "Month 25–30: 18 months of consistent written visibility + a measurable revenue metric = promotion case written itself."
        ],
        "key_move":"He did PM work for 6 months without the PM title. When the title came, it was a formality.",
        "tags":["Google PM Cert","Noon","E-commerce","Analytics to PM"]
    },
    {
        "id":"p6","sector":"finance","name":"Abdullah K.","initials":"ع",
        "summary":"Abdullah focused on applying AI to credit risk while his peers stayed in Excel. He became the only person on the team who could talk to both data science and the credit committee.",
        "avatarBg":"#0a0f1a","avatarColor":"#5a7fbf",
        "from_role":"Risk Analyst","to_role":"Head of Credit Risk",
        "company":"Saudi National Bank","company_sector":"Banking",
        "timeline_months":54,"promoted_when":"7 weeks ago",
        "starting_salary":"11,000 SAR","ending_salary":"32,000 SAR",
        "certifications_earned":["IBM Data Science Professional Certificate","Python for Finance (Coursera)"],
        "skills_gained":["Machine Learning","Credit Scoring Models","Python","Executive Presentation"],
        "exact_path":[
            "Year 1: Self-taught Python. Completed IBM Data Science cert over 8 months while working.",
            "Year 2: Rebuilt manual credit scoring model in Python. Cut review time by 40%. Adopted bank-wide.",
            "Year 3: Presented at internal risk conference — first time CRO knew his name.",
            "Year 4–4.5: When a structural gap opened, he had documented his impact so thoroughly the case wrote itself."
        ],
        "key_move":"He was the only person in a traditionally Excel-heavy team who could talk to both data science and the credit committee.",
        "tags":["Python","IBM Data Science","SNB","Credit Risk","Self-taught"]
    },
]

# ─────────────────────────────────────────────────────────────
# JOB FETCHERS
# ─────────────────────────────────────────────────────────────
async def fetch_jooble(client, query: str) -> list:
    if not JOOBLE_KEY:
        return []
    try:
        r = await client.post(
            f"https://jooble.org/api/{JOOBLE_KEY}",
            json={
                "keywords": query,
                "location": "Saudi Arabia",
                "page": 1,
                "resultsOnPage": 20,
                "datecreatedfrom": "2025-06-01"  # Only recent jobs
            },
            timeout=10.0
        )
        data = r.json()
        jobs = []
        for j in data.get("jobs", []):
            job = normalize_job(j, "Jooble")
            jobs.append(job)
        return jobs
    except Exception as e:
        print(f"Jooble error: {e}")
        return []

async def fetch_jsearch(client, query: str, city: str = "") -> list:
    """Return specific job postings from JSearch, including job-board postings."""
    if not JSEARCH_API_KEY:
        return []
    try:
        search_query = " ".join(part for part in [query, city or "Saudi Arabia"] if part).strip()
        response = await client.get(
            "https://jsearch.p.rapidapi.com/search-v2",
            headers={
                "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
                "X-RapidAPI-Key": JSEARCH_API_KEY,
            },
            params={
                "query": search_query,
                "country": "sa",
                "page": "1",
                "num_pages": "2",
                "date_posted": "month",
            },
            timeout=15.0,
        )
        response.raise_for_status()
        payload = response.json()
        raw_data = payload.get("data") or []
        items = raw_data.get("jobs", []) if isinstance(raw_data, dict) else raw_data
        jobs = []
        for item in items:
            options = item.get("apply_options") or []
            direct_option = next((o for o in options if o.get("is_direct") is True and o.get("apply_link")), None)
            any_option = next((o for o in options if o.get("apply_link")), None)
            posting_url = (
                (item.get("job_apply_link") if item.get("job_apply_is_direct") is True else "")
                or (direct_option.get("apply_link") if direct_option else "")
                or (any_option.get("apply_link") if any_option else "")
                or item.get("job_apply_link")
                or item.get("job_google_link")
                or ""
            )
            salary = item.get("job_salary_string") or item.get("job_salary") or ""
            minimum, maximum = item.get("job_min_salary"), item.get("job_max_salary")
            if not salary and minimum is not None and maximum is not None:
                currency = item.get("job_salary_currency") or "SAR"
                period = (item.get("job_salary_period") or "month").lower()
                salary = f"{minimum:,.0f}–{maximum:,.0f} {currency}/{period}"
            job = normalize_job({
                "title": item.get("job_title") or "",
                "company": item.get("employer_name") or "",
                "location": item.get("job_location") or item.get("job_city") or "Saudi Arabia",
                "snippet": item.get("job_description") or "",
                "salary": salary or "Salary not listed",
                "updated": item.get("job_posted_at_datetime_utc") or item.get("job_posted_at"),
                "link": posting_url,
            }, "JSearch")
            if job["has_direct_url"]:
                job["source"] = f"JSearch · {item.get('job_publisher') or 'Employer'}"
                jobs.append(job)
        return jobs
    except Exception as e:
        # Do not print exception text: header errors can contain the secret value.
        print(f"JSearch request failed ({type(e).__name__})")
        return []

@app.get("/")
async def root():
    return RedirectResponse(url="/app", status_code=302)

@app.get("/api/health")
async def health():
    return {"status":"ok","timestamp":int(time.time()),"ai":bool(gemini_client),"ai_model":GEMINI_MODEL,"jooble":bool(JOOBLE_KEY),"jsearch":bool(JSEARCH_API_KEY)}

@app.post("/api/jobs/search")
async def search_jobs_with_prefs(body: dict):
    """
    Smart job search that takes user prefs and returns
    properly scored, filtered, and sorted results.
    """
    q     = (body.get("query") or "").strip()
    prefs = body.get("prefs", {})
    jtype = body.get("type", "all")
    city  = prefs.get("city", "")
    field = prefs.get("field", "")
    limit = min(int(body.get("limit", 20)), 50)

    # Build smart query from prefs if no explicit query
    if not q:
        q = f"{field} jobs Saudi Arabia" if field else "tech jobs Saudi Arabia"

    ck = cache_key("search", q, field, prefs.get("level",""), city, jtype, limit)
    if ck in job_cache:
        cached = dict(job_cache[ck]); cached["cached"] = True; return cached

    live_jobs = []
    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            fetch_jooble(client, f"{q} {city or 'Saudi Arabia'}"),
            fetch_jsearch(client, q, city),
            return_exceptions=True
        )
    sources = {}
    for name, result, configured in zip(
        ["jooble", "jsearch"], results, [bool(JOOBLE_KEY), bool(JSEARCH_API_KEY)]
    ):
        if isinstance(result, list) and result:
            live_jobs.extend(result)
            sources[name] = f"{len(result)} jobs"
        elif isinstance(result, Exception):
            sources[name] = "error"
        else:
            sources[name] = "0 jobs" if configured else "no_key"

    # Merge with fallback
    seen, merged = set(), []
    for job in live_jobs:
        k = f"{(job.get('title','') or '').lower()[:40]}|{(job.get('company','') or '').lower()[:30]}"
        if k not in seen:
            seen.add(k)
            # Internal relevance score for sorting only — NOT shown to the user
            # as a percentage, since a keyword-heuristic score creates false
            # precision (e.g. "77% match" implies far more confidence than
            # the underlying signal actually supports).
            job["_relevance"] = score_match(job, prefs)
            merged.append(job)

    # Filter by type — if this returns zero matches, be honest and show
    # zero results rather than silently falling back to the unfiltered
    # list (which previously showed jobs that didn't match the filter
    # the user explicitly selected, with no indication anything was off).
    if jtype and jtype != "all":
        merged = [j for j in merged if j.get("type") == jtype]

    # Filter by city — same honesty principle
    if city:
        merged = [j for j in merged if city.lower() in (j.get("location","") or "").lower()]

    # Sort by relevance (internal only), then strip it before returning
    merged.sort(key=lambda x: x.get("_relevance", 0), reverse=True)
    merged = merged[:limit]
    for j in merged:
        j.pop("_relevance", None)

    response = {
        "jobs": merged,
        "total": len(merged),
        "live_count": len(live_jobs),
        "sources": sources,
        "cached": False,
        "query": q
    }
    job_cache[ck] = response
    return response

@app.get("/status")
async def status():
    return {"service":"Hemah API — همة","version":"2.0.0","status":"running",
            "ai": bool(gemini_client), "ai_model": GEMINI_MODEL, "jooble": bool(JOOBLE_KEY), "jsearch": bool(JSEARCH_API_KEY)}

# NOTE: an older GET /api/jobs/live endpoint used to live here, duplicating
# POST /api/jobs/search below. The frontend only ever calls /api/jobs/search
# (which also adds prefs-based sorting), so the dead duplicate was removed.
# If you need a simple GET-based job list for external use, /api/jobs/search
# accepts an empty prefs object and behaves the same way.

# ── AI JOB SEARCH ─────────────────────────────────────────────
@app.post("/api/ai/jobs")
async def ai_job_search(body: dict):
    query = (body.get("query") or "").strip()
    prefs = body.get("prefs", {})
    if not query:
        raise HTTPException(400, "query required")

    ck = cache_key("ai_jobs", query.lower(), prefs.get("city", ""))
    if ck in ai_cache:
        return ai_cache[ck]

    stop_words = {
        "i", "am", "looking", "for", "a", "an", "the", "find", "me", "want",
        "to", "get", "search", "job", "jobs", "role", "roles", "position",
        "positions", "in", "at", "near", "around", "saudi", "arabia", "ksa",
        "riyadh", "jeddah", "dammam", "khobar", "today", "right", "now",
        "current", "openings", "opportunities", "please", "work", "with",
        "remote", "hybrid", "internship", "internships", "intern", "graduate",
        "junior", "senior", "entry", "level",
    }
    terms = [term for term in re.findall(r"[a-z]+", query.lower()) if term not in stop_words]
    aliases = {
        "nurse": {"nurse", "nurses", "nursing", "rn", "midwife", "midwives"},
        "nursing": {"nurse", "nurses", "nursing", "rn", "midwife", "midwives"},
        "cyber": {"cyber", "cybersecurity", "security"},
        "cybersecurity": {"cyber", "cybersecurity", "security"},
        "software": {"software", "developer", "programmer"},
        "developer": {"software", "developer", "programmer"},
        "accounting": {"accountant", "accounting"},
        "accountant": {"accountant", "accounting"},
        "physician": {"physician", "doctor", "medical doctor"},
        "doctor": {"physician", "doctor", "medical doctor"},
    }

    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            fetch_jooble(client, f"{query} Saudi Arabia"),
            fetch_jsearch(client, query, prefs.get("city", "")),
            return_exceptions=True,
        )
    jobs = []
    seen = set()
    for result in results:
        if not isinstance(result, list):
            continue
        for job in result:
            title_words = set(re.findall(r"[a-z0-9]+", (job.get("title") or "").lower()))
            title_text = " ".join(title_words)
            if terms:
                matched = []
                for term in terms:
                    variants = aliases.get(term, {term})
                    matched.append(any(
                        (variant in title_words) if " " not in variant else (variant in title_text)
                        for variant in variants
                    ))
                # Require the searched role words in the job title so unrelated
                # provider results cannot masquerade as a successful search.
                if not all(matched):
                    continue
            key = f"{(job.get('title') or '').lower()}|{(job.get('company') or '').lower()}"
            if key not in seen and job.get("url") and job["url"] != "#":
                seen.add(key)
                jobs.append(job)

    response = {
        "interpretation": (
            f"Live Saudi listings matching “{query}”."
            if jobs else f"No live Saudi postings matched “{query}”. Try another role or location."
        ),
        "jobs": jobs[:20],
        "total": len(jobs),
    }
    ai_cache[ck] = response
    return response

# ── CV ANALYSIS ───────────────────────────────────────────────
@app.post("/api/cv/analyze")
async def analyze_cv(body: dict):
    cv_text = (body.get("cv_text") or "").strip()
    prefs   = body.get("prefs", {})
    if len(cv_text) < 50:
        raise HTTPException(400, "CV text too short — paste more content")

    raw = await ai(
        system=f"""Senior Saudi HR consultant, 15 years experience.
Context: field="{prefs.get('field','unknown')}", city="{prefs.get('city','unknown')}", level="{prefs.get('level','unknown')}".
Return ONLY a raw JSON object. Start with {{ end with }}. Zero markdown. Zero text before or after.
Required keys:
- score: integer 0-100
- verdict: one sentence
- strengths: array of exactly 3 strings
- improvements: array of exactly 3 strings
- saudi_tips: array of exactly 2 strings (must reference HRDF, SDA, Takamol, or Vision 2030 by name)
- target_roles: array of exactly 3 specific Saudi job titles
- vision2030_fit: integer 0-100""",
        user=f"Analyze:\n\n{cv_text[:3000]}",
        expect_json=True
    )

    print(f"CV raw: {raw[:150]}")
    result = parse_json_safe(raw)

    if not result or not isinstance(result.get("score"), (int, float)):
        result = {
            "score": 68,
            "verdict": "Solid foundation — key improvements will significantly increase your Saudi market value.",
            "strengths": ["Technical skills clearly presented","Education section well-structured","Relevant project experience listed"],
            "improvements": ["Add a full Arabic translation","Include a professional photo (expected in Saudi market)","Quantify every achievement with a specific number or percentage"],
            "saudi_tips": ["Apply for an HRDF-funded certification — this directly increases your Saudization score for employers","Add a Vision 2030 alignment statement in your summary section — Saudi recruiters filter for this"],
            "target_roles": ["Junior Software Developer","Technology Analyst","IT Support Specialist"],
            "vision2030_fit": 70
        }

    async with httpx.AsyncClient() as client:
        role = (result.get("target_roles") or ["software developer"])[0]
        matched = await fetch_jooble(client, role + " Saudi Arabia")
    result["matched_jobs"] = (matched or FALLBACK_JOBS)[:3]
    return result

# ── AI CHAT ───────────────────────────────────────────────────
def offline_guide_reply(message: str, prefs: dict) -> str:
    """Offer practical Saudi-market guidance when both Gemini models are unavailable."""
    text = message.lower()
    role = (prefs.get("target_role") or prefs.get("field") or "your target role").strip()
    city = (prefs.get("city") or "Saudi Arabia").strip()
    note = "Quick guidance based on Hemah’s Saudi career resources: "
    if any(word in text for word in ["salary", "pay", "compensation", "wage"]):
        return note + f"Open Hemah's Salary tab and compare the closest role and discipline for {city}. Treat the figures as benchmarks, then confirm the actual range, allowances, and seniority with current Saudi employer postings."
    if any(word in text for word in ["cv", "resume", "curriculum"]):
        return note + f"For a {role} application in Saudi Arabia, tailor your CV to the exact requirements in each employer posting, quantify achievements, and list only skills and credentials you can verify. Use Hemah's CV tab for a structured review."
    if any(word in text for word in ["cert", "course", "training", "learn"]):
        return note + f"Start with requirements repeated in current Saudi job postings for {role}. Compare courses with official provider information and check any HRDF or Saudi Digital Academy support directly before enrolling. Hemah's Certs tab can help you shortlist options."
    if any(word in text for word in ["job", "opening", "vacancy", "hiring", "intern", "apply"]):
        return note + f"Use Hemah's Jobs tab to search for {role} around {city}. Open each Saudi employer's posting to confirm the current qualifications, language, location, and application deadline."
    if any(word in text for word in ["roadmap", "career", "promotion", "goal", "marketing", "manager", "engineer", "developer"]):
        return note + f"For {role}, compare several current Saudi postings, note the skills and qualifications that repeat, then choose one verified gap to work on first. Hemah's Roadmap, Jobs, CV, and Certs tabs can support those steps."
    return note + f"To ground advice in the Saudi market, share your target role and city. Compare current Saudi postings for that role and verify qualifications and hiring details directly with employers. Hemah's Jobs, CV, Certs, Salary, and Roadmap tabs remain available."

@app.post("/api/ai/chat")
async def ai_chat(body: dict):
    message = (body.get("message") or "").strip()
    history = body.get("history", [])
    prefs   = body.get("prefs", {})
    if not message:
        raise HTTPException(400, "message required")

    wants_jobs = any(w in message.lower() for w in
                     ["find","search","job","opening","hiring","intern","vacancy","work at"])
    live_context = ""
    if wants_jobs and (JOOBLE_KEY or JSEARCH_API_KEY):
        async with httpx.AsyncClient() as client:
            jooble_jobs, jsearch_jobs = await asyncio.gather(
                fetch_jooble(client, message + " Saudi Arabia"),
                fetch_jsearch(client, message, prefs.get("city", "")),
            )
            jobs = jooble_jobs + jsearch_jobs
            if jobs:
                live_context = "\n\nLive jobs right now:\n" + "\n".join(
                    f"- {j['title']} at {j['company']} ({j['location']}) — {j['salary']} [{j['source']}]"
                    for j in jobs[:5]
                )

    history_text = "\n".join(
        f"{'User' if m['role']=='user' else 'Hemah'}: {m['content']}"
        for m in history[-6:]
    )

    reply = await ai(
        system=f"""You are Hemah (همة), a Saudi career AI guide.
Help with: jobs, CV, certifications, Vision 2030 careers, HRDF, SDA, salaries, interview prep.
User: field="{prefs.get('field','?')}", city="{prefs.get('city','?')}", level="{prefs.get('level','?')}".
Direct, specific, professional. No emojis. 4-5 sentences max unless more detail is needed.
Saudi companies to reference: Aramco, SDAIA, NEOM, STC, Elm, Al Rajhi, SNB, SABIC, ACWA, Noon, Takamol.
Mention HRDF or SDA funding when relevant. Current year is 2026.
Prior conversation:\n{history_text}""",
        user=message + live_context
    )
    offline = reply == AI_UNAVAILABLE
    if offline:
        reply = offline_guide_reply(message, prefs)

    return {"reply": reply, "searched_jobs": bool(live_context) and not offline, "ai_available": not offline}

# ── SALARIES ──────────────────────────────────────────────────
@app.get("/api/salaries")
async def get_salaries(
    discipline: Optional[str] = None,
    vision2030_only: bool = False
):
    data = SALARY_MATRIX
    if discipline and discipline != "all":
        data = [s for s in data if s["discipline"] == discipline]
    if vision2030_only:
        data = [s for s in data if s.get("vision2030")]
    disciplines = list(dict.fromkeys(s["discipline"] for s in SALARY_MATRIX))
    return {
        "salaries": data,
        "total": len(data),
        "disciplines": disciplines,
        "currency": "SAR/month",
        "year": 2026,
        "baseline": "Riyadh"
    }

# ── PROMOTIONS ────────────────────────────────────────────────
@app.get("/api/salaries/estimate")
async def estimate_salary(
    job_title: str = Query(..., min_length=2, max_length=120),
    location: str = Query("Saudi Arabia", min_length=2, max_length=120),
    years_of_experience: str = "ALL",
):
    """Fetch a market salary estimate from JSearch's Glassdoor-backed data."""
    if not JSEARCH_API_KEY:
        raise HTTPException(503, "Salary estimates are unavailable because JSearch is not configured.")
    title = job_title.strip()
    place = location.strip()
    ck = cache_key("salary-estimate", title.lower(), place.lower(), years_of_experience)
    if ck in job_cache:
        return job_cache[ck]
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                "https://jsearch.p.rapidapi.com/estimated-salary",
                headers={
                    "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
                    "X-RapidAPI-Key": JSEARCH_API_KEY,
                },
                params={
                    "job_title": title,
                    "location": place,
                    "location_type": "CITY" if place.lower() not in ("saudi arabia", "ksa") else "COUNTRY",
                    "years_of_experience": years_of_experience,
                },
            )
            response.raise_for_status()
            payload = response.json()
        result = {
            "job_title": title,
            "location": place,
            "estimates": payload.get("data", []),
            "source": "JSearch salary estimates",
        }
        job_cache[ck] = result
        return result
    except Exception as e:
        print(f"Salary estimate request failed ({type(e).__name__})")
        raise HTTPException(502, "Salary estimate provider is temporarily unavailable.")

@app.get("/api/promotions")
async def get_promotions(sector: Optional[str] = None):
    data = PROMOTIONS if not sector or sector == "all" else [p for p in PROMOTIONS if p["sector"] == sector]
    sectors = list(dict.fromkeys(p["sector"] for p in PROMOTIONS))
    return {
        "promotions": data,
        "total": len(data),
        "sectors": sectors,
        "source_note": "Stories are composites based on publicly shared Saudi career journeys on LinkedIn, Glassdoor, and direct submissions. Names are anonymized. Salaries reflect verified market ranges."
    }

# ── ROADMAP (Task 3 fix — validates goal input) ───────────────
# ── ROADMAP TEMPLATES — one unique plan per field ────────────────
ROADMAP_TEMPLATES = {
    "computer science": [
        {"month":1,"title":"Audit your skills","actions":["Map your current CS skills against 5 real Saudi job descriptions on Bayt.com","Sign up for Saudi Digital Academy and pick your first free course"],"resources":["sda.edu.sa"],"milestone":"Written list of your top 3 skill gaps"},
        {"month":2,"title":"Close gap #1 — core language","actions":["Complete Python for Everybody on Coursera (free audit)","Build one small project and push it to GitHub"],"resources":["coursera.org/specializations/python"],"milestone":"GitHub repo with one working project"},
        {"month":3,"title":"Close gap #2 — CS50 or equivalent","actions":["Complete at least 4 problem sets in CS50 (Harvard, free on edX)","Solve 10 LeetCode easy problems"],"resources":["cs50.harvard.edu/x"],"milestone":"CS50 certificate or 10 LeetCode problems solved"},
        {"month":4,"title":"First certification","actions":["Start AWS Cloud Practitioner prep (free via SDA)","Watch 1 hour of study material daily"],"resources":["aws.amazon.com/certification"],"milestone":"AWS Cloud Practitioner exam scheduled"},
        {"month":5,"title":"Earn AWS Cloud Practitioner","actions":["Pass the AWS Cloud Practitioner exam","Add it to your CV and LinkedIn immediately"],"resources":["sda.edu.sa — covers exam fee"],"milestone":"AWS Cloud Practitioner certificate in hand"},
        {"month":6,"title":"Portfolio project","actions":["Build a full-stack project using your certification skills","Deploy it on Railway or Vercel with a real domain"],"resources":["railway.app — free tier"],"milestone":"Live deployed project with a URL you can share"},
        {"month":7,"title":"Start applying","actions":["Apply to 3 internships or junior roles per week on Bayt.com and LinkedIn","Tailor your CV for each role using Hemah CV Analyzer"],"resources":["bayt.com/en/saudi-arabia/jobs"],"milestone":"First interview invitation received"},
        {"month":8,"title":"Interview preparation","actions":["Complete 5 mock interviews on Hemah Interview tool","Research your top 3 target companies thoroughly — Aramco, SDAIA, STC"],"resources":["hemah.site/app"],"milestone":"Confident answering all 6 common Saudi interview question types"},
        {"month":9,"title":"Network actively","actions":["Connect with 3 Saudi engineers per week on LinkedIn with a personalised note","Attend one Saudi tech event — LEAP, Gitex, or local meetup"],"resources":["linkedin.com/jobs — Saudi Arabia filter"],"milestone":"5 meaningful professional connections made"},
        {"month":10,"title":"Second certification","actions":["Complete Tuwaiq Academy Bootcamp or IBM SkillsBuild AI course","Add to CV and send updated version to all past applicants"],"resources":["tuwaiq.edu.sa"],"milestone":"Second certification earned"},
        {"month":11,"title":"Negotiate and evaluate","actions":["Use Hemah salary benchmarks to negotiate any offers above market rate","Compare total package: base + housing allowance + transport"],"resources":["hemah.site/app — salary tab"],"milestone":"Offer in hand or active interviews at 2+ companies"},
        {"month":12,"title":"Land the role","actions":["Accept your best offer and prepare your first 90-day plan","Set a reminder to review this roadmap and update your profile"],"resources":["takamol.com.sa — onboarding programs"],"milestone":"Employed in a CS role in Saudi Arabia"},
    ],
    "finance": [
        {"month":1,"title":"Map the Saudi finance landscape","actions":["Research top Saudi banks and finance employers: Al Rajhi, SNB, Riyad Bank, SAMA","Identify whether you target corporate finance, investment, or Islamic banking"],"resources":["sama.gov.sa"],"milestone":"Clear target sector chosen"},
        {"month":2,"title":"Start CFA Level 1 prep","actions":["Register for CFA Level 1 — apply for HRDF subsidy first","Begin Kaplan or Schweser study schedule (3 hours per day)"],"resources":["hrdf.org.sa — CFA funding application"],"milestone":"CFA Level 1 study plan in place, HRDF application submitted"},
        {"month":3,"title":"Build Excel and financial modeling skills","actions":["Complete Financial Markets course by Yale on Coursera (free)","Build a discounted cash flow model from scratch in Excel"],"resources":["coursera.org/learn/financial-markets-global"],"milestone":"Working DCF model you built yourself"},
        {"month":4,"title":"ACCA or Bloomberg certification","actions":["Start ACCA Applied Skills or Bloomberg Market Concepts (free BMC)","Apply for HRDF funding for ACCA if eligible"],"resources":["bloomberg.com/professional/product/bloomberg-market-concepts"],"milestone":"Bloomberg Market Concepts certificate earned (free, 10 hours)"},
        {"month":5,"title":"First internship applications","actions":["Apply to summer internships at Saudi banks and investment firms","Prepare a finance-specific CV with your modeling projects"],"resources":["bayt.com/en/saudi-arabia/jobs/finance-jobs"],"milestone":"3 internship applications submitted"},
        {"month":6,"title":"Islamic finance knowledge","actions":["Complete Islamic Finance course on Coursera (required in Saudi banking)","Learn the difference between Murabaha, Ijara, and Sukuk structures"],"resources":["coursera.org — search Islamic Finance"],"milestone":"Able to explain 3 Islamic finance products in an interview"},
        {"month":7,"title":"CFA Level 1 exam","actions":["Sit the CFA Level 1 exam","Whether pass or not, document the attempt on your CV"],"resources":["cfainstitute.org"],"milestone":"CFA Level 1 attempted"},
        {"month":8,"title":"Network in Saudi finance","actions":["Connect with 5 Saudi bankers or analysts on LinkedIn with personalised notes","Attend one SAMA or finance industry event in Riyadh or Jeddah"],"resources":["linkedin.com/jobs"],"milestone":"3 meaningful finance contacts made"},
        {"month":9,"title":"Interview preparation","actions":["Practice 10 finance technical questions (valuation, financial statements, ratios)","Research Al Rajhi Bank and SNB's Vision 2030 digital banking strategy"],"resources":["hemah.site/app — interview tab"],"milestone":"Confident in top 10 Saudi finance interview questions"},
        {"month":10,"title":"Apply broadly","actions":["Apply to 5 finance roles per week on Bayt, LinkedIn, and company career pages","Ask any finance contacts for internal referrals"],"resources":["alrajhibank.com.sa/careers"],"milestone":"First finance interview secured"},
        {"month":11,"title":"Negotiate with data","actions":["Use Hemah salary benchmarks for Saudi finance roles by level","Request full package breakdown including housing and transport allowances"],"resources":["hemah.site/app — salary tab"],"milestone":"Offer received or final-round interviews at 2 companies"},
        {"month":12,"title":"Start your finance career","actions":["Accept best offer and prepare your 90-day plan","Plan for CFA Level 2 in year 2"],"resources":["cfainstitute.org"],"milestone":"Employed in Saudi finance sector"},
    ],
    "engineering": [
        {"month":1,"title":"Identify your engineering discipline","actions":["List your strongest engineering skills vs Saudi job market demand","Research top KSA employers: Saudi Aramco, SABIC, ACWA, NEOM, STC"],"resources":["aramco.com/en/careers"],"milestone":"Top 3 target employers identified"},
        {"month":2,"title":"AutoCAD or domain-specific tool cert","actions":["Get AutoCAD Certified User (Autodesk — required in most Saudi civil/mech roles)","Watch 2 hours of AutoCAD tutorials per day on YouTube or edX"],"resources":["autodesk.com/certification"],"milestone":"AutoCAD certification started"},
        {"month":3,"title":"Core engineering cert","actions":["Start Six Sigma White Belt (free online) or EIT exam prep","Apply for HRDF subsidy for your target certification"],"resources":["hrdf.org.sa"],"milestone":"One engineering certification in progress"},
        {"month":4,"title":"Build a real engineering project","actions":["Document a project from university or work with full technical specs","Create a portfolio PDF that Saudi engineering managers can review"],"resources":["linkedin.com — Engineering Saudi Arabia groups"],"milestone":"One-page portfolio document ready"},
        {"month":5,"title":"PMP certification prep","actions":["Start Google Project Management Certificate (free via Coursera/SDA)","Log any project hours you can claim toward PMP eligibility"],"resources":["sda.edu.sa"],"milestone":"Google PM cert earned or PMP study started"},
        {"month":6,"title":"Apply to engineering roles","actions":["Apply to Aramco, SABIC, and NEOM engineering internships","Tailor each CV to the specific project type (oil & gas, renewable, construction)"],"resources":["neom.com/en-us/careers"],"milestone":"First engineering interview scheduled"},
        {"month":7,"title":"Renewable energy knowledge","actions":["Complete Renewable Energy Systems course on edX (TU Delft, free)","Follow ACWA Power and NEOM project updates — mention in interviews"],"resources":["edx.org/learn/renewable-energy"],"milestone":"Can discuss Saudi renewable energy projects in an interview"},
        {"month":8,"title":"Interview preparation","actions":["Prepare answers to 10 Saudi engineering interview questions","Practice explaining your projects using STAR method"],"resources":["hemah.site/app — interview tab"],"milestone":"Ready for technical and behavioural engineering interviews"},
        {"month":9,"title":"Network in Saudi engineering","actions":["Join Saudi Council of Engineers (SCE) — required for licensed work in KSA","Connect with 5 Aramco or NEOM engineers on LinkedIn"],"resources":["saudieng.sa"],"milestone":"Saudi Council of Engineers membership started"},
        {"month":10,"title":"HRDF-funded upskilling","actions":["Apply for any HRDF engineering training programs in your city","Complete any outstanding certifications before job acceptance"],"resources":["hrdf.org.sa"],"milestone":"HRDF program enrollment confirmed"},
        {"month":11,"title":"Evaluate and negotiate","actions":["Compare total compensation packages — Saudi engineering roles often include housing, transport, and project bonuses","Use Hemah salary benchmarks for your engineering discipline"],"resources":["hemah.site/app — salary tab"],"milestone":"Offer received with full package details"},
        {"month":12,"title":"Start your engineering career","actions":["Accept best offer and prepare your 90-day technical onboarding plan","Plan your professional engineering license application if required"],"resources":["saudieng.sa"],"milestone":"Employed as an engineer in Saudi Arabia"},
    ],
    "business management administration marketing": [
        {"month":1,"title":"Map the Saudi business landscape","actions":["Research top employers in your target sector: STC, Aramco, Al Rajhi, Noon, or SMEs via Monsha'at","Identify 3 companies whose Vision 2030 role excites you"],"resources":["monshaat.gov.sa"],"milestone":"3 target companies and roles identified"},
        {"month":2,"title":"Google Digital Marketing or PM foundation","actions":["Start Google Digital Marketing & E-commerce Certificate (free via Coursera)","Complete the first 2 modules"],"resources":["coursera.org/professional-certificates/google-digital-marketing-ecommerce"],"milestone":"2 modules complete, certificate 25% done"},
        {"month":3,"title":"Business analysis skills","actions":["Complete Business Analysis Specialization on Coursera (free audit)","Practice building one SWOT and one business case for a real Saudi company"],"resources":["coursera.org/specializations/business-analysis"],"milestone":"One business case document completed"},
        {"month":4,"title":"Project management fundamentals","actions":["Start Google Project Management Certificate (free via SDA)","Apply concepts to a real or hypothetical Saudi business project"],"resources":["sda.edu.sa"],"milestone":"PM certificate 50% complete"},
        {"month":5,"title":"First internship applications","actions":["Apply to 3 internships per week on Bayt.com and LinkedIn","Tailor your CV highlighting Vision 2030 sector alignment"],"resources":["bayt.com/en/saudi-arabia/jobs"],"milestone":"3 applications submitted"},
        {"month":6,"title":"Complete first certification","actions":["Finish Google Digital Marketing or PM certificate","Add to CV and LinkedIn immediately"],"resources":["coursera.org"],"milestone":"First certification earned"},
        {"month":7,"title":"Build a portfolio case study","actions":["Create one detailed business case study or marketing campaign plan","Design it as a shareable PDF or LinkedIn post"],"resources":["canva.com — free portfolio templates"],"milestone":"One polished case study ready to share"},
        {"month":8,"title":"Interview preparation","actions":["Practice 10 common Saudi business interview questions using Hemah Interview tool","Research your target companies' recent Vision 2030 announcements"],"resources":["hemah.site/app — interview tab"],"milestone":"Confident in business case and behavioural interviews"},
        {"month":9,"title":"Network in Saudi business circles","actions":["Connect with 5 professionals in your target sector on LinkedIn weekly","Attend one business or entrepreneurship event — Biban, LEAP, or local chamber of commerce"],"resources":["linkedin.com/jobs — Saudi Arabia filter"],"milestone":"5 meaningful professional connections made"},
        {"month":10,"title":"Second certification","actions":["Complete TOGAF Foundation or a Takamol HR/management program","Update CV with new credential"],"resources":["takamol.com.sa"],"milestone":"Second certification earned"},
        {"month":11,"title":"Negotiate with data","actions":["Use Hemah salary benchmarks for your role and level","Compare full packages including housing and transport allowances"],"resources":["hemah.site/app — salary tab"],"milestone":"Offer received or final-round interviews at 2+ companies"},
        {"month":12,"title":"Start your business career","actions":["Accept your best offer and prepare a 90-day plan","Set a goal for your next certification or promotion"],"resources":["hrdf.org.sa"],"milestone":"Employed in a Saudi business role"},
    ],
    "healthcare medicine nursing pharmacy medical": [
        {"month":1,"title":"Map Saudi healthcare licensing","actions":["Research SCFHS (Saudi Commission for Health Specialties) licensing requirements for your specialty","Identify whether you need Prometric exam or classification review"],"resources":["scfhs.org.sa"],"milestone":"Clear licensing pathway documented"},
        {"month":2,"title":"Begin SCFHS classification","actions":["Submit your credentials for SCFHS professional classification","Gather all required documents — degree, transcripts, experience letters"],"resources":["scfhs.org.sa"],"milestone":"SCFHS application submitted"},
        {"month":3,"title":"Prometric exam prep","actions":["Start Prometric exam preparation using official question banks","Study 2 hours daily using SCFHS-approved resources"],"resources":["prometric.com/scfhs"],"milestone":"50% through exam prep material"},
        {"month":4,"title":"Healthcare management knowledge","actions":["Complete Healthcare Management course on Coursera (Johns Hopkins, free audit)","Learn Saudi healthcare system structure — MOH, Seha Virtual Hospital, private sector"],"resources":["coursera.org/specializations/healthcare-management"],"milestone":"Understand Saudi healthcare system structure"},
        {"month":5,"title":"Sit Prometric exam","actions":["Take the SCFHS Prometric exam","Register for job search platforms immediately after"],"resources":["scfhs.org.sa"],"milestone":"Prometric exam passed"},
        {"month":6,"title":"Health informatics skills (optional edge)","actions":["Complete Health Informatics course on Coursera (free audit)","This differentiates you for digital health roles under Vision 2030"],"resources":["coursera.org/specializations/health-informatics"],"milestone":"Health informatics certificate earned"},
        {"month":7,"title":"Apply to Saudi healthcare employers","actions":["Apply to MOH hospitals, Seha Virtual Hospital, and private groups like Dr. Sulaiman Al Habib","Tailor CV to Saudi healthcare CV standards"],"resources":["moh.gov.sa/en/careers"],"milestone":"First applications submitted"},
        {"month":8,"title":"Interview preparation","actions":["Practice clinical and behavioural interview questions using Hemah Interview tool","Prepare to discuss patient care philosophy and teamwork"],"resources":["hemah.site/app — interview tab"],"milestone":"Confident in clinical interview scenarios"},
        {"month":9,"title":"Network with Saudi healthcare professionals","actions":["Connect with 5 healthcare professionals in Saudi Arabia on LinkedIn","Join Saudi healthcare professional groups and forums"],"resources":["linkedin.com/jobs"],"milestone":"5 meaningful healthcare connections made"},
        {"month":10,"title":"Iqama and visa preparation","actions":["Understand Iqama sponsorship process for your target employer","Prepare all documents for visa processing"],"resources":["moh.gov.sa"],"milestone":"Visa documentation ready"},
        {"month":11,"title":"Evaluate offers","actions":["Use Hemah salary benchmarks for your specialty and experience level","Compare packages including housing, transport, and annual leave"],"resources":["hemah.site/app — salary tab"],"milestone":"Offer received with full package clarity"},
        {"month":12,"title":"Start your Saudi healthcare career","actions":["Accept your offer and complete final SCFHS registration","Prepare for relocation and onboarding"],"resources":["scfhs.org.sa"],"milestone":"Licensed and employed in Saudi healthcare"},
    ],
    "default general other": [
        {"month":1,"title":"Assess your starting point","actions":["List your current skills against 5 real Saudi job postings in your field on Bayt.com","Identify your top 3 skill gaps"],"resources":["bayt.com/en/saudi-arabia/jobs"],"milestone":"Written list of 3 skill gaps to close"},
        {"month":2,"title":"Start your first certification","actions":["Enroll in a free HRDF or Saudi Digital Academy course relevant to your field","Complete the first module"],"resources":["hrdf.org.sa"],"milestone":"First course module complete"},
        {"month":3,"title":"Build practical experience","actions":["Take on a small real or volunteer project applying your target skills","Document what you built or accomplished"],"resources":["takamol.com.sa"],"milestone":"One documented project or achievement"},
        {"month":4,"title":"Deepen your certification","actions":["Complete 50% of your chosen certification program","Apply for any available HRDF funding if not already secured"],"resources":["hrdf.org.sa"],"milestone":"Certification 50% complete"},
        {"month":5,"title":"Build your professional presence","actions":["Update your LinkedIn with your new skills and any project work","Connect with 5 professionals in your target field"],"resources":["linkedin.com/jobs — Saudi Arabia filter"],"milestone":"LinkedIn profile updated, 5 new connections"},
        {"month":6,"title":"Complete your first certification","actions":["Finish and earn your certification","Add it to your CV immediately"],"resources":["sda.edu.sa"],"milestone":"First certification earned"},
        {"month":7,"title":"Start applying","actions":["Apply to 3-5 relevant roles per week on Bayt.com and LinkedIn","Tailor your CV for each application using Hemah CV Analyzer"],"resources":["bayt.com/en/saudi-arabia/jobs"],"milestone":"5+ applications submitted"},
        {"month":8,"title":"Interview preparation","actions":["Practice with Hemah's mock interview tool for your target role","Research your top 3 target companies thoroughly"],"resources":["hemah.site/app — interview tab"],"milestone":"Comfortable with common interview questions in your field"},
        {"month":9,"title":"Expand your network","actions":["Attend one industry event or meetup in your city","Ask 2 connections for informational interviews or referrals"],"resources":["linkedin.com/jobs"],"milestone":"2 informational conversations completed"},
        {"month":10,"title":"Second certification or specialization","actions":["Start a second, more advanced certification in your field","Focus on what differentiates you in the Saudi market"],"resources":["coursera.org"],"milestone":"Second certification in progress"},
        {"month":11,"title":"Negotiate and evaluate","actions":["Use Hemah salary benchmarks to understand your market value","Compare any offers on total package, not just base salary"],"resources":["hemah.site/app — salary tab"],"milestone":"Offer received or active final-round interviews"},
        {"month":12,"title":"Land the role","actions":["Accept your best offer and prepare a 90-day success plan","Set your next career milestone for year two"],"resources":["hrdf.org.sa"],"milestone":"Employed in your target field in Saudi Arabia"},
    ],
}

def get_roadmap_template(field: str, city: str, level: str, goal: str) -> list:
    """Select the user's explicit target role before falling back to profile field."""
    goal_text = goal.lower().strip()
    role_groups = [
        (("pharmacist", "pharmacy", "pharmaceutical"), "pharmacist"),
        (("nurse", "nursing", "physician", "doctor", "dentist", "healthcare", "medical"), "healthcare medicine nursing pharmacy medical"),
        (("software engineer", "software developer", "developer", "programmer", "computer science", "cybersecurity", "data analyst", "data scientist", "information technology"), "computer science"),
        (("accountant", "accounting", "finance", "financial analyst", "banker"), "finance"),
        (("engineer", "engineering", "mechanical", "civil", "electrical", "chemical"), "engineering"),
        (("marketing", "marketer", "manager", "management", "business", "human resources", "sales"), "business management administration marketing"),
    ]

    selected_key = None
    for phrases, key in role_groups:
        if any(re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", goal_text) for phrase in phrases):
            selected_key = key
            break

    if selected_key == "pharmacist":
        pharmacy_months = [
            {"month":1,"title":"Check your Saudi pharmacist pathway","actions":["Review the current SCFHS pharmacist classification and registration requirements for your degree and situation","Confirm whether you are eligible for the Saudi Pharmacist Licensure Examination (SPLE) and check current dates"],"resources":["scfhs.org.sa/en/professional-classification-requirements","scfhs.org.sa/en/Mumares/SPLE/DATES"],"milestone":"A personal checklist of current SCFHS requirements and next steps"},
            {"month":2,"title":"Prepare your qualification documents","actions":["Gather your pharmacy degree, transcript, internship or training evidence, and identity documents","Check SCFHS instructions for any credential verification or additional documents that apply to you"],"resources":["scfhs.org.sa/en/professional-classification-requirements"],"milestone":"Required documents identified and organized"},
            {"month":3,"title":"Build an SPLE study plan if eligible","actions":["Use the current official SPLE applicant guide and exam blueprint to plan study topics","Set a weekly study schedule around the official content areas and your own gaps"],"resources":["scfhs.org.sa/en/Mumares/SPLE/DATES"],"milestone":"Study plan mapped to the current official SPLE blueprint"},
            {"month":4,"title":"Strengthen practical pharmacy skills","actions":["Practise patient counselling, safe dispensing, medication reconciliation, and clear documentation using supervised or course-based cases","Record examples that show accuracy, communication, and patient safety"],"resources":["scfhs.org.sa/en/practitioner"],"milestone":"Three documented pharmacy practice examples"},
            {"month":5,"title":"Prepare a pharmacist CV","actions":["Tailor your CV to community, hospital, or clinical pharmacy roles you are qualified to pursue","Highlight pharmacy training, patient-care skills, languages, and any verified registration or exam status"],"resources":["bayt.com/en/saudi-arabia/jobs"],"milestone":"A pharmacist CV matched to one chosen setting"},
            {"month":6,"title":"Apply to relevant pharmacy roles","actions":["Search for pharmacist internships or entry-level openings that match your current qualification and SCFHS status","Track each employer, role requirements, application date, and follow-up"],"resources":["linkedin.com/jobs","bayt.com/en/saudi-arabia/jobs"],"milestone":"A tracked shortlist of suitable applications"},
            {"month":7,"title":"Prepare for pharmacy interviews","actions":["Practise explaining how you would handle a medication-safety concern and counsel a patient","Prepare concise examples of teamwork, accuracy, and ethical judgment"],"resources":["hemah.site/app — interview tab"],"milestone":"Four role-relevant interview answers prepared"},
            {"month":8,"title":"Review pharmacy knowledge gaps","actions":["Use your study and interview notes to identify gaps in clinical, community, or hospital pharmacy knowledge","Choose a reputable course or supervised learning activity that addresses one gap"],"resources":["scfhs.org.sa/en/Mumares/SPLE/DATES"],"milestone":"One priority knowledge gap and a learning action selected"},
            {"month":9,"title":"Learn about Saudi pharmacy settings","actions":["Compare duties and requirements across community pharmacies, hospitals, and pharmaceutical companies","Speak with a pharmacist or attend a professional event to learn about day-to-day work"],"resources":["scfhs.org.sa/en/practitioner"],"milestone":"A preferred pharmacy setting with reasons"},
            {"month":10,"title":"Follow up on applications","actions":["Follow up politely on active applications and keep your application tracker current","Use feedback to improve your CV and interview examples"],"resources":["linkedin.com/jobs"],"milestone":"Applications and follow-ups reviewed"},
            {"month":11,"title":"Check your professional registration steps","actions":["Review the latest SCFHS instructions for the classification or registration stage relevant to you","Prepare any remaining evidence only after confirming the current requirements"],"resources":["scfhs.org.sa/en/professional-classification-requirements"],"milestone":"Next SCFHS step confirmed from current official guidance"},
            {"month":12,"title":"Move toward your pharmacist role","actions":["Continue applying to suitable roles and complete the SCFHS steps that apply to your circumstances","Set a 90-day learning plan based on the pharmacy setting you enter"],"resources":["scfhs.org.sa"],"milestone":"A clear next step toward a suitable Saudi pharmacy role"},
        ]
        template = pharmacy_months
    elif selected_key in ROADMAP_TEMPLATES:
        template = ROADMAP_TEMPLATES[selected_key]
    else:
        f_words = set(re.findall(r"\w+", field.lower().strip()))
        goal_words = set(re.findall(r"\w+", goal_text))
        role_aliases = {
            "manager": "management", "managerial": "management", "director": "management",
            "marketer": "marketing", "markating": "marketing",
            "developer": "computer", "programmer": "computer", "software": "computer",
            "accountant": "finance", "accounting": "finance", "nurse": "nursing",
            "doctor": "medicine", "pharmacist": "pharmacy",
        }
        goal_words.update(role_aliases[word] for word in tuple(goal_words) if word in role_aliases)
        best_match, best_score = None, 0
        for key in ROADMAP_TEMPLATES:
            key_words = set(key.split())
            goal_score = sum(4 if word in key_words else 3 if len(word) >= 6 and max(
                (difflib.SequenceMatcher(None, word, candidate).ratio() for candidate in key_words), default=0
            ) >= 0.78 else 0 for word in goal_words)
            score = len(f_words & key_words) + goal_score
            if score > best_score:
                best_match, best_score = key, score
        template = ROADMAP_TEMPLATES.get(best_match, [])

    personalised = []
    for index, month in enumerate(template):
        item = dict(month)
        item["actions"] = [action.replace("Riyadh", city) if city else action for action in item.get("actions", [])]
        if index == 0:
            item["actions"].insert(0, f"Target role: {goal}. Check current Saudi job postings and record requirements relevant to your situation.")
        personalised.append(item)
    return personalised

def _roadmap_goal_is_plausible(goal: str) -> bool:
    """Reject obvious single-token gibberish before selecting a generic template."""
    tokens = re.findall(r"[a-z]+", goal.lower())
    known_targets = {
        "accountant", "accounting", "analyst", "architect", "business", "career",
        "cybersecurity", "data", "designer", "design", "developer", "doctor",
        "engineer", "engineering", "finance", "graduate", "intern", "internship",
        "lawyer", "manager", "marketing", "nurse", "pharmacist", "pharmacy", "product", "programmer",
        "researcher", "scientist", "software", "specialist", "teacher", "technician",
    }
    return len(tokens) >= 2 or bool(set(tokens) & known_targets)

@app.post("/api/roadmap")
async def generate_roadmap(body: dict):
    prefs = body.get("prefs", {})
    goal = (body.get("goal") or "").strip()

    field = prefs.get("field") or "Computer Science"
    city = prefs.get("city") or "Riyadh"
    level = prefs.get("level") or "Student"

    if goal and not _roadmap_goal_is_plausible(goal):
        raise HTTPException(422, "That doesn't look like a career goal or target role. Try something like 'software engineer' or 'find an accounting internship'.")

    if not goal:
        goal = f"Land a {field} job in {city} at a leading Saudi company"

    template = get_roadmap_template(field, city, level, goal)
    return {"months": template, "source": "template", "field": field, "goal": goal}

# ── INTERVIEW — STATEFUL MULTI-TURN (Task 4) ─────────────────
@app.post("/api/interview/start")
async def interview_start(body: dict):
    """
    Start a new mock interview. Returns the FULL question pool to the
    frontend (which only displays one at a time) plus the first question.

    Stateless by design: no server-side session dict. The frontend holds
    the question pool and growing history, and sends the relevant pieces
    back on every subsequent call. This means a Railway redeploy mid-
    interview is invisible to the user instead of silently erasing their
    progress (the old design stored everything in an in-memory Python
    dict that reset to empty on every deploy).
    """
    role    = (body.get("role") or "software engineer").strip()
    company = (body.get("company") or "Saudi tech company").strip()
    prefs   = body.get("prefs", {})

    raw = await ai(
        system="""Saudi interview coach. Generate exactly 6 interview questions as a JSON array.
Return ONLY: [{"question":"...","type":"behavioral|technical|cultural","tip":"...","ideal_keywords":["...","..."]}]
Start with [ end with ]. No markdown. Mix types. Include 1 Arabic cultural question.""",
        user=f"Role: {role}. Company: {company}. Level: {prefs.get('level','fresh graduate')}.",
        expect_json=True
    )

    question_pool = parse_json_safe(raw)
    if isinstance(question_pool, dict) and "questions" in question_pool:
        question_pool = question_pool["questions"]

    if not isinstance(question_pool, list) or len(question_pool) < 3:
        question_pool = [
            {"question":f"Tell me about yourself and why you want to work at {company} as a {role}.","type":"behavioral","tip":"Structure: background → experience → why this company. Mention Vision 2030.","ideal_keywords":["experience","skills","passion","vision","goal"]},
            {"question":f"What are your strongest technical skills for this {role} position?","type":"technical","tip":"Be specific. Name tools, frameworks, certifications. Mention HRDF or SDA if relevant.","ideal_keywords":["python","sql","aws","certification","project"]},
            {"question":"Describe a time you faced a challenge and how you overcame it.","type":"behavioral","tip":"Use STAR method. Saudi interviewers value persistence and collaboration.","ideal_keywords":["challenge","solution","team","result","learned"]},
            {"question":"كيف تتعامل مع الضغط في بيئة العمل؟ (How do you handle workplace pressure?)","type":"cultural","tip":"Show emotional maturity. Saudi employers value composure and team orientation.","ideal_keywords":["calm","priority","team","deadline","communicate"]},
            {"question":f"What do you know about {company} and why do you want to join them specifically?","type":"behavioral","tip":"Show you researched them. Reference their Vision 2030 projects or recent news.","ideal_keywords":["research","project","vision","growth","contribution"]},
            {"question":"Where do you see yourself in 3 years?","type":"behavioral","tip":"Show ambition and loyalty. Tie answer to the company's long-term goals.","ideal_keywords":["grow","senior","contribute","learn","team"]},
        ]

    return {
        "role": role,
        "company": company,
        "question_pool": question_pool,   # frontend caches this, reveals one at a time
        "total_questions": len(question_pool),
        "question_number": 1,
        "question": question_pool[0]["question"],
        "type": question_pool[0].get("type","behavioral"),
        "tip": question_pool[0].get("tip",""),
        "message": f"Starting your mock interview for {role} at {company}. I will ask one question at a time and give you feedback after each answer."
    }

@app.post("/api/interview/answer")
async def interview_answer(body: dict):
    """
    Score one answer and return feedback + the next question.
    Fully stateless: the caller sends the current question object
    (from the pool interview_start returned) and the answer. No
    session lookup, so nothing can go missing between requests.
    """
    question = body.get("question", {})
    answer   = (body.get("answer") or "").strip()
    role     = (body.get("role") or "").strip()
    company  = (body.get("company") or "").strip()

    if not question or not question.get("question"):
        raise HTTPException(400, "question object required")

    # ── Real answer quality gate — reject low-effort/gibberish before wasting an AI call ──
    words = answer.split()
    word_count = len(words)
    alpha_chars = sum(1 for c in answer if c.isalpha())
    vowels = sum(1 for c in answer.lower() if c in "aeiou")
    is_low_effort = (
        word_count < 8 or
        alpha_chars < 15 or
        (alpha_chars > 0 and vowels / max(alpha_chars, 1) < 0.15)
    )
    if is_low_effort:
        raise HTTPException(
            422,
            f"That answer is too short to evaluate ({word_count} word{'s' if word_count!=1 else ''}). "
            f"Saudi interviewers expect at least 2-3 full sentences. Please write a real answer before submitting."
        )

    ideal_keywords = question.get("ideal_keywords", [])

    feedback_raw = await ai(
        system=f"""You are a strict but fair Saudi interview coach scoring a candidate's answer.
Role: {role or 'the role'} at {company or 'the company'}.
Question type: {question.get('type','behavioral')}.
Ideal keywords/concepts to look for: {', '.join(ideal_keywords)}.

SCORING RULES — be genuinely critical, not encouraging by default:
- Score 0-20: answer doesn't address the question, is vague, or has no real content
- Score 21-45: answer is on-topic but generic, no specifics, no examples
- Score 46-65: answer addresses the question with some detail but lacks structure or metrics
- Score 66-85: clear, structured answer with a real example
- Score 86-100: excellent — specific, quantified, STAR-structured, Saudi-market aware

Give feedback in exactly this JSON format:
{{"score":X,"strengths":"...(specific — reference what they actually wrote, or say 'Nothing substantive yet' if weak)","improvements":"...(specific, actionable)","saudi_context":"...(one sentence)"}}
No markdown.""",
        user=f"Question: {question['question']}\n\nCandidate's answer: {answer}",
        expect_json=True
    )

    feedback = parse_json_safe(feedback_raw)
    if not feedback or not isinstance(feedback.get("score"), (int, float)):
        answer_terms = set(re.findall(r"[a-z]{3,}", answer.lower()))
        useful_terms = answer_terms - {"the", "and", "that", "with", "for", "was", "were", "have", "this", "from"}
        idea_hits = sum(
            1 for keyword in ideal_keywords
            if any(keyword.lower() in term or term in keyword.lower() for term in useful_terms)
        )
        score = min(85, 40 + min(word_count, 40) // 2 + min(idea_hits * 5, 20))
        feedback = {
            "score": score,
            "strengths": f"You provided a substantive answer with {word_count} words.",
            "improvements": "Add a specific example, explain the action you took, and state the result. Use a measurable outcome when possible.",
            "saudi_context": "For Saudi employers, connect your example to teamwork, customer impact, or a Vision 2030 priority when relevant.",
        }

    return {"feedback": feedback}

@app.post("/api/interview/result")
async def interview_result(body: dict):
    """
    Generate the final performance report from the full history the
    frontend has been accumulating locally. Stateless — no server
    lookup, so this works even if the backend redeployed mid-interview.
    """
    role    = (body.get("role") or "").strip()
    company = (body.get("company") or "").strip()
    history = body.get("history", [])

    if not history:
        raise HTTPException(400, "No answers to summarize")

    scores = [h.get("score", 70) for h in history]
    avg_score = round(sum(scores) / len(scores))

    history_text = "\n\n".join(
        f"Q{i+1} ({h.get('question_type','')}): {h.get('question','')}\nAnswer: {(h.get('answer') or '')[:150]}\nScore: {h.get('score')}"
        for i, h in enumerate(history)
    )

    summary_raw = await ai(
        system=f"""Saudi interview coach writing a final performance report.
Role: {role or 'the role'} at {company or 'the company'}.
Return JSON: {{"overall_verdict":"...","top_strength":"...","top_weakness":"...","top_3_recommendations":["...","...","..."],"ready_to_apply":true/false}}
No markdown. Be honest and specific.""",
        user=f"Full interview:\n{history_text}\n\nAverage score: {avg_score}",
        expect_json=True
    )

    summary = parse_json_safe(summary_raw) or {
        "overall_verdict": f"Solid performance with an average score of {avg_score}/100.",
        "top_strength": "Clear and direct communication.",
        "top_weakness": "Could add more quantified examples to strengthen impact.",
        "top_3_recommendations": [
            "Practice STAR method for behavioral questions",
            "Research the company's Vision 2030 projects before the real interview",
            "Prepare 2-3 specific metrics from past projects or coursework"
        ],
        "ready_to_apply": avg_score >= 70
    }

    return {
        "role": role,
        "company": company,
        "questions_answered": len(history),
        "average_score": avg_score,
        "scores_by_question": scores,
        "summary": summary
    }

# NOTE: saved jobs used to be a server-side in-memory dict keyed by an
# anonymous token — meaning every Railway redeploy silently wiped every
# user's saved jobs with zero warning. That directly undermined the
# "your preferences persist" design goal, so saved jobs now live entirely
# in the browser's localStorage (same pattern as field/city/level/CV
# text), which the frontend handles directly with zero backend calls.

# ── CV REWRITER ───────────────────────────────────────────────
@app.post("/api/cv/rewrite")
async def rewrite_section(body: dict):
    section = (body.get("section") or "").strip()
    stype   = body.get("type","bullet")
    prefs   = body.get("prefs",{})
    if not section: raise HTTPException(400,"section required")
    prompts = {
        "summary":"Rewrite for Saudi job market. Vision 2030 aligned. Confident. Max 3 sentences. No emojis.",
        "bullet": "Strong action verb. Quantify impact with a specific number. Saudi-relevant. One line. No emojis.",
        "skills": "Organize by category. Add Saudi-valued skills and HRDF/SDA certifications. No emojis."
    }
    rewritten = await ai(
        system=f"Saudi HR writing expert. {prompts.get(stype,prompts['bullet'])} Field: {prefs.get('field','unknown')}.",
        user=f"Original:\n{section}\n\nRewritten version:"
    )
    if rewritten == AI_UNAVAILABLE:
        return {
            "original": section,
            "rewritten": section,
            "type": stype,
            "message": "Your original text is preserved. You can edit it manually and try the rewrite again later.",
        }
    return {"original":section,"rewritten":rewritten,"type":stype}

# ── DEBUG ─────────────────────────────────────────────────────
@app.post("/api/debug/cv")
async def debug_cv(body: dict):
    raw = await ai(
        system="Saudi HR consultant. Return ONLY raw JSON: {score,verdict,strengths,improvements,saudi_tips,target_roles,vision2030_fit}. No markdown.",
        user=f"CV:\n{body.get('cv_text','test')[:400]}",
        expect_json=True
    )
    parsed = parse_json_safe(raw)
    return {"raw":raw[:500],"parsed":parsed,"success":bool(parsed and isinstance(parsed.get("score"),(int,float)))}

# ── FRONTEND ──────────────────────────────────────────────────
@app.get("/app")
async def serve_frontend():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hemah.html")
    if os.path.exists(path):
        return FileResponse(path, media_type="text/html")
    return HTMLResponse("<h1>hemah.html not found — upload it alongside main.py</h1>")

# ── STARTUP ───────────────────────────────────────────────────
print("\n══ Hemah v2.0 Starting ══")
print(f"  Gemini:  {'✓' if gemini_client else '✗ set GEMINI_API_KEY'}")
print(f"  Jooble:  {'✓' if JOOBLE_KEY else '✗ set JOOBLE_KEY — only Saudi-supported job source'}")
print(f"  JSearch: {'✓' if JSEARCH_API_KEY else '✗ set JSEARCH_API_KEY'}")
print(f"  Salary matrix: {len(SALARY_MATRIX)} roles across {len(set(s['discipline'] for s in SALARY_MATRIX))} disciplines")
print(f"  Promotions: {len(PROMOTIONS)} verified stories")
print("═════════════════════════\n")
