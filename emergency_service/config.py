"""Runtime configuration for the emergency service."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "umojee-emergency"
    environment: str = "development"
    # Test console origins. Use explicit origins in production.
    cors_allow_origins: str = "*"
    database_url: str = "postgresql+psycopg://emergency:emergency@localhost:5432/emergency"
    auto_create_tables: bool = True

    service_id: str = "umojee-node"
    service_secret: str = ""
    service_auth_required: bool = True

    agent_callback_secret: str = ""

    # MVP defaults to mocks. Use "telnyx" for the real SMS adapter.
    adapter_mode: str = "mock"
    telnyx_api_key: str = ""
    telnyx_from_number: str = ""

    # Voice dispatch. mock = local workflow only; livekit = real LiveKit SIP/Telnyx.
    voice_adapter_mode: str = "mock"
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_outbound_trunk_id: str = ""
    livekit_linphone_outbound_trunk_id: str = ""
    livekit_linphone_sip_domain: str = "sip.linphone.org"
    emergency_agent_name: str = "umojee-emergency-agent"
    ringing_timeout_seconds: int = 30
    max_call_duration_seconds: int = 600

    max_contacts: int = 10
    outbox_max_attempts: int = 5
    outbox_lease_seconds: int = 60
    outbox_poll_seconds: float = 1.0
    worker_id: str = ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
