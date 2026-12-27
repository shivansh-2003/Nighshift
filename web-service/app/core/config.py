from functools import cached_property
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

# One .env at the repo root, found from any working directory. Real environment variables win over it.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


def asyncpg_url(url: str) -> tuple[str, dict]:
    """Accept a connection string exactly as Neon (or any Postgres host) prints it.

    Neon gives `postgresql://…?sslmode=require&channel_binding=require`. asyncpg takes neither libpq
    option, so sslmode becomes asyncpg's `ssl` argument; channel_binding is dropped because asyncpg
    can't do it (SCRAM auth and TLS still apply).
    """
    u = make_url(url)
    query = dict(u.query)
    sslmode = query.pop("sslmode", None)
    query.pop("channel_binding", None)
    u = u.set(drivername="postgresql+asyncpg", query=query)
    return u.render_as_string(hide_password=False), {"ssl": sslmode} if sslmode else {}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # Every setting below can be overridden by an environment variable of the same name (upper-case).
    # Secrets (API keys, the database URL) belong in the root .env, never here: see .env.example.

    app_env: str = "local"  # anything else refuses the default jwt_secret and internal tokens
    # Neon: paste its connection string as printed (sslmode/channel_binding are handled; see asyncpg_url).
    database_url: str = "postgresql://nightshift:nightshift@localhost:5432/nightshift"
    public_ws_base: str = "ws://localhost:8000"  # where browsers open the voice websocket (the API host)
    serve_public: bool = True  # /api/v1 and /ws/voice. False on the private internal service
    serve_internal: bool = True  # /internal/v1. False on the public service: Render's private network only
    run_worker: bool = True  # in-process scheduler; a Postgres advisory lock keeps it to one instance

    redis_url: str = ""  # empty: no relay, the voice service polls /internal/v1 instead
    outbox_relay_enabled: bool = True  # needs redis_url; a Postgres advisory lock keeps it to one runner
    outbox_relay_batch: int = 100

    outbox_retention_days: int = 7  # delivered outbox rows older than this are deleted
    outcome_detail_days: int = 90  # call detail (transcript snippets) on check-ins is cleared after this
    journey_retention_days: int = 0  # finished journeys and their logs; 0 keeps them forever
    checkin_stuck_min: int = 15  # an in_progress call with no outcome after this long is marked failed

    jwt_secret: str = "change-me"  # set a real one (32+ bytes) outside local
    access_token_ttl_min: int = 15
    refresh_token_ttl_days: int = 30
    auth_rate_limit_per_min: int = 10  # sign-in/sign-up attempts per IP (and per email for sign-in)

    internal_api_tokens: str = "dev-token-1,dev-token-2"  # comma-separated; two at once allows rotation

    # Texts (app/sender.py). Without the Twilio values, local development logs each text instead of sending it.
    twilio_account_sid: str = ""
    twilio_auth_token: str = (
        ""  # checks that delivery results come from Twilio; also sends if there is no key
    )
    twilio_api_key: str = ""  # sends the texts; can be revoked alone, unlike the auth token
    twilio_api_secret: str = ""
    twilio_from_number: str = ""
    sms_allowlist: str = ""  # comma-separated. Outside production only these get texts, so empty means nobody
    sms_countries: str = "IN"  # comma-separated; numbers elsewhere are refused, against SMS fraud costs
    link_secret: str = "change-me"  # signs contact links and codes; set a real one (32+ bytes) outside local
    public_web_base: str = "http://localhost:3000"  # the web app, for links in texts
    public_api_base: str = "http://localhost:8000"  # this API as Twilio reaches it, for delivery results
    geocoding_api_key: str = ""  # Google Geocoding, for place names in alerts; empty: only the map link
    # On: only contacts who accepted can be alerted. Off: also those never invited. Turn it on when no journey
    # is open, or those journeys have nobody to alert.
    consent_required: bool = False

    openai_api_key: str = ""
    openai_model: str = "gpt-6-luna"
    openai_reasoning_effort: str = "none"  # gpt-6-luna needs "none" for tool calling on Chat Completions

    stt_provider: str = "sarvam"  # sarvam | assemblyai | smallest | elevenlabs
    tts_provider: str = "sarvam"  # sarvam | assemblyai | smallest | elevenlabs (assemblyai: English only)
    sarvam_api_key: str = ""
    assemblyai_api_key: str = ""
    smallest_api_key: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""

    langfuse_public_key: str = ""  # empty keys: nothing is traced or sent
    langfuse_secret_key: str = ""
    langfuse_base_url: str = "https://cloud.langfuse.com"  # US region: https://us.cloud.langfuse.com

    @model_validator(mode="after")
    def _no_default_secrets_outside_local(self) -> "Settings":
        if self.app_env != "local" and (
            self.jwt_secret == "change-me" or "dev-token-1" in self.internal_tokens
        ):
            raise ValueError("Set JWT_SECRET and INTERNAL_API_TOKENS before running outside local.")
        if self.app_env != "local" and self.serve_public and self.link_secret == "change-me":
            raise ValueError("Set LINK_SECRET before running outside local.")
        return self

    @cached_property
    def database(self) -> tuple[str, dict]:
        """(SQLAlchemy URL, asyncpg connect_args) for DATABASE_URL."""
        return asyncpg_url(self.database_url)

    @property
    def secure_cookies(self) -> bool:
        return self.app_env != "local"

    @cached_property
    def internal_tokens(self) -> set[str]:
        return {t.strip() for t in self.internal_api_tokens.split(",") if t.strip()}


settings = Settings()
