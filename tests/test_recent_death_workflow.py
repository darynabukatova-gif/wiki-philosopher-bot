import subprocess
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).parents[1]
WORKFLOW_PATH = ROOT / ".github/workflows/recent-death-monitor.yml"
POST_WORKFLOW_PATH = ROOT / ".github/workflows/manual-post.yml"


def workflow_text():
    return WORKFLOW_PATH.read_text(encoding="utf-8")


STEPS = yaml.safe_load(workflow_text())["jobs"]["monitor"]["steps"]
RUN_STEPS = [step for step in STEPS if "run" in step]


@pytest.mark.parametrize("step", RUN_STEPS, ids=lambda step: step["name"])
def test_shell_syntax_after_yaml_indentation_is_removed(step):
    # Feed the parsed script verbatim: dedenting it again can hide a broken heredoc.
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-n"],
        input=step["run"], text=True, capture_output=True,
    )
    # An unterminated heredoc at the end of a script can be only a warning.
    assert result.returncode == 0 and not result.stderr, result.stderr


def test_embedded_python_syntax_after_yaml_indentation_is_removed():
    # Bash treats the body as opaque. Check Python indentation without executing it.
    for step in RUN_STEPS:
        lines = step["run"].splitlines()
        for index, line in enumerate(lines):
            if "python - <<'PY'" in line:
                end = lines.index("PY", index + 1)
                compile("\n".join(lines[index + 1:end]), step["name"], "exec")


def test_recent_death_workflow_keeps_manual_trigger_and_daily_dublin_schedule():
    text = workflow_text()
    assert "on:\n  workflow_dispatch:" in text
    assert "schedule:\n    - cron: '41 12 * * *'\n      timezone: 'Europe/Dublin'" in text
    assert text.count("  schedule:") == 1
    assert "group: wiki-philosopher-authoritative-data" in text
    assert "cancel-in-progress: false" in text
    assert "group: wiki-philosopher-authoritative-data" in POST_WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "cron: '19 06 * * *'" in POST_WORKFLOW_PATH.read_text(encoding="utf-8")


def test_manual_inputs_are_optional_and_safely_passed_as_environment_values():
    text = workflow_text()
    assert "recent_days:" in text and "required: false" in text
    assert "title:" in text and "Optional exact canonical title" in text
    assert "REQUESTED_TITLE: ${{ github.event_name == 'workflow_dispatch' && inputs.title || '' }}" in text
    assert "REQUESTED_RECENT_DAYS: ${{ github.event_name == 'workflow_dispatch' && inputs.recent_days || '' }}" in text
    assert "REQUESTED_TITLE: ${{ inputs.title }}" not in text
    assert "REQUESTED_RECENT_DAYS: ${{ inputs.recent_days }}" not in text
    assert 'prepare_args+=(--title "$REQUESTED_TITLE")' in text
    assert 'prepare_args+=(--recent-days "$REQUESTED_RECENT_DAYS")' in text
    assert "--title \"${{ inputs.title }}\"" not in text


def test_prepare_uses_explicit_machine_result_and_has_no_telegram_secrets():
    text = workflow_text()
    prepare = text[text.index("name: Discover deaths"):text.index("id: pending_checkpoint")]
    assert "--result-json \"${result_path}\"" in prepare
    assert "new_notification_ids" in prepare
    assert "notification_ids_path" in prepare
    assert "TELEGRAM_TOKEN" not in prepare
    assert "RECENT_DEATH_TELEGRAM_CHAT_ID" not in prepare


def test_required_backup_directory_is_created_before_prepare():
    text = workflow_text()
    directory_setup = text.index("name: Create required runtime directories")
    prepare = text.index("name: Discover deaths and prepare durable notifications")

    assert directory_setup < prepare
    assert "mkdir -p backups/database" in text[directory_setup:prepare]


def test_private_checkout_and_checkpoints_are_database_only_and_ordered():
    text = workflow_text()
    assert "repository: ${{ vars.DATA_REPOSITORY }}" in text
    assert "token: ${{ secrets.DATA_REPO_TOKEN }}" in text
    assert "path: private-data" in text
    assert text.count("git -C private-data add -- database.jsonl") == 4
    assert "git add ." not in text
    assert text.index("Commit and push prepared database checkpoint") < text.index("Dispatch only notifications prepared by this workflow run")
    assert "Require a durable pending checkpoint before any notification dispatch" in text


def test_dispatch_only_uses_same_run_ids_without_pending_scan_or_retry():
    prepare = next(step for step in STEPS if step.get("id") == "prepare")
    pending = next(step for step in STEPS if step.get("id") == "pending_checkpoint")
    step = next(step for step in STEPS if step["name"].startswith("Dispatch only"))
    assert STEPS.index(prepare) < STEPS.index(pending) < STEPS.index(step)
    checkpoint = pending["run"]
    assert checkpoint.index("git -C private-data push origin HEAD") < checkpoint.index('echo "checkpointed=true"')
    assert "steps.pending_checkpoint.outputs.checkpointed == 'true'" in step["if"]
    assert "steps.prepare.outputs.notification_count != '0'" in step["if"]
    assert step["env"]["NOTIFICATION_IDS_PATH"] == "${{ steps.prepare.outputs.notification_ids_path }}"
    assert 'notification_ids = result.get("new_notification_ids")' in prepare["run"]
    assert 'if len(set(notification_ids)) != len(notification_ids):' in prepare["run"]
    dispatch = step["run"]
    assert 'while IFS= read -r notification_id; do' in dispatch
    assert 'done < "${NOTIFICATION_IDS_PATH}"' in dispatch
    assert "wiki-philosopher-dispatch-recent-death --notification-id \"${notification_id}\"" in dispatch
    assert dispatch.count("wiki-philosopher-dispatch-recent-death") == 1
    assert "recent_death_notifications" not in dispatch
    assert "continue-on-error" not in workflow_text()
    assert "retry_count" not in dispatch.lower()
    assert "for retry" not in dispatch.lower()


