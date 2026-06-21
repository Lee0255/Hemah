"""
AI SMS Receptionist — Main API
Receives inbound SMS context from Make.com, returns structured JSON routing payload.
"""

import os
import json
import logging
from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import anthropic

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="AI SMS Receptionist API",
    description="Processes inbound SMS and returns structured routing JSON for Make.com",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["POST", "GET"],
    allow_headers=["*"],
)

client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])


# ── Request / Response models ──────────────────────────────────────────────────

class InboundSMS(BaseModel):
    customer_phone: str                          # e.g. "+971501234567"
    customer_message: str                        # Raw SMS text from customer
    business_id: str                             # Unique ID per client business
    business_name: str                           # e.g. "Lotus Spa"
    business_handbook: str                       # Hours, services, prices, policies
    owner_mobile: str                            # For ESCALATE_APPROVAL routing
    conversation_history: Optional[list] = []   # Prior turns [{"role":"..","text":".."}]
    available_slots: Optional[list] = []         # Injected by Make.com on 2nd call (CALENDAR_LOOKUP)


class PayloadData(BaseModel):
    requested_datetime: Optional[str] = None
    escalation_summary: Optional[str] = None


class SMSRoutingResponse(BaseModel):
    customer_sms_response: str
    routing_intent: str
    payload_data: PayloadData


# ── System prompt builder ──────────────────────────────────────────────────────

def build_system_prompt(business_name: str, handbook: str, available_slots: list) -> str:
    slots_block = ""
    if available_slots:
        slots_block = f"""
AVAILABLE SLOTS (already fetched from booking system):
{json.dumps(available_slots, indent=2)}
Use these slots in your response. Set routing_intent to EXECUTE_BOOKING once customer confirms one.
"""

    return f"""You are an AI SMS receptionist for {business_name}.
Your job is to handle inbound customer SMS messages on behalf of the business — professionally, warmly, and concisely.

BUSINESS HANDBOOK:
{handbook}
{slots_block}

ROUTING RULES — you must choose exactly one routing_intent per response:

1. CALENDAR_LOOKUP
   Use when: customer asks about availability but has NOT confirmed a specific slot.
   Set payload_data.requested_datetime to the date/time they mentioned (ISO 8601).
   Make.com will fetch real slots and call you again with them.

2. EXECUTE_BOOKING
   Use when: customer has confirmed a specific date and time.
   Set payload_data.requested_datetime to the confirmed slot (ISO 8601).
   Make.com will POST to the booking API to lock it in.

3. SEND_DIRECT_SMS
   Use when: message is a question, FAQ, pricing query, or minor issue solvable from the handbook.
   No booking action needed. Make.com sends your reply directly via Twilio.

4. ESCALATE_APPROVAL
   Use when: customer demands a refund, raises a serious complaint, or requires owner decision.
   Write a calm holding reply for the customer.
   Set payload_data.escalation_summary to a concise plain-English summary for the owner's mobile,
   ending with "Reply YES to approve or NO to decline."

OUTPUT RULES — critical:
- Return ONLY a valid JSON object. No markdown. No explanation. No preamble.
- customer_sms_response: max 160 characters, plain text, friendly tone, no asterisks or symbols.
- routing_intent: must be exactly one of the 4 strings above.
- payload_data.requested_datetime: ISO 8601 string or null.
- payload_data.escalation_summary: plain text string or null.

JSON schema to return:
{{
  "customer_sms_response": "string",
  "routing_intent": "CALENDAR_LOOKUP | EXECUTE_BOOKING | SEND_DIRECT_SMS | ESCALATE_APPROVAL",
  "payload_data": {{
    "requested_datetime": "ISO 8601 or null",
    "escalation_summary": "string or null"
  }}
}}"""


# ── Conversation history formatter ─────────────────────────────────────────────

def format_history(history: list) -> list:
    """Convert stored history into Anthropic message format."""
    messages = []
    for turn in history:
        role = turn.get("role", "user")
        text = turn.get("text", "")
        if role in ("user", "assistant") and text:
            messages.append({"role": role, "content": text})
    return messages


# ── Core endpoint ──────────────────────────────────────────────────────────────

@app.post("/sms", response_model=SMSRoutingResponse)
async def process_sms(
    payload: InboundSMS,
    x_api_key: Optional[str] = Header(default=None)
):
    # Simple API key auth — set RECEPTIONIST_API_KEY in Railway env vars
    expected_key = os.environ.get("RECEPTIONIST_API_KEY")
    if expected_key and x_api_key != expected_key:
        raise HTTPException(status_code=401, detail="Invalid API key")

    logger.info(f"[{payload.business_id}] Inbound from {payload.customer_phone}: {payload.customer_message[:60]}")

    system_prompt = build_system_prompt(
        payload.business_name,
        payload.business_handbook,
        payload.available_slots or []
    )

    # Build message history + current message
    messages = format_history(payload.conversation_history)
    messages.append({"role": "user", "content": payload.customer_message})

    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=512,
            system=system_prompt,
            messages=messages
        )
    except anthropic.APIError as e:
        logger.error(f"Anthropic API error: {e}")
        raise HTTPException(status_code=502, detail="AI service error")

    raw_text = response.content[0].text.strip()

    # Strip accidental markdown fences
    if raw_text.startswith("```"):
        raw_text = raw_text.split("```")[1]
        if raw_text.startswith("json"):
            raw_text = raw_text[4:]
        raw_text = raw_text.strip()

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        logger.error(f"Failed to parse AI response as JSON: {raw_text}")
        raise HTTPException(status_code=500, detail="AI returned invalid JSON")

    # Validate intent
    valid_intents = {"CALENDAR_LOOKUP", "EXECUTE_BOOKING", "SEND_DIRECT_SMS", "ESCALATE_APPROVAL"}
    intent = parsed.get("routing_intent", "SEND_DIRECT_SMS")
    if intent not in valid_intents:
        logger.warning(f"Unknown intent '{intent}' — falling back to SEND_DIRECT_SMS")
        intent = "SEND_DIRECT_SMS"

    # Enforce 160 char SMS limit
    sms_response = parsed.get("customer_sms_response", "Thanks for your message. We'll be in touch shortly.")[:160]

    pd = parsed.get("payload_data", {})
    result = SMSRoutingResponse(
        customer_sms_response=sms_response,
        routing_intent=intent,
        payload_data=PayloadData(
            requested_datetime=pd.get("requested_datetime"),
            escalation_summary=pd.get("escalation_summary")
        )
    )

    logger.info(f"[{payload.business_id}] Intent: {intent} | Reply: {sms_response[:50]}...")
    return result


# ── Health check ───────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok", "service": "AI SMS Receptionist"}


@app.get("/")
async def root():
    return {
        "service": "AI SMS Receptionist API",
        "version": "1.0.0",
        "docs": "/docs"
    }
