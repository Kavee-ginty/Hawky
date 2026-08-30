import json
import logging
from typing import List, Dict, Any, Optional, Tuple
import httpx
from app.config import settings
from app.notion_tool import notion_tool
from app.notion_mcp import notion_mcp_client
from app.classifier import intent_classifier, IntentType, IntentResult

logger = logging.getLogger(__name__)

# System instructions for the Project Management Agent
SYSTEM_PROMPT = """You are Hawky, an autonomous Project Management assistant active in a WhatsApp project group.
You help the team track progress, manage tasks, search workspace docs, create database views, upload files, and collaborate via Notion.

Formatting Guidelines for WhatsApp:
- Use WhatsApp markdown: *bold* for emphasis, _italic_ for notes, `code` for IDs/tags.
- Use clear bullet points and emojis (e.g. 📌, ✅, ⏳, 🚨, 📁, 🔍, 👥).
- Be concise, direct, and action-oriented. No unnecessary filler.
"""

TOOLS_DEFINITIONS = [
    # 1. Core PM Tools
    {
        "type": "function",
        "function": {
            "name": "create_task",
            "description": "Create a new project task in the Notion database.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short, clear title of the task"},
                    "description": {"type": "string", "description": "Optional details or specs"},
                    "priority": {"type": "string", "enum": ["High", "Medium", "Low"], "description": "Task priority level"},
                    "status": {"type": "string", "enum": ["Not Started", "In Progress", "Done", "Blocked"], "description": "Initial status (default: 'Not Started')"},
                    "due_date": {"type": "string", "description": "Optional ISO date string, e.g. YYYY-MM-DD"}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "query_tasks",
            "description": "Query or list project tasks from Notion, optionally filtered by status or priority.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "description": "Filter by status: 'Not Started', 'In Progress', 'Done', 'Blocked'"},
                    "priority": {"type": "string", "description": "Filter by priority: 'High', 'Medium', 'Low'"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_task_status",
            "description": "Update the status of an existing task (e.g. mark done, start work, or flag blocked).",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name_or_id": {"type": "string", "description": "The title or page ID of the task to update"},
                    "new_status": {"type": "string", "enum": ["Not Started", "In Progress", "Done", "Blocked"], "description": "The new status value"}
                },
                "required": ["task_name_or_id", "new_status"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "log_progress",
            "description": "Append a progress update, note, or blocker comment to a task card.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name_or_id": {"type": "string", "description": "The title or page ID of the task"},
                    "progress_note": {"type": "string", "description": "The progress note or work completed"}
                },
                "required": ["task_name_or_id", "progress_note"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "attach_file_to_task",
            "description": "Link a file or media URL to a project task in Notion.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name_or_id": {"type": "string", "description": "The title or page ID of the task"},
                    "file_url": {"type": "string", "description": "The URL of the file to attach"},
                    "filename": {"type": "string", "description": "Human readable name of the file"}
                },
                "required": ["task_name_or_id", "file_url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_project_summary",
            "description": "Get an overview breakdown of total tasks, completion status, and active priorities.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },

    # 2. Notion MCP Tools
    {
        "type": "function",
        "function": {
            "name": "notion_search",
            "description": "Search across Notion workspace and connected sources (Slack, Google Drive, Jira).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The search query string"},
                    "filter_type": {"type": "string", "enum": ["page", "database", "data_source"], "description": "Optional filter by entity type"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_fetch",
            "description": "Retrieve content and properties from a Notion page, database, or 'self' for connected workspace and user info.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_id_or_url": {"type": "string", "description": "Page/Database URL, UUID, or 'self'"}
                },
                "required": ["target_id_or_url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_create_pages",
            "description": "Create one or more Notion pages with title, markdown content, properties, and icon.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pages": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "description": "Page title"},
                                "content": {"type": "string", "description": "Markdown body content"},
                                "icon": {"type": "string", "description": "Emoji icon e.g. 🚀"}
                            },
                            "required": ["title"]
                        },
                        "description": "List of pages to create"
                    },
                    "parent_id": {"type": "string", "description": "Optional parent page or database ID"}
                },
                "required": ["pages"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_update_page",
            "description": "Update a Notion page's properties, append markdown content, or change icon.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {"type": "string", "description": "Target page ID or URL"},
                    "new_str": {"type": "string", "description": "New content text to append or replace"},
                    "icon": {"type": "string", "description": "Emoji icon"}
                },
                "required": ["page_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_create_database",
            "description": "Create a new Notion database with custom schema under a parent page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "parent_page_id": {"type": "string", "description": "Parent page ID or URL"},
                    "title": {"type": "string", "description": "Title of the database"}
                },
                "required": ["parent_page_id", "title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_query_data_sources",
            "description": "Query Notion data sources / databases with status or priority filters.",
            "parameters": {
                "type": "object",
                "properties": {
                    "database_id": {"type": "string", "description": "Optional database ID"},
                    "filter_status": {"type": "string", "description": "Status filter"},
                    "filter_priority": {"type": "string", "description": "Priority filter"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_create_comment",
            "description": "Add a comment or discussion note to a Notion page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {"type": "string", "description": "The page ID to comment on"},
                    "text": {"type": "string", "description": "Comment text"}
                },
                "required": ["page_id", "text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_get_comments",
            "description": "List all comments and discussions on a Notion page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {"type": "string", "description": "The page ID"}
                },
                "required": ["page_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_get_users",
            "description": "List workspace users, members, or get current user with 'self'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string", "description": "Optional user ID or 'self'"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_get_teams",
            "description": "List all teams and teamspaces in the connected Notion workspace.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_create_file_upload",
            "description": "Generate a short-lived direct file upload URL for local files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Filename including extension"}
                },
                "required": ["filename"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_create_attachment",
            "description": "Attach a URL, file, or text block to a Notion page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {"type": "string", "description": "Target page ID"},
                    "source_url": {"type": "string", "description": "URL to attach"},
                    "filename": {"type": "string", "description": "Label for the attachment"}
                },
                "required": ["page_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_query_meeting_notes",
            "description": "Query meeting notes from the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keywords to search in meeting notes"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_get_async_task",
            "description": "Poll the status of an asynchronous background Notion task.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string", "description": "Async task ID"}
                },
                "required": ["task_id"]
            }
        }
    }
]

