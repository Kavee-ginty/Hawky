import logging
import time
from typing import Dict, List, Any, Optional, Tuple
from collections import deque
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class MutationRecord:
    action_type: str
    description: str
    rollback_data: Dict[str, Any]
    timestamp: float = field(default_factory=time.time)


@dataclass
class PendingUndoRequest:
    target_message_id: str
    target_prompt: str
    requested_by_name: str
    requested_by_jid: str
    mutations: List[MutationRecord]
    leader_name: Optional[str] = None
    leader_tag: Optional[str] = None
    timestamp: float = field(default_factory=time.time)


class UndoManager:
    """Manages message-scoped project mutations and orchestrates reply-targeted undos with leader confirmation."""

    def __init__(self, max_history: int = 50):
        self.max_history = max_history
        # chat_id -> message_id -> List[MutationRecord]
        self._message_mutations: Dict[str, Dict[str, List[MutationRecord]]] = {}
        # chat_id -> message_id -> prompt_text
        self._message_prompts: Dict[str, Dict[str, str]] = {}
        # chat_id -> bot_reply_id -> user_trigger_id
        self._bot_reply_map: Dict[str, Dict[str, str]] = {}
        # chat_id -> deque of recent message_ids
        self._recent_msg_order: Dict[str, deque] = {}
        # chat_id -> PendingUndoRequest
        self._pending_confirmations: Dict[str, PendingUndoRequest] = {}

    def _ensure_chat(self, chat_id: str):
        if chat_id not in self._message_mutations:
            self._message_mutations[chat_id] = {}
            self._message_prompts[chat_id] = {}
            self._bot_reply_map[chat_id] = {}
            self._recent_msg_order[chat_id] = deque(maxlen=self.max_history)

    def record_mutation(
        self,
        chat_id: str,
        message_id: str,
        action_type: str,
        description: str,
        rollback_data: Dict[str, Any],
        prompt: str = ""
    ) -> MutationRecord:
        """Records an executed mutation strictly under the triggering WhatsApp message_id."""
        if not chat_id:
            chat_id = "default"
        if not message_id:
            message_id = f"msg_{int(time.time() * 1000)}"

        self._ensure_chat(chat_id)
        if message_id not in self._message_mutations[chat_id]:
            self._message_mutations[chat_id][message_id] = []
            self._recent_msg_order[chat_id].append(message_id)

        mutation = MutationRecord(
            action_type=action_type,
            description=description,
            rollback_data=rollback_data
        )
        self._message_mutations[chat_id][message_id].append(mutation)
        if prompt:
            self._message_prompts[chat_id][message_id] = prompt

        logger.info(f"Recorded mutation for msg [{message_id}] in {chat_id} ({action_type}): '{description}'")
        return mutation

    def bind_reply_id(self, chat_id: str, bot_reply_id: str, trigger_message_id: str) -> None:
        """Maps a bot reply message ID back to the user's trigger message ID."""
        if not chat_id or not bot_reply_id or not trigger_message_id:
            return
        self._ensure_chat(chat_id)
        self._bot_reply_map[chat_id][bot_reply_id] = trigger_message_id
        logger.debug(f"Mapped bot reply ID {bot_reply_id} -> trigger {trigger_message_id}")

    def resolve_target_message_id(
        self,
        chat_id: str,
        quoted_id: Optional[str] = None,
        quoted_body: str = ""
    ) -> Tuple[Optional[str], Optional[str]]:
        """Resolves the user trigger message ID and prompt from a quoted message ID or text."""
        self._ensure_chat(chat_id)

        # 1. Direct match with trigger message_id
        if quoted_id and quoted_id in self._message_mutations[chat_id]:
            return quoted_id, self._message_prompts[chat_id].get(quoted_id, quoted_body)

        # 2. Match via bot reply ID
        if quoted_id and quoted_id in self._bot_reply_map[chat_id]:
            real_id = self._bot_reply_map[chat_id][quoted_id]
            if real_id in self._message_mutations[chat_id]:
                return real_id, self._message_prompts[chat_id].get(real_id, quoted_body)

        # 3. Fallback: Search recent prompts matching quoted_body text
        if quoted_body:
            clean_q = quoted_body.strip().lower()
            for msg_id, p_text in reversed(list(self._message_prompts[chat_id].items())):
                if clean_q in p_text.lower() or p_text.lower() in clean_q:
                    return msg_id, p_text

        # 4. If quoted_id is provided but not found, check partial match
        if quoted_id:
            for m_id in self._message_mutations[chat_id]:
                if quoted_id in m_id or m_id in quoted_id:
                    return m_id, self._message_prompts[chat_id].get(m_id, quoted_body)

        return None, None

    def initiate_undo_request(
        self,
        chat_id: str,
        quoted_id: Optional[str],
        requester_name: str,
        requester_jid: str,
        quoted_body: str = ""
    ) -> Dict[str, Any]:
        """Initiates a confirmation-gated undo for the replied-to message."""
        from app.page_manager import group_page_manager

        if not quoted_id and not quoted_body:
            return {
                "success": False,
                "needs_quote": True,
                "message": (
                    "💡 *How to Undo a Change:*\n\n"
                    "Please *reply (quote)* directly to the specific message that you want to revert with:\n"
                    "👉 `@Hawky undo`\n\n"
                    "_Hawky will identify the exact changes made by that message and request Project Leader confirmation._"
                )
            }

        target_id, target_prompt = self.resolve_target_message_id(chat_id, quoted_id, quoted_body)
        if not target_id or target_id not in self._message_mutations.get(chat_id, {}):
            return {
                "success": False,
                "message": (
                    "⚠️ *No Reversible Changes Found*\n\n"
                    "I could not find any recorded project changes tied to that specific message. "
                    "Make sure you are replying directly to the task, expense, or meeting command message."
                )
            }

        mutations = self._message_mutations[chat_id][target_id]
        if not mutations:
            return {
                "success": False,
                "message": "⚠️ The changes for this message have already been undone."
            }

        # Resolve Project Leader
        leader_name, leader_tag, leader_key = group_page_manager.get_project_leader(chat_id)
        display_prompt = target_prompt or quoted_body or "Target Command"
        if len(display_prompt) > 80:
            display_prompt = display_prompt[:77] + "..."

        # Save pending confirmation request
        self._pending_confirmations[chat_id] = PendingUndoRequest(
            target_message_id=target_id,
            target_prompt=display_prompt,
            requested_by_name=requester_name,
            requested_by_jid=requester_jid,
            mutations=list(mutations),
            leader_name=leader_name,
            leader_tag=leader_tag
        )

        # Build prompt message
        lines = [
            "⚠️ *Undo Confirmation Required*",
            f"👤 *Requested by*: {requester_name}",
            f"🎯 *Target Message*: _{display_prompt}_",
            "\n📋 *Changes to revert:*",
        ]
        for m in mutations:
            lines.append(f"• {m.description}")

        leader_mention = f"{leader_tag} ({leader_name})" if leader_tag else (leader_name or "Project Leader")
        lines.append(f"\n👉 *{leader_mention}*, please reply with:")
        lines.append("• `@Hawky confirm undo` to proceed with rollback")
        lines.append("• `@Hawky cancel undo` to dismiss")

        return {
            "success": True,
            "pending": True,
            "target_id": target_id,
            "leader_name": leader_name,
            "mutations_count": len(mutations),
            "message": "\n".join(lines)
        }

    async def confirm_undo(
        self,
        chat_id: str,
        sender_name: str,
        sender_jid: str
    ) -> Dict[str, Any]:
        """Executes rollback if the sender is authorized as the Project Leader."""
        from app.page_manager import group_page_manager
        from app.notion_tool import notion_tool

        pending = self._pending_confirmations.get(chat_id)
        if not pending:
            return {
                "success": False,
                "message": "ℹ️ There is no pending undo request in this group chat. Reply to a message with `@Hawky undo` to start one."
            }

        # Check authorization
        is_authorized = group_page_manager.is_leader(chat_id, sender_jid, sender_name)
        if not is_authorized:
            leader_str = f"@{pending.leader_tag}" if pending.leader_tag else (pending.leader_name or "the Project Leader")
            return {
                "success": False,
                "unauthorized": True,
                "message": f"⛔ *Permission Denied*: Only {leader_str} can confirm this undo request."
            }

        # Execute rollback strictly for the target mutations
        target_id = pending.target_message_id
        mutations = pending.mutations
        undone_actions: List[str] = []
        errors: List[str] = []

        for m in reversed(mutations):
            action_type = m.action_type
            data = m.rollback_data
            logger.info(f"Rolling back mutation [{action_type}] for msg [{target_id}]: {m.description}")

            try:
                if action_type in ("CREATE_TASKS", "CREATE_TASK"):
                    page_ids = data.get("page_ids", [])
                    res = await notion_tool.rollback_created_pages(page_ids)
                    if res.get("success"):
                        undone_actions.append(f"Archived task page(s): {', '.join(data.get('task_titles', ['Tasks']))}")
                    else:
                        errors.append(f"Could not archive task pages: {res.get('error')}")

                elif action_type == "ASSIGN_TASK":
                    res = await notion_tool.rollback_task_assignment(
                        chat_id=chat_id,
                        task_name=data.get("task_name", ""),
                        previous_title=data.get("previous_title", ""),
                        callout_block_id=data.get("callout_block_id"),
                        bullet_block_id=data.get("bullet_block_id")
                    )
                    if res.get("success"):
                        undone_actions.append(f"Reverted assignment for '*{data.get('task_name')}*'")
                    else:
                        errors.append(f"Could not revert assignment: {res.get('error')}")

                elif action_type == "LOG_EXPENSE":
                    block_ids = data.get("block_ids", [])
                    res = await notion_tool.rollback_created_blocks(block_ids)
                    if res.get("success"):
                        undone_actions.append(f"Removed purchase log ({data.get('summary', 'Expense')})")
                    else:
                        errors.append(f"Could not remove expense blocks: {res.get('error')}")

                elif action_type == "SCHEDULE_MEETING":
                    block_id = data.get("block_id")
                    job_id = data.get("job_id")
                    title = data.get("title", "")
                    res = await notion_tool.rollback_meeting(
                        chat_id=chat_id,
                        block_id=block_id,
                        job_id=job_id
                    )
                    if res.get("success"):
                        undone_actions.append(f"Cancelled meeting & reminder timer: '*{title}*'")
                    else:
                        errors.append(f"Could not cancel meeting: {res.get('error')}")

                elif action_type == "ADD_SUBTASKS":
                    block_ids = data.get("block_ids", [])
                    res = await notion_tool.rollback_created_blocks(block_ids)
                    if res.get("success"):
                        undone_actions.append(f"Deleted subtask checklist items from '*{data.get('task_name')}*'")
                    else:
                        errors.append(f"Could not delete subtask blocks: {res.get('error')}")

                elif action_type in ("UPDATE_ROSTER", "SET_ROLE"):
                    previous_members = data.get("previous_members", {})
                    res = await notion_tool.rollback_roster(
                        chat_id=chat_id,
                        previous_members=previous_members
                    )
                    if res.get("success"):
                        undone_actions.append(f"Restored team roster to prior state ({len(previous_members)} members)")
                    else:
                        errors.append(f"Could not restore roster: {res.get('error')}")

                elif action_type == "DELETE_TASK":
                    res = await notion_tool.rollback_deleted_task(
                        page_id=data.get("page_id"),
                        block_id=data.get("block_id"),
                        title=data.get("title", ""),
                        chat_id=chat_id
                    )
                    if res.get("success"):
                        undone_actions.append(f"Restored deleted task: '*{data.get('title', 'Task')}*'")
                    else:
                        errors.append(f"Could not restore deleted task: {res.get('error')}")

                elif action_type == "UPDATE_TASK":
                    res = await notion_tool.rollback_task_update(
                        chat_id=chat_id,
                        target_type=data.get("target_type", "page"),
                        previous_title=data.get("previous_title", ""),
                        page_id=data.get("page_id"),
                        block_id=data.get("block_id"),
                        previous_checked=data.get("previous_checked", False),
                        status_block_id=data.get("status_block_id"),
                        previous_status=data.get("previous_status")
                    )
                    if res.get("success"):
                        undone_actions.append(f"Reverted task title/status back to '*{data.get('previous_title')}*'")
                    else:
                        errors.append(f"Could not revert task update: {res.get('error')}")

            except Exception as e:
                logger.exception(f"Error during rollback: {e}")
                errors.append(f"Error undoing '{m.description}': {str(e)}")

        # Clear mutations for this message and clear pending state
        self._message_mutations.get(chat_id, {}).pop(target_id, None)
        self._pending_confirmations.pop(chat_id, None)

        msg_lines = [
            f"✅ *Undo Confirmed & Executed by {sender_name}*",
            f"🎯 *Reverted Message*: _{pending.target_prompt}_",
            "\n📋 *Rollback Summary:*"
        ]
        for act in undone_actions:
            msg_lines.append(f"• {act}")
        if errors:
            msg_lines.append("\n⚠️ *Warnings:*")
            for err in errors:
                msg_lines.append(f"• {err}")

        return {
            "success": True,
            "undone_count": len(undone_actions),
            "undone_actions": undone_actions,
            "errors": errors,
            "message": "\n".join(msg_lines)
        }

    def cancel_undo(self, chat_id: str, sender_name: str) -> Dict[str, Any]:
        """Dismisses the active pending undo request."""
        pending = self._pending_confirmations.pop(chat_id, None)
        if not pending:
            return {
                "success": True,
                "message": "ℹ️ No pending undo request to cancel."
            }

        return {
            "success": True,
            "message": f"❌ *Undo Request Cancelled* by {sender_name}. No changes were made."
        }


undo_manager = UndoManager()
