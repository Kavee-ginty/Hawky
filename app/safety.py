import time
import os
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Any
from collections import OrderedDict
import logging

logger = logging.getLogger(__name__)


class MessageDeduplicator:
    """Persistent + LRU + TTL cache to deduplicate webhook events and prevent double execution across restarts."""
    def __init__(self, max_size: int = 2000, ttl_seconds: int = 1800, cache_file: str = "data/dedup_cache.json"):
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self.cache_file = Path(cache_file)
        self._cache: OrderedDict[str, float] = OrderedDict()
        self._load()

    def _load(self) -> None:
        """Loads cached message IDs from persistent disk storage."""
        try:
            if self.cache_file.exists():
                with open(self.cache_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    now = time.time()
                    for mid, ts in data.items():
                        if now - ts <= self.ttl_seconds:
                            self._cache[mid] = ts
                logger.info(f"Loaded {len(self._cache)} cached message IDs from {self.cache_file}")
        except Exception as e:
            logger.warning(f"Failed to load dedup cache: {e}")

    def _save(self) -> None:
        """Saves current cache to disk storage."""
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.cache_file, "w", encoding="utf-8") as f:
                json.dump(dict(self._cache), f)
        except Exception as e:
            logger.debug(f"Failed to save dedup cache: {e}")

    def is_duplicate(self, message_id: str) -> bool:
        if not message_id:
            return False
        now = time.time()
        self._cleanup(now)
        if message_id in self._cache:
            return True
        self._cache[message_id] = now
        if len(self._cache) > self.max_size:
            self._cache.popitem(last=False)
        self._save()
        return False

    def _cleanup(self, now: float) -> None:
        mutated = False
        while self._cache:
            first_key, first_time = next(iter(self._cache.items()))
            if now - first_time > self.ttl_seconds:
                self._cache.pop(first_key)
                mutated = True
            else:
                break
        if mutated:
            self._save()


class RateLimiter:
    """Sliding-window rate limiter per chat/group to protect the WhatsApp account."""
    def __init__(self, max_calls: int = 6, period_seconds: int = 60):
        self.max_calls = max_calls
        self.period_seconds = period_seconds
        self._history: Dict[str, List[float]] = {}

    def is_rate_limited(self, chat_id: str) -> bool:
        now = time.time()
        timestamps = self._history.get(chat_id, [])
        # Filter out timestamps older than window
        timestamps = [t for t in timestamps if now - t < self.period_seconds]
        if len(timestamps) >= self.max_calls:
            self._history[chat_id] = timestamps
            return True
        timestamps.append(now)
        self._history[chat_id] = timestamps
        return False


deduplicator = MessageDeduplicator()
rate_limiter = RateLimiter()


def is_message_stale(timestamp: Optional[Any], max_age_seconds: int = 120) -> bool:
    """Checks if a message timestamp is older than max_age_seconds."""
    if timestamp is None or timestamp == "" or timestamp == 0:
        return False
    try:
        ts = float(timestamp)
        # Convert milliseconds to seconds if needed
        if ts > 1e11:
            ts = ts / 1000.0
        now = time.time()
        return (now - ts) > max_age_seconds
    except Exception:
        return False


def is_sticker_message(payload: dict) -> bool:
    """Detects if incoming payload is a WhatsApp sticker message."""
    data = payload.get("payload") or payload.get("data") or payload
    if not isinstance(data, dict):
        return False

    if data.get("isSticker") or payload.get("isSticker"):
        return True

    msg_type = str(
        data.get("type")
        or data.get("_data", {}).get("type")
        or payload.get("type")
        or data.get("mediaType")
        or ""
    ).lower()

    if msg_type in ("sticker", "stickermessage", "image/webp"):
        return True

    mimetype = str(
        data.get("mimetype")
        or data.get("_data", {}).get("mimetype")
        or (data.get("media", {}) if isinstance(data.get("media"), dict) else {}).get("mimetype")
        or ""
    ).lower()

    if "webp" in mimetype or "sticker" in mimetype:
        return True

    if data.get("sticker") or data.get("stickerMessage") or data.get("_data", {}).get("sticker"):
        return True

    return False


def is_ignored_message_type(payload: dict) -> bool:
    """Detects if message is a sticker, reaction, poll, or system protocol message that should not trigger replies."""
    if is_sticker_message(payload):
        return True

    data = payload.get("payload") or payload.get("data") or payload
    if not isinstance(data, dict):
        return False

    event = str(payload.get("event") or "").lower()
    if any(k in event for k in ("reaction", "poll", "call", "presence", "ack")):
        return True

    msg_type = str(
        data.get("type")
        or data.get("_data", {}).get("type")
        or payload.get("type")
        or ""
    ).lower()

    if msg_type in ("reaction", "reactionmessage", "poll", "poll_creation", "poll_update", "protocol", "call_log"):
        return True

    if data.get("reaction") or data.get("reactionMessage") or data.get("pollCreationMessage") or data.get("protocolMessage"):
        return True

    return False


