import unittest
from unittest.mock import AsyncMock, patch, MagicMock
from app.notion_tool import NotionPMTool


class TestNotionPMTool(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tool = NotionPMTool(api_key="mock_key", database_id="mock_db_123")

    @patch("app.notion_tool.httpx.AsyncClient")
    async def test_create_task(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "id": "page_123",
            "url": "https://notion.so/page_123"
        }
        
        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_client.__aenter__.return_value = mock_client
        mock_client_cls.return_value = mock_client

        result = await self.tool.create_task(
            title="Design landing page",
            description="Create mobile-first mockups",
            priority="High",
            status="In Progress",
            due_date="2026-09-15"
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["task_id"], "page_123")
        self.assertEqual(result["priority"], "High")
        self.assertEqual(result["status"], "In Progress")

    @patch("app.notion_tool.httpx.AsyncClient")
    async def test_query_tasks(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "results": [
                {
                    "id": "task_1",
                    "url": "https://notion.so/task_1",
                    "properties": {
                        "Name": {"title": [{"plain_text": "Setup CI/CD"}]},
                        "Status": {"select": {"name": "In Progress"}},
                        "Priority": {"select": {"name": "High"}}
                    }
                }
            ]
        }

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_client.__aenter__.return_value = mock_client
        mock_client_cls.return_value = mock_client

        result = await self.tool.query_tasks(status="In Progress")
        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["tasks"][0]["title"], "Setup CI/CD")


if __name__ == "__main__":
    unittest.main()
