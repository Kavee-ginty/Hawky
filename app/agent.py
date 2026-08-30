import json
import asyncio
import logging
from typing import List, Dict, Any, Optional, Tuple
import httpx
from app.config import settings
from app.notion_tool import notion_tool
from app.notion_mcp import notion_mcp_client
from app.media_handler import media_handler
from app.classifier import intent_classifier, IntentType, IntentResult

logger = logging.getLogger(__name__)

# System instructions for the Project Management Agent
SYSTEM_PROMPT = """You are Hawky, an autonomous Project Management assistant active in a WhatsApp project group.
Each WhatsApp group has a dedicated single Notion Page where tasks, team roster, purchase receipts, and meetings are organized.

Key Tool Rules:
1. When a user reports purchases, buying items, expenses, or shares a NEW receipt image to record, ALWAYS use the `log_receipt_expense` tool to record the itemized items, quantities, total cost, and receipt under the target task. Do NOT call `notion_create_file_upload`.
2. When a user asks to VIEW, SHOW, FIND, or CHECK receipts (e.g. 'show me the receipt for Mini PC', 'what receipts are logged?'), ALWAYS use the `query_receipts` tool. NEVER call `log_receipt_expense` when the user is querying existing receipts.
3. When a user provides requirements, specs, or PDF content to add as tasks, use `add_subtasks_from_content`.
4. When a user asks about their tasks or everyone's tasks (e.g. 'what are my tasks?', 'whats everyone's tasks', 'list all tasks'), use `query_member_tasks` (for individual) or `query_tasks` (for all/everyone) to read real-time statuses from Notion. Do NOT call `get_project_summary` when the user asks to list tasks.
5. When a user updates, marks done/in-progress/blocked, or changes task status (e.g. 'mark task 1 as done', 'Dimanya finished task 2', 'update status'), ALWAYS use `update_task` or `update_task_status` to persist the status update in Notion.
6. When a user asks to DELETE, REMOVE, or DROP a task (e.g. 'Delete "sleep 8 hours" from tasks', 'Remove task 2'), ALWAYS use `delete_task` to archive the task in Notion.
7. When a user schedules a meeting, use `schedule_meeting`.

Formatting Guidelines for WhatsApp:
- ALWAYS number tasks in output lists (e.g. `1. 📌 Task Name — Status [Assignee: Name]`, `2. 📌 ...`) so members can easily reference them by number.
- Use WhatsApp markdown: *bold* for emphasis, _italic_ for notes, `code` for IDs/tags.
- Use clear bullet points and emojis (e.g. 📌, ✅, ⏳, 🚨, 📁, 🔍, 👥, 🛒, 📅).
- Always show status indicators clearly: *Done ✅*, *In Progress 🔄*, *Not Started ⏳*, *Blocked 🚨*.
- Be concise, direct, and action-oriented. No unnecessary filler.
"""

