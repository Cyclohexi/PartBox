"""PartBox 启动入口：支持本机访问及局域网三人小队互联。"""

import argparse
import os
from pathlib import Path
import socket
import sys
import threading
import webbrowser

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
os.chdir(ROOT_DIR)

import uvicorn


def _find_available_port(preferred: int) -> int:
    for port in [preferred, *range(preferred + 1, preferred + 20)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    return preferred


def _get_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            return ip if not ip.startswith("127.") else None
    except Exception:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Start PartBox server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (0.0.0.0 allows LAN teammate access)")
    parser.add_argument("--port", type=int, default=8000, help="Preferred port")
    parser.add_argument("--open", action="store_true", help="Open browser automatically after startup")
    args = parser.parse_args()

    port = _find_available_port(args.port)
    if port != args.port:
        print(f"[PartBox] 端口 {args.port} 已被占用，自动切换至 {port}")
    local_url = f"http://127.0.0.1:{port}"
    print(f"[PartBox] 本机访问: {local_url}")
    lan_ip = _get_lan_ip()
    if lan_ip and args.host == "0.0.0.0":
        print(f"[PartBox] 队友局域网访问: http://{lan_ip}:{port}")
    if args.open:
        threading.Timer(1.5, lambda: webbrowser.open(local_url)).start()
    uvicorn.run("backend.main:app", host=args.host, port=port, reload=False)


if __name__ == "__main__":
    main()
