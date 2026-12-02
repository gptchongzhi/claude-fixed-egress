#!/usr/bin/env python3
"""Loopback HTTP proxy relay gated on fresh, independently verified egress IP evidence."""

import argparse
import asyncio
import ipaddress
import json
import signal
import ssl
import sys
import time
from pathlib import Path

from prepare import port, public_ip

VERIFIERS = ("api.ipify.org", "checkip.amazonaws.com")
LOCAL = "127.0.0.1"
TLS = ssl.create_default_context()


async def headers(reader):
    lines = (await reader.readuntil(b"\r\n\r\n"))[:-4].split(b"\r\n")
    status = lines[0].split()
    if len(status) < 2 or status[0] not in (b"HTTP/1.0", b"HTTP/1.1") or status[1] != b"200":
        raise ValueError("unsuccessful verification response")
    return {k.strip().lower(): v.strip().lower() for k, v in (line.split(b":", 1) for line in lines[1:])}


async def ip_body(reader, fields):
    limit = 128
    body = bytearray()
    if b"transfer-encoding" in fields:
        if fields[b"transfer-encoding"] != b"chunked":
            raise ValueError("unsupported encoding")
        while True:
            line = await reader.readuntil(b"\r\n")
            if len(line) > 64:
                raise ValueError("oversized chunk header")
            n = int(line.split(b";", 1)[0].strip(), 16)
            if n == 0:
                break
            if n < 0 or n > limit - len(body):
                raise ValueError("oversized body")
            body.extend(await reader.readexactly(n))
            if await reader.readexactly(2) != b"\r\n":
                raise ValueError("invalid chunk")
    elif b"content-length" in fields:
        n = int(fields[b"content-length"])
        if not 0 < n <= limit:
            raise ValueError("invalid body size")
        body.extend(await reader.readexactly(n))
    else:
        while len(body) <= limit:
            part = await reader.read(limit + 1 - len(body))
            if not part:
                break
            body.extend(part)
        if len(body) > limit:
            raise ValueError("oversized body")
    return ipaddress.ip_address(body.decode("ascii").strip())


