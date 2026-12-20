"""One edge transmitter, two logical queues, and an outage schedule."""

from __future__ import annotations

from collections import deque

import simpy

from src.central_receiver import CentralReceiver
from src.logger import SimulationLogger
from src.models import DataPacket, PacketSpec, ServerConfig
from src.policies import Decision, EdgeView, Policy


class EdgeServer:
    def __init__(
        self,
        env: simpy.Environment,
        config: ServerConfig,
        specs: tuple[PacketSpec, ...],
        central: CentralReceiver,
        policy: Policy,
        logger: SimulationLogger,
        duration: float,
        on_connectivity_change=None,
    ) -> None:
        self.env = env
        self.config = config
        self.server_id = config.server_id
        self.specs = specs
        self.central = central
        self.policy = policy
        self.logger = logger
        self.duration = duration
        self.on_connectivity_change = on_connectivity_change
        self.link_rate_bytes_per_sec = config.link_rate_bytes_per_sec
        self.new_queue: deque[DataPacket] = deque()
        self.backlog_queue: deque[DataPacket] = deque()
        self._new_bytes = 0
        self._backlog_bytes = 0
        self.packets: list[DataPacket] = []
        self.in_flight: DataPacket | None = None
        self.connected = not config.disconnected_at(0.0)
        self._wake_event = env.event()
        self._connected_event = env.event()
        self._disconnect_event = env.event()
        env.process(self._generator())
        env.process(self._connection_manager())
        env.process(self._sender())

    @property
    def new_bytes(self) -> int:
        return self._new_bytes

    @property
    def backlog_bytes(self) -> int:
        return self._backlog_bytes

    @property
    def queued_bytes(self) -> int:
        return self.new_bytes + self.backlog_bytes

    @property
    def in_flight_bytes(self) -> int:
        return 0 if self.in_flight is None else self.in_flight.size_bytes

    def wake(self) -> None:
        if not self._wake_event.triggered:
            self._wake_event.succeed()

    def _refresh_events(self) -> None:
        if self._wake_event.triggered:
            self._wake_event = self.env.event()
        if self._disconnect_event.triggered:
            self._disconnect_event = self.env.event()
        if self._connected_event.triggered:
            self._connected_event = self.env.event()

    def _view(self) -> EdgeView:
        return EdgeView(
            now=self.env.now,
            connected=self._schedule_connected(),
            new_count=len(self.new_queue),
            backlog_count=len(self.backlog_queue),
            new_bytes=self.new_bytes,
            backlog_bytes=self.backlog_bytes,
            next_new_size=self.new_queue[0].size_bytes if self.new_queue else None,
            next_backlog_size=self.backlog_queue[0].size_bytes if self.backlog_queue else None,
            link_rate_bytes_per_sec=self.link_rate_bytes_per_sec,
        )

    def _generator(self):
        for spec in self.specs:
            yield self.env.timeout(spec.created_at - self.env.now)
            is_backlog = self.config.disconnected_at(spec.created_at)
            packet = DataPacket(
                packet_id=f"{spec.server_id}-{spec.sequence_number}",
                server_id=spec.server_id,
                sequence_number=spec.sequence_number,
                created_at=spec.created_at,
                size_bytes=spec.size_bytes,
                is_backlog=is_backlog,
            )
            self.packets.append(packet)
            if is_backlog:
                self.backlog_queue.append(packet)
                self._backlog_bytes += packet.size_bytes
            else:
                self.new_queue.append(packet)
                self._new_bytes += packet.size_bytes
            self.logger.event(
                self.env.now,
                "GENERATED",
                packet_id=packet.packet_id,
                server_id=packet.server_id,
                size_bytes=packet.size_bytes,
                is_backlog=packet.is_backlog,
                sequence_number=packet.sequence_number,
            )
            self.wake()

    def _connection_manager(self):
        timeline: list[tuple[float, bool]] = []
        for window in self.config.outages:
            timeline.append((window.disconnect_at, False))
            timeline.append((window.reconnect_at, True))
        timeline.sort(key=lambda item: (item[0], 0 if not item[1] else 1))
        for instant, connected in timeline:
            if instant > self.duration:
                break
            delay = instant - self.env.now
            if delay > 0:
                yield self.env.timeout(delay)
            if connected == self.connected:
                continue
            self.connected = connected
            self.logger.event(
                self.env.now,
                "CONNECT" if connected else "DISCONNECT",
                server_id=self.server_id,
            )
            if connected:
                if not self._connected_event.triggered:
                    self._connected_event.succeed()
            else:
                if not self._disconnect_event.triggered:
                    self._disconnect_event.succeed()
            if self.on_connectivity_change is not None:
                self.on_connectivity_change()
            self.wake()

    def _schedule_connected(self) -> bool:
        # The outage window is the source of truth, so a sender cannot start a
        # packet in the same instant a disconnect is scheduled.
        return not self.config.disconnected_at(self.env.now)

    def _sender(self):
        while self.env.now < self.duration - 1e-12:
            self._refresh_events()
            if not self._schedule_connected():
                yield self._connected_event
                continue
            decision, wait = self.policy.choose(self._view())
            if decision == Decision.WAIT:
                events = [self._wake_event, self._disconnect_event]
                if wait is not None and wait > 0:
                    events.append(self.env.timeout(wait))
                elif wait is not None:
                    yield self.env.timeout(0)
                    continue
                yield self.env.any_of(events)
                continue
            queue = self.new_queue if decision == Decision.NEW else self.backlog_queue
            if not queue or not self._schedule_connected():
                yield self._wake_event
                continue
            packet = queue.popleft()
            if decision == Decision.NEW:
                self._new_bytes -= packet.size_bytes
            else:
                self._backlog_bytes -= packet.size_bytes
            self.in_flight = packet
            packet.transmission_started_at = self.env.now
            self.policy.on_transmission_started(decision, packet.size_bytes, self.env.now)
            self.logger.event(
                self.env.now,
                "TX_START",
                packet_id=packet.packet_id,
                server_id=packet.server_id,
                size_bytes=packet.size_bytes,
                is_backlog=packet.is_backlog,
                queue=decision.value,
            )
            duration = packet.size_bytes / self.link_rate_bytes_per_sec
            yield self.env.timeout(duration)
            packet.sent_at = self.env.now
            self.in_flight = None
            self.policy.on_transmission_finished(decision, packet.size_bytes, self.env.now)
            self.logger.event(
                self.env.now,
                "SENT",
                packet_id=packet.packet_id,
                server_id=packet.server_id,
                size_bytes=packet.size_bytes,
                is_backlog=packet.is_backlog,
            )
            yield self.central.receive(packet)
