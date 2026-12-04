"""FIFO central ingress queue and a finite-rate processor."""

from __future__ import annotations

import simpy

from src.logger import SimulationLogger
from src.models import CentralConfig, DataPacket


class CentralReceiver:
    def __init__(self, env: simpy.Environment, config: CentralConfig, logger: SimulationLogger) -> None:
        self.env = env
        self.config = config
        self.logger = logger
        self.ingress = simpy.Store(env)
        self.queue_bytes = 0
        self.processing_bytes = 0
        self.currently_processing: DataPacket | None = None
        self.bytes_received = 0
        self.bytes_processed = 0
        self.packets_received = 0
        self.packets_processed = 0
        self.max_queue_bytes = 0
        self._seen_ids: set[str] = set()
        env.process(self.processor())

    def receive(self, packet: DataPacket):
        if packet.packet_id in self._seen_ids:
            raise RuntimeError(f"packet {packet.packet_id} received twice")
        self._seen_ids.add(packet.packet_id)
        packet.received_at = self.env.now
        self.bytes_received += packet.size_bytes
        self.packets_received += 1
        self.queue_bytes += packet.size_bytes
        self.max_queue_bytes = max(self.max_queue_bytes, self.queue_bytes)
        self.logger.event(
            self.env.now,
            "RECEIVED",
            packet_id=packet.packet_id,
            server_id=packet.server_id,
            size_bytes=packet.size_bytes,
            is_backlog=packet.is_backlog,
        )
        return self.ingress.put(packet)

    def processor(self):
        while True:
            packet: DataPacket = yield self.ingress.get()
            self.queue_bytes -= packet.size_bytes
            self.currently_processing = packet
            self.processing_bytes = packet.size_bytes
            packet.processing_started_at = self.env.now
            self.logger.event(
                self.env.now,
                "PROCESS_START",
                packet_id=packet.packet_id,
                server_id=packet.server_id,
                size_bytes=packet.size_bytes,
                is_backlog=packet.is_backlog,
            )
            processing_time = packet.size_bytes / self.config.processing_rate_bytes_per_sec
            yield self.env.timeout(processing_time)
            packet.processed_at = self.env.now
            self.bytes_processed += packet.size_bytes
            self.packets_processed += 1
            self.currently_processing = None
            self.processing_bytes = 0
            self.logger.event(
                self.env.now,
                "PROCESSED",
                packet_id=packet.packet_id,
                server_id=packet.server_id,
                size_bytes=packet.size_bytes,
                is_backlog=packet.is_backlog,
            )

    def snapshot(self) -> dict:
        return {
            "time": self.env.now,
            "queue_bytes": self.queue_bytes,
            "processing_bytes": self.processing_bytes,
            "bytes_received": self.bytes_received,
            "bytes_processed": self.bytes_processed,
            "packets_received": self.packets_received,
            "packets_processed": self.packets_processed,
        }
