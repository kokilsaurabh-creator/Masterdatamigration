"""Settings read from environment variables (set them in Vercel > Settings > Environment Variables)."""
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    supabase_url: str = field(default_factory=lambda: os.environ.get("SUPABASE_URL", ""))
    # Service-role key: server side only, never sent to the browser.
    supabase_key: str = field(default_factory=lambda: os.environ.get("SUPABASE_SERVICE_KEY", os.environ.get("SUPABASE_KEY", "")))
    jwt_secret: str = field(default_factory=lambda: os.environ.get("JWT_SECRET", ""))
    session_minutes: int = field(default_factory=lambda: int(os.environ.get("SESSION_MINUTES", "480")))
    max_failed_logins: int = field(default_factory=lambda: int(os.environ.get("MAX_FAILED_LOGINS", "5")))
    # Vercel caps request bodies at 4.5 MB, so larger files are refused with a clear message.
    max_upload_mb: float = field(default_factory=lambda: float(os.environ.get("MAX_UPLOAD_MB", "4")))
    cors_origins: tuple[str, ...] = field(default_factory=lambda: tuple(
        o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()))


settings = Settings()
