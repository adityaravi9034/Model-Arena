from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Postgres
    DATABASE_URL: str = "postgresql+asyncpg://modelarena:modelarena_secret@postgres:5432/modelarena"

    # Redis
    REDIS_URL: str = "redis://redis:6379/0"

    # MinIO / S3
    MINIO_ROOT_USER: str = "minioadmin"
    MINIO_ROOT_PASSWORD: str = "minioadmin_secret"
    MINIO_ENDPOINT: str = "minio:9000"

    # JWT
    JWT_SECRET: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    class Config:
        env_file = ".env"


settings = Settings()
