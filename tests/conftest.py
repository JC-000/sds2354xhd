import os

import pytest


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch, tmp_path):
    """Keep tests off the real lock file and away from the user's SDS2354XHD_* settings."""
    for k in list(os.environ):
        if k.startswith("SDS2354XHD_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("SDS2354XHD_LOCK", str(tmp_path / "sds2354xhd.lock"))
    from siglent_sds2354xhd.scope import Scope

    import siglent_sds2354xhd.state as state_mod

    monkeypatch.setattr(state_mod, "_RESOLVED", {})  # the lock path is resolved once per process: not across tests
    monkeypatch.setitem(state_mod.PROCESS, "changed_at", None)  # the process-wide memory must not leak between tests
    import siglent_sds2354xhd.liveness as liveness_mod

    monkeypatch.setattr(liveness_mod, "_CACHE", {})
    monkeypatch.setitem(state_mod.PROCESS, "write_failed", {})
    monkeypatch.setattr(Scope, "_ese_disabled", None)  # the "ESE does not work here" verdict is per process
    monkeypatch.setenv("SDS2354XHD_DATA_DIR", str(tmp_path / "data"))
    import siglent_sds2354xhd.discovery as discovery_mod

    def no_network(*a, **k):
        raise discovery_mod.LookupFailed("no network in the tests")

    # no test touches the real network: discovery finds nothing unless a test injects its own browser and resolver
    monkeypatch.setattr(discovery_mod, "_LAST", {})
    monkeypatch.setattr(discovery_mod, "browse", lambda *a, **k: ([], ""))
    real_lookup = discovery_mod.lookup
    monkeypatch.setattr(discovery_mod, "lookup", lambda host, port, timeout: no_network() if host == discovery_mod.DEFAULT_NAME
                        else real_lookup(host, port, timeout))


@pytest.fixture
def fake():
    from fake_scope import FakeScope

    return FakeScope()


@pytest.fixture
def scope(fake):
    from siglent_sds2354xhd.scope import Scope

    return Scope(fake, sleep=lambda s: None)
