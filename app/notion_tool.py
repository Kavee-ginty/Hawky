import logging
import httpx
from typing import List, Dict, Any, Optional
from datetime import datetime
from app.config import settings

logger = logging.getLogger(__name__)


class NotionPMTool:
    """Production-grade Notion wrapper for Project Management agent tools."""
    def __init__(self, api_key: Optional[str] = None, database_id: Optional[str] = None):
        self.api_key = api_key or settings.effective_notion_token
        self.database_id = database_id or settings.NOTION_DATABASE_ID

    @property
    def headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json",
        }

    def is_configured(self) -> bool:
        return bool(self.api_key and self.database_id)

    async def create_task(
        self,
        title: str,
        description: str = "",
        priority: str = "Medium",
        status: str = "Not Started",
        due_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Creates a new task card in the Notion Project Database."""
        if not self.is_configured():
            return {"success": False, "error": "Notion is not configured with API key and Database ID."}

        valid_priorities = {"High", "Medium", "Low"}
        priority_val = priority.capitalize() if priority.capitalize() in valid_priorities else "Medium"

        properties: Dict[str, Any] = {
            "Name": {
                "title": [{"type": "text", "text": {"content": title}}]
            },
            "Status": {
                "select": {"name": status}
            },
            "Priority": {
                "select": {"name": priority_val}
            },
        }

        if due_date:
            properties["Date"] = {"date": {"start": due_date}}

        children_blocks = []
        if description:
            children_blocks.append({
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [{"type": "text", "text": {"content": description}}]
                }
            })

        payload = {
            "parent": {"database_id": self.database_id},
            "properties": properties,
        }
        if children_blocks:
            payload["children"] = children_blocks

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post("https://api.notion.com/v1/pages", headers=self.headers, json=payload)
                if resp.status_code not in (200, 201):
                    logger.error(f"Notion create page error [{resp.status_code}]: {resp.text}")
                    return {"success": False, "error": resp.text}

                data = resp.json()
                task_url = data.get("url", "")
                page_id = data.get("id", "")
                return {
                    "success": True,
                    "task_id": page_id,
                    "title": title,
                    "status": status,
                    "priority": priority_val,
                    "url": task_url,
                    "message": f"Task '{title}' successfully created with status '{status}' and priority '{priority_val}'."
                }
        except Exception as e:
            logger.exception(f"Failed to create Notion task: {e}")
            return {"success": False, "error": str(e)}

    async def query_tasks(
        self,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        limit: int = 10
    ) -> Dict[str, Any]:
        """Queries tasks matching status or priority filters."""
        if not self.is_configured():
            return {"success": False, "error": "Notion is not configured."}

        filter_conditions = []
        if status:
            filter_conditions.append({
                "property": "Status",
                "select": {"equals": status}
            })
        if priority:
            filter_conditions.append({
                "property": "Priority",
                "select": {"equals": priority.capitalize()}
            })

        payload: Dict[str, Any] = {"page_size": limit}
        if len(filter_conditions) == 1:
            payload["filter"] = filter_conditions[0]
        elif len(filter_conditions) > 1:
            payload["filter"] = {"and": filter_conditions}

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                url = f"https://api.notion.com/v1/databases/{self.database_id}/query"
                resp = await client.post(url, headers=self.headers, json=payload)
                if resp.status_code != 200:
                    logger.error(f"Notion query error [{resp.status_code}]: {resp.text}")
                    return {"success": False, "error": resp.text}

                data = resp.json()
                results = data.get("results", [])
                tasks = []
                for page in results:
                    props = page.get("properties", {})
                    title_prop = props.get("Name", {}).get("title", [])
                    title_text = title_prop[0].get("plain_text", "Untitled") if title_prop else "Untitled"

                    status_obj = props.get("Status", {}).get("select") or props.get("Status", {}).get("status") or {}
                    status_val = status_obj.get("name", "Unknown") if status_obj else "Unknown"

                    priority_obj = props.get("Priority", {}).get("select") or {}
                    priority_val = priority_obj.get("name", "Medium") if priority_obj else "Medium"

                    tasks.append({
                        "id": page.get("id"),
                        "title": title_text,
                        "status": status_val,
                        "priority": priority_val,
                        "url": page.get("url"),
                    })

                return {"success": True, "count": len(tasks), "tasks": tasks}
        except Exception as e:
            logger.exception(f"Failed to query Notion tasks: {e}")
            return {"success": False, "error": str(e)}

    async def find_task_by_title(self, title_query: str) -> Optional[Dict[str, Any]]:
        """Searches for a task by title keyword."""
        if not self.is_configured():
            return None
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                url = f"https://api.notion.com/v1/databases/{self.database_id}/query"
                payload = {
                    "filter": {"property": "Name", "title": {"contains": title_query}},
                    "page_size": 3,
                }
                resp = await client.post(url, headers=self.headers, json=payload)
                if resp.status_code == 200:
                    results = resp.json().get("results", [])
                    return results[0] if results else None
                return None
        except Exception as e:
            logger.error(f"Search task by title error: {e}")
            return None

    async def update_task_status(self, task_name_or_id: str, new_status: str) -> Dict[str, Any]:
        """Updates the status of a specific task by ID or title match."""
        if not self.is_configured():
            return {"success": False, "error": "Notion is not configured."}

        page_id = task_name_or_id
        if "-" not in page_id or len(page_id) < 32:
            matched_page = await self.find_task_by_title(task_name_or_id)
            if not matched_page:
                return {"success": False, "error": f"No task found matching '{task_name_or_id}'."}
            page_id = matched_page.get("id")

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                url = f"https://api.notion.com/v1/pages/{page_id}"
                payload = {
                    "properties": {
                        "Status": {"select": {"name": new_status}}
                    }
                }
                resp = await client.patch(url, headers=self.headers, json=payload)
                if resp.status_code != 200:
                    return {"success": False, "error": resp.text}
                return {
                    "success": True,
                    "task_id": page_id,
                    "new_status": new_status,
                    "message": f"Task status successfully updated to '{new_status}'."
                }
        except Exception as e:
            logger.exception(f"Failed to update task status: {e}")
            return {"success": False, "error": str(e)}

    async def log_progress(self, task_name_or_id: str, progress_note: str) -> Dict[str, Any]:
        """Appends a timestamped progress note / comment to a task page."""
        if not self.is_configured():
            return {"success": False, "error": "Notion is not configured."}

        page_id = task_name_or_id
        if "-" not in page_id or len(page_id) < 32:
            matched_page = await self.find_task_by_title(task_name_or_id)
            if not matched_page:
                return {"success": False, "error": f"No task found matching '{task_name_or_id}'."}
            page_id = matched_page.get("id")

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        children_payload = {
            "children": [
                {
                    "object": "block",
                    "type": "bulleted_list_item",
                    "bulleted_list_item": {
                        "rich_text": [
                            {"type": "text", "text": {"content": f"[{timestamp}] "}, "annotations": {"bold": True}},
                            {"type": "text", "text": {"content": progress_note}}
                        ]
                    }
                }
            ]
        }
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                url = f"https://api.notion.com/v1/blocks/{page_id}/children"
                resp = await client.patch(url, headers=self.headers, json=children_payload)
                if resp.status_code not in (200, 201):
                    return {"success": False, "error": resp.text}
                return {
                    "success": True,
                    "task_id": page_id,
                    "message": f"Progress update logged successfully: '{progress_note}'"
                }
        except Exception as e:
            logger.exception(f"Failed to log progress: {e}")
            return {"success": False, "error": str(e)}

    async def attach_file_to_task(self, task_name_or_id: str, file_url: str, filename: str = "Attached File") -> Dict[str, Any]:
        """Attaches a media/document file link to a Notion task page."""
        if not self.is_configured():
            return {"success": False, "error": "Notion is not configured."}

        page_id = task_name_or_id
        if "-" not in page_id or len(page_id) < 32:
            matched_page = await self.find_task_by_title(task_name_or_id)
            if not matched_page:
                return {"success": False, "error": f"No task found matching '{task_name_or_id}'."}
            page_id = matched_page.get("id")

        payload = {
            "children": [
                {
                    "object": "block",
                    "type": "bookmark",
                    "bookmark": {
                        "url": file_url,
                        "caption": [{"type": "text", "text": {"content": filename}}]
                    }
                }
            ]
        }
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                url = f"https://api.notion.com/v1/blocks/{page_id}/children"
                resp = await client.patch(url, headers=self.headers, json=payload)
                if resp.status_code not in (200, 201):
                    return {"success": False, "error": resp.text}
                return {
                    "success": True,
                    "task_id": page_id,
                    "file_url": file_url,
                    "message": f"File '{filename}' successfully linked to task."
                }
        except Exception as e:
            logger.exception(f"Failed to attach file: {e}")
            return {"success": False, "error": str(e)}

    async def get_project_summary(self) -> Dict[str, Any]:
        """Generates a high-level summary of project tasks, breakdown by status and priority."""
        if not self.is_configured():
            return {"success": False, "error": "Notion is not configured."}

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                url = f"https://api.notion.com/v1/databases/{self.database_id}/query"
                resp = await client.post(url, headers=self.headers, json={"page_size": 50})
                if resp.status_code != 200:
                    return {"success": False, "error": resp.text}

                results = resp.json().get("results", [])
                summary = {
                    "total_tasks": len(results),
                    "by_status": {},
                    "by_priority": {},
                    "recent_tasks": []
                }

                for page in results:
                    props = page.get("properties", {})
                    title_prop = props.get("Name", {}).get("title", [])
                    title_text = title_prop[0].get("plain_text", "Untitled") if title_prop else "Untitled"

                    status_obj = props.get("Status", {}).get("select") or props.get("Status", {}).get("status") or {}
                    status_val = status_obj.get("name", "Not Started") if status_obj else "Not Started"

                    priority_obj = props.get("Priority", {}).get("select") or {}
                    priority_val = priority_obj.get("name", "Medium") if priority_obj else "Medium"

                    summary["by_status"][status_val] = summary["by_status"].get(status_val, 0) + 1
                    summary["by_priority"][priority_val] = summary["by_priority"].get(priority_val, 0) + 1

                    if len(summary["recent_tasks"]) < 5:
                        summary["recent_tasks"].append({
                            "title": title_text,
                            "status": status_val,
                            "priority": priority_val
                        })

                return {"success": True, "summary": summary}
        except Exception as e:
            logger.exception(f"Failed to get project summary: {e}")
            return {"success": False, "error": str(e)}


notion_tool = NotionPMTool()
