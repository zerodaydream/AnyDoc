class AppError(Exception):
    """Error with a stable machine code and a user-facing message. Never include document content."""

    status_code = 400
    extra: dict[str, object] = {}  # more fields for the error body (a quota's limit and reset time)
    headers: dict[str, str] | None = None  # response headers (Retry-After)

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class NotFound(AppError):
    status_code = 404

    def __init__(self, what: str = "Document") -> None:
        super().__init__("not_found", f"{what} not found.")


class Unauthorized(AppError):
    status_code = 401

    def __init__(self, code: str = "unauthorized", message: str = "Sign in to continue.") -> None:
        super().__init__(code, message)


class Forbidden(AppError):
    status_code = 403


class Conflict(AppError):
    status_code = 409


class RateLimited(AppError):
    """Too many requests in a short time: 429 with Retry-After, in seconds."""

    status_code = 429

    def __init__(self, retry_after: int = 60) -> None:
        wait = "a moment" if retry_after < 90 else f"{-(-retry_after // 60)} minutes"
        super().__init__("rate_limited", f"Too many requests. Try again in {wait}.")
        self.extra = {"retry_after": retry_after}
        self.headers = {"Retry-After": str(retry_after)}


class InvalidFile(AppError):
    """Deterministic file problem: never retried."""

    status_code = 422


class TransientError(Exception):
    """Retryable infrastructure failure (rate limit, timeout)."""


class StorageUnavailable(TransientError, AppError):
    """File storage (Drive or R2) is unreachable, rate-limited or not configured. Retried by the worker."""

    status_code = 503

    def __init__(
        self, code: str = "storage_unavailable", message: str = "File storage is unavailable. Try again."
    ) -> None:
        AppError.__init__(self, code, message)
