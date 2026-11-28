from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkshopSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    github_token: SecretStr | None = Field(default=None, validation_alias="GITHUB_TOKEN")
    use_sample_github: bool = Field(False, validation_alias="USE_SAMPLE_GITHUB")
    upstage_api_key: SecretStr | None = Field(default=None, validation_alias="UPSTAGE_API_KEY")
    upstage_chat_model: str = Field("solar-pro-4", validation_alias="UPSTAGE_CHAT_MODEL")
    upstage_embedding_model: str = Field(
        "solar-embedding-1-large", validation_alias="UPSTAGE_EMBEDDING_MODEL"
    )
    chroma_path: Path = Field(Path(".workshop/chroma"), validation_alias="CHROMA_PATH")

    @field_validator("github_token", "upstage_api_key", mode="before")
    @classmethod
    def blank_secret_to_none(cls, value: object) -> object:
        return None if value == "" else value

    def public_status(self, *, indexed: bool = False) -> dict[str, str]:
        return {
            "github": "configured" if self.github_token else "public_only",
            "upstage": "configured" if self.upstage_api_key else "missing",
            "chroma": "indexed" if indexed else "not_indexed",
        }
