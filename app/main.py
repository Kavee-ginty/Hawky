import logging
import asyncio
from datetime import datetime
from collections import deque
from fastapi import FastAPI, Request, BackgroundTasks, HTTPException
from fastapi.responses import JSONResponse, HTMLResponse
from app.config import settings
from app.safety import (
    is_bot_mentioned,
    extract_prompt,
    extract_quoted_info,
    deduplicator,
    rate_limiter,
    is_message_stale,
    is_sticker_message,
    is_ignored_message_type,
)
from app.memory import group_memory
from app.page_manager import group_page_manager
from app.waha_client import waha_client
from app.notion_tool import notion_tool
from app.agent import agent
from app.undo_manager import undo_manager
from app.scheduler import meeting_scheduler

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("hawky")

app = FastAPI(
    title="Hawky Pure Notion WhatsApp PM Agent",
    version="2.0.0",
    description="Autonomous WhatsApp agent with single-page-per-group PM and in-page Member Roster"
)

# In-memory recent activity log (last 25 events)
RECENT_LOGS = deque(maxlen=25)


@app.on_event("shutdown")
def on_shutdown():
    """Cancel all pending meeting timers on server shutdown."""
    meeting_scheduler.cancel_all()
    logger.info("Hawky server stopped. All timers cleaned up.")


