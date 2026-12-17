"""Authenticated obs-websocket v5, loopback only. No reconnect or mutation retries."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import socket
import time
from uuid import uuid4

import websocket


class ObsError(RuntimeError):
    """Messages are fixed local descriptions, never server comments or wire payloads."""


class ObsClient:
    def __init__(self, password: str, port=4455, timeout=5, connector=None):
        if not password or type(port) is not int or not 1 <= port <= 65535 or not 0 < timeout <= 30:
            raise ValueError("OBS requires a password, valid port and timeout (0,30]")
        self.socket = None
        self.healthy = False
        self.events = []
        self.timeout = timeout
        raw_socket = None
        try:
            if connector:
                self.socket = connector()
            else:
                # A preconnected socket prevents DNS/proxy environment from redirecting credentials.
                raw_socket = socket.create_connection(("127.0.0.1", port), timeout)
                self.socket = websocket.create_connection(f"ws://127.0.0.1:{port}", timeout=timeout,
                                                          socket=raw_socket, redirect_limit=0)
            hello = self._receive()
            auth = hello.get("d", {}).get("authentication")
            if hello.get("op") != 0 or not isinstance(auth, dict) or hello["d"].get("rpcVersion", 0) < 1:
                raise ObsError("OBS authentication must be enabled; RPC 1 required")
            secret = base64.b64encode(hashlib.sha256((password + auth["salt"]).encode()).digest()).decode()
            response = base64.b64encode(hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
            self.socket.send(json.dumps({"op": 1, "d": {"rpcVersion": 1, "authentication": response,
                                                       "eventSubscriptions": 64}}))
            identified = self._receive()
            if identified.get("op") != 2 or identified.get("d", {}).get("negotiatedRpcVersion") != 1:
                raise ObsError("OBS authentication or RPC negotiation failed")
            self.healthy = True
        except BaseException as exc:
            self.close()
            if raw_socket:
                raw_socket.close()
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise ObsError("OBS connection/authentication failed; check local server and password") from None

    def _receive(self):
        raw = self.socket.recv()
        if not isinstance(raw, str) or len(raw) > 2_000_000:
            raise ObsError("Unexpected OBS message")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ObsError("Unexpected OBS message")
        return value

    def request(self, name, data=None):
        if not self.healthy:
            raise ObsError("OBS connection is no longer usable; inspect recording manually")
        identifier = uuid4().hex
        try:
            self.socket.settimeout(self.timeout)
            self.socket.send(json.dumps({"op": 6, "d": {"requestType": name, "requestId": identifier,
                                                       "requestData": data or {}}}))
            deadline = time.monotonic() + self.timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ObsError("OBS response deadline exceeded")
                self.socket.settimeout(remaining)
                message = self._receive()
                body = message.get("d", {})
                if message.get("op") == 5:
                    if body.get("eventType") in ("RecordStateChanged", "RecordFileChanged"):
                        self.events.append(body)
                        if len(self.events) > 1000:
                            raise ObsError("Too many recording transitions")
                    continue
                if message.get("op") != 7 or body.get("requestId") != identifier or body.get("requestType") != name:
                    raise ObsError("OBS response identity mismatch")
                if body.get("requestStatus", {}).get("result") is not True:
                    raise ObsError("OBS request rejected")
                result = body.get("responseData", {})
                if not isinstance(result, dict):
                    raise ObsError("Invalid OBS response")
                return result
        except BaseException as exc:
            # Even rejection invalidates ownership, keeping failures conservative and deterministic.
            self.close()
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise ObsError("OBS request failed; no retry or automatic reconnect was attempted") from None

    def take_events(self):
        events, self.events = self.events, []
        return events

    def close(self):
        self.healthy = False
        if self.socket is not None:
            try:
                self.socket.close()
            except Exception:
                pass


class RecordingOwner:
    """Track the continuous start event sequence; relinquish control on any unexpected change."""
    def __init__(self, client):
        self.client = client
        self.owned = False
        self.started = False
        self.starting = False
        self.stop_sent = False
        self.last_duration = None

    def start(self):
        status = self.client.request("GetRecordStatus")
        if status.get("outputActive") is not False:
            raise ObsError("OBS is already recording or its state is unknown")
        self.client.take_events()
        self.client.request("StartRecord")
        self.owned = True  # only after an acknowledged StartRecord on this connection

    def check(self, allow_starting=False):
        status = self.client.request("GetRecordStatus")
        for event in self.client.take_events():
            state = event.get("eventData", {}).get("outputState")
            if event.get("eventType") == "RecordStateChanged" and state == "OBS_WEBSOCKET_OUTPUT_STARTING" and not self.starting and not self.started:
                self.starting = True
            elif event.get("eventType") == "RecordStateChanged" and state == "OBS_WEBSOCKET_OUTPUT_STARTED" and not self.started:
                self.started = True
            else:
                self.owned = False
                raise ObsError("Recording changed externally; automatic stop disabled")
        duration = status.get("outputDuration")
        if allow_starting and not self.started and status.get("outputActive") is False:
            return status
        if (status.get("outputActive") is not True or status.get("outputPaused") is not False or
            type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0 or
            (self.last_duration is not None and duration < self.last_duration)):
            self.owned = False
            raise ObsError("Recording continuity lost; automatic stop disabled")
        self.last_duration = duration
        return status

    def stop(self):
        if not self.owned or not self.client.healthy or self.stop_sent:
            raise ObsError("Recording ownership unconfirmed; inspect OBS manually")
        self.check()  # drains transitions received before the final status response
        if not self.started:
            self.owned = False
            raise ObsError("Start event unconfirmed; inspect OBS manually")
        self.stop_sent = True
        self.owned = False  # timeout must never cause a second StopRecord
        result = self.client.request("StopRecord")
        return result.get("outputPath")
