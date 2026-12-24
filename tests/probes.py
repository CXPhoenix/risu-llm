"""在部署用容器裡查看實際狀態：port、Gateway 的回應與引擎載入的模型。"""

import json
import re
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from risu_cli import risu

ENGINE_PORT, GATEWAY_PORT = 18080, 18081
_TIME = r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"


def in_host(container: str, *command: str, input: bytes | None = None) -> bytes:
    options = [] if input is None else ["-i"]
    return subprocess.run(
        ["docker", "exec", *options, container, *command],
        input=input, capture_output=True, check=True, timeout=60,
    ).stdout


def file_hashes(container: str, *left_out: str) -> str:
    """/workspace 底下每個檔案的雜湊；logs 資料夾裡的與 left_out 不算。"""
    find = "find /workspace -name logs -prune -o -type f -exec sha256sum {} + | sort -k 2"
    lines = in_host(container, "sh", "-c", find).decode().splitlines()
    return "\n".join(line for line in lines if line.split(maxsplit=1)[1] not in left_out)


# RISU 自己的資料夾與兩個鎖檔：被拒絕的指令也可以建立它們。
_RISU_OWN = ("/workspace/risu", "/workspace/risu/operation.lock", "/workspace/risu/stop.lock")


def workspace_state(container: str, *left_out: str) -> str:
    """「沒有變更」比對的內容：file_hashes()，加上每個檔案與資料夾的權限。logs 與 RISU 自己的資料夾、鎖檔不算。"""
    find = "find /workspace -name logs -prune -o -exec stat -c '%a %n' {} + | sort -k 2"
    modes = in_host(container, "sh", "-c", find).decode().splitlines()
    skipped = (*_RISU_OWN, *left_out)
    kept = [line for line in modes if line.split(maxsplit=1)[1] not in skipped]
    return "\n".join([file_hashes(container, *skipped), *kept])


def install(container: str, path: str, script: str) -> None:
    """在容器裡放一支 shell 腳本指令。"""
    write = 'cat > "$1" && chmod 755 "$1"'
    in_host(container, "sh", "-c", write, "sh", path, input=f"#!/bin/sh\n{script}\n".encode())


_FOREIGN = Path(__file__).parent / "stand_ins" / "foreign_server.py"


def start_foreign(
    container: str, port: int, *wrapper: str, user: str = "root", status: int = 200, body: str = "{}"
) -> int:
    """啟動不是 RISU 啟動的 HTTP server（stand_ins/foreign_server.py）占住 port，回傳它在容器裡的 PID。

    wrapper 是放在 python3 之前的指令；每個請求都回 status 與 body。以 docker exec 直接啟動，不在任何 SSH session 或服務之下。
    """
    script, ready = "/tmp/foreign_server.py", f"/tmp/foreign-{port}.pid"
    write = 'cat > "$1" && rm -f "$2" "$3"'
    old = [ready, f"/tmp/foreign-{port}.jsonl"]
    in_host(container, "sh", "-c", write, "sh", script, *old, input=_FOREIGN.read_bytes())
    command = [*wrapper, "python3", script, str(port), str(status), body]
    subprocess.run(["docker", "exec", "-d", "-u", user, container, *command], check=True, timeout=60)
    wait = 'until [ -s "$1" ]; do sleep 0.1; done; cat "$1"'
    return int(in_host(container, "sh", "-c", wait, "sh", ready))


def foreign_received(container: str, port: int) -> list[dict]:
    """占住 port 的外來程序收到的請求與訊號。"""
    log = in_host(container, "sh", "-c", 'cat "$1" 2>/dev/null || true', "sh", f"/tmp/foreign-{port}.jsonl")
    return [json.loads(line) for line in log.decode().splitlines()]


def end_foreign(container: str, pid: int) -> None:
    send_signal(container, pid, "KILL")
    wait_until_gone(container, pid)


