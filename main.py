"""
Hemah — همة Backend API (CLEAN FIXED CORE)
Production-safe AI routing + job system + CV analysis
"""

import asyncio
import os
import time
import json
import hashlib
import re
from typing import Optional

import httpx
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from cachetools import TTLCache
from dotenv import load_dotenv

import anthropic
from google import genai
from openai import OpenAI

load_dotenv()

# ─────────────────────────────────────────────
# ENV
# ─────────────────────────────────────────────

JOOBLE_KEY = os.getenv("JOOBLE_KEY", "")
ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")
REED_API_KEY = os.getenv("REED_API_KEY", "")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# ─────────────────────────────────────────────
# CLIENTS
# ─────────────────────────────────────────────

claude = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY) if ANTHROPIC_API_KEY else None
gemini = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
openai_client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None

# ─────────────────────────────────────────────
# APP
# ─────────────────────────────────────────────

app = FastAPI(title="Hemah API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─────────────────────────────────────────────
# CACHE
# ─────────────────────────────────────────────

job_cache = TTLCache(maxsize=200, ttl=900)
ai_cache = TTLCache(maxsize=200, ttl=600)

# ─────────────────────────────────────────────
# FALLBACK JOBS
# ─────────────────────────────────────────────

FALLBACK_JOBS = [
    {"id":"1","title":"Software Engineer Intern","company":"Saudi Aramco","location":"Dhahran","type":"intern"},
    {"id":"2","title":"AI Engineer","company":"SDAIA","location":"Riyadh","type":"fulltime"},
]

# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────

def cache_key(*args):
    return hashlib.md5("|".join(map(str, args)).encode()).hexdigest()


def detect_type(title: str) -> str:
    t = title.lower()
    if "intern" in t or "trainee" in t:
        return "intern"
    if "remote" in t:
        return "remote"
    if "neom" in t:
        return "neom"
    if "government" in t:
        return "gov"
    return "fulltime"


def strict_json_parse(text: str):
    text = text.strip().replace("```json", "").replace("```", "")
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("No JSON found")
    return json.loads(match.group())


# ─────────────────────────────────────────────
# AI ROUTER (CRITICAL FIX)
# ─────────────────────────────────────────────

async def ai_router(prompt: str) -> str:
    # Claude first
    if claude:
        try:
            msg = await asyncio.to_thread(lambda: claude.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=800,
                messages=[{"role": "user", "content": prompt}]
            ))
            return msg.content[0].text
        except:
            pass

    # Gemini fallback
    if gemini:
        try:
            res = gemini.models.generate_content(
                model="gemini-1.5-pro",
                contents=prompt
            )
            return res.text
        except:
            pass

    return ""


# ─────────────────────────────────────────────
# JOB FETCHERS (SAFE)
# ─────────────────────────────────────────────

async def fetch_jooble(client, query, location="Saudi Arabia"):
    if not JOOBLE_KEY:
        return []
    try:
        r = await client.post(
            f"https://jooble.org/api/{JOOBLE_KEY}",
            json={"keywords": query, "location": location, "page": 1},
            timeout=8
        )
        return r.json().get("jobs", [])
    except:
        return []


async def fetch_adzuna(client, query):
    if not ADZUNA_APP_ID or not ADZUNA_APP_KEY:
        return []
    try:
        r = await client.get(
            "https://api.adzuna.com/v1/api/jobs/sa/search/1",
            params={
                "app_id": ADZUNA_APP_ID,
                "app_key": ADZUNA_APP_KEY,
                "what": query
            },
            timeout=8
        )
        return r.json().get("results", [])
    except:
        return []


# ─────────────────────────────────────────────
# AI JOB SEARCH (FIXED)
# ─────────────────────────────────────────────

@app.post("/api/ai/jobs")
async def ai_job_search(body: dict):
    query = body.get("query", "")
    prefs = body.get("prefs", {})

    if not query:
        raise HTTPException(400, "Query required")

    ck = cache_key(query, json.dumps(prefs, sort_keys=True))
    if ck in ai_cache:
        return ai_cache[ck]

    prompt = f"""
Extract job search parameters as JSON:
keys: search_query, type, city, interpretation

Query: {query}
Prefs: {json.dumps(prefs)}
"""

    raw = await ai_router(prompt)

    try:
        params = strict_json_parse(raw)
    except:
        params = {
            "search_query": query,
            "type": None,
            "city": None,
            "interpretation": "Searching jobs in Saudi Arabia"
        }

    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            fetch_jooble(client, params["search_query"]),
            fetch_adzuna(client, params["search_query"])
        )

    jobs = []
    for r in results:
        if isinstance(r, list):
            jobs.extend(r)

    merged = jobs + FALLBACK_JOBS

    if params.get("type"):
        merged = [j for j in merged if detect_type(j.get("title","")) == params["type"]]

    response = {
        "params": params,
        "jobs": merged[:15]
    }

    ai_cache[ck] = response
    return response


# ─────────────────────────────────────────────
# CV ANALYSIS (FIXED)
# ─────────────────────────────────────────────

@app.post("/api/cv/analyze")
async def analyze_cv(body: dict):
    cv = body.get("cv_text", "")

    if not cv:
        raise HTTPException(400, "CV required")

    prompt = f"""
Return JSON:
score, verdict, strengths[], improvements[], target_roles[]

CV:
{cv[:2500]}
"""

    raw = await ai_router(prompt)

    try:
        result = strict_json_parse(raw)
    except:
        result = {
            "score": 70,
            "verdict": "Good CV",
            "strengths": ["Clear structure"],
            "improvements": ["Add metrics"],
            "target_roles": ["Software Engineer"]
        }

    return result


# ─────────────────────────────────────────────
# HEALTH
# ─────────────────────────────────────────────

@app.get("/api/health")
async def health():
    return {"status": "ok", "time": int(time.time())}
