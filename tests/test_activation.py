import pytest
from factory import configured, queued
from test_applications import claim
from test_outreach import approved, drafts

from jobbot import activation, config, graph, models, outreach, system
from jobbot.commands import dispatch, schemas
from jobbot.db import Problem, Store, one, setting


def test_authorization_never_a_tool_and_policy_is_rechecked(store):
    assert "authorize" not in schemas()
    with pytest.raises(Problem):
        dispatch(store, "authorize", {}, owner=True)
    with pytest.raises(Problem):
        activation.authorize(store, "applications", lambda x: x)
    configured(store, active=False)
    with pytest.raises(Problem):
        activation.authorize(store, "applications", lambda x: "yes")

    def changed(prompt):
        config.save_profile(store, config.Profile(name="Another candidate"))
        return prompt

    with pytest.raises(Problem):
        activation.authorize(store, "applications", changed)
    with store.tx(write=False) as db:
        assert not config.authorized(db)
    activation.authorize(store, "applications", lambda x: x)
    with store.tx(write=False) as db:
        assert config.authorized(db)
    activation.disable_permission(store, "applications")
    assert not system.system_status(store)["permissions"].get("applications")


def test_outreach_activation_does_not_revive_old_selection_or_enable_unconnected_sender(store):
    first = approved(store, drafts(store)[0])
    activation.authorize(store, "linkedin", lambda x: x)
    assert outreach.get_outreach_review(store, first["id"])[0]["state"] == "review"
    assert system.system_status(store)["permissions"]["channels"] == ["linkedin"]
    with pytest.raises(Problem):
        activation.authorize(store, "email", lambda x: x)
    activation.disable_permission(store, "linkedin")
    assert not system.system_status(store)["permissions"].get("outreach")


def test_restored_backup_stays_off_and_invalidates_running_leases(store, tmp_path):
    configured(store)
    job_id = queued(store)
    token = claim(store, job_id)
    approved(store, drafts(store)[0])
    restored = Store.restore(store.backup(), tmp_path / "newstore")
    with pytest.raises(Problem):
        activation.authorize(restored, "linkedin", lambda x: x)
    with pytest.raises(Problem):
        activation.review_restore(restored, lambda x: "yes")
    activation.review_restore(restored, lambda x: x)
    assert system.system_status(restored)["paused"]
    system.set_pause(restored, False)
    assert graph.get_work(restored) == []
    with restored.tx(write=False) as db:
        assert not setting(db, "permissions")
        assert not one(db, "SELECT 1 FROM nodes WHERE token=?", (token,))
        assert one(db, "SELECT state FROM nodes WHERE subject=?", (job_id,))[0] == "blocked"
        assert not one(db, "SELECT 1 FROM outreach_drafts WHERE state='approved'")


def test_change_to_model_spend_requires_fresh_consent(store, monkeypatch):
    from jobbot import vault

    monkeypatch.setattr(vault, "get", lambda *args: {"api_key": "mock"})
    with pytest.raises(Problem):
        activation.authorize(store, "models", lambda x: x)
    model = models.ModelSettings(
        model="example",
        input_microusd_per_million=10,
        output_microusd_per_million=10,
        daily_budget_microusd=50,
    )
    models.set_model_settings(store, "answer_draft", model)
    activation.authorize(store, "models", lambda x: x)
    assert models.model_settings(store)["permitted"]
    models.set_model_settings(
        store, "answer_draft", model.model_copy(update={"daily_budget_microusd": 100})
    )
    assert not models.model_settings(store)["permitted"]


@pytest.mark.parametrize("enabled", [True, False])
def test_disabled_outreach_cannot_restore_a_stale_channel_during_a_permission_change(store, enabled):
    from jobbot.db import save_setting

    with store.tx() as db:
        save_setting(db, "permissions", {"outreach": False, "channels": ["email"]})
    if enabled:
        activation.authorize(store, "linkedin", lambda x: x)
    else:
        activation.disable_permission(store, "linkedin")
    result = system.system_status(store)["permissions"]
    assert result["channels"] == (["linkedin"] if enabled else [])
    assert result["outreach"] is enabled