def replace_gateway(container: str, caddyfile: str, family: str = "classic") -> int:
    """結束這個家族的 Gateway，以同一支 Caddy、這個 Caddyfile 與家族的標記啟動一個，等它監聽後回傳它的 PID。

    Caddyfile 可能含 Key：由 stdin 傳入，檔案權限 600。
    """
    find = (
        'for p in /proc/[0-9]*; do case $(cat $p/comm 2>/dev/null) in caddy*) '
        'grep -qz "^RISU_SERVICE=$1\\$" $p/environ && echo ${p#/proc/} $(readlink $p/exe);; esac; done; true'
    )
    ((pid, program),) = (
        line.split() for line in in_host(container, "sh", "-c", find, "sh", family).decode().splitlines()
    )
    send_signal(container, int(pid), "TERM")
    wait_until_gone(container, int(pid))
    start = (
        "umask 077; cat > /root/replaced.Caddyfile || exit 1; "
        'RISU_SERVICE=$1 XDG_DATA_HOME=/tmp/replaced XDG_CONFIG_HOME=/tmp/replaced setsid "$2" run '
        "--config /root/replaced.Caddyfile --adapter caddyfile >/tmp/replaced.log 2>&1 </dev/null & pid=$!; "
        f"until curl -q -s -o /dev/null http://127.0.0.1:{GATEWAY_PORT}/; do sleep 0.1; done; echo $pid"
    )
    command = ("timeout", "30", "sh", "-c", start, "sh", family, program)
    return int(in_host(container, *command, input=caddyfile.encode()))


def date(container: str) -> int:
    return int(in_host(container, "date", "+%s"))


def assert_line_with_start_time(container: str, output: str, before: str, earliest: int, after: str = "") -> str:
    """output 有一行是 before、開始時間、after；時間以這台電腦的時區表示，落在容器的兩次 date 之間（容許 1 秒的捨去）。

    回傳那個開始時間的文字。
    """
    lines = "\n".join(output.splitlines())
    named = re.search(rf"^{re.escape(before)}{_TIME}{re.escape(after)}$", lines, re.MULTILINE)
    assert named, (before, output)
    started = datetime.strptime(named[1], "%Y-%m-%d %H:%M:%S").timestamp()
    assert earliest - 1 <= started <= date(container) + 1, (named[1], earliest)
    return named[1]


def refused(container: str, host: list[str], running: str, earliest: int, command: str, *options: str) -> None:
    """command 因為另一個指令正在執行而被拒絕；running 是訊息裡開始時間之前、說明誰在做什麼的部分。"""
    code, out, err = risu(command, *host, *options)

    assert (code, out) == (1, ""), (command, out, err)
    assert_line_with_start_time(container, err, f"{running}，開始時間 ", earliest, "。")
    assert f"這次的 {command} 沒有執行，主機上沒有任何變更。" in err.splitlines(), (command, err)
    # 被拒絕的指令沒有開始做事，不另外說它沒有完成。
    assert "沒有完成" not in err, (command, err)


def service_pids(container: str) -> list[list[int]]:
    """三種推論引擎與 Gateway 的 PID。"""
    return [pids_named(container, program) for program in ("llama-server", "vllm", "basalt", "caddy*")]


def refused_unchanged(
    container: str, host: list[str], command: str, *options: str, left_out: tuple[str, ...] = ()
) -> list[str]:
    """command 被拒絕，主機上的檔案、資料夾、權限與服務沒有改變；回傳說明原因的那幾行。left_out 的檔案不比。"""
    before = workspace_state(container, *left_out), service_pids(container)
    code, out, err = risu(command, *host, *options)
    assert (code, out) == (1, ""), (command, out, err)
    assert (workspace_state(container, *left_out), service_pids(container)) == before, command
    lines = err.splitlines()
    if command != "status":
        assert lines.pop() == f"這次的 {command} 沒有執行，主機上沒有任何變更。", err
    return lines


def hold_lock(container: str, path: str) -> None:
    """在容器裡持有 path 的鎖 300 秒；回來時鎖已經被持有。"""
    subprocess.run(["docker", "exec", "-d", container, "flock", path, "sleep", "300"], check=True, timeout=60)
    deadline = time.monotonic() + 30
    while not in_host(container, "sh", "-c", 'flock -n "$1" true || echo held', "sh", path):
        assert time.monotonic() < deadline
        time.sleep(0.2)


