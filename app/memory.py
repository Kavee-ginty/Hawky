from typing import Dict, List, Any
from collections import deque
import time


class GroupMemory:
    """Sliding-window buffer keeping recent messages per WhatsApp chat for context resolution."""
    def __init__(self, max_messages: int = 12):
        self.max_messages = max_messages
        self._buffers: Dict[str, deque] = {}

    def append(self, chat_id: str, sender: str, text: str, has_media: bool = False, media_caption: str = "") -> None:
        if not chat_id:
            return
        if chat_id not in self._buffers:
            self._buffers[chat_id] = deque(maxlen=self.max_messages)
        
        entry = {
            "sender": sender or "Unknown",
            "text": text or media_caption or "[Media Attachment]",
            "has_media": has_media,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        }
        self._buffers[chat_id].append(entry)

    def get_recent_context(self, chat_id: str) -> List[Dict[str, Any]]:
        """Returns the list of recent messages formatted for LLM context."""
        if chat_id not in self._buffers:
            return []
        return list(self._buffers[chat_id])

    def format_context_for_llm(self, chat_id: str) -> str:
        messages = self.get_recent_context(chat_id)
        if not messages:
            return "No prior chat history available."
        
        lines = []
        for msg in messages:
            media_tag = " [Attached Media]" if msg.get("has_media") else ""
            lines.append(f"[{msg['timestamp']}] {msg['sender']}: {msg['text']}{media_tag}")
        return "\n".join(lines)


group_memory = GroupMemory()
