STATUS = {
    "INVALID_INTENT": 400,
    "INVALID_CONFIG": 400,
    "RACK_NOT_FOUND": 404,
    "SLOT_NOT_FOUND": 404,
    "RACK_BUSY": 409,
    "RACK_ALARMED": 409,
    "SAFETY_VIOLATION": 422,
    "UNSUPPORTED_IN_DRIVER": 501,
    "HARDWARE_EXECUTION_ERROR": 503,
}


class GatewayError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.status = STATUS[code]

    def body(self, trace_id: str) -> dict[str, object]:
        return {
            "error": {"code": self.code, "message": str(self), "trace_id": trace_id, "details": {}}
        }
