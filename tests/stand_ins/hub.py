"""模型下載站替身：只在容器的 loopback 上，提供 huggingface_hub 下載時用到的路由。

內容放在 ROOT/repos/<owner>/<name>/<commit>/；main 指向哪一個 commit 每次請求都從 ROOT/main 讀。
查詢、列檔與取檔的請求各記一個事件：look-up、list 或 file。模型檔的 GET 和真的下載站一樣，轉到第二個 port
送內容（事件 content）；兩邊都接受 Range: bytes=N-。
行為檔控制私人倉庫、回應裡帶出的 token、延遲、拒絕、宣稱的大小、commit 與多出的檔名，以及停住或被重設的傳輸
（見 tests/README.md）。
"""

import hashlib
import json
import os
import re
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.path.insert(0, "/opt/risu-test/lib")
from standin import BEHAVIOUR, behaviour, record  # noqa: E402

ROOT = Path("/opt/risu-test/hub")
# 這些是模型檔：查詢時有 lfs，GET 轉到 CONTENT_PORT。
MODEL_FILES = (".gguf", ".basalt", ".safetensors", ".bin")
CONTENT_PORT = 8098


def commit_of(revision):
    return (ROOT / "main").read_text().strip() if revision == "main" else revision


def files_of(repo, commit):
    folder = ROOT / "repos" / repo / commit
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def sibling(name, data, metadata):
    """查詢結果裡的一個檔案；metadata 是查詢帶了 blobs。"""
    entry = {"rfilename": name}
    model = name.endswith(MODEL_FILES)
    # 宣稱的大小：stated-size-<檔名> 只管那個檔，stated-size 管每個模型檔；none 是大小與 lfs 都不給。
    stated = behaviour(f"stated-size-{name}") or (behaviour("stated-size") if model else None)
    if metadata and stated != "none":
        entry["size"] = len(data) if stated is None else int(stated)
        if model:
            entry["lfs"] = {"sha256": hashlib.sha256(data).hexdigest(), "size": entry["size"], "pointerSize": 134}
    return entry


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send(self, status, body, headers=()):
        self.send_response(status)
        for name, value in (*headers, *self.warning):
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.write(body)

    def write(self, body):
        self.wfile.write(body)

    def start(self):
        """Range 標頭要的起點；沒有帶是 None。"""
        asked = re.fullmatch(r"bytes=(\d+)-", self.headers.get("Range", ""))
        return int(asked[1]) if asked else None

    def send_file(self, data, headers):
        start = self.start()
        if start is None:
            return self.send(200, data, headers)
        if start >= len(data):
            return self.send(416, b"", [("Content-Range", f"bytes */{len(data)}")])
        content_range = ("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        self.send(206, data[start:], [*headers, content_range])

    def parts(self):
        return unquote(urlsplit(self.path).path).strip("/").split("/")

    def send_json(self, body):
        self.send(200, json.dumps(body).encode(), [("Content-Type", "application/json")])

    def admitted(self, event, **details):
        """記下這個請求；private 行為檔開著而 token 不相符時回 401 並回傳 False。"""
        wanted = behaviour("private")
        given = self.headers.get("Authorization", "").removeprefix("Bearer ")
        record("hub", event, method=self.command, **details)
        if wanted is None or hashlib.sha256(given.encode()).hexdigest() == wanted:
            if given and behaviour("repeat-token") is not None:
                self.warning = [("X-HF-Warning", f"token; Received token: {given}")]
            return True
        message = "Repository is private."
        if behaviour("repeat-token") is not None:
            message += f" Received token: {given}"
        body = json.dumps({"error": message}).encode()
        self.send(401, body, [("Content-Type", "application/json"), ("X-Error-Message", message)])
        return False

    def do_GET(self):
        # 這個請求的回應另外要帶的警告標頭。
        self.warning = []
        parts = self.parts()
        if ".." in parts or "" in parts:
            return self.send(404, b"{}")
        if parts[:2] == ["api", "models"] and len(parts) >= 4:
            repo, rest = "/".join(parts[2:4]), parts[4:]
            if not self.admitted("list" if rest[:1] == ["tree"] else "look-up"):
                return
            if status := behaviour("refuse-look-up"):
                return self.send(int(status), b"{}")
            commit = commit_of(rest[1] if len(rest) > 1 else "main")
            files = files_of(repo, commit)
            if not files:
                return self.send(404, b"{}")
            if rest[:1] == ["tree"]:
                return self.send_json([
                    {"type": "file", "path": name, "size": len(data), "oid": hashlib.sha1(data).hexdigest()}
                    for name, data in files.items()
                ])
            siblings = [sibling(name, data, "blobs" in urlsplit(self.path).query) for name, data in files.items()]
            if extra := behaviour("extra-file"):
                siblings.append({"rfilename": extra})
            return self.send_json({
                "id": repo, "sha": behaviour("stated-commit") or commit,
                "siblings": siblings,
                "private": False, "tags": [], "downloads": 0, "likes": 0,
            })
        if parts[2:3] == ["resolve"] and len(parts) >= 5:
            name = "/".join(parts[4:])
            if not self.admitted("file", file=name, start=self.start()):
                return
            delay = behaviour("download-delay")
            if delay and self.command == "GET":
                time.sleep(float(delay))
            commit = commit_of(parts[3])
            data = files_of("/".join(parts[:2]), commit).get(name)
            if data is not None:
                model = name.endswith(MODEL_FILES)
                etag = f'"{(hashlib.sha256 if model else hashlib.sha1)(data).hexdigest()}"'
                headers = [("X-Repo-Commit", commit), ("ETag", etag)]
                if model and self.command == "GET":
                    # 簽章網址和真的下載站一樣在 query；RISU 的訊息不可帶出它。
                    query = "?X-Amz-Signature=madeup-signature"
                    target = f"http://127.0.0.1:{CONTENT_PORT}{urlsplit(self.path).path}{query}"
                    return self.send(302, b"", [("Location", target), *headers])
                return self.send_file(data, headers)
        self.send(404, b"{}")

    do_HEAD = do_GET

    def log_message(self, *args):
        pass


class Content(Handler):
    """第二個 port：只送轉址過來的模型檔，不看 token。"""

    def do_GET(self):
        self.warning = []
        owner, repo, _, commit, *rest = self.parts()
        name = "/".join(rest)
        record("hub", "content", file=name, start=self.start(), authorization="Authorization" in self.headers)
        if status := behaviour("refuse-files"):
            return self.send(int(status), b"{}")
        self.send_file(files_of(f"{owner}/{repo}", commit_of(commit))[name], [])

    def write(self, body):
        reset = behaviour("reset-transfer")
        if reset is not None:
            os.remove(f"{BEHAVIOUR}/reset-transfer")  # 只重設這一次
            self.wfile.write(body[: int(reset)])
            time.sleep(0.5)  # 讓對方先讀走；RST 會丟掉還沒讀的資料
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            os.close(self.connection.detach())  # 不經 shutdown()：那會先送出正常結束的 FIN
            self.close_connection = True
            return
        held = behaviour("hold-transfer")
        if held is not None and len(body) > int(held):
            self.wfile.write(body[: int(held)])
            record("hub", "held")
            while behaviour("hold-transfer") is not None:
                time.sleep(0.1)
            body = body[int(held):]
        self.wfile.write(body)


content = ThreadingHTTPServer(("127.0.0.1", CONTENT_PORT), Content)
threading.Thread(target=content.serve_forever, daemon=True).start()
ThreadingHTTPServer(("127.0.0.1", 8099), Handler).serve_forever()
