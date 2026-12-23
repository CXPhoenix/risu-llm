"""不是 RISU 啟動的程序：監聽一個 port。用法：foreign_server.py <port> <回應的 status> <回應的內容>

收到的請求與 SIGTERM 逐行記在 /tmp/foreign-<port>.jsonl（不記 Key 的內容），不因 SIGTERM 結束。
開始監聽後把自己的 PID 寫進 /tmp/foreign-<port>.pid。
環境變數 SOCKET_OWNER 是使用者名稱時，監聽的 socket 以那個使用者的身分開啟，程序仍以 root 執行。
"""

import ctypes
import json
import os
import pwd
import signal
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

port, status, body = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3].encode()


def record(**entry):
    with open(f"/tmp/foreign-{port}.jsonl", "a") as log:
        log.write(json.dumps(entry) + "\n")


class Handler(BaseHTTPRequestHandler):
    def reply(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        record(method=self.command, path=self.path, authorization="Authorization" in self.headers)
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = reply

    def log_message(self, *args):
        pass


signal.signal(signal.SIGTERM, lambda *_: record(signal="TERM"))
owner = os.environ.get("SOCKET_OWNER")
if owner:
    os.seteuid(pwd.getpwnam(owner).pw_uid)
# HTTPServer 已開啟 allow_reuse_address。
server = HTTPServer(("0.0.0.0", port), Handler)
if owner:
    os.seteuid(0)
    # 換過身分後要設回 PR_SET_DUMPABLE，容器的 root 才讀得到它的環境與開著的檔案。
    ctypes.CDLL(None).prctl(4, 1, 0, 0, 0)
with open(f"/tmp/foreign-{port}.pid", "w") as file:
    # /proc/self 是容器裡看到的 PID，本程序在另一個 PID namespace 時也一樣。
    file.write(os.readlink("/proc/self") + "\n")
server.serve_forever()
