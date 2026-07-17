import json

from django import forms

from portfolio.domain import ChatTurn


CONVERSATION_ACTIONS = (
    ("confirm_replace", "confirm_replace"),
    ("confirm_private", "confirm_private"),
    ("cancel", "cancel"),
    ("start_jd", "start_jd"),
)


class MessageForm(forms.Form):
    message = forms.CharField(required=False, max_length=20_000)
    action = forms.ChoiceField(required=False, choices=CONVERSATION_ACTIONS)
    history = forms.CharField(required=False, max_length=60_000)

    def clean_action(self) -> str | None:
        return self.cleaned_data.get("action") or None

    def clean_history(self) -> list[ChatTurn]:
        raw = self.cleaned_data.get("history") or "[]"
        try:
            values = json.loads(raw)
            if not isinstance(values, list):
                raise ValueError("history must be a list")
            return [ChatTurn.model_validate(item) for item in values][-6:]
        except (TypeError, ValueError) as exc:
            raise forms.ValidationError("대화 기록 형식이 올바르지 않습니다.") from exc

    def clean(self):
        cleaned = super().clean()
        message = cleaned.get("message", "")
        action = cleaned.get("action")
        if not message and not action:
            raise forms.ValidationError("메시지 또는 동작을 입력해주세요.")
        if message and action:
            raise forms.ValidationError("동작을 선택할 때 메시지를 함께 보낼 수 없습니다.")
        return cleaned
