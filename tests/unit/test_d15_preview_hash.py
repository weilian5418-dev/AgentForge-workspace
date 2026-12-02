from __future__ import annotations

from agentforge.templates.hashing import compute_preview_hash
from agentforge.templates.preview import PREVIEW_TTL, build_preview_snapshot


def test_preview_hash_covers_target_and_template() -> None:
    base = build_preview_snapshot(
        template_version_id="tmplv_1",
        template_content_hash="a" * 64,
        target_facts={
            "runId": "run_1",
            "statusVersion": 1,
            "planVersion": None,
            "grantVersion": 1,
            "directoryIdentity": "dir_1",
            "baselineId": "base_1",
            "inputIds": ["in_1"],
        },
        parameters={"task_goal": "x"},
        input_bindings={},
        parameters_hash="p" * 64,
        binding_hash="b" * 64,
        resolved_plan={"goal": "x"},
        compilation={"status": "valid"},
        role_matches=[],
        id_map={"roles": {}},
        validator_fingerprint="sha256_presence@1",
        check_fingerprint="python_pytest@v1",
    )
    h1 = compute_preview_hash(base)
    drifted = dict(base)
    drifted["target"] = {**base["target"], "grantVersion": 2}
    assert compute_preview_hash(drifted) != h1
    content = dict(base)
    content["templateContentHash"] = "b" * 64
    assert compute_preview_hash(content) != h1
    assert PREVIEW_TTL.total_seconds() == 15 * 60
