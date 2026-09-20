import unittest
from app.safety import is_bot_mentioned, extract_prompt, MessageDeduplicator, RateLimiter
from app.memory import GroupMemory
from app.agent import TOOLS_DEFINITIONS


class TestAgentAndSafety(unittest.TestCase):

    def test_mention_detection_in_group(self):
        bot_number = "1234567890"

        # 1. Direct group mention via mentionedJidList
        payload_mentioned = {
            "event": "message",
            "data": {
                "from": "120363040000000000@g.us",
                "fromMe": False,
                "body": "@1234567890 create task: Fix navigation bug",
                "mentionedJidList": ["1234567890@c.us"]
            }
        }
        self.assertTrue(is_bot_mentioned(payload_mentioned, bot_number))

        # 2. Plain group chat without mention
        payload_ignored = {
            "event": "message",
            "data": {
                "from": "120363040000000000@g.us",
                "fromMe": False,
                "body": "Hey team, what time is the meeting?",
                "mentionedJidList": ["9876543210@c.us"]
            }
        }
        self.assertFalse(is_bot_mentioned(payload_ignored, bot_number))

        # 3. Direct Message (1-on-1 DM)
        payload_dm = {
            "event": "message",
            "data": {
                "from": "9876543210@c.us",
                "fromMe": False,
                "body": "Hello bot!"
            }
        }
        self.assertTrue(is_bot_mentioned(payload_dm, bot_number))

        # 4. WhatsApp Status / Story (status@broadcast) - must be IGNORED
        payload_status = {
            "event": "message",
            "data": {
                "from": "status@broadcast",
                "fromMe": False,
                "body": "Check out my new status!"
            }
        }
        self.assertFalse(is_bot_mentioned(payload_status, bot_number))

    def test_extract_prompt(self):
        bot_number = "1234567890"
        raw_text = "@1234567890 create task: Fix header padding"
        clean = extract_prompt(raw_text, bot_number)
        self.assertEqual(clean, "create task: Fix header padding")

    def test_deduplicator(self):
        import tempfile
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            temp_cache = tf.name
        try:
            dedup = MessageDeduplicator(max_size=10, ttl_seconds=60, cache_file=temp_cache)
            self.assertFalse(dedup.is_duplicate("test_msg_001"))
            self.assertTrue(dedup.is_duplicate("test_msg_001"))
            self.assertFalse(dedup.is_duplicate("test_msg_002"))
        finally:
            import os
            if os.path.exists(temp_cache):
                os.remove(temp_cache)

    def test_rate_limiter(self):
        limiter = RateLimiter(max_calls=3, period_seconds=60)
        chat_id = "group_123@g.us"
        self.assertFalse(limiter.is_rate_limited(chat_id))
        self.assertFalse(limiter.is_rate_limited(chat_id))
        self.assertFalse(limiter.is_rate_limited(chat_id))
        self.assertTrue(limiter.is_rate_limited(chat_id))

    def test_group_memory(self):
        mem = GroupMemory(max_messages=3)
        chat_id = "chat_abc"
        mem.append(chat_id, "Alice", "First message")
        mem.append(chat_id, "Bob", "Second message")
        mem.append(chat_id, "Charlie", "Third message")
        mem.append(chat_id, "David", "Fourth message")

        history = mem.get_recent_context(chat_id)
        self.assertEqual(len(history), 3)
        self.assertEqual(history[0]["sender"], "Bob")
        self.assertEqual(history[-1]["sender"], "David")

    def test_tools_schema(self):
        self.assertGreaterEqual(len(TOOLS_DEFINITIONS), 5)
        tool_names = [t["function"]["name"] for t in TOOLS_DEFINITIONS]
        self.assertIn("create_task", tool_names)
        self.assertIn("query_tasks", tool_names)
        self.assertIn("update_task_status", tool_names)
        self.assertIn("log_progress", tool_names)
        self.assertIn("get_project_summary", tool_names)


    def test_sticker_and_non_actionable_detection(self):
        from app.safety import is_sticker_message, is_ignored_message_type
        bot_number = "1234567890"

        # 1. Sticker message with isSticker flag
        payload_sticker1 = {
            "event": "message",
            "data": {
                "from": "9876543210@c.us",
                "isSticker": True,
                "body": ""
            }
        }
        self.assertTrue(is_sticker_message(payload_sticker1))
        self.assertTrue(is_ignored_message_type(payload_sticker1))
        self.assertFalse(is_bot_mentioned(payload_sticker1, bot_number))

        # 2. Sticker message with webp mimetype
        payload_sticker2 = {
            "event": "message",
            "data": {
                "from": "9876543210@c.us",
                "mimetype": "image/webp",
                "body": ""
            }
        }
        self.assertTrue(is_sticker_message(payload_sticker2))
        self.assertTrue(is_ignored_message_type(payload_sticker2))
        self.assertFalse(is_bot_mentioned(payload_sticker2, bot_number))

        # 3. Sticker message with type=sticker
        payload_sticker3 = {
            "event": "message",
            "data": {
                "from": "9876543210@c.us",
                "type": "sticker",
                "body": ""
            }
        }
        self.assertTrue(is_sticker_message(payload_sticker3))
        self.assertTrue(is_ignored_message_type(payload_sticker3))
        self.assertFalse(is_bot_mentioned(payload_sticker3, bot_number))

        # 4. Reaction message
        payload_reaction = {
            "event": "message",
            "data": {
                "from": "9876543210@c.us",
                "type": "reaction",
                "body": ""
            }
        }
        self.assertFalse(is_sticker_message(payload_reaction))
        self.assertTrue(is_ignored_message_type(payload_reaction))
        self.assertFalse(is_bot_mentioned(payload_reaction, bot_number))


if __name__ == "__main__":
    unittest.main()
