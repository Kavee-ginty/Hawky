# 🦅 Hawky

**Manage Notion tasks from your WhatsApp group.**

Your team agrees on ten things in the group chat. By the next morning, the list is buried under new messages. With Hawky, you can turn that list into tasks in Notion and check who’s doing what without leaving WhatsApp.

Hawky is a self-hosted project assistant. One person sets it up for the group. Once it’s connected, everyone can use it from the chat.

## Try it in your group

Imagine you’re getting ready for a project demo. You need to finish the slides, record a walkthrough and test the microphone. Send one message:

> @Hawky create tasks: Finish the slides, Record a walkthrough, Test the microphone

Hawky creates the tasks on your group’s Notion page and replies in the chat. Once your teammates are registered, you can assign the work:

> @Hawky assign Alice to Finish the slides and Bob to Test the microphone

Before the demo, ask:

> @Hawky what’s still in progress?

Check Hawky’s reply to see what it recorded. If you just shared a list in the chat, ask Hawky to **add** it. Sharing a list alone doesn’t necessarily save it in Notion.

## What else can I ask?

| I want to… | Try this in WhatsApp |
| --- | --- |
| See how Hawky works | `@Hawky help` |
| Find my tasks | `@Hawky what are my tasks?` |
| Mark a task complete | `@Hawky mark Test the microphone as done` |
| Share an update | `@Hawky log progress on Finish the slides: First draft ready` |
| Check the whole project | `@Hawky project summary` |
| Find a document in Notion | `@Hawky search docs for onboarding` |
| Turn a brief into tasks | Attach a PDF and write `@Hawky add tasks from this PDF` |

You can also try Singlish. In a test with the Memora team, `@Hawky AI project summary ekak denna` brought back the team roster and showed that a task list shared in the chat hadn’t yet been saved to Notion.

### Can I undo a change?

Reply to the **original command** with `@Hawky undo`. If Hawky finds a reversible change, the project leader can reply with `@Hawky confirm undo` or `@Hawky cancel undo`. Some actions can’t be undone.

### What can Hawky see?

Hawky keeps recent group messages in memory for context, including messages that don’t mention it. Messages may also appear in service logs. Depending on the request, Hawky can send relevant context to the configured AI provider and save project information in Notion.

Tell your group before connecting Hawky. Start with a test chat and give the Notion integration access only to pages the group should be able to use.

## Set up Hawky for your team

If Hawky is already in your group, send `@Hawky help` to get started. The person hosting Hawky can follow the instructions below.

<details>
<summary><strong>Host Hawky with Docker Compose</strong></summary>

You’ll need Docker Compose, a WhatsApp account for Hawky, a Notion integration and an API key for either Google Gemini or OpenAI.

### 1. Connect a Notion page

Create an [internal Notion integration](https://www.notion.so/my-integrations) with permission to read, insert and update content. Create a parent page for your projects and add the integration under the page’s **Connections** menu. Copy the page ID from its URL. Hawky can create a project page for each WhatsApp group under this parent.

### 2. Configure the assistant

From the repository folder, create a local `.env` file using [.env.example](.env.example) as a guide. Keep your keys private. This example uses Gemini:

```dotenv
WAHA_DASHBOARD_USERNAME=your_local_username
WAHA_DASHBOARD_PASSWORD=
WAHA_API_KEY=
BOT_PHONE_NUMBER=your_bot_number_with_country_code
NOTION_API_KEY=your_notion_integration_secret
NOTION_ROOT_PAGE_ID=your_parent_page_id
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_key
```

Choose a dashboard username and use a password manager to generate separate random values for the dashboard password and gateway API key. Compose requires all three settings. Use single quotes around values containing dollar signs in your local `.env`.

Use digits only for the phone number. For OpenAI, set `LLM_PROVIDER=openai` and use `OPENAI_API_KEY` instead of `GEMINI_API_KEY`. If you set `NOTION_ACCESS_TOKEN`, it takes precedence over `NOTION_API_KEY`.

### 3. Start a local test

[Docker Compose](docker-compose.yml) binds both services to localhost. Keep the dashboard, webhook and logs off the public internet. When upgrading, replace any previously exposed credentials and recreate both containers. Never reuse an old deployment key.

```sh
docker compose up -d --build
```

Open the [WhatsApp gateway dashboard](http://localhost:3000/dashboard), sign in with your new dashboard credentials, enter your WAHA API key if prompted, start the default session and scan its QR code from **Linked devices** on the bot’s phone.

### 4. Check the connection

Open the [local health page](http://localhost:8000/health) and check both `waha_bridge` and `notion_configured`. Add Hawky to a test group, send `@Hawky help`, then create a sample task and check that it appears in Notion.

</details>

<details>
<summary><strong>For contributors</strong></summary>

The WhatsApp gateway forwards messages to the [Python app](app/main.py). The [agent](app/agent.py) interprets requests and calls [Notion tools](app/notion_tool.py). The [page manager](app/page_manager.py) links each group to its project page.

Run the tests from the repository folder in a Python virtual environment:

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

</details>

### Maintaining an existing server

Configure an OpenSSH host alias named `hawky` in your local SSH config with the server address, user and a fresh identity file outside this repository. Verify the server fingerprint independently before connecting. Remove the old public key from authorized access on every server that trusted it and check access logs. Keep a verified recovery session open during rotation.

The deployment scripts expect an existing ~/Hawky directory with a private .env on the server. Run deploy.ps1 or deploy.bat to update both services, then use vps_logs.bat for application logs. For remote dashboard access, run `ssh -L 3000:127.0.0.1:3000 -L 8000:127.0.0.1:8000 hawky` and open the local links above.