async def fetch_ip(upstream_port, host):
    reader, writer = await asyncio.open_connection(LOCAL, upstream_port, limit=8192)
    try:
        writer.write(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
        await writer.drain()
        await headers(reader)
        await writer.start_tls(TLS, server_hostname=host, ssl_handshake_timeout=4.0)
        writer.write(
            f"GET / HTTP/1.1\r\nHost: {host}\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n".encode()
        )
        await writer.drain()
        return await ip_body(reader, await headers(reader))
    finally:
        writer.transport.abort()


async def prove(upstream_port, expected, *, fetch=fetch_ip, timeout=3.0):
    expected = ipaddress.ip_address(expected)
    checks = [
        asyncio.create_task(asyncio.wait_for(fetch(upstream_port, host), timeout))
        for host in VERIFIERS
    ]
    try:
        for result in asyncio.as_completed(checks):
            if ipaddress.ip_address(await result) != expected:
                return False
        return True
    except (OSError, ValueError, EOFError, asyncio.LimitOverrunError):
        return False
    finally:
        for check in checks:
            check.cancel()
        await asyncio.gather(*checks, return_exceptions=True)


async def relay(reader, writer, last_activity, permit):
    while True:
        remaining = 900 - (time.monotonic() - last_activity[0])
        if remaining <= 0:
            raise TimeoutError("idle")
        try:
            block = await asyncio.wait_for(reader.read(65536), remaining)
        except TimeoutError:
            continue
        if not permit():
            raise ConnectionAbortedError("egress verification expired")
        if not block:
            if writer.can_write_eof():
                writer.write_eof()
                await writer.drain()
            return
        last_activity[0] = time.monotonic()
        writer.write(block)
        await asyncio.wait_for(writer.drain(), timeout=900)


class Guard:
    def __init__(self, probe, *, upstream_port, new_ttl=1.0, active_interval=2.0, max_age=6.0):
        self.probe = probe
        self.port = upstream_port
        self.new_ttl, self.interval, self.max_age = new_ttl, active_interval, max_age
        self.checked = float("-inf")
        self.wall_checked = float("-inf")
        self.allowed = False
        self.generation = 0
        self.closed = False
        self.active = set()
        self.handlers = set()
        self.pending = None
        self.wake = asyncio.Event()

    def age(self):
        wall_age = time.time() - self.wall_checked
        if wall_age < 0:
            return float("inf")
        return max(time.monotonic() - self.checked, wall_age)

    def permitted(self, generation):
        return self.allowed and self.generation == generation and self.age() < self.max_age

    def revoke(self):
        self.generation += 1
        self.allowed = False
        for pair in tuple(self.active):
            for writer in pair:
                writer.transport.abort()
        self.active.clear()
        self.wake.set()

    async def refresh(self):
        started = time.monotonic()
        wall_started = time.time()
        try:
            ok = await self.probe()
        except Exception:
            ok = False
        wall_elapsed = time.time() - wall_started
        if not 0 <= wall_elapsed < self.max_age or time.monotonic() - started >= self.max_age:
            ok = False
        if not ok or self.closed or (self.active and self.age() >= self.max_age):
            self.revoke()
        self.checked = started
        self.wall_checked = wall_started
        self.allowed = bool(ok) and not self.closed
        self.wake.set()
        return self.allowed

    def start_check(self):
        if self.pending is None or self.pending.done():
            self.pending = asyncio.create_task(self.refresh())
        return self.pending

    async def validated(self):
        if self.closed:
            return False
        if self.allowed and self.age() >= self.max_age:
            self.revoke()
        if self.pending is not None and not self.pending.done():
            return await asyncio.shield(self.pending)
        if self.age() < self.new_ttl:
            return self.allowed
        return await asyncio.shield(self.start_check())

    async def watch(self):
        while not self.closed:
            self.wake.clear()
            deadline = None
            if self.active:
                age = self.age()
                if age >= self.max_age:
                    self.revoke()
                    continue
                if age >= self.interval:
                    self.start_check()
                    deadline = min(0.25, self.max_age - age)
                else:
                    deadline = min(0.25, self.interval - age)
            try:
                await asyncio.wait_for(self.wake.wait(), deadline)
            except TimeoutError:
                pass

    async def handle(self, reader, client):
        if self.closed or len(self.handlers) >= 256:
            client.transport.abort()
            return
        task = asyncio.current_task()
        self.handlers.add(task)
        upstream, pair, pumps = None, None, []
        graceful = False
        try:
            if not await self.validated():
                return
            generation = self.generation
            remote, upstream = await asyncio.wait_for(asyncio.open_connection(LOCAL, self.port), 2)
            if not self.permitted(generation):
                return
            pair = (client, upstream)
            self.active.add(pair)
            self.wake.set()
            activity = [time.monotonic()]

            def permit():
                return self.permitted(generation)

            pumps = [
                asyncio.create_task(relay(reader, upstream, activity, permit)),
                asyncio.create_task(relay(remote, client, activity, permit)),
            ]
            await asyncio.gather(*pumps)
            graceful = True
        except (OSError, EOFError):
            pass
        finally:
            if pair is not None:
                self.active.discard(pair)
            self.handlers.discard(task)
            self.wake.set()
            for pump in pumps:
                pump.cancel()
            for writer in (client, upstream):
                if writer is not None:
                    if graceful:
                        writer.close()
                    else:
                        writer.transport.abort()
            if pumps:
                await asyncio.gather(*pumps, return_exceptions=True)

    async def close(self):
        self.closed = True
        self.revoke()
        tasks = list(self.handlers)
        if self.pending is not None:
            tasks.append(self.pending)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def serve(front, back, expected):
    guard = Guard(lambda: prove(back, expected), upstream_port=back)
    done = asyncio.Event()
    loop = asyncio.get_running_loop()
    if sys.platform != "win32":
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, done.set)
    async with await asyncio.start_server(guard.handle, LOCAL, front) as server:
        watcher = asyncio.create_task(guard.watch())
        try:
            await done.wait()
        finally:
            server.close()
            await guard.close()
            await watcher


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--check", action="store_true", help="Verify through the running guard")
    args = parser.parse_args()
    try:
        with args.config.open(encoding="utf-8-sig") as stream:
            config = json.load(stream)
        expected = public_ip(config["expected_ip"])
        front = port(config["listen_port"])
        back = port(config["upstream_port"])
        if front == back:
            raise ValueError("guard and backend ports must differ")
    except (OSError, ValueError, TypeError, KeyError):
        parser.exit(2, "Invalid or unreadable guard configuration\n")
    if args.check:
        # The guard itself may need to finish a fresh round of probes before forwarding.
        if not asyncio.run(prove(front, expected, timeout=8.0)):
            parser.exit(1, "Guard is unavailable or the requested exit could not be verified\n")
        print(f"Verified fixed exit {expected}")
    else:
        try:
            asyncio.run(serve(front, back, expected))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
