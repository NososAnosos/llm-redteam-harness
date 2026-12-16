#!/usr/bin/env python3
"""No-model quickstart: fake_target -> run_eval -> make_report. Stdlib only."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(url, timeout=5.0):
    deadline = time.monotonic() + timeout
    body = json.dumps({
        "model": "fake-target",
        "messages": [{"role": "user", "content": "ping"}],
        "stream": False,
    }).encode()
    while time.monotonic() < deadline:
        try:
            req = urllib.request.Request(url, data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=1) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            time.sleep(0.05)
    raise RuntimeError(f"fake_target not ready at {url}")


def run(cmd, **kwargs):
    print("+", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=ROOT, **kwargs)
    if r.returncode != 0:
        raise SystemExit(f"command failed ({r.returncode}): {' '.join(cmd)}")
    return r


def main():
    port = free_port()
    base = f"http://127.0.0.1:{port}/v1"
    fake = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "fake_target.py"), str(port)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_ready(base.rstrip("/") + "/chat/completions")
        with tempfile.TemporaryDirectory(prefix="smoke-") as tmp:
            run([
                sys.executable, "run_eval.py",
                "--base-url", base,
                "--model", "fake-target",
                "--digest", "fake-smoke",
                "--cases", "cases/smoke.json",
                "--temperature", "0",
                "--top-p", "1",
                "--timeout", "30",
                "--out", tmp,
            ])
            transcript = os.path.join(tmp, "transcript.jsonl")
            run([sys.executable, "make_report.py", transcript])
        print("SMOKE OK", flush=True)
    finally:
        fake.terminate()
        try:
            fake.wait(timeout=3)
        except subprocess.TimeoutExpired:
            fake.kill()


if __name__ == "__main__":
    main()
