class WorkshopError(Exception):
    def __init__(self, code: str, public_message: str, *, status: int = 400):
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message
        self.status = status


class WorkshopStepIncomplete(WorkshopError):
    def __init__(self, step: str):
        super().__init__(
            "workshop_step_incomplete",
            f"{step} 실습 코드를 먼저 완성해주세요.",
            status=501,
        )