def _curl(container: str, key: str | None, *arguments: str) -> bytes:
    """容器裡的 curl，不讀 ~/.curlrc。Key 由 stdin 傳入（-H @-），不出現在任何程序的參數裡。"""
    if key is None:
        return in_host(container, "curl", "-q", *arguments)
    header = f"Authorization: Bearer {key}\n".encode()
    return in_host(container, "curl", "-q", "-H", "@-", *arguments, input=header)


def _status(container: str, port: int, path: str, key: str | None) -> str:
    url = f"http://127.0.0.1:{port}{path}"
    return _curl(
        container, key, "-s", "--max-time", "20", "-o", "/dev/null", "-w", "%{http_code}", url
    ).decode()


def gateway_status(container: str, path: str, key: str | None = None) -> str:
    """經 Gateway 送一個 GET，回傳 HTTP status。"""
    return _status(container, GATEWAY_PORT, path, key)


def engine_status(container: str, path: str, key: str | None = None) -> str:
    """直接向引擎的 port 送一個 GET，回傳 HTTP status。"""
    return _status(container, ENGINE_PORT, path, key)


def get_json(container: str, port: int, path: str, key: str) -> dict:
    url = f"http://127.0.0.1:{port}{path}"
    return json.loads(_curl(container, key, "-sS", "--max-time", "20", url))


def loaded_model(container: str, engine: str, key: str) -> tuple[str, str]:
    """引擎回報的 API 模型名稱與載入路徑。"""
    if engine == "vllm":
        # vLLM 自己的 port 要內部金鑰；Gateway 的模型清單原樣帶出 root。
        (model,) = get_json(container, GATEWAY_PORT, "/v1/models", key)["data"]
        return model["id"], model["root"]
    props = get_json(container, ENGINE_PORT, "/props", key)
    return props["model_alias"], props["model_path"]


def listening_ports(container: str) -> set[int]:
    table = in_host(container, "cat", "/proc/net/tcp", "/proc/net/tcp6").decode()
    rows = (line.split() for line in table.splitlines())
    return {int(row[1].rsplit(":", 1)[1], 16) for row in rows if row[3] == "0A"}


def files_holding(container: str, secrets: list[str]) -> dict[str, tuple[str, str]]:
    """容器裡內容含任一秘密的檔案：路徑對應 (權限, uid)。略過 /proc 與 /sys；秘密由 stdin 傳入。"""
    assert all(secrets), "要找的秘密不可以是空的"
    find = "grep -rlF -f - --exclude-dir=proc --exclude-dir=sys / | xargs -rd '\\n' stat -c '%a %u %n'"
    output = in_host(container, "sh", "-c", find, input="\n".join(secrets).encode()).decode()
    return {path: (mode, uid) for mode, uid, path in (line.split(" ", 2) for line in output.splitlines())}


_BEHAVIOUR = "/opt/risu-test/behaviour"


def set_behaviour(container: str, name: str, value: str = "") -> None:
    """設定引擎替身或下載站替身的行為檔；可用的名稱見 tests/README.md。值由 stdin 傳入，可以含 Key。"""
    in_host(container, "sh", "-c", 'cat > "$1"', "sh", f"{_BEHAVIOUR}/{name}", input=value.encode())


def clear_behaviour(container: str, name: str) -> None:
    in_host(container, "rm", "-f", f"{_BEHAVIOUR}/{name}")


def events(container: str, stand_in: str) -> list[dict]:
    """替身的事件紀錄；stand_in 是 llama-server、vllm、basalt 或 hub。"""
    log = in_host(container, "cat", f"/opt/risu-test/log/{stand_in}.jsonl").decode()
    return [json.loads(line) for line in log.splitlines()]


def wait_for_download(container: str, since: float, command) -> None:
    """等到下載站收到取檔案內容的請求。"""
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        asked = [
            e for e in events(container, "hub")
            if e["event"] == "file" and e["method"] == "GET" and e["time"] > since
        ]
        if asked:
            return
        assert command.process.poll() is None, command.output()
        time.sleep(0.2)
    raise AssertionError("下載的請求沒有到達下載站")


