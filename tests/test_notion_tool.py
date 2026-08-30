import unittest
import time
from unittest.mock import AsyncMock, patch, MagicMock
from app.notion_tool import NotionPMTool
from app.page_manager import group_page_manager


class TestNotionPMTool(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tool = NotionPMTool(api_key="mock_key")
        self.chat_id = "group_test_123"
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "Test Project",
            "roster_block_id": "mock_block",
            "members": {},
            "last_synced": time.time()
        }

    @patch("httpx.AsyncClient.post")
    async def test_create_group_tasks(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "id": "page_123",
            "url": "https://notion.so/page_123"
        }
        mock_post.return_value = mock_resp

        result = await self.tool.create_group_tasks(
            chat_id=self.chat_id,
            tasks=[{"title": "Design landing page", "assignee": "Alice"}]
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["tasks"][0]["title"], "Design landing page")
        self.assertEqual(result["tasks"][0]["assignee"], "Alice")

    @patch("httpx.AsyncClient.patch")
    @patch("httpx.AsyncClient.get")
    async def test_assign_task(self, mock_get, mock_patch):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: {
            "results": [
                {"type": "child_page", "id": "task_1", "child_page": {"title": "📌 Components Shopping"}}
            ]
        })
        mock_patch.return_value = MagicMock(status_code=200)

        result = await self.tool.assign_task(self.chat_id, "Components Shopping", "Thesaru")
        self.assertTrue(result["success"])
        self.assertEqual(result["assignee"], "Thesaru")

    @patch("httpx.AsyncClient.patch")
    @patch("httpx.AsyncClient.get")
    async def test_log_receipt_expense(self, mock_get, mock_patch):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: {"results": []})
        mock_patch.return_value = MagicMock(status_code=200)

        result = await self.tool.log_receipt_expense(
            chat_id=self.chat_id,
            task_name="Components Shopping",
            items=[{"name": "Raspberry Pi", "quantity": 1, "price": 40.0}],
            total_amount=40.0,
            currency="USD"
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["items_count"], 1)

    @patch("httpx.AsyncClient.patch")
    async def test_schedule_meeting(self, mock_patch):
        mock_patch.return_value = MagicMock(status_code=200)

        result = await self.tool.schedule_meeting(
            chat_id=self.chat_id,
            title="Sprint Planning",
            datetime_str="tomorrow 9 am",
            location="Room A"
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["title"], "Sprint Planning")


if __name__ == "__main__":
    unittest.main()
