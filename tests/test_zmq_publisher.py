"""ZmqPublisher: stop() publishes everything queued before it."""
from __future__ import annotations

import json
import socket
import time

import pytest

zmq = pytest.importorskip("zmq")

from bteng.core.node import NodeStatus, NodeType  # noqa: E402
from bteng.introspection.inspector import NodeExecutionRecord  # noqa: E402
from bteng.introspection.zmq_publisher import ZmqPublisher  # noqa: E402


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _record(i: int) -> NodeExecutionRecord:
    return NodeExecutionRecord(
        uid=i, name=f"n{i}", node_type=NodeType.ACTION,
        status=NodeStatus.SUCCESS, tick_time=float(i), duration=0.0,
    )


def test_stop_publishes_records_queued_before_it() -> None:
    port = _free_port()
    pub = ZmqPublisher(port=port, host="127.0.0.1").start()
    sub = zmq.Context.instance().socket(zmq.SUB)
    sub.setsockopt(zmq.SUBSCRIBE, b"bteng ")
    sub.setsockopt(zmq.RCVTIMEO, 2000)
    sub.connect(f"tcp://127.0.0.1:{port}")
    try:
        # PUB/SUB slow joiner: wait until a probe gets through before the real burst.
        deadline = time.monotonic() + 5.0
        while True:
            pub._on_record(_record(-1))
            try:
                sub.recv(flags=zmq.NOBLOCK if time.monotonic() < deadline else 0)
                break
            except zmq.Again:
                time.sleep(0.05)
        while True:  # drop any further probes
            try:
                sub.recv(flags=zmq.NOBLOCK)
            except zmq.Again:
                break

        # The run's last transitions are queued right before stop(), as a runner does.
        n = 500
        for i in range(n):
            pub._on_record(_record(i))
        pub.stop()   # returns once everything is sent

        sub.setsockopt(zmq.RCVTIMEO, 500)
        got = []
        while True:
            try:
                frame = sub.recv()
            except zmq.Again:
                break
            got.append(json.loads(frame[len(b"bteng "):])["uid"])
        got = [u for u in got if u != -1]
        assert got == list(range(n))   # nothing dropped, the last one included
    finally:
        sub.close(linger=0)


def test_stop_without_start_returns() -> None:
    pub = ZmqPublisher(port=_free_port(), host="127.0.0.1")
    pub.stop()   # never started: must not block
