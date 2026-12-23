"""Basalt 的部署路徑：真的 sshd、真的 Caddy 與 uv，Basalt 本體是替身。

這裡驗證的是 RISU 自己的部署腳本與 Gateway 設定；真正的 Basalt 需要 Blackwell GPU，
只能在實機上驗證。
"""

import re
import socket
import time
import urllib.error
import urllib.request

from probes import (
    ENGINE_PORT, clear_behaviour, clock, end_foreign, events, foreign_received, in_host, listening_ports, loaded_model,
    pids_named, send_signal, set_behaviour, shows_no_key, start_foreign,
)
from risu_cli import risu, start_risu, ssh_options


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def listening(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def models_status(port: int, key: str) -> int | None:
    """從這台電腦呼叫 /v1/models；tunnel 還沒開好時重試。"""
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/models", headers={"Authorization": f"Bearer {key}"}
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            time.sleep(0.5)
    return None


def test_a_local_model_is_verified_and_reached_through_a_tunnel_until_ctrl_c(new_host, client_key):
    machine = new_host()
    host = ssh_options(machine, client_key)

    code, out, err = risu(
        "deploy", *host, "--engine", "basalt", "--model-path", "/models/local.basalt", "--name", "demo"
    )
    assert code == 0, out + err
    # /health 是公開路由，部署時查它不帶 Key。
    health = [e["authorization"] for e in events(machine.container, "basalt") if e["event"] == "health"]
    assert health and not any(health), health

    code, out, err = risu("key", *host)
    assert code == 0, err
    key = out.strip()
    assert key.startswith("sk-risu-") and len(key) == len("sk-risu-") + 64

    assert loaded_model(machine.container, "basalt", key) == ("demo", "/models/local.basalt")

    code, out, err = risu("verify", *host)
    assert code == 0, out + err

    # 對話請求被轉到別的網址：不跟隨，目的地收不到任何請求。
    foreign = start_foreign(machine.container, 18099)
    set_behaviour(machine.container, "chat-redirect", "http://127.0.0.1:18099")
    code, out, err = risu("verify", *host)
    assert foreign_received(machine.container, 18099) == [], out + err
    assert code == 1, out + err
    # 收到的是沒有內容的轉址回應。
    assert "[ERROR] 驗證失敗：回應不含 choices：" in err.splitlines(), out + err
    clear_behaviour(machine.container, "chat-redirect")
    end_foreign(machine.container, foreign)

    # 經 SSH tunnel 從 Operator 的電腦呼叫 API，再以 Ctrl+C 結束。
    local = free_port()
    tunnel = start_risu("tunnel", *host, "--local-port", str(local))
    try:
        assert models_status(local, key) == 200, tunnel.output()
        tunnel.interrupt()
        code, out, err = tunnel.wait(30)
    finally:
        tunnel.kill()
    assert code == 0, out + err
    assert shows_no_key(out + err, key), out + err
    assert not listening(local)


_CADDY_ARCHIVE = "/workspace/basalt-llm/cache/caddy_2.11.9_linux_amd64.tar.gz"


def test_a_damaged_caddy_archive_is_not_installed(new_host, client_key):
    machine = new_host()
    name = machine.container

    def size_and_hash() -> tuple[bytes, bytes]:
        return in_host(name, "stat", "-c", "%s", _CADDY_ARCHIVE), in_host(name, "sha256sum", _CADDY_ARCHIVE)

    size, digest = size_and_hash()
    # 改寫 gzip 標頭的時間欄位（第 5 到第 8 byte）：壓縮檔仍解得開，只有雜湊對不上。
    damage = f"printf '\\336\\255\\276\\357' | dd of={_CADDY_ARCHIVE} bs=1 seek=4 conv=notrunc status=none"
    in_host(name, "sh", "-c", damage)
    damaged_size, damaged_digest = size_and_hash()
    assert damaged_size == size and damaged_digest != digest

    code, out, err = risu(
        "deploy", *ssh_options(machine, client_key), "--engine", "basalt", "--model-path", "/models/local.basalt"
    )

    # 容器解析不到公開的網域名稱，所以沒有新的下載能取代這個壓縮檔。
    assert code == 1, out + err
    # 確實走到安裝 Caddy 的步驟才失敗，壓縮檔仍是被改過的那一份。
    assert "準備 Caddy" in out + err, out + err
    assert "快取檔的 SHA-256 不符" in out + err, out + err
    assert size_and_hash() == (damaged_size, damaged_digest)
    assert in_host(name, "ls", "-A", "/workspace/basalt-llm/bin") == b""


def test_stop_does_not_wait_for_ended_processes_that_nobody_collects(new_host, client_key):
    # PID 1 是 sleep，不回收子程序：結束的服務程序會一直留在 /proc。
    machine = new_host(command=("sh", "-c", "/usr/sbin/sshd -D -e & exec sleep infinity"))
    host = ssh_options(machine, client_key)
    code, out, err = risu("deploy", *host, "--engine", "basalt", "--model-path", "/models/local.basalt")
    assert code == 0, out + err
    (engine,) = pids_named(machine.container, "basalt")
    (gateway,) = pids_named(machine.container, "caddy*")

    code, out, err = start_risu("stop", *host).wait(20)

    assert code == 0, out + err
    for pid in (engine, gateway):
        assert b"Z (zombie)" in in_host(machine.container, "grep", "^State", f"/proc/{pid}/status")


def test_stop_waits_until_an_engine_that_is_still_ending_has_ended(new_host, client_key):
    machine = new_host()
    # 收到 SIGTERM 後主執行緒先結束，其他執行緒繼續監聽 4 秒。
    set_behaviour(machine.container, "linger", "4")
    host = ssh_options(machine, client_key)
    code, out, err = risu("deploy", *host, "--engine", "basalt", "--model-path", "/models/local.basalt")
    assert code == 0, out + err

    code, out, err = risu("stop", *host)
    # 緊接著 stop 取時間，中間不做別的事。
    ended = clock(machine.container)

    assert code == 0, out + err
    (ending,) = [e["time"] for e in events(machine.container, "basalt") if e["event"] == "ending"]
    assert 4 <= ended - ending < 30, ended - ending
    assert ENGINE_PORT not in listening_ports(machine.container)

    # 指令開始前就在結束的引擎：主執行緒已經結束，其他執行緒繼續監聽 12 秒。
    set_behaviour(machine.container, "linger", "12")
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    (engine,) = pids_named(machine.container, "basalt")
    since = clock(machine.container)
    send_signal(machine.container, engine, "TERM")

    def ending_since() -> list[float]:
        found = events(machine.container, "basalt")
        return [e["time"] for e in found if e["event"] == "ending" and e["time"] > since]

    deadline = time.monotonic() + 30
    while not ending_since():
        assert time.monotonic() < deadline
        time.sleep(0.1)

    code, out, err = risu("status", *host)
    assert code == 0, out + err
    assert f"basalt: running PID {engine}" in out.splitlines(), out + err

    code, out, err = risu("stop", *host)
    ended = clock(machine.container)

    assert code == 0, out + err
    (ending,) = ending_since()
    assert 12 <= ended - ending < 40, ended - ending
    assert ENGINE_PORT not in listening_ports(machine.container)


_ENGINE_PIDFILE = "/workspace/basalt-llm/run/basalt.pid"


def test_an_unusable_process_record_never_reaches_another_process(new_host, client_key):
    machine = new_host(environment={"RISU_ENGINE_GRACE_SECONDS": "3"})
    name, host = machine.container, ssh_options(machine, client_key)
    code, out, err = risu("deploy", *host, "--engine", "basalt", "--model-path", "/models/local.basalt")
    assert code == 0, out + err
    code, out, err = risu("stop", *host)
    assert code == 0, out + err

    # 不是 RISU 啟動的程序，參數和 RISU 的 Basalt 一樣有 basalt 與設定檔；收到 SIGTERM 會記下來，不結束。
    other = int(in_host(name, "sh", "-c", """
        bash -c 'trap "echo TERM >> /tmp/other.log" TERM; while :; do sleep 0.2; done' \\
            basalt /workspace/basalt-llm/basalt_config.json >/dev/null 2>&1 &
        echo $!
    """))
    # 另一個無關的程序，讓人讀不到它的環境（PR_SET_DUMPABLE 設成 0）；同樣把 SIGTERM 記下來。
    hidden = int(in_host(name, "sh", "-c", """
        python3 -c 'import ctypes, os, signal, time
ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)
signal.signal(signal.SIGTERM, lambda *_: open("/tmp/other.log", "a").write("TERM\\n"))
open("/tmp/hidden.pid", "w").write(str(os.getpid()) + "\\n")
while True:
    time.sleep(0.2)' >/dev/null 2>&1 &
        until [ -s /tmp/hidden.pid ]; do sleep 0.1; done
        cat /tmp/hidden.pid
    """))
    read = 'cat "/proc/$1/environ" >/dev/null 2>&1 || echo unreadable'
    assert in_host(name, "sh", "-c", read, "sh", str(hidden)) == b"unreadable\n"

    # student 的程序，參數和 RISU 的 Basalt 完全相符；收到 SIGTERM 會記下來，不結束。
    students = int(in_host(name, "sh", "-c", """
        setpriv --reuid=student --regid=student --clear-groups \\
            bash -c 'trap "echo TERM >> /tmp/student.log" TERM; while :; do sleep 0.2; done' \\
            basalt /workspace/basalt-llm/basalt_config.json >/dev/null 2>&1 &
        echo $!
    """))

    def assert_untouched(context) -> None:
        """三個無關的程序都沒有收到訊號，而且還在執行。"""
        check = ('cat /tmp/other.log /tmp/student.log 2>/dev/null; '
                 'kill -0 "$1" && kill -0 "$2" && kill -0 "$3" && echo alive')
        state = in_host(name, "sh", "-c", check, "sh", str(other), str(hidden), str(students))
        assert state == b"alive\n", (context, state)

    # 每一項是在 pidfile 的位置放東西的指令與它從 stdin 讀的內容；FIFO 沒有寫入端。
    write = 'cat > "$1"'
    records = [
        (write, f"{other}\n{other}\n"), (write, "0\n"), (write, ""), (write, f"{other}\0text"), ('mkfifo "$1"', ""),
        # PID 相同、啟動時間不同：是另一個程序。
        (write, f"{other} 1\n"),
        # v0.1.0 的格式只有 PID。
        (write, f"{hidden}\n"),
        # 參數完全相符，但程序不是 root 的。
        (write, f"{students}\n"),
    ]
    for make, content in records:
        record = (make, content)
        in_host(name, "sh", "-c", f'rm -f "$1"; {make}', "sh", _ENGINE_PIDFILE, input=content.encode())

        # 時限短：讀紀錄的指令停住時很快就失敗。
        code, out, err = start_risu("status", *host).wait(40)
        assert code == 0, (record, out + err)
        assert re.search(r"^basalt: stopped\b", out + err, re.MULTILINE), (record, out + err)

        code, out, err = start_risu("stop", *host).wait(40)
        assert code == 0, (record, out + err)
        assert b"basalt.pid" not in in_host(name, "ls", "/workspace/basalt-llm/run"), record
        assert_untouched(record)

    # 紀錄指向別的程序時不必先清理：verify 說沒有在執行，restart 照常啟動。
    records = [(_ENGINE_PIDFILE, f"{hidden}\n"), ("/workspace/basalt-llm/run/caddy.pid", f"{other} 1\n")]
    for path, content in records:
        in_host(name, "sh", "-c", write, "sh", path, input=content.encode())
    code, out, err = risu("verify", *host)
    assert code == 1, out + err
    assert "basalt 沒有在執行" in err, out + err
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    assert_untouched("restart")

    # 引擎正常執行，紀錄不見了：它仍是這個部署的服務，但啟動新的引擎之前 port 要是空的。
    (engine,) = pids_named(name, "basalt")

    def starts() -> int:
        return sum(event["event"] == "started" for event in events(name, "basalt"))

    before = starts()
    in_host(name, "mv", _ENGINE_PIDFILE, "/tmp/basalt.pid")
    code, out, err = risu("restart", *host)
    assert code == 1, out + err
    assert f"[ERROR] Port 18080 仍由 basalt（PID {engine}）使用，沒有啟動新的服務。" in err.splitlines(), out + err
    assert starts() == before
    in_host(name, "mv", "/tmp/basalt.pid", _ENGINE_PIDFILE)
    code, out, err = risu("restart", *host)
    assert code == 0, out + err

    # Gateway 的紀錄不見了也一樣：舊的 Gateway 仍占著 port。
    (gateway,) = pids_named(name, "caddy*")
    in_host(name, "mv", "/workspace/basalt-llm/run/caddy.pid", "/tmp/caddy.pid")
    code, out, err = risu("restart", *host)
    assert code == 1, out + err
    held = f"[ERROR] Port 18081 仍由 caddy-2.11.9（PID {gateway}）使用，沒有啟動新的服務。"
    assert held in err.splitlines(), out + err
    assert pids_named(name, "caddy*") == [gateway]
