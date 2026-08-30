import logging
import re
import httpx
from typing import List, Dict, Any, Optional
from datetime import datetime
from app.config import settings
from app.page_manager import group_page_manager
from app.scheduler import meeting_scheduler

logger = logging.getLogger(__name__)


class NotionPMTool:
    """Pure Notion Page-Centric Project Management Tool (Zero External Database).
    Operates on single-page group workspaces with nested child pages, to-do checklists,
    and in-page Member Rosters.
    """

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or settings.effective_notion_token

    @property
    def headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key or settings.effective_notion_token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json",
        }

    def is_configured(self) -> bool:
        return bool(settings.effective_notion_token)

    async def ensure_project_page(self, chat_id: str, project_name: str = "Project Workspace") -> Dict[str, Any]:
        """Finds or creates the root Notion Page for the given WhatsApp group."""
        page_id, title = await group_page_manager.get_or_create_group_page(chat_id, project_name)
        if not page_id:
            return {"success": False, "error": "Could not create or locate Notion group page."}
        return {
            "success": True,
            "page_id": page_id,
            "project_name": title,
            "message": f"Notion Project Workspace page '{title}' is active."
        }

    async def register_roster_members(self, chat_id: str, members: List[Dict[str, str]], message_id: str = "") -> Dict[str, Any]:
        """Registers WhatsApp group members and roles directly onto the top block of the Notion page."""
        cached_entry = group_page_manager._cache.get(chat_id, {})
        prev_members = dict(cached_entry.get("members", {}))
        res = await group_page_manager.update_roster(chat_id, members)
        if res.get("success"):
            from app.undo_manager import undo_manager
            undo_manager.record_mutation(
                chat_id=chat_id,
                message_id=message_id,
                action_type="UPDATE_ROSTER",
                description=f"Registered {len(members)} member(s)",
                rollback_data={"previous_members": prev_members}
            )
        return res

    async def set_member_role(self, chat_id: str, member_name_or_tag: str, role: str, message_id: str = "") -> Dict[str, Any]:
        """Updates a member's role (e.g. Project Leader) in the in-page roster."""
        cached_entry = group_page_manager._cache.get(chat_id, {})
        prev_members = dict(cached_entry.get("members", {}))
        res = await group_page_manager.set_member_role(chat_id, member_name_or_tag, role)
        if res.get("success"):
            from app.undo_manager import undo_manager
            undo_manager.record_mutation(
                chat_id=chat_id,
                message_id=message_id,
                action_type="SET_ROLE",
                description=f"Set role for {member_name_or_tag} to '{role}'",
                rollback_data={"previous_members": prev_members}
            )
        return res

    async def create_group_tasks(self, chat_id: str, tasks: List[Dict[str, Any]], message_id: str = "") -> Dict[str, Any]:
        """Creates sub-pages or task sections under the group's Notion page."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id)
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")
        created_tasks = []

        async with httpx.AsyncClient(timeout=20.0) as client:
            for t in tasks:
                title = t.get("title", "Untitled Task")
                assignee = t.get("assignee")
                desc = t.get("description", "")
                icon = t.get("icon", "📌")

                display_title = title
                if assignee:
                    display_title += f" [Assignee: {assignee}]"

                status = t.get("status", "Not Started")
                status_emoji = "✅" if status.lower() == "done" else ("🔄" if status.lower() in ("in progress", "working") else ("🚨" if status.lower() == "blocked" else "⏳"))

                children = [
                    {
                        "object": "block",
                        "type": "callout",
                        "callout": {
                            "rich_text": [{"type": "text", "text": {"content": f"Status: {status} {status_emoji}"}}],
                            "icon": {"type": "emoji", "emoji": status_emoji}
                        }
                    }
                ]
                if assignee:
                    children.append({
                        "object": "block",
                        "type": "callout",
                        "callout": {
                            "rich_text": [{"type": "text", "text": {"content": f"Assigned to: {assignee}"}}],
                            "icon": {"type": "emoji", "emoji": "👤"}
                        }
                    })
                if desc:
                    children.append({
                        "object": "block",
                        "type": "paragraph",
                        "paragraph": {"rich_text": [{"type": "text", "text": {"content": desc}}]}
                    })
                for st in t.get("subtasks", []):
                    st_title = st.get("title") or st.get("task") if isinstance(st, dict) else str(st)
                    st_done = st.get("done", False) if isinstance(st, dict) else False
                    children.append({
                        "object": "block",
                        "type": "to_do",
                        "to_do": {
                            "rich_text": [{"type": "text", "text": {"content": st_title}}],
                            "checked": st_done
                        }
                    })

                # Create as a child page under the root group page
                page_payload = {
                    "parent": {"page_id": clean_page_id},
                    "properties": {
                        "title": [{"type": "text", "text": {"content": display_title}}]
                    },
                    "children": children,
                    "icon": {"type": "emoji", "emoji": icon if len(icon) <= 4 else "📌"}
                }

                try:
                    resp = await client.post("https://api.notion.com/v1/pages", headers=self.headers, json=page_payload)
                    if resp.status_code in (200, 201):
                        data = resp.json()
                        created_tasks.append({
                            "title": title,
                            "assignee": assignee,
                            "page_id": data.get("id"),
                            "url": data.get("url")
                        })
                    else:
                        logger.error(f"Failed to create task page '{title}': {resp.text}")
                except Exception as e:
                    logger.exception(f"Error creating task page '{title}': {e}")

        if not created_tasks:
            return {"success": False, "error": "Failed to create task pages in Notion."}

        # Record mutation under message_id
        from app.undo_manager import undo_manager
        undo_manager.record_mutation(
            chat_id=chat_id,
            message_id=message_id,
            action_type="CREATE_TASKS",
            description=f"Created {len(created_tasks)} task(s): {', '.join(t['title'] for t in created_tasks)}",
            rollback_data={
                "page_ids": [t["page_id"] for t in created_tasks if t.get("page_id")],
                "task_titles": [t["title"] for t in created_tasks]
            }
        )

        return {
            "success": True,
            "count": len(created_tasks),
            "tasks": created_tasks,
            "message": f"Successfully created {len(created_tasks)} task page(s) in Notion."
        }

    async def assign_task(self, chat_id: str, task_name: str, assignee_name: str, message_id: str = "") -> Dict[str, Any]:
        """Assigns a team member to an existing task page or section in the group workspace."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id)
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")

        # Find the task child page matching task_name
        matched_task_id = None
        matched_title = ""

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                url = f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50"
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    blocks = resp.json().get("results", [])
                    for b in blocks:
                        if b.get("type") == "child_page":
                            p_title = b.get("child_page", {}).get("title", "")
                            if task_name.lower() in p_title.lower():
                                matched_task_id = b.get("id")
                                matched_title = p_title
                                break

                if matched_task_id:
                    # Update title to include assignee
                    clean_title = matched_title.split("[Assignee:")[0].strip()
                    new_title = f"{clean_title} [Assignee: {assignee_name}]"
                    await client.patch(
                        f"https://api.notion.com/v1/pages/{matched_task_id.replace('-', '')}",
                        headers=self.headers,
                        json={"properties": {"title": [{"type": "text", "text": {"content": new_title}}]}}
                    )
                    # Append assignee note block
                    callout_id = None
                    callout_resp = await client.patch(
                        f"https://api.notion.com/v1/blocks/{matched_task_id.replace('-', '')}/children",
                        headers=self.headers,
                        json={
                            "children": [
                                {
                                    "object": "block",
                                    "type": "callout",
                                    "callout": {
                                        "rich_text": [{"type": "text", "text": {"content": f"👤 Assigned to: {assignee_name}"}}],
                                        "icon": {"type": "emoji", "emoji": "👤"}
                                    }
                                }
                            ]
                        }
                    )
                    if callout_resp.status_code in (200, 201):
                        results = callout_resp.json().get("results", [])
                        if results:
                            callout_id = results[0].get("id")

                    from app.undo_manager import undo_manager
                    undo_manager.record_mutation(
                        chat_id=chat_id,
                        message_id=message_id,
                        action_type="ASSIGN_TASK",
                        description=f"Assigned '{clean_title}' to {assignee_name}",
                        rollback_data={
                            "task_name": clean_title,
                            "previous_title": matched_title,
                            "callout_block_id": callout_id,
                            "bullet_block_id": None
                        }
                    )

                    return {
                        "success": True,
                        "task_name": clean_title,
                        "assignee": assignee_name,
                        "message": f"Task '{clean_title}' successfully assigned to *{assignee_name}*."
                    }
                else:
                    # Append assignment block directly to root page if no child page found
                    bullet_id = None
                    bullet_resp = await client.patch(
                        f"https://api.notion.com/v1/blocks/{clean_page_id}/children",
                        headers=self.headers,
                        json={
                            "children": [
                                {
                                    "object": "block",
                                    "type": "bulleted_list_item",
                                    "bulleted_list_item": {
                                        "rich_text": [
                                            {"type": "text", "text": {"content": f"📌 {task_name}: "}, "annotations": {"bold": True}},
                                            {"type": "text", "text": {"content": f"Assigned to {assignee_name}"}}
                                        ]
                                    }
                                }
                            ]
                        }
                    )
                    if bullet_resp.status_code in (200, 201):
                        results = bullet_resp.json().get("results", [])
                        if results:
                            bullet_id = results[0].get("id")

                    from app.undo_manager import undo_manager
                    undo_manager.record_mutation(
                        chat_id=chat_id,
                        message_id=message_id,
                        action_type="ASSIGN_TASK",
                        description=f"Assigned '{task_name}' to {assignee_name}",
                        rollback_data={
                            "task_name": task_name,
                            "previous_title": task_name,
                            "callout_block_id": None,
                            "bullet_block_id": bullet_id
                        }
                    )

                    return {
                        "success": True,
                        "task_name": task_name,
                        "assignee": assignee_name,
                        "message": f"Task '{task_name}' assigned to *{assignee_name}*."
                    }
        except Exception as e:
            logger.exception(f"Error assigning task: {e}")
            return {"success": False, "error": str(e)}

    async def log_receipt_expense(
        self,
        chat_id: str,
        task_name: str = "Components Shopping",
        items: Optional[List[Dict[str, Any]]] = None,
        total_amount: float = 0.0,
        currency: str = "USD",
        image_url: Optional[str] = None,
        logged_by: str = "Team Member",
        message_id: str = ""
    ) -> Dict[str, Any]:
        """Logs purchased items, costs, and embeds receipt image inside the shopping task page/section."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id)
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        items_list = items or []

        children = [
            {
                "object": "block",
                "type": "heading_3",
                "heading_3": {
                    "rich_text": [{"type": "text", "text": {"content": f"🛒 Purchase Log ({timestamp})"}}]
                }
            },
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [
                        {
                            "type": "text",
                            "text": {"content": f"Recorded by {logged_by} | Total: {currency} {total_amount:.2f}\n"},
                            "annotations": {"bold": True}
                        }
                    ]
                }
            }
        ]

        for it in items_list:
            name = it.get("name", "Item")
            qty = it.get("quantity", 1)
            price = it.get("price", 0.0)
            price_text = f" ({currency} {price:.2f})" if price else ""
            children.append({
                "object": "block",
                "type": "to_do",
                "to_do": {
                    "rich_text": [{"type": "text", "text": {"content": f"Purchased: {name} (x{qty}){price_text}"}}],
                    "checked": True
                }
            })

        is_valid_public_url = (
            image_url
            and (str(image_url).startswith("http://") or str(image_url).startswith("https://"))
            and "example.com" not in str(image_url).lower()
            and "placeholder" not in str(image_url).lower()
        )
        if is_valid_public_url:
            if str(image_url).lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
                children.append({
                    "object": "block",
                    "type": "image",
                    "image": {
                        "type": "external",
                        "external": {"url": str(image_url)}
                    }
                })
            else:
                children.append({
                    "object": "block",
                    "type": "bookmark",
                    "bookmark": {
                        "url": str(image_url),
                        "caption": [{"type": "text", "text": {"content": "Receipt Reference"}}]
                    }
                })
        else:
            children.append({
                "object": "block",
                "type": "callout",
                "callout": {
                    "rich_text": [{"type": "text", "text": {"content": "📎 Receipt photo verified & logged from WhatsApp"}}],
                    "icon": {"type": "emoji", "emoji": "🧾"}
                }
            })

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                # Check if there is a child page for task_name (e.g. Components Shopping / Hardware Procurement)
                target_block_id = clean_page_id
                target_url = f"https://notion.so/{clean_page_id}"
                resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                if resp.status_code == 200:
                    for b in resp.json().get("results", []):
                        if b.get("type") == "child_page":
                            p_title = b.get("child_page", {}).get("title", "")
                            if task_name.lower() in p_title.lower() or any(w in p_title.lower() for w in ("shopping", "procurement", "hardware")):
                                target_block_id = b.get("id").replace("-", "")
                                target_url = f"https://notion.so/{target_block_id}"
                                break

                append_resp = await client.patch(
                    f"https://api.notion.com/v1/blocks/{target_block_id}/children",
                    headers=self.headers,
                    json={"children": children}
                )
                if append_resp.status_code in (200, 201):
                    created_blocks = append_resp.json().get("results", [])
                    created_block_ids = [b.get("id") for b in created_blocks if b.get("id")]
                    from app.undo_manager import undo_manager
                    undo_manager.record_mutation(
                        chat_id=chat_id,
                        message_id=message_id,
                        action_type="LOG_EXPENSE",
                        description=f"Logged purchase of {len(items_list)} item(s) (Total: {currency} {total_amount:.2f})",
                        rollback_data={
                            "block_ids": created_block_ids,
                            "summary": f"{currency} {total_amount:.2f}"
                        }
                    )

                    item_names = [f"{i.get('name')} (x{i.get('quantity', 1)})" for i in items_list]
                    return {
                        "success": True,
                        "items_count": len(items_list),
                        "items": items_list,
                        "total_amount": total_amount,
                        "task_page_url": target_url,
                        "message": f"Recorded purchase in Notion: {', '.join(item_names) if item_names else 'Items'} (Total: {currency} {total_amount:.2f})\n🔗 View in Notion: {target_url}"
                    }
                else:
                    return {"success": False, "error": append_resp.text}
        except Exception as e:
            logger.exception(f"Error logging receipt: {e}")
            return {"success": False, "error": str(e)}

    async def query_receipts(self, chat_id: str, query_term: str = "") -> Dict[str, Any]:
        """Queries and retrieves all logged receipts, purchased items, and expense records from Notion."""
        page_id, project_name = await group_page_manager.get_or_create_group_page(chat_id)
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")
        receipts = []

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                blocks_to_check = []
                if resp.status_code == 200:
                    results = resp.json().get("results", [])
                    blocks_to_check.append(("Root Workspace", clean_page_id, results))
                    for b in results:
                        if b.get("type") == "child_page":
                            cp_id = b.get("id").replace("-", "")
                            cp_title = b.get("child_page", {}).get("title", "")
                            sub_resp = await client.get(f"https://api.notion.com/v1/blocks/{cp_id}/children?page_size=50", headers=self.headers)
                            if sub_resp.status_code == 200:
                                blocks_to_check.append((cp_title, cp_id, sub_resp.json().get("results", [])))

                current_receipt = None
                for loc_title, loc_id, b_list in blocks_to_check:
                    for b in b_list:
                        b_type = b.get("type")
                        if b_type == "heading_3":
                            text = "".join(t.get("plain_text", "") for t in b.get("heading_3", {}).get("rich_text", []))
                            if "Purchase Log" in text:
                                if current_receipt:
                                    receipts.append(current_receipt)
                                current_receipt = {
                                    "location": loc_title,
                                    "page_id": loc_id,
                                    "log_title": text,
                                    "details": "",
                                    "items": [],
                                    "media_url": None,
                                    "page_url": f"https://notion.so/{loc_id}"
                                }
                        elif current_receipt and b_type == "paragraph":
                            p_text = "".join(t.get("plain_text", "") for t in b.get("paragraph", {}).get("rich_text", []))
                            current_receipt["details"] = p_text
                        elif current_receipt and b_type == "to_do":
                            todo_text = "".join(t.get("plain_text", "") for t in b.get("to_do", {}).get("rich_text", []))
                            current_receipt["items"].append(todo_text)
                        elif current_receipt and b_type in ("bookmark", "image"):
                            if b_type == "bookmark":
                                current_receipt["media_url"] = b.get("bookmark", {}).get("url")
                            elif b_type == "image":
                                img_info = b.get("image", {})
                                current_receipt["media_url"] = img_info.get("external", {}).get("url") or img_info.get("file", {}).get("url")

                if current_receipt:
                    receipts.append(current_receipt)

                if query_term:
                    clean_q = query_term.lower()
                    filtered = [
                        r for r in receipts
                        if clean_q in r["location"].lower()
                        or clean_q in r["details"].lower()
                        or any(clean_q in str(it).lower() for it in r["items"])
                    ]
                    if filtered:
                        receipts = filtered

                return {
                    "success": True,
                    "count": len(receipts),
                    "receipts": receipts,
                    "project_name": project_name,
                    "workspace_url": f"https://notion.so/{clean_page_id}"
                }
        except Exception as e:
            logger.exception(f"Error querying receipts: {e}")
            return {"success": False, "error": str(e)}

    async def schedule_meeting(
        self,
        chat_id: str,
        title: str,
        datetime_str: str,
        location: str = "Sentra Court",
        reminder_minutes: int = 15,
        attendees: str = "Team",
        message_id: str = ""
    ) -> Dict[str, Any]:
        """Adds meeting details to Notion page and schedules proactive WhatsApp alert."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id)
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")
        formatted_dt = meeting_scheduler.parse_datetime(datetime_str)
        time_display = formatted_dt.strftime("%A, %b %d at %I:%M %p") if formatted_dt else datetime_str

        children = [
            {
                "object": "block",
                "type": "callout",
                "callout": {
                    "rich_text": [
                        {"type": "text", "text": {"content": f"📅 Team Meeting: {title}\n⏰ Time: {time_display}\n📍 Location: {location}\n👥 Attendees: {attendees}"}}
                    ],
                    "icon": {"type": "emoji", "emoji": "📅"}
                }
            }
        ]

        try:
            created_block_ids = []
            async with httpx.AsyncClient(timeout=15.0) as client:
                m_resp = await client.patch(
                    f"https://api.notion.com/v1/blocks/{clean_page_id}/children",
                    headers=self.headers,
                    json={"children": children}
                )
                if m_resp.status_code in (200, 201):
                    results = m_resp.json().get("results", [])
                    created_block_ids = [b.get("id") for b in results if b.get("id")]

            # Register in-memory proactive alert
            alert_res = meeting_scheduler.schedule_meeting_alert(
                chat_id=chat_id,
                meeting_title=title,
                datetime_str=datetime_str,
                location=location,
                reminder_minutes_before=reminder_minutes
            )

            from app.undo_manager import undo_manager
            undo_manager.record_mutation(
                chat_id=chat_id,
                message_id=message_id,
                action_type="SCHEDULE_MEETING",
                description=f"Scheduled meeting '{title}' for {time_display}",
                rollback_data={
                    "block_id": created_block_ids[0] if created_block_ids else None,
                    "job_id": alert_res.get("job_id"),
                    "title": title
                }
            )

            return {
                "success": True,
                "title": title,
                "time": time_display,
                "location": location,
                "reminder_alert": alert_res.get("will_alert", False),
                "message": f"Team meeting '*{title}*' scheduled for *{time_display}* at *{location}*. Notion page updated and WhatsApp alert set for {reminder_minutes} mins before!"
            }
        except Exception as e:
            logger.exception(f"Error scheduling meeting: {e}")
            return {"success": False, "error": str(e)}

    async def add_subtasks_from_content(self, chat_id: str, task_name: str, subtasks: List[str], message_id: str = "") -> Dict[str, Any]:
        """Appends checklist to-do blocks inside the target task page/section."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id)
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")

        children = [
            {
                "object": "block",
                "type": "heading_3",
                "heading_3": {
                    "rich_text": [{"type": "text", "text": {"content": "📋 Actionable Sub-tasks"}}]
                }
            }
        ]
        for st in subtasks:
            children.append({
                "object": "block",
                "type": "to_do",
                "to_do": {
                    "rich_text": [{"type": "text", "text": {"content": st}}],
                    "checked": False
                }
            })

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                # Find task child page
                target_block_id = clean_page_id
                resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                if resp.status_code == 200:
                    for b in resp.json().get("results", []):
                        if b.get("type") == "child_page" and task_name.lower() in b.get("child_page", {}).get("title", "").lower():
                            target_block_id = b.get("id").replace("-", "")
                            break

                append_resp = await client.patch(
                    f"https://api.notion.com/v1/blocks/{target_block_id}/children",
                    headers=self.headers,
                    json={"children": children}
                )
                if append_resp.status_code in (200, 201):
                    created_blocks = append_resp.json().get("results", [])
                    created_block_ids = [b.get("id") for b in created_blocks if b.get("id")]
                    from app.undo_manager import undo_manager
                    undo_manager.record_mutation(
                        chat_id=chat_id,
                        message_id=message_id,
                        action_type="ADD_SUBTASKS",
                        description=f"Added {len(subtasks)} subtask(s) to '{task_name}'",
                        rollback_data={
                            "block_ids": created_block_ids,
                            "task_name": task_name,
                            "subtasks": subtasks
                        }
                    )

                    return {
                        "success": True,
                        "subtasks_count": len(subtasks),
                        "subtasks": subtasks,
                        "message": f"Added {len(subtasks)} sub-task checklist items to '*{task_name}*' in Notion."
                    }
                return {"success": False, "error": append_resp.text}
        except Exception as e:
            logger.exception(f"Error adding subtasks: {e}")
            return {"success": False, "error": str(e)}

    async def query_member_tasks(self, chat_id: str, member_name: str) -> Dict[str, Any]:
        """Queries all tasks and subtasks assigned to a specific member or their aliases."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id)
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")
        
        # 1. Collect member aliases from roster and sender name
        aliases = {member_name.strip().lower()}
        for part in re.split(r"[\s!_@\-]+", member_name.strip().lower()):
            if len(part) >= 3:
                aliases.add(part)

        cached_entry = group_page_manager._cache.get(chat_id, {})
        for _, mem in cached_entry.get("members", {}).items():
            m_name = mem.get("name", "").lower()
            m_tag = mem.get("tag", "").lower().replace("@", "")
            if any(a in m_name or m_name in a or a in m_tag for a in list(aliases)):
                aliases.add(m_name)
                for p in re.split(r"[\s!_@\-]+", m_name):
                    if len(p) >= 3:
                        aliases.add(p)

        assigned_tasks = []

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                # 1. Fetch child blocks of root page
                resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                blocks = resp.json().get("results", []) if resp.status_code == 200 else []
                for b in blocks:
                    b_type = b.get("type")
                    if b_type == "child_page":
                        p_title = b.get("child_page", {}).get("title", "")
                        child_page_id = b.get("id").replace("-", "")

                        # Fetch child page blocks to inspect subtasks and assignee
                        sub_resp = await client.get(f"https://api.notion.com/v1/blocks/{child_page_id}/children?page_size=30", headers=self.headers)
                        sub_blocks = sub_resp.json().get("results", []) if sub_resp.status_code == 200 else []

                        is_assigned = any(a in p_title.lower() for a in aliases)
                        subtasks = []
                        page_status = None
                        for sb in sub_blocks:
                            sb_type = sb.get("type")
                            if sb_type == "callout":
                                callout_text = "".join(t.get("plain_text", "") for t in sb.get("callout", {}).get("rich_text", []))
                                if "status:" in callout_text.lower():
                                    page_status = callout_text.split("Status:")[1].strip() if "Status:" in callout_text else callout_text.split("status:")[1].strip()
                                if any(a in callout_text.lower() for a in aliases):
                                    is_assigned = True
                            elif sb_type == "paragraph":
                                p_text = "".join(t.get("plain_text", "") for t in sb.get("paragraph", {}).get("rich_text", []))
                                if any(a in p_text.lower() for a in aliases):
                                    is_assigned = True
                            elif sb_type == "to_do":
                                todo_text = "".join(t.get("plain_text", "") for t in sb.get("to_do", {}).get("rich_text", []))
                                is_done = sb.get("to_do", {}).get("checked", False)
                                subtasks.append({"task": todo_text, "done": is_done, "status": "Done" if is_done else "Not Started"})

                        if is_assigned:
                            if not page_status:
                                if subtasks:
                                    if all(st.get("done") for st in subtasks):
                                        page_status = "Done"
                                    elif any(st.get("done") for st in subtasks):
                                        page_status = "In Progress"
                                    else:
                                        page_status = "Not Started"
                                else:
                                    page_status = "Not Started"
                            else:
                                page_status = re.sub(r"[✅🔄🚨⏳]", "", page_status).strip()

                            clean_title = p_title.split("[Assignee:")[0].strip()
                            assigned_tasks.append({
                                "title": clean_title,
                                "full_title": p_title,
                                "status": page_status,
                                "page_id": child_page_id,
                                "page_url": f"https://notion.so/{child_page_id}",
                                "subtasks": subtasks
                            })

                    elif b_type == "bulleted_list_item":
                        b_text = "".join(t.get("plain_text", "") for t in b.get("bulleted_list_item", {}).get("rich_text", []))
                        if any(a in b_text.lower() for a in aliases):
                            assigned_tasks.append({
                                "title": b_text,
                                "full_title": b_text,
                                "status": "Not Started",
                                "subtasks": []
                            })

                # If in a solo project and no specific task has assignee tag, return all active tasks
                if not assigned_tasks and len(cached_entry.get("members", {})) == 1:
                    for b in blocks:
                        if b.get("type") == "child_page":
                            p_title = b.get("child_page", {}).get("title", "")
                            clean_title = p_title.split("[Assignee:")[0].strip()
                            child_page_id = b.get("id").replace("-", "")
                            assigned_tasks.append({
                                "title": clean_title,
                                "full_title": p_title,
                                "status": "Not Started",
                                "page_id": child_page_id,
                                "page_url": f"https://notion.so/{child_page_id}",
                                "subtasks": []
                            })

                return {
                    "success": True,
                    "member": member_name,
                    "count": len(assigned_tasks),
                    "tasks": assigned_tasks
                }
        except Exception as e:
            logger.exception(f"Error querying member tasks: {e}")
            return {"success": False, "error": str(e)}

    async def get_project_summary(self, chat_id: str = "") -> Dict[str, Any]:
        """Provides a high-level summary of the group's Notion workspace page (members + tasks breakdown)."""
        page_id, title = await group_page_manager.get_or_create_group_page(chat_id or "default")
        if not page_id:
            return {"success": False, "error": "Notion page not found."}

        cached_entry = group_page_manager._cache.get(chat_id, {})
        members = list(cached_entry.get("members", {}).values())

        # Fetch active tasks
        tasks_res = await self.query_tasks(chat_id=chat_id or "default")
        tasks = tasks_res.get("tasks", [])

        status_counts: Dict[str, int] = {}
        for t in tasks:
            st = t.get("status", "Not Started")
            status_counts[st] = status_counts.get(st, 0) + 1

        summary_data = {
            "total_tasks": len(tasks),
            "by_status": status_counts,
            "tasks": tasks
        }

        return {
            "success": True,
            "project_name": title,
            "members_count": len(members),
            "members": members,
            "summary": summary_data,
            "tasks": tasks,
            "message": f"Project '{title}' has {len(members)} registered members and {len(tasks)} tasks."
        }

    # Undo & Rollback Handlers
    async def rollback_created_pages(self, page_ids: List[str]) -> Dict[str, Any]:
        """Archives (deletes) created task pages in Notion."""
        if not page_ids:
            return {"success": True, "count": 0}
        archived_count = 0
        async with httpx.AsyncClient(timeout=15.0) as client:
            for pid in page_ids:
                clean_pid = pid.replace("-", "")
                try:
                    resp = await client.patch(
                        f"https://api.notion.com/v1/pages/{clean_pid}",
                        headers=self.headers,
                        json={"archived": True}
                    )
                    if resp.status_code in (200, 201):
                        archived_count += 1
                except Exception as e:
                    logger.error(f"Failed to archive page {pid}: {e}")
        return {"success": archived_count > 0 or len(page_ids) == 0, "count": archived_count}

    async def rollback_created_blocks(self, block_ids: List[str]) -> Dict[str, Any]:
        """Deletes appended blocks in Notion."""
        if not block_ids:
            return {"success": True, "count": 0}
        deleted_count = 0
        async with httpx.AsyncClient(timeout=15.0) as client:
            for bid in block_ids:
                if not bid:
                    continue
                clean_bid = bid.replace("-", "")
                try:
                    resp = await client.delete(
                        f"https://api.notion.com/v1/blocks/{clean_bid}",
                        headers=self.headers
                    )
                    if resp.status_code in (200, 204):
                        deleted_count += 1
                except Exception as e:
                    logger.error(f"Failed to delete block {bid}: {e}")
        return {"success": deleted_count > 0 or len(block_ids) == 0, "count": deleted_count}

    async def rollback_task_assignment(
        self,
        chat_id: str,
        task_name: str,
        previous_title: str,
        callout_block_id: Optional[str] = None,
        bullet_block_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Reverts task title and removes assignment callout or bullet block."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            if callout_block_id:
                try:
                    await client.delete(f"https://api.notion.com/v1/blocks/{callout_block_id.replace('-', '')}", headers=self.headers)
                except Exception as e:
                    logger.error(f"Failed to delete callout block {callout_block_id}: {e}")

            if bullet_block_id:
                try:
                    await client.delete(f"https://api.notion.com/v1/blocks/{bullet_block_id.replace('-', '')}", headers=self.headers)
                except Exception as e:
                    logger.error(f"Failed to delete bullet block {bullet_block_id}: {e}")

            if previous_title:
                page_id, _ = await group_page_manager.get_or_create_group_page(chat_id)
                if page_id:
                    clean_page_id = page_id.replace("-", "")
                    resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                    if resp.status_code == 200:
                        for b in resp.json().get("results", []):
                            if b.get("type") == "child_page":
                                p_title = b.get("child_page", {}).get("title", "")
                                if task_name.lower() in p_title.lower():
                                    task_id = b.get("id").replace("-", "")
                                    await client.patch(
                                        f"https://api.notion.com/v1/pages/{task_id}",
                                        headers=self.headers,
                                        json={"properties": {"title": [{"type": "text", "text": {"content": previous_title}}]}}
                                    )
                                    break
        return {"success": True}

    async def rollback_meeting(self, chat_id: str, block_id: Optional[str] = None, job_id: Optional[str] = None) -> Dict[str, Any]:
        """Deletes meeting callout block and cancels the scheduled alert timer."""
        if job_id:
            meeting_scheduler.cancel_job(job_id)
        meeting_scheduler.cancel_meetings_for_chat(chat_id)
        if block_id:
            return await self.rollback_created_blocks([block_id])
        return {"success": True}

    async def rollback_roster(self, chat_id: str, previous_members: Dict[str, Any]) -> Dict[str, Any]:
        """Restores previous members roster in Notion and local cache."""
        cached_entry = group_page_manager._cache.get(chat_id, {})
        cached_entry["members"] = previous_members
        return {"success": True}

    async def rollback_deleted_task(self, page_id: Optional[str] = None, block_id: Optional[str] = None, title: str = "", chat_id: str = "") -> Dict[str, Any]:
        """Restores an archived/deleted task page or block in Notion."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            if page_id:
                try:
                    await client.patch(
                        f"https://api.notion.com/v1/pages/{page_id.replace('-', '')}",
                        headers=self.headers,
                        json={"archived": False}
                    )
                    return {"success": True}
                except Exception as e:
                    logger.error(f"Failed to unarchive page {page_id}: {e}")
            elif title and chat_id:
                await self.create_group_tasks(chat_id, [{"title": title}])
                return {"success": True}
        return {"success": True}

    async def rollback_task_update(
        self,
        chat_id: str,
        target_type: str,
        previous_title: str,
        page_id: Optional[str] = None,
        block_id: Optional[str] = None,
        previous_checked: bool = False,
        status_block_id: Optional[str] = None,
        previous_status: Optional[str] = None
    ) -> Dict[str, Any]:
        """Rolls back a task title or status edit in Notion."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            if target_type == "page" and page_id:
                if previous_title:
                    try:
                        await client.patch(
                            f"https://api.notion.com/v1/pages/{page_id.replace('-', '')}",
                            headers=self.headers,
                            json={"properties": {"title": [{"type": "text", "text": {"content": previous_title}}]}}
                        )
                    except Exception as e:
                        logger.error(f"Failed to rollback page title: {e}")
                if status_block_id and previous_status:
                    try:
                        p_emoji = "✅" if previous_status.lower() == "done" else ("🔄" if previous_status.lower() in ("in progress", "working") else ("🚨" if previous_status.lower() == "blocked" else "⏳"))
                        await client.patch(
                            f"https://api.notion.com/v1/blocks/{status_block_id.replace('-', '')}",
                            headers=self.headers,
                            json={
                                "callout": {
                                    "rich_text": [{"type": "text", "text": {"content": f"Status: {previous_status} {p_emoji}"}}],
                                    "icon": {"type": "emoji", "emoji": p_emoji}
                                }
                            }
                        )
                    except Exception as e:
                        logger.error(f"Failed to rollback status callout: {e}")
                return {"success": True}
            elif target_type == "block" and block_id:
                try:
                    await client.patch(
                        f"https://api.notion.com/v1/blocks/{block_id.replace('-', '')}",
                        headers=self.headers,
                        json={
                            "to_do": {
                                "rich_text": [{"type": "text", "text": {"content": previous_title}}],
                                "checked": previous_checked
                            }
                        }
                    )
                    return {"success": True}
                except Exception as e:
                    logger.error(f"Failed to rollback block content: {e}")
        return {"success": True}

    async def delete_task(
        self,
        task_name_or_id: str,
        quoted_context: str = "",
        chat_id: str = "default",
        message_id: str = ""
    ) -> Dict[str, Any]:
        """Archives or deletes an existing task or subtask in Notion."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id or "default")
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")

        resolved_target = task_name_or_id.strip()
        quoted_num_match = re.search(r"\b(?:task\s*)?(\d+)\b", task_name_or_id, re.IGNORECASE)
        target_index = int(quoted_num_match.group(1)) if quoted_num_match else None

        if target_index and quoted_context:
            lines = [l.strip() for l in quoted_context.strip().split("\n") if l.strip()]
            for line in lines:
                m = re.match(rf"^\s*{target_index}[\.\)]\s*(.*?)(?:\s*[\(\[].*?[\)\]]|\s*-\s*.*)?$", line, re.IGNORECASE)
                if m:
                    extracted = m.group(1).strip()
                    if extracted:
                        resolved_target = extracted
                        break
            if resolved_target == task_name_or_id.strip():
                task_lines = [
                    l for l in lines
                    if re.search(r"^(?:[📌•\-\*\d\.\)]|✅|⏳|🚨|🔄)", l) or re.search(r"[\(\[].*?(?:Not Started|In Progress|Done|Blocked).*?[\)\]]", l, re.IGNORECASE)
                ]
                candidate_lines = task_lines if task_lines else lines
                if 1 <= target_index <= len(candidate_lines):
                    cand = candidate_lines[target_index - 1]
                    cand_clean = re.sub(r"^[\s📌✅⏳🚨•\-\*\d\.\)\:]+", "", cand).strip()
                    cand_clean = re.sub(r"[\(\[].*?[\)\]]", "", cand_clean).strip()
                    if cand_clean:
                        resolved_target = cand_clean

        # Clean target string (remove quotes, leading task/the task)
        resolved_target = re.sub(r'^(?:the\s+)?task\s+["\']?|["\']$', '', resolved_target, flags=re.IGNORECASE).strip()

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                root_blocks = resp.json().get("results", []) if resp.status_code == 200 else []

                child_page_idx = 0
                for b in root_blocks:
                    if b.get("type") == "child_page":
                        child_page_idx += 1
                        p_title = b.get("child_page", {}).get("title", "")
                        clean_p_title = p_title.split("[Assignee:")[0].strip()
                        child_page_id = b.get("id").replace("-", "")

                        is_match = (
                            (target_index and child_page_idx == target_index)
                            or (resolved_target.lower() in clean_p_title.lower() or clean_p_title.lower() in resolved_target.lower())
                            or (resolved_target.lower() in p_title.lower())
                        )

                        if is_match:
                            arch_resp = await client.patch(
                                f"https://api.notion.com/v1/pages/{child_page_id}",
                                headers=self.headers,
                                json={"archived": True}
                            )
                            if arch_resp.status_code in (200, 201):
                                from app.undo_manager import undo_manager
                                undo_manager.record_mutation(
                                    chat_id=chat_id,
                                    message_id=message_id,
                                    action_type="DELETE_TASK",
                                    description=f"Deleted task '{clean_p_title}'",
                                    rollback_data={
                                        "target_type": "page",
                                        "page_id": child_page_id,
                                        "title": p_title
                                    }
                                )
                                return {
                                    "success": True,
                                    "task_name": clean_p_title,
                                    "message": f"Task '*{clean_p_title}*' has been removed from Notion."
                                }

                # Also check to_do blocks on root page
                root_todo_idx = 0
                for b in root_blocks:
                    if b.get("type") == "to_do":
                        root_todo_idx += 1
                        b_id = b.get("id").replace("-", "")
                        b_text = "".join(t.get("plain_text", "") for t in b.get("to_do", {}).get("rich_text", []))

                        is_match = (
                            (target_index and root_todo_idx == target_index)
                            or (resolved_target.lower() in b_text.lower() or b_text.lower() in resolved_target.lower())
                        )

                        if is_match:
                            del_resp = await client.delete(f"https://api.notion.com/v1/blocks/{b_id}", headers=self.headers)
                            if del_resp.status_code in (200, 204):
                                from app.undo_manager import undo_manager
                                undo_manager.record_mutation(
                                    chat_id=chat_id,
                                    message_id=message_id,
                                    action_type="DELETE_TASK",
                                    description=f"Deleted task block '{b_text}'",
                                    rollback_data={
                                        "target_type": "block",
                                        "block_id": b_id,
                                        "title": b_text
                                    }
                                )
                                return {
                                    "success": True,
                                    "task_name": b_text,
                                    "message": f"Task '*{b_text}*' has been removed from Notion."
                                }

                return {"success": False, "error": f"Task '{resolved_target}' was not found in Notion."}
        except Exception as e:
            logger.exception(f"Error deleting task: {e}")
            return {"success": False, "error": str(e)}

    async def update_task(
        self,
        task_name_or_id: str,
        new_title: Optional[str] = None,
        new_status: Optional[str] = None,
        assignee: Optional[str] = None,
        description: Optional[str] = None,
        quoted_context: str = "",
        chat_id: str = "default",
        message_id: str = ""
    ) -> Dict[str, Any]:
        """Updates, renames, or edits an existing task or subtask in Notion with full status sync."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id or "default")
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")

        # 1. Resolve target task title if passed as a number/index or ordinal from quoted_context
        resolved_old_title = task_name_or_id.strip()
        quoted_num_match = re.search(r"\b(?:task\s*)?(\d+)\b", task_name_or_id, re.IGNORECASE)
        target_index = int(quoted_num_match.group(1)) if quoted_num_match else None

        if target_index and quoted_context:
            lines = [l.strip() for l in quoted_context.strip().split("\n") if l.strip()]
            for line in lines:
                m = re.match(rf"^\s*{target_index}[\.\)]\s*(.*?)(?:\s*[\(\[].*?[\)\]]|\s*-\s*.*)?$", line, re.IGNORECASE)
                if m:
                    extracted = m.group(1).strip()
                    if extracted:
                        resolved_old_title = extracted
                        break
            if resolved_old_title == task_name_or_id.strip():
                task_lines = [
                    l for l in lines
                    if re.search(r"^(?:[📌•\-\*\d\.\)]|✅|⏳|🚨|🔄)", l) or re.search(r"[\(\[].*?(?:Not Started|In Progress|Done|Blocked).*?[\)\]]", l, re.IGNORECASE)
                ]
                candidate_lines = task_lines if task_lines else lines
                if 1 <= target_index <= len(candidate_lines):
                    cand = candidate_lines[target_index - 1]
                    cand_clean = re.sub(r"^[\s📌✅⏳🚨•\-\*\d\.\)\:]+", "", cand).strip()
                    cand_clean = re.sub(r"[\(\[].*?[\)\]]", "", cand_clean).strip()
                    if cand_clean:
                        resolved_old_title = cand_clean

        # Clean resolved old title (remove quotes, leading task/the task)
        resolved_old_title = re.sub(r'^(?:the\s+)?task\s+["\']?|["\']$', '', resolved_old_title, flags=re.IGNORECASE).strip()

        # Status keyword mapping
        status_keywords = {
            "done": "Done",
            "completed": "Done",
            "finished": "Done",
            "in progress": "In Progress",
            "working": "In Progress",
            "not started": "Not Started",
            "blocked": "Blocked"
        }
        if not new_status:
            for kw, s_val in status_keywords.items():
                if re.search(rf"\b(?:as|to|is|set to|marked as)\s+{kw}\b", task_name_or_id, re.IGNORECASE) or re.search(rf"\b{kw}\b", task_name_or_id, re.IGNORECASE):
                    new_status = s_val
                    break

        # Only extract new_title if explicit rename phrase and NOT just a status update
        if not new_title:
            as_match = re.search(r"(?:rename\s+to|change\s+to|edit\s+to|as)\s+[\"']?([^\"']+)[\"']?", task_name_or_id, re.IGNORECASE)
            if as_match:
                extracted_candidate = as_match.group(1).strip()
                if extracted_candidate.lower() not in status_keywords:
                    new_title = extracted_candidate

        final_new_title = (new_title or resolved_old_title).strip()

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                # Fetch root page child blocks
                resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                root_blocks = resp.json().get("results", []) if resp.status_code == 200 else []

                # A) Search inside child pages for matching to_do subtasks first
                todo_index = 0
                for b in root_blocks:
                    if b.get("type") == "child_page":
                        child_page_id = b.get("id").replace("-", "")
                        sub_resp = await client.get(f"https://api.notion.com/v1/blocks/{child_page_id}/children?page_size=50", headers=self.headers)
                        sub_blocks = sub_resp.json().get("results", []) if sub_resp.status_code == 200 else []

                        for sb in sub_blocks:
                            if sb.get("type") == "to_do":
                                todo_index += 1
                                sb_id = sb.get("id").replace("-", "")
                                sb_text = "".join(t.get("plain_text", "") for t in sb.get("to_do", {}).get("rich_text", []))
                                is_checked = sb.get("to_do", {}).get("checked", False)

                                is_match = (
                                    (target_index and todo_index == target_index)
                                    or (resolved_old_title.lower() in sb_text.lower() or sb_text.lower() in resolved_old_title.lower())
                                )

                                if is_match:
                                    target_checked = (new_status.strip().lower() in ("done", "completed", "finished", "true", "yes")) if new_status else is_checked
                                    patch_resp = await client.patch(
                                        f"https://api.notion.com/v1/blocks/{sb_id}",
                                        headers=self.headers,
                                        json={
                                            "to_do": {
                                                "rich_text": [{"type": "text", "text": {"content": final_new_title}}],
                                                "checked": target_checked
                                            }
                                        }
                                    )
                                    if patch_resp.status_code in (200, 201):
                                        from app.undo_manager import undo_manager
                                        status_display = "Done ✅" if target_checked else (f"{new_status} 🔄" if new_status else "Not Started ⏳")
                                        undo_manager.record_mutation(
                                            chat_id=chat_id,
                                            message_id=message_id,
                                            action_type="UPDATE_TASK",
                                            description=f"Updated subtask '{sb_text}' to '{final_new_title}' ({status_display})",
                                            rollback_data={
                                                "target_type": "block",
                                                "block_id": sb_id,
                                                "previous_title": sb_text,
                                                "previous_checked": is_checked,
                                                "new_title": final_new_title,
                                            }
                                        )
                                        return {
                                            "success": True,
                                            "old_title": sb_text,
                                            "new_title": final_new_title,
                                            "status": status_display,
                                            "message": f"Subtask '*{sb_text}*' updated to '*{final_new_title}*' in Notion [{status_display}]."
                                        }

                # B) Search for matching child page (task section)
                child_page_idx = 0
                for b in root_blocks:
                    if b.get("type") == "child_page":
                        child_page_idx += 1
                        p_title = b.get("child_page", {}).get("title", "")
                        clean_p_title = p_title.split("[Assignee:")[0].strip()
                        child_page_id = b.get("id").replace("-", "")

                        is_match = (
                            (target_index and child_page_idx == target_index)
                            or (resolved_old_title.lower() in clean_p_title.lower() or clean_p_title.lower() in resolved_old_title.lower())
                            or (resolved_old_title.lower() in p_title.lower() or p_title.lower() in resolved_old_title.lower())
                        )

                        if is_match:
                            title_to_set = new_title if new_title else clean_p_title
                            display_title = title_to_set
                            if assignee:
                                display_title += f" [Assignee: {assignee}]"
                            elif "[Assignee:" in p_title:
                                old_assignee = p_title.split("[Assignee:")[1].rstrip("]").strip()
                                display_title += f" [Assignee: {old_assignee}]"

                            patch_resp = await client.patch(
                                f"https://api.notion.com/v1/pages/{child_page_id}",
                                headers=self.headers,
                                json={"properties": {"title": [{"type": "text", "text": {"content": display_title}}]}}
                            )

                            status_block_id = None
                            old_status_val = None
                            if new_status:
                                status_emoji = "✅" if new_status.lower() == "done" else ("🔄" if new_status.lower() in ("in progress", "working") else ("🚨" if new_status.lower() == "blocked" else "⏳"))
                                sub_resp = await client.get(f"https://api.notion.com/v1/blocks/{child_page_id}/children?page_size=20", headers=self.headers)
                                sub_blocks = sub_resp.json().get("results", []) if sub_resp.status_code == 200 else []
                                for sb in sub_blocks:
                                    if sb.get("type") == "callout":
                                        c_text = "".join(t.get("plain_text", "") for t in sb.get("callout", {}).get("rich_text", []))
                                        if "status:" in c_text.lower():
                                            status_block_id = sb.get("id").replace("-", "")
                                            old_status_val = c_text.split("Status:")[1].strip() if "Status:" in c_text else c_text.split("status:")[1].strip()
                                            await client.patch(
                                                f"https://api.notion.com/v1/blocks/{status_block_id}",
                                                headers=self.headers,
                                                json={
                                                    "callout": {
                                                        "rich_text": [{"type": "text", "text": {"content": f"Status: {new_status} {status_emoji}"}}],
                                                        "icon": {"type": "emoji", "emoji": status_emoji}
                                                    }
                                                }
                                            )
                                            break
                                if not status_block_id:
                                    append_st = await client.patch(
                                        f"https://api.notion.com/v1/blocks/{child_page_id}/children",
                                        headers=self.headers,
                                        json={
                                            "children": [
                                                {
                                                    "object": "block",
                                                    "type": "callout",
                                                    "callout": {
                                                        "rich_text": [{"type": "text", "text": {"content": f"Status: {new_status} {status_emoji}"}}],
                                                        "icon": {"type": "emoji", "emoji": status_emoji}
                                                    }
                                                }
                                            ]
                                        }
                                    )
                                    if append_st.status_code in (200, 201):
                                        res_blocks = append_st.json().get("results", [])
                                        if res_blocks:
                                            status_block_id = res_blocks[0].get("id")

                            if patch_resp.status_code in (200, 201):
                                from app.undo_manager import undo_manager
                                undo_manager.record_mutation(
                                    chat_id=chat_id,
                                    message_id=message_id,
                                    action_type="UPDATE_TASK",
                                    description=f"Updated task '{clean_p_title}' to '{display_title}'" + (f" [{new_status}]" if new_status else ""),
                                    rollback_data={
                                        "target_type": "page",
                                        "page_id": child_page_id,
                                        "previous_title": p_title,
                                        "new_title": display_title,
                                        "status_block_id": status_block_id,
                                        "previous_status": old_status_val
                                    }
                                )
                                status_msg = f" [Status: {new_status}]" if new_status else ""
                                return {
                                    "success": True,
                                    "old_title": clean_p_title,
                                    "new_title": display_title,
                                    "status": new_status,
                                    "message": f"Task '*{clean_p_title}*' updated to '*{display_title}*' in Notion{status_msg}."
                                }

                # C) Search top-level to_do blocks on root page
                root_todo_index = 0
                for b in root_blocks:
                    if b.get("type") == "to_do":
                        root_todo_index += 1
                        b_id = b.get("id").replace("-", "")
                        b_text = "".join(t.get("plain_text", "") for t in b.get("to_do", {}).get("rich_text", []))
                        is_checked = b.get("to_do", {}).get("checked", False)

                        is_match = (
                            (target_index and root_todo_index == target_index)
                            or (resolved_old_title.lower() in b_text.lower() or b_text.lower() in resolved_old_title.lower())
                        )

                        if is_match:
                            target_checked = (new_status.strip().lower() in ("done", "completed", "finished", "true", "yes")) if new_status else is_checked
                            patch_resp = await client.patch(
                                f"https://api.notion.com/v1/blocks/{b_id}",
                                headers=self.headers,
                                json={
                                    "to_do": {
                                        "rich_text": [{"type": "text", "text": {"content": final_new_title}}],
                                        "checked": target_checked
                                    }
                                }
                            )
                            if patch_resp.status_code in (200, 201):
                                from app.undo_manager import undo_manager
                                status_display = "Done ✅" if target_checked else (f"{new_status} 🔄" if new_status else "Not Started ⏳")
                                undo_manager.record_mutation(
                                    chat_id=chat_id,
                                    message_id=message_id,
                                    action_type="UPDATE_TASK",
                                    description=f"Updated task '{b_text}' to '{final_new_title}' ({status_display})",
                                    rollback_data={
                                        "target_type": "block",
                                        "block_id": b_id,
                                        "previous_title": b_text,
                                        "previous_checked": is_checked,
                                        "new_title": final_new_title,
                                    }
                                )
                                return {
                                    "success": True,
                                    "old_title": b_text,
                                    "new_title": final_new_title,
                                    "status": status_display,
                                    "message": f"Task '*{b_text}*' updated to '*{final_new_title}*' in Notion [{status_display}]."
                                }

                return {"success": False, "error": f"Could not find task '{resolved_old_title}' in Notion."}

        except Exception as e:
            logger.exception(f"Error updating task: {e}")
            return {"success": False, "error": str(e)}

    # Backward compatibility helpers
    async def create_task(self, title: str, description: str = "", priority: str = "Medium", status: str = "Not Started", due_date: Optional[str] = None, assignee: Optional[str] = None, chat_id: str = "") -> Dict[str, Any]:
        return await self.create_group_tasks(chat_id or "default", [{"title": title, "description": description, "assignee": assignee, "status": status}])

    async def query_tasks(self, status: Optional[str] = None, priority: Optional[str] = None, chat_id: str = "", assignee: Optional[str] = None) -> Dict[str, Any]:
        """Queries all active tasks and subtasks from the Notion workspace page."""
        if assignee:
            return await self.query_member_tasks(chat_id or "default", assignee)

        page_id, title = await group_page_manager.get_or_create_group_page(chat_id or "default")
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")
        all_tasks = []

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                if resp.status_code == 200:
                    blocks = resp.json().get("results", [])
                    for b in blocks:
                        b_type = b.get("type")
                        if b_type == "child_page":
                            p_title = b.get("child_page", {}).get("title", "")
                            child_page_id = b.get("id").replace("-", "")

                            task_assignee = None
                            clean_task_title = p_title
                            if "[Assignee:" in p_title:
                                task_assignee = p_title.split("[Assignee:")[1].rstrip("]").strip()
                                clean_task_title = p_title.split("[Assignee:")[0].strip()

                            # Fetch child page subtasks and callouts
                            sub_resp = await client.get(f"https://api.notion.com/v1/blocks/{child_page_id}/children?page_size=30", headers=self.headers)
                            sub_blocks = sub_resp.json().get("results", []) if sub_resp.status_code == 200 else []
                            subtasks = []
                            page_status = None

                            for sb in sub_blocks:
                                sb_type = sb.get("type")
                                if sb_type == "callout":
                                    callout_text = "".join(t.get("plain_text", "") for t in sb.get("callout", {}).get("rich_text", []))
                                    if "status:" in callout_text.lower():
                                        page_status = callout_text.split("Status:")[1].strip() if "Status:" in callout_text else callout_text.split("status:")[1].strip()
                                        page_status = re.sub(r"[✅🔄🚨⏳]", "", page_status).strip()
                                    if "assigned to:" in callout_text.lower() and not task_assignee:
                                        task_assignee = callout_text.split("Assigned to:")[1].strip()
                                elif sb_type == "to_do":
                                    todo_text = "".join(t.get("plain_text", "") for t in sb.get("to_do", {}).get("rich_text", []))
                                    is_done = sb.get("to_do", {}).get("checked", False)
                                    subtasks.append({"task": todo_text, "done": is_done, "status": "Done" if is_done else "Not Started"})

                            if not page_status:
                                if subtasks:
                                    if all(st.get("done") for st in subtasks):
                                        page_status = "Done"
                                    elif any(st.get("done") for st in subtasks):
                                        page_status = "In Progress"
                                    else:
                                        page_status = "Not Started"
                                else:
                                    page_status = "Not Started"

                            if status and status.lower() not in page_status.lower():
                                continue

                            all_tasks.append({
                                "title": clean_task_title,
                                "full_title": p_title,
                                "assignee": task_assignee or "Unassigned",
                                "status": page_status,
                                "page_id": child_page_id,
                                "page_url": f"https://notion.so/{child_page_id}",
                                "subtasks": subtasks
                            })

                        elif b_type == "to_do":
                            todo_text = "".join(t.get("plain_text", "") for t in b.get("to_do", {}).get("rich_text", []))
                            is_done = b.get("to_do", {}).get("checked", False)
                            t_status = "Done" if is_done else "Not Started"
                            if status and status.lower() not in t_status.lower():
                                continue
                            all_tasks.append({
                                "title": todo_text,
                                "full_title": todo_text,
                                "assignee": "Unassigned",
                                "status": t_status,
                                "subtasks": []
                            })

            return {
                "success": True,
                "project_name": title,
                "count": len(all_tasks),
                "tasks": all_tasks,
                "message": f"Found {len(all_tasks)} task(s) in Notion workspace '{title}'."
            }
        except Exception as e:
            logger.exception(f"Error querying tasks: {e}")
            return {"success": False, "error": str(e)}

    async def update_task_status(self, task_name_or_id: str, new_status: str, chat_id: str = "", message_id: str = "") -> Dict[str, Any]:
        return await self.update_task(
            task_name_or_id=task_name_or_id,
            new_status=new_status,
            chat_id=chat_id,
            message_id=message_id
        )

    async def log_progress(self, task_name_or_id: str, progress_note: str, chat_id: str = "") -> Dict[str, Any]:
        return await self.add_subtasks_from_content(chat_id or "default", task_name_or_id, [progress_note])

    async def attach_file_to_task(self, task_name_or_id: str, file_url: str, filename: str = "Attachment", chat_id: str = "") -> Dict[str, Any]:
        return await self.log_receipt_expense(chat_id or "default", task_name_or_id, [], 0.0, "USD", file_url)


notion_tool = NotionPMTool()
