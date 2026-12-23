#!/usr/bin/env python3
"""Regression tests for ConcurrentQuestHTTPServer concurrency, Content-Length, and idle-preconnect resilience."""

import concurrent.futures
import http.client
import json
import os
import socket
import tempfile
import threading
import time
import urllib.request

import server


def _make_minimal_pack(root_dir: str) -> str:
    chapters_dir = os.path.join(root_dir, "config", "ftbquests", "quests", "chapters")
    os.makedirs(chapters_dir, exist_ok=True)
    with open(os.path.join(chapters_dir, "test_chapter.snbt"), "w", encoding="utf-8") as f:
        f.write(
            '{\n'
            '\tid: "0000000000000001"\n'
            '\tfilename: "test_chapter"\n'
            '\tgroup: ""\n'
            '\torder_index: 0\n'
            '\ttitle: "Test Chapter"\n'
            '\tquests: [\n'
            '\t\t{\n'
            '\t\t\tid: "0000000000000002"\n'
            '\t\t\tx: 0.0d\n'
            '\t\t\ty: 0.0d\n'
            '\t\t\ttitle: "First Quest"\n'
            '\t\t\ttasks: [{ id: "0000000000000003", type: "checkmark" }]\n'
            '\t\t}\n'
            '\t]\n'
            '}\n'
        )
    return root_dir


def _fetch_raw(host: str, port: int, path: str, timeout: float = 5.0):
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, dict(resp.getheaders()), body
    finally:
        conn.close()


def run_tests():
    passed = 0

    def check(cond: bool, msg: str):
        nonlocal passed
        if not cond:
            raise AssertionError(f"FAILED: {msg}")
        passed += 1

    # Use real fib-pack if available adjacent to repo, otherwise a minimal temp pack
    repo_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    fib_pack = os.path.join(repo_parent, "fib-pack")
    tmp_ctx = None
    if os.path.isdir(os.path.join(fib_pack, "config", "ftbquests")):
        pack_dir = fib_pack
    else:
        tmp_ctx = tempfile.TemporaryDirectory()
        pack_dir = _make_minimal_pack(tmp_ctx.name)

    try:
        server.set_active_pack(pack_dir)
        httpd = server.ConcurrentQuestHTTPServer(("127.0.0.1", 0), server.QuestEditorHandler)
        host, port = httpd.server_address
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()

        try:
            # 1. Verify server config attributes
            check(httpd.daemon_threads is True, "daemon_threads should be True")
            check(httpd.allow_reuse_address is True, "allow_reuse_address should be True")
            check(getattr(server.QuestEditorHandler, "timeout", None) is not None, "handler timeout must be set")
            check(server.QuestEditorHandler.timeout > 0, "handler timeout must be positive")

            # 2. Simulate 4 Edge speculative preconnect idle TCP sockets (never sending HTTP request line)
            idle_sockets = []
            for _ in range(4):
                s = socket.create_connection((host, port), timeout=3.0)
                idle_sockets.append(s)

            # Give server a moment to accept those idle sockets
            time.sleep(0.1)

            # 3. Fire 24 concurrent requests across endpoints while idle sockets remain open
            endpoints = [
                "/",
                "/quest_engine.js",
                "/api/current_pack",
                "/api/quests",
                "/api/validate",
                "/api/quest_clusters",
                "/api/addons",
                "/api/reward_tables",
            ]
            if pack_dir == fib_pack:
                endpoints.append("/api/texture?id=fib:textures/gui/quests/bg_occult_ritual.png")

            tasks = [endpoints[i % len(endpoints)] for i in range(24)]
            t0 = time.monotonic()
            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                futures = [pool.submit(_fetch_raw, host, port, ep, 5.0) for ep in tasks]
                results = [f.result(timeout=8.0) for f in futures]
            elapsed = time.monotonic() - t0

            check(elapsed < 5.0, f"24 concurrent requests with 4 idle sockets took too long: {elapsed:.2f}s")

            for ep, (status, headers, body) in zip(tasks, results):
                check(status == 200, f"{ep} returned HTTP {status} instead of 200")
                cl_key = next((k for k in headers if k.lower() == "content-length"), None)
                check(cl_key is not None, f"{ep} missing Content-Length header")
                check(int(headers[cl_key]) == len(body), f"{ep} Content-Length mismatch: {headers[cl_key]} != {len(body)}")
                if ep.startswith("/api/") and not ep.startswith("/api/texture"):
                    parsed = json.loads(body.decode("utf-8"))
                    check(isinstance(parsed, (dict, list)), f"{ep} did not return valid JSON object/array")

            # Clean up idle sockets
            for s in idle_sockets:
                try:
                    s.close()
                except OSError:
                    pass

            # 4. Verify idle socket timeout release with a short-timeout handler subclass
            class ShortTimeoutHandler(server.QuestEditorHandler):
                timeout = 0.4

            httpd2 = server.ConcurrentQuestHTTPServer(("127.0.0.1", 0), ShortTimeoutHandler)
            h2, p2 = httpd2.server_address
            t2 = threading.Thread(target=httpd2.serve_forever, daemon=True)
            t2.start()
            try:
                idle = socket.create_connection((h2, p2), timeout=2.0)
                idle.settimeout(2.0)
                t_start = time.monotonic()
                data = idle.recv(16)
                dt = time.monotonic() - t_start
                idle.close()
                check(data == b"", "idle socket should be closed by server after timeout")
                check(dt < 1.5, f"idle socket took too long to close: {dt:.2f}s")
            finally:
                httpd2.shutdown()
                httpd2.server_close()

        finally:
            httpd.shutdown()
            httpd.server_close()
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

    print(f"test_server_concurrency: ALL {passed} assertions passed (pack={os.path.basename(pack_dir)})")


if __name__ == "__main__":
    run_tests()
