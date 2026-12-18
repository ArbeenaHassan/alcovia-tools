"""Framework-free request handling: one function in, one JSON-able dict out."""
import threading

from .access import identify
from .errors import INVALID, NOT_FOUND, ToolError
from .registry import BY_NAME, public_catalogue
from .store import Store


class Service:
    def __init__(self, data_dir, log_path):
        self.store = Store(data_dir, log_path)
        self._lock = threading.Lock()  # actions read-then-write shared state; serialise them

    def catalogue(self):
        return {"tools": public_catalogue()}

    def reset(self):
        with self._lock:
            self.store.reset()
        return {"ok": True, "data": {"reset": True}}

    def call(self, tool_name, body):
        try:
            tool = BY_NAME.get(tool_name)
            if not tool:
                raise ToolError(NOT_FOUND, f"Unknown tool '{tool_name}'. See GET /tools.")
            if not isinstance(body, dict):
                raise ToolError(INVALID, "Request body must be a JSON object.")
            args = body.get("args", {})
            if args is None:
                args = {}
            if not isinstance(args, dict):
                raise ToolError(INVALID, "args must be a JSON object.")
            with self._lock:
                caller = identify(self.store, body.get("caller_id"), body.get("role"))
                return {"ok": True, "data": tool["fn"](self.store, caller, args)}
        except ToolError as e:
            return {"ok": False, "error": {"code": e.code, "message": e.message}}
