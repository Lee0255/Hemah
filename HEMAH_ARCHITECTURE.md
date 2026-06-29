# Hemah — همة  Architecture v2
## Root Cause Analysis + Fix Summary

---

## 1. Root Cause Analysis

### AI features not working
| Symptom | Root cause |
|---|---|
| CV analyzer returns static output | `parse_json_safe` returned `None`; code silently fell through to hardcoded dict |
| Roadmap generates nothing | Same silent fallback; `{"months":[], "error":"..."}` shown as empty UI |
| Chat fallback calls `api.anthropic.com` | No `x-api-key` header + CORS = always fails; dead code disguised as a backup |
| "AI not configured" never surfaced to user | `ai()` returned an error string that passed `parse_json_safe` as `None`, triggering static fallback |

**Fix:** `ai()` now raises `HTTPException(503)` when Gemini is not configured. No silent fallback. Errors surface to the UI with actionable messages.

### No access control
| Symptom | Root cause |
|---|---|
| All features accessible free | `isUnlocked` was a JS variable only — never sent to server |
| Simulate payment in production | `simulateUnlock()` button rendered unconditionally in modal |
| No server enforcement | Zero middleware, zero auth headers, no JWT, no session |

**Fix:** JWT issued at `/api/auth/session`. Premium routes depend on `require_premium` FastAPI dependency which checks `paid: true` inside the JWT. Frontend 403 response opens upgrade modal. Simulate button removed.

### Job feed not dynamic
| Symptom | Root cause |
|---|---|
| Filters don't refresh listings | `filterJobs()` called `renderJobs()` (client-side) not `loadJobs()` (backend fetch) |
| `type` param never sent to backend | `filterJobs` did not pass filter to `loadJobs` URL params |
| Reed showed "—" permanently | `fetch_reed()` function never existed in backend |

**Fix:** `filterJobs()` now calls `loadJobs()` which includes `type` param. `fetch_reed()` implemented using HTTP Basic auth (Reed API spec). Reed status wired into source pills.

---

## 2. Folder Structure

```
hemah/
├── backend/
│   ├── main.py                 ← hemah_backend_fixed.py (rename this)
│   ├── requirements.txt
│   ├── .env                    ← local dev only, never commit
│   └── hemah.html              ← frontend served by FastAPI for single-dyno Railway deploy
│
├── frontend/                   ← if hosting frontend separately (GitHub Pages / Vercel)
│   ├── index.html              ← original hemah.html
│   └── hemah_frontend_patch.js ← replaces both <script> blocks in hemah.html
│
├── Procfile                    ← for Railway: web: uvicorn main:app --host 0.0.0.0 --port $PORT
└── railway.toml
```

**`requirements.txt`**
```
fastapi==0.111.0
uvicorn[standard]==0.29.0
httpx==0.27.0
google-generativeai==0.7.2
python-dotenv==1.0.1
cachetools==5.3.3
PyJWT==2.8.0
python-multipart==0.0.9
```

---

## 3. API Route Map

```
PUBLIC (no auth required)
  GET  /api/health                → {"status":"ok","ai_ready":bool}
  GET  /api/config                → {"moyasar_publishable_key":"..."}
  GET  /api/jobs/live             → job list (Jooble + Adzuna + Reed + fallback)
  GET  /api/salaries              → salary table
  POST /api/ai/chat               → conversational career guide (Gemini)
  POST /api/ai/jobs               → AI-enhanced job search interpretation

SESSION (any valid JWT — free or paid)
  POST /api/auth/session          → mint anonymous JWT
  GET  /api/auth/status           → {paid: bool}
  POST /api/jobs/save             → save a job to session
  GET  /api/jobs/saved            → list saved jobs

PREMIUM (JWT must carry paid:true)
  POST /api/ai/cv-analyze         → CV score + improvements + matched jobs
  POST /api/ai/cv-improve         → rewrite a CV section
  POST /api/ai/roadmap            → 12-month personalised roadmap
  POST /api/interview/prep        → 6 Saudi interview questions

PAYMENT
  POST /api/payment/initiate      → create Moyasar payment
  GET  /api/payment/verify/{id}   → verify Moyasar payment
  POST /api/payment/apple-validate → Apple Pay merchant validation
  POST /api/auth/upgrade          → verify payment + issue paid JWT
```

---

## 4. Data Flow Diagram

```
Browser
  │
  ├─ Page Load
  │    └─ POST /api/auth/session
  │         └─ Returns JWT (paid:false)
  │              └─ Stored in sessionStorage as h_token
  │
  ├─ Every API call
  │    └─ Authorization: Bearer <token>  (header added by apiFetch wrapper)
  │
  ├─ Job fetch (public)
  │    GET /api/jobs/live?q=...&type=...&city=...
  │         ├─ fetch_jooble() ──→ jooble.org/api
  │         ├─ fetch_adzuna() ──→ api.adzuna.com
  │         ├─ fetch_reed()   ──→ reed.co.uk/api
  │         └─ Merge + deduplicate + fallback → [{job}, ...]
  │
  ├─ AI Chat (public)
  │    POST /api/ai/chat
  │         └─ ai(system, user) → Gemini 2.0 Flash → reply string
  │
  ├─ CV Analyze (PREMIUM)
  │    POST /api/ai/cv-analyze
  │         ├─ require_premium checks JWT paid:true
  │         │    └─ 403 if not paid → frontend opens modal
  │         └─ ai(system, cv_text) → Gemini → parse_json_safe → structured result
  │
  ├─ Payment flow
  │    User clicks Unlock
  │         ├─ initMoyasar() fetches pubkey from /api/config
  │         ├─ Moyasar SDK handles card / Apple Pay / STC
  │         ├─ on_completed(payment) → POST /api/auth/upgrade
  │         │    ├─ _verify_moyasar(payment_id) → api.moyasar.com
  │         │    └─ Returns new JWT with paid:true
  │         └─ Frontend stores new token → UI updates → premium unlocked
  │
  └─ Premium feature access
       ├─ Client: requirePremiumUI() checks _isPaid (fast UI fail)
       └─ Server: require_premium dependency checks JWT (cannot be bypassed)
```

