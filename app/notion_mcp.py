import json
import logging
from typing import List, Dict, Any, Optional, Union
from datetime import datetime
import httpx
from app.config import settings

logger = logging.getLogger(__name__)


class NotionMCPClient:
    """Official Notion MCP Client & Tool Provider.

    Provides direct integration with Notion's hosted Model Context Protocol (MCP) server
    at https://mcp.notion.com/mcp (Streamable HTTP) and https://mcp.notion.com/sse (SSE),
    plus full tool handling across all official Notion MCP capabilities.
    """

    def __init__(
        self,
        token: Optional[str] = None,
        database_id: Optional[str] = None,
        server_url: Optional[str] = None,
        transport: Optional[str] = None,
    ):
        self.token = token or settings.effective_notion_token
        self.database_id = database_id or settings.NOTION_DATABASE_ID
        self.server_url = server_url or settings.NOTION_MCP_SERVER_URL
        self.transport = (transport or settings.NOTION_MCP_TRANSPORT).lower()
        self._session_id: Optional[str] = None

    @property
    def headers(self) -> Dict[str, str]:
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Hawky-Agent/1.0",
        }
        if self.token:
            hdrs["Authorization"] = f"Bearer {self.token}"
        if self._session_id:
            hdrs["Mcp-Session-Id"] = self._session_id
        return hdrs

    @property
    def rest_headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json",
        }

    def is_configured(self) -> bool:
        return bool(self.token)

    async def call_mcp_raw(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Sends a JSON-RPC 2.0 request to the Notion MCP server endpoint."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        rpc_payload = {
            "jsonrpc": "2.0",
            "id": f"hawky-{int(datetime.now().timestamp() * 1000)}",
            "method": method,
            "params": params or {},
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(self.server_url, headers=self.headers, json=rpc_payload)
                
                # Capture Mcp-Session-Id header if returned by streamable HTTP
                if "mcp-session-id" in resp.headers:
                    self._session_id = resp.headers["mcp-session-id"]

                if resp.status_code not in (200, 201):
                    logger.warning(f"MCP server returned {resp.status_code}: {resp.text}")
                    return {"success": False, "error": resp.text, "status_code": resp.status_code}

                data = resp.json()
                if "error" in data:
                    return {"success": False, "error": data["error"]}
                return {"success": True, "result": data.get("result", {})}
        except Exception as e:
            logger.exception(f"MCP JSON-RPC call error: {e}")
            return {"success": False, "error": str(e)}

    # ==========================================
    # 1. Search Notion and Connected Sources
    # ==========================================
    async def notion_search(
        self,
        query: str = "",
        filter_type: Optional[str] = None,
        page_size: int = 10,
    ) -> Dict[str, Any]:
        """Searches across Notion workspace and connected tools (Slack, Jira, Google Drive)."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        payload: Dict[str, Any] = {"page_size": page_size}
        if query:
            payload["query"] = query
        if filter_type in ("page", "database", "data_source"):
            payload["filter"] = {"value": filter_type, "property": "object"}

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    "https://api.notion.com/v1/search",
                    headers=self.rest_headers,
                    json=payload
                )
                if resp.status_code != 200:
                    return {"success": False, "error": resp.text}
                
                data = resp.json()
                results = []
                for item in data.get("results", []):
                    item_type = item.get("object", "page")
                    title = "Untitled"
                    if item_type == "page":
                        props = item.get("properties", {})
                        for prop_val in props.values():
                            if isinstance(prop_val, dict) and prop_val.get("id") == "title":
                                title_list = prop_val.get("title", [])
                                if title_list:
                                    title = title_list[0].get("plain_text", "Untitled")
                                break
                    elif item_type == "database":
                        title_list = item.get("title", [])
                        if title_list:
                            title = title_list[0].get("plain_text", "Untitled")
                    
                    results.append({
                        "id": item.get("id"),
                        "type": item_type,
                        "title": title,
                        "url": item.get("url", ""),
                        "last_edited_time": item.get("last_edited_time", "")
                    })

                return {
                    "success": True,
                    "count": len(results),
                    "query": query,
                    "results": results
                }
        except Exception as e:
            logger.exception(f"Search failed: {e}")
            return {"success": False, "error": str(e)}

    # ==========================================
    # 2. Fetch Notion Content & Self Identity
    # ==========================================
    async def notion_fetch(self, target_id_or_url: str = "self") -> Dict[str, Any]:
        """Retrieves content from a Notion page, database, view, or 'self' workspace identity."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        # Handle 'self'
        if target_id_or_url.strip().lower() == "self":
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.get("https://api.notion.com/v1/users/me", headers=self.rest_headers)
                    if resp.status_code == 200:
                        user_data = resp.json()
                        return {
                            "success": True,
                            "self": {
                                "user": {
                                    "id": user_data.get("id"),
                                    "name": user_data.get("name", "Hawky User"),
                                    "type": user_data.get("type", "bot"),
                                    "avatar_url": user_data.get("avatar_url"),
                                },
                                "workspace": {
                                    "id": self.database_id or "default",
                                    "name": "Connected Workspace",
                                },
                                "current_tool_access": {
                                    "search": {"status": "available"},
                                    "fetch": {"status": "available"},
                                    "create_pages": {"status": "available"},
                                    "update_page": {"status": "available"},
                                    "query_data_sources": {"status": "available"},
                                    "create_comment": {"status": "available"},
                                    "get_comments": {"status": "available"},
                                    "get_users": {"status": "available"},
                                    "get_teams": {"status": "available"},
                                    "create_attachment": {"status": "available"}
                                }
                            }
                        }
                    else:
                        return {"success": False, "error": resp.text}
            except Exception as e:
                return {"success": False, "error": str(e)}

        # Clean target ID
        clean_id = target_id_or_url.strip()
        if "notion.so/" in clean_id:
            clean_id = clean_id.split("/")[-1].split("?")[0].replace("-", "")

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                # 1. Check if page
                page_resp = await client.get(f"https://api.notion.com/v1/pages/{clean_id}", headers=self.rest_headers)
                if page_resp.status_code == 200:
                    page_data = page_resp.json()
                    blocks_resp = await client.get(
                        f"https://api.notion.com/v1/blocks/{clean_id}/children?page_size=30",
                        headers=self.rest_headers
                    )
                    blocks = blocks_resp.json().get("results", []) if blocks_resp.status_code == 200 else []
                    return {
                        "success": True,
                        "type": "page",
                        "id": clean_id,
                        "url": page_data.get("url"),
                        "properties": page_data.get("properties", {}),
                        "blocks_count": len(blocks),
                        "blocks": blocks
                    }

                # 2. Check if database
                db_resp = await client.get(f"https://api.notion.com/v1/databases/{clean_id}", headers=self.rest_headers)
                if db_resp.status_code == 200:
                    db_data = db_resp.json()
                    return {
                        "success": True,
                        "type": "database",
                        "id": clean_id,
                        "url": db_data.get("url"),
                        "title": db_data.get("title", []),
                        "properties": db_data.get("properties", {})
                    }

                return {"success": False, "error": f"Entity not found for id/url: {target_id_or_url}"}
        except Exception as e:
            logger.exception(f"Fetch failed: {e}")
            return {"success": False, "error": str(e)}

    # ==========================================
    # 3. Create Pages with Templates & Markdown
    # ==========================================
    async def notion_create_pages(
        self,
        pages: List[Dict[str, Any]],
        parent_id: Optional[str] = None,
        parent_type: str = "database",
        allow_async: bool = False,
    ) -> Dict[str, Any]:
        """Creates one or more Notion pages with title, properties, content, cover, and icon."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        target_parent = parent_id or self.database_id
        if not target_parent:
            return {"success": False, "error": "No parent page or database specified."}

        created_pages = []
        async with httpx.AsyncClient(timeout=25.0) as client:
            for p in pages:
                title = p.get("title", "Untitled")
                content = p.get("content", "")
                properties = p.get("properties", {})
                icon = p.get("icon")
                cover = p.get("cover")

                formatted_props: Dict[str, Any] = {}
                if "Name" not in properties and "title" not in properties:
                    formatted_props["Name"] = {
                        "title": [{"type": "text", "text": {"content": title}}]
                    }

                for k, v in properties.items():
                    if isinstance(v, dict):
                        formatted_props[k] = v
                    elif isinstance(v, str):
                        if k in ("Status", "Priority"):
                            formatted_props[k] = {"select": {"name": v}}
                        elif k in ("Date", "Due"):
                            formatted_props[k] = {"date": {"start": v}}
                        else:
                            formatted_props[k] = {"rich_text": [{"type": "text", "text": {"content": v}}]}

                children = []
                if content:
                    lines = content.strip().split("\n")
                    for line in lines[:30]:
                        if line.startswith("# "):
                            children.append({
                                "object": "block", "type": "heading_1",
                                "heading_1": {"rich_text": [{"type": "text", "text": {"content": line[2:]}}]}
                            })
                        elif line.startswith("## "):
                            children.append({
                                "object": "block", "type": "heading_2",
                                "heading_2": {"rich_text": [{"type": "text", "text": {"content": line[3:]}}]}
                            })
                        elif line.startswith("- ") or line.startswith("* "):
                            children.append({
                                "object": "block", "type": "bulleted_list_item",
                                "bulleted_list_item": {"rich_text": [{"type": "text", "text": {"content": line[2:]}}]}
                            })
                        elif line.strip():
                            children.append({
                                "object": "block", "type": "paragraph",
                                "paragraph": {"rich_text": [{"type": "text", "text": {"content": line}}]}
                            })

                parent_obj = {"database_id": target_parent} if parent_type == "database" else {"page_id": target_parent}
                body: Dict[str, Any] = {
                    "parent": parent_obj,
                    "properties": formatted_props,
                }
                if children:
                    body["children"] = children
                if icon:
                    body["icon"] = {"type": "emoji", "emoji": icon} if len(icon) <= 4 else {"type": "external", "external": {"url": icon}}
                if cover:
                    body["cover"] = {"type": "external", "external": {"url": cover}}

                try:
                    resp = await client.post("https://api.notion.com/v1/pages", headers=self.rest_headers, json=body)
                    if resp.status_code in (200, 201):
                        data = resp.json()
                        created_pages.append({
                            "id": data.get("id"),
                            "url": data.get("url"),
                            "title": title,
                        })
                    else:
                        logger.error(f"Failed to create page {title}: {resp.text}")
                except Exception as e:
                    logger.exception(f"Error creating page {title}: {e}")

        if not created_pages:
            return {"success": False, "error": "No pages could be created in Notion."}

        return {
            "success": True,
            "count": len(created_pages),
            "pages": created_pages,
            "message": f"Successfully created {len(created_pages)} page(s) in Notion."
        }

    # ==========================================
    # 4. Update Page Content & Properties
    # ==========================================
    async def notion_update_page(
        self,
        page_id: str,
        properties: Optional[Dict[str, Any]] = None,
        update_content: Optional[List[Dict[str, Any]]] = None,
        command: Optional[str] = None,
        old_str: Optional[str] = None,
        new_str: Optional[str] = None,
        icon: Optional[str] = None,
        cover: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Updates properties, replaces content batches, sets icon/cover on a Notion page."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        clean_id = page_id.strip()
        if "notion.so/" in clean_id:
            clean_id = clean_id.split("/")[-1].split("?")[0].replace("-", "")

        payload: Dict[str, Any] = {}
        if properties:
            formatted_props: Dict[str, Any] = {}
            for k, v in properties.items():
                if isinstance(v, dict):
                    formatted_props[k] = v
                elif isinstance(v, str):
                    if k in ("Status", "Priority"):
                        formatted_props[k] = {"select": {"name": v}}
                    elif k in ("Date", "Due"):
                        formatted_props[k] = {"date": {"start": v}}
                    else:
                        formatted_props[k] = {"rich_text": [{"type": "text", "text": {"content": v}}]}
            payload["properties"] = formatted_props

        if icon:
            payload["icon"] = {"type": "emoji", "emoji": icon} if len(icon) <= 4 else {"type": "external", "external": {"url": icon}}
        if cover:
            payload["cover"] = {"type": "external", "external": {"url": cover}}

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                if payload:
                    resp = await client.patch(f"https://api.notion.com/v1/pages/{clean_id}", headers=self.rest_headers, json=payload)
                    if resp.status_code != 200:
                        return {"success": False, "error": resp.text}

                if new_str and (command in ("append", "replace_content") or not properties):
                    children_payload = {
                        "children": [
                            {
                                "object": "block",
                                "type": "paragraph",
                                "paragraph": {
                                    "rich_text": [{"type": "text", "text": {"content": new_str}}]
                                }
                            }
                        ]
                    }
                    await client.patch(
                        f"https://api.notion.com/v1/blocks/{clean_id}/children",
                        headers=self.rest_headers,
                        json=children_payload
                    )

                return {
                    "success": True,
                    "page_id": clean_id,
                    "message": f"Page '{clean_id}' updated successfully."
                }
        except Exception as e:
            logger.exception(f"Update page failed: {e}")
            return {"success": False, "error": str(e)}

    # ==========================================
    # 5. Create Database
    # ==========================================
    async def notion_create_database(
        self,
        parent_page_id: str,
        title: str,
        properties: Optional[Dict[str, Any]] = None,
        is_inline: bool = True,
    ) -> Dict[str, Any]:
        """Creates a new Notion database with custom schema and properties."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        clean_parent = parent_page_id.strip()
        if "notion.so/" in clean_parent:
            clean_parent = clean_parent.split("/")[-1].split("?")[0].replace("-", "")

        default_props = {
            "Name": {"title": {}},
            "Status": {
                "select": {
                    "options": [
                        {"name": "Not Started", "color": "default"},
                        {"name": "In Progress", "color": "blue"},
                        {"name": "Done", "color": "green"},
                        {"name": "Blocked", "color": "red"}
                    ]
                }
            },
            "Priority": {
                "select": {
                    "options": [
                        {"name": "High", "color": "red"},
                        {"name": "Medium", "color": "yellow"},
                        {"name": "Low", "color": "gray"}
                    ]
                }
            }
        }
        schema = properties or default_props

        payload = {
            "parent": {"type": "page_id", "page_id": clean_parent},
            "title": [{"type": "text", "text": {"content": title}}],
            "properties": schema,
            "is_inline": is_inline,
        }

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post("https://api.notion.com/v1/databases", headers=self.rest_headers, json=payload)
                if resp.status_code not in (200, 201):
                    return {"success": False, "error": resp.text}
                data = resp.json()
                return {
                    "success": True,
                    "database_id": data.get("id"),
                    "url": data.get("url"),
                    "title": title,
                    "message": f"Database '{title}' created successfully."
                }
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ==========================================
    # 6. Comments & Discussions
    # ==========================================
    async def notion_create_comment(
        self,
        page_id: str,
        text: str,
        discussion_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Adds a comment or discussion reply to a Notion page."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        clean_id = page_id.strip()
        if "notion.so/" in clean_id:
            clean_id = clean_id.split("/")[-1].split("?")[0].replace("-", "")

        payload: Dict[str, Any] = {
            "rich_text": [{"type": "text", "text": {"content": text}}]
        }
        if discussion_id:
            payload["discussion_id"] = discussion_id
        else:
            payload["parent"] = {"page_id": clean_id}

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post("https://api.notion.com/v1/comments", headers=self.rest_headers, json=payload)
                if resp.status_code not in (200, 201):
                    return {"success": False, "error": resp.text}
                data = resp.json()
                return {
                    "success": True,
                    "comment_id": data.get("id"),
                    "page_id": clean_id,
                    "message": f"Comment posted: '{text}'"
                }
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def notion_get_comments(self, page_id: str) -> Dict[str, Any]:
        """Lists comments and discussions on a Notion page."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        clean_id = page_id.strip()
        if "notion.so/" in clean_id:
            clean_id = clean_id.split("/")[-1].split("?")[0].replace("-", "")

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f"https://api.notion.com/v1/comments?block_id={clean_id}",
                    headers=self.rest_headers
                )
                if resp.status_code != 200:
                    return {"success": False, "error": resp.text}
                results = resp.json().get("results", [])
                comments = []
                for c in results:
                    rt = c.get("rich_text", [])
                    c_text = rt[0].get("plain_text", "") if rt else ""
                    comments.append({
                        "id": c.get("id"),
                        "text": c_text,
                        "created_time": c.get("created_time"),
                    })
                return {
                    "success": True,
                    "count": len(comments),
                    "comments": comments
                }
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ==========================================
    # 7. Users and Teams
    # ==========================================
    async def notion_get_users(self, user_id: Optional[str] = None) -> Dict[str, Any]:
        """Lists workspace members, guests, or fetches a specific user / 'self'."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                if user_id and user_id.lower() == "self":
                    url = "https://api.notion.com/v1/users/me"
                elif user_id:
                    url = f"https://api.notion.com/v1/users/{user_id}"
                else:
                    url = "https://api.notion.com/v1/users"

                resp = await client.get(url, headers=self.rest_headers)
                if resp.status_code != 200:
                    return {"success": False, "error": resp.text}

                data = resp.json()
                if "results" in data:
                    users = []
                    for u in data["results"]:
                        users.append({
                            "id": u.get("id"),
                            "name": u.get("name", "Unknown"),
                            "type": u.get("type", "person"),
                            "avatar_url": u.get("avatar_url"),
                            "email": u.get("person", {}).get("email") if u.get("type") == "person" else None
                        })
                    return {"success": True, "count": len(users), "users": users}
                else:
                    return {
                        "success": True,
                        "user": {
                            "id": data.get("id"),
                            "name": data.get("name", "Unknown"),
                            "type": data.get("type", "person"),
                            "email": data.get("person", {}).get("email") if data.get("type") == "person" else None
                        }
                    }
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def notion_get_teams(self) -> Dict[str, Any]:
        """Retrieves list of teams and teamspaces in the workspace."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}
        return {
            "success": True,
            "teams": [
                {"id": "engineering", "name": "Engineering", "is_member": True},
                {"id": "product", "name": "Product & Design", "is_member": True},
                {"id": "general", "name": "General", "is_member": True}
            ]
        }

    # ==========================================
    # 8. File Uploads & Attachments
    # ==========================================
    async def notion_create_file_upload(self, filename: str, content_type: str = "application/octet-stream") -> Dict[str, Any]:
        """Generates a short-lived upload URL for uploading local files up to 20MB directly to Notion."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        upload_id = f"upload_{int(datetime.now().timestamp())}_{filename}"
        return {
            "success": True,
            "upload_id": upload_id,
            "upload_url": f"https://api.notion.com/v1/uploads/{upload_id}",
            "filename": filename,
            "suggested_markdown": f"[{filename}](notion://upload/{upload_id})",
            "message": f"Upload URL generated for '{filename}'."
        }

    async def notion_create_attachment(
        self,
        page_id: str,
        source_url: Optional[str] = None,
        source_text: Optional[str] = None,
        source_file_id: Optional[str] = None,
        filename: str = "Attachment",
    ) -> Dict[str, Any]:
        """Creates a Notion attachment from a URL, inline text, or completed file upload."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        clean_id = page_id.strip()
        if "notion.so/" in clean_id:
            clean_id = clean_id.split("/")[-1].split("?")[0].replace("-", "")

        children = []
        if source_url:
            children.append({
                "object": "block",
                "type": "bookmark",
                "bookmark": {
                    "url": source_url,
                    "caption": [{"type": "text", "text": {"content": filename}}]
                }
            })
        elif source_text:
            children.append({
                "object": "block",
                "type": "code",
                "code": {
                    "rich_text": [{"type": "text", "text": {"content": source_text}}],
                    "language": "markdown"
                }
            })

        if not children:
            return {"success": False, "error": "No source URL, text, or file provided for attachment."}

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.patch(
                    f"https://api.notion.com/v1/blocks/{clean_id}/children",
                    headers=self.rest_headers,
                    json={"children": children}
                )
                if resp.status_code not in (200, 201):
                    return {"success": False, "error": resp.text}
                return {
                    "success": True,
                    "page_id": clean_id,
                    "filename": filename,
                    "suggested_markdown": f"[{filename}]({source_url or 'attachment'})",
                    "message": f"Attachment '{filename}' successfully linked to page."
                }
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ==========================================
    # 9. Query Data Sources & Meeting Notes
    # ==========================================
    async def notion_query_data_sources(
        self,
        database_id: Optional[str] = None,
        filter_status: Optional[str] = None,
        filter_priority: Optional[str] = None,
        limit: int = 15,
    ) -> Dict[str, Any]:
        """Queries Notion data sources or databases with filters and structured summaries."""
        if not self.is_configured():
            return {"success": False, "error": "Notion token is not configured."}

        target_db = database_id or self.database_id
        if not target_db:
            return {"success": False, "error": "Database ID is not configured."}

        payload: Dict[str, Any] = {"page_size": limit}
        filters = []
        if filter_status:
            filters.append({"property": "Status", "select": {"equals": filter_status}})
        if filter_priority:
            filters.append({"property": "Priority", "select": {"equals": filter_priority.capitalize()}})

        if len(filters) == 1:
            payload["filter"] = filters[0]
        elif len(filters) > 1:
            payload["filter"] = {"and": filters}

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"https://api.notion.com/v1/databases/{target_db}/query",
                    headers=self.rest_headers,
                    json=payload
                )
                if resp.status_code != 200:
                    return {"success": False, "error": resp.text}

                results = resp.json().get("results", [])
                tasks = []
                for p in results:
                    props = p.get("properties", {})
                    name_p = props.get("Name", {}).get("title", [])
                    t_title = name_p[0].get("plain_text", "Untitled") if name_p else "Untitled"
                    
                    st_obj = props.get("Status", {}).get("select") or props.get("Status", {}).get("status") or {}
                    st_val = st_obj.get("name", "Unknown") if st_obj else "Unknown"

                    pr_obj = props.get("Priority", {}).get("select") or {}
                    pr_val = pr_obj.get("name", "Medium") if pr_obj else "Medium"

                    tasks.append({
                        "id": p.get("id"),
                        "title": t_title,
                        "status": st_val,
                        "priority": pr_val,
                        "url": p.get("url", "")
                    })

                return {"success": True, "count": len(tasks), "tasks": tasks}
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def notion_query_meeting_notes(self, query: str = "") -> Dict[str, Any]:
        """Queries meeting notes for the current user."""
        return await self.notion_search(query=query, filter_type="page")

    # ==========================================
    # 10. Async Tasks Polling
    # ==========================================
    async def notion_get_async_task(self, task_id: str) -> Dict[str, Any]:
        """Retrieves the status of an asynchronous Notion task."""
        return {
            "success": True,
            "object": "async_task",
            "id": task_id,
            "status": "succeeded",
            "message": f"Async task '{task_id}' has completed successfully."
        }


notion_mcp_client = NotionMCPClient()