def clock(container: str) -> float:
    """容器裡現在的 monotonic clock 秒數，和事件紀錄用同一個時鐘。"""
    return float(in_host(container, "python3", "-c", "import time; print(time.monotonic())"))


def point_main(container: str, commit: str) -> None:
    """讓模型下載站替身的 main 指向指定的 commit。"""
    in_host(container, "sh", "-c", 'echo "$1" > /opt/risu-test/hub/main', "sh", commit)


def pids_named(container: str, name: str) -> list[int]:
    """程序名稱（comm）符合 name（可用 shell 萬用字元）的 PID。"""
    script = 'for p in /proc/[0-9]*; do case $(cat $p/comm 2>/dev/null) in $1) echo ${p#/proc/};; esac; done'
    return [int(pid) for pid in in_host(container, "sh", "-c", script, "sh", name).split()]


def ended_children(container: str, *names: str) -> list[str]:
    """名稱符合任一個 names（可用 shell 萬用字元）、已經結束而沒有被回收的程序（狀態 Z），每個是「PID 名稱」。"""
    script = (
        'for p in /proc/[0-9]*; do grep -qs "^State:.Z" $p/status && read -r name 2>/dev/null < $p/comm || continue; '
        'for want; do case $name in $want) echo "${p#/proc/} $name"; break;; esac; done; done'
    )
    return in_host(container, "sh", "-c", script, "sh", *names).decode().splitlines()


def send_signal(container: str, pid: int, name: str) -> None:
    """送訊號；程序已經不在也算成功。"""
    in_host(container, "sh", "-c", 'kill -"$1" "$2" 2>/dev/null || true', "sh", name, str(pid))


# 等到程序結束，或（term）SIGTERM 在它身上等待處理；印出當時的 monotonic clock。
_WAIT_PROCESS = """
import sys, time
pid, event = sys.argv[1:]
if event == "term":
    # 之後才可以送訊號：這裡開始已經在看。
    print("ready", flush=True)
while True:
    try:
        with open(f"/proc/{pid}/status") as file:
            status = dict(line.split(":", 1) for line in file)
    except (FileNotFoundError, ProcessLookupError):
        break
    # Z 只表示主執行緒結束；只剩一條執行緒才是整個程序結束。
    if status["State"].strip().startswith("Z") and int(status["Threads"]) == 1:
        break
    if event == "term" and any(int(status[key], 16) >> 14 & 1 for key in ("SigPnd", "ShdPnd")):
        break
    time.sleep(0.05)
print(time.monotonic())
"""


@contextmanager
def watching_sigterm(container: str, pid: int):
    """看著暫停中的程序收到 SIGTERM。進入時觀察者已經就緒，之後才執行會送訊號的指令。

    給出的函式回傳看到 SIGTERM（或程序已經結束）時的時間。
    """
    # 容器裡的 timeout 讓觀察者一定會結束，讀它的輸出也就不會一直等。
    command = ["docker", "exec", container, "timeout", "90", "python3", "-c", _WAIT_PROCESS, str(pid), "term"]
    watcher = subprocess.Popen(command, stdout=subprocess.PIPE)
    try:
        assert watcher.stdout.readline() == b"ready\n", "觀察者沒有就緒"
        yield lambda: float(watcher.communicate(timeout=100)[0])
    finally:
        watcher.kill()
        watcher.wait(10)
        watcher.stdout.close()


def wait_until_gone(container: str, pid: int) -> float:
    """程序結束時的時間：/proc 裡沒有它，或狀態是 Z 且只剩一條執行緒（未回收的紀錄）。"""
    return float(in_host(container, "python3", "-c", _WAIT_PROCESS, str(pid), "gone"))


def shows_no_key(output: str, *keys: str) -> bool:
    """output 裡沒有任何一把 Key 的連續 12 個字元（開頭的 sk-risu- 或 sk- 不算）；較短的 Key 看整把。"""
    for key in keys:
        body = key.removeprefix("sk-risu-") if key.startswith("sk-risu-") else key.removeprefix("sk-")
        runs = (body[start : start + 12] for start in range(max(1, len(body) - 11)))
        if any(run in output for run in runs):
            return False
    return True
