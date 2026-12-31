from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "林翼智巡 SylvaEye"
    app_env: str = "development"
    app_version: str = "0.1.0"
    database_url: str = "sqlite:///./data/sylvaeye.db"
    api_prefix: str = "/api/v1"
    algorithm_version: str = "0.1.0-fr01"
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    snapshot_root: str = "data/seeds"
    request_timeout_seconds: float = 5.0
    max_retries: int = 2
    weather_freshness_minutes: int = 30
    firms_api_token_env: str = "FIRMS_API_TOKEN"
    open_meteo_url: str = "https://api.open-meteo.com/v1/forecast"
    elevation_url: str = "https://api.open-meteo.com/v1/elevation"
    firms_url: str = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
    firms_datasets: list[str] = ["VIIRS_NOAA20_NRT", "MODIS_NRT"]
    firms_recent_days: int = 10
    firms_history_days: int = 1825
    weather_history_days: int = 10
    elevation_batch_size: int = 100
    online_source_concurrency: int = 4
    overpass_url: str = "https://overpass-api.de/api/interpreter"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> str | list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
