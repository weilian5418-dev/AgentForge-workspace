"""D17-19: builtin CLI status is passive."""

from __future__ import annotations

from typer.testing import CliRunner

from agentforge.cli.main import app


def test_builtin_status_json_passive() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["builtin", "status", "--json"])
    assert result.exit_code == 0, result.output
    assert '"featureEnabled": false' in result.output.replace("False", "false")
    # Typer JSON uses Python json.dumps → false lowercase
    import json

    payload = json.loads(result.output)
    assert payload["featureEnabled"] is False
    assert payload["deepAgents"]["enabled"] is False
    assert payload["delegation"]["enabled"] is False
    assert payload["countsTowardExternalT0"] is False
    assert payload["note"].startswith("Passive")


def test_builtin_profile_validate_sample() -> None:
    from pathlib import Path

    sample = Path(__file__).resolve().parents[1] / "fixtures/builtin/builtin-profile.disabled.json"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "builtin",
            "profile",
            "validate",
            "--config",
            str(sample),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    import json

    payload = json.loads(result.output)
    assert payload["modelCalled"] is False
    assert payload["profile"]["enabled"] is False
