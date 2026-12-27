"""替身共用的行為檔與事件紀錄，以及三個引擎替身的 API Key 檢查與 OpenAI 相容回應。

回應照固定版本：`loading` 照 llama.cpp b12864 `tools/server/server-http.cpp`（載入中的 503 在檢查 Key 之前回應），
模型清單照 llama.cpp 與 vLLM 0.24.0（帶 `root`）。`models-status`、`props-status`、`props-text` 只換掉帶有效 Key 的回應。
回應用的行為檔每個請求讀一次，啟動用的只在啟動時讀。
"""

import ctypes
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = "/opt/risu-test/log"
BEHAVIOUR = "/opt/risu-test/behaviour"


def behaviour(name):
    """測試放的行為檔內容；沒有這個檔是 None。"""
    try:
        with open(f"{BEHAVIOUR}/{name}", newline="") as file:  # log-text 的 CRLF 照原樣
            return file.read().strip()
    except FileNotFoundError:
        return None


def record(engine, event, **details):
    """記下事件名稱、時間與 details（真假值、數目或 HTTP 方法），不記 Key 與 token。

    時間是容器的 monotonic clock，和 probes.clock() 同一個時鐘。
    """
    with open(f"{LOG}/{engine}.jsonl", "a") as log:
        log.write(json.dumps({"event": event, "time": time.monotonic(), **details}) + "\n")


def option(args, name):
    return args[args.index(name) + 1]


# 不理會 SIGTERM 的子程序；名稱和引擎不同。
_WORKER = """
import ctypes, signal
signal.signal(signal.SIGTERM, signal.SIG_IGN)
ctypes.CDLL(None).prctl(15, b"engine-worker")  # PR_SET_NAME
while True:
    signal.pause()
"""


def serve(engine, host, port, alias, keys, needs_key, pages, ensure_ascii=True, content="OK"):
    """needs_key(path) 決定哪些路徑要帶 Key；pages 是 GET 路徑對應的回應內容；content 是非串流回覆的回答文字。"""

    class Handler(BaseHTTPRequestHandler):
        def send(self, status, data, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def reply(self, status, body):
            self.send(status, json.dumps(body, ensure_ascii=ensure_ascii).encode())

        def authorized(self):
            given = self.headers.get("Authorization", "")
            return behaviour("accept-any-key") is not None or given in ["Bearer " + key for key in keys]

        def redirected(self, name):
            """有行為檔 name 而且請求帶著有效的 Key：回 302 到檔案內容加上原本的路徑。"""
            target = behaviour(name)
            if target is None or not self.authorized():
                return False
            self.send_response(302)
            self.send_header("Location", target + self.path)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True

        def loading(self):
            """載入模型中，不看 Key：`503` 是每個路徑都回 503，`silent` 是接受連線但不回應。"""
            while behaviour("loading") == "silent":
                time.sleep(0.1)
            if behaviour("loading") != "503":
                return False
            self.reply(503, {})
            return True

        def do_GET(self):
            if self.path == "/health":  # 載入中的健康檢查也要記
                record(engine, "health", authorization="Authorization" in self.headers)
            if self.loading():
                return
            if self.path == "/v1/models" and self.redirected("models-redirect"):
                return
            if self.path == "/v1/models" and self.authorized():
                if behaviour("models-delay") is not None:
                    record(engine, "models")
                while behaviour("models-delay") == "held":
                    time.sleep(0.1)
                time.sleep(float(behaviour("models-delay") or 0))
                if status := behaviour("models-status"):
                    return self.reply(int(status), {})
            if self.path == "/props" and self.authorized():
                while behaviour("props-delay") == "held":
                    time.sleep(0.1)
                time.sleep(float(behaviour("props-delay") or 0))
                if status := behaviour("props-status"):
                    return self.reply(int(status), {})
                if (text := behaviour("props-text")) is not None:
                    return self.send(200, text.encode())
            if needs_key(self.path) and not self.authorized():
                self.reply(401, {"error": "unauthorized"})
            elif self.path in pages:
                self.reply(200, pages[self.path])
            else:
                self.reply(404, {})

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.loading():
                return
            if needs_key(self.path) and not self.authorized():
                return self.reply(401, {"error": "unauthorized"})
            if self.path != "/v1/chat/completions":
                return self.reply(404, {})
            asked = json.loads(body)
            stream, reasoning_field = bool(asked.get("stream")), asked.get("reasoning_effort")
            record(engine, "chat", stream=stream, max_tokens=asked.get("max_tokens"), reasoning_field=reasoning_field)
            if self.redirected("stream-redirect" if stream else "chat-redirect"):
                return
            # vLLM 0.24.0 對有些模型以 400 拒絕 reasoning_effort 的值（serve/render/serving.py）。
            if self.authorized() and reasoning_field and behaviour("refuse-reasoning-field") is not None:
                return self.reply(400, {})
            if self.authorized() and (status := behaviour("reply-status")):
                return self.reply(int(status), {})
            delay = behaviour("reply-delay") or (stream and behaviour("stream-delay"))
            if delay == "held":
                # 測試移除行為檔之後才回覆。
                while behaviour("reply-delay") is not None:
                    time.sleep(0.1)
            elif delay:
                time.sleep(float(delay))
            text = behaviour("reply-text")
            if text is not None:
                return self.send(200, text.encode(), "text/plain; charset=utf-8")
            if stream:
                chunk = {"model": alias, "choices": [{"delta": {"content": "OK"}}]}
                events = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
                return self.send(200, events.encode(), "text/event-stream")
            message = {"role": "assistant", "content": content}
            self.reply(200, {"model": alias, "choices": [{"message": message}]})

        def log_message(self, *args):
            pass

    if behaviour("worker") is not None:
        subprocess.Popen(["/usr/bin/python3", "-c", _WORKER], env={})
    # 寫到自己的輸出之後過一下子才以 1 結束：啟動它的一方先看到它在執行。
    if (text := behaviour("log-text")) is not None:
        print(text, file=sys.stderr, flush=True)
        time.sleep(1)
        sys.exit(1)
    # 永遠不開始監聽；SIGTERM 仍照預設結束程序。
    while behaviour("never-listen") is not None:
        signal.pause()
    # 測試移除行為檔之後才開始監聽。
    while behaviour("hold-listen") is not None:
        time.sleep(0.2)
    server = ThreadingHTTPServer((host, port), Handler)
    record(engine, "listening")
    linger = behaviour("linger")
    if linger is None:
        server.serve_forever()
    else:
        _serve_and_linger(engine, server, float(linger))


def _serve_and_linger(engine, server, seconds):
    """收到 SIGTERM 時主執行緒先結束，另一個執行緒繼續監聽 seconds 秒，程序才結束。"""
    threading.Thread(target=server.serve_forever).start()

    def end_main_thread(signum, frame):
        record(engine, "ending")
        threading.Timer(seconds, os._exit, args=(0,)).start()
        # x86_64 的 syscall 60（exit）只結束呼叫它的執行緒，不是整個程序。
        ctypes.CDLL(None).syscall(60, 0)

    signal.signal(signal.SIGTERM, end_main_thread)
    while True:
        signal.pause()
