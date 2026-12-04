import json
import hashlib
import os
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import FastAPI, Form
from pydantic import BaseModel, Field

app = FastAPI(title="MALIFE Communication & Tier Engine")

KycStatus = Literal["unverified", "pending", "verified", "rejected", "suspended"]
TierLevel = Literal["tier_0", "tier_1", "tier_2"]
ChannelType = Literal["sms", "voice"]

TIER_LIMITS_TZS: dict[TierLevel, float] = {
    "tier_0": 50_000.0,
    "tier_1": 500_000.0,
    "tier_2": 5_000_000.0,
}

USERS_DB: dict[str, dict] = {}
AUDIT_LOGS: list[dict] = []

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
_PG_POOL = None

def _get_pg_conn():
    if not DATABASE_URL:
        return None
    import psycopg
    conn = psycopg.connect(DATABASE_URL, autocommit=True)
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS malife_users (
                phone_hash TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS malife_audit_logs (
                id SERIAL PRIMARY KEY,
                payload_json TEXT NOT NULL
            );
        """)
    return conn

def db_get_user(phone_key: str):
    conn = _get_pg_conn()
    if conn is None:
        return db_get_user(phone_key)
    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT payload_json FROM malife_users WHERE phone_hash = %s", (phone_key,))
            row = cur.fetchone()
            return json.loads(row[0]) if row else None

def db_set_user(phone_key: str, user_obj: dict) -> None:
    db_set_user(phone_key, user_obj)
    conn = _get_pg_conn()
    if conn is None:
        return
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO malife_users (phone_hash, payload_json)
                VALUES (%s, %s)
                ON CONFLICT (phone_hash) DO UPDATE SET payload_json = EXCLUDED.payload_json
                """,
                (phone_key, json.dumps(user_obj)),
            )

def db_add_audit(entry: dict) -> None:
    db_add_audit(entry)
    conn = _get_pg_conn()
    if conn is None:
        return
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO malife_audit_logs (payload_json) VALUES (%s)",
                (json.dumps(entry),),
            )



class ActionRequest(BaseModel):
    phone_number: str = Field(..., min_length=7)
    channel: ChannelType = "sms"
    amount_tzs: float = Field(default=0.0, ge=0.0)
    action: str = Field(default="inquiry")
    id_number: Optional[str] = None
    full_name: Optional[str] = None


def mask_phone(phone: str) -> str:
    cleaned = phone.strip()
    if len(cleaned) <= 6:
        return "***"
    return f"{cleaned[:6]}***{cleaned[-3:]}"


def hash_id_number(raw_id: str) -> str:
    salt = os.getenv("KYC_HASH_SALT", "change-this-in-env-before-prod")
    digest = hashlib.sha256(f"{salt}:{raw_id.strip()}".encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def record_audit(phone: str, event: str, meta: dict) -> None:
    db_add_audit(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "phone_masked": mask_phone(phone),
            "event": event,
            "meta": meta,
        }
    )


def get_or_create_user(phone: str, channel: ChannelType) -> dict:
    phone_key = phone.strip()
    if phone_key not in USERS_DB:
        now = datetime.now(timezone.utc).isoformat()
        db_set_user(phone_key, {
            "phone_number": phone_key,
            "full_name": None,
            "kyc_status": "unverified",
            "tier_level": "tier_0",
            "provider_verification_ref": None,
            "id_hash": None,
            "preferred_channel": channel,
            "created_at": now,
            "updated_at": now,
        })
        record_audit(phone_key, "user_created_tier_0", {"channel": channel})
    return db_get_user(phone_key)


def upgrade_user_by_text_id(phone: str, id_number: str, full_name: Optional[str] = None) -> dict:
    user = get_or_create_user(phone, "sms")
    user["id_hash"] = hash_id_number(id_number)
    if full_name:
        user["full_name"] = full_name.strip()
    user["kyc_status"] = "verified"
    user["tier_level"] = "tier_1"
    user["updated_at"] = datetime.now(timezone.utc).isoformat()
    record_audit(phone, "upgraded_to_tier_1", {"method": "text_id_hash"})
    return user


def upgrade_user_from_payment_webhook(
    phone: str, verified_name: Optional[str], provider_ref: str
) -> dict:
    user = get_or_create_user(phone, "sms")
    if verified_name:
        user["full_name"] = verified_name.strip()
    user["provider_verification_ref"] = provider_ref
    user["kyc_status"] = "verified"
    if user["tier_level"] == "tier_0":
        user["tier_level"] = "tier_1"
    user["updated_at"] = datetime.now(timezone.utc).isoformat()
    record_audit(
        phone,
        "synced_from_payment_gateway",
        {"tier_level": user["tier_level"], "provider_ref": provider_ref},
    )
    return user