# Map intent to allowed tool subset
TOOL_SCOPES: Dict[IntentType, List[str]] = {
    IntentType.TASK_MANAGEMENT: [
        "create_task", "query_tasks", "update_task_status", "log_progress"
    ],
    IntentType.WORKSPACE_SEARCH: [
        "notion_search", "notion_fetch", "notion_query_meeting_notes"
    ],
    IntentType.PROJECT_REPORTING: [
        "get_project_summary", "notion_query_data_sources", "query_tasks"
    ],
    IntentType.COLLABORATION: [
        "notion_create_comment", "notion_get_comments", "notion_get_users", "notion_get_teams"
    ],
    IntentType.DATABASE_ADMIN: [
        "notion_create_database", "notion_create_pages", "notion_update_page"
    ],
    IntentType.FILE_ATTACHMENT: [
        "attach_file_to_task", "notion_create_file_upload", "notion_create_attachment"
    ],
    IntentType.CONVERSATIONAL_HELP: [],
    IntentType.GENERAL_REASONING: [
        t["function"]["name"] for t in TOOLS_DEFINITIONS
    ],
}


def get_help_menu() -> str:
    """Provides a fast, beautifully formatted WhatsApp help guide."""
    return (
        "🦅 *Hawky — WhatsApp Project Assistant*\n\n"
        "Here are common ways to interact with me in this group:\n\n"
        "📋 *Task Management:*\n"
        "• `@Hawky create task: Mobile login flow, high priority`\n"
        "• `@Hawky what tasks are currently in progress?`\n"
        "• `@Hawky mark 'Mobile login flow' as Done`\n"
        "• `@Hawky log progress on 'Auth': JWT done`\n\n"
        "🔍 *Notion & Workspace Search:*\n"
        "• `@Hawky search docs for 'onboarding'`\n"
        "• `@Hawky fetch page <URL or UUID>`\n\n"
        "📊 *Reports & Standup:*\n"
        "• `@Hawky project summary`\n"
        "• `@Hawky standup report`\n\n"
        "👥 *Team & Comments:*\n"
        "• `@Hawky list team members`\n"
        "• `@Hawky add comment to sprint page: 'Meeting at 2pm'`\n\n"
        "📁 *Files & Media:*\n"
        "• Tag or send a file: `@Hawky attach to task 'Design'`"
    )