def test_terminal_checkpoint_is_per_dispatch_and_push_failure_is_fatal():
    text = workflow_text()
    dispatch = next(step["run"] for step in RUN_STEPS if step["name"].startswith("Dispatch only"))
    # The CLI's result.as_report() sets operation to "dispatch" for all three outcomes.
    assert 'if result.get("operation") != "dispatch":' in dispatch
    assert 'if result.get("notification_id") != os.environ["NOTIFICATION_ID"]:' in dispatch
    assert 'if result.get("persistence_succeeded") is not True:' in dispatch
    assert 'if result.get("ending_state") not in ("sent", "failed", "unknown"):' in dispatch
    assert (
        dispatch.index("set +e")
        < dispatch.index("wiki-philosopher-dispatch-recent-death")
        < dispatch.index("dispatch_status=$?")
        < dispatch.index("set -e", dispatch.index("dispatch_status=$?"))
        < dispatch.index('result.get("persistence_succeeded")')
        < dispatch.index("cp -- data/database.jsonl private-data/database.jsonl")
        < dispatch.index("git -C private-data commit")
        < dispatch.index("if ! git -C private-data push origin HEAD; then")
        < dispatch.index('if [ "${dispatch_status}" -ne 0 ]; then')
        < dispatch.index('exit "${dispatch_status}"')
        < dispatch.index("done <")
    )
    assert "Terminal checkpoint push failed. Do not rerun dispatch" in dispatch
    assert "Notification reached a terminal non-success state" in dispatch
    assert "No actionable recent death was prepared; no Telegram dispatch was run." in text
    assert "Death facts changed and were checkpointed" in text


def test_telegram_secrets_are_scoped_to_dispatch_only():
    text = workflow_text()
    assert "TELEGRAM_TOKEN: ${{ secrets.TELEGRAM_TOKEN }}" in text
    assert "RECENT_DEATH_TELEGRAM_CHAT_ID: ${{ secrets.RECENT_DEATH_TELEGRAM_CHAT_ID }}" in text
    assert "ghp_" not in text

def test_manual_requeue_mode_isolated_and_checkpoints_before_new_id_dispatch():
    text = workflow_text()
    assert "operation:" in text and "options: [discover, requeue]" in text
    assert "source_notification_id:" in text and "requeue_note:" in text
    requeue = text[text.index("id: requeue"):text.index("name: Dispatch only")]
    assert "wiki-philosopher-requeue-recent-death" in requeue
    assert 'starting_state") != "cancelled"' in requeue
    assert 'telegram_called") is not False' in requeue
    assert "new_notification_id" in requeue
    assert requeue.index("requeue_pending_checkpoint") < requeue.index("requeue_dispatch")
    assert "RECENT_DEATH_TELEGRAM_CHAT_ID" in requeue
    assert "source_notification_id" in requeue
    assert 'notification-id \"${{ inputs.source_notification_id }}\"' in requeue
    assert "continue-on-error: true" not in requeue
    assert 'r.get("operation") != "dispatch"' in requeue
    assert 'r.get("notification_id") != os.environ["NEW_ID"]' in requeue
    assert 'r.get("source_notification_id")' not in requeue
    assert 'r.get("starting_state") != "pending"' in requeue
    assert 'print("ending_state={}"' in requeue
    assert 'if [[ "${status}" != 0 ]]' in requeue

def test_scheduled_runs_cannot_enter_requeue_branch():
    text = workflow_text()
    branch = text[text.index("id: requeue"):text.index("name: Dispatch only")]
    assert "github.event_name == 'workflow_dispatch' && inputs.operation == 'requeue'" in branch
    assert "inputs.operation == 'requeue'" in text

def test_run_76_dispatch_contract_uses_new_id_and_accepts_null_source_provenance():
    result = {
        "operation": "dispatch", "mode": "dispatch", "ok": True,
        "notification_id": "new-id", "starting_state": "pending",
        "ending_state": "sent", "telegram_called": True,
        "telegram_message_id": 32, "persistence_succeeded": True,
        "source_notification_id": None,
    }
    assert result["operation"] == "dispatch"
    assert result["notification_id"] == "new-id"
    assert result["source_notification_id"] is None
    text = workflow_text()
    requeue = text[text.index("id: requeue"):text.index("name: Dispatch only")]
    assert 'r.get("operation") != "dispatch"' in requeue
    assert 'r.get("notification_id") != os.environ["NEW_ID"]' in requeue
    assert 'r.get("source_notification_id")' not in requeue
    assert requeue.index("Terminal state was not persisted") < requeue.index("git -C private-data commit -m \"Checkpoint terminal")