TOOLS_DEFINITIONS = [
    # 1. Core PM & Pure Notion Page Tools
    {
        "type": "function",
        "function": {
            "name": "create_task",
            "description": "Create a new project task in Notion.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short, clear title of the task"},
                    "description": {"type": "string", "description": "Optional details or specs"},
                    "priority": {"type": "string", "enum": ["High", "Medium", "Low"], "description": "Task priority level"},
                    "status": {"type": "string", "enum": ["Not Started", "In Progress", "Done", "Blocked"], "description": "Initial status (default: 'Not Started')"},
                    "due_date": {"type": "string", "description": "Optional ISO date string, e.g. YYYY-MM-DD"},
                    "assignee": {"type": "string", "description": "Optional team member name to assign the task to (e.g. 'Alex' or 'Ginodh')"}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_task",
            "description": "Delete or archive an existing project task or subtask from Notion. Use this when the user asks to delete, remove, or drop a task (e.g. 'Delete sleep 8 hours from tasks' or 'Remove task 2').",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name_or_id": {"type": "string", "description": "The title, keyword, or task number of the task to delete"},
                    "quoted_context": {"type": "string", "description": "Optional text of the quoted message containing the task list"}
                },
                "required": ["task_name_or_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "query_tasks",
            "description": "Query or list project tasks from Notion, optionally filtered by status, priority, or assignee. Use this when user asks for 'everyone's tasks' or all project tasks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "description": "Filter by status: 'Not Started', 'In Progress', 'Done', 'Blocked'"},
                    "priority": {"type": "string", "description": "Filter by priority: 'High', 'Medium', 'Low'"},
                    "assignee": {"type": "string", "description": "Filter by assigned team member"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_task",
            "description": "Update, edit, or rename an existing task or subtask's title, description, status, or assignee in Notion. Use this when the user asks to change, edit, rename, or update a task/subtask (e.g. 'Change task 3 as Drink 2 litres of water' or 'Mark task 2 as completed').",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name_or_id": {"type": "string", "description": "The current title, keyword, or task number of the task/subtask to update (e.g. 'Drink 5 litres of water' or 'task 3')"},
                    "new_title": {"type": "string", "description": "The new title or text for the task (e.g. 'Drink 2 litres of water')"},
                    "new_status": {"type": "string", "enum": ["Not Started", "In Progress", "Done", "Blocked"], "description": "Optional new status"},
                    "assignee": {"type": "string", "description": "Optional team member to assign the task to"},
                    "description": {"type": "string", "description": "Optional updated details or specs"},
                    "quoted_context": {"type": "string", "description": "Optional text of the quoted message containing the task list"}
                },
                "required": ["task_name_or_id"]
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
            "description": "Get an overview breakdown of project members, active tasks, and sections.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "ensure_project_page",
            "description": "Initialize, discover, or bind the dedicated Notion Workspace Page for this WhatsApp group.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_name": {"type": "string", "description": "The name of the project requested by the user, e.g. 'NutriLens'"}
                },
                "required": ["project_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "register_roster_members",
            "description": "Register WhatsApp member tags and real names into the in-page Member Roster block.",
            "parameters": {
                "type": "object",
                "properties": {
                    "members": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "tag": {"type": "string", "description": "The @tag or phone number string, e.g. '@421312312'"},
                                "name": {"type": "string", "description": "The real name of the member, e.g. 'Tharana'"},
                                "role": {"type": "string", "description": "Optional initial role, e.g. 'Member' or 'Project Leader'"}
                            },
                            "required": ["tag", "name"]
                        },
                        "description": "List of member tags and names"
                    }
                },
                "required": ["members"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_member_role",
            "description": "Assign or update a team member's role (e.g. 'Project Leader') in the Notion page roster.",
            "parameters": {
                "type": "object",
                "properties": {
                    "member_name_or_tag": {"type": "string", "description": "The name or tag of the member, e.g. 'Ginodh'"},
                    "role": {"type": "string", "description": "The role title to assign, e.g. 'Project Leader'"}
                },
                "required": ["member_name_or_tag", "role"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_group_tasks",
            "description": "Create one or more task sections or sub-pages under the group's Notion workspace page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tasks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "description": "Title of the task, e.g. 'Components Shopping', 'Software Development'"},
                                "assignee": {"type": "string", "description": "Optional assignee name"},
                                "description": {"type": "string", "description": "Optional task details or specs"}
                            },
                            "required": ["title"]
                        },
                        "description": "List of tasks to create"
                    }
                },
                "required": ["tasks"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "assign_task",
            "description": "Assign an existing task to a team member in Notion.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name": {"type": "string", "description": "The title or keyword of the task, e.g. 'Components Shopping'"},
                    "assignee_name": {"type": "string", "description": "The name of the team member to assign, e.g. 'Thesaru'"}
                },
                "required": ["task_name", "assignee_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "log_receipt_expense",
            "description": "Record purchased items, expense totals, and attach receipt media under a shopping or components task.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name": {"type": "string", "description": "The task section to log under (default: 'Components Shopping')"},
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "description": "Item name, e.g. 'Raspberry Pi', 'Batteries'"},
                                "quantity": {"type": "integer", "description": "Quantity purchased"},
                                "price": {"type": "number", "description": "Item price"}
                            },
                            "required": ["name"]
                        },
                        "description": "List of purchased items"
                    },
                    "total_amount": {"type": "number", "description": "Total purchase cost"},
                    "currency": {"type": "string", "description": "Currency symbol or code (default: 'USD')"},
                    "image_url": {"type": "string", "description": "Optional receipt image URL or attachment"}
                },
                "required": ["items"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "query_receipts",
            "description": "Retrieve and view logged purchase receipts, expenses, and Notion page links.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query_term": {"type": "string", "description": "Optional keyword or item name to search for in logged receipts (e.g. 'Mini PC', 'SSD')"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_meeting",
            "description": "Schedule a team meeting in the Notion workspace page and set an automatic WhatsApp reminder alert.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Meeting topic or agenda, e.g. 'Discuss hardware implementation'"},
                    "datetime_str": {"type": "string", "description": "Date and time string, e.g. 'tomorrow 9 am' or '2026-08-31 09:00'"},
                    "location": {"type": "string", "description": "Meeting location, e.g. 'Sentra Court'"},
                    "reminder_minutes": {"type": "integer", "description": "Lead time in minutes for WhatsApp reminder alert (default: 15)"}
                },
                "required": ["title", "datetime_str"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "add_subtasks_from_content",
            "description": "Add actionable checklist sub-tasks (to-do blocks) into an existing task page (e.g. from PDF requirements).",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name": {"type": "string", "description": "Target task name, e.g. 'Software Development'"},
                    "subtasks": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of sub-task checklist items"
                    }
                },
                "required": ["task_name", "subtasks"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "query_member_tasks",
            "description": "Query all tasks and subtasks assigned to a specific team member.",
            "parameters": {
                "type": "object",
                "properties": {
                    "member_name": {"type": "string", "description": "The name of the member, e.g. 'Makila'"}
                },
                "required": ["member_name"]
            }
        }
    },

    {
        "type": "function",
        "function": {
            "name": "undo_changes",
            "description": "Revert or rollback the most recent project change(s) in Notion and workspace state.",
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {"type": "integer", "description": "Number of recent changes to undo sequentially (default: 1)"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_action_history",
            "description": "List the history stack of recent reversible project changes and mutations in this chat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number of recent changes to list (default: 5)"}
                }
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
    IntentType.UNDO_ACTION: [
        "undo_changes", "get_action_history"
    ],
    IntentType.ACTION_HISTORY: [
        "get_action_history", "undo_changes"
    ],
    IntentType.TASK_MANAGEMENT: [
        "create_task", "delete_task", "query_tasks", "update_task", "update_task_status", "log_progress",
        "create_group_tasks", "assign_task", "query_member_tasks", "query_receipts", "schedule_meeting", "add_subtasks_from_content",
        "undo_changes", "get_action_history"
    ],
    IntentType.WORKSPACE_SEARCH: [
        "notion_search", "notion_fetch", "notion_query_meeting_notes", "query_member_tasks", "query_receipts"
    ],
    IntentType.PROJECT_REPORTING: [
        "get_project_summary", "notion_query_data_sources", "query_tasks", "query_member_tasks", "query_receipts", "get_action_history"
    ],
    IntentType.COLLABORATION: [
        "register_roster_members", "set_member_role", "notion_create_comment", "notion_get_comments",
        "notion_get_users", "notion_get_teams", "get_project_summary", "schedule_meeting", "undo_changes"
    ],
    IntentType.DATABASE_ADMIN: [
        "ensure_project_page", "notion_create_database", "notion_create_pages", "notion_update_page",
        "create_group_tasks", "delete_task", "register_roster_members", "undo_changes"
    ],
    IntentType.FILE_ATTACHMENT: [
        "log_receipt_expense", "query_receipts", "add_subtasks_from_content", "attach_file_to_task",
        "notion_create_file_upload", "notion_create_attachment", "create_group_tasks", "undo_changes"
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
        "👥 *Team Roster & Roles:*\n"
        "• `@Hawky here are member tags: @1234 Alice @5678 Bob`\n"
        "• `@Hawky mark me as project leader`\n\n"
        "📋 *Task Management & Assignments:*\n"
        "• `@Hawky create tasks: Hardware, Software, Shopping`\n"
        "• `@Hawky assign Bob for Shopping and Alice for Software`\n"
        "• `@Hawky what are my tasks?`\n\n"
        "↩️ *Reply-Targeted Undo (with Leader Confirmation):*\n"
        "• Reply (quote) to any command message: `@Hawky undo`\n"
        "• Leader confirms: `@Hawky confirm undo`\n"
        "• Leader cancels: `@Hawky cancel undo`\n\n"
        "🔍 *Notion & Workspace Search:*\n"
        "• `@Hawky search docs for 'onboarding'`\n"
        "• `@Hawky fetch page <URL or UUID>`\n\n"
        "📊 *Reports & Standup:*\n"
        "• `@Hawky project summary`\n\n"
        "🛒 *Receipts & Expenses:*\n"
        "• Send photo: `Bought Raspberry Pi and batteries, here is receipt`\n\n"
        "📅 *Meetings:*\n"
        "• `@Hawky schedule team meeting tomorrow 9 am at Sentra Court`\n\n"
        "📄 *PDF Requirements:*\n"
        "• Attach PDF: `@Hawky add content from this pdf as tasks for Software`"
    )


def get_scoped_tools(intent: IntentType) -> List[Dict[str, Any]]:
    """Returns the subset of TOOLS_DEFINITIONS applicable to the given intent."""
    allowed_names = set(TOOL_SCOPES.get(intent, TOOL_SCOPES[IntentType.GENERAL_REASONING]))
    if not allowed_names:
        return []
    return [t for t in TOOLS_DEFINITIONS if t["function"]["name"] in allowed_names]


async def execute_tool(
    name: str,
    args: Dict[str, Any],
    chat_id: str = "default",
    sender_name: str = "Team Member",
    message_id: str = "",
    author_jid: str = ""
) -> Dict[str, Any]:
    """Dispatches tool calls across Core PM, Notion MCP, and Pure Notion Page PM tools."""
    logger.info(f"Executing tool: {name} with args: {args} for chat {chat_id}")
    clean_name = name.replace("-", "_").lower()

    if clean_name == "ensure_project_page":
        return await notion_tool.ensure_project_page(
            chat_id=chat_id,
            project_name=args.get("project_name", "Project Workspace")
        )
    elif clean_name == "register_roster_members":
        return await notion_tool.register_roster_members(
            chat_id=chat_id,
            members=args.get("members", []),
            message_id=message_id
        )
    elif clean_name == "set_member_role":
        target = args.get("member_name_or_tag") or sender_name
        return await notion_tool.set_member_role(
            chat_id=chat_id,
            member_name_or_tag=target,
            role=args.get("role", "Project Leader"),
            message_id=message_id
        )
    elif clean_name == "create_group_tasks":
        return await notion_tool.create_group_tasks(
            chat_id=chat_id,
            tasks=args.get("tasks", []),
            message_id=message_id
        )
    elif clean_name == "assign_task":
        return await notion_tool.assign_task(
            chat_id=chat_id,
            task_name=args.get("task_name", ""),
            assignee_name=args.get("assignee_name", ""),
            message_id=message_id
        )
    elif clean_name == "log_receipt_expense":
        return await notion_tool.log_receipt_expense(
            chat_id=chat_id,
            task_name=args.get("task_name", "Components Shopping"),
            items=args.get("items", []),
            total_amount=float(args.get("total_amount", 0.0)),
            currency=args.get("currency", "USD"),
            image_url=args.get("image_url"),
            logged_by=sender_name,
            message_id=message_id
        )
    elif clean_name == "query_receipts":
        return await notion_tool.query_receipts(
            chat_id=chat_id,
            query_term=args.get("query_term", "")
        )
    elif clean_name == "schedule_meeting":
        return await notion_tool.schedule_meeting(
            chat_id=chat_id,
            title=args.get("title", "Team Meeting"),
            datetime_str=args.get("datetime_str", "tomorrow 9 am"),
            location=args.get("location", "Sentra Court"),
            reminder_minutes=int(args.get("reminder_minutes", 15)),
            attendees=sender_name,
            message_id=message_id
        )
    elif clean_name == "add_subtasks_from_content":
        return await notion_tool.add_subtasks_from_content(
            chat_id=chat_id,
            task_name=args.get("task_name", "Software Development"),
            subtasks=args.get("subtasks", []),
            message_id=message_id
        )
    elif clean_name == "query_member_tasks":
        target_member = args.get("member_name") or sender_name
        return await notion_tool.query_member_tasks(
            chat_id=chat_id,
            member_name=target_member
        )
    elif clean_name == "get_project_summary":
        return await notion_tool.get_project_summary(chat_id=chat_id)
    elif clean_name == "create_task":
        return await notion_tool.create_task(
            title=args.get("title", "Untitled"),
            description=args.get("description", ""),
            priority=args.get("priority", "Medium"),
            status=args.get("status", "Not Started"),
            due_date=args.get("due_date"),
            assignee=args.get("assignee"),
            chat_id=chat_id
        )
    elif clean_name in ("delete_task", "remove_task", "archive_task"):
        return await notion_tool.delete_task(
            task_name_or_id=args.get("task_name_or_id", ""),
            quoted_context=args.get("quoted_context", ""),
            chat_id=chat_id,
            message_id=message_id
        )
    elif clean_name == "query_tasks":
        return await notion_tool.query_tasks(
            status=args.get("status"),
            priority=args.get("priority"),
            assignee=args.get("assignee"),
            chat_id=chat_id
        )
    elif clean_name == "update_task":
        return await notion_tool.update_task(
            task_name_or_id=args.get("task_name_or_id", ""),
            new_title=args.get("new_title"),
            new_status=args.get("new_status"),
            assignee=args.get("assignee"),
            description=args.get("description"),
            quoted_context=args.get("quoted_context", ""),
            chat_id=chat_id,
            message_id=message_id
        )
    elif clean_name == "update_task_status":
        return await notion_tool.update_task_status(
            task_name_or_id=args.get("task_name_or_id", ""),
            new_status=args.get("new_status", "Done"),
            chat_id=chat_id,
            message_id=message_id
        )
    elif clean_name == "log_progress":
        return await notion_tool.log_progress(
            task_name_or_id=args.get("task_name_or_id", ""),
            progress_note=args.get("progress_note", ""),
            chat_id=chat_id
        )
    elif clean_name == "attach_file_to_task":
        return await notion_tool.attach_file_to_task(
            task_name_or_id=args.get("task_name_or_id", ""),
            file_url=args.get("file_url", ""),
            filename=args.get("filename", "Attachment"),
            chat_id=chat_id
        )
    elif clean_name in ("undo_changes", "undo", "rollback"):
        from app.undo_manager import undo_manager
        target_id = args.get("quoted_id") or args.get("target_message_id")
        return undo_manager.initiate_undo_request(
            chat_id=chat_id,
            quoted_id=target_id,
            requester_name=sender_name,
            requester_jid=author_jid,
            quoted_body=args.get("quoted_body", "")
        )
    elif clean_name in ("confirm_undo", "confirm"):
        from app.undo_manager import undo_manager
        return await undo_manager.confirm_undo(chat_id=chat_id, sender_name=sender_name, sender_jid=author_jid)
    elif clean_name in ("cancel_undo", "cancel"):
        from app.undo_manager import undo_manager
        return undo_manager.cancel_undo(chat_id=chat_id, sender_name=sender_name)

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

    if "receipts" in result:
        receipts = result.get("receipts", [])
        if not receipts:
            return "🧾 No purchase receipts or expense logs found for this project in Notion."
        lines = [f"🧾 *Purchase Logs & Receipts ({len(receipts)} found):*"]
        for r in receipts:
            lines.append(f"\n📂 *{r.get('location')}*")
            if r.get("details"):
                lines.append(f"  • {r.get('details')}")
            for it in r.get("items", []):
                lines.append(f"  • {it}")
            if r.get("page_url"):
                lines.append(f"  🔗 *Open in Notion:* {r.get('page_url')}")
        return "\n".join(lines)

    if "tasks" in result:
        tasks = result.get("tasks", [])
        member = result.get("member")
        project_name = result.get("project_name", "Workspace")
        if not tasks:
            return f"📌 *{member}*, you currently have no assigned tasks in Notion." if member else f"📌 No active tasks found in '{project_name}'."
        header = f"📋 *Tasks assigned to {member} ({len(tasks)}):*" if member else f"📋 *Tasks in '{project_name}' ({len(tasks)} found):*"
        lines = [header]
        for idx, t in enumerate(tasks, start=1):
            status_val = t.get("status", "Not Started")
            status_emoji = "✅" if status_val.lower() == "done" else ("🔄" if status_val.lower() in ("in progress", "working") else ("🚨" if status_val.lower() == "blocked" else "⏳"))
            assignee_tag = f" [Assignee: *{t['assignee']}*]" if t.get("assignee") and t["assignee"] != "Unassigned" and not member else ""
            lines.append(f"\n{idx}. 📌 *{t.get('title')}*{assignee_tag} — *{status_val} {status_emoji}*")
            subtasks = t.get("subtasks", [])
            for st in subtasks:
                is_done = isinstance(st, dict) and st.get("done")
                box = "✅" if is_done else "⏳"
                text = st.get("task") if isinstance(st, dict) else str(st)
                st_state = " — *Done*" if is_done else " — _Not Started_"
                lines.append(f"   {box} {text}{st_state}")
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

    return "✅ Request processed successfully."


class ProjectAgent:
    """Orchestrates LLM inference with In-Page Notion tools and multimodal capabilities."""

    async def run_with_intent(
        self,
        user_prompt: str,
        context_history: str = "",
        attached_media_url: Optional[str] = None,
        chat_id: str = "default",
        sender_name: str = "Team Member",
        intent_result: Optional[IntentResult] = None,
        message_id: str = "",
        author_jid: str = "",
        quoted_info: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, IntentResult]:
        """Runs the agent, dynamically scoping tools and ingesting media."""
        # 1. Multimodal pre-processing (Receipt OCR or PDF task breakdown)
        media_context = ""
        if attached_media_url:
            raw_bytes, c_type = await media_handler.download_media(attached_media_url)
            if raw_bytes:
                if "image" in c_type or attached_media_url.endswith((".jpg", ".jpeg", ".png")):
                    receipt_data = await media_handler.parse_receipt_image(raw_bytes, c_type or "image/jpeg")
                    if receipt_data.get("success"):
                        media_context = f"\n[RECEIPT OCR DATA: {json.dumps(receipt_data)}]"
                elif "pdf" in c_type or attached_media_url.endswith(".pdf"):
                    pdf_data = await media_handler.parse_pdf_tasks(raw_bytes)
                    if pdf_data.get("success"):
                        media_context = f"\n[PDF EXTRACTED TASKS: {json.dumps(pdf_data)}]"

        # 2. Intent Classification
        if intent_result is None:
            quoted_text = (quoted_info or {}).get("quoted_body", "")
            intent_result = await intent_classifier.classify(
                prompt=user_prompt,
                context_history=context_history,
                has_media=bool(attached_media_url),
                quoted_body=quoted_text,
            )

        # 3. Fast-Path Handlers for Help, Undo, Confirm, and Cancel
        if intent_result.intent == IntentType.CONVERSATIONAL_HELP and intent_result.tier == "fast_path":
            clean_p = user_prompt.strip().lower()
            if any(w in clean_p for w in ("help", "menu", "commands", "what can you do", "who are you")):
                return get_help_menu(), intent_result
            elif any(w in clean_p for w in ("hi", "hello", "hey")):
                return f"👋 Hello! I am *Hawky*, your project management assistant. Tag me with tasks, search queries, or type `@Hawky help` to see all commands!", intent_result
            elif "ping" in clean_p or "test" in clean_p:
                return "🏓 Pong! Hawky is active and connected to Notion.", intent_result

        if intent_result.intent == IntentType.CONFIRM_UNDO:
            from app.undo_manager import undo_manager
            res = await undo_manager.confirm_undo(chat_id=chat_id, sender_name=sender_name, sender_jid=author_jid)
            return res["message"], intent_result

        if intent_result.intent == IntentType.CANCEL_UNDO:
            from app.undo_manager import undo_manager
            res = undo_manager.cancel_undo(chat_id=chat_id, sender_name=sender_name)
            return res["message"], intent_result

        if intent_result.intent == IntentType.UNDO_ACTION:
            from app.undo_manager import undo_manager
            q_id = (quoted_info or {}).get("quoted_id")
            q_body = (quoted_info or {}).get("quoted_body", "")
            res = undo_manager.initiate_undo_request(
                chat_id=chat_id,
                quoted_id=q_id,
                requester_name=sender_name,
                requester_jid=author_jid,
                quoted_body=q_body
            )
            return res["message"], intent_result

        # 4. Dynamic Tool Scoping
        scoped_tools = get_scoped_tools(intent_result.intent)
        logger.info(f"🎯 Dynamic Tool Scoping: Intent={intent_result.intent.value}, Active Tools Count={len(scoped_tools)}")

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]

        user_full_message = ""
        if quoted_info and quoted_info.get("quoted_body"):
            q_author = quoted_info.get("quoted_author") or "Team Member"
            user_full_message += f"[REPLYING TO QUOTED MESSAGE from {q_author}]:\n\"{quoted_info['quoted_body']}\"\n\n"

        if context_history:
            user_full_message += f"--- RECENT GROUP CHAT CONTEXT ---\n{context_history}\n--- END CHAT CONTEXT ---\n\n"

        user_full_message += f"[Current Sender: {sender_name} | Chat ID: {chat_id}]\nUSER INSTRUCTION: {user_prompt}"
        if media_context:
            user_full_message += media_context
        elif attached_media_url:
            user_full_message += f"\n[ATTACHED MEDIA URL: {attached_media_url}]"

        messages.append({"role": "user", "content": user_full_message})

        if settings.LLM_PROVIDER.lower() == "openai" or (not settings.GEMINI_API_KEY and settings.OPENAI_API_KEY):
            reply = await self._run_openai(messages, tools=scoped_tools, chat_id=chat_id, sender_name=sender_name, message_id=message_id, author_jid=author_jid, quoted_info=quoted_info)
        else:
            reply = await self._run_gemini(messages, tools=scoped_tools, chat_id=chat_id, sender_name=sender_name, message_id=message_id, author_jid=author_jid, quoted_info=quoted_info)

        return reply, intent_result

    async def _run_gemini(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]], chat_id: str, sender_name: str, message_id: str = "", author_jid: str = "", quoted_info: Optional[Dict[str, Any]] = None) -> str:
        """Runs the agent using Google Gemini native REST endpoint with scoped tools."""
        if not settings.GEMINI_API_KEY:
            return "⚠️ *Configuration Error*: GEMINI_API_KEY is not set in .env."

        model = settings.LLM_MODEL or "gemini-2.0-flash"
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
            
            # Handle rate limit (429) with retry
            if resp.status_code == 429:
                logger.warning(f"Gemini 429 Rate Limit encountered. Retrying once after 2.5s...")
                await asyncio.sleep(2.5)
                resp = await client.post(url, json=payload, headers=headers)

            if resp.status_code != 200:
                logger.error(f"Gemini error [{resp.status_code}]: {resp.text}")
                if resp.status_code == 429:
                    return "⏳ *Hawky is currently rate-limited by the AI provider.* Please wait a moment and try your request again."
                return "⚠️ *Hawky Error*: Unable to process request with AI provider at this moment. Please try again shortly."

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

            # Execute tool calls
            function_response_parts = []
            last_tool_result = {}
            last_fn_name = ""

            for tc in tool_calls:
                fn_name = tc["name"]
                fn_args = tc.get("args", {})
                last_fn_name = fn_name

                # Inject quoted context for task updates and deletions if missing
                if fn_name in ("update_task", "update_task_status", "delete_task", "remove_task") and not fn_args.get("quoted_context") and quoted_info:
                    fn_args["quoted_context"] = quoted_info.get("quoted_body", "")

                tool_result = await execute_tool(fn_name, fn_args, chat_id=chat_id, sender_name=sender_name, message_id=message_id, author_jid=author_jid)
                last_tool_result = tool_result

                fn_resp: Dict[str, Any] = {
                    "functionResponse": {
                        "name": fn_name,
                        "response": tool_result if isinstance(tool_result, dict) else {"result": tool_result}
                    }
                }
                if "id" in tc:
                    fn_resp["functionResponse"]["id"] = tc["id"]
                function_response_parts.append(fn_resp)

            # Send tool responses back to Gemini
            contents.append(content)
            contents.append({
                "role": "user",
                "parts": function_response_parts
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
                else:
                    logger.warning(f"Gemini followup call returned {followup_resp.status_code}: {followup_resp.text}")
            except Exception as e:
                logger.error(f"Gemini followup call error: {e}")

            return format_tool_fallback(last_fn_name, last_tool_result)

    async def _run_openai(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]], chat_id: str, sender_name: str, message_id: str = "", author_jid: str = "", quoted_info: Optional[Dict[str, Any]] = None) -> str:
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
            
            # Handle rate limit (429) with retry
            if resp.status_code == 429:
                logger.warning(f"OpenAI 429 Rate Limit encountered. Retrying once after 2.5s...")
                await asyncio.sleep(2.5)
                resp = await client.post(url, json=payload, headers=headers)

            if resp.status_code != 200:
                logger.error(f"OpenAI error [{resp.status_code}]: {resp.text}")
                if resp.status_code == 429:
                    return "⏳ *Hawky is currently rate-limited by the AI provider.* Please wait a moment and try your request again."
                return "⚠️ *Hawky Error*: Unable to process request with AI provider at this moment. Please try again shortly."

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

                # Inject quoted context for task updates and deletions if missing
                if fn_name in ("update_task", "update_task_status", "delete_task", "remove_task") and not fn_args.get("quoted_context") and quoted_info:
                    fn_args["quoted_context"] = quoted_info.get("quoted_body", "")

                last_tool_result = await execute_tool(fn_name, fn_args, chat_id=chat_id, sender_name=sender_name, message_id=message_id, author_jid=author_jid)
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


agent = ProjectAgent()
