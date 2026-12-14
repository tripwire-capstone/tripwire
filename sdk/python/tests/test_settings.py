import pytest

from tripwire import _settings
from tripwire._settings import Settings, SettingsError, read

BOTH = {"TRIPWIRE_URL": "https://tripwire.example.com/", "TRIPWIRE_INGEST_KEY": "k"}


def test_nothing_set_means_no_settings():
    assert read({}) is None
    assert read({"TRIPWIRE_URL": "https://tripwire.example.com"}) is None
    assert read({"TRIPWIRE_INGEST_KEY": "k"}) is None


def test_the_ports_default_to_443_and_8443():
    assert read(BOTH) == Settings("https://tripwire.example.com", "k", 443, 8443)


def test_ports_come_from_their_own_settings():
    s = read({**BOTH, "TRIPWIRE_HTTP_PORT": "8000", "TRIPWIRE_GRPC_PORT": "8001"})
    assert (s.http_port, s.grpc_port) == (8000, 8001)


def test_a_port_in_the_url_is_refused():
    with pytest.raises(SettingsError, match="TRIPWIRE_HTTP_PORT or TRIPWIRE_GRPC_PORT"):
        read({**BOTH, "TRIPWIRE_URL": "http://localhost:8000"})


@pytest.mark.parametrize("port", ["abc", "0", "70000", "-1"])
def test_a_port_that_isnt_one_is_refused(port):
    with pytest.raises(SettingsError, match="TRIPWIRE_GRPC_PORT"):
        read({**BOTH, "TRIPWIRE_GRPC_PORT": port})


def test_init_without_settings_leaves_tracing_off(monkeypatch, caplog):
    started = []
    monkeypatch.setattr(_settings, "read", lambda: None)
    monkeypatch.setattr("tripwire._tracing.Laminar.initialize", lambda **kw: started.append(kw))
    import tripwire
    assert tripwire.init() is False
    assert started == []
    assert "set TRIPWIRE_URL and TRIPWIRE_INGEST_KEY" in caplog.text


def test_init_sends_over_grpc_unless_asked(monkeypatch):
    started = []
    monkeypatch.setattr(_settings, "read", lambda: read(BOTH))
    monkeypatch.setattr("tripwire._tracing.Laminar.initialize", lambda **kw: started.append(kw))
    monkeypatch.setattr("tripwire._tracing._settings_in_use", None)
    import tripwire
    assert tripwire.init() is True
    assert tripwire.init(force_http=True) is True
    assert [kw["force_http"] for kw in started] == [False, True]
    assert started[0] == {"project_api_key": "k", "base_url": "https://tripwire.example.com",
                          "http_port": 443, "grpc_port": 8443, "force_http": False}
