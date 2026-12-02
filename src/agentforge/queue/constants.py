"""Stable task type/version identifiers for queue payloads."""

TASK_VERSION = 1
TASK_MODEL_PROBE = "model.probe"
TASK_MODEL_CALL = "model.call"
TASK_APPROVAL_FORWARD = "approval.forward"

# Outbox intent_type values
INTENT_MODEL_PROBE = "model.probe.v1"
INTENT_MODEL_CALL = "model.call.v1"
INTENT_APPROVAL_FORWARD = "approval.forward.v1"

QUEUE_SCHEMA = "queue"
DEFAULT_QUEUE_NAME = "agentforge"

CONTROL_QUEUE_NAME = "agentforge-control"
DRIVER_QUEUE_NAME = "agentforge-driver"

INTENT_DRIVER_WAKE = "driver.wake"
INTENT_WORKSPACE_PREPARE = "workspace.prepare"
INTENT_RECOVERY_INSPECT = "recovery.inspect"

# D14 retrieval / context intents
INTENT_RETRIEVAL_INDEX_BUILD = "retrieval.index_build"
INTENT_RETRIEVAL_REBUILD = "retrieval.rebuild"
INTENT_CONTEXT_PACK_BUILD = "context.pack_build"
INTENT_CONTEXT_SUMMARY_BUILD = "context.summary_build"
INTENT_CONTEXT_INVALIDATE = "context.invalidate"

RETRIEVAL_INTENTS = frozenset(
    {
        INTENT_RETRIEVAL_INDEX_BUILD,
        INTENT_RETRIEVAL_REBUILD,
        INTENT_CONTEXT_PACK_BUILD,
        INTENT_CONTEXT_SUMMARY_BUILD,
        INTENT_CONTEXT_INVALIDATE,
    }
)

# D16 MCP tooling
INTENT_MCP_OPERATION = "mcp.operation.v1"
MCP_INTENTS = frozenset({INTENT_MCP_OPERATION})

# D17 builtin executor session intents (payload: session/step/epoch refs only)
INTENT_BUILTIN_SESSION_STEP = "builtin.session.step.v1"
INTENT_BUILTIN_SESSION_WAKE = "builtin.session.wake.v1"
INTENT_BUILTIN_SESSION_STOP = "builtin.session.stop.v1"
BUILTIN_INTENTS = frozenset(
    {
        INTENT_BUILTIN_SESSION_STEP,
        INTENT_BUILTIN_SESSION_WAKE,
        INTENT_BUILTIN_SESSION_STOP,
    }
)