---

## 5. Railway Environment Variables (set these in Railway dashboard)

```
GEMINI_API_KEY          = AIza...          ← Required for all AI features
JOOBLE_KEY              = your-jooble-uuid ← Get free at jooble.org/api/index.aspx
ADZUNA_APP_ID           = your-app-id      ← Register at api.adzuna.com
ADZUNA_APP_KEY          = your-app-key
REED_API_KEY            = your-reed-key    ← Register at reed.co.uk/developers
MOYASAR_PUBLISHABLE_KEY = pk_...           ← From moyasar.com dashboard
MOYASAR_SECRET_KEY      = sk_...
JWT_SECRET              = <64-char random hex>   ← Run: python -c "import secrets; print(secrets.token_hex(32))"
ALLOWED_ORIGINS         = https://your-frontend-domain.com
```

---

## 6. Verification Checklist

### Backend
- [ ] `GET /api/health` returns `{"status":"ok","ai_ready":true}` (ai_ready=true confirms Gemini key is loaded)
- [ ] `POST /api/auth/session` returns a JWT string
- [ ] Decode JWT at jwt.io — confirm `paid: false` field present
- [ ] `GET /api/jobs/live?q=software+engineer` returns jobs with `sources.jooble` showing count not "no_key"
- [ ] `POST /api/ai/chat` body `{"message":"hello"}` returns `{"reply":"..."}` (not an error)
- [ ] `POST /api/ai/cv-analyze` without Authorization header returns `401`
- [ ] `POST /api/ai/cv-analyze` with free JWT returns `403`
- [ ] `POST /api/ai/cv-analyze` with paid JWT + CV text returns `{"score": <int>, ...}`
- [ ] `GET /api/salaries` returns salary table
- [ ] Reed source shows job count (not "no_key") after REED_API_KEY is set
- [ ] Railway startup logs show `Gemini: ✓` not `✗`

### Frontend
- [ ] Page load triggers `POST /api/auth/session` (check Network tab) and stores token in sessionStorage
- [ ] `Authorization: Bearer ...` header appears on every API request (check Network tab)
- [ ] Clicking a job filter (Internships, Remote, etc.) triggers a new `GET /api/jobs/live?type=...` request — not just client-side filter
- [ ] Clicking "Analyze with AI" without being paid shows upgrade modal (not static result)
- [ ] Clicking "Analyze with AI" with paid token shows real Gemini output
- [ ] Source status pills show job counts for connected APIs (not all "—")
- [ ] Payment modal does NOT contain "Simulate payment (dev mode)" button
- [ ] After Moyasar payment completes, new token in sessionStorage has `paid: true` when decoded
- [ ] After payment, "Unlock — 39 SAR" button changes to "Pro" with green styling
- [ ] Roadmap tab shows "Pro feature" label and opens modal when clicked without paid token
- [ ] Interview tab same behaviour as Roadmap

### Security
- [ ] `isUnlocked` variable no longer exists in frontend JS (search the HTML)
- [ ] `simulateUnlock()` function no longer exists in frontend JS
- [ ] No `api.anthropic.com` fetch calls exist anywhere in frontend
- [ ] CORS `ALLOWED_ORIGINS` in Railway is set to your specific domain, not `*`
- [ ] `JWT_SECRET` is set as an env var in Railway (not the auto-generated ephemeral one)
- [ ] Premium endpoints tested with a manually crafted `paid: false` JWT — must return 403

### AI Quality
- [ ] CV analysis returns a real score between 0–100 (not exactly 68 which is the old static value)
- [ ] Roadmap returns 12 months (not empty array)
- [ ] Chat responds with Saudi-specific content referencing real companies
- [ ] Interview prep returns 6 questions with `type`, `tip`, and `sample_answer` fields

---

## 7. Security Notes

**What this design does NOT have (acceptable for MVP, add before scale):**
- Persistent database (user_store is in-memory — restarts wipe it; add Postgres or Redis)
- Rate limiting (add `slowapi` library on Railway for /api/ai/* endpoints)
- Payment idempotency key (add `payment_ref` to prevent double-upgrade on retry)
- HTTPS-only cookies (acceptable since token lives in sessionStorage, not cookies)

**What this design correctly does:**
- Server-side premium enforcement via JWT + FastAPI dependency (cannot be bypassed from browser)
- No API keys in frontend HTML
- Moyasar publishable key fetched from backend (not hardcoded in HTML)
- Dead code (simulate payment, direct Claude calls) removed
- 401/403/502/503 errors surface to user with actionable messages
