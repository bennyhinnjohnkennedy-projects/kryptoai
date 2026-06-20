"""
Krypto — Sky Italia AI Outbound Retention Agent
=================================================
Automated voice agent that calls churned customers,
presents personalized offers, and closes deals.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Form, Response
from pydantic import BaseModel
from twilio.twiml.voice_response import VoiceResponse, Gather
from twilio.rest import Client

# ══════════════════════════════════════════════════════════════
# CONFIGURATION
# ══════════════════════════════════════════════════════════════

load_dotenv()

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_PHONE_NUMBER = os.getenv("TWILIO_PHONE_NUMBER", "")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3:8b")
APP_HOST = os.getenv("APP_HOST", "0.0.0.0")
APP_PORT = int(os.getenv("APP_PORT", "8000"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
VAT_RATE = float(os.getenv("VAT_RATE", "0.22"))
BASE_URL = os.getenv("BASE_URL", "https://your-ngrok-url.ngrok.io")

logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("krypto")

app = FastAPI(title="Krypto — Sky Italia Outbound Retention Agent")


# ══════════════════════════════════════════════════════════════
# PRODUCT CATALOG
# ══════════════════════════════════════════════════════════════

PRODUCT_CATALOG = {
    "sky_tv_basic": {"name": "Sky TV Basic", "price": 20},
    "sky_sports": {"name": "Sky Sports", "price": 15},
    "sky_cinema": {"name": "Sky Cinema", "price": 10},
    "sky_full_pack": {"name": "Sky Full Pack", "price": 40},
}


# ══════════════════════════════════════════════════════════════
# CUSTOMER MODEL
# ══════════════════════════════════════════════════════════════

@dataclass
class Customer:
    phone: str
    name: str
    customer_id: str
    status: str
    churn_date: Optional[str] = None
    churn_reason: Optional[str] = None
    previous_products: list[str] = field(default_factory=list)
    monthly_spend: float = 0.0
    tenure_months: int = 0
    preferred_language: str = "en"
    last_contact_date: Optional[str] = None
    notes: str = ""


CUSTOMER_DB: dict[str, Customer] = {
    "+919344841069": Customer(
        phone="+919344841069",
        name="Benny",
        customer_id="CUS-001",
        status="churned",
        churn_date="2025-01-15",
        churn_reason="price",
        previous_products=["sky_tv_basic", "sky_sports"],
        monthly_spend=35.0,
        tenure_months=24,
    ),
    "+0987654321": Customer(
        phone="+0987654321",
        name="Sofia Bianchi",
        customer_id="CUS-002",
        status="churned",
        churn_date="2025-02-01",
        churn_reason="competitor",
        previous_products=["sky_full_pack"],
        monthly_spend=40.0,
        tenure_months=36,
    ),
    "+1122334455": Customer(
        phone="+1122334455",
        name="Luca Ferrari",
        customer_id="CUS-003",
        status="churned",
        churn_date="2025-03-10",
        churn_reason="no_use",
        previous_products=["sky_cinema"],
        monthly_spend=10.0,
        tenure_months=6,
    ),
    "+5555555555": Customer(
        phone="+5555555555",
        name="Anna Verdi",
        customer_id="CUS-004",
        status="churned",
        churn_date="2025-04-01",
        churn_reason="unknown",
        previous_products=["sky_tv_basic"],
        monthly_spend=20.0,
        tenure_months=12,
    ),
}


def lookup_customer(phone: str) -> Customer | None:
    return CUSTOMER_DB.get(phone)


# ══════════════════════════════════════════════════════════════
# OFFER MODEL
# ══════════════════════════════════════════════════════════════

@dataclass
class Offer:
    offer_id: str
    name: str
    description: str
    products: list[str]
    original_price: float
    discount_price: float
    discount_percent: int
    duration_months: int
    priority: int  # lower = higher priority


OFFER_CATALOG = {
    "comeback_basic": Offer(
        offer_id="comeback_basic",
        name="Welcome Back Basic",
        description="Sky TV Basic at 50% off for 6 months",
        products=["sky_tv_basic"],
        original_price=20.0,
        discount_price=10.0,
        discount_percent=50,
        duration_months=6,
        priority=3,
    ),
    "comeback_sports": Offer(
        offer_id="comeback_sports",
        name="Sports Comeback Deal",
        description="Sky TV Basic plus Sky Sports at 40% off for 6 months",
        products=["sky_tv_basic", "sky_sports"],
        original_price=35.0,
        discount_price=21.0,
        discount_percent=40,
        duration_months=6,
        priority=2,
    ),
    "comeback_premium": Offer(
        offer_id="comeback_premium",
        name="Premium Win-Back",
        description="Sky Full Pack at 50% off for 3 months",
        products=["sky_full_pack"],
        original_price=40.0,
        discount_price=20.0,
        discount_percent=50,
        duration_months=3,
        priority=1,
    ),
    "comeback_cinema": Offer(
        offer_id="comeback_cinema",
        name="Cinema Lover Return",
        description="Sky Cinema plus Sky TV Basic at 40% off for 6 months",
        products=["sky_tv_basic", "sky_cinema"],
        original_price=30.0,
        discount_price=18.0,
        discount_percent=40,
        duration_months=6,
        priority=2,
    ),
    "loyalty_reward": Offer(
        offer_id="loyalty_reward",
        name="Loyalty Reward",
        description="Sky Full Pack at 60% off for 3 months as a thank you for your loyalty",
        products=["sky_full_pack"],
        original_price=40.0,
        discount_price=16.0,
        discount_percent=60,
        duration_months=3,
        priority=1,
    ),
}


# ══════════════════════════════════════════════════════════════
# OFFER ENGINE — Select personalized offers
# ══════════════════════════════════════════════════════════════

def select_offers(customer: Customer) -> list[Offer]:
    """Select best offers sorted by priority for this customer."""
    offers = []

    # Loyalty reward for long-tenure customers
    if customer.tenure_months >= 24:
        offers.append(OFFER_CATALOG["loyalty_reward"])

    # Match on churn reason
    reason = customer.churn_reason
    products = customer.previous_products

    if reason == "price":
        offers.append(OFFER_CATALOG["comeback_sports"] if "sky_sports" in products else OFFER_CATALOG["comeback_basic"])
    elif reason == "competitor":
        offers.append(OFFER_CATALOG["comeback_premium"])
    elif reason == "no_use":
        offers.append(OFFER_CATALOG["comeback_cinema"] if "sky_cinema" in products else OFFER_CATALOG["comeback_basic"])
    elif reason == "service":
        offers.append(OFFER_CATALOG["comeback_premium"])
    else:
        offers.append(OFFER_CATALOG["comeback_premium"])
        offers.append(OFFER_CATALOG["comeback_basic"])

    # Add product-specific offers
    if "sky_cinema" in products and OFFER_CATALOG["comeback_cinema"] not in offers:
        offers.append(OFFER_CATALOG["comeback_cinema"])
    if "sky_sports" in products and OFFER_CATALOG["comeback_sports"] not in offers:
        offers.append(OFFER_CATALOG["comeback_sports"])

    # Deduplicate and sort by priority
    seen = set()
    unique = []
    for offer in sorted(offers, key=lambda o: o.priority):
        if offer.offer_id not in seen:
            seen.add(offer.offer_id)
            unique.append(offer)

    logger.info("Selected %d offers for %s: %s", len(unique), customer.name, [o.offer_id for o in unique])
    return unique[:3]


def format_offer_speech(offer: Offer) -> str:
    """Format an offer for spoken delivery."""
    return (
        f"We have a special offer for you: {offer.description}. "
        f"That's only {offer.discount_price} euros per month "
        f"instead of {offer.original_price}. "
        f"Would you like to activate this today?"
    )


# ══════════════════════════════════════════════════════════════
# SESSION STORE
# ══════════════════════════════════════════════════════════════

# CONVERSATION STATES
STATE_START = "START"
STATE_ASK_PERMISSION = "ASK_PERMISSION"
STATE_PRESENT_OFFER = "PRESENT_OFFER"
STATE_HANDLE_REJECTION = "HANDLE_REJECTION"
STATE_NEXT_OFFER = "NEXT_OFFER"
STATE_ORDER_CONFIRMED = "ORDER_CONFIRMED"
STATE_SILENCE_RETRY = "SILENCE_RETRY"
STATE_END_CALL = "END_CALL"

MAX_SILENCE_RETRIES = 3


class SessionStore:
    def __init__(self):
        self.sessions: dict[str, dict] = {}

    def get_or_create(self, call_sid: str, caller: str = "") -> dict:
        if call_sid not in self.sessions:
            self.sessions[call_sid] = {
                "call_sid": call_sid,
                "caller": caller,
                "state": STATE_START,
                "customer": None,
                "customer_name": "",
                "available_offers": [],
                "current_offer_index": 0,
                "accepted_offer": None,
                "silence_count": 0,
                "turn_count": 0,
                "history": [],
            }
            logger.info("New session: %s", call_sid)
        return self.sessions[call_sid]

    def get(self, call_sid: str) -> dict | None:
        return self.sessions.get(call_sid)

    def remove(self, call_sid: str):
        if call_sid in self.sessions:
            del self.sessions[call_sid]
            logger.info("Session removed: %s", call_sid)


store = SessionStore()


# ══════════════════════════════════════════════════════════════
# LLM SYSTEM PROMPT
# ══════════════════════════════════════════════════════════════

SYSTEM_PROMPT = """
You are an intent classifier for a telecom retention voice bot.

