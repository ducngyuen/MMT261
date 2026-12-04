from src.models import ConfigError, ConnectionWindow, DataPacket
from tests.helpers import make_config, server

import pytest


def test_packet_initializes_with_open_timestamps():
    packet = DataPacket("edge-1-1", "edge-1", 1, 0.5, 1000, False)
    assert packet.sent_at is None
    assert packet.processed_at is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"size_bytes": 0},
        {"sequence_number": 0},
        {"created_at": -1},
        {"packet_id": ""},
    ],
)
def test_packet_rejects_invalid_fields(kwargs):
    base = dict(packet_id="e-1", server_id="e", sequence_number=1, created_at=0, size_bytes=10, is_backlog=False)
    base.update(kwargs)
    with pytest.raises(ConfigError):
        DataPacket(**base)


def test_config_rejects_bad_rates_and_windows():
    with pytest.raises(ConfigError):
        server(link=0)
    with pytest.raises(ConfigError):
        ConnectionWindow(5, 5)
    with pytest.raises(ConfigError):
        make_config(duration=0)
    with pytest.raises(ConfigError):
        make_config(edges=(server("edge-1"), server("edge-1")))


def test_outage_contains_is_half_open():
    window = ConnectionWindow(2, 5)
    assert window.contains(2)
    assert not window.contains(5)
    assert server(outages=((2, 5),)).disconnected_at(4.9)
    assert not server(outages=((2, 5),)).disconnected_at(5)
