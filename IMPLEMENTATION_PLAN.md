# Implementation Plan: Pure Notion-Centric WhatsApp PM Agent (Zero-DB Architecture)

Transform Hawky into a **pure Notion-native project assistant** where each WhatsApp group maps directly to a **single dedicated Notion page**, and the **Member Roster and metadata live directly inside the Notion page itself** (zero external SQL databases, zero maintenance, infinite solo workspace scalability).

---

## 🛡️ Free Tier & Anti-Ban Compliance Guarantee

Before execution, all components are engineered to strictly comply with **Gemini Free Plan**, **Notion Free Plan**, and **WhatsApp Anti-Ban Safety Protocols**:

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                               3-TIER COMPLIANCE MATRIX                                 │
├───────────────────────┬────────────────────────────────┬───────────────────────────────┤
│ 🤖 Gemini API (Free)  │ 📄 Notion (Free Plan)          │ 📱 WhatsApp (Anti-Ban Guard)  │
├───────────────────────┼────────────────────────────────┼───────────────────────────────┤
│ • Model: gemini-2.0-flash│ • Solo workspace: Unlimited  │ • Strict Mention-Only Filter  │
│   (15 RPM / 1,500 RPD)│   pages & nested blocks.       │ • Message Deduplication (TTL) │
│ • FastPath Regex bypass│ • Single PATCH block batching  │ • Human Typing Emulation      │
│   for zero-cost routing│   (avoids 3 req/sec limit).    │   (1.5s - 3.0s delay jitter). │
│ • Inline Base64 images │ • External Image Blocks        │ • Sliding-window Rate Limiter │
│   & PDFs (no file fees)│   (no paid file storage).      │   (max 5 msgs/min per group). │
│ • Auto-retry on 429   │ • In-memory Roster Cache       │ • Loop & `fromMe` Guard       │
│   with exp backoff.   │   (minimizes Notion API calls).│   (bot never triggers itself).│
└───────────────────────┴────────────────────────────────┴───────────────────────────────┘
```

---

## 🎯 Architecture Overview & Core Principles

```
┌────────────────────────────────────────────────────────────┐
│                    WhatsApp Group Chat                     │
│  (e.g., "NutriLens Project" — Ginodh, Thesaru, Makila...)  │
└──────────────────────────┬───────────────────▲─────────────┘
                           │ (Webhook POST)    │ (WhatsApp Replies & Alerts)
                           ▼                   │
┌──────────────────────────────────────────────┴─────────────┐
│                    FastAPI Agent Service                   │
│                                                            │
│  ┌──────────────────────────────────────────────────────┐  │
│  │ In-Memory Roster & Page Context Cache (LRU + TTL)    │  │
│  │ (Resolves sender JID ↔ Name & Group ↔ Notion Page)   │  │
│  └──────────────────────────────────────────────────────┘  │
│  ┌──────────────────────────────────────────────────────┐  │
│  │ Multimodal Ingestion (Gemini 2.0 Flash Vision & PDF) │  │
│  │ (Direct Base64 inline stream — zero cloud storage)   │  │
│  └──────────────────────────────────────────────────────┘  │
│  ┌──────────────────────────────────────────────────────┐  │
│  │ Lightweight Asyncio Scheduler (Alerts & Reminders)   │  │
│  └──────────────────────────────────────────────────────┘  │
│  ┌──────────────────────────────────────────────────────┐  │
│  │ Anti-Ban Gates (Mention Guard, Rate Limiter, Jitter) │  │
│  └──────────────────────────────────────────────────────┘  │
└──────────────────────────┬─────────────────────────────────┘
                           │ Notion REST API (Batched Blocks, Children)
                           ▼