def get_scoped_tools(intent: IntentType) -> List[Dict[str, Any]]:
    """Returns the subset of TOOLS_DEFINITIONS applicable to the given intent."""
    allowed_names = set(TOOL_SCOPES.get(intent, TOOL_SCOPES[IntentType.GENERAL_REASONING]))
    if not allowed_names:
        return []
    return [t for t in TOOLS_DEFINITIONS if t["function"]["name"] in allowed_names]


async def execute_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatches tool calls across Core PM and Notion MCP tools."""
    logger.info(f"Executing tool: {name} with args: {args}")
    clean_name = name.replace("-", "_").lower()

    # Core PM Tools
    if clean_name == "create_task":
        return await notion_tool.create_task(
            title=args.get("title", "Untitled"),
            description=args.get("description", ""),
            priority=args.get("priority", "Medium"),
            status=args.get("status", "Not Started"),
            due_date=args.get("due_date"),
        )
    elif clean_name == "query_tasks":
        return await notion_tool.query_tasks(
            status=args.get("status"),
            priority=args.get("priority"),
        )
    elif clean_name == "update_task_status":
        return await notion_tool.update_task_status(
            task_name_or_id=args.get("task_name_or_id", ""),
            new_status=args.get("new_status", "Done"),
        )
    elif clean_name == "log_progress":
        return await notion_tool.log_progress(
            task_name_or_id=args.get("task_name_or_id", ""),
            progress_note=args.get("progress_note", ""),
        )
    elif clean_name == "attach_file_to_task":
        return await notion_tool.attach_file_to_task(
            task_name_or_id=args.get("task_name_or_id", ""),
            file_url=args.get("file_url", ""),
            filename=args.get("filename", "Attachment"),
        )
    elif clean_name == "get_project_summary":
        return await notion_tool.get_project_summary()

    # Notion MCP Tools
    elif clean_name in ("notion_search", "search"):
        return await notion_mcp_client.notion_search(
            query=args.get("query", ""),
            filter_type=args.get("filter_type"),
        )
    elif clean_name in ("notion_fetch", "fetch"):
        target = args.get("target_id_or_url") or args.get("id") or args.get("url") or "self"
        return await notion_mcp_client.notion_fetch(target_id_or_url=target)
    elif clean_name in ("notion_create_pages", "create_pages"):
        pages = args.get("pages")
        if not pages and "title" in args:
            pages = [args]
        return await notion_mcp_client.notion_create_pages(
            pages=pages or [],
            parent_id=args.get("parent_id") or args.get("parent", {}).get("page_id") or args.get("parent", {}).get("database_id"),
            allow_async=args.get("allow_async", False),
        )
    elif clean_name in ("notion_update_page", "update_page"):
        return await notion_mcp_client.notion_update_page(
            page_id=args.get("page_id", ""),
            properties=args.get("properties"),
            command=args.get("command"),
            new_str=args.get("new_str"),
            icon=args.get("icon"),
            cover=args.get("cover"),
        )
    elif clean_name in ("notion_create_database", "create_database"):
        return await notion_mcp_client.notion_create_database(
            parent_page_id=args.get("parent_page_id", ""),
            title=args.get("title", "Database"),
            properties=args.get("properties"),
        )
    elif clean_name in ("notion_query_data_sources", "query_data_sources"):
        return await notion_mcp_client.notion_query_data_sources(
            database_id=args.get("database_id"),
            filter_status=args.get("filter_status") or args.get("status"),
            filter_priority=args.get("filter_priority") or args.get("priority"),
        )
    elif clean_name in ("notion_create_comment", "create_comment"):
        return await notion_mcp_client.notion_create_comment(
            page_id=args.get("page_id", ""),
            text=args.get("text", ""),
            discussion_id=args.get("discussion_id"),
        )
    elif clean_name in ("notion_get_comments", "get_comments"):
        return await notion_mcp_client.notion_get_comments(
            page_id=args.get("page_id", "")
        )
    elif clean_name in ("notion_get_users", "get_users"):
        return await notion_mcp_client.notion_get_users(
            user_id=args.get("user_id")
        )
    elif clean_name in ("notion_get_teams", "get_teams"):
        return await notion_mcp_client.notion_get_teams()
    elif clean_name in ("notion_create_file_upload", "create_file_upload"):
        return await notion_mcp_client.notion_create_file_upload(
            filename=args.get("filename", "upload.bin"),
            content_type=args.get("content_type", "application/octet-stream"),
        )
    elif clean_name in ("notion_create_attachment", "create_attachment"):
        return await notion_mcp_client.notion_create_attachment(
            page_id=args.get("page_id", ""),
            source_url=args.get("source_url") or args.get("file_url"),
            source_text=args.get("source_text"),
            filename=args.get("filename", "Attachment"),
        )
    elif clean_name in ("notion_query_meeting_notes", "query_meeting_notes"):
        return await notion_mcp_client.notion_query_meeting_notes(
            query=args.get("query", "")
        )
    elif clean_name in ("notion_get_async_task", "get_async_task"):
        return await notion_mcp_client.notion_get_async_task(
            task_id=args.get("task_id", "")
        )
    else:
        return {"error": f"Unknown tool: {name}"}


def format_tool_fallback(fn_name: str, result: Dict[str, Any]) -> str:
    """Provides a formatted WhatsApp markdown response directly from tool output."""
    if not result.get("success", True) and "error" in result:
        return f"⚠️ *Error*: {result['error']}"

    if "results" in result:
        items = result.get("results", [])
        if not items:
            return f"🔍 No items found matching query '_{result.get('query', '')}_'."
        lines = [f"🔍 *Notion Search Results ({len(items)} found):*"]
        for it in items:
            icon = "📄" if it.get("type") == "page" else "🗃️"
            lines.append(f"{icon} *{it.get('title')}* (`{it.get('type')}`)")
        return "\n".join(lines)

    if "self" in result:
        s = result["self"]
        u = s.get("user", {})
        w = s.get("workspace", {})
        return (
            f"👤 *Connected Notion Identity:*\n"
            f"• *User*: {u.get('name')} (`{u.get('type')}`)\n"
            f"• *Workspace*: {w.get('name')}\n"
            f"• *Tools Status*: All MCP tools active and available ✅"
        )

    if "users" in result:
        users = result.get("users", [])
        lines = [f"👥 *Workspace Members ({len(users)} found):*"]
        for u in users:
            email_part = f" ({u['email']})" if u.get("email") else ""
            lines.append(f"• *{u.get('name')}*{email_part} — `{u.get('type')}`")
        return "\n".join(lines)

    if "teams" in result:
        teams = result.get("teams", [])
        lines = [f"🏢 *Workspace Teams ({len(teams)}):*"]
        for t in teams:
            lines.append(f"• *{t.get('name')}* (ID: `{t.get('id')}`)")
        return "\n".join(lines)

    if "comments" in result:
        comments = result.get("comments", [])
        if not comments:
            return "💬 No comments on this page yet."
        lines = [f"💬 *Page Comments ({len(comments)}):*"]
        for c in comments:
            lines.append(f"• {c.get('text')}")
        return "\n".join(lines)

    if "tasks" in result:
        tasks = result.get("tasks", [])
        if not tasks:
            return "📌 No tasks found."
        lines = [f"📋 *Project Tasks ({len(tasks)} found):*"]
        for t in tasks:
            emoji = "✅" if t.get('status') == "Done" else ("⏳" if t.get('status') == "In Progress" else "📌")
            lines.append(f"{emoji} *{t.get('title')}* (`{t.get('status')}` | `{t.get('priority')}`)")
        return "\n".join(lines)

    if "summary" in result:
        s = result["summary"]
        status_lines = [f"  • `{k}`: {v}" for k, v in s.get("by_status", {}).items()] or ["  • No tasks yet"]
        priority_lines = [f"  • `{k}`: {v}" for k, v in s.get("by_priority", {}).items()] or ["  • None"]
        return (
            f"📊 *Project Overview Summary:*\n\n"
            f"🎯 *Total Tasks*: {s.get('total_tasks', 0)}\n\n"
            f"*Status Breakdown:*\n" + "\n".join(status_lines) + "\n\n"
            f"*Priority Breakdown:*\n" + "\n".join(priority_lines)
        )

    if "pages" in result:
        pages = result.get("pages", [])
        lines = [f"📄 *Created {len(pages)} Page(s) in Notion:*"]
        for p in pages:
            lines.append(f"• *{p.get('title')}*")
        return "\n".join(lines)

    if "message" in result:
        return f"✅ {result['message']}"

    return "✅ Tool executed successfully."


class ProjectAgent:
    """Orchestrates LLM inference with Intent Classification and Tool Scoping."""

    async def run(
        self,
        user_prompt: str,
        context_history: str = "",
        attached_media_url: Optional[str] = None,
        intent_result: Optional[IntentResult] = None,
    ) -> str:
        reply_text, _ = await self.run_with_intent(
            user_prompt=user_prompt,
            context_history=context_history,
            attached_media_url=attached_media_url,
            intent_result=intent_result,
        )
        return reply_text

    async def run_with_intent(
        self,
        user_prompt: str,
        context_history: str = "",
        attached_media_url: Optional[str] = None,
        intent_result: Optional[IntentResult] = None,
    ) -> Tuple[str, IntentResult]:
        """Runs the agent, dynamically scoping tools based on detected intent."""
        # 1. Intent Classification
        if intent_result is None:
            intent_result = await intent_classifier.classify(
                prompt=user_prompt,
                context_history=context_history,
                has_media=bool(attached_media_url),
            )

        # 2. Fast-Path Conversational Return
        if intent_result.intent == IntentType.CONVERSATIONAL_HELP and intent_result.tier == "fast_path":
            clean_p = user_prompt.strip().lower()
            if any(w in clean_p for w in ("help", "menu", "commands", "what can you do", "who are you")):
                return get_help_menu(), intent_result
            elif any(w in clean_p for w in ("hi", "hello", "hey")):
                return "👋 Hello! I am *Hawky*, your project management assistant. Tag me with tasks, search queries, or type `@Hawky help` to see all commands!", intent_result
            elif "ping" in clean_p or "test" in clean_p:
                return "🏓 Pong! Hawky is active and connected to Notion.", intent_result

        # 3. Dynamic Tool Scoping
        scoped_tools = get_scoped_tools(intent_result.intent)
        logger.info(f"🎯 Dynamic Tool Scoping: Intent={intent_result.intent.value}, Active Tools Count={len(scoped_tools)}")

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]

        user_full_message = ""
        if context_history:
            user_full_message += f"--- RECENT GROUP CHAT CONTEXT ---\n{context_history}\n--- END CHAT CONTEXT ---\n\n"
        
        user_full_message += f"USER INSTRUCTION: {user_prompt}"
        if attached_media_url:
            user_full_message += f"\n[ATTACHED MEDIA URL: {attached_media_url}]"

        messages.append({"role": "user", "content": user_full_message})

        if settings.LLM_PROVIDER.lower() == "openai" or (not settings.GEMINI_API_KEY and settings.OPENAI_API_KEY):
            reply = await self._run_openai(messages, tools=scoped_tools)
        else:
            reply = await self._run_gemini(messages, tools=scoped_tools)

        return reply, intent_result

    async def _run_openai(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> str:
        """Runs the agent using OpenAI-compatible API with scoped tools."""
        if not settings.OPENAI_API_KEY:
            return "⚠️ *Configuration Error*: OPENAI_API_KEY is not set in .env."

        model = settings.LLM_MODEL or "gpt-4o"
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }

        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                logger.error(f"OpenAI error [{resp.status_code}]: {resp.text}")
                return f"⚠️ LLM Error: {resp.text}"

            data = resp.json()
            choice = data["choices"][0]["message"]
            tool_calls = choice.get("tool_calls", [])
            if not tool_calls:
                return choice.get("content", "Done.")

            messages.append(choice)
            last_tool_result = {}
            for tool_call in tool_calls:
                fn_name = tool_call["function"]["name"]
                try:
                    fn_args = json.loads(tool_call["function"]["arguments"])
                except Exception:
                    fn_args = {}

                last_tool_result = await execute_tool(fn_name, fn_args)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "name": fn_name,
                    "content": json.dumps(last_tool_result),
                })

            followup_resp = await client.post(
                url,
                json={"model": model, "messages": messages},
                headers=headers
            )
            if followup_resp.status_code == 200:
                return followup_resp.json()["choices"][0]["message"]["content"]
            return format_tool_fallback(tool_calls[0]["function"]["name"], last_tool_result)

    async def _run_gemini(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> str:
        """Runs the agent using Google Gemini native REST endpoint with scoped tools."""
        if not settings.GEMINI_API_KEY:
            return "⚠️ *Configuration Error*: GEMINI_API_KEY is not set in .env."

        model = settings.LLM_MODEL or "gemini-flash-lite-latest"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {
            "x-goog-api-key": settings.GEMINI_API_KEY,
            "Content-Type": "application/json",
        }

        gemini_functions = []
        if tools:
            for t in tools:
                fn = t["function"]
                gemini_functions.append({
                    "name": fn["name"],
                    "description": fn["description"],
                    "parameters": fn["parameters"],
                })

        system_text = messages[0]["content"]
        user_text = messages[1]["content"]

        contents = [
            {"role": "user", "parts": [{"text": f"{system_text}\n\n{user_text}"}]}
        ]

        payload: Dict[str, Any] = {"contents": contents}
        if gemini_functions:
            payload["tools"] = [{"function_declarations": gemini_functions}]

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                logger.error(f"Gemini error [{resp.status_code}]: {resp.text}")
                return f"⚠️ LLM Error: {resp.text}"

            data = resp.json()
            candidates = data.get("candidates", [])
            if not candidates:
                return "⚠️ No response from LLM."

            content = candidates[0].get("content", {})
            parts = content.get("parts", [])

            tool_calls = [p["functionCall"] for p in parts if "functionCall" in p]
            text_parts = [p["text"] for p in parts if "text" in p]

            if not tool_calls:
                return "\n".join(text_parts) if text_parts else "Done."

            # Execute tool call
            first_call = tool_calls[0]
            fn_name = first_call["name"]
            fn_args = first_call.get("args", {})
            tool_result = await execute_tool(fn_name, fn_args)

            # Send tool response back to Gemini
            contents.append({
                "role": "model",
                "parts": [{"functionCall": first_call}]
            })
            contents.append({
                "role": "user",
                "parts": [{
                    "functionResponse": {
                        "name": fn_name,
                        "response": {"name": fn_name, "content": tool_result}
                    }
                }]
            })

            followup_payload = {
                "contents": contents,
                "tools": [{"function_declarations": gemini_functions}],
            }

            try:
                followup_resp = await client.post(url, json=followup_payload, headers=headers)
                if followup_resp.status_code == 200:
                    f_data = followup_resp.json()
                    f_candidates = f_data.get("candidates", [])
                    if f_candidates:
                        f_parts = f_candidates[0].get("content", {}).get("parts", [])
                        generated_texts = [p["text"] for p in f_parts if "text" in p]
                        if generated_texts:
                            return "\n".join(generated_texts)
            except Exception as e:
                logger.error(f"Gemini followup call error: {e}")

            return format_tool_fallback(fn_name, tool_result)


agent = ProjectAgent()
