from pathlib import Path
from uuid import uuid4

import chromadb
from chromadb.config import Settings as ChromaSettings

from django.conf import settings as django_settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from config.secret_key import validate_secret_key
from portfolio.errors import WorkshopError
from portfolio.services.factory import get_chat_model, get_embeddings, get_github_client, get_settings
from portfolio.services.model_errors import public_upstage_error


def _require_live_configuration(settings) -> None:
    if not Path(".env").is_file():
        raise CommandError(
            ".env 파일이 없습니다. `cp .env.example .env` 후 개인 key를 입력하세요."
        )
    missing = []
    if not settings.use_sample_github and settings.github_token is None:
        missing.append("GITHUB_TOKEN")
    if settings.upstage_api_key is None:
        missing.append("UPSTAGE_API_KEY")
    if missing:
        names = ", ".join(missing)
        raise CommandError(f".env의 필수 key가 비어 있습니다: {names}")


def _upstage_command_error(stage: str, error: Exception) -> CommandError:
    public = error if isinstance(error, WorkshopError) else public_upstage_error(error)
    return CommandError(f"{stage} 점검 실패: {public.public_message}")


class Command(BaseCommand):
    help = "Check workshop dependencies and optional live API credentials without printing secrets."

    def add_arguments(self, parser):
        parser.add_argument("--offline", action="store_true")

    def handle(self, *args, **options):
        settings = get_settings()
        try:
            validate_secret_key(django_settings.SECRET_KEY, "Django SECRET_KEY")
        except ImproperlyConfigured as error:
            raise CommandError(
                "Django secret key 점검 실패: DJANGO_SECRET_KEY 또는 "
                ".workshop 권한을 확인하세요."
            ) from error
        self.stdout.write("✓ Django secret key")
        if not options["offline"]:
            _require_live_configuration(settings)
        try:
            settings.chroma_path.mkdir(parents=True, exist_ok=True)
            chroma = chromadb.PersistentClient(
                path=str(settings.chroma_path),
                settings=ChromaSettings(anonymized_telemetry=False),
            )
            collection_name = f"workshop-check-{uuid4()}"
            collection = chroma.create_collection(collection_name)
            try:
                collection.upsert(
                    ids=["probe"], documents=["workshop check"], embeddings=[[1.0, 0.0]]
                )
                if collection.get(ids=["probe"])["ids"] != ["probe"]:
                    raise RuntimeError("Chroma probe document was not readable")
            finally:
                chroma.delete_collection(collection_name)
        except Exception as exc:
            raise CommandError("Chroma local storage check failed. 폴더 권한을 확인하세요.") from exc
        self.stdout.write("✓ Chroma writable")
        if options["offline"]:
            self.stdout.write(self.style.SUCCESS("Ready for workshop (offline)"))
            return
        try:
            remaining, limit = get_github_client().check_rate_limit()
        except WorkshopError as error:
            raise CommandError(f"GitHub API 점검 실패: {error.public_message}") from error
        except Exception as error:
            raise CommandError(
                "GitHub API 점검 실패: Token 인증 또는 네트워크를 확인해주세요."
            ) from error
        self.stdout.write(f"✓ GitHub API ({remaining}/{limit})")
        try:
            get_embeddings().embed_query("workshop check")
        except Exception as error:
            raise _upstage_command_error("Upstage Embedding", error) from error
        self.stdout.write("✓ Upstage Embedding")
        try:
            response = get_chat_model().invoke("한 단어로 준비 완료라고 답하세요.")
            if not str(response.content).strip():
                raise RuntimeError("empty chat response")
        except Exception as error:
            raise _upstage_command_error("Upstage Chat", error) from error
        self.stdout.write("✓ Upstage Chat")
        self.stdout.write(self.style.SUCCESS("Ready for workshop"))
