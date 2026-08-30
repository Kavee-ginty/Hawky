import unittest
from unittest.mock import AsyncMock, patch, MagicMock
from app.undo_manager import UndoManager, MutationRecord, PendingUndoRequest
from app.classifier import FastPathClassifier, IntentType
from app.scheduler import AsyncMeetingScheduler
from app.page_manager import GroupPageManager


class TestReplyTargetedUndoManager(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.undo_manager = UndoManager()
        self.fast_classifier = FastPathClassifier()
        self.chat_id = "12036304@g.us"

    def test_fastpath_classifier_undo_intents(self):
        """Tests that fast-path regex matches undo, confirm undo, and cancel undo variations."""
        confirm_queries = ["confirm undo", "confirm rollback", "confirm", "yes confirm undo"]
        for q in confirm_queries:
            res = self.fast_classifier.classify(q)
            self.assertIsNotNone(res, f"Failed on query: {q}")
            self.assertEqual(res.intent, IntentType.CONFIRM_UNDO)

        cancel_queries = ["cancel undo", "dismiss undo", "reject undo", "cancel"]
        for q in cancel_queries:
            res = self.fast_classifier.classify(q)
            self.assertIsNotNone(res, f"Failed on query: {q}")
            self.assertEqual(res.intent, IntentType.CANCEL_UNDO)

        undo_queries = ["undo", "revert", "rollback", "@Hawky undo"]
        for q in undo_queries:
            res = self.fast_classifier.classify(q)
            self.assertIsNotNone(res, f"Failed on query: {q}")
            self.assertEqual(res.intent, IntentType.UNDO_ACTION)

    def test_undo_without_quote_prompts_instruction(self):
        """Calling undo without replying to any message returns helpful usage guide."""
        res = self.undo_manager.initiate_undo_request(
            chat_id=self.chat_id,
            quoted_id=None,
            requester_name="Thesaru",
            requester_jid="94771234567@c.us"
        )
        self.assertFalse(res["success"])
        self.assertTrue(res.get("needs_quote"))
        self.assertIn("reply (quote)", res["message"])

    @patch("app.page_manager.group_page_manager.get_project_leader")
    def test_reply_to_user_message_initiates_confirmation(self, mock_get_leader):
        """Replying to a user command message generates leader confirmation prompt."""
        mock_get_leader.return_value = ("Ginodh", "@65464819", "65464819")

        # Record a mutation under msg_101
        self.undo_manager.record_mutation(
            chat_id=self.chat_id,
            message_id="msg_101",
            action_type="CREATE_TASKS",
            description="Created task 'Hardware Prototype'",
            rollback_data={"page_ids": ["page_hardware_1"], "task_titles": ["Hardware Prototype"]},
            prompt="create task: Hardware Prototype"
        )

        # Thesaru replies to msg_101
        res = self.undo_manager.initiate_undo_request(
            chat_id=self.chat_id,
            quoted_id="msg_101",
            requester_name="Thesaru",
            requester_jid="94771234567@c.us"
        )

        self.assertTrue(res["success"])
        self.assertTrue(res["pending"])
        self.assertEqual(res["target_id"], "msg_101")
        self.assertIn("Thesaru", res["message"])
        self.assertIn("Hardware Prototype", res["message"])
        self.assertIn("@65464819 (Ginodh)", res["message"])
        self.assertIn("@Hawky confirm undo", res["message"])

    @patch("app.page_manager.group_page_manager.get_project_leader")
    def test_reply_to_bot_reply_message_resolves_trigger(self, mock_get_leader):
        """Replying to Hawky's reply message resolves back to the original trigger command."""
        mock_get_leader.return_value = ("Ginodh", "@65464819", "65464819")

        # Record mutation under user trigger msg_102
        self.undo_manager.record_mutation(
            chat_id=self.chat_id,
            message_id="msg_102",
            action_type="LOG_EXPENSE",
            description="Logged purchase of Raspberry Pi ($35.00)",
            rollback_data={"block_ids": ["block_exp_1"], "summary": "$35.00"},
            prompt="Bought Raspberry Pi for $35"
        )

        # Map bot reply ID to trigger ID
        self.undo_manager.bind_reply_id(self.chat_id, "bot_reply_999", "msg_102")

        # User replies to bot's confirmation message
        res = self.undo_manager.initiate_undo_request(
            chat_id=self.chat_id,
            quoted_id="bot_reply_999",
            requester_name="Alice",
            requester_jid="94779876543@c.us"
        )

        self.assertTrue(res["success"])
        self.assertEqual(res["target_id"], "msg_102")
        self.assertIn("Raspberry Pi", res["message"])

    @patch("app.page_manager.group_page_manager.is_leader")
    @patch("app.page_manager.group_page_manager.get_project_leader")
    async def test_non_leader_cannot_confirm_undo(self, mock_get_leader, mock_is_leader):
        """Non-leader member cannot authorize an undo request."""
        mock_get_leader.return_value = ("Ginodh", "@65464819", "65464819")
        mock_is_leader.return_value = False

        self.undo_manager.record_mutation(
            chat_id=self.chat_id,
            message_id="msg_103",
            action_type="CREATE_TASKS",
            description="Created task 'Test'",
            rollback_data={"page_ids": ["page_test"]}
        )

        self.undo_manager.initiate_undo_request(
            chat_id=self.chat_id,
            quoted_id="msg_103",
            requester_name="Thesaru",
            requester_jid="94771234567@c.us"
        )

        # Bob attempts to confirm
        confirm_res = await self.undo_manager.confirm_undo(
            chat_id=self.chat_id,
            sender_name="Bob",
            sender_jid="94770000000@c.us"
        )

        self.assertFalse(confirm_res["success"])
        self.assertTrue(confirm_res.get("unauthorized"))
        self.assertIn("Permission Denied", confirm_res["message"])

    @patch("app.notion_tool.notion_tool.rollback_created_pages")
    @patch("app.page_manager.group_page_manager.is_leader")
    @patch("app.page_manager.group_page_manager.get_project_leader")
    async def test_leader_confirms_undo_reverts_only_target_message(self, mock_get_leader, mock_is_leader, mock_rollback_pages):
        """Leader confirmation rolls back only the target message's mutations."""
        mock_get_leader.return_value = ("Ginodh", "@65464819", "65464819")
        mock_is_leader.return_value = True
        mock_rollback_pages.return_value = {"success": True, "count": 1}

        # Message 1: Tasks
        self.undo_manager.record_mutation(
            chat_id=self.chat_id,
            message_id="msg_task",
            action_type="CREATE_TASKS",
            description="Created task 'Mobile App'",
            rollback_data={"page_ids": ["page_app_1"], "task_titles": ["Mobile App"]}
        )

        # Message 2: Expense
        self.undo_manager.record_mutation(
            chat_id=self.chat_id,
            message_id="msg_expense",
            action_type="LOG_EXPENSE",
            description="Logged purchase of sensors ($50)",
            rollback_data={"block_ids": ["b_sensor"], "summary": "$50"}
        )

        # Initiate undo specifically on msg_task
        self.undo_manager.initiate_undo_request(
            chat_id=self.chat_id,
            quoted_id="msg_task",
            requester_name="Thesaru",
            requester_jid="94771234567@c.us"
        )

        # Leader Ginodh confirms
        confirm_res = await self.undo_manager.confirm_undo(
            chat_id=self.chat_id,
            sender_name="Ginodh",
            sender_jid="65464819@c.us"
        )

        self.assertTrue(confirm_res["success"])
        mock_rollback_pages.assert_called_once_with(["page_app_1"])
        self.assertIn("Mobile App", confirm_res["message"])

        # msg_expense remains untouched in mutations
        self.assertIn("msg_expense", self.undo_manager._message_mutations[self.chat_id])
        self.assertNotIn("msg_task", self.undo_manager._message_mutations[self.chat_id])

    @patch("app.notion_tool.notion_tool.rollback_meeting")
    @patch("app.page_manager.group_page_manager.is_leader")
    @patch("app.page_manager.group_page_manager.get_project_leader")
    async def test_meeting_rollback_cancels_scheduler(self, mock_get_leader, mock_is_leader, mock_rollback_meeting):
        """Rollback of meeting deletes Notion block and cancels alert timer."""
        mock_get_leader.return_value = ("Ginodh", "@65464819", "65464819")
        mock_is_leader.return_value = True
        mock_rollback_meeting.return_value = {"success": True}

        scheduler = AsyncMeetingScheduler()
        alert = scheduler.schedule_meeting_alert(
            chat_id=self.chat_id,
            meeting_title="Sprint Planning",
            datetime_str="tomorrow 9 am"
        )
        job_id = alert["job_id"]

        self.undo_manager.record_mutation(
            chat_id=self.chat_id,
            message_id="msg_meeting",
            action_type="SCHEDULE_MEETING",
            description="Scheduled meeting 'Sprint Planning'",
            rollback_data={"block_id": "block_meet_1", "job_id": job_id, "title": "Sprint Planning"}
        )

        self.undo_manager.initiate_undo_request(
            chat_id=self.chat_id,
            quoted_id="msg_meeting",
            requester_name="Ginodh",
            requester_jid="65464819@c.us"
        )

        confirm_res = await self.undo_manager.confirm_undo(
            chat_id=self.chat_id,
            sender_name="Ginodh",
            sender_jid="65464819@c.us"
        )

        self.assertTrue(confirm_res["success"])
        mock_rollback_meeting.assert_called_once_with(
            chat_id=self.chat_id,
            block_id="block_meet_1",
            job_id=job_id
        )

    def test_cancel_undo_dismisses_request(self):
        """Leader can cancel/dismiss an undo request without making changes."""
        self.undo_manager._pending_confirmations[self.chat_id] = PendingUndoRequest(
            target_message_id="msg_999",
            target_prompt="create task",
            requested_by_name="Thesaru",
            requested_by_jid="94771234567@c.us",
            mutations=[]
        )

        cancel_res = self.undo_manager.cancel_undo(self.chat_id, sender_name="Ginodh")
        self.assertTrue(cancel_res["success"])
        self.assertIn("Undo Request Cancelled", cancel_res["message"])
        self.assertNotIn(self.chat_id, self.undo_manager._pending_confirmations)


if __name__ == "__main__":
    unittest.main()
