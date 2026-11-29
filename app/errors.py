class AppError(Exception):
    status = 500
    code = "INTERNAL_ERROR"

    def __init__(self, message: str = ""):
        super().__init__(message)
        self.message = message or self.code


class ValidationFailed(AppError):
    status, code = 422, "VALIDATION_ERROR"


class Unauthenticated(AppError):
    status, code = 401, "UNAUTHENTICATED"


class NotFound(AppError):
    status, code = 404, "NOT_FOUND"


class NoCapacity(AppError):
    status, code = 409, "NO_CAPACITY"


class HoldMismatch(AppError):
    status, code = 409, "HOLD_MISMATCH"


class HoldExpired(AppError):
    status, code = 410, "HOLD_EXPIRED"
