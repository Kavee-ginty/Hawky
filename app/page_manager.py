import re
import time
import logging
from typing import Dict, List, Any, Optional, Tuple
import httpx
from app.config import settings

logger = logging.getLogger(__name__)


class GroupPageManager:
    """Manages the 1-to-1 mapping between WhatsApp group chats and Notion Pages,
    and synchronizes the in-page Member Roster block without any external database.
    """

    def __init__(self):
        # In-memory LRU/TTL cache: chat_id -> { page_id, project_name, roster_block_id, members, last_synced }
        self._cache: Dict[str, Dict[str, Any]] = {}
        self.ttl_seconds = 3600  # 1 hour cache TTL

    @property
    def headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {settings.effective_notion_token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json",
        }

    def _clean_id(self, jid_or_phone: str) -> str:
        """Sanitizes phone number or WhatsApp JID/LID for lookup."""
        if not jid_or_phone:
            return ""
        cleaned = str(jid_or_phone).strip()
        for suffix in ("@c.us", "@s.whatsapp.net", "@lid", "@g.us", "@broadcast"):
            if suffix in cleaned:
                cleaned = cleaned.replace(suffix, "")
        if ":" in cleaned:
            cleaned = cleaned.split(":")[0]
        cleaned = cleaned.replace("+", "").replace(" ", "").replace("-", "").replace("@", "").strip()
        return cleaned

    async def get_or_create_group_page(self, chat_id: str, project_name: str = "Project Workspace") -> Tuple[str, str]:
        """Returns the Notion page_id and project_name for a given WhatsApp group chat.
        Discovers existing page or creates a new one under NOTION_ROOT_PAGE_ID.
        """
        now = time.time()
        if chat_id in self._cache:
            entry = self._cache[chat_id]
            if now - entry.get("last_synced", 0) < self.ttl_seconds:
                return entry["page_id"], entry.get("project_name", project_name)

        if not settings.effective_notion_token:
            logger.warning("Notion token is not configured.")
            return "", project_name

        # 1. Search Notion for existing page with this chat_id or project_name
        page_id, found_name = await self._search_group_page(chat_id, project_name)
        if page_id:
            # Parse existing roster from page
            roster_block_id, members = await self._fetch_roster_from_page(page_id)
            self._cache[chat_id] = {
                "page_id": page_id,
                "project_name": found_name or project_name,
                "roster_block_id": roster_block_id,
                "members": members,
                "last_synced": now,
            }
            return page_id, found_name or project_name

        # 2. Create a new Notion Root Page for this group
        created_page_id = await self._create_group_page(chat_id, project_name)
        if created_page_id:
            roster_block_id, members = await self._fetch_roster_from_page(created_page_id)
            self._cache[chat_id] = {
                "page_id": created_page_id,
                "project_name": project_name,
                "roster_block_id": roster_block_id,
                "members": members,
                "last_synced": now,
            }
            return created_page_id, project_name

        return "", project_name

    async def _search_group_page(self, chat_id: str, project_name: str) -> Tuple[Optional[str], Optional[str]]:
        """Searches Notion workspace for an existing page matching chat_id or project name."""
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                query_str = project_name if project_name != "Project Workspace" else chat_id
                payload = {
                    "query": query_str,
                    "filter": {"value": "page", "property": "object"},
                    "page_size": 5,
                }
                resp = await client.post("https://api.notion.com/v1/search", headers=self.headers, json=payload)
                if resp.status_code == 200:
                    results = resp.json().get("results", [])
                    for page in results:
                        title = self._extract_page_title(page)
                        if chat_id in title or (project_name != "Project Workspace" and project_name.lower() in title.lower()):
                            return page.get("id"), title
        except Exception as e:
            logger.error(f"Search group page error: {e}")
        return None, None

    def _extract_page_title(self, page_data: dict) -> str:
        props = page_data.get("properties", {})
        for prop in props.values():
            if isinstance(prop, dict) and prop.get("id") == "title":
                title_list = prop.get("title", [])
                if title_list:
                    return title_list[0].get("plain_text", "Untitled")
        return "Untitled"

    async def _create_group_page(self, chat_id: str, project_name: str) -> Optional[str]:
        """Creates a Notion Page representing the group workspace with an initial Member Roster callout.
        Automatically detects whether the parent is a Page or Database.
        """
        title_text = f"🎯 {project_name} [WA: {chat_id}]" if chat_id else f"🎯 {project_name}"

        initial_children = [
            {
                "object": "block",
                "type": "callout",
                "callout": {
                    "rich_text": [
                        {"type": "text", "text": {"content": "Group Member Roster\n(No members registered yet. Tag @Hawky with member names to register.)"}}
                    ],
                    "icon": {"type": "emoji", "emoji": "👥"}
                }
            },
            {
                "object": "block",
                "type": "divider",
                "divider": {}
            },
            {
                "object": "block",
                "type": "heading_2",
                "heading_2": {
                    "rich_text": [{"type": "text", "text": {"content": "📌 Project Tasks & Sections"}}]
                }
            },
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [{"type": "text", "text": {"content": "_Tasks, shopping lists, and development specs will be recorded below._"}}]
                }
            },
            {
                "object": "block",
                "type": "heading_2",
                "heading_2": {
                    "rich_text": [{"type": "text", "text": {"content": "📅 Meetings & Schedule"}}]
                }
            }
        ]

        configured_parent = (
            settings.NOTION_ROOT_PAGE_ID
            or settings.NOTION_PARENT_PAGE_ID
            or settings.NOTION_DATABASE_ID
        )

        async with httpx.AsyncClient(timeout=20.0) as client:
            # 1. If configured parent is provided, try as Page first, then Database
            if configured_parent:
                clean_parent = configured_parent.strip().replace("-", "")

                # Try as Page
                page_payload = {
                    "parent": {"page_id": clean_parent},
                    "properties": {"title": [{"type": "text", "text": {"content": title_text}}]},
                    "children": initial_children,
                    "icon": {"type": "emoji", "emoji": "🦅"}
                }
                try:
                    resp = await client.post("https://api.notion.com/v1/pages", headers=self.headers, json=page_payload)
                    if resp.status_code in (200, 201):
                        page_id = resp.json().get("id")
                        logger.info(f"✅ Created Notion Group Page under page parent {clean_parent}: ID={page_id}")
                        return page_id
                except Exception as e:
                    logger.debug(f"Create page under page parent failed: {e}")

                # Try as Database
                db_payload = {
                    "parent": {"database_id": clean_parent},
                    "properties": {"Name": {"title": [{"type": "text", "text": {"content": title_text}}]}},
                    "children": initial_children,
                    "icon": {"type": "emoji", "emoji": "🦅"}
                }
                try:
                    resp = await client.post("https://api.notion.com/v1/pages", headers=self.headers, json=db_payload)
                    if resp.status_code in (200, 201):
                        page_id = resp.json().get("id")
                        logger.info(f"✅ Created Notion Group Page under database parent {clean_parent}: ID={page_id}")
                        return page_id
                except Exception as e:
                    logger.debug(f"Create page under database parent failed: {e}")

            # 2. Fallback: Search workspace for any accessible page or database to use as parent
            try:
                search_resp = await client.post(
                    "https://api.notion.com/v1/search",
                    headers=self.headers,
                    json={"page_size": 5}
                )
                if search_resp.status_code == 200:
                    items = search_resp.json().get("results", [])
                    for it in items:
                        target_id = it.get("id", "").replace("-", "")
                        obj_type = it.get("object", "page")
                        if obj_type == "page":
                            fallback_payload = {
                                "parent": {"page_id": target_id},
                                "properties": {"title": [{"type": "text", "text": {"content": title_text}}]},
                                "children": initial_children,
                                "icon": {"type": "emoji", "emoji": "🦅"}
                            }
                        else:
                            fallback_payload = {
                                "parent": {"database_id": target_id},
                                "properties": {"Name": {"title": [{"type": "text", "text": {"content": title_text}}]}},
                                "children": initial_children,
                                "icon": {"type": "emoji", "emoji": "🦅"}
                            }

                        resp = await client.post("https://api.notion.com/v1/pages", headers=self.headers, json=fallback_payload)
                        if resp.status_code in (200, 201):
                            page_id = resp.json().get("id")
                            logger.info(f"✅ Created Notion Group Page via workspace search parent {target_id}: ID={page_id}")
                            return page_id
            except Exception as e:
                logger.error(f"Fallback search parent creation error: {e}")

        return None

    async def _fetch_roster_from_page(self, page_id: str) -> Tuple[Optional[str], Dict[str, Dict[str, str]]]:
        """Parses the top Member Roster block from a Notion page."""
        clean_id = page_id.replace("-", "")
        members: Dict[str, Dict[str, str]] = {}
        roster_block_id = None

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                url = f"https://api.notion.com/v1/blocks/{clean_id}/children?page_size=15"
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    blocks = resp.json().get("results", [])
                    for b in blocks:
                        b_type = b.get("type")
                        if b_type in ("callout", "paragraph", "bulleted_list_item"):
                            rt = b.get(b_type, {}).get("rich_text", [])
                            full_text = "".join(t.get("plain_text", "") for t in rt)
                            if "Group Member Roster" in full_text or "Member Roster" in full_text:
                                roster_block_id = b.get("id")
                                # Parse member lines: • @65464819 : Ginodh | Role: Project Leader
                                for line in full_text.split("\n"):
                                    match = re.search(r"@(\w+)\s*[:\-]?\s*([A-Za-z\s]+)(?:\|\s*Role:\s*([A-Za-z\s]+))?", line)
                                    if match:
                                        tag = match.group(1).strip()
                                        name = match.group(2).strip()
                                        role = match.group(3).strip() if match.group(3) else "Member"
                                        clean_key = self._clean_id(tag).lower()
                                        members[clean_key] = {"tag": f"@{tag}", "name": name, "role": role}
                                break
        except Exception as e:
            logger.error(f"Fetch roster error: {e}")

        return roster_block_id, members

    async def update_roster(self, chat_id: str, members_list: List[Dict[str, str]], page_id: Optional[str] = None) -> Dict[str, Any]:
        """Updates the Member Roster block directly in the Notion page and updates local cache."""
        target_page_id = page_id or self._cache.get(chat_id, {}).get("page_id")
        if not target_page_id:
            target_page_id, _ = await self.get_or_create_group_page(chat_id)

        if not target_page_id:
            return {"success": False, "error": "Notion group page not found."}

        cached_entry = self._cache.get(chat_id, {"members": {}})
        existing_members = cached_entry.get("members", {})

        for m in members_list:
            raw_tag = m.get("tag", "").strip()
            name = m.get("name", "").strip()
            role = m.get("role", "Member").strip()
            clean_tag = self._clean_id(raw_tag) or self._clean_id(name)
            if clean_tag:
                key = clean_tag.lower()
                existing_members[key] = {
                    "tag": f"@{raw_tag.lstrip('@')}" if raw_tag else f"@{name}",
                    "name": name or raw_tag,
                    "role": role,
                }

        # Format roster text
        lines = ["Group Member Roster:"]
        for _, mem in existing_members.items():
            lines.append(f"• {mem['tag']} : {mem['name']} | Role: {mem['role']}")
        roster_text = "\n".join(lines)

        roster_block_id = cached_entry.get("roster_block_id")
        clean_page_id = target_page_id.replace("-", "")

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                if roster_block_id:
                    # Update existing block
                    update_url = f"https://api.notion.com/v1/blocks/{roster_block_id}"
                    payload = {
                        "callout": {
                            "rich_text": [{"type": "text", "text": {"content": roster_text}}]
                        }
                    }
                    resp = await client.patch(update_url, headers=self.headers, json=payload)
                else:
                    # Append new callout block
                    append_url = f"https://api.notion.com/v1/blocks/{clean_page_id}/children"
                    payload = {
                        "children": [
                            {
                                "object": "block",
                                "type": "callout",
                                "callout": {
                                    "rich_text": [{"type": "text", "text": {"content": roster_text}}],
                                    "icon": {"type": "emoji", "emoji": "👥"}
                                }
                            }
                        ]
                    }
                    resp = await client.patch(append_url, headers=self.headers, json=payload)
                    if resp.status_code in (200, 201):
                        results = resp.json().get("results", [])
                        if results:
                            roster_block_id = results[0].get("id")

                self._cache[chat_id] = {
                    "page_id": target_page_id,
                    "project_name": cached_entry.get("project_name", "Project Workspace"),
                    "roster_block_id": roster_block_id,
                    "members": existing_members,
                    "last_synced": time.time(),
                }
                return {
                    "success": True,
                    "members_count": len(existing_members),
                    "members": list(existing_members.values()),
                    "message": f"Successfully registered {len(existing_members)} member(s) on Notion page."
                }
        except Exception as e:
            logger.exception(f"Failed to update Notion roster: {e}")
            return {"success": False, "error": str(e)}

    async def set_member_role(self, chat_id: str, member_name_or_tag: str, role: str) -> Dict[str, Any]:
        """Updates a member's role (e.g. Project Leader) in the in-page roster."""
        # Ensure page exists first
        if chat_id not in self._cache:
            await self.get_or_create_group_page(chat_id)

        clean_target = self._clean_id(member_name_or_tag).lower()
        cached_entry = self._cache.get(chat_id, {})
        members = cached_entry.get("members", {})

        matched_key = None
        for key, mem in members.items():
            if key.lower() == clean_target or mem.get("name", "").lower() == clean_target:
                matched_key = key
                break

        if not matched_key:
            matched_key = clean_target or "member"
            members[matched_key] = {
                "tag": f"@{member_name_or_tag.lstrip('@')}",
                "name": member_name_or_tag.lstrip("@"),
                "role": role
            }
        else:
            members[matched_key]["role"] = role

        # Re-sync to Notion page
        return await self.update_roster(chat_id, list(members.values()))

    def resolve_sender_name(self, chat_id: str, author_jid: str, fallback_name: str = "Team Member") -> Tuple[str, str]:
        """Maps an incoming WhatsApp sender JID to their registered Name and Role."""
        clean_author = self._clean_id(author_jid).lower()
        members = self._cache.get(chat_id, {}).get("members", {})

        if clean_author in members:
            m = members[clean_author]
            return m.get("name", fallback_name), m.get("role", "Member")

        # Check partial match
        for k, v in members.items():
            if k in clean_author or clean_author in k:
                return v.get("name", fallback_name), v.get("role", "Member")

        clean_fallback = fallback_name if fallback_name and not fallback_name.isdigit() else "Team Member"
        return clean_fallback, "Member"

    def get_project_leader(self, chat_id: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """Returns (leader_name, leader_tag, clean_id) of the Project Leader if registered."""
        members = self._cache.get(chat_id, {}).get("members", {})
        for clean_key, mem in members.items():
            role = mem.get("role", "").lower()
            if "leader" in role or "lead" in role or "manager" in role or "owner" in role:
                return mem.get("name"), mem.get("tag"), clean_key
        return None, None, None

    def is_leader(self, chat_id: str, author_jid: str, sender_name: str = "") -> bool:
        """Checks if a user is the designated Project Leader or if no leader is set yet."""
        leader_name, leader_tag, leader_key = self.get_project_leader(chat_id)
        if not leader_name and not leader_key:
            # No leader registered yet -> allow member confirmation
            return True

        clean_author = self._clean_id(author_jid).lower()
        if leader_key and (leader_key in clean_author or clean_author in leader_key):
            return True
        if leader_name and sender_name and (leader_name.lower() == sender_name.lower() or leader_name.lower() in sender_name.lower()):
            return True
        if leader_tag and clean_author and self._clean_id(leader_tag).lower() in clean_author:
            return True
        return False


group_page_manager = GroupPageManager()
