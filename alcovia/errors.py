"""The one exception type tools raise; the HTTP layer turns it into {"ok": false, ...}."""

FORBIDDEN = "forbidden"
NOT_FOUND = "not_found"
INVALID = "invalid_request"
CLARIFY = "needs_clarification"


class ToolError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message
