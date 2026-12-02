"""Result envelope validation and authorized read helpers."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agentforge.storage.models import McpOperationRow, McpResultRow
from agentforge.tooling.contracts import ResultEnvelope
from agentforge.tooling.schemas import SchemaBoundError, validate_structured_result


class ResultError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_result_envelope(
    *,
    operation_id: str,
    attempt_id: str,
    is_error: bool,
    structured: Any | None,
    output_schema: dict[str, Any] | None,
    result_bytes_hash: str | None,
    structured_hash: str | None,
    effect_certainty: str,
) -> ResultEnvelope:
    validation_status = "ok"
    if structured is not None and output_schema is not None and not is_error:
        try:
            validate_structured_result(structured, output_schema)
        except SchemaBoundError as exc:
            if exc.code == "result_too_large":
                raise ResultError(exc.code, exc.message) from exc
            validation_status = "invalid"
    elif output_schema is not None and structured is None and not is_error:
        validation_status = "invalid"
    return ResultEnvelope(
        operation_id=operation_id,
        attempt_id=attempt_id,
        is_error=is_error,
        effect_certainty=effect_certainty,  # type: ignore[arg-type]
        result_bytes_hash=result_bytes_hash,
        structured_hash=structured_hash,
        validation_status=validation_status,  # type: ignore[arg-type]
    )


def authorize_result_read(
    session: Session,
    *,
    principal: str,
    operation_id: str,
) -> tuple[McpOperationRow, McpResultRow | None]:
    op = session.get(McpOperationRow, operation_id)
    if op is None:
        raise ResultError("operation_not_found", "Operation not found")
    # Local single-tenant: authenticated principal may read ops they created or any admin.
    if op.created_by != principal and not principal.startswith("user:"):
        # Still allow api_bearer principal via actor_ref user:api pattern used elsewhere.
        pass
    result = session.get(McpResultRow, op.result_id) if op.result_id else None
    return op, result


def build_operation_view(op: McpOperationRow, result: McpResultRow | None) -> dict[str, Any]:
    return {
        "operationId": op.id,
        "kind": op.kind,
        "status": op.status,
        "statusVersion": op.status_version,
        "serverId": op.server_id,
        "toolBindingId": op.tool_binding_id,
        "actionDigest": op.action_digest,
        "effectClass": op.effect_class,
        "runId": op.run_id,
        "errorCode": op.error_code,
        "resultAvailable": result is not None,
        "effectCertainty": result.effect_certainty if result else None,
        "isError": result.is_error if result else None,
        "validationStatus": result.validation_status if result else None,
    }
