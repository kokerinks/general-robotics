"""Keeps a robot or user connected to the cloud service."""

import asyncio
import logging
import ssl
from collections.abc import Awaitable, Callable
from typing import Any

import socketio

CONNECT_TIMEOUT = 30.0  # total seconds to keep trying the first connection
HANDSHAKE_TIMEOUT = 5.0  # seconds for the cloud to accept or refuse us
HEARTBEAT_INTERVAL = 2.0  # seconds between heartbeats
HEARTBEAT_REPLY_TIMEOUT = 2.0  # seconds without a reply before reconnecting

log = logging.getLogger("connection")


class CloudConnection:
    def __init__(self, url: str, auth: dict, namespace: str = "/") -> None:
        self._url = url
        self._auth = auth
        self._namespace = namespace
        self._heartbeats: asyncio.Task | None = None
        # What to send with each heartbeat, and what to do with (sent, reply).
        self.heartbeat_data: Callable[[], Any] = lambda: None
        self.on_heartbeat_reply: Callable[[Any, Any], Awaitable[None]] | None = None
        # Retries use exponential backoff with jitter: about 0.5s, 1s, 2s, 4s, then 5s.
        self._sio = socketio.AsyncClient(
            reconnection_delay=0.5,
            reconnection_delay_max=5,
            randomization_factor=0.25,
            handle_sigint=False,  # let asyncio.run handle Ctrl-C
            # By default, aiohttp reads SSL_CERT_FILE too early: before .env is loaded.
            websocket_extra_options={"ssl": ssl.create_default_context()},
        )
        self.on("connect", self._connected)
        self.on("connect_error", self._connect_failed)
        self.on("disconnect", self._disconnected)

    def on(self, event: str, handler: Callable) -> None:
        self._sio.on(event, handler, namespace=self._namespace)

    async def call(self, event: str, data: Any = None, timeout: float = 60) -> Any:
        """Send an event to the cloud and return its reply."""
        return await self._sio.call(
            event, data, namespace=self._namespace, timeout=timeout
        )

    async def connect(self) -> None:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            await self._sio.connect(
                self._url,
                auth=self._auth,
                transports=["websocket"],
                namespaces=[self._namespace],
                wait_timeout=HANDSHAKE_TIMEOUT,
                retry=True,
            )
        self._heartbeats = asyncio.create_task(self._send_heartbeats())

    async def wait_until_closed(self) -> None:
        """Return once the cloud replaces us or refuses to let us reconnect."""
        # Shielded, because cancelling _sio.wait() would cut the connection without
        # telling the cloud that we quit.
        await self.wait_for(asyncio.shield(self._sio.wait()))

    async def wait_for(self, awaitable: Awaitable[Any]) -> Any:
        """Wait for something, but raise if our heartbeats crash first."""
        waiting = asyncio.ensure_future(awaitable)
        try:
            await asyncio.wait(
                {waiting, self._heartbeats}, return_when=asyncio.FIRST_COMPLETED
            )
            if not waiting.done():
                log.error("stopping, because sending heartbeats failed")
                self._heartbeats.result()  # raises the error
            return waiting.result()
        finally:
            waiting.cancel()

    async def close(self) -> None:
        if self._heartbeats:
            self._heartbeats.cancel()
        await self._sio.shutdown()

    async def _connected(self) -> None:
        log.info("connected to cloud")

    async def _connect_failed(self, reason: object) -> None:
        log.warning("connection failed: %s", reason)
        # The cloud sends a dict when it refuses us; other failures are plain text.
        if isinstance(reason, dict):
            # In the background, because shutdown() waits for this handler to finish.
            self._sio.start_background_task(self._sio.shutdown)

    async def _disconnected(self, reason: str) -> None:
        log.warning("disconnected: %s", reason)

    async def _send_heartbeats(self) -> None:
        while True:
            if not self._sio.connected:
                await asyncio.sleep(0.1)  # send one soon after reconnecting
                continue
            websocket = self._sio.eio.ws
            data = self.heartbeat_data()
            try:
                reply = await self.call(
                    "heartbeat", data, timeout=HEARTBEAT_REPLY_TIMEOUT
                )
            except socketio.exceptions.BadNamespaceError:
                pass  # the connection was lost just now, so try again later
            except socketio.exceptions.TimeoutError:
                # Unless Socket.IO has already replaced the dead connection,
                # close it. Socket.IO then reconnects by itself.
                if self._sio.eio.ws is websocket:
                    log.warning("no reply to heartbeat, dropping the connection")
                    await websocket.close()
            else:
                if self.on_heartbeat_reply:
                    await self.on_heartbeat_reply(data, reply)
            await asyncio.sleep(HEARTBEAT_INTERVAL)
