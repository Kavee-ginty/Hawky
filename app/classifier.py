import re
import json
import logging
from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, List
import httpx
from app.config import settings

logger = logging.getLogger(__name__)


class IntentType(str, Enum):
    TASK_MANAGEMENT = "TASK_MANAGEMENT"
    WORKSPACE_SEARCH = "WORKSPACE_SEARCH"
    PROJECT_REPORTING = "PROJECT_REPORTING"
    COLLABORATION = "COLLABORATION"
    DATABASE_ADMIN = "DATABASE_ADMIN"
    FILE_ATTACHMENT = "FILE_ATTACHMENT"
    UNDO_ACTION = "UNDO_ACTION"
    CONFIRM_UNDO = "CONFIRM_UNDO"
    CANCEL_UNDO = "CANCEL_UNDO"
    ACTION_HISTORY = "ACTION_HISTORY"
    CONVERSATIONAL_HELP = "CONVERSATIONAL_HELP"
    GENERAL_REASONING = "GENERAL_REASONING"


@dataclass
class IntentResult:
    intent: IntentType
    confidence: float = 1.0
    tier: str = "fast_path"  # "fast_path" or "llm"
    extracted_entities: Dict[str, Any] = field(default_factory=dict)


class FastPathClassifier:
    """Ultra-fast regex and rule-based intent classifier (< 1ms)."""

    def __init__(self):
        # Compiled patterns for high-frequency user actions
        self.patterns = [
            # 1. Conversational / Help
            (
                IntentType.CONVERSATIONAL_HELP,
                re.compile(
                    r"^(hi|hello|hey|help|menu|commands|who are you|what can you do|ping|test)[\?!.\s]*$",
                    re.IGNORECASE,
                ),
            ),
            # 2. Undo Confirmation & Cancellation
            (
                IntentType.CONFIRM_UNDO,
                re.compile(
                    r"^(confirm undo|confirm rollback|yes confirm undo|confirm)[\?!.\s]*$",
                    re.IGNORECASE,
                ),
            ),
            (
                IntentType.CANCEL_UNDO,
                re.compile(
                    r"^(cancel undo|dismiss undo|reject undo|cancel)[\?!.\s]*$",
                    re.IGNORECASE,
                ),
            ),
            # 3. Undo Request
            (
                IntentType.UNDO_ACTION,
                re.compile(
                    r"\b(undo|revert|rollback)\b",
                    re.IGNORECASE,
                ),
            ),
            # 4. Action History & Audit Log
            (
                IntentType.ACTION_HISTORY,
                re.compile(
                    r"\b(action history|undo history|recent changes|what changes were made|change log|show history|list history)\b",
                    re.IGNORECASE,
                ),
            ),
            # 4. Project Reporting & Standup
            (
                IntentType.PROJECT_REPORTING,
                re.compile(
                    r"\b(project summary|standup|overview|progress report|sprint summary|status breakdown|completion rate)\b",
                    re.IGNORECASE,
                ),
            ),
            # 5. File, Receipts & Media Attachment (Recording Purchases)
            (
                IntentType.FILE_ATTACHMENT,
                re.compile(
                    r"\b(attach|upload file|upload image|link file|attach to task|link media|log receipt|here is (the )?receipt|bought|purchased|pdf as tasks)\b",
                    re.IGNORECASE,
                ),
            ),
            # 6. Task Management, Assignments & Meetings
            (
                IntentType.TASK_MANAGEMENT,
                re.compile(
                    r"\b(create task|add task|new task|log task|todo:?|query task|list tasks?|active tasks?|tasks? (in progress|done|blocked|not started)|mark (?:task \d+|[\w\s]+)?\s*(?:as )?(?:done|completed|finished|in progress|blocked)|update status|log progress|note on task|create following tasks|assign \w+|what are my tasks|my tasks|everyone'?s tasks|all tasks|all the tasks|tasks of \w+|whats tasks of \w+|whats \w+'s tasks|what are \w+'s tasks|schedule (a )?(team )?meeting|set reminder|remind|change (the )?task|edit (the )?task|update (the )?task|rename (the )?task|modify (the )?task|delete (the )?task|delete [\"'].*?[\"']|delete .*? from tasks|remove (the )?task|remove [\"'].*?[\"']|remove .*? from tasks|replace (the )?task)\b",
                    re.IGNORECASE,
                ),
            ),
            # 7. Workspace Search, Fetch & Query Receipts
            (
                IntentType.WORKSPACE_SEARCH,
                re.compile(
                    r"\b(search (workspace|for|in|notion|docs)|find (doc|page|wiki|spec|notes?)|fetch (page|database|view|doc)|show (me )?(the )?receipt|view receipt|find receipt|check receipt|what receipts?|receipt for)\b",
                    re.IGNORECASE,
                ),
            ),
            # 8. Collaboration, Roster & Team
            (
                IntentType.COLLABORATION,
                re.compile(
                    r"\b(comment (on|to)|add note to page|list (users|members|team)|who is (on|in)|show teams?|teamspaces?|tags of members|mark me as|project leader|roster)\b",
                    re.IGNORECASE,
                ),
            ),
            # 9. Database & Project Workspace Administration
            (
                IntentType.DATABASE_ADMIN,
                re.compile(
                    r"\b(create database|new database|make database|create table|new schema|create folder|create project|always use it in this project)\b",
                    re.IGNORECASE,
                ),
            ),
        ]

    def classify(self, prompt: str, has_media: bool = False, quoted_body: str = "") -> Optional[IntentResult]:
        clean_text = prompt.strip()

        # If user attached media and prompt is short/empty or asks to attach
        if has_media:
            return IntentResult(
                intent=IntentType.FILE_ATTACHMENT,
                confidence=0.95,
                tier="fast_path",
                extracted_entities={"has_media": True},
            )

        # Check against clean_text first, then combined with quoted_body if available
        texts_to_check = [clean_text]
        if quoted_body:
            texts_to_check.append(f"{clean_text} {quoted_body}")

        for intent, pattern in self.patterns:
            for text in texts_to_check:
                if pattern.search(text):
                    return IntentResult(
                        intent=intent,
                        confidence=0.98,
                        tier="fast_path",
                        extracted_entities={"matched_pattern": pattern.pattern},
                    )

        return None


