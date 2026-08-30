---
title: Hawky AI Project Manager
emoji: 🦅
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# 🦅 Hawky — WhatsApp Project Management Agent

An autonomous WhatsApp group assistant that bridges project planning chats directly with **Notion**. Team members can tag the bot to log tasks, update statuses, upload files, and check progress using plain English.

---

## ⚡ Key Features

- **Ponytail Minimalist Architecture**: Ultra-lean, zero boilerplate, leverages Notion's existing database/UI so no custom web interface or database maintenance is needed.
- **Safest Stack & Anti-Ban Protocol**:
  - **Mention-Only Filtering**: Never parses untagged group chatter.
  - **Rate Limiting & Deduplication**: Prevents spam loops and protects account health.
  - **Typing Indicator Emulation**: Simulates human response delays before replying.
- **Native LLM Tool Calling**: Supports **Google Gemini** (default: gemini-2.0-flash) and **OpenAI** (gpt-4o).
- **Multi-Tier Intent Classifier**: Sub-millisecond regex fast-path for common actions + lightweight LLM classifier fallback with dynamic tool scoping to minimize latency and token usage.
- **Context-Aware Rolling Memory**: Resolves references from the last 12 chat messages (e.g., _\"@Hawky log the bug mentioned above\"_).
- **Knowledge-Graph Indexed (Graphify)**: Comes with an interactive AST/semantic topology map in graphify-out/graph.html.

---

## 🏗️ Architecture

`
[WhatsApp Group Chat]
        │  (Tag: "@Hawky create task: Mobile login flow")
        ▼
[WAHA Gateway (Docker:3000)]
        │  (Webhook POST /webhook)
        ▼
[FastAPI Agent Server (:8000)]
        ├── Mention Guard & Deduplicator
        ├── Rolling Memory Context Buffer
        ▼
[LLM Agent with Tool Calling (Gemini / OpenAI)]
        │
        ├──► create_task()
        ├──► update_task_status()
        ├──► query_tasks()
        ├──► log_progress()
        ├──► attach_file_to_task()
        └──► get_project_summary()
        │
        ▼
[Notion Database API] (Creates card, updates status, attaches files)
        │
        ▼
[WhatsApp Group Reply] ("✅ Task 'Mobile login flow' created in Notion!")
`

---

## 🚀 Quick Setup (3 Steps)

### Step 1: Set up Notion Database
1. Go to [Notion Integrations](https://www.notion.so/my-integrations) and click **New integration** (name it Hawky Bot). Copy the **Internal Integration Secret** (NOTION_API_KEY).
2. In Notion, create a new Database (table or board view) with these properties:
   - Name (Title)
   - Status (Select or Status: Not Started, In Progress, Done, Blocked)
   - Priority (Select: High, Medium, Low)
   - Date (Date - optional)
3. In your database page, click the ... menu (top right) → **Connections** / **Connect to** → Select Hawky Bot.
4. Copy the Database ID from the URL: https://www.notion.so/{workspace}/{DATABASE_ID}?v=...

---

### Step 2: Configure Environment Variables
Copy .env.example to .env:
`ash
cp .env.example .env
`
Fill in your keys in .env:
`ini
BOT_PHONE_NUMBER=1234567890       # Your bot WhatsApp number (without +)
GEMINI_API_KEY=your_gemini_key    # Or OPENAI_API_KEY
NOTION_API_KEY=secret_xxxxxxx
NOTION_DATABASE_ID=xxxxxxx
`

---

### Step 3: Run with Docker Compose (Recommended)
`ash
docker compose up -d
`
1. Open the WAHA dashboard in your browser: http://localhost:3000/dashboard (user: dmin, pass: dmin).
2. Click **Start Session** and scan the QR code using your bot's WhatsApp phone.
3. Add the bot to your WhatsApp project group!

---

### Alternative: Running Locally without Docker

1. **Install Python dependencies**:
   `ash
   pip install -r requirements.txt
   `
2. **Start WAHA** (via Docker or standalone binary):
   `ash
   docker run -it --name waha -p 3000:3000 -e WAHA_WEBHOOK_URL=http://localhost:8000/webhook -e WAHA_WEBHOOK_EVENTS=message devlikeapro/waha
   `
3. **Start the FastAPI Agent**:
   `ash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   `

---

## 💬 WhatsApp Usage Examples

| What you type in WhatsApp group | What Hawky does |
| :--- | :--- |
| @Hawky create task: Fix API rate limit bug, high priority | Creates task in Notion with High priority and Not Started status. |
| @Hawky what tasks are currently in progress? | Queries Notion and lists all In Progress tasks with links. |
| @Hawky mark 'Fix API rate limit bug' as Done | Finds the task in Notion and changes its status to Done. |
| @Hawky log progress on 'Auth flow': finished JWT middleware | Appends a timestamped progress note inside the task page. |
| @Hawky search workspace for 'onboarding guide' | Runs `notion_search` across Notion and connected sources. |
| @Hawky list members in our Notion workspace | Runs `notion_get_users` to retrieve workspace collaborators. |
| @Hawky add comment to sprint page: 'Sprint review tomorrow at 2 PM' | Adds discussion comment directly to Notion page. |
| *(Reply to command message)* @Hawky undo | Initiates undo for that specific message and asks Project Leader for confirmation. |
| @Hawky confirm undo | (Project Leader only) Confirms and executes rollback strictly for target message. |
| @Hawky cancel undo | (Project Leader only) Cancels the pending undo request. |
| @Hawky give me a project progress summary | Analyzes all tasks and returns a breakdown of completion rates and blockers. |

---

## 🔌 Notion MCP Tools Integration

Hawky natively supports the complete suite of official **Notion Model Context Protocol (MCP)** tools:

- `notion_search`: Search across Notion workspace and connected integrations (Slack, Google Drive, Jira).
- `notion_fetch`: Retrieve content from pages, databases, or `self` (workspace identity & tool access).
- `notion_create_pages`: Create rich pages with markdown content, database templates, and icons.
- `notion_update_page`: Property updates, batch content search-and-replace, and covers.
- `notion_create_database`: Create structured databases with custom schemas.
- `notion_query_data_sources`: Query databases with filters, grouping, and summaries.
- `notion_create_comment` & `notion_get_comments`: Read and write page/block comments.
- `notion_get_users` & `notion_get_teams`: Query team members and workspace teamspaces.
- `notion_create_file_upload` & `notion_create_attachment`: File uploads up to 20MB & attachment linking.
- `notion_get_async_task`: Background task polling.

### Antigravity MCP Configuration (`mcp_config.json`)
```json
{
  "mcpServers": {
    "notion": {
      "serverUrl": "https://mcp.notion.com/mcp"
    }
  }
}
```

---

## 🧪 Running Automated Tests

Run the test suite with Python's built-in unittest:
`ash
python -m unittest discover -s tests -v
`

---

## 🗺️ Knowledge Graph (Graphify)

The codebase is indexed with **Graphify**. You can explore the interactive visual architecture map by opening:
`
graphify-out/graph.html
`
Or reading the audit report in **graphify-out/GRAPH_REPORT.md**.
