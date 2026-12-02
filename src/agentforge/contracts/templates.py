"""YAML template import/export contracts (v1/v2 legacy + v3 portable)."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, Field, field_validator, model_validator

from agentforge.contracts.artifacts import Criterion, ValidatorSpec
from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import (
    ArtifactKind,
    ExecutionProfile,
    FailurePolicy,
    OpaqueId,
    RelativePath,
    RunMode,
    ShortText,
    normalize_relative_path,
)
from agentforge.contracts.providers import DecimalStr
from agentforge.contracts.stages import GatePolicy

_PARAM_SLOT_ONLY = re.compile(r"^\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}$")
_PARAM_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def validate_path_slot(value: str) -> str:
    """Fixed relative path, or a whole-field ``{{param}}`` of type relative_path."""
    if _PARAM_SLOT_ONLY.fullmatch(value):
        return value
    return normalize_relative_path(value)


PathSlot = Annotated[str, AfterValidator(validate_path_slot)]


def _ascii_param_name(value: str) -> str:
    if not _PARAM_NAME.fullmatch(value):
        raise ValueError("Parameter names must be ASCII identifiers")
    return value


TemplateParameterName = Annotated[str, AfterValidator(_ascii_param_name)]


JsonScalar = str | int | bool | None
JsonConfigValue = JsonScalar | list[JsonScalar] | dict[str, JsonScalar]


def _validate_json_config(value: dict[str, Any]) -> dict[str, JsonConfigValue]:
    if len(value) > 32:
        raise ValueError("Config may contain at most 32 keys")
    out: dict[str, JsonConfigValue] = {}
    for key, item in value.items():
        if not isinstance(key, str) or len(key) > 128:
            raise ValueError("Config keys must be short strings")
        if isinstance(item, bool | int | str) or item is None:
            if isinstance(item, str) and len(item) > 16_384:
                raise ValueError("Config string values are too long")
            out[key] = item
            continue
        if isinstance(item, list):
            if len(item) > 64:
                raise ValueError("Config list values are too long")
            cleaned: list[JsonScalar] = []
            for entry in item:
                if isinstance(entry, bool | int | str) or entry is None:
                    if isinstance(entry, str) and len(entry) > 512:
                        raise ValueError("Config list string entries are too long")
                    cleaned.append(entry)
                else:
                    raise ValueError("Config lists may only contain JSON scalars")
            out[key] = cleaned
            continue
        if isinstance(item, dict):
            if len(item) > 32:
                raise ValueError("Nested config objects are too large")
            nested: dict[str, JsonScalar] = {}
            for nested_key, nested_val in item.items():
                if not isinstance(nested_key, str) or len(nested_key) > 128:
                    raise ValueError("Nested config keys must be short strings")
                if isinstance(nested_val, bool | int | str) or nested_val is None:
                    if isinstance(nested_val, str) and len(nested_val) > 512:
                        raise ValueError("Nested config strings are too long")
                    nested[nested_key] = nested_val
                else:
                    raise ValueError("Nested config values must be JSON scalars")
            out[key] = nested
            continue
        raise ValueError("Config values must be JSON scalars, scalar lists, or shallow objects")
    return out


class TemplateParameterSpec(ContractModel):
    type: Literal["string", "integer", "boolean"]
    required: bool = Field(strict=True)
    description: str | None = Field(default=None, max_length=512)


class TemplateRoleSpec(ContractModel):
    id: OpaqueId
    responsibilities: ShortText | None = None
    required_capabilities: list[ShortText] = Field(min_length=1, max_length=32)
    read_scopes: list[RelativePath] = Field(default_factory=list, max_length=32)
    write_scopes: list[RelativePath] = Field(default_factory=list, max_length=32)
    independent_review: bool = Field(default=False, strict=True)


class TemplateStageSpec(ContractModel):
    id: OpaqueId
    gate_policy: GatePolicy = "stage_atomic"
    required_review_roles: list[OpaqueId] = Field(default_factory=list, max_length=16)
    max_repair_rounds: int = Field(default=3, ge=0, le=10, strict=True)
    depends_on: list[OpaqueId] = Field(default_factory=list, max_length=16)


class TemplateWorkPackageBrief(ContractModel):
    id: OpaqueId
    stage_id: OpaqueId
    owner_role_id: OpaqueId
    objective: ShortText
    depends_on: list[OpaqueId] = Field(default_factory=list, max_length=32)
    output_kinds: list[str] = Field(default_factory=list, max_length=8)


class TemplateDocument(ContractModel):
    """schemaVersion 2: roles, stages, gates required. Legacy v1 must migrate explicitly."""

    schema_version: Literal["2"] = "2"
    name: ShortText
    parameters: dict[str, TemplateParameterSpec] = Field(default_factory=dict)
    routing_mode: RunMode = "auto"
    execution_profile: ExecutionProfile = "container"
    failure_policy: FailurePolicy = "dependency-aware"
    max_repair_rounds: int = Field(default=3, ge=0, le=10, strict=True)
    roles: list[TemplateRoleSpec] = Field(min_length=1, max_length=32)
    stages: list[TemplateStageSpec] = Field(min_length=1, max_length=32)
    work_packages: list[TemplateWorkPackageBrief] = Field(min_length=1, max_length=32)
    assignments_required: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def consistent_template(self) -> Self:
        role_ids = {item.id for item in self.roles}
        if len(role_ids) != len(self.roles):
            raise ValueError("Template role IDs must be unique")
        stage_ids = {item.id for item in self.stages}
        if len(stage_ids) != len(self.stages):
            raise ValueError("Template stage IDs must be unique")
        for stage in self.stages:
            if stage.id in stage.depends_on:
                raise ValueError("Template stage cannot depend on itself")
            if not set(stage.depends_on) <= stage_ids:
                raise ValueError("Template stage dependsOn references unknown stages")
            if not set(stage.required_review_roles) <= role_ids:
                raise ValueError("Template stage review roles must exist in roles")
        wp_ids = {item.id for item in self.work_packages}
        if len(wp_ids) != len(self.work_packages):
            raise ValueError("Template work package IDs must be unique")
        for item in self.work_packages:
            if item.id in item.depends_on:
                raise ValueError("Template work package cannot depend on itself")
            if not set(item.depends_on) <= wp_ids:
                raise ValueError("Template dependsOn references unknown work packages")
            if item.stage_id not in stage_ids:
                raise ValueError("Template work package stageId must reference a stage")
            if item.owner_role_id not in role_ids:
                raise ValueError("Template work package ownerRoleId must reference a role")
        return self


class TemplateDocumentV1Legacy(ContractModel):
    """Read-only legacy shape. Import must explicitly migrate to schemaVersion 2 proposals."""

    schema_version: Literal["1"] = "1"
    name: ShortText
    parameters: dict[str, TemplateParameterSpec] = Field(default_factory=dict)
    routing_mode: RunMode = "auto"
    execution_profile: ExecutionProfile = "container"
    failure_policy: FailurePolicy = "dependency-aware"
    max_repair_rounds: int = Field(default=3, ge=0, le=10, strict=True)
    work_packages: list[dict[str, Any]] = Field(min_length=1, max_length=32)


class TemplateParameterSpecV3(ContractModel):
    type: Literal["string", "integer", "boolean", "relative_path"]
    required: bool = Field(strict=True)
    description: str | None = Field(default=None, max_length=512)
    default: str | int | bool | None = None
    enum: list[str] | None = Field(default=None, max_length=64)
    min_length: int | None = Field(default=None, ge=0, le=16_384, strict=True)
    max_length: int | None = Field(default=None, ge=1, le=16_384, strict=True)
    minimum: int | None = Field(default=None, strict=True)
    maximum: int | None = Field(default=None, strict=True)

    @model_validator(mode="after")
    def typed_constraints(self) -> Self:
        if self.enum is not None:
            if self.type != "string":
                raise ValueError("enum is only valid for string parameters")
            if len(set(self.enum)) != len(self.enum):
                raise ValueError("enum values must be unique")
            for item in self.enum:
                if len(item) > 512:
                    raise ValueError("enum values must be short strings")
        if self.type != "string" and (self.min_length is not None or self.max_length is not None):
            raise ValueError("minLength/maxLength only apply to string parameters")
        if self.type != "integer" and (self.minimum is not None or self.maximum is not None):
            raise ValueError("minimum/maximum only apply to integer parameters")
        if (
            self.min_length is not None
            and self.max_length is not None
            and self.min_length > self.max_length
        ):
            raise ValueError("minLength cannot exceed maxLength")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("minimum cannot exceed maximum")
        if "default" in self.model_fields_set and self.default is not None:
            if self.type == "string" and not isinstance(self.default, str):
                raise ValueError("string default must be a string")
            if self.type == "integer" and not isinstance(self.default, int):
                raise ValueError("integer default must be an integer")
            if self.type == "boolean" and not isinstance(self.default, bool):
                raise ValueError("boolean default must be a boolean")
            if self.type == "relative_path":
                if not isinstance(self.default, str):
                    raise ValueError("relative_path default must be a string")
                normalize_relative_path(self.default)
            if self.type == "string" and isinstance(self.default, str):
                if self.min_length is not None and len(self.default) < self.min_length:
                    raise ValueError("default shorter than minLength")
                if self.max_length is not None and len(self.default) > self.max_length:
                    raise ValueError("default longer than maxLength")
                if self.enum is not None and self.default not in self.enum:
                    raise ValueError("default must be one of enum values")
            if self.type == "integer" and isinstance(self.default, int):
                if isinstance(self.default, bool):
                    raise ValueError("integer default must be an integer")
                if self.minimum is not None and self.default < self.minimum:
                    raise ValueError("default below minimum")
                if self.maximum is not None and self.default > self.maximum:
                    raise ValueError("default above maximum")
        elif "default" in self.model_fields_set and self.default is None:
            # Explicit null default is allowed only for optional parameters.
            if self.required:
                raise ValueError("required parameters cannot default to null")
        return self


class TemplateInputSlot(ContractModel):
    type: Literal["artifact", "text", "directory"]
    required: bool = Field(strict=True)
    description: str | None = Field(default=None, max_length=512)


class TemplateDefaults(ContractModel):
    routing_mode: RunMode = "team"
    execution_requirement: ExecutionProfile = "container"
    failure_policy: FailurePolicy = "dependency-aware"
    max_repair_rounds: int = Field(default=3, ge=0, le=10, strict=True)


class TemplateRoleBlueprint(ContractModel):
    id: OpaqueId
    responsibilities: ShortText
    required_capabilities: list[ShortText] = Field(min_length=1, max_length=32)
    read_scopes: list[PathSlot] = Field(default_factory=list, max_length=64)
    write_scopes: list[PathSlot] = Field(default_factory=list, max_length=64)
    independent_review: bool = Field(strict=True)


class TemplateArtifactBlueprint(ContractModel):
    id: OpaqueId
    kind: ArtifactKind
    relative_path: PathSlot
    required: bool = Field(strict=True)
    criteria: list[Criterion] = Field(min_length=1, max_length=64)
    validators: list[ValidatorSpec] = Field(min_length=1, max_length=32)
    independent_review: bool = Field(strict=True)

    @model_validator(mode="after")
    def valid_criteria(self) -> Self:
        ids = {criterion.id for criterion in self.criteria}
        if len(ids) != len(self.criteria):
            raise ValueError("Criterion IDs must be unique")
        for validator in self.validators:
            if not set(validator.criterion_ids) <= ids:
                raise ValueError("Validator references unknown criteria")
            _validate_json_config(validator.config)
        return self


class TemplateWorkPackageBlueprint(ContractModel):
    id: OpaqueId
    stage_id: OpaqueId
    owner_role_id: OpaqueId
    objective: ShortText
    depends_on: list[OpaqueId] = Field(default_factory=list, max_length=64)
    input_slots: list[OpaqueId] = Field(default_factory=list, max_length=32)
    read_scopes: list[PathSlot] = Field(default_factory=list, max_length=64)
    write_scopes: list[PathSlot] = Field(default_factory=list, max_length=64)
    policy_key: ShortText = "restricted"
    max_repair_rounds: int = Field(default=3, ge=0, le=10, strict=True)
    deliverables: list[TemplateArtifactBlueprint] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def valid_dependencies(self) -> Self:
        if self.id in self.depends_on or len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError("Dependencies must be unique and cannot include this work package")
        deliverable_ids = [item.id for item in self.deliverables]
        if len(set(deliverable_ids)) != len(deliverable_ids):
            raise ValueError("Deliverable IDs must be unique within a work package")
        return self


class TemplateStageGateBlueprint(ContractModel):
    """Portable gate policy — version is assigned by the new run, never imported."""

    policy: GatePolicy = "stage_atomic"
    required_review_roles: list[OpaqueId] = Field(default_factory=list, max_length=16)
    require_user_decision: bool = Field(default=False, strict=True)
    max_repair_rounds: int = Field(default=3, ge=0, le=10, strict=True)
    conflict_resolution: Literal["escalate_user", "unanimous", "majority"] = "escalate_user"


class TemplateStageBlueprint(ContractModel):
    id: OpaqueId
    dependencies: list[OpaqueId] = Field(default_factory=list, max_length=32)
    required_work_packages: list[OpaqueId] = Field(default_factory=list, max_length=64)
    gate_policy: TemplateStageGateBlueprint

    @model_validator(mode="after")
    def no_self_dependency(self) -> Self:
        if self.id in self.dependencies:
            raise ValueError("Stage cannot depend on itself")
        if len(set(self.dependencies)) != len(self.dependencies):
            raise ValueError("Stage dependencies must be unique")
        return self


class TemplateIntegrationCheckBlueprint(ContractModel):
    check_id: OpaqueId
    check_version: ShortText
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("config")
    @classmethod
    def bounded_config(cls, value: dict[str, Any]) -> dict[str, JsonConfigValue]:
        return _validate_json_config(value)


class TemplateIntegrationPolicyBlueprint(ContractModel):
    checks: list[TemplateIntegrationCheckBlueprint] = Field(min_length=1, max_length=32)
    required_review_roles: list[OpaqueId] = Field(default_factory=list, max_length=16)
    execution_requirement: ExecutionProfile = "container"


class TemplatePlanBlueprint(ContractModel):
    goal: ShortText
    constraints: list[ShortText] = Field(default_factory=list, max_length=32)
    roles: list[TemplateRoleBlueprint] = Field(min_length=1, max_length=32)
    work_packages: list[TemplateWorkPackageBlueprint] = Field(min_length=1, max_length=64)
    stages: list[TemplateStageBlueprint] = Field(min_length=1, max_length=32)
    integration_policy: TemplateIntegrationPolicyBlueprint | None = None


class TemplateBudgetSuggestion(ContractModel):
    """Suggestion only — never a grant, reservation, or credential reference."""

    max_tokens: int | None = Field(default=None, ge=1, strict=True)
    max_cost: DecimalStr | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=8)

    @field_validator("currency")
    @classmethod
    def currency_upper(cls, value: str | None) -> str | None:
        return None if value is None else value.upper()

    @model_validator(mode="after")
    def cost_needs_currency(self) -> Self:
        if self.max_cost is not None and self.currency is None:
            raise ValueError("currency is required when maxCost is set")
        return self


class TemplateProvenance(ContractModel):
    kind: Literal["authored", "exported", "migrated"] = "authored"
    claimed_outcome: Literal["unknown", "partial", "failed", "accepted"] = "unknown"
    note: str | None = Field(default=None, max_length=512)


class TemplateDocumentV3(ContractModel):
    """Portable collaboration template — schemaVersion 3 only."""

    schema_version: Literal["3"] = "3"
    name: ShortText
    description: str | None = Field(default=None, max_length=2048)
    parameters: dict[str, TemplateParameterSpecV3] = Field(default_factory=dict, max_length=64)
    input_slots: dict[str, TemplateInputSlot] = Field(default_factory=dict, max_length=64)
    defaults: TemplateDefaults = Field(default_factory=TemplateDefaults)
    plan: TemplatePlanBlueprint
    budget_suggestion: TemplateBudgetSuggestion | None = None
    provenance: TemplateProvenance | None = None

    @model_validator(mode="after")
    def consistent_v3(self) -> Self:
        for name in self.parameters:
            _ascii_param_name(name)
        for name in self.input_slots:
            _ascii_param_name(name)
        role_ids = {item.id for item in self.plan.roles}
        if len(role_ids) != len(self.plan.roles):
            raise ValueError("Template role IDs must be unique")
        stage_ids = {item.id for item in self.plan.stages}
        if len(stage_ids) != len(self.plan.stages):
            raise ValueError("Template stage IDs must be unique")
        wp_ids = {item.id for item in self.plan.work_packages}
        if len(wp_ids) != len(self.plan.work_packages):
            raise ValueError("Template work package IDs must be unique")
        slot_ids = set(self.input_slots)
        for stage in self.plan.stages:
            if not set(stage.dependencies) <= stage_ids:
                raise ValueError("Stage dependsOn references unknown stages")
            if not set(stage.required_work_packages) <= wp_ids:
                raise ValueError("Stage requiredWorkPackages references unknown work packages")
            if not set(stage.gate_policy.required_review_roles) <= role_ids:
                raise ValueError("Stage review roles must exist in roles")
        for item in self.plan.work_packages:
            if not set(item.depends_on) <= wp_ids:
                raise ValueError("Work package dependsOn references unknown work packages")
            if item.stage_id not in stage_ids:
                raise ValueError("Work package stageId must reference a stage")
            if item.owner_role_id not in role_ids:
                raise ValueError("Work package ownerRoleId must reference a role")
            if not set(item.input_slots) <= slot_ids:
                raise ValueError("Work package inputSlots must reference declared input slots")
            owner = next(role for role in self.plan.roles if role.id == item.owner_role_id)
            if owner.independent_review:
                raise ValueError("Independent review roles cannot own work packages")
        if self.plan.integration_policy is not None:
            if not set(self.plan.integration_policy.required_review_roles) <= role_ids:
                raise ValueError("Integration review roles must exist in roles")
        return self


class TemplateSummary(ContractModel):
    id: OpaqueId
    name: ShortText
    schema_version: Literal["1", "2", "3"] = "2"
    trust_state: Literal["untrusted", "reviewed", "rejected"]
    required_permissions: list[ShortText] = Field(default_factory=list, max_length=32)
    migration_required: bool = Field(
        default=False,
        strict=True,
        description="True when a v1/v2 template needs explicit migration before use.",
    )
    active_version: int | None = Field(default=None, ge=1, strict=True)
    active_version_id: OpaqueId | None = None
    content_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class TemplateListResponse(ContractModel):
    items: list[TemplateSummary] = Field(default_factory=list, max_length=100)
    next_cursor: str | None = Field(default=None, max_length=512)


class TemplateImportRequest(ApiInputModel):
    yaml_text: str = Field(min_length=1, max_length=200_000)
    parameters: dict[str, Any] = Field(default_factory=dict)
    migrate_from_v1: bool = Field(
        default=False,
        strict=True,
        description="When true, attempt explicit v1→v2 proposal migration (still needs user assign).",
    )

    @model_validator(mode="after")
    def bounded_parameters(self) -> Self:
        if len(self.parameters) > 64:
            raise ValueError("At most 64 template parameters are allowed")
        return self


class TemplateImportRequestV3(ApiInputModel):
    yaml_text: str = Field(min_length=1, max_length=262_144)
    existing_template_id: OpaqueId | None = None
    expected_catalog_revision: int | None = Field(default=None, ge=1, strict=True)
    display_source_name: str | None = Field(default=None, max_length=256)


class TemplateImportResponse(ContractModel):
    template_id: OpaqueId | None = None
    normalized: TemplateDocument | None = None
    errors: list[ShortText] = Field(default_factory=list, max_length=32)
    requires_permission_review: bool = Field(strict=True)
    requires_role_assignment: bool = Field(default=True, strict=True)
    migrated_from_v1: bool = Field(default=False, strict=True)


class TemplateImportResponseV3(ContractModel):
    template_id: OpaqueId
    template_version_id: OpaqueId
    version_no: int = Field(ge=1, strict=True)
    schema_version: Literal["3"] = "3"
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    hash_algo_version: ShortText
    catalog_revision: int = Field(ge=1, strict=True)


class TemplateVersionResponse(ContractModel):
    template_id: OpaqueId
    template_version_id: OpaqueId
    version_no: int = Field(ge=1, strict=True)
    schema_version: Literal["3"] = "3"
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    hash_algo_version: ShortText
    document: TemplateDocumentV3


class TemplatePreviewRequest(ApiInputModel):
    template_version_id: OpaqueId
    parameters: dict[str, str | int | bool] = Field(default_factory=dict, max_length=64)
    input_bindings: dict[str, OpaqueId] = Field(default_factory=dict, max_length=64)
    expected_status_version: int = Field(ge=0, strict=True)
    expected_plan_version: int | None = Field(default=None, ge=1, strict=True)


class TemplatePreviewResponse(ContractModel):
    preview_id: OpaqueId
    preview_kind: Literal["instantiate"] = "instantiate"
    run_id: OpaqueId
    template_version_id: OpaqueId
    preview_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    compilation_status: Literal["valid", "needs_input", "blocked", "invalid"]
    lifecycle: Literal["active", "applied", "expired", "superseded", "invalidated"]
    expires_at: str | None = None
    plan_spec: dict[str, Any] | None = None
    diagnostics: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    role_matches: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    next_action: Literal["apply", "assign_roles", "fix_inputs", "blocked", "none"] = "none"
    apply_allowed: bool = Field(strict=True)


class TemplateApplyRequest(ApiInputModel):
    expected_preview_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_status_version: int = Field(ge=0, strict=True)
    expected_plan_version: int | None = Field(default=None, ge=1, strict=True)


class TemplateApplyResponse(ContractModel):
    application_id: OpaqueId
    preview_id: OpaqueId
    run_id: OpaqueId
    plan_version: int = Field(ge=1, strict=True)
    template_version_id: OpaqueId
    preview_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    plan: dict[str, Any]
    next_action: Literal["assign_roles"] = "assign_roles"
    requires_role_assignment: bool = Field(default=True, strict=True)
    requires_plan_confirmation: bool = Field(default=True, strict=True)
    execution_started: bool = Field(default=False, strict=True)


class TemplateExportPreviewRequest(ApiInputModel):
    plan_version: int = Field(ge=1, strict=True)


class TemplateExportDownloadRequest(ApiInputModel):
    expected_export_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class TemplateExportResponse(ContractModel):
    yaml_text: str = Field(min_length=1, max_length=200_000)
    redactions: list[ShortText] = Field(default_factory=list, max_length=32)


class TemplateMigrationPreviewRequest(ApiInputModel):
    yaml_text: str = Field(min_length=1, max_length=262_144)
