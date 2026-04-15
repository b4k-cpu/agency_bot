from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Telegram
    telegram_bot_token: str = ""

    # Meta
    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_verify_token: str = "verify_token_default"
    meta_page_access_token: str = ""
    meta_threads_access_token: str = ""
    meta_threads_user_id: str = ""

    # ClickUp
    clickup_api_token: str = ""
    clickup_list_id_requests: str = ""
    clickup_list_id_contacts: str = ""

    # Database
    database_url: str = "sqlite+aiosqlite:///./agency_bot.db"

    # App
    webhook_base_url: str = "https://localhost"
    app_secret_key: str = "change_me"
    debug: bool = False


settings = Settings()