async def process_whatsapp_message(payload: dict):
    """Background worker that handles mention filtering, sender resolution, agent reasoning, and WhatsApp replies."""
    log_entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "sender": "Unknown",
        "chat": "",
        "body": "",
        "is_mentioned": False,
        "action": "Processing...",
        "reply": None,
    }
    chat_id = ""
    try:
        data = payload.get("payload") or payload.get("data") or payload
        event_type = payload.get("event") or "message"

        if "message" not in event_type:
            return

        message_id = data.get("id") or data.get("_data", {}).get("id", {}).get("_serialized", "")
        chat_id = data.get("from") or data.get("chatId") or ""
        
        # Drop WhatsApp Status (Stories) and Broadcast feeds early
        if not chat_id or chat_id == "status@broadcast" or chat_id.endswith("@broadcast"):
            return

        author_jid = data.get("author") or data.get("participant") or data.get("from") or ""
        raw_notify_name = data.get("_data", {}).get("notifyName") or data.get("notifyName") or data.get("pushName") or "Team Member"
        body = data.get("body") or data.get("text") or data.get("caption") or ""
        msg_timestamp = data.get("timestamp") or payload.get("timestamp")
        has_media = bool(data.get("hasMedia", False) or data.get("media") or data.get("mediaUrl"))
        media_url = (
            data.get("mediaUrl")
            or data.get("_data", {}).get("mediaUrl")
            or (data.get("media") if isinstance(data.get("media"), str) else (data.get("media", {}) or {}).get("url"))
            or (data.get("file", {}) or {}).get("url")
        )
        from_me = data.get("fromMe", False)

        # Drop Stickers, Reactions, Polls, and Non-Actionable system events early
        if is_ignored_message_type(payload):
            log_entry["action"] = "Ignored (Sticker / Reaction / System Event)"
            RECENT_LOGS.appendleft(log_entry)
            logger.info(f"⏩ Dropped sticker/ignored message {message_id} from {raw_notify_name}")
            return

        # 1. Author Name & Role Resolution via in-memory Roster
        sender_name, sender_role = group_page_manager.resolve_sender_name(
            chat_id=chat_id,
            author_jid=author_jid,
            fallback_name=raw_notify_name
        )

        display_sender = f"{sender_name} (me)" if from_me else f"{sender_name} [{sender_role}]"
        log_entry["sender"] = display_sender
        log_entry["chat"] = chat_id
        log_entry["body"] = body

        # 2. Message Freshness Gate (Drop stale historical sync messages)
        if is_message_stale(msg_timestamp, max_age_seconds=120):
            log_entry["action"] = f"Ignored (Stale historical message - {msg_timestamp})"
            RECENT_LOGS.appendleft(log_entry)
            logger.info(f"⏩ Dropped stale message {message_id} with timestamp {msg_timestamp}")
            return

        # 3. Deduplication Gate
        if message_id and deduplicator.is_duplicate(message_id):
            log_entry["action"] = "Ignored (Duplicate message)"
            RECENT_LOGS.appendleft(log_entry)
            return

        # Drop empty messages without media
        if not body.strip() and not has_media:
            log_entry["action"] = "Ignored (Empty message body without media)"
            RECENT_LOGS.appendleft(log_entry)
            logger.debug(f"⏩ Dropped empty message {message_id} from {sender_name}")
            return

        # 4. Always record in rolling group memory
        group_memory.append(chat_id, sender_name, body, has_media=has_media)

        # 5. Mention / Direct Target Gate
        mentioned = is_bot_mentioned(payload, settings.BOT_PHONE_NUMBER)
        log_entry["is_mentioned"] = mentioned

        if not mentioned:
            log_entry["action"] = "Ignored (Bot was not tagged/mentioned)"
            RECENT_LOGS.appendleft(log_entry)
            logger.debug("Bot was not mentioned in message. Skipping agent processing.")
            return

        # 6. Anti-Ban Rate Limiter Gate
        if rate_limiter.is_rate_limited(chat_id):
            log_entry["action"] = "Blocked (Rate limit exceeded)"
            RECENT_LOGS.appendleft(log_entry)
            logger.warning(f"Rate limit exceeded for chat {chat_id}. Dropping request.")
            return

        logger.info(f"⚡ Processing prompt from {sender_name} in {chat_id}: '{body}'")
        log_entry["action"] = "Executing LLM Agent with Notion Page tools..."

        # 7. Extract prompt and quoted message info
        cleaned_prompt = extract_prompt(body, settings.BOT_PHONE_NUMBER)
        if not cleaned_prompt and not has_media:
            if "@hawky" in body.lower() or "@bot" in body.lower() or any(f"@{bid}" in body.lower() for bid in (settings.clean_bot_id, settings.clean_bot_lid) if bid):
                cleaned_prompt = "Hello, what can you help me with?"
            else:
                log_entry["action"] = "Ignored (No actionable prompt or media)"
                RECENT_LOGS.appendleft(log_entry)
                return

        quoted_info = extract_quoted_info(payload)

        # 7. Emulate human typing indicator (with short delay for natural human feel)
        await waha_client.start_typing(chat_id)
        await asyncio.sleep(1.0)

        # 8. Fetch recent chat history
        context_history = group_memory.format_context_for_llm(chat_id)

        # 9. Run LLM Agent with Intent Classification and Pure Notion Page PM tools
        reply_text, intent_res = await agent.run_with_intent(
            user_prompt=cleaned_prompt,
            context_history=context_history,
            attached_media_url=media_url,
            chat_id=chat_id,
            sender_name=sender_name,
            message_id=message_id,
            author_jid=author_jid,
            quoted_info=quoted_info,
        )

        log_entry["reply"] = reply_text
        log_entry["intent"] = f"{intent_res.intent.value} ({intent_res.tier})"
        log_entry["action"] = f"Success [Intent: {intent_res.intent.value}]"
        RECENT_LOGS.appendleft(log_entry)

        # 10. Stop typing and send reply
        await waha_client.stop_typing(chat_id)
        send_resp = await waha_client.send_text(chat_id, reply_text, reply_to=message_id)
        if isinstance(send_resp, dict) and send_resp.get("id"):
            bot_reply_id = send_resp.get("id")
            undo_manager.bind_reply_id(chat_id, bot_reply_id, message_id)

        logger.info(f"✅ Successfully replied to {chat_id} (Intent: {intent_res.intent.value})")

    except Exception as e:
        err_msg = str(e) or type(e).__name__
        logger.exception(f"Unhandled error in message processing: {err_msg}")
        log_entry["action"] = f"Error: {err_msg}"
        RECENT_LOGS.appendleft(log_entry)
        try:
            if chat_id:
                await waha_client.stop_typing(chat_id)
        except Exception:
            pass


@app.post("/webhook")
async def handle_waha_webhook(request: Request, background_tasks: BackgroundTasks):
    """Entry point for incoming events from the WhatsApp bridge."""
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    background_tasks.add_task(process_whatsapp_message, payload)
    return JSONResponse(content={"status": "received"}, status_code=200)