class LLMIntentClassifier:
    """Lightweight structured intent classifier using fast LLM fallback."""

    SYSTEM_PROMPT = """You are an intent classifier for Hawky, a WhatsApp Project Management agent connected to Notion.
Classify the user instruction into EXACTLY ONE of the following intent categories:

1. TASK_MANAGEMENT: Creating tasks, editing/updating task titles/descriptions, changing task status, querying task lists, logging task progress.
2. WORKSPACE_SEARCH: Searching workspace docs, reading wikis, fetching Notion pages or databases.
3. PROJECT_REPORTING: Standup summaries, overall project progress metrics, blocker analysis.
4. COLLABORATION: Adding comments to pages, reading comments, looking up workspace team members/users.
5. DATABASE_ADMIN: Creating new databases, schemas, or folders.
6. FILE_ATTACHMENT: Uploading files, attaching URLs or media.
7. CONVERSATIONAL_HELP: Greetings, help menu, questions about capabilities.
8. GENERAL_REASONING: Complex multi-step instructions or ambiguous queries.

Respond with ONLY valid JSON with this exact structure:
{"intent": "INTENT_NAME", "confidence": 0.95}"""

    async def classify(self, prompt: str, context_history: str = "") -> IntentResult:
        """Calls the LLM to classify user intent when fast-path does not match."""
        # Check available API keys
        if settings.LLM_PROVIDER.lower() == "openai" or (not settings.GEMINI_API_KEY and settings.OPENAI_API_KEY):
            return await self._classify_openai(prompt, context_history)
        elif settings.GEMINI_API_KEY:
            return await self._classify_gemini(prompt, context_history)
        else:
            return IntentResult(
                intent=IntentType.GENERAL_REASONING,
                confidence=0.5,
                tier="fallback",
            )

    async def _classify_gemini(self, prompt: str, context_history: str = "") -> IntentResult:
        model = "gemini-flash-lite-latest"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {
            "x-goog-api-key": settings.GEMINI_API_KEY,
            "Content-Type": "application/json",
        }

        user_content = f"INSTRUCTION: {prompt}"
        if context_history:
            user_content = f"RECENT CHAT CONTEXT:\n{context_history}\n\n{user_content}"

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": f"{self.SYSTEM_PROMPT}\n\n{user_content}"}],
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "response_mime_type": "application/json",
            },
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        text = candidates[0]["content"]["parts"][0]["text"]
                        parsed = json.loads(text)
                        intent_str = parsed.get("intent", "").upper()
                        conf = float(parsed.get("confidence", 0.9))
                        if intent_str in IntentType.__members__:
                            return IntentResult(
                                intent=IntentType[intent_str],
                                confidence=conf,
                                tier="llm",
                            )
        except Exception as e:
            logger.warning(f"Gemini intent classification fallback error: {e}")

        return IntentResult(intent=IntentType.GENERAL_REASONING, confidence=0.5, tier="fallback")

    async def _classify_openai(self, prompt: str, context_history: str = "") -> IntentResult:
        model = settings.LLM_MODEL or "gpt-4o-mini"
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }

        user_content = f"INSTRUCTION: {prompt}"
        if context_history:
            user_content = f"RECENT CHAT CONTEXT:\n{context_history}\n\n{user_content}"

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": self.SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.0,
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["choices"][0]["message"]["content"]
                    parsed = json.loads(text)
                    intent_str = parsed.get("intent", "").upper()
                    conf = float(parsed.get("confidence", 0.9))
                    if intent_str in IntentType.__members__:
                        return IntentResult(
                            intent=IntentType[intent_str],
                            confidence=conf,
                            tier="llm",
                        )
        except Exception as e:
            logger.warning(f"OpenAI intent classification fallback error: {e}")

        return IntentResult(intent=IntentType.GENERAL_REASONING, confidence=0.5, tier="fallback")


class IntentClassifier:
    """Unified multi-tier Intent Classifier for Hawky."""

    def __init__(self):
        self.fast_path = FastPathClassifier()
        self.llm_classifier = LLMIntentClassifier()

    async def classify(
        self,
        prompt: str,
        context_history: str = "",
        has_media: bool = False,
        quoted_body: str = "",
    ) -> IntentResult:
        """Classifies incoming prompt using sub-millisecond FastPath first, then fast LLM."""
        # 1. Tier 1: Fast-Path Regex Check
        fast_result = self.fast_path.classify(prompt, has_media=has_media, quoted_body=quoted_body)
        if fast_result is not None:
            logger.info(f"⚡ Fast-Path Intent Detected: {fast_result.intent.value} (conf: {fast_result.confidence})")
            return fast_result

        # 2. Tier 2: Lightweight LLM Intent Classifier
        logger.info(f"🤖 Invoking Tier-2 LLM Intent Classifier for prompt: '{prompt}'")
        effective_context = context_history
        if quoted_body:
            effective_context = f"[REPLYING TO QUOTED MESSAGE]:\n{quoted_body}\n\n{effective_context}".strip()
        llm_result = await self.llm_classifier.classify(prompt, effective_context)
        logger.info(f"🎯 LLM Intent Classified: {llm_result.intent.value} (conf: {llm_result.confidence})")
        return llm_result


intent_classifier = IntentClassifier()