def is_bot_mentioned(payload: dict, bot_phone_number: str) -> bool:
    """
    Determines if the bot is explicitly targeted in a WhatsApp message.
    Supports phone number mentions, LID mentions, natural name references ('hawky'),
    and media messages containing expense/task keywords.
    """
    if is_ignored_message_type(payload):
        return False

    data = payload.get("payload") or payload.get("data") or payload
    from_me = data.get("fromMe", False)

    from app.config import settings

    clean_param = bot_phone_number.strip().replace("+", "").replace(" ", "").replace("-", "") if bot_phone_number else ""
    if clean_param.endswith("@c.us"):
        clean_param = clean_param.replace("@c.us", "")

    bot_ids = {settings.clean_bot_id, settings.clean_bot_lid, clean_param}
    # Also collect any dynamic IDs passed from bridge
    if payload.get("botLid"):
        bot_ids.add(str(payload.get("botLid")).split("@")[0].split(":")[0])
    if payload.get("botJid"):
        bot_ids.add(str(payload.get("botJid")).split("@")[0].split(":")[0])

    bot_ids.discard("")

    body = (data.get("body") or data.get("text") or data.get("caption") or "").lower()
    has_media = data.get("hasMedia", False) or bool(data.get("mediaUrl"))
    mentioned_list = (
        data.get("mentionedJidList")
        or data.get("mentionedIds")
        or data.get("mentions")
        or data.get("_data", {}).get("mentionedJidList")
        or []
    )
    quoted_participant = str(
        data.get("quotedMsg", {}).get("participant")
        or data.get("quotedMsg", {}).get("from")
        or data.get("_data", {}).get("quotedParticipant")
        or ""
    )

    # 1. Check text body for explicit @<id>, @hawky, @bot tags, or direct greeting (e.g. 'Hi hawky')
    has_greeting = bool(re.search(r"\b(hi|hello|hey)\s+hawky\b", body, re.IGNORECASE))
    has_text_mention = any(f"@{bid}" in body for bid in bot_ids) or "@bot" in body or "@hawky" in body or has_greeting

    # 2. Check media with expense/task context (e.g. receipt or PDF upload in group)
    if has_media and any(kw in body for kw in ("receipt", "invoice", "bought", "purchase", "pdf", "tasks", "attach")):
        has_text_mention = True

    # 3. Check mentioned JID list
    has_jid_mention = any(
        any(bid in str(jid) for bid in bot_ids)
        for jid in mentioned_list
    )

    # 4. Check quote participant
    has_quote_mention = any(bid in quoted_participant for bid in bot_ids)

    is_mentioned = has_text_mention or has_jid_mention or has_quote_mention

    # Check if message is from the bot itself
    if from_me:
        return is_mentioned and ("@hawky" in body or "@bot" in body or has_greeting or any(f"@{bid}" in body for bid in bot_ids))

    chat_id = data.get("from") or data.get("chatId") or ""

    # Ignore WhatsApp Status / Stories and Broadcast lists
    if not chat_id or chat_id == "status@broadcast" or chat_id.endswith("@broadcast"):
        return False

    # Check if direct 1-on-1 message (ends with @c.us or @s.whatsapp.net)
    if chat_id.endswith("@c.us") or chat_id.endswith("@s.whatsapp.net"):
        return True

    return is_mentioned


def extract_prompt(raw_text: str, bot_phone_number: str) -> str:
    """Strips the bot @mention tags (phone number, LID, @bot, @hawky, greeting) from the message."""
    if not raw_text:
        return ""
    from app.config import settings

    bot_ids = {settings.clean_bot_id, settings.clean_bot_lid}
    bot_ids.discard("")

    cleaned = raw_text
    for bid in bot_ids:
        cleaned = re.sub(rf"@{bid}(?:@[\w\.]+)?", "", cleaned, flags=re.IGNORECASE)

    cleaned = re.sub(r"@bot\b|@hawky\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^\s*(hi|hello|hey)\s+hawky\s*[,:]?\s*", "", cleaned, flags=re.IGNORECASE)
    # Also strip any leading mention pattern like @1234567890 if at start
    cleaned = re.sub(r"^@\d+\s*", "", cleaned.strip())
    return cleaned.strip()


def extract_quoted_info(payload: dict) -> Dict[str, Any]:
    """Extracts quoted (replied-to) message details from WAHA webhook payload."""
    data = payload.get("payload") or payload.get("data") or payload
    quoted_msg = data.get("quotedMsg") or data.get("replyTo") or data.get("_data", {}).get("quotedMsg") or {}
    
    quoted_id = (
        data.get("replyTo", {}).get("id")
        or (quoted_msg.get("id") if isinstance(quoted_msg, dict) else "")
        or data.get("_data", {}).get("quotedStanzaID")
        or data.get("quotedMsgId")
        or ""
    )
    
    quoted_body = ""
    if isinstance(quoted_msg, dict):
        quoted_body = (
            quoted_msg.get("body")
            or quoted_msg.get("text")
            or quoted_msg.get("caption")
            or quoted_msg.get("conversation")
            or ""
        )
    
    quoted_author = (
        data.get("quotedParticipant")
        or data.get("_data", {}).get("quotedParticipant")
        or (quoted_msg.get("participant") if isinstance(quoted_msg, dict) else "")
        or (quoted_msg.get("from") if isinstance(quoted_msg, dict) else "")
        or ""
    )
    
    return {
        "quoted_id": str(quoted_id).strip() if quoted_id else None,
        "quoted_body": str(quoted_body).strip(),
        "quoted_author": str(quoted_author).strip()
    }
