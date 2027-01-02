"""Shared errors for Ego Lite browser discovery."""


class WebSearchError(RuntimeError):
    def __init__(self, provider: str, message: str, *, error_type: str = "provider",
                 retryable: bool = False, status_code: int | None = None):
        super().__init__(message)
        self.provider = provider
        self.error_type = error_type
        self.retryable = retryable
        self.status_code = status_code