┌────────────────────────────────────────────────────────────┐
│              Notion Workspace (Solo / Team)                │
│                                                            │
│  📄 Root Group Page: "NutriLens Project"                   │
│  ├── 👥 [Top Block] Member Roster & Roles Callout          │
│  │   ├── @65464819: Ginodh (Project Leader)                │
│  │   ├── @42349832423: Thesaru (Member)                    │
│  │   ├── @234324446549: Makila (Member)                    │
│  │   └── @421312312: Tharana (Member)                      │
│  │                                                         │
│  ├── 📋 Section / Sub-page: "Components Shopping"          │
│  │   ├── Assignee: Thesaru                                 │
│  │   ├── 🛒 Expense Ledger & Receipt Image Block           │
│  │   └── [x] Raspberry Pi (1x), [x] Batteries (2x)         │
│  │                                                         │
│  ├── 💻 Section / Sub-page: "Software Development"         │
│  │   ├── Assignee: Makila                                  │
│  │   └── 📑 Sub-tasks from PDF (Checklists & Specs)        │
│  │                                                         │
│  ├── 🔧 Section / Sub-page: "Hardware Development"         │
│  │                                                         │
│  └── 📅 Section: "Meetings & Schedule"                     │
│      └── Team Meeting: Tomorrow 9:00 AM @ Sentra Court     │
└────────────────────────────────────────────────────────────┘
```

---

## 👥 Key System Decisions

1. **Notion Solo / Free Workspace Advantage**:
   * In a personal/solo Notion workspace with an Internal Integration token, you have **unlimited pages and blocks**. No block limit caps apply as long as you do not invite extra paid team seats.
   * Creating a single root Page per WhatsApp group and nesting tasks as child blocks or sub-pages completely sidesteps database creation complexity.

2. **In-Page Member Roster (Zero External Database)**:
   * The top callout/table block on the Notion page holds the Member Roster (`@JID ➔ Real Name & Role`).
   * When Hawky starts up or encounters a new chat, it reads this block once and caches it in memory (with TTL refresh). Zero SQL migrations, zero extra Docker containers.

3. **Gemini Free Plan Strategy**:
   * Model: `gemini-2.0-flash` (free tier: 15 RPM, 1,500 RPD).
   * Fast-Path regex classifier handles frequent commands (`help`, `ping`, `my tasks`) locally in `< 1ms` with 0 Gemini API calls.
   * Receipts and PDFs are encoded to compact Base64 in-memory and passed in a single `generateContent` call.
   * Automatic backoff retry with jitter on `429 RESOURCE_EXHAUSTED`.

4. **WhatsApp Anti-Ban Protocols**:
   * **Mention-Only Guard**: Ignores all non-tagged chatter in groups to minimize traffic and prevent spam detection.
   * **Anti-Loop**: Immediately drops messages where `fromMe == true` or sender is a known bot.
   * **Typing Indicator Emulation**: Calls WAHA `startTyping` and waits `1.5s - 2.5s` before replying to simulate human typing.
   * **Sliding Rate Limiter**: Maximum 5 bot responses per minute per group.

---

## 🏗️ Detailed Component Changes

### 1. Group Page Manager & In-Page Member Roster
**Files**: `app/page_manager.py` (NEW), `app/config.py` (MODIFY), `app/memory.py` (MODIFY)

* **Group Page Auto-Discovery & Creation**:
  * On incoming message, Hawky finds or creates the Notion Root Page for the group (e.g., `NutriLens Project`).
  * In-memory cache `group_chat_id ➔ page_id` avoids repetitive Notion search calls.
* **Top Roster Block Parser & Synchronizer**:
  * Formats and updates the top block:
    ```markdown
    👥 **Group Member Roster**
    • @65464819 : Ginodh | Role: Project Leader
    • @42349832423 : Thesaru | Role: Member
    • @234324446549 : Makila | Role: Member
    • @421312312 : Tharana | Role: Member
    ```
  * In-memory lookup: `get_member_name(chat_id, jid)` automatically maps incoming WhatsApp JIDs/LIDs to real names ("Ginodh", "Thesaru", "Makila", "Tharana") and roles.

---

### 2. Pure Notion Page PM Tool (Replacing Table DB Tool)
**Files**: `app/notion_tool.py` (MODIFY), `app/agent.py` (MODIFY)

* Update PM tools to operate on **Notion Pages and Blocks** with **batched updates**:
  1. `ensure_project_page(chat_id, project_name)`: Creates or updates the group page.
  2. `register_roster_members(chat_id, members_list)`: Updates the top Roster block in the Notion page and syncs local cache.
  3. `set_member_role(chat_id, member_name, role)`: Updates member role in the page roster.
  4. `create_group_tasks(chat_id, tasks=[...])`: Creates sub-pages or task sections under the project page with assignees in a single batched Notion call.
  5. `assign_task(chat_id, task_name, assignee_name)`: Assigns member to task.
  6. `log_receipt_expense(chat_id, task_name, items=[...], total_cost, image_url)`: Logs purchased items, expense totals, and embeds receipt media.
  7. `schedule_meeting(chat_id, title, datetime_str, location, reminder_minutes)`: Adds meeting entry to page and sets an in-memory alert.
  8. `add_subtasks_from_content(chat_id, task_name, subtasks=[...])`: Appends structured checkbox items (`to_do` blocks) in a single batch call.
  9. `query_member_tasks(chat_id, member_name)`: Reads the page and child blocks to return all assigned tasks and sub-tasks for that member.

---

### 3. Multimodal Vision & PDF Ingestion Engine
**Files**: `app/media_handler.py` (NEW), `app/agent.py` (MODIFY), `app/main.py` (MODIFY)

* **WAHA Media Downloader**: Fetches image and document buffers from WAHA gateway using media URLs.
* **Gemini 2.0 Flash Multimodal Processing**:
  * **Receipt Images**: Vision prompt extracts `[item_name, quantity, price, total, merchant]`.
  * **PDF Documents**: Direct document bytes ingestion extracts structured task breakdown, descriptions, and deliverables.

---

### 4. Lightweight Meeting Reminder Scheduler
**Files**: `app/scheduler.py` (NEW), `app/main.py` (MODIFY)

* Simple, robust `asyncio`-based timer store:
  * Calculates `target_time - reminder_offset`.
  * Triggers `waha_client.send_text(group_chat_id, "⏰ Reminder: Team Meeting in 15 mins at Sentra Court!")`.

---

### 5. Webhook Pipeline & Mention Filter Refinement
**Files**: `app/main.py` (MODIFY), `app/safety.py` (MODIFY)

* **Author Resolution Middleware**: Resolves incoming `author` JID/LID against the in-memory roster before prompt construction so LLM receives:
  `[Sender: Ginodh (Project Leader)] @hawky mark me as the project leader`
* **Rate Limiting & Emulation**:
  * Enforces sliding rate limit per chat.
  * Adds 1.5s typing simulation delay before dispatching WAHA text response.

---

## 📁 Proposed File Changes

```
app/
├── config.py              # [MODIFY] Add NOTION_ROOT_PAGE_ID & free tier defaults
├── page_manager.py        # [NEW] Pure Notion page-per-group & in-page Roster parser/cache
├── media_handler.py       # [NEW] WAHA media downloader + Gemini Vision & PDF extractor
├── scheduler.py           # [NEW] Asyncio non-blocking meeting alerts & reminders
├── notion_tool.py         # [MODIFY] Page/block based PM operations (tasks, subtasks, expenses, meetings)
├── agent.py               # [MODIFY] Updated tool definitions & multimodal execution flow
├── safety.py              # [MODIFY] Member JID extraction, rate limiting, and mention stripping
├── main.py                # [MODIFY] Integrated author resolution & scheduler lifecycle
```

---

## 🧪 Verification & Acceptance Plan

### 1. Automated Unit & Integration Tests
* `tests/test_use_case_simulation.py`: Simulates the entire 8-step user scenario without touching external paid services.
* `tests/test_safety_and_ratelimit.py`: Verifies deduplication, mention filtering, and sliding rate limiter thresholds.
* `tests/test_gemini_multimodal.py`: Verifies mock receipt OCR and PDF task breakdown.

### 2. Live Verification
* Start server via `uvicorn app.main:app --port 8000`.
* Test live message flow on WAHA dashboard and live request monitor at `http://localhost:8000/logs`.
