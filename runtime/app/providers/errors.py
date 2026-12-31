"""Provider adapter errors with safe, non-secret messages."""

from __future__ import annotations


class ProviderError(Exception):
    """Raised for provider configuration, network, and response failures."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int | None = None,
        retryable: bool = False,
        approval_id: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
        self.approval_id = approval_id

    def as_dict(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message, "status": self.status, "retryable": self.retryable}
