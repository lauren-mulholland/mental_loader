"""Encrypted restore drill with synthetic household records and native SQLite state."""

import base64
import os
import sqlite3
from datetime import date
from uuid import uuid4

import pytest
from conftest import login
from cryptography.exceptions import InvalidTag
from sqlalchemy import select
from test_accounts import account
from test_feasibility import submit

from mental_loader.backups import create_backup, restore_backup
from mental_loader.care_mcp_access import issue_token
from mental_loader.integrations import save_connection, scope
from mental_loader.migrations import (
    v013_planner,
    v015_household_onboarding,
    v016_birthday_heads_ups,
    v019_codex_connection,
    v025_meals,
)
from mental_loader.security import Vault
from mental_loader.storage import (
    Birthday,
    CareMcpAccess,
    IntegrationConnection,
    LoginSession,
    Message,
    Run,
    Task,
    database,
    now,
)
from mental_loader.worker import process_run


def test_encrypted_backup_restores_data_and_native_state_to_fresh_destination(
    context,
    tmp_path,
    restore_database_url,
):
    app, client, households, settings = context
    key = tmp_path / "key"
    key.write_bytes(base64.urlsafe_b64encode(os.urandom(32)))
    key.chmod(0o600)
    settings.secret_key_path = key
    user_id, code = account(app, households[0][0])
    login(client, code)
    submit(client, "/remind 1m Synthetic restore reminder")
    process_run(app.state.sessions, app.state.agent)
    _, uncertain = submit(client, "Synthetic unfinished turn")
    with app.state.sessions.begin() as db:
        row = db.get(Run, uncertain.json()["run_id"])
        row.status = "running"
        row.claim_token = "synthetic-claim"
        row.lease_until = now()
    save_connection(
        app.state.sessions,
        settings,
        households[0][0],
        user_id,
        {"refresh_token": "synthetic-secret"},
    )
    private_chat = client.post("/api/conversations", json={"visibility": "private"}).json()["id"]
    with app.state.sessions.begin() as db:
        issue_token(db, households[0][0], user_id)
        db.get(CareMcpAccess, (households[0][0], user_id)).private_conversation_id = private_chat
    birthday_id = str(uuid4())
    assert client.put(f"/api/birthdays/{birthday_id}", json={
        "conversation_id": next(
            row["id"] for row in client.get("/api/conversations").json()
            if row["visibility"] == "household"
        ),
        "recipient": "Synthetic birthday", "birth_date": "1987-02-20",
    }).status_code == 200
    home = tmp_path / "synthetic-home"
    home.mkdir()
    (home / "MEMORY.md").write_text("Synthetic native preference")
    procedure = home / "procedure.sh"
    procedure.write_text("#!/bin/sh\nexit 0\n")
    procedure.chmod(0o700)
    with sqlite3.connect(home / "state.db") as db:
        db.execute("CREATE TABLE fixture (message TEXT)")
        db.execute("INSERT INTO fixture VALUES ('Synthetic session')")
    output = tmp_path / "snapshot.enc"
    create_backup(app.state.sessions, settings, output, [home])
    assert "Synthetic" not in output.read_text()
    assert "synthetic-secret" not in output.read_text()
    target = restore_database_url
    restored_homes = tmp_path / "restored-homes"
    restore_backup(settings, output, target, restored_homes)
    engine, sessions = database(target)
    try:
        with sessions() as db:
            assert db.scalar(select(Task).where(
                Task.title == "Synthetic restore reminder"
            )) is not None
            birthday = db.get(Birthday, birthday_id)
            assert birthday.occasion_date == date(2027, 2, 20)
            assert birthday.profile.birth_date == date(1987, 2, 20)
            assert len(list(db.scalars(select(Message)))) == 4
            assert db.get(Run, uncertain.json()["run_id"]).status == "interrupted"
            assert (
                db.scalar(
                    select(Message).where(
                        Message.content
                        == "Restored from backup; check tasks before submitting again."
                    )
                )
                is not None
            )
            assert list(db.scalars(select(LoginSession))) == []
            care_access = db.get(CareMcpAccess, (households[0][0], user_id))
            assert care_access.private_conversation_id == private_chat
            assert care_access.token_hash is None and care_access.expires_at is None
            connection = db.scalar(select(IntegrationConnection))
            assert (
                Vault(key).open(connection.encrypted_credentials, scope(households[0][0], user_id))[
                    "refresh_token"
                ]
                == "synthetic-secret"
            )
        assert (
            restored_homes / home.name / "MEMORY.md"
        ).read_text() == "Synthetic native preference"
        assert (restored_homes / home.name / "procedure.sh").stat().st_mode & 0o100
        with sqlite3.connect(restored_homes / home.name / "state.db") as db:
            assert db.execute("SELECT message FROM fixture").fetchone()[0] == "Synthetic session"
        with pytest.raises(ValueError, match="empty destination"):
            restore_backup(settings, output, target, tmp_path / "another-homes")
        assert not (tmp_path / "another-homes").exists()
        tampered = tmp_path / "tampered.enc"
        text = output.read_text()
        tampered.write_text(("A" if text[0] != "A" else "B") + text[1:])
        with pytest.raises(InvalidTag):
            restore_backup(settings, tampered, target, tmp_path / "tampered-homes")
    finally:
        engine.dispose()


def test_pre_planner_backup_restores_with_empty_planner_tables(
    context, tmp_path, restore_database_url
):
    app, _, _, settings = context
    key = tmp_path / "key"
    key.write_bytes(base64.urlsafe_b64encode(os.urandom(32)))
    key.chmod(0o600)
    settings.secret_key_path = key
    archive = tmp_path / "backup.enc"
    create_backup(app.state.sessions, settings, archive)
    vault = Vault(key)
    scope_name = "mental-loader-backup:v1"
    payload = vault.open(archive.read_text(), scope_name)
    payload["revisions"].remove("013")
    payload["revisions"].remove("014")
    payload["revisions"].remove("015")
    payload["revisions"].remove("016")
    payload["revisions"].remove("017")
    payload["revisions"].remove("018")
    payload["revisions"].remove("019")
    payload["revisions"].remove("020")
    payload["revisions"].remove("021")
    payload["revisions"].remove("022")
    payload["revisions"].remove("023")
    payload["revisions"].remove("024")
    payload["revisions"].remove("025")
    del payload["tables"]["planner_mcp_access"]
    del payload["tables"]["mcp_client_assertions"]
    for row in payload["tables"]["users"]:
        del row["email"], row["password_hash"]
    for table in (
        *v013_planner.TABLES,
        *v015_household_onboarding.TABLES,
        *v016_birthday_heads_ups.TABLES,
        *v019_codex_connection.TABLES,
        *v025_meals.TABLES,
    ):
        del payload["tables"][table.name]
    archive.write_text(vault.seal(payload, scope_name))
    restore_backup(settings, archive, restore_database_url, tmp_path / "homes")
    engine, sessions = database(restore_database_url)
    try:
        with sessions() as db:
            for table in v013_planner.TABLES:
                assert list(db.execute(select(table))) == []
    finally:
        engine.dispose()
