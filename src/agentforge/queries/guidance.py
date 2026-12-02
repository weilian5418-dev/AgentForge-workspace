"""User-facing guidance projection for run snapshots — advisory only; actions still re-auth."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.snapshots import (
    DeliveryOverview,
    ProgressSummary,
    SnapshotAllowedAction,
    SnapshotBlocker,
    SnapshotNextAction,
    UserGuidance,
    WaitSummary,
)
from agentforge.storage.models import (
    ApprovalMappingRow,
    DriverThreadRow,
    Plan,
    PlanConfirmationRequestRow,
    Run,
    RunWaitRow,
)


def _stage_label(status: str) -> str:
    return {
        "planning": "规划确认",
        "awaiting_confirmation": "规划确认",
        "preparing": "准备启动",
        "running": "开发与验证",
        "awaiting_acceptance": "交付验收",
        "completed": "已完成",
        "failed": "失败",
        "blocked": "已阻塞",
        "paused": "已暂停",
        "pause_requested": "已暂停",
        "cancelled": "已取消",
        "cancel_requested": "已取消",
    }.get(status, f"状态：{status}")


def assemble_user_guidance(
    session: Session,
    run: Run,
    *,
    progress: ProgressSummary,
    wait_summary: WaitSummary,
    delivery: DeliveryOverview | None,
    open_waits: list[RunWaitRow] | None = None,
) -> UserGuidance:
    """Derive blockers / allowedActions / nextActions from authoritative tables."""
    blockers: list[SnapshotBlocker] = []
    allowed: list[SnapshotAllowedAction] = []
    next_actions: list[SnapshotNextAction] = []

    waits = open_waits
    if waits is None:
        waits = list(
            session.scalars(
                select(RunWaitRow).where(RunWaitRow.run_id == run.id, RunWaitRow.status == "open")
            ).all()
        )

    pending_approvals = list(
        session.scalars(
            select(ApprovalMappingRow).where(
                ApprovalMappingRow.run_id == run.id,
                ApprovalMappingRow.status == "pending",
            )
        ).all()
    )

    pending_confirmation = session.scalar(
        select(PlanConfirmationRequestRow).where(
            PlanConfirmationRequestRow.run_id == run.id,
            PlanConfirmationRequestRow.status == "pending",
        )
    )

    plan = session.get(Plan, (run.id, run.plan_version)) if run.plan_version is not None else None
    has_plan = plan is not None and plan.status in {"proposed", "approved"}
    plan_approved = plan is not None and plan.status == "approved"

    thread = session.scalar(
        select(DriverThreadRow).where(
            DriverThreadRow.run_id == run.id, DriverThreadRow.status == "active"
        )
    )

    def _allow(
        action: str,
        *,
        ok: bool,
        reason: str | None = None,
        href: str | None = None,
        versions: list[str] | None = None,
    ) -> None:
        allowed.append(
            SnapshotAllowedAction.model_validate(
                {
                    "action": action,
                    "allowed": ok,
                    "disabledReason": None if ok else (reason or "not_allowed"),
                    "href": href,
                    "requiresVersions": versions or [],
                }
            )
        )

    def _next(
        action: str,
        label: str,
        *,
        priority: int,
        href: str | None = None,
        reason: str | None = None,
    ) -> None:
        next_actions.append(
            SnapshotNextAction.model_validate(
                {
                    "action": action,
                    "label": label,
                    "priority": priority,
                    "href": href,
                    "reason": reason,
                }
            )
        )

    def _blocker(
        code: str,
        message: str,
        *,
        owner: str = "system",
        href: str | None = None,
    ) -> None:
        blockers.append(
            SnapshotBlocker.model_validate(
                {
                    "code": code,
                    "message": message,
                    "owner": owner,
                    "href": href,
                }
            )
        )

    status = run.status
    detail: str | None = None

    # Baseline allowed actions (re-validated server-side on click).
    _allow(
        "propose_plan",
        ok=status in {"planning", "awaiting_confirmation", "blocked"} or not has_plan,
        reason="当前状态不可生成计划",
        href="plan",
        versions=["statusVersion"],
    )
    _allow(
        "decide_plan",
        ok=pending_confirmation is not None,
        reason="没有待确认的计划请求",
        href="plan",
        versions=["statusVersion", "planVersion", "assignmentVersion", "gatePolicyVersion"],
    )
    _allow(
        "request_execution",
        ok=plan_approved
        and status in {"awaiting_confirmation", "planning", "preparing", "blocked"},
        reason="计划未批准或状态不允许启动",
        href="plan",
        versions=["statusVersion", "planVersion", "assignmentVersion"],
    )
    _allow(
        "pause",
        ok=status in {"running", "preparing"},
        reason="仅运行中/准备中可暂停",
        href="overview",
        versions=["statusVersion"],
    )
    _allow(
        "open_approvals",
        ok=bool(pending_approvals),
        reason="没有待处理权限请求",
        href="approvals",
    )
    _allow(
        "open_delivery",
        ok=delivery is not None
        and (
            delivery.acceptance_status in {"none", "awaiting_acceptance", "accepted"}
            or delivery.technical_status
            in {"passed", "checking", "waiting_review", "failed", "blocked"}
            or status in {"awaiting_acceptance", "completed", "ready_for_integration"}
            or run.collaboration_state == "ready_for_integration"
        ),
        reason="尚无交付指针",
        href="delivery",
    )
    _allow(
        "decide_acceptance",
        ok=bool(
            delivery
            and delivery.manifest_hash
            and delivery.acceptance_status not in {"accepted", "rejected"}
            and (
                status == "awaiting_acceptance"
                or delivery.technical_status == "passed"
                or delivery.acceptance_status == "awaiting_acceptance"
            )
        ),
        reason="当前没有可验收的有效清单",
        href="delivery",
        versions=["statusVersion", "deliveryRevision"],
    )
    _allow("open_records", ok=True, href="records")

    if pending_approvals:
        _blocker(
            "pending_approval",
            f"有 {len(pending_approvals)} 项权限等待你决定",
            owner="user",
            href="approvals",
        )
        _next(
            "open_approvals",
            "处理权限请求",
            priority=10,
            href="approvals",
            reason=pending_approvals[0].action,
        )

    if waits:
        reason = waits[0].reason
        _blocker(
            "open_wait",
            f"任务等待：{reason}",
            owner="user" if "user" in reason or "approval" in reason else "system",
            href="overview",
        )
        if not pending_approvals:
            _next(
                "inspect_wait",
                f"查看等待：{reason}",
                priority=20,
                href="overview",
                reason=reason,
            )

    if status in {"planning"} or (status not in {"completed", "cancelled"} and not has_plan):
        detail = "需要生成并确认计划后才能执行"
        _next("propose_plan", "生成计划", priority=30, href="plan")

    if pending_confirmation is not None:
        detail = "计划已提出，等待你确认同一版本"
        _next(
            "decide_plan",
            "确认计划",
            priority=15,
            href="plan",
            reason=f"confirmation={pending_confirmation.id}",
        )

    if status == "preparing":
        detail = "正在准备执行环境与调度"
        if wait_summary.open_count == 0 and not pending_approvals:
            _blocker(
                "preparing_no_user_wait",
                "准备启动中，但没有开放的用户等待；请检查 Driver/队列是否在推进",
                owner="system",
                href="records",
            )
            if thread is None:
                _blocker(
                    "driver_thread_missing",
                    "没有活跃 Driver 线程",
                    owner="system",
                    href="records",
                )
            _next("open_records", "查看诊断", priority=25, href="records")

    if status == "running":
        detail = "执行者正在工作；仅处理确实需要你的事项"
        if not pending_approvals and not waits:
            _next("monitor", "继续观察进度", priority=80, href="overview")

    if status == "awaiting_acceptance" or (
        delivery is not None
        and delivery.technical_status == "passed"
        and delivery.acceptance_status not in {"accepted", "rejected"}
        and status not in {"completed", "cancelled"}
    ):
        detail = "技术检查已完成，等待你验收"
        _next("decide_acceptance", "去验收交付", priority=12, href="delivery")

    if status == "completed" or (delivery is not None and delivery.acceptance_status == "accepted"):
        detail = "任务已完成；可查看产物位置与清单"
        _next("open_delivery", "查看交付与产物位置", priority=5, href="delivery")

    if status in {"blocked", "failed"}:
        detail = "任务受阻或失败，请查看恢复建议"
        _blocker(
            f"run_{status}",
            f"任务状态为 {status}",
            owner="user",
            href="records",
        )
        _next("open_records", "打开恢复/诊断", priority=11, href="records")

    if status in {"paused", "pause_requested"}:
        detail = "任务已暂停"
        _next("open_records", "查看暂停与恢复", priority=40, href="records")

    # Always keep a terminal-safe fallback.
    if not next_actions:
        _next("open_overview", "查看概览", priority=100, href="overview")

    next_actions.sort(key=lambda item: item.priority)
    return UserGuidance.model_validate(
        {
            "stageLabel": _stage_label(status),
            "stageDetail": detail,
            "lastProgressAt": run.updated_at,
            "blockers": [b.model_dump(mode="json", by_alias=True) for b in blockers[:16]],
            "allowedActions": [a.model_dump(mode="json", by_alias=True) for a in allowed[:32]],
            "nextActions": [n.model_dump(mode="json", by_alias=True) for n in next_actions[:8]],
        }
    )
