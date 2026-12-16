import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "migrate_place_schema.py"
PURGE_SCRIPT = ROOT / "scripts" / "purge_expired_place_cache.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("place_schema_deploy", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_purge_script():
    spec = importlib.util.spec_from_file_location("place_cache_purge", PURGE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeConnection:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_deploy_migration_creates_recorder_registry_before_shared_schema(monkeypatch):
    deploy = _load_script()
    connection = FakeConnection()
    calls = []
    monkeypatch.setattr(deploy, "connect_from_environment", lambda: connection)
    monkeypatch.setattr(
        deploy,
        "ensure_notebook_registry_table",
        lambda conn: calls.append(("recorder", conn)),
    )
    monkeypatch.setattr(
        deploy,
        "migrate_place_core",
        lambda conn: calls.append(("core", conn)),
    )

    assert deploy.main() == 0
    assert calls == [("recorder", connection), ("core", connection)]
    assert connection.closed is True


def test_deploy_migration_failure_propagates_and_closes_connection(monkeypatch):
    deploy = _load_script()
    connection = FakeConnection()
    monkeypatch.setattr(deploy, "connect_from_environment", lambda: connection)
    monkeypatch.setattr(deploy, "ensure_notebook_registry_table", lambda conn: None)
    monkeypatch.setattr(
        deploy,
        "migrate_place_core",
        lambda conn: (_ for _ in ()).throw(RuntimeError("migration failed")),
    )

    with pytest.raises(RuntimeError, match="migration failed"):
        deploy.main()

    assert connection.closed is True


def test_production_deploy_runs_schema_migration_before_restart_and_stops_on_failure():
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()

    migration = "scripts/migrate_place_schema.py"
    restart = "systemctl restart hoja_recorder.service"
    assert "set -euo pipefail" in workflow
    assert migration in workflow
    assert workflow.index(migration) < workflow.index(restart)


def test_server_setup_runs_schema_migration_before_services_are_enabled():
    setup = (ROOT / "enable_tanchigou.sh").read_text()

    migration = "scripts/migrate_place_schema.py"
    service_start = 'systemctl enable --now "${BOT_SERVICE_NAME}"'
    assert migration in setup
    assert setup.index(migration) < setup.index(service_start)
    assert "ExecStartPre=${APP_DIR}/venv/bin/python ${APP_DIR}/scripts/migrate_place_schema.py" in setup
    assert setup.index("ExecStartPre=") < setup.index("ExecStart=${APP_DIR}/venv/bin/gunicorn")


def test_generated_web_service_enables_dual_write_and_shared_core_imports():
    setup = (ROOT / "enable_tanchigou.sh").read_text()

    assert "Environment=PYTHONPATH=${WEB_APP_DIR}:${APP_DIR}/src" in setup
    assert "Environment=RECORDER_SRC_DIR=${APP_DIR}/src" in setup
    assert "Environment=HOJA_PLACE_DUAL_WRITE=true" in setup
    assert "ExecStartPre=/usr/bin/test -d ${APP_DIR}/src/hoja_place_core" in setup


def test_deploy_workflow_refreshes_the_web_unit_after_shared_schema_migration():
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()

    migration = "scripts/migrate_place_schema.py"
    installer = "scripts/install_webapp_service.sh"
    reload = "sudo systemctl daemon-reload"
    enable = "sudo systemctl enable hoja_webapp.service"
    restart = "sudo systemctl restart hoja_webapp.service"
    active = "sudo systemctl is-active --quiet hoja_webapp.service"
    assert installer in workflow
    assert migration in workflow
    assert workflow.index(migration) < workflow.index(installer)
    assert reload in workflow
    assert enable in workflow
    assert restart in workflow
    assert active in workflow


def test_web_service_installer_replaces_the_unit_atomically():
    installer = (ROOT / "scripts" / "install_webapp_service.sh").read_text()

    assert '"${UNIT_FILE}.new"' in installer
    assert 'mv -f "${UNIT_FILE}.new" "${UNIT_FILE}"' in installer


def test_purge_script_commits_bounded_batches_and_is_idempotent(monkeypatch):
    purge = _load_purge_script()
    connection = FakeConnection()
    connection.commits = 0
    connection.rollbacks = 0
    connection.commit = lambda: setattr(connection, "commits", connection.commits + 1)
    connection.rollback = lambda: setattr(connection, "rollbacks", connection.rollbacks + 1)
    limits = []
    counts = iter([1000, 3])

    class FakeRepository:
        def __init__(self, conn):
            assert conn is connection

        def purge_expired_provider_cache(self, limit):
            limits.append(limit)
            return next(counts)

    monkeypatch.setattr(purge, "connect_from_environment", lambda: connection)
    monkeypatch.setattr(purge, "PlaceRepository", FakeRepository)

    assert purge.main(batch_size=1000, max_batches=10) == 0
    assert limits == [1000, 1000]
    assert connection.commits == 1
    assert connection.rollbacks == 0
    assert connection.closed is True


def test_purge_script_rolls_back_and_closes_on_failure(monkeypatch):
    purge = _load_purge_script()
    connection = FakeConnection()
    connection.commits = 0
    connection.rollbacks = 0
    connection.commit = lambda: setattr(connection, "commits", connection.commits + 1)
    connection.rollback = lambda: setattr(connection, "rollbacks", connection.rollbacks + 1)

    class FailingRepository:
        def __init__(self, conn):
            assert conn is connection

        def purge_expired_provider_cache(self, limit):
            raise RuntimeError("purge failed")

    monkeypatch.setattr(purge, "connect_from_environment", lambda: connection)
    monkeypatch.setattr(purge, "PlaceRepository", FailingRepository)

    with pytest.raises(RuntimeError, match="purge failed"):
        purge.main(batch_size=1000, max_batches=10)

    assert connection.commits == 0
    assert connection.rollbacks == 1
    assert connection.closed is True


def test_purge_script_uses_the_migration_database_connection_contract():
    deploy = _load_script()
    purge = _load_purge_script()

    assert purge.connect_from_environment is deploy.connect_from_environment


def test_deploy_and_setup_wire_durable_provider_cache_cleanup():
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
    setup = (ROOT / "enable_tanchigou.sh").read_text()
    service = (ROOT / "systemd" / "hoja-place-cache-purge.service.template").read_text()
    timer = (ROOT / "systemd" / "hoja-place-cache-purge.timer").read_text()
    installer_source = (ROOT / "scripts" / "install_place_cache_purge_timer.sh").read_text()
    script = "scripts/purge_expired_place_cache.py"
    installer = "scripts/install_place_cache_purge_timer.sh"
    migration = "scripts/migrate_place_schema.py"

    assert script in workflow
    assert workflow.index(migration) < workflow.index(installer) < workflow.index(script)
    assert workflow.index(script) < workflow.index("systemctl restart hoja_recorder.service")
    assert installer in workflow
    assert workflow.index(installer) < workflow.index("systemctl daemon-reload")
    assert workflow.index("systemctl daemon-reload") < workflow.index(
        "systemctl enable --now hoja-place-cache-purge.timer"
    )
    assert "systemctl is-active --quiet hoja-place-cache-purge.timer" in workflow
    assert "OnCalendar=daily" in timer
    assert "Persistent=true" in timer
    assert "NoNewPrivileges=true" in service
    assert "ProtectSystem=strict" in service
    assert "CapabilityBoundingSet=" in service
    assert "PrivateDevices=true" in service
    assert "ProtectControlGroups=true" in service
    assert "ProtectKernelTunables=true" in service
    assert "RestrictNamespaces=true" in service
    assert "LockPersonality=true" in service
    assert "RestrictSUIDSGID=true" in service
    assert "UMask=0077" in service
    assert "TimeoutStartSec=5m" in service
    assert "SyslogIdentifier=hoja-place-cache-purge" in service
    assert script in service
    assert '"${target}.new"' in installer_source
    assert 'sudo mv -f "${target}.new" "${target}"' in installer_source
    assert "systemctl show -p User --value hoja_recorder.service" in installer_source
    assert installer in setup
    assert 'systemctl enable --now "${CACHE_PURGE_TIMER_NAME}"' in setup
