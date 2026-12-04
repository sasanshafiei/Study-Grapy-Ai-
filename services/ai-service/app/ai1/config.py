from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/studygraph"
    embed_model: str = "intfloat/multilingual-e5-small"
    rerank_model: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    fts_config: str = "english"
    llm_model: str = "claude-sonnet-4-6"
    prompt_version: str = "v0.1"
    core_api_url: str = "http://core-api:8000"
    core_api_token: str = ""
    class_weight: float = 1.5
    rrf_k: int = 60
    candidates_per_list: int = 30
    rerank_top: int = 30
    keep: int = 8
    min_class: int = 3
    max_external: int = 3
    web_threshold: float = 0.35
    ground_threshold: float = 0.10
    topic_tag_threshold: float = 0.82


settings = Settings()
