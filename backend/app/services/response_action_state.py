from fastapi import HTTPException, status


EXECUTABLE_STATUS = "APPROVED"
RUNNING_STATUS = "RUNNING"
SUCCEEDED_STATUS = "SUCCEEDED"
FAILED_STATUS = "FAILED"
EXECUTION_CLAIMED_STATUS = "CLAIMED"
EXECUTION_SUCCEEDED_STATUS = "SUCCEEDED"
EXECUTION_FAILED_STATUS = "FAILED"
EXECUTION_UNCERTAIN_STATUS = "UNCERTAIN"


def ensure_executable(current_status: str) -> None:
    if current_status != EXECUTABLE_STATUS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only approved actions can be executed",
        )
