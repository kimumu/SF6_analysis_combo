"""Loopback server for viewing Codex replay reviews and preparing review batches."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import threading
from urllib.parse import parse_qs, urlsplit
import webbrowser

from . import review_batch
from .codex_reviews import MAX_BYTES, ReviewLibrary, decode_review
from .move_logs import load_rounds, has_logs

ASSETS = {
    "/app_ui.js", "/app_reviews.js", "/app_combat.js", "/app_setplay.js",
    "/app_compare.js", "/app_moves.js", "/app_reviews.css",
}


def media_range(header: str | None, size: int) -> tuple[int, int]:
    """Resolve a single HTTP byte range, including browser suffix/open-ended requests."""
    if size <= 0:
        raise ValueError("Empty media")
    if header is None:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError("Invalid range")
    first, last = match.groups()
    if not first:
        length = int(last)
        if length <= 0:
            raise ValueError("Invalid suffix range")
        return max(0, size - length), size - 1
    start, end = int(first), min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        raise ValueError("Range outside media")
    return start, end


def make_server(root: Path, output: Path, port=0, *, move_logs=None):
    root = root.resolve()
    move_logs = (move_logs or root / "move_logs").resolve()
    reviews = ReviewLibrary(output.resolve(), [root / "videos", review_batch.DEFAULT, review_batch.AUTO_REPLAYS])
    folder_lock = threading.Lock()
    token = secrets.token_urlsafe(32)
    page = Path(__file__).with_name("app_reviews.html").read_bytes().replace(b"__TOKEN__", token.encode())

    def batch_request(route, data):
        if route == "/api/reviews/folder":
            return {"folder": review_batch.choose_folder()}
        if route == "/api/reviews/series":
            key = data.get("batch")
            if "numbers" in data:
                key = review_batch.queue(reviews, key, data["numbers"])
            elif "retry" in data:
                review_batch.hold(reviews, key, data["retry"], "")
            return review_batch.progress(reviews, key, move_logs=move_logs)

        folder = data.get("folder") or str(review_batch.DEFAULT)
        if data.get("game_replays") is True:
            if not review_batch.GAME_REPLAYS.is_dir():
                raise ValueError("ビデオ内に Street Fighter 6 がありません。録画フォルダを選んでください。")
            folder = str(review_batch.GAME_REPLAYS)
        elif data.get("auto_replays") is True:
            if not review_batch.AUTO_REPLAYS.is_dir():
                raise ValueError("ビデオ内に Captures/SF6 がありません。録画フォルダを選んでください。")
            folder = str(review_batch.AUTO_REPLAYS)
        result = review_batch.prepare(
            reviews, folder, role=data.get("role"), player=data.get("player"),
            character=data.get("character"), sf6_only=data.get("sf6_only"),
            recorded_on=data.get("recorded_on"),
        )
        if result["batch"]:
            result["prompt"] = review_batch.request_text(review_batch.ROOT, result["batch"], move_logs)
        return result

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, data, content_type="application/json; charset=utf-8", status=200):
            if status >= 400:
                self.discard_small_body()
            body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8") if isinstance(data, dict) else data
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; media-src 'self' blob:; script-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def read_body(self, size):
            chunk = self.rfile.read(size)
            self.body_read = getattr(self, 'body_read', 0) + len(chunk)
            return chunk

        def read_payload(self, limit, message):
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get("Transfer-Encoding") or not 0 < size <= limit:
                raise ValueError(message)
            self.connection.settimeout(30)
            raw = self.read_body(size)
            if len(raw) != size:
                raise ValueError("JSONの読み込みが中断されました。")
            return raw

        def discard_small_body(self):
            # Closing with unread POST data can reset the TCP connection on Windows,
            # losing the error response. Never drain an unbounded upload or chunked body.
            if self.command != 'POST' or self.headers.get('Transfer-Encoding'):
                return
            try:
                remaining = int(self.headers.get('Content-Length', '0')) - getattr(self, 'body_read', 0)
            except ValueError:
                return
            if not 0 < remaining <= 65536:
                return
            timeout = self.connection.gettimeout()
            try:
                self.connection.settimeout(.25)
                self.read_body(remaining)
            except OSError:
                pass
            finally:
                self.connection.settimeout(timeout)

        def allowed(self, api=True):
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host or self.headers.get("Origin") not in (None, f"http://{host}"):
                self.send({"error": "接続元を確認できません。アプリの画面から操作してください。"}, status=403)
                return False
            supplied = self.headers.get("X-SF6-Token", "")
            if urlsplit(self.path).path == "/api/video":
                supplied = parse_qs(urlsplit(self.path).query).get("token", [supplied])[0]
            if api and (not supplied.isascii() or not secrets.compare_digest(supplied, token)):
                self.send({"error": "アプリを開き直してください。"}, status=403)
                return False
            return True

        def media(self, head=False):
            options = parse_qs(urlsplit(self.path).query)
            key = options.get("review", [""])[0]
            try:
                path = reviews.video(reviews.read(key)) if key else None
            except (OSError, ValueError):
                path = None
            if path is None:
                self.send({"error": "この解析の動画がありません。"}, status=404)
                return
            content_type = "video/webm" if path.suffix.lower() == ".webm" else "video/mp4"
            size = path.stat().st_size
            try:
                start, end = media_range(self.headers.get("Range"), size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206 if self.headers.get("Range") else 200)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            if self.headers.get("Range"):
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if not head:
                try:
                    with path.open("rb") as handle:
                        handle.seek(start)
                        remaining = end - start + 1
                        while remaining:
                            chunk = handle.read(min(256 * 1024, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass  # Seeking cancels a previous browser media request normally.

        def do_HEAD(self):
            if not self.allowed():
                return
            if urlsplit(self.path).path == "/api/video":
                self.media(head=True)
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        def do_GET(self):
            parsed = urlsplit(self.path)
            if not self.allowed(api=parsed.path != "/" and parsed.path not in ASSETS):
                return
            try:
                if parsed.path == "/":
                    self.send(page, "text/html; charset=utf-8")
                elif parsed.path in ASSETS:
                    mime = "text/css" if parsed.path.endswith(".css") else "text/javascript"
                    self.send(Path(__file__).with_name(parsed.path[1:]).read_bytes(), mime + "; charset=utf-8")
                elif parsed.path == "/api/reviews":
                    catalog = reviews.catalog()
                    for item in catalog["items"]:
                        if has_logs(move_logs, item["video_sha256"]):
                            item["has_moves"] = True
                    self.send(catalog)
                elif parsed.path == "/api/reviews/item":
                    doc = reviews.read(parse_qs(parsed.query).get("id", [""])[0])
                    summary = parse_qs(parsed.query).get("summary") == ["1"]
                    result = {"review": doc, "available": not summary and reviews.video(doc) is not None}
                    if not summary:
                        records = load_rounds(move_logs, doc)
                        if records["rounds"] or records["errors"]:
                            result["move_logs"] = records
                    self.send(result)
                elif parsed.path == "/api/video":
                    self.media()
                else:
                    self.send({"error": "Not found"}, status=404)
            except (ValueError, OSError, KeyError) as exc:
                self.send({"error": str(exc)}, status=400)

        def do_POST(self):
            self.body_read = 0
            self.close_connection = True
            if not self.allowed():
                return
            parsed = urlsplit(self.path)
            try:
                if parsed.path in ("/api/reviews/folder", "/api/reviews/prepare", "/api/reviews/series"):
                    data = json.loads(self.read_payload(8192, "フォルダ指定を確認してください。"))
                    if not isinstance(data, dict):
                        raise ValueError("フォルダ指定が正しくありません。")
                    if not folder_lock.acquire(blocking=False):
                        raise ValueError("別のフォルダを確認中です。完了後にお試しください。")
                    try:
                        result = batch_request(parsed.path, data)
                    finally:
                        folder_lock.release()
                    self.send(result)
                    return
                if parsed.path == "/api/reviews":
                    raw = self.read_payload(MAX_BYTES, "解析JSONは2MB以内です。")
                    self.send({"id": reviews.save(decode_review(raw))})
                    return
                if parsed.path == "/api/quit":
                    self.send({"message": "アプリを終了します。"})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
                self.send({"error": "Not found"}, status=404)
            except (ValueError, OSError, KeyError) as exc:
                self.send({"error": str(exc)}, status=400)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(root: Path, output: Path, port=0, open_browser=True, *, move_logs=None, open_moves=False):
    server = make_server(root, output, port, move_logs=move_logs)
    address = f"http://127.0.0.1:{server.server_port}/"
    if open_moves:
        address += "#view=moves"
    print(f"SF6解析アプリ: {address}\n終了するときは画面の「アプリを終了」を押してください。", flush=True)
    if open_browser:
        webbrowser.open(address)
    try:
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
