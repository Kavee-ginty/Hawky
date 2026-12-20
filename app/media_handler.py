import base64
import json
import logging
from typing import Dict, Any, Optional, Tuple, List
import httpx
from app.config import settings

logger = logging.getLogger(__name__)


class MediaHandler:
    """Handles WAHA media downloads and executes multimodal visual OCR & PDF task breakdown
    using Gemini 2.0 Flash inline base64 streaming (100% free plan compatible, zero external storage).
    """

    async def download_media(self, media_url: str) -> Tuple[Optional[bytes], str]:
        """Downloads image or document binary buffer from WAHA gateway or direct URL."""
        if not media_url:
            return None, ""

        # Handle local WAHA bridge URL
        url = media_url
        if media_url.startswith("/"):
            url = f"{settings.WAHA_BASE_URL.rstrip('/')}{media_url}"

        headers = {}
        try:
            gateway = httpx.URL(settings.WAHA_BASE_URL)
            target = httpx.URL(url)
            if (settings.WAHA_API_KEY and target.scheme == gateway.scheme
                    and target.host == gateway.host and target.port == gateway.port):
                headers["X-Api-Key"] = settings.WAHA_API_KEY

            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    content_type = resp.headers.get("Content-Type", "application/octet-stream").split(";")[0].strip()
                    if content_type == "application/octet-stream":
                        if url.endswith(".pdf"):
                            content_type = "application/pdf"
                        elif url.endswith((".jpg", ".jpeg")):
                            content_type = "image/jpeg"
                        elif url.endswith(".png"):
                            content_type = "image/png"
                    return resp.content, content_type
                else:
                    logger.error(f"Failed to download media [{resp.status_code}]: {resp.text}")
        except Exception as e:
            logger.exception(f"Error downloading media: {e}")
        return None, ""

    async def parse_receipt_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> Dict[str, Any]:
        """Performs multimodal Vision OCR on receipt image buffer using Gemini 2.0 Flash."""
        if not settings.GEMINI_API_KEY:
            return {"success": False, "error": "GEMINI_API_KEY is not configured."}

        model = settings.LLM_MODEL or "gemini-2.0-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {
            "x-goog-api-key": settings.GEMINI_API_KEY,
            "Content-Type": "application/json",
        }

        b64_data = base64.b64encode(image_bytes).decode("utf-8")
        prompt_text = (
            "Analyze this receipt / purchase image carefully. Extract all purchased items, quantities, and prices.\n"
            "Respond ONLY with a valid JSON object matching this schema:\n"
            "{\n"
            '  "merchant": "Store Name or Unknown",\n'
            '  "items": [{"name": "Item Name", "quantity": 1, "price": 0.0}],\n'
            '  "total_amount": 0.0,\n'
            '  "currency": "USD/LKR/EUR",\n'
            '  "summary": "Short 1-line summary of what was bought"\n'
            "}"
        )

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}},
                        {"text": prompt_text}
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.1,
                "response_mime_type": "application/json"
            }
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    parts = data.get("candidates", [])[0].get("content", {}).get("parts", [])
                    if parts and "text" in parts[0]:
                        parsed = json.loads(parts[0]["text"])
                        parsed["success"] = True
                        return parsed
                else:
                    logger.error(f"Gemini receipt OCR error [{resp.status_code}]: {resp.text}")
                    return {"success": False, "error": resp.text}
        except Exception as e:
            logger.exception(f"Error parsing receipt: {e}")
            return {"success": False, "error": str(e)}

        return {"success": False, "error": "No response from Gemini Vision."}

    async def parse_pdf_tasks(self, pdf_bytes: bytes) -> Dict[str, Any]:
        """Extracts actionable tasks, checklists, and specs from a PDF document using Gemini 2.0 Flash."""
        if not settings.GEMINI_API_KEY:
            return {"success": False, "error": "GEMINI_API_KEY is not configured."}

        model = settings.LLM_MODEL or "gemini-2.0-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {
            "x-goog-api-key": settings.GEMINI_API_KEY,
            "Content-Type": "application/json",
        }

        b64_data = base64.b64encode(pdf_bytes).decode("utf-8")
        prompt_text = (
            "You are a project manager. Read this PDF document and extract all actionable tasks, feature requirements, "
            "and sub-tasks into a clear structured breakdown.\n"
            "Respond ONLY with a valid JSON object matching this schema:\n"
            "{\n"
            '  "document_title": "Title of Doc",\n'
            '  "summary": "Brief 1-sentence overview",\n'
            '  "tasks": [\n'
            '    {\n'
            '      "title": "Task title",\n'
            '      "description": "Brief description",\n'
            '      "subtasks": ["Subtask 1", "Subtask 2"]\n'
            '    }\n'
            '  ]\n'
            "}"
        )

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "application/pdf", "data": b64_data}},
                        {"text": prompt_text}
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.1,
                "response_mime_type": "application/json"
            }
        }

        try:
            async with httpx.AsyncClient(timeout=40.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    parts = data.get("candidates", [])[0].get("content", {}).get("parts", [])
                    if parts and "text" in parts[0]:
                        parsed = json.loads(parts[0]["text"])
                        parsed["success"] = True
                        return parsed
                else:
                    logger.error(f"Gemini PDF extraction error [{resp.status_code}]: {resp.text}")
                    return {"success": False, "error": resp.text}
        except Exception as e:
            logger.exception(f"Error parsing PDF tasks: {e}")
            return {"success": False, "error": str(e)}

        return {"success": False, "error": "No response from Gemini PDF processor."}


media_handler = MediaHandler()
