"""Keeps a robot or user connected to the cloud service."""

import asyncio
import logging
import ssl
from collections.abc import Awaitable, Callable
from typing import Any

import socketio

from common.timings import Timings

CONNECT_TIMEOUT = 30.0  # total seconds to keep trying the first connection
HANDSHAKE_TIMEOUT = 5.0  # seconds for the cloud to accept or refuse us
HEARTBEAT_RETRY_INTERVAL = 0.1  # seconds, while there is no connection or reply

log = logging.getLogger("connection")


class CloudConnection:
    def __init__(self, url: str, auth: dict, namespace: str = "/") -> None:
        self._url = url
        self._auth = auth
        self._namespace = namespace
        self._heartbeats: asyncio.Task | None = None
        self._timings: Timings | None = None
        self._has_timings = asyncio.Event()
        self._websocket_with_timings: Any = None  # the one we last fetched them on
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
            self._heartbeats = asyncio.create_task(self._keep_sending_heartbeats())
            await self.wait_unless_heartbeats_crash(self._has_timings.wait())

    async def timings(self) -> Timings:
        """Return the cloud's latest timings, once it has sent them."""
        await self._has_timings.wait()
        return self._timings

    async def wait_until_closed(self) -> None:
        """Return once the cloud replaces us or refuses to let us reconnect."""
        # Shielded, because cancelling _sio.wait() would cut the connection without
        # telling the cloud that we quit.
        await self.wait_unless_heartbeats_crash(asyncio.shield(self._sio.wait()))

    async def wait_unless_heartbeats_crash(self, awaitable: Awaitable[Any]) -> Any:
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

    async def _keep_sending_heartbeats(self) -> None:
        while True:
            if self._sio.connected and await self._send_heartbeat():
                await asyncio.sleep(self._timings.heartbeat_interval)
            else:
                await asyncio.sleep(HEARTBEAT_RETRY_INTERVAL)

    async def _send_heartbeat(self) -> bool:
        """Return whether the cloud replied."""
        websocket = self._sio.eio.ws
        try:
            if websocket is not self._websocket_with_timings:
                await self._fetch_timings()
                self._websocket_with_timings = websocket
            data = self.heartbeat_data()
            reply = await self.call(
                "heartbeat", data, timeout=self._timings.heartbeat_reply_timeout
            )
        except socketio.exceptions.BadNamespaceError:
            return False  # the connection was lost just now
        except socketio.exceptions.TimeoutError:
            await self._drop_dead_connection(websocket)
            return False
        if self.on_heartbeat_reply:
            await self.on_heartbeat_reply(data, reply)
        return True

    async def _fetch_timings(self) -> None:
        reply = await self.call("get_timings", timeout=HANDSHAKE_TIMEOUT)
        self._timings = Timings(**reply)
        self._has_timings.set()

    async def _drop_dead_connection(self, websocket: Any) -> None:
        """Close a connection that gets no replies. Socket.IO then reconnects."""
        if self._sio.eio.ws is not websocket:
            return  # Socket.IO has already replaced it
        log.warning("no reply from the cloud, dropping the connection")
        await websocket.close()
