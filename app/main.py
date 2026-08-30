import logging
from fastapi import FastAPI, Request, BackgroundTasks, HTTPException
from fastapi.responses import JSONResponse
from app.config import settings
from app.safety import is_bot_mentioned, extract_prompt, deduplicator, rate_limiter
from app.memory import group_memory
from app.waha_client import waha_client
from app.notion_tool import notion_tool
from app.agent import agent

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("hawky")

app = FastAPI(
    title="Hawky WhatsApp Project Management Agent",
    version="1.0.0",
    description="Autonomous WhatsApp agent that connects group chats with Notion PM"
)


from collections import deque
from datetime import datetime
from fastapi.responses import HTMLResponse

# In-memory recent activity log (last 25 events)
RECENT_LOGS = deque(maxlen=25)


async def process_whatsapp_message(payload: dict):
    """Background worker that handles mention filtering, agent reasoning, and WhatsApp replies."""
    log_entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "sender": "Unknown",
        "chat": "",
        "body": "",
        "is_mentioned": False,
        "action": "Processing...",
        "reply": None,
    }
    try:
        data = payload.get("data") or payload
        event_type = payload.get("event") or "message"

        if "message" not in event_type:
            return

        message_id = data.get("id") or data.get("_data", {}).get("id", {}).get("_serialized", "")
        chat_id = data.get("from") or data.get("chatId") or ""
        sender_name = data.get("_data", {}).get("notifyName") or data.get("author") or "Team Member"
        body = data.get("body") or data.get("text") or data.get("caption") or ""
        has_media = data.get("hasMedia", False)
        media_url = data.get("mediaUrl") or data.get("_data", {}).get("mediaUrl")
        from_me = data.get("fromMe", False)

        log_entry["sender"] = f"{sender_name} (me)" if from_me else sender_name
        log_entry["chat"] = chat_id
        log_entry["body"] = body

        # 1. Deduplication Gate
        if message_id and deduplicator.is_duplicate(message_id):
            log_entry["action"] = "Ignored (Duplicate message)"
            RECENT_LOGS.appendleft(log_entry)
            return

        # 2. Always record in rolling group memory
        group_memory.append(chat_id, sender_name, body, has_media=has_media)

        # 3. Mention / Direct Target Gate
        mentioned = is_bot_mentioned(payload, settings.BOT_PHONE_NUMBER)
        log_entry["is_mentioned"] = mentioned

        if not mentioned:
            log_entry["action"] = "Ignored (Bot was not tagged/mentioned)"
            RECENT_LOGS.appendleft(log_entry)
            logger.debug("Bot was not mentioned in message. Skipping agent processing.")
            return

        # 4. Anti-Ban Rate Limiter Gate
        if rate_limiter.is_rate_limited(chat_id):
            log_entry["action"] = "Blocked (Rate limit exceeded)"
            RECENT_LOGS.appendleft(log_entry)
            logger.warning(f"Rate limit exceeded for chat {chat_id}. Dropping request.")
            return

        logger.info(f"⚡ Processing mentioned prompt from {sender_name} in {chat_id}: '{body}'")
        log_entry["action"] = "Executing LLM Agent with Notion tools..."

        # 5. Extract prompt
        cleaned_prompt = extract_prompt(body, settings.BOT_PHONE_NUMBER)
        if not cleaned_prompt and not has_media:
            cleaned_prompt = "Hello, what can you help me with?"

        # 6. Emulate human typing indicator
        await waha_client.start_typing(chat_id)

        # 7. Fetch recent chat history
        context_history = group_memory.format_context_for_llm(chat_id)

        # 8. Run LLM Agent with Intent Classification and Notion tool calling
        reply_text, intent_res = await agent.run_with_intent(
            user_prompt=cleaned_prompt,
            context_history=context_history,
            attached_media_url=media_url
        )

        log_entry["reply"] = reply_text
        log_entry["intent"] = f"{intent_res.intent.value} ({intent_res.tier})"
        log_entry["action"] = f"Success [Intent: {intent_res.intent.value}]"
        RECENT_LOGS.appendleft(log_entry)

        # 9. Stop typing and send reply
        await waha_client.stop_typing(chat_id)
        await waha_client.send_text(chat_id, reply_text, reply_to=message_id)
        logger.info(f"✅ Successfully replied to {chat_id} (Intent: {intent_res.intent.value})")

    except Exception as e:
        logger.exception(f"Unhandled error in message processing: {e}")
        log_entry["action"] = f"Error: {str(e)}"
        RECENT_LOGS.appendleft(log_entry)
        try:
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
                    <div style="font-size:0.85rem;color:#94a3b8;margin-top:4px;">Auto-refreshes every 5 seconds</div>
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
        "bot_number": settings.clean_bot_id or "Not Configured",
        "llm_provider": settings.LLM_PROVIDER,
        "notion_configured": notion_ready,
        "waha_bridge": waha_status,
    }


@app.get("/")
async def root():
    return {
        "service": "Hawky WhatsApp Project Management Agent",
        "status": "online",
        "endpoints": {
            "live_monitor": "GET /logs",
            "webhook": "POST /webhook",
            "health": "GET /health"
        }
    }
