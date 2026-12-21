class UpworkError(Exception):
    """A message that is safe to show, plus what the caller needs to react."""

    def __init__(self, message: str, *, code: str = "", retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after

    @property
    def needs_policy_ack(self) -> bool:
        return "policy" in self.code.lower() or "acknowledge_policy" in str(self)


class NotConnected(UpworkError):
    """No usable Upwork sign-in."""


class OutcomeUnknown(UpworkError):
    """The request may or may not have been carried out."""
