from fastapi import Request
from fastapi.responses import JSONResponse


class Problem(Exception):
    def __init__(
        self, status: int, code: str, message: str, *, headers=None, detail=None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.content = {"error": {"code": code, "message": message, **(detail or {})}}
        self.headers = headers


async def respond(request: Request, error: Problem) -> JSONResponse:
    return JSONResponse(error.content, error.status, headers=error.headers)


def missing() -> Problem:
    return Problem(404, "not_found", "The requested record is unavailable.")
