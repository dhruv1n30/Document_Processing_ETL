from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """App settings. Values come from the .env file (or environment variables)."""

    model_config = SettingsConfigDict(env_file=BASE_DIR / '.env', extra='ignore')

    APP_NAME: str = 'Document Processing ETL'
    DEBUG: bool = False

    # Gemini (free tier) -- the key and model name live in .env
    GEMINI_API_KEY: str
    MODEL_NAME: str

    # Our own client-side quota guard. Google does not publish a guaranteed number for the free tier
    # (it is per project, resets at midnight Pacific, and can change), so these defaults are
    # deliberately far BELOW the ~15 RPM / 250k TPM / 500 RPD reported for flash-lite models.
    # Your real limits: Google AI Studio -> Rate limits. Raise these only if that page says so.
    GEMINI_RPM: int = 8
    GEMINI_TPM: int = 150_000
    GEMINI_DAILY_LIMIT: int = 100

    # Storage
    DATA_DIR: Path = BASE_DIR / 'data'
    DB_PATH: Path = BASE_DIR / 'data' / 'etl.db'

    # Ingestion
    RUN_WORKER: bool = True  # False = API only; run `python -m app.pipeline.worker` separately
    MAX_ATTEMPTS: int = 5  # automatic retries before a document is marked failed
    MAX_VISION_PAGES_PER_DOC: int = 20  # cap on Gemini page-image calls per document
    MAX_UPLOAD_MB: int = 50
    MAX_PAGES_PER_DOC: int = 300  # longer files are rejected at upload
    MAX_IMAGE_PIXELS: int = 50_000_000  # images above this are rejected (a tiny file can hold a huge bitmap)

    # Security: only these Host headers are served (blocks DNS rebinding). Add your hostname if you deploy it.
    ALLOWED_HOSTS: list[str] = ['localhost', '127.0.0.1']

    # Q&A
    TEXT_CHUNKS_PER_DOC: int = 5
    TABLE_CHUNKS_PER_DOC: int = 3


settings = Settings()
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
(settings.DATA_DIR / 'uploads').mkdir(exist_ok=True)
