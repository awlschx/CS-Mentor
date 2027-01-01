from functools import lru_cache
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用全局强类型配置."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # 基础应用信息
    APP_NAME: str = "CS-Mentor"
    APP_ENV: str = "development"
    DEBUG: bool = True
    API_V1_PREFIX: str = "/api/v1"

    # JWT 认证
    SECRET_KEY: str = "change-this-to-a-secure-random-secret-key-at-least-32-chars"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440
    JWT_ALGORITHM: str = "HS256"

    # PostgreSQL + pgvector (默认 5433 避免与本机已有 5432 PostgreSQL 服务冲突)
    POSTGRES_HOST: str = "127.0.0.1"
    POSTGRES_PORT: int = 5433
    POSTGRES_USER: str = "cs_mentor"
    POSTGRES_PASSWORD: str = "cs_mentor_dev"
    POSTGRES_DB: str = "cs_mentor"

    # Redis
    REDIS_URL: str = "redis://127.0.0.1:6379/0"
    RATE_LIMIT_ENABLED: bool = True
    AI_RATE_LIMIT_PER_MINUTE: int = 20

    # Chat LLM (OpenAI 兼容接口: DeepSeek / 硅基流动 / 阿里百炼 / OpenAI)
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.deepseek.com/v1"
    LLM_MODEL: str = "deepseek-chat"
    LLM_TEMPERATURE: float = 0.2

    # Embedding 模型 (独立配置，支持 DeepSeek + 硅基流动/百炼 组合)
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_BASE_URL: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    EMBEDDING_MODEL: str = "text-embedding-v3"
    EMBEDDING_DIM: int = 1024

    # Rerank 模型 (可选)
    RERANK_ENABLED: bool = True
    RERANK_API_KEY: str = ""
    RERANK_BASE_URL: str = "https://api.siliconflow.cn/v1"
    RERANK_MODEL: str = "BAAI/bge-reranker-v2-m3"

    # 语音识别 ASR 模型 (模拟面试语音输入转文字，兼容 OpenAI /audio/transcriptions 协议)
    ASR_API_KEY: str = ""
    ASR_BASE_URL: str = "https://api.siliconflow.cn/v1"
    ASR_MODEL: str = "FunAudioLLM/SenseVoiceSmall"

    # Agent 可观测性 (Langfuse 可选配置，未配置时使用本地内存环形指标面板)
    LANGFUSE_PUBLIC_KEY: str = ""
    LANGFUSE_SECRET_KEY: str = ""
    LANGFUSE_HOST: str = "https://cloud.langfuse.com"

    @property
    def sqlalchemy_database_uri(self) -> str:
        pwd = quote_plus(self.POSTGRES_PASSWORD)
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{pwd}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def psycopg_database_uri(self) -> str:
        """供 LangGraph AsyncPostgresSaver 使用的 psycopg v3 连接串."""
        pwd = quote_plus(self.POSTGRES_PASSWORD)
        return (
            f"postgresql://{self.POSTGRES_USER}:{pwd}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def effective_embedding_api_key(self) -> str:
        if self.EMBEDDING_API_KEY and self.EMBEDDING_API_KEY.strip():
            return self.EMBEDDING_API_KEY.strip()
        if self.EMBEDDING_BASE_URL.rstrip("/") == self.LLM_BASE_URL.rstrip("/"):
            return (self.LLM_API_KEY or "").strip()
        return ""

    @property
    def effective_rerank_api_key(self) -> str:
        if self.RERANK_API_KEY and self.RERANK_API_KEY.strip():
            return self.RERANK_API_KEY.strip()
        if (
            self.EMBEDDING_API_KEY
            and self.EMBEDDING_API_KEY.strip()
            and self.RERANK_BASE_URL.rstrip("/") == self.EMBEDDING_BASE_URL.rstrip("/")
        ):
            return self.EMBEDDING_API_KEY.strip()
        if self.RERANK_BASE_URL.rstrip("/") == self.LLM_BASE_URL.rstrip("/"):
            return (self.LLM_API_KEY or "").strip()
        return ""

    @property
    def effective_asr_api_key(self) -> str:
        if self.ASR_API_KEY and self.ASR_API_KEY.strip():
            return self.ASR_API_KEY.strip()
        target_base = self.ASR_BASE_URL.rstrip("/")
        for candidate_key, candidate_base in (
            (self.RERANK_API_KEY, self.RERANK_BASE_URL),
            (self.EMBEDDING_API_KEY, self.EMBEDDING_BASE_URL),
            (self.LLM_API_KEY, self.LLM_BASE_URL),
        ):
            if (
                candidate_key
                and candidate_key.strip()
                and candidate_base.rstrip("/") == target_base
            ):
                return candidate_key.strip()
        return ""

    @property
    def has_llm_key(self) -> bool:
        return bool(self.LLM_API_KEY and self.LLM_API_KEY.strip())

    @property
    def has_embedding_key(self) -> bool:
        return bool(self.effective_embedding_api_key)

    @property
    def has_rerank_key(self) -> bool:
        return bool(self.RERANK_ENABLED and self.effective_rerank_api_key)

    @property
    def has_asr_key(self) -> bool:
        return bool(self.effective_asr_api_key)

    @property
    def has_langfuse_config(self) -> bool:
        return bool(
            self.LANGFUSE_PUBLIC_KEY
            and self.LANGFUSE_PUBLIC_KEY.strip()
            and self.LANGFUSE_SECRET_KEY
            and self.LANGFUSE_SECRET_KEY.strip()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
