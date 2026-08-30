# Agile Implementation Plan: WhatsApp Project Management Agent

## Problem & Vision
Build an autonomous WhatsApp assistant that acts as a group member in a project planning chat. When mentioned (`@bot`), it forwards queries to an LLM capable of function calling, which operates against a pre-built project management system (Notion / Linear) to track progress, save/retrieve files, and manage tasks with minimal human intervention.

## Core Philosophy & Design Principles
- **Ponytail (Extreme Minimalist Engineering)**: 
  - Never reinvent the wheel: Leverage **WAHA (WhatsApp HTTP API)** for WhatsApp connectivity and **Notion/Linear** for the database/UI.
  - Zero bloated scaffolding: Just two lightweight Docker containers (`waha` and `pm-agent`).
  - Standard libraries and native tool calling over complex multi-agent frameworks.
- **Graphify Topology**:
  - Clear architectural boundaries and dependency graph.
  - Ready for automatic AST and semantic indexing to allow future autonomous maintenance.
- **Safest Stack (Anti-Ban & Stability Protocol)**:
  - Mention-only processing (drops all non-tagged group chatter immediately).
  - Rate limiting & deduplication to protect WhatsApp number longevity.
  - Dedicated virtual SIM / number for bot operation.

---

## Architecture

```mermaid
graph TD
    subgraph "WhatsApp Group"
        U["User in Group"] -- "@Bot: Log task 'Fix Auth'" --> W["WhatsApp Network"]
    end

    subgraph "Bridge Layer (WAHA Docker)"
        W --> |Session / QR| WAHA["WAHA Gateway"]
        WAHA --> |Mention Filtered Webhook POST| AGENT["FastAPI Agent Service"]
    end

    subgraph "Agentic Brain"
        AGENT --> |Prompt + Context| LLM["LLM with Structured Tool Calling"]
        LLM --> |Tool Call: create_task| TOOLS["PM Tool Registry"]
    end

    subgraph "External Pre-built Services"
        TOOLS --> |REST / GraphQL| PM["Notion / Linear API"]
        TOOLS --> |Media Upload| S3["Storage / Supabase / Notion Files"]
    end

    TOOLS -.-> |Result| LLM
    LLM --> |Formatted Response| AGENT
    AGENT --> |HTTP Send Message| WAHA
    WAHA --> |WhatsApp Reply| U
```

---

## Agile Increments (Sprints)

### Sprint 0: Bridge Infrastructure & Safety Gates (Day 1)
- **Goal**: Establish containerized WhatsApp bridge and strict webhook filtering.
- **Deliverables**:
  - `docker-compose.yml` with WAHA Core and SQLite session persistence.
  - QR Code login via WAHA Dashboard.
  - FastAPI webhook skeleton with strict `is_bot_mentioned` guard and deduplication cache.
- **Acceptance Criteria**: Bot joins group; logs received tags; ignores untagged group messages.

### Sprint 1: Minimal Agent Echo Loop (Day 2)
- **Goal**: End-to-end conversation flow between WhatsApp group and LLM.
- **Deliverables**:
  - LLM client integration (Gemini / Anthropic / OpenAI SDK).
  - Prompt extraction (stripping bot mention JID).
  - System prompt tailored for agile project assistant.
  - Outbound reply dispatcher via WAHA REST API.
- **Acceptance Criteria**: Tagging `@bot hello` replies in WhatsApp group within 3 seconds.

### Sprint 2: Pre-built PM Tool Integration (Days 3-4)
- **Goal**: Autonomous task creation, status updates, and progress queries on Notion/Linear.
- **Deliverables**:
  - Notion Database / Linear Project schema setup (`Title`, `Status`, `Priority`, `Assignee`, `Updated At`).
  - Python tool functions: `create_task`, `update_task_status`, `query_project_tasks`, `log_progress`.
  - Structured function calling definitions for the LLM.
  - WhatsApp Markdown formatter for clean task cards.
- **Acceptance Criteria**: 
  - *"@Bot create task: Update landing page hero banner, high priority"* creates task on board.
  - *"@Bot list in-progress tasks"* queries and formats active tasks in WhatsApp.

### Sprint 3: File & Media Management (Days 5-6)
- **Goal**: Ingesting images, docs, and PDFs from WhatsApp, linking them to PM tasks, and retrieving files.
- **Deliverables**:
  - Webhook media payload parser (`hasMedia: true`).
  - Media buffer downloader (`WAHA /api/files`).
  - Cloud file uploader (Supabase Storage / AWS S3 / Notion attachments).
  - LLM tools: `attach_file_to_task`, `get_task_files`.
- **Acceptance Criteria**: Sending a PDF/image with *"@Bot attach to wireframe task"* saves the file to the task.

### Sprint 4: Conversational Context & Progress Summaries (Days 7-8)
- **Goal**: Contextual reference to recent chat messages and automated progress reporting.
- **Deliverables**:
  - Sliding context buffer (stores last 10 group messages in lightweight memory/SQLite).
  - Anaphora/context resolution for LLM (e.g., *"log the bug described above"*).
  - Reporting tool: `generate_standup_report(timeframe="today")`.
- **Acceptance Criteria**: Bot generates standup/sprint summaries on demand from PM data.

### Sprint 5: System Resilience & Graphify Knowledge Mapping (Day 9+)
- **Goal**: Auto-reconnect watchdog, health monitoring, and Graphify codebase indexing.
- **Deliverables**:
  - Health checks & automatic session recovery watchdog.
  - Graphify structural indexing (`graphify-out/`) for automated agent maintenance and documentation.
- **Acceptance Criteria**: Zero downtime on network drops; complete graph map generated.

---

## Verification Plan

### Automated Tests
- Webhook payload unit tests: verify mention extraction and non-mention drop rules.
- PM tool mock tests: verify `create_task`, `update_task_status`, and `query_tasks` functions.
- LLM tool schema tests: verify tool definitions conform to JSON schema.

### Manual Verification
- Join bot to a test WhatsApp group.
- Send non-tagged messages â†’ ensure no action taken.
- Tag bot with task commands â†’ verify tasks appear in Notion / Linear dashboard.
- Send attachment with caption â†’ verify file is uploaded and linked.

