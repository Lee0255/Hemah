# AI SMS Receptionist — Deployment Guide

## What this is
A FastAPI backend that receives inbound SMS context from Make.com, processes it through Claude AI, and returns a structured JSON routing payload. Make.com reads the `routing_intent` and triggers the correct module chain (booking, direct reply, or owner escalation).

---

## File structure
```
sms-receptionist/
├── app/
│   ├── main.py              # Core API + all endpoints
│   └── owner_reply.py       # YES/NO owner callback handler (reference)
├── make-com-blueprint.json  # Make.com scenario reference
├── requirements.txt
├── Procfile                 # Railway start command
├── .env.example             # Env var template
└── .gitignore
```

---

## Step 1 — Deploy to Railway (10 minutes)

1. Push this folder to a new GitHub repo (public or private)
2. Go to railway.app → New Project → Deploy from GitHub repo
3. Select your repo
4. Railway auto-detects the Procfile and deploys

**Set these environment variables in Railway → Variables:**
```
ANTHROPIC_API_KEY     = sk-ant-...
RECEPTIONIST_API_KEY  = any-random-secret-string-you-choose
```

Railway gives you a URL like: `https://sms-receptionist-production.up.railway.app`

---

## Step 2 — Configure Twilio (5 minutes)

1. Buy a Twilio phone number (one per client business)
2. Go to Phone Numbers → Manage → Active Numbers → click the number
3. Under Messaging → "A message comes in":
   - Set to: Webhook
   - URL: `https://YOUR_RAILWAY_URL.railway.app/sms` ← **this is wrong**
   - The Twilio webhook goes to **Make.com**, not directly to your API
   - Set URL to your Make.com custom webhook URL (from Step 3)

---

## Step 3 — Set up Make.com (20 minutes)

1. Create a new scenario in Make.com
2. Use `make-com-blueprint.json` as a reference to build the modules
3. Module order:
   ```
   [Twilio Webhook] → [HTTP: Call your API] → [Router] → [4 branches]
   ```
4. In the HTTP module (module 2), replace all `{{YOUR_...}}` placeholders
   with real values from the `placeholders` section of the blueprint JSON.

5. For each Twilio module, connect your Twilio account.
6. For the Data Store module (escalation hold), create a Data Store called
   `ConversationHolds` with these fields:
   - conversation_id (text)
   - customer_phone (text)
   - business_id (text)
   - summary (text)
   - status (text)

---

## Step 4 — Test it

Send a test SMS to your Twilio number. You should get a reply within ~10 seconds.

**Test cases to try:**
- "What are your hours?" → expects SEND_DIRECT_SMS
- "Do you have anything free Thursday afternoon?" → expects CALENDAR_LOOKUP
- "Yes, 2pm Thursday works" → expects EXECUTE_BOOKING
- "I want a full refund immediately" → expects ESCALATE_APPROVAL

---

## The API endpoint

**POST /sms**

Headers:
```
Content-Type: application/json
X-Api-Key: your-receptionist-api-key
```

Request body:
```json
{
  "customer_phone": "+971501234567",
  "customer_message": "Do you have anything free Thursday?",
  "business_id": "lotus-spa-austin",
  "business_name": "Lotus Spa",
  "business_handbook": "Hours: Mon-Sat 9am-7pm. Services: Massage $90...",
  "owner_mobile": "+971509876543",
  "conversation_history": [],
  "available_slots": []
}
```

Response:
```json
{
  "customer_sms_response": "Hi! We have openings Thu at 11am, 2pm, and 4:30pm. Which works for you?",
  "routing_intent": "CALENDAR_LOOKUP",
  "payload_data": {
    "requested_datetime": "2025-09-18T00:00:00",
    "escalation_summary": null
  }
}
```

**GET /health** — returns `{"status": "ok"}`

**Interactive docs** — visit `https://YOUR_RAILWAY_URL/docs` for Swagger UI

---

## Onboarding a new client (per business)

1. Buy a new Twilio number for their business
2. Create a new Make.com scenario (duplicate your template scenario)
3. Update these placeholders in the scenario:
   - `business_id` → unique slug (e.g. `iron-peak-gym-denver`)
   - `business_name` → display name
   - `business_handbook` → their hours, services, prices, refund policy
   - `owner_mobile` → their personal number
   - `YOUR_TWILIO_NUMBER` → their new Twilio number
4. Point the Twilio number webhook to the new Make.com scenario webhook URL
5. Done — live in under 30 minutes

---

## Pricing (what you charge clients)

| Tier    | Price/mo | Includes                                      |
|---------|----------|-----------------------------------------------|
| Starter | $197     | 300 SMS/mo, direct reply + escalation         |
| Growth  | $397     | 1,000 SMS/mo, all 4 intents, 2 booking APIs   |
| Agency  | $797     | Unlimited SMS, white-label, multi-location    |

Your estimated cost per client: $15–150/mo depending on volume.
Margin: ~82–88%.

---

## Support
API logs available in Railway → Deployments → Logs tab.
Make.com scenario history shows every run with input/output per module.
