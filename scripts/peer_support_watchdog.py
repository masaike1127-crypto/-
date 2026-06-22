import argparse
import atexit
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

if os.name == "nt":
    import msvcrt


def health_ok(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            return response.status == 200 and bool(json.loads(response.read().decode("utf-8")).get("ok"))
    except Exception:
        return False


def acquire_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+b")
    handle.seek(0)
    handle.write(b"1")
    handle.flush()
    if os.name == "nt":
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            handle.close()
            return None
    return handle


def release_lock(handle) -> None:
    if not handle:
        return
    if os.name == "nt":
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    handle.close()


def start_server(repo_root: Path, port: int) -> None:
    app_path = repo_root / "peer_support_mvp.py"
    tmp_dir = repo_root / "data" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    log_file = open(tmp_dir / "peer_support.log", "ab", buffering=0)
    err_file = open(tmp_dir / "peer_support.err", "ab", buffering=0)
    env = os.environ.copy()
    env["PEER_SUPPORT_PORT"] = str(port)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        [sys.executable, str(app_path)],
        cwd=str(repo_root),
        env=env,
        stdout=log_file,
        stderr=err_file,
        stdin=subprocess.DEVNULL,
        close_fds=False,
        creationflags=creationflags,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=7870)
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    lock_handle = acquire_lock(repo_root / "data" / "tmp" / "peer_support_watchdog.lock")
    if lock_handle is None:
        return 0
    atexit.register(release_lock, lock_handle)

    while True:
        if not health_ok(args.port):
            start_server(repo_root, args.port)
            time.sleep(3)
        time.sleep(max(5, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
