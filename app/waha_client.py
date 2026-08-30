import httpx
import logging
from typing import Optional, Dict, Any
from app.config import settings

logger = logging.getLogger(__name__)


class WahaClient:
    """Async client to interact with the WAHA (WhatsApp HTTP API) Gateway."""
    def __init__(self, base_url: str = settings.WAHA_BASE_URL, api_key: Optional[str] = settings.WAHA_API_KEY):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if api_key:
            self.headers["X-Api-Key"] = api_key

    async def send_text(self, chat_id: str, text: str, reply_to: Optional[str] = None) -> Any:
        """Sends a plain text message or formatted markdown reply to a WhatsApp chat."""
        url = f"{self.base_url}/api/sendText"
        payload = {
            "session": "default",
            "chatId": chat_id,
            "text": text,
        }
        if reply_to:
            payload["reply_to"] = reply_to

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, json=payload, headers=self.headers)
                if resp.status_code in (200, 201):
                    try:
                        return resp.json()
                    except Exception:
                        return True
                logger.error(f"WAHA sendText failed [{resp.status_code}]: {resp.text}")
                return False
        except Exception as e:
            logger.exception(f"Error communicating with WAHA sendText: {e}")
            return False

    async def start_typing(self, chat_id: str) -> None:
        """Simulates human typing indicator in the WhatsApp group."""
        url = f"{self.base_url}/api/startTyping"
        payload = {"session": "default", "chatId": chat_id}
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(url, json=payload, headers=self.headers)
        except Exception as e:
            logger.debug(f"WAHA startTyping non-critical error: {e}")

    async def stop_typing(self, chat_id: str) -> None:
        """Stops human typing indicator."""
        url = f"{self.base_url}/api/stopTyping"
        payload = {"session": "default", "chatId": chat_id}
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(url, json=payload, headers=self.headers)
        except Exception as e:
            logger.debug(f"WAHA stopTyping non-critical error: {e}")

    async def send_file(self, chat_id: str, file_url: str, filename: str, caption: str = "") -> bool:
        """Sends an attachment (document/image) to the WhatsApp chat."""
        url = f"{self.base_url}/api/sendFile"
        payload = {
            "session": "default",
            "chatId": chat_id,
            "file": {
                "url": file_url,
                "filename": filename,
            },
            "caption": caption,
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=payload, headers=self.headers)
                return resp.status_code in (200, 201)
        except Exception as e:
            logger.exception(f"Error sending file via WAHA: {e}")
            return False

    async def get_session_status(self, session: str = "default") -> Dict[str, Any]:
        """Checks the connection status of the WhatsApp session (WORKING, SCAN_QR_CODE, STOPPED)."""
        url = f"{self.base_url}/api/sessions/{session}"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    return resp.json()
                return {"status": "UNKNOWN", "code": resp.status_code}
        except Exception as e:
            return {"status": "UNREACHABLE", "error": str(e)}


waha_client = WahaClient()
