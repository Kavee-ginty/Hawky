import unittest
import time
from unittest.mock import AsyncMock, patch, MagicMock
from app.page_manager import group_page_manager
from app.notion_tool import notion_tool
from app.scheduler import meeting_scheduler
from app.media_handler import media_handler
from app.safety import is_bot_mentioned, extract_prompt
from app.agent import agent, execute_tool
from app.classifier import intent_classifier, IntentType


class TestUseCaseSimulation(unittest.IsolatedAsyncioTestCase):
    """Simulates the entire 8-step end-to-end scenario from the user prompt."""

    def setUp(self):
        self.chat_id = "120363999999999999@g.us"
        group_page_manager._cache.clear()

    @patch("app.page_manager.settings.NOTION_API_KEY", "test-only")
    async def test_step_1_ensure_project_page(self):
        """Step 1: User says 'create a database/project called NutriLens'"""
        with patch.object(group_page_manager, "_search_group_page", new_callable=AsyncMock) as mock_search, \
             patch.object(group_page_manager, "_create_group_page", new_callable=AsyncMock) as mock_create, \
             patch.object(group_page_manager, "_fetch_roster_from_page", new_callable=AsyncMock) as mock_fetch:

            mock_search.return_value = (None, None)
            mock_create.return_value = "mock_nutrilens_page_id"
            mock_fetch.return_value = ("mock_roster_block_id", {})

            page_id, name = await group_page_manager.get_or_create_group_page(self.chat_id, "NutriLens")
            self.assertEqual(page_id, "mock_nutrilens_page_id")
            self.assertEqual(name, "NutriLens")
            self.assertIn(self.chat_id, group_page_manager._cache)

    async def test_step_2_register_roster_members(self):
        """Step 2: User provides tags and names: @421312312 Tharana, @42349832423 Thesaru, @234324446549 makila, @65464819 Ginodh"""
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "NutriLens",
            "roster_block_id": "mock_roster_block",
            "members": {},
            "last_synced": time.time()
        }

        with patch("httpx.AsyncClient.patch", new_callable=AsyncMock) as mock_patch:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_patch.return_value = mock_resp

            members_input = [
                {"tag": "@421312312", "name": "Tharana", "role": "Member"},
                {"tag": "@42349832423", "name": "Thesaru", "role": "Member"},
                {"tag": "@234324446549", "name": "Makila", "role": "Member"},
                {"tag": "@65464819", "name": "Ginodh", "role": "Member"}
            ]

            res = await notion_tool.register_roster_members(self.chat_id, members_input)
            self.assertTrue(res["success"])
            self.assertEqual(res["members_count"], 4)

            # Test author resolution for Ginodh
            name, role = group_page_manager.resolve_sender_name(self.chat_id, "65464819@c.us")
            self.assertEqual(name, "Ginodh")
            self.assertEqual(role, "Member")

    async def test_step_3_mark_as_project_leader(self):
        """Step 3: Ginodh: '@hawky mark me as the project leader'"""
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "NutriLens",
            "roster_block_id": "mock_roster_block",
            "members": {
                "65464819": {"tag": "@65464819", "name": "Ginodh", "role": "Member"}
            },
            "last_synced": time.time()
        }

        with patch("httpx.AsyncClient.patch", new_callable=AsyncMock) as mock_patch:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_patch.return_value = mock_resp

            res = await notion_tool.set_member_role(self.chat_id, "Ginodh", "Project Leader")
            self.assertTrue(res["success"])

            name, role = group_page_manager.resolve_sender_name(self.chat_id, "65464819@c.us")
            self.assertEqual(name, "Ginodh")
            self.assertEqual(role, "Project Leader")

    async def test_step_4_create_following_tasks(self):
        """Step 4: Ginodh: 'create following tasks: Components shopping, Software development, Hardware Development'"""
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "NutriLens",
            "roster_block_id": "mock_roster_block",
            "members": {},
            "last_synced": time.time()
        }

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"id": "created_task_id", "url": "https://notion.so/task"}
            mock_post.return_value = mock_resp

            tasks = [
                {"title": "Components Shopping"},
                {"title": "Software Development"},
                {"title": "Hardware Development"}
            ]
            res = await notion_tool.create_group_tasks(self.chat_id, tasks)
            self.assertTrue(res["success"])
            self.assertEqual(res["count"], 3)

    async def test_step_5_assign_tasks(self):
        """Step 5: Ginodh: 'assign thesaru for Components shopping and makila for Software Development'"""
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "NutriLens",
            "roster_block_id": "mock_roster_block",
            "members": {},
            "last_synced": time.time()
        }

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get, \
             patch("httpx.AsyncClient.patch", new_callable=AsyncMock) as mock_patch:

            mock_get.return_value = MagicMock(status_code=200, json=lambda: {
                "results": [
                    {"type": "child_page", "id": "comp_page_id", "child_page": {"title": "📌 Components Shopping"}},
                    {"type": "child_page", "id": "soft_page_id", "child_page": {"title": "💻 Software Development"}}
                ]
            })
            mock_patch.return_value = MagicMock(status_code=200)

            res1 = await notion_tool.assign_task(self.chat_id, "Components Shopping", "Thesaru")
            self.assertTrue(res1["success"])
            self.assertEqual(res1["assignee"], "Thesaru")

            res2 = await notion_tool.assign_task(self.chat_id, "Software Development", "Makila")
            self.assertTrue(res2["success"])
            self.assertEqual(res2["assignee"], "Makila")

    async def test_step_6_log_receipt_expense(self):
        """Step 6: Thesaru: 'I've bought a rasberry pi and 2 batteries, here's the reciept'"""
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "NutriLens",
            "roster_block_id": "mock_roster_block",
            "members": {},
            "last_synced": time.time()
        }

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get, \
             patch("httpx.AsyncClient.patch", new_callable=AsyncMock) as mock_patch:

            mock_get.return_value = MagicMock(status_code=200, json=lambda: {"results": []})
            mock_patch.return_value = MagicMock(status_code=200)

            items = [
                {"name": "Raspberry Pi", "quantity": 1, "price": 45.00},
                {"name": "Batteries", "quantity": 2, "price": 12.00}
            ]
            res = await notion_tool.log_receipt_expense(
                chat_id=self.chat_id,
                task_name="Components Shopping",
                items=items,
                total_amount=57.00,
                currency="USD",
                image_url="https://waha/files/receipt.jpg",
                logged_by="Thesaru"
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["items_count"], 2)
            self.assertEqual(res["total_amount"], 57.00)

    async def test_step_7_schedule_meeting(self):
        """Step 7: Tharana: '@hawky schedule a team meeting tomorrow 9 am at Sentra Court to discuss hardware implementation'"""
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "NutriLens",
            "roster_block_id": "mock_roster_block",
            "members": {},
            "last_synced": time.time()
        }

        with patch("httpx.AsyncClient.patch", new_callable=AsyncMock) as mock_patch:
            mock_patch.return_value = MagicMock(status_code=200)

            res = await notion_tool.schedule_meeting(
                chat_id=self.chat_id,
                title="Discuss hardware implementation",
                datetime_str="tomorrow 9 am",
                location="Sentra Court",
                reminder_minutes=15,
                attendees="Tharana, Team"
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["location"], "Sentra Court")

    async def test_step_8_add_subtasks_from_pdf(self):
        """Step 8: Ginodh: '@hawky add the content from this pdf as tasks for Software Development'"""
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "NutriLens",
            "roster_block_id": "mock_roster_block",
            "members": {},
            "last_synced": time.time()
        }

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get, \
             patch("httpx.AsyncClient.patch", new_callable=AsyncMock) as mock_patch:

            mock_get.return_value = MagicMock(status_code=200, json=lambda: {"results": []})
            mock_patch.return_value = MagicMock(status_code=200)

            subtasks = [
                "Implement JWT authentication middleware",
                "Set up camera stream processing pipeline",
                "Integrate nutrition facts classifier API"
            ]
            res = await notion_tool.add_subtasks_from_content(
                chat_id=self.chat_id,
                task_name="Software Development",
                subtasks=subtasks
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["subtasks_count"], 3)

    async def test_step_9_query_member_tasks(self):
        """Step 9: Makila: '@hawky what are my tasks?'"""
        group_page_manager._cache[self.chat_id] = {
            "page_id": "mock_page_id",
            "project_name": "NutriLens",
            "roster_block_id": "mock_roster_block",
            "members": {},
            "last_synced": time.time()
        }

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            def side_effect(url, **kwargs):
                resp = MagicMock(status_code=200)
                if "mock_page_id" in url:
                    # Root page children
                    resp.json.return_value = {
                        "results": [
                            {"type": "child_page", "id": "task_soft_id", "child_page": {"title": "💻 Software Development [Assignee: Makila]"}}
                        ]
                    }
                else:
                    # Task page children
                    resp.json.return_value = {
                        "results": [
                            {"type": "to_do", "to_do": {"rich_text": [{"plain_text": "Implement JWT auth"}], "checked": False}},
                            {"type": "to_do", "to_do": {"rich_text": [{"plain_text": "Camera processing pipeline"}], "checked": False}}
                        ]
                    }
                return resp

            mock_get.side_effect = side_effect

            res = await notion_tool.query_member_tasks(self.chat_id, "Makila")
            self.assertTrue(res["success"])
            self.assertEqual(res["count"], 1)
            self.assertEqual(res["tasks"][0]["title"], "💻 Software Development")
            self.assertEqual(res["tasks"][0]["full_title"], "💻 Software Development [Assignee: Makila]")
            self.assertEqual(len(res["tasks"][0]["subtasks"]), 2)


if __name__ == "__main__":
    unittest.main()