def evaluate_action(req: ActionRequest) -> dict:
    user = get_or_create_user(req.phone_number, req.channel)

    if req.id_number and user["tier_level"] == "tier_0":
        user = upgrade_user_by_text_id(req.phone_number, req.id_number, req.full_name)

    if user["kyc_status"] == "suspended":
        return {
            "allowed": False,
            "reason": "account_suspended",
            "message": "Akaunti imesitishwa kwa muda. Wasiliana na huduma kwa wateja.",
            "tier_level": user["tier_level"],
        }

    max_allowed = TIER_LIMITS_TZS[user["tier_level"]]
    if req.amount_tzs > max_allowed:
        next_hint = (
            "Tuma namba yako ya kitambulisho kwa SMS ili kupanda Tier 1 (hadi TZS 500,000)."
            if user["tier_level"] == "tier_0"
            else "Kiasi kimevuka kikomo cha sasa; kamilisha uthibitisho wa ziada ili kuendelea."
        )
        record_audit(
            req.phone_number,
            "limit_exceeded",
            {
                "requested_tzs": req.amount_tzs,
                "max_allowed_tzs": max_allowed,
                "tier_level": user["tier_level"],
            },
        )
        return {
            "allowed": False,
            "reason": "tier_limit_exceeded",
            "max_allowed_tzs": max_allowed,
            "tier_level": user["tier_level"],
            "message": f"Kikomo cha {user['tier_level']} ni TZS {max_allowed:,.0f}. {next_hint}",
        }

    record_audit(
        req.phone_number,
        "action_allowed",
        {
            "action": req.action,
            "amount_tzs": req.amount_tzs,
            "channel": req.channel,
            "tier_level": user["tier_level"],
        },
    )
    return {
        "allowed": True,
        "reason": "ok",
        "tier_level": user["tier_level"],
        "kyc_status": user["kyc_status"],
        "max_allowed_tzs": max_allowed,
        "message": "Ruhusa imetolewa bila usumbufu.",
    }


@app.post("/api/v1/evaluate")
def api_evaluate(req: ActionRequest) -> dict:
    return evaluate_action(req)


@app.post("/webhooks/africastalking/sms")
def at_sms_webhook(
    from_: str = Form(..., alias="from"),
    text: str = Form(...),
) -> dict:
    user = get_or_create_user(from_, "sms")
    clean_text = text.strip()

    if clean_text.upper().startswith("ID "):
        supplied_id = clean_text[3:].strip()
        if len(supplied_id) >= 6:
            upgrade_user_by_text_id(from_, supplied_id)
            return {
                "reply": "Asante, utambulisho wako wa awali umerekodiwa (Tier 1). Unaweza kuendelea."
            }

    return {
        "reply": (
            f"Karibu MALIFE ({user['tier_level']}). "
            "Tuma amri yako moja kwa moja au 'ID <namba>' kupandisha kiwango."
        )
    }


@app.post("/webhooks/africastalking/voice")
def at_voice_webhook(
    callerNumber: str = Form(...),
    sessionId: str = Form(...),
    dtmfDigits: Optional[str] = Form(default=None),
) -> dict:
    user = get_or_create_user(callerNumber, "voice")
    record_audit(
        callerNumber,
        "voice_session_started",
        {"session_id": sessionId, "dtmf": dtmfDigits or "none"},
    )
    return {
        "sessionId": sessionId,
        "tier_level": user["tier_level"],
        "action": "say",
        "message": "Karibu MALIFE. Bonyeza 1 kwa huduma za kawaida au 2 kwa malipo.",
    }


@app.post("/webhooks/flutterwave/payment")
def flutterwave_payment_webhook(payload: dict) -> dict:
    data = payload.get("data", {})
    status = data.get("status")
    customer = data.get("customer", {})
    phone = customer.get("phone_number")
    name = customer.get("name")
    tx_ref = data.get("tx_ref") or "flw_ref_unknown"

    if phone and status == "successful":
        user = upgrade_user_from_payment_webhook(phone, name, tx_ref)
        return {"status": "synced", "tier_level": user["tier_level"]}

    return {"status": "ignored"}
