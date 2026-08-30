import unittest
from unittest.mock import AsyncMock, patch, MagicMock
from app.notion_mcp import NotionMCPClient
from app.agent import execute_tool, format_tool_fallback, TOOLS_DEFINITIONS


class TestNotionMCPClient(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.client = NotionMCPClient(token="mock_token_123", database_id="mock_db_456")

    @patch("app.notion_mcp.httpx.AsyncClient")
    async def test_notion_search(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "results": [
                {
                    "object": "page",
                    "id": "p1",
                    "url": "https://notion.so/p1",
                    "properties": {
                        "Name": {"id": "title", "title": [{"plain_text": "Sprint 3 Roadmap"}]}
                    }
                }
            ]
        }
        mock_http = AsyncMock()
        mock_http.post.return_value = mock_resp
        mock_http.__aenter__.return_value = mock_http
        mock_client_cls.return_value = mock_http

        res = await self.client.notion_search(query="Sprint 3")
        self.assertTrue(res["success"])
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["results"][0]["title"], "Sprint 3 Roadmap")

    @patch("app.notion_mcp.httpx.AsyncClient")
    async def test_notion_fetch_self(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "id": "bot_user_1",
            "name": "Hawky Agent",
            "type": "bot"
        }
        mock_http = AsyncMock()
        mock_http.get.return_value = mock_resp
        mock_http.__aenter__.return_value = mock_http
        mock_client_cls.return_value = mock_http

        res = await self.client.notion_fetch(target_id_or_url="self")
        self.assertTrue(res["success"])
        self.assertIn("self", res)
        self.assertEqual(res["self"]["user"]["name"], "Hawky Agent")
        self.assertIn("search", res["self"]["current_tool_access"])

    @patch("app.notion_mcp.httpx.AsyncClient")
    async def test_notion_create_pages(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "id": "new_p_1",
            "url": "https://notion.so/new_p_1"
        }
        mock_http = AsyncMock()
        mock_http.post.return_value = mock_resp
        mock_http.__aenter__.return_value = mock_http
        mock_client_cls.return_value = mock_http

        res = await self.client.notion_create_pages(
            pages=[
                {"title": "Architecture Doc", "content": "# Architecture\n- Service A\n- Service B", "icon": "📐"}
            ],
            parent_id="mock_db_456"
        )
        self.assertTrue(res["success"])
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["pages"][0]["title"], "Architecture Doc")

    @patch("app.notion_mcp.httpx.AsyncClient")
    async def test_notion_update_page(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"id": "p1"}
        mock_http = AsyncMock()
        mock_http.patch.return_value = mock_resp
        mock_http.__aenter__.return_value = mock_http
        mock_client_cls.return_value = mock_http

        res = await self.client.notion_update_page(
            page_id="p1",
            properties={"Status": "Done"},
            new_str="Updated specs."
        )
        self.assertTrue(res["success"])
        self.assertEqual(res["page_id"], "p1")

    @patch("app.notion_mcp.httpx.AsyncClient")
    async def test_notion_create_comment(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"id": "c1"}
        mock_http = AsyncMock()
        mock_http.post.return_value = mock_resp
        mock_http.__aenter__.return_value = mock_http
        mock_client_cls.return_value = mock_http

        res = await self.client.notion_create_comment(page_id="p1", text="Looks good to merge!")
        self.assertTrue(res["success"])
        self.assertEqual(res["comment_id"], "c1")

    @patch("app.notion_mcp.httpx.AsyncClient")
    async def test_notion_get_users(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "results": [
                {"id": "u1", "name": "Alice Developer", "type": "person", "person": {"email": "alice@company.com"}}
            ]
        }
        mock_http = AsyncMock()
        mock_http.get.return_value = mock_resp
        mock_http.__aenter__.return_value = mock_http
        mock_client_cls.return_value = mock_http

        res = await self.client.notion_get_users()
        self.assertTrue(res["success"])
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["users"][0]["name"], "Alice Developer")

    async def test_notion_file_upload_and_async_task(self):
        upload_res = await self.client.notion_create_file_upload(filename="schema.sql")
        self.assertTrue(upload_res["success"])
        self.assertIn("upload_url", upload_res)

        task_res = await self.client.notion_get_async_task(task_id="task_789")
        self.assertTrue(task_res["success"])
        self.assertEqual(task_res["status"], "succeeded")


class TestAgentExecutionAndFormatting(unittest.IsolatedAsyncioTestCase):

    def test_tools_definitions_count_and_keys(self):
        self.assertGreaterEqual(len(TOOLS_DEFINITIONS), 15)
        names = [t["function"]["name"] for t in TOOLS_DEFINITIONS]
        self.assertIn("create_task", names)
        self.assertIn("notion_search", names)
        self.assertIn("notion_fetch", names)
        self.assertIn("notion_create_pages", names)
        self.assertIn("notion_update_page", names)
        self.assertIn("notion_create_database", names)
        self.assertIn("notion_create_comment", names)
        self.assertIn("notion_get_users", names)
        self.assertIn("notion_get_teams", names)

    @patch("app.agent.notion_mcp_client.notion_search")
    async def test_execute_tool_dispatch(self, mock_search):
        mock_search.return_value = {"success": True, "results": [{"title": "Doc A", "type": "page"}]}
        res = await execute_tool("notion_search", {"query": "Doc"})
        self.assertTrue(res["success"])

        # Test hyphenated name routing
        res_hyphen = await execute_tool("notion-search", {"query": "Doc"})
        self.assertTrue(res_hyphen["success"])

    def test_format_tool_fallback_search(self):
        result = {
            "success": True,
            "query": "Bug",
            "results": [
                {"title": "Auth Crash", "type": "page"},
                {"title": "Bugs Database", "type": "database"}
            ]
        }
        msg = format_tool_fallback("notion_search", result)
        self.assertIn("Auth Crash", msg)
        self.assertIn("Bugs Database", msg)
        self.assertIn("🔍", msg)

    def test_format_tool_fallback_self(self):
        result = {
            "success": True,
            "self": {
                "user": {"name": "Hawky Bot", "type": "bot"},
                "workspace": {"name": "Acme Corp"}
            }
        }
        msg = format_tool_fallback("notion_fetch", result)
        self.assertIn("Hawky Bot", msg)
        self.assertIn("Acme Corp", msg)
        self.assertIn("All MCP tools active", msg)

    def test_format_tool_fallback_users(self):
        result = {
            "success": True,
            "users": [
                {"name": "Alice", "type": "person", "email": "alice@test.com"}
            ]
        }
        msg = format_tool_fallback("notion_get_users", result)
        self.assertIn("Alice", msg)
        self.assertIn("alice@test.com", msg)


if __name__ == "__main__":
    unittest.main()
