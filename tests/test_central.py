import simpy

from src.central_receiver import CentralReceiver
from src.logger import SimulationLogger
from src.models import CentralConfig, DataPacket


def test_central_fifo_timestamps_and_waiting_queue():
    env = simpy.Environment()
    logger = SimulationLogger()
    central = CentralReceiver(
        env,
        CentralConfig(processing_rate_bytes_per_sec=1000, target_queue_bytes=0, high_queue_bytes=10, snapshot_interval_sec=1),
        logger,
    )
    first = DataPacket("a-1", "a", 1, 0, 1000, False)
    second = DataPacket("a-2", "a", 2, 0, 500, False)

    def feeder():
        yield central.receive(first)
        yield central.receive(second)

    env.process(feeder())
    env.run()
    assert first.received_at == 0
    assert first.processing_started_at == 0
    assert first.processed_at == 1
    assert second.processing_started_at == 1
    assert second.processed_at == 1.5
    assert central.queue_bytes == 0
    assert central.bytes_processed == 1500
    assert [row["event_type"] for row in logger.events if row["packet_id"] == "a-1"] == [
        "RECEIVED",
        "PROCESS_START",
        "PROCESSED",
    ]