@app.get("/api/logs")
async def get_logs_json():
    """Returns recent message logs in JSON format."""
    return {"count": len(RECENT_LOGS), "logs": list(RECENT_LOGS)}


@app.get("/logs", response_class=HTMLResponse)
async def view_logs_dashboard():
    """Live HTML Dashboard to monitor incoming WhatsApp messages in real time."""
    logs_html = ""
    for l in list(RECENT_LOGS):
        badge_color = "#10b981" if "Success" in l["action"] else ("#f59e0b" if "Ignored" in l["action"] else "#ef4444")
        mentioned_badge = '<span style="color:#10b981;font-weight:bold;">[TAGGED]</span>' if l["is_mentioned"] else '<span style="color:#64748b;">[No Tag]</span>'
        intent_badge = f'<span style="background:#334155;color:#38bdf8;padding:0.2rem 0.5rem;border-radius:0.3rem;font-size:0.75rem;margin-left:0.5rem;">{l.get("intent", "N/A")}</span>' if l.get("intent") else ''
        reply_box = f'<div style="background:#0f172a;padding:0.75rem;border-radius:0.5rem;margin-top:0.5rem;color:#38bdf8;font-family:monospace;white-space:pre-wrap;"><b>Agent Reply:</b>\n{l["reply"]}</div>' if l["reply"] else ''

        logs_html += f"""
        <div style="background:#1e293b;border:1px solid #334155;border-radius:0.75rem;padding:1rem;margin-bottom:1rem;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.5rem;">
                <div><b>{l["sender"]}</b> in <code style="color:#94a3b8;">{l["chat"]}</code> {mentioned_badge} {intent_badge}</div>
                <div style="font-size:0.8rem;color:#64748b;">{l["time"]}</div>
            </div>
            <div style="background:#0f172a;padding:0.6rem;border-radius:0.4rem;color:#f8fafc;font-family:monospace;">{l["body"] or "[Empty Body]"}</div>
            <div style="margin-top:0.5rem;font-size:0.85rem;color:{badge_color};"><b>Status:</b> {l["action"]}</div>
            {reply_box}
        </div>
        """

    if not logs_html:
        logs_html = '<div style="text-align:center;color:#64748b;padding:2rem;">No messages received yet. Send a message in your WhatsApp group to see it live here!</div>'

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Hawky - Live Request Monitor</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <meta http-equiv="refresh" content="5">
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f172a; color: #f8fafc; margin: 0; padding: 2rem; }}
            .container {{ max-width: 800px; margin: 0 auto; }}
            .header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #334155; padding-bottom: 1rem; margin-bottom: 1.5rem; }}
            .live-dot {{ display: inline-block; width: 10px; height: 10px; background: #10b981; border-radius: 50%; margin-right: 6px; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div>
                    <h1 style="margin:0;font-size:1.5rem;">🦅 Hawky Live Request Monitor</h1>
                    <div style="font-size:0.85rem;color:#94a3b8;margin-top:4px;">Pure Notion PM (Page-per-Group + In-Page Roster)</div>
                </div>
                <div><span class="live-dot"></span><b>ONLINE</b> (Port 8000)</div>
            </div>
            {logs_html}
        </div>
    </body>
    </html>
    """


@app.get("/health")
async def health_check():
    """System health check for WAHA bridge and Notion integration."""
    waha_status = await waha_client.get_session_status()
    notion_ready = notion_tool.is_configured()

    return {
        "status": "healthy",
        "version": "2.0.0",
        "bot_number": settings.clean_bot_id or "Not Configured",
        "llm_provider": settings.LLM_PROVIDER,
        "notion_configured": notion_ready,
        "waha_bridge": waha_status,
        "active_groups_cached": len(group_page_manager._cache)
    }


@app.get("/")
async def root():
    return {
        "service": "Hawky Pure Notion WhatsApp PM Agent",
        "status": "online",
        "architecture": "Zero-DB Page-per-Group + In-Page Roster",
        "endpoints": {
            "live_monitor": "GET /logs",
            "webhook": "POST /webhook",
            "health": "GET /health"
        }
    }
