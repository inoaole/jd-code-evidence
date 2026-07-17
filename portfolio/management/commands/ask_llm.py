from django.core.management.base import BaseCommand, CommandError

from portfolio.services.factory import get_chat_model


class Command(BaseCommand):
    help = "Ask the configured LLM without GitHub retrieval, for the workshop comparison."

    def add_arguments(self, parser):
        parser.add_argument("question", nargs="+")

    def handle(self, *args, **options):
        question = " ".join(options["question"])
        try:
            response = get_chat_model().invoke(question)
        except Exception as exc:
            raise CommandError("LLM 호출에 실패했습니다. Upstage key와 credit을 확인하세요.") from exc
        self.stdout.write(str(response.content))
