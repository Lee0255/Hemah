"""
Owner reply handler — add these routes to main.py or keep as a separate module.
Handles the YES/NO SMS callback from the business owner during ESCALATE_APPROVAL.
"""

from fastapi import APIRouter, Query
from pydantic import BaseModel
from typing import Optional

router = APIRouter()


class OwnerReply(BaseModel):
    conversation_id: str
    reply: str          # "YES" or "NO"
    owner_phone: str


@router.post("/owner-reply")
async def owner_reply(
    conversation_id: str = Query(...),
    Body: str = Query(...),         # Twilio sends body as form/query param
    From: str = Query(...)
):
    """
    Twilio calls this when the owner replies YES or NO to the escalation SMS.
    Wire this URL into the Twilio webhook for the owner's escalation number.
    """
    reply = Body.strip().upper()
    approved = reply.startswith("Y")

    # In production: look up conversation_id in Make.com Data Store
    # Then trigger the appropriate Make.com webhook callback

    return {
        "conversation_id": conversation_id,
        "owner_decision": "APPROVED" if approved else "DECLINED",
        "action": "trigger_refund" if approved else "send_decline_message"
    }
