from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # WhatsApp Bridge
    WAHA_BASE_URL: str = "http://localhost:3000"
    WAHA_API_KEY: Optional[str] = None
    BOT_PHONE_NUMBER: str = ""
    BOT_LID: str = "REDACTED"

    # LLM Settings
    LLM_PROVIDER: str = "gemini"  # 'gemini' or 'openai'
    GEMINI_API_KEY: Optional[str] = None
    OPENAI_API_KEY: Optional[str] = None
    LLM_MODEL: Optional[str] = None

    # Notion Settings
    NOTION_API_KEY: Optional[str] = None
    NOTION_ACCESS_TOKEN: Optional[str] = None
    NOTION_DATABASE_ID: Optional[str] = None
    NOTION_ROOT_PAGE_ID: Optional[str] = None
    NOTION_PARENT_PAGE_ID: Optional[str] = None
    NOTION_MCP_SERVER_URL: str = "https://mcp.notion.com/mcp"
    NOTION_MCP_SSE_URL: str = "https://mcp.notion.com/sse"
    NOTION_MCP_TRANSPORT: str = "http"

    @property
    def effective_notion_token(self) -> Optional[str]:
        return self.NOTION_ACCESS_TOKEN or self.NOTION_API_KEY

    # Server Settings
    PORT: int = 8000
    HOST: str = "0.0.0.0"
    WEBHOOK_SECRET: Optional[str] = None
    LOG_LEVEL: str = "INFO"

    @property
    def clean_bot_id(self) -> str:
        """Returns the bot phone number sanitized of symbols and @c.us suffix."""
        cleaned = self.BOT_PHONE_NUMBER.strip().replace("+", "").replace(" ", "").replace("-", "")
        if cleaned.endswith("@c.us"):
            cleaned = cleaned.replace("@c.us", "")
        if cleaned.endswith("@s.whatsapp.net"):
            cleaned = cleaned.replace("@s.whatsapp.net", "")
        return cleaned

    @property
    def clean_bot_lid(self) -> str:
        """Returns the bot WhatsApp LID sanitized."""
        cleaned = self.BOT_LID.strip().replace("+", "").replace(" ", "").replace("-", "")
        if cleaned.endswith("@lid"):
            cleaned = cleaned.replace("@lid", "")
        if ":" in cleaned:
            cleaned = cleaned.split(":")[0]
        return cleaned


settings = Settings()
