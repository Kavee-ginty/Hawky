import unittest
from unittest.mock import AsyncMock, patch, MagicMock
from app.classifier import (
    IntentType,
    IntentResult,
    FastPathClassifier,
    LLMIntentClassifier,
    intent_classifier,
)
from app.agent import get_scoped_tools, get_help_menu, agent, TOOL_SCOPES


class TestIntentClassifier(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.fast_path = FastPathClassifier()
        self.llm_classifier = LLMIntentClassifier()

    def test_fast_path_conversational_help(self):
        prompts = ["hi", "Hello!", "hey", "help", "menu", "commands", "who are you?", "what can you do", "ping"]
        for p in prompts:
            res = self.fast_path.classify(p)
            self.assertIsNotNone(res, f"Failed for prompt: {p}")
            self.assertEqual(res.intent, IntentType.CONVERSATIONAL_HELP)
            self.assertEqual(res.tier, "fast_path")

    def test_fast_path_task_management(self):
        prompts = [
            "create task: Build payment gateway",
            "add task: Setup Redis cache",
            "log task: Fix CSS alignment",
            "mark done",
            "mark in progress",
            "mark blocked",
            "list tasks in progress",
            "query task status",
            "log progress on 'Auth flow': JWT completed"
        ]
        for p in prompts:
            res = self.fast_path.classify(p)
            self.assertIsNotNone(res, f"Failed for prompt: {p}")
            self.assertEqual(res.intent, IntentType.TASK_MANAGEMENT)

    def test_fast_path_workspace_search(self):
        prompts = [
            "search workspace for onboarding guide",
            "search for security policy",
            "find doc on API v2",
            "find page sprint retrospective",
            "fetch page https://notion.so/12345"
        ]
        for p in prompts:
            res = self.fast_path.classify(p)
            self.assertIsNotNone(res, f"Failed for prompt: {p}")
            self.assertEqual(res.intent, IntentType.WORKSPACE_SEARCH)

    def test_fast_path_project_reporting(self):
        prompts = [
            "give me a project summary",
            "standup report for today",
            "overview of current sprint",
            "progress report breakdown",
            "status breakdown for release"
        ]
        for p in prompts:
            res = self.fast_path.classify(p)
            self.assertIsNotNone(res, f"Failed for prompt: {p}")
            self.assertEqual(res.intent, IntentType.PROJECT_REPORTING)

    def test_fast_path_collaboration(self):
        prompts = [
            "comment on sprint board: ready for review",
            "add note to page: looks good",
            "list team members in Notion",
            "who is in our workspace",
            "show teamspaces"
        ]
        for p in prompts:
            res = self.fast_path.classify(p)
            self.assertIsNotNone(res, f"Failed for prompt: {p}")
            self.assertEqual(res.intent, IntentType.COLLABORATION)

    def test_fast_path_database_admin(self):
        prompts = [
            "create database for customer feedback",
            "make database with sprint columns",
            "create folder 'Design Assets'"
        ]
        for p in prompts:
            res = self.fast_path.classify(p)
            self.assertIsNotNone(res, f"Failed for prompt: {p}")
            self.assertEqual(res.intent, IntentType.DATABASE_ADMIN)

    def test_fast_path_file_attachment(self):
        prompts = [
            "upload file to Notion",
            "attach to task 'Landing Page'",
            "link file https://example.com/spec.pdf"
        ]
        for p in prompts:
            res = self.fast_path.classify(p)
            self.assertIsNotNone(res, f"Failed for prompt: {p}")
            self.assertEqual(res.intent, IntentType.FILE_ATTACHMENT)

        # When media is attached
        media_res = self.fast_path.classify("here is the screenshot", has_media=True)
        self.assertEqual(media_res.intent, IntentType.FILE_ATTACHMENT)

    @patch("app.classifier.httpx.AsyncClient")
    async def test_llm_intent_classifier_gemini(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": '{"intent": "WORKSPACE_SEARCH", "confidence": 0.96}'}]
                    }
                }
            ]
        }
        mock_http = AsyncMock()
        mock_http.post.return_value = mock_resp
        mock_http.__aenter__.return_value = mock_http
        mock_client_cls.return_value = mock_http

        res = await self.llm_classifier._classify_gemini("Where can I read the product spec for Q4?")
        self.assertEqual(res.intent, IntentType.WORKSPACE_SEARCH)
        self.assertEqual(res.tier, "llm")
        self.assertAlmostEqual(res.confidence, 0.96)


class TestAgentToolScoping(unittest.IsolatedAsyncioTestCase):

    def test_tool_scopes_mapping(self):
        for intent in IntentType:
            tools = get_scoped_tools(intent)
            if intent == IntentType.CONVERSATIONAL_HELP:
                self.assertEqual(len(tools), 0)
            elif intent == IntentType.TASK_MANAGEMENT:
                names = [t["function"]["name"] for t in tools]
                self.assertIn("create_task", names)
                self.assertIn("update_task_status", names)
                self.assertNotIn("notion_create_database", names)
            elif intent == IntentType.WORKSPACE_SEARCH:
                names = [t["function"]["name"] for t in tools]
                self.assertIn("notion_search", names)
                self.assertIn("notion_fetch", names)
                self.assertNotIn("create_task", names)

    def test_help_menu_content(self):
        menu = get_help_menu()
        self.assertIn("Hawky", menu)
        self.assertIn("Task Management", menu)
        self.assertIn("Notion & Workspace Search", menu)
        self.assertIn("Reports & Standup", menu)

    async def test_agent_run_fast_path_help(self):
        reply, intent_res = await agent.run_with_intent(user_prompt="help")
        self.assertEqual(intent_res.intent, IntentType.CONVERSATIONAL_HELP)
        self.assertEqual(intent_res.tier, "fast_path")
        self.assertIn("Hawky", reply)
        self.assertIn("Task Management", reply)

    async def test_agent_run_fast_path_greeting(self):
        reply, intent_res = await agent.run_with_intent(user_prompt="hi")
        self.assertEqual(intent_res.intent, IntentType.CONVERSATIONAL_HELP)
        self.assertIn("Hello! I am *Hawky*", reply)


if __name__ == "__main__":
    unittest.main()
