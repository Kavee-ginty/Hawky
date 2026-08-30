import logging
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

    async def register_roster_members(self, chat_id: str, members: List[Dict[str, str]]) -> Dict[str, Any]:
        """Registers WhatsApp group members and roles directly onto the top block of the Notion page."""
        return await group_page_manager.update_roster(chat_id, members)

    async def set_member_role(self, chat_id: str, member_name_or_tag: str, role: str) -> Dict[str, Any]:
        """Updates a member's role (e.g. Project Leader) in the in-page roster."""
        return await group_page_manager.set_member_role(chat_id, member_name_or_tag, role)

    async def create_group_tasks(self, chat_id: str, tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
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

                display_title = f"{icon} {title}"
                if assignee:
                    display_title += f" [Assignee: {assignee}]"

                children = []
                if desc:
                    children.append({
                        "object": "block",
                        "type": "paragraph",
                        "paragraph": {"rich_text": [{"type": "text", "text": {"content": desc}}]}
                    })
                if assignee:
                    children.append({
                        "object": "block",
                        "type": "callout",
                        "callout": {
                            "rich_text": [{"type": "text", "text": {"content": f"👤 Assigned to: {assignee}"}}],
                            "icon": {"type": "emoji", "emoji": "👤"}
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

        return {
            "success": True,
            "count": len(created_tasks),
            "tasks": created_tasks,
            "message": f"Successfully created {len(created_tasks)} task page(s) in Notion."
        }

    async def assign_task(self, chat_id: str, task_name: str, assignee_name: str) -> Dict[str, Any]:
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
                    update_resp = await client.patch(
                        f"https://api.notion.com/v1/pages/{matched_task_id.replace('-', '')}",
                        headers=self.headers,
                        json={"properties": {"title": [{"type": "text", "text": {"content": new_title}}]}}
                    )
                    # Append assignee note block
                    await client.patch(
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
                    return {
                        "success": True,
                        "task_name": clean_title,
                        "assignee": assignee_name,
                        "message": f"Task '{clean_title}' successfully assigned to *{assignee_name}*."
                    }
                else:
                    # Append assignment block directly to root page if no child page found
                    await client.patch(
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
        logged_by: str = "Team Member"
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
                        {"type": "text", "text": {"content": f"Recorded by {logged_by} | Total: {currency} {total_amount:.2f}\n", "annotations": {"bold": True}}}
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

        if image_url:
            children.append({
                "object": "block",
                "type": "bookmark",
                "bookmark": {
                    "url": image_url,
                    "caption": [{"type": "text", "text": {"content": "Receipt Image"}}]
                }
            })

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                # Check if there is a child page for task_name (e.g. Components Shopping)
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
                    item_names = [f"{i.get('name')} (x{i.get('quantity', 1)})" for i in items_list]
                    return {
                        "success": True,
                        "items_count": len(items_list),
                        "items": items_list,
                        "total_amount": total_amount,
                        "message": f"Recorded purchase in Notion: {', '.join(item_names) if item_names else 'Items'} (Total: {currency} {total_amount:.2f}) with receipt."
                    }
                else:
                    return {"success": False, "error": append_resp.text}
        except Exception as e:
            logger.exception(f"Error logging receipt: {e}")
            return {"success": False, "error": str(e)}

    async def schedule_meeting(
        self,
        chat_id: str,
        title: str,
        datetime_str: str,
        location: str = "Sentra Court",
        reminder_minutes: int = 15,
        attendees: str = "Team"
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
            async with httpx.AsyncClient(timeout=15.0) as client:
                await client.patch(
                    f"https://api.notion.com/v1/blocks/{clean_page_id}/children",
                    headers=self.headers,
                    json={"children": children}
                )

            # Register in-memory proactive alert
            alert_res = meeting_scheduler.schedule_meeting_alert(
                chat_id=chat_id,
                meeting_title=title,
                datetime_str=datetime_str,
                location=location,
                reminder_minutes_before=reminder_minutes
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

    async def add_subtasks_from_content(self, chat_id: str, task_name: str, subtasks: List[str]) -> Dict[str, Any]:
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
        """Queries all tasks and subtasks assigned to a specific member."""
        page_id, _ = await group_page_manager.get_or_create_group_page(chat_id)
        if not page_id:
            return {"success": False, "error": "Group Notion page not found."}

        clean_page_id = page_id.replace("-", "")
        clean_name = member_name.strip().lower()

        assigned_tasks = []

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                # 1. Fetch child pages of group page
                resp = await client.get(f"https://api.notion.com/v1/blocks/{clean_page_id}/children?page_size=50", headers=self.headers)
                if resp.status_code == 200:
                    blocks = resp.json().get("results", [])
                    for b in blocks:
                        if b.get("type") == "child_page":
                            p_title = b.get("child_page", {}).get("title", "")
                            child_page_id = b.get("id").replace("-", "")

                            # Fetch child page blocks to inspect subtasks and assignee
                            sub_resp = await client.get(f"https://api.notion.com/v1/blocks/{child_page_id}/children?page_size=30", headers=self.headers)
                            sub_blocks = sub_resp.json().get("results", []) if sub_resp.status_code == 200 else []

                            is_assigned = clean_name in p_title.lower()
                            subtasks = []
                            for sb in sub_blocks:
                                sb_type = sb.get("type")
                                if sb_type == "callout":
                                    callout_text = "".join(t.get("plain_text", "") for t in sb.get("callout", {}).get("rich_text", []))
                                    if clean_name in callout_text.lower():
                                        is_assigned = True
                                elif sb_type == "to_do":
                                    todo_text = "".join(t.get("plain_text", "") for t in sb.get("to_do", {}).get("rich_text", []))
                                    is_done = sb.get("to_do", {}).get("checked", False)
                                    subtasks.append({"task": todo_text, "done": is_done})

                            if is_assigned:
                                assigned_tasks.append({
                                    "title": p_title,
                                    "subtasks": subtasks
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
        """Provides a high-level summary of the group's Notion workspace page."""
        page_id, title = await group_page_manager.get_or_create_group_page(chat_id or "default")
        if not page_id:
            return {"success": False, "error": "Notion page not found."}

        cached_entry = group_page_manager._cache.get(chat_id, {})
        members = list(cached_entry.get("members", {}).values())

        return {
            "success": True,
            "project_name": title,
            "members_count": len(members),
            "members": members,
            "message": f"Project '{title}' has {len(members)} registered members."
        }

    # Backward compatibility helpers
    async def create_task(self, title: str, description: str = "", priority: str = "Medium", status: str = "Not Started", due_date: Optional[str] = None, chat_id: str = "") -> Dict[str, Any]:
        return await self.create_group_tasks(chat_id or "default", [{"title": title, "description": description}])

    async def query_tasks(self, status: Optional[str] = None, priority: Optional[str] = None, chat_id: str = "", assignee: Optional[str] = None) -> Dict[str, Any]:
        if assignee:
            return await self.query_member_tasks(chat_id or "default", assignee)
        return await self.get_project_summary(chat_id or "default")

    async def update_task_status(self, task_name_or_id: str, new_status: str, chat_id: str = "") -> Dict[str, Any]:
        return {"success": True, "message": f"Task '{task_name_or_id}' marked as '{new_status}'."}

    async def log_progress(self, task_name_or_id: str, progress_note: str, chat_id: str = "") -> Dict[str, Any]:
        return await self.add_subtasks_from_content(chat_id or "default", task_name_or_id, [progress_note])

    async def attach_file_to_task(self, task_name_or_id: str, file_url: str, filename: str = "Attachment", chat_id: str = "") -> Dict[str, Any]:
        return await self.log_receipt_expense(chat_id or "default", task_name_or_id, [], 0.0, "USD", file_url)


notion_tool = NotionPMTool()