Your ONLY job is to classify the customer's response into one intent.

Return ONLY valid JSON:
{"intent": "<intent>", "response_text": "<short spoken reply under 25 words>"}

VALID INTENTS:

yes          — customer agrees, says yes, sure, okay, fine, go ahead
no           — customer declines, says no, not interested, no thanks
not_now      — customer says busy, not a good time, call later
accept_offer — customer wants the offer, says I'll take it, activate it
reject_offer — customer doesn't want this specific offer
ask_details  — customer wants more info about the offer
unknown      — anything unclear

RULES:
- Output ONLY JSON, nothing else
- First character must be {
- Last character must be }
- response_text must be under 25 words
- response_text must be natural spoken English
- Be warm and professional
- Never pressure the customer
- Never invent offers

{"intent": "...", "response_text": "..."}
"""


# ══════════════════════════════════════════════════════════════
# SAFE LLM PARSER
# ══════════════════════════════════════════════════════════════

VALID_INTENTS = {
    "yes", "no", "not_now", "accept_offer", "reject_offer",
    "ask_details", "unknown",
}

FALLBACK_RESPONSE = {
    "intent": "unknown",
    "response_text": "Sorry, I didn't quite catch that. Could you say that again?",
}


def safe_parse_llm(raw: str) -> dict:
    """Parse LLM output with strict validation."""
    try:
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start == -1 or end <= start:
            logger.warning("No JSON found: %s", raw[:100])
            return FALLBACK_RESPONSE.copy()

        parsed = json.loads(raw[start:end])

        if "intent" not in parsed or "response_text" not in parsed:
            logger.warning("Missing fields in LLM response")
            return FALLBACK_RESPONSE.copy()

        if parsed["intent"] not in VALID_INTENTS:
            logger.warning("Invalid intent: %s", parsed["intent"])
            parsed["intent"] = "unknown"

        words = parsed["response_text"].split()
        if len(words) > 40:
            parsed["response_text"] = " ".join(words[:40])

        return parsed

    except (json.JSONDecodeError, ValueError) as e:
        logger.error("LLM parse error: %s", e)
        return FALLBACK_RESPONSE.copy()


def smart_fallback(speech: str) -> dict:
    """Keyword-based fallback when LLM fails."""
    s = speech.lower()

    if any(w in s for w in ["yes", "sure", "okay", "fine", "go ahead", "yeah", "yep"]):
        return {"intent": "yes", "response_text": "Great, let me tell you about it."}

    if any(w in s for w in ["take it", "accept", "activate", "sign me up", "deal", "want it"]):
        return {"intent": "accept_offer", "response_text": "Excellent choice!"}

    if any(w in s for w in ["no", "not interested", "don't want", "nope", "pass", "skip"]):
        return {"intent": "reject_offer", "response_text": "No problem at all."}

    if any(w in s for w in ["busy", "not now", "later", "call back", "bad time", "another time"]):
        return {"intent": "not_now", "response_text": "Of course, I'll let you go."}

    if any(w in s for w in ["tell me", "details", "what", "how much", "explain", "more info"]):
        return {"intent": "ask_details", "response_text": "Of course, let me explain."}

    if any(w in s for w in ["no thanks", "stop", "hang up", "goodbye", "bye"]):
        return {"intent": "no", "response_text": "Thank you for your time."}

    return {"intent": "unknown", "response_text": "Sorry, could you repeat that?"}


# ══════════════════════════════════════════════════════════════
# LLM QUERY
# ══════════════════════════════════════════════════════════════

async def query_llm(speech: str, state: str, offer_name: str = "") -> dict:
    """Send speech to LLM and return parsed intent."""
    prompt = (
        f"[STATE: {state}]\n"
        f"[CURRENT OFFER: {offer_name}]\n"
        f"Customer said: \"{speech}\"\n\n"
        f"Return JSON ONLY: {{\"intent\": \"...\", \"response_text\": \"...\"}}"
    )

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{OLLAMA_BASE_URL}/api/generate",
                json={
                    "model": OLLAMA_MODEL,
                    "prompt": prompt,
                    "system": SYSTEM_PROMPT,
                    "stream": False,
                    "options": {"temperature": 0.3},
                },
            )
            resp.raise_for_status()
            raw = resp.json().get("response", "")
            logger.info("LLM raw: %s", raw[:200])

            parsed = safe_parse_llm(raw)

            # If LLM failed, use keyword fallback
            if parsed["intent"] == "unknown" and parsed["response_text"] == FALLBACK_RESPONSE["response_text"]:
                logger.warning("LLM failed, using smart fallback")
                return smart_fallback(speech)

            return parsed

    except Exception as e:
        logger.error("LLM error: %s", e)
        return smart_fallback(speech)


# ══════════════════════════════════════════════════════════════
# SMS SERVICE
# ══════════════════════════════════════════════════════════════

def send_sms(to: str, body: str) -> bool:
    try:
        client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
        message = client.messages.create(body=body, from_=TWILIO_PHONE_NUMBER, to=to)
        logger.info("SMS sent: %s → %s", message.sid, to)
        return True
    except Exception as e:
        logger.error("SMS error: %s", e)
        return False


# ══════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════

def _twiml_response(twiml: str) -> Response:
    return Response(content=twiml, media_type="application/xml")


def _listen(action: str = "/voice/respond") -> Gather:
    return Gather(
        input="speech",
        action=action,
        method="POST",
        speech_timeout="auto",
        language="en-US",
    )


def _say_and_listen(text: str, action: str = "/voice/respond") -> VoiceResponse:
    """Say something and listen for response."""
    response = VoiceResponse()
    gather = _listen(action)
    gather.say(text, voice="Polly.Joanna")
    response.append(gather)
    response.redirect("/voice/silence", method="POST")
    return response


def _say_and_hangup(text: str) -> VoiceResponse:
    """Say something and end the call."""
    response = VoiceResponse()
    response.say(text, voice="Polly.Joanna")
    response.hangup()
    return response


# ══════════════════════════════════════════════════════════════
# CONVERSATION ENGINE — State Machine
# ══════════════════════════════════════════════════════════════

async def handle_turn(session: dict, speech: str) -> VoiceResponse:
    """
    Core state machine. Processes caller speech and returns TwiML.

    Flow:
    START → ASK_PERMISSION → PRESENT_OFFER → (accept/reject loop) → END_CALL
    """
    state = session["state"]
    caller = session["caller"]
    name = session["customer_name"]
    first_name = name.split()[0] if name else ""
    offers = session["available_offers"]
    offer_idx = session["current_offer_index"]
    session["turn_count"] += 1
    session["silence_count"] = 0  # Reset silence on any speech

    # Get current offer name for LLM context
    current_offer_name = offers[offer_idx].name if offer_idx < len(offers) else "none"

    # Log turn
    logger.info(
        "Turn %d | State: %s | Speech: '%s' | Offer: %d/%d",
        session["turn_count"], state, speech[:50], offer_idx + 1, len(offers),
    )

    # ── STATE: ASK_PERMISSION ───────────────────────────────
    if state == STATE_ASK_PERMISSION:
        result = await query_llm(speech, state, current_offer_name)
        intent = result["intent"]

        session["history"].append({"turn": session["turn_count"], "state": state, "speech": speech, "intent": intent})

        if intent in ("yes", "accept_offer"):
            # Customer is okay to talk → present first offer
            session["state"] = STATE_PRESENT_OFFER
            offer = offers[offer_idx]
            offer_speech = format_offer_speech(offer)
            return _say_and_listen(
                f"Wonderful, {first_name}! {offer_speech}"
            )

        elif intent in ("not_now",):
            # Customer is busy → politely end
            session["state"] = STATE_END_CALL
            store.remove(session["call_sid"])
            return _say_and_hangup(
                f"No problem at all, {first_name}. "
                f"We'll try again at a better time. Have a great day!"
            )

        elif intent in ("no",):
            # Customer not interested at all → end
            session["state"] = STATE_END_CALL
            store.remove(session["call_sid"])
            return _say_and_hangup(
                f"I understand, {first_name}. Thank you for your time. "
                f"If you ever want to come back, we're here for you. Goodbye!"
            )

        else:
            # Unclear → ask again
            return _say_and_listen(
                f"I just want to check — is now a good time to talk about "
                f"some exclusive offers we have for you, {first_name}?"
            )

    # ── STATE: PRESENT_OFFER ────────────────────────────────
    elif state == STATE_PRESENT_OFFER:
        result = await query_llm(speech, state, current_offer_name)
        intent = result["intent"]

        session["history"].append({"turn": session["turn_count"], "state": state, "speech": speech, "intent": intent})

        if intent == "accept_offer":
            # Customer accepts → confirm order
            accepted = offers[offer_idx]
            session["accepted_offer"] = accepted
            session["state"] = STATE_ORDER_CONFIRMED

            # Send SMS with payment link
            sms_body = (
                f"Welcome Back to Sky Italia!\n"
                f"{'=' * 30}\n"
                f"Offer: {accepted.name}\n"
                f"{accepted.description}\n"
                f"Price: €{accepted.discount_price}/month "
                f"(was €{accepted.original_price}/month)\n"
                f"Duration: {accepted.duration_months} months\n"
                f"{'=' * 30}\n"
                f"Complete your activation here: https://sky.it/activate/{accepted.offer_id}\n"
                f"We're glad to have you back!"
            )
            send_sms(caller, sms_body)

            session["state"] = STATE_END_CALL
            store.remove(session["call_sid"])
            return _say_and_hangup(
                f"Great choice, {first_name}! "
                f"Your {accepted.name} is confirmed at just {accepted.discount_price} euros per month "
                f"for {accepted.duration_months} months. "
                f"I've sent you a secure payment link via SMS to complete the activation. "
                f"Welcome back to Sky Italia!"
            )

        elif intent == "reject_offer":
            # Customer rejects → try next offer
            session["current_offer_index"] = offer_idx + 1
            next_idx = offer_idx + 1

            if next_idx < len(offers):
                session["state"] = STATE_PRESENT_OFFER
                next_offer = offers[next_idx]
                offer_speech = format_offer_speech(next_offer)
                return _say_and_listen(
                    f"No problem! I have another option for you. {offer_speech}"
                )
            else:
                # No more offers → end call
                session["state"] = STATE_END_CALL
                store.remove(session["call_sid"])
                return _say_and_hangup(
                    f"I understand, {first_name}. Those were our best offers right now. "
                    f"If you'd like to come back in the future, please don't hesitate to call us. "
                    f"Have a wonderful day!"
                )

        elif intent == "ask_details":
            # Customer wants details → explain current offer
            offer = offers[offer_idx]
            product_names = [
                PRODUCT_CATALOG[pk]["name"]
                for pk in offer.products
                if pk in PRODUCT_CATALOG
            ]
            return _say_and_listen(
                f"Sure! The {offer.name} includes {', '.join(product_names)}. "
                f"It's {offer.discount_percent}% off for {offer.duration_months} months, "
                f"so you'd pay just {offer.discount_price} euros per month "
                f"instead of {offer.original_price}. "
                f"Would you like to go ahead and activate it?"
            )

        elif intent in ("not_now",):
            session["state"] = STATE_END_CALL
            store.remove(session["call_sid"])
            return _say_and_hangup(
                f"Of course, {first_name}. "
                f"We'll try again at a better time. Have a great day!"
            )

        elif intent in ("no",):
            # Flat no → try next offer first
            session["current_offer_index"] = offer_idx + 1
            next_idx = offer_idx + 1

            if next_idx < len(offers):
                session["state"] = STATE_PRESENT_OFFER
                next_offer = offers[next_idx]
                offer_speech = format_offer_speech(next_offer)
                return _say_and_listen(
                    f"I understand. How about this instead? {offer_speech}"
                )
            else:
                session["state"] = STATE_END_CALL
                store.remove(session["call_sid"])
                return _say_and_hangup(
                    f"No worries at all, {first_name}. "
                    f"If you ever feel like coming back, just give us a call. "
                    f"Have a great day!"
                )

        else:
            # Unknown → repeat offer
            offer = offers[offer_idx]
            return _say_and_listen(
                f"Just to confirm — we're offering you {offer.description} "
                f"at {offer.discount_price} euros per month. "
                f"Would you like to activate this?"
            )

    # ── FALLBACK — shouldn't reach here ─────────────────────
    else:
        logger.warning("Unexpected state: %s", state)
        return _say_and_listen("Sorry, could you say that again?")


# ══════════════════════════════════════════════════════════════
# VOICE ENDPOINTS
# ══════════════════════════════════════════════════════════════

@app.post("/voice/incoming")
async def voice_incoming(
    CallSid: str = Form(""),
    Caller: str = Form(""),
    From: str = Form(""),
):
    """
    STATE: START → ASK_PERMISSION

    Call arrives → look up customer → greet → ask permission.
    """
    caller = Caller or From
    logger.info("Incoming call: CallSid=%s Caller=%s", CallSid, caller)

    session = store.get_or_create(CallSid, caller)

    # Look up customer
    customer = lookup_customer(caller)

    if customer:
        # Known customer — select personalized offers
        session["customer"] = customer
        session["customer_name"] = customer.name
        offers = select_offers(customer)
        session["available_offers"] = offers
        session["current_offer_index"] = 0
        session["state"] = STATE_ASK_PERMISSION

        first_name = customer.name.split()[0]
        response = _say_and_listen(
            f"Hi {first_name}, this is Krypto, an automated assistant from Sky Italia. "
            f"We have some exclusive offers just for you. "
            f"Is now a good time to talk?"
        )
    else:
        # Unknown customer — can't proceed without offers
        session["state"] = STATE_END_CALL
        response = _say_and_hangup(
            "Hi, this is Krypto from Sky Italia. "
            "I'm sorry, I don't have any information about your account. "
            "Please contact our customer service. Have a great day!"
        )
        store.remove(CallSid)

    return _twiml_response(str(response))


@app.post("/voice/respond")
async def voice_respond(
    CallSid: str = Form(""),
    Caller: str = Form(""),
    From: str = Form(""),
    SpeechResult: str = Form(""),
):
    """
    Main endpoint — processes every caller utterance through state machine.
    """
    caller = Caller or From
    speech = SpeechResult.strip()
    logger.info("Caller said: '%s' | CallSid=%s", speech, CallSid)

    # Empty speech → silence
    if not speech:
        response = VoiceResponse()
        response.redirect("/voice/silence", method="POST")
        return _twiml_response(str(response))

    session = store.get_or_create(CallSid, caller)

    # Process through state machine
    twiml = await handle_turn(session, speech)
    return _twiml_response(str(twiml))


@app.post("/voice/silence")
async def voice_silence(
    CallSid: str = Form(""),
    Caller: str = Form(""),
    From: str = Form(""),
):
    """
    STATE: SILENCE_RETRY

    No speech detected. Retry up to 3 times, then end call.
    """
    caller = Caller or From
    session = store.get_or_create(CallSid, caller)
    session["silence_count"] = session.get("silence_count", 0) + 1
    count = session["silence_count"]
    name = session.get("customer_name", "")
    first_name = name.split()[0] if name else ""

    logger.info("Silence %d/%d | CallSid=%s", count, MAX_SILENCE_RETRIES, CallSid)

    if count >= MAX_SILENCE_RETRIES:
        session["state"] = STATE_END_CALL
        store.remove(CallSid)
        return _twiml_response(str(_say_and_hangup(
            f"{'I hope everything is okay, ' + first_name + '. ' if first_name else ''}"
            f"I'll let you go. Feel free to call us anytime. Have a great day!"
        )))

    # Retry — ask if they're still there
    prompts = [
        f"{'Are you still there, ' + first_name + '?' if first_name else 'Are you still there?'}",
        f"I just wanted to check if you're still on the line{', ' + first_name if first_name else ''}.",
        f"{'Hello ' + first_name + ', ' if first_name else 'Hello, '}can you hear me?",
    ]
    prompt = prompts[min(count - 1, len(prompts) - 1)]

    return _twiml_response(str(_say_and_listen(prompt)))


# ══════════════════════════════════════════════════════════════
# OUTBOUND CALL ENDPOINTS
# ══════════════════════════════════════════════════════════════

class OutboundCallRequest(BaseModel):
    phone: str


class BulkCallRequest(BaseModel):
    phones: list[str]


@app.post("/outbound/call")
async def trigger_outbound_call(req: OutboundCallRequest):
    """Trigger a single outbound win-back call."""
    customer = lookup_customer(req.phone)
    if not customer:
        return {"status": "error", "message": "Customer not found"}

    try:
        client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
        call = client.calls.create(
            to=req.phone,
            from_=TWILIO_PHONE_NUMBER,
            url=f"{BASE_URL}/voice/incoming",
            method="POST",
        )
        logger.info("Outbound call: %s → %s (SID: %s)", TWILIO_PHONE_NUMBER, req.phone, call.sid)
        return {"status": "ok", "call_sid": call.sid, "customer": customer.name}
    except Exception as e:
        logger.error("Outbound error: %s", e)
        return {"status": "error", "message": str(e)}


@app.post("/outbound/bulk")
async def trigger_bulk_calls(req: BulkCallRequest):
    """Trigger win-back calls for multiple churned customers."""
    results = []
    for phone in req.phones:
        customer = lookup_customer(phone)
        if not customer:
            results.append({"phone": phone, "status": "not_found"})
            continue
        try:
            client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
            call = client.calls.create(
                to=phone,
                from_=TWILIO_PHONE_NUMBER,
                url=f"{BASE_URL}/voice/incoming",
                method="POST",
            )
            results.append({"phone": phone, "status": "ok", "call_sid": call.sid})
        except Exception as e:
            results.append({"phone": phone, "status": "error", "message": str(e)})
    return {"results": results}


# ══════════════════════════════════════════════════════════════
# HEALTH CHECK
# ══════════════════════════════════════════════════════════════

@app.get("/health")
async def health():
    return {"status": "ok", "model": OLLAMA_MODEL}


@app.get("/")
async def root():
    return {
        "name": "Krypto — Sky Italia Outbound Retention Agent",
        "version": "3.0.0",
        "states": [
            "START", "ASK_PERMISSION", "PRESENT_OFFER",
            "HANDLE_REJECTION", "NEXT_OFFER", "ORDER_CONFIRMED",
            "SILENCE_RETRY", "END_CALL",
        ],
        "endpoints": [
            "POST /voice/incoming",
            "POST /voice/respond",
            "POST /voice/silence",
            "POST /outbound/call",
            "POST /outbound/bulk",
            "GET  /health",
        ],
    }


# ══════════════════════════════════════════════════════════════
# RUN
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn
    logger.info("Starting Krypto on %s:%s", APP_HOST, APP_PORT)
    uvicorn.run(app, host=APP_HOST, port=APP_PORT)