from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class Env(BaseSettings):
    """Process-level configuration (from environment / .env). User-facing
    preferences live in the database and are edited from the Settings page."""

    model_config = SettingsConfigDict(env_file=(ROOT.parent / ".env", ROOT / ".env"), extra="ignore")

    database_url: str = f"sqlite:///{ROOT / 'data' / 'cryptoscope.db'}"
    gamma_api_url: str = "https://gamma-api.polymarket.com"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-flash"
    etherscan_api_key: str = ""
    allowed_hosts: str = "localhost,127.0.0.1,::1"  # Host headers accepted (blocks DNS-rebinding); add your LAN name if you expose the app
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    market_cache_seconds: int = 45
    frontend_dist: str = str(ROOT.parent / "frontend" / "dist")


env = Env()
