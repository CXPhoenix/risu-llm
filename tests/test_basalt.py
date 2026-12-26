"""Basalt 的部署路徑：真的 sshd、真的 Caddy 與 uv，Basalt 本體是替身。

這裡驗證的是 RISU 自己的部署腳本與 Gateway 設定；真正的 Basalt 需要 Blackwell GPU，
只能在實機上驗證。
"""

import socket
import subprocess
import time
import urllib.error
import urllib.request

from probes import (
    ENGINE_PORT, clear_behaviour, clock, end_foreign, events, foreign_received, in_host, listening_ports, loaded_model,
    install, pids_named, send_signal, set_behaviour, shows_no_key, start_foreign, wait_until_gone,
)
from risu.deploy import runnable_script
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
    assert "回覆檢查沒有通過：對話請求得到 HTTP 302。" in out.splitlines(), out + err
    assert "[ERROR] 回覆檢查沒有通過。請看 /workspace/basalt-llm/logs/basalt.log" in err.splitlines(), out + err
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
    assert f"推論引擎：PID {engine}，port 18080" in out.splitlines(), out + err

    code, out, err = risu("stop", *host)
    ended = clock(machine.container)

    assert code == 0, out + err
    (ending,) = ending_since()
    assert 12 <= ended - ending < 40, ended - ending
    assert ENGINE_PORT not in listening_ports(machine.container)


_ENGINE_PIDFILE = "/workspace/basalt-llm/run/basalt.pid"


_GATEWAY_PIDFILE = "/workspace/basalt-llm/run/caddy.pid"


def _start_script(
    container: str, action: str, before: str = "", engine_grace: int = 3, gateway_grace: int = 3
) -> subprocess.Popen:
    """在容器裡直接執行部署腳本；before 是放在腳本前面的 Bash。兩個寬限時間都是短的。"""
    graces = ["-e", f"RISU_ENGINE_GRACE_SECONDS={engine_grace}", "-e", f"RISU_GATEWAY_GRACE_SECONDS={gateway_grace}"]
    run = subprocess.Popen(
        ["docker", "exec", "-i", *graces, container, "bash", "-s", action],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    run.stdin.write((before + runnable_script("deploy_basalt.sh")).encode())
    run.stdin.close()
    run.stdin = None
    return run


def _run_script(container: str, action: str, before: str) -> tuple[int, str]:
    run = _start_script(container, action, before)
    try:
        _, err = run.communicate(timeout=90)
    finally:
        run.kill()
    return run.returncode, err.decode()


def _assert_nothing_left_after_stop(container: str, host: list[str]) -> None:
    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    assert pids_named(container, "basalt") == pids_named(container, "caddy*") == []


def _a_gateway_that_outlives_force_is_reported(container: str, host: list[str]) -> None:
    (gateway,) = pids_named(container, "caddy*")
    send_signal(container, gateway, "STOP")
    # 對這個 Gateway 的 SIGKILL 沒有作用；其他訊號照常。
    deaf = f'kill() {{ [[ "$1 ${{2-}}" == "-KILL {gateway}" ]] || builtin kill "$@"; }}\n'
    since = clock(container)
    code, err = _run_script(container, "stop", deaf)
    elapsed = clock(container) - since

    assert code == 1, err
    # 寬限 3 秒，強制結束之後再等 10 秒。
    assert 3 + 10 <= elapsed < 3 + 10 + 10, elapsed
    named = f"caddy-2.11.9（PID {gateway}）"
    assert [line for line in err.splitlines() if line.startswith("[ERROR] ") and named in line] == [
        f"[ERROR] 強制結束後 10 秒仍在執行：{named}。"
    ], err
    assert pids_named(container, "basalt") == []
    assert pids_named(container, "caddy*") == [gateway]
    in_host(container, "test", "-s", _ENGINE_PIDFILE, "-a", "-s", _GATEWAY_PIDFILE)
    not_started = "[ERROR] 舊服務沒有停止，沒有啟動新的服務。"
    assert not_started not in err.splitlines(), err
    # restart 同樣先結束舊服務；結束不了就不啟動。直接執行腳本時自己載入主機的環境檔。
    code, err = _run_script(container, "restart", "set -a; . /etc/environment; set +a\n" + deaf)
    assert code == 1, err
    assert not_started in err.splitlines(), err
    assert pids_named(container, "basalt") == []

    send_signal(container, gateway, "CONT")
    _assert_nothing_left_after_stop(container, host)


def _a_gateway_that_ends_after_its_deadline_is_reported(container: str, host: list[str]) -> None:
    (gateway,), (engine,) = pids_named(container, "caddy*"), pids_named(container, "basalt")
    send_signal(container, gateway, "STOP")
    # 這個 Gateway 過了強制結束的期限才結束：在 stop 要求引擎結束的那一刻。
    late = f"""kill() {{
  [[ "$1 ${{2-}}" != "-KILL {gateway}" ]] || return 0
  [[ "$*" != {engine} ]] || builtin kill -KILL {gateway}
  builtin kill "$@"
}}
"""
    code, err = _run_script(container, "stop", late)

    assert code == 1, err
    named = f"caddy-2.11.9（PID {gateway}）"
    assert [line for line in err.splitlines() if line.startswith("[ERROR] ")] == [
        f"[ERROR] 強制結束後 10 秒仍在執行：{named}。"
    ], err
    assert pids_named(container, "basalt") == pids_named(container, "caddy*") == []
    _assert_nothing_left_after_stop(container, host)


# 收到訊號時記下來、不結束的程序。
_UNRELATED = """
import signal, time
for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(number, lambda got, _: open("/tmp/taken.log", "a").write(f"{got}\\n"))
open("/tmp/taken.ready", "w").close()
while True:
    time.sleep(0.2)
"""

# 等舊程序被回收，再以它的 PID 啟動 _UNRELATED：clone3（x86_64 的系統呼叫 435）的 set_tid，需要 CAP_SYS_ADMIN。
_TAKE_PID = """
import ctypes, os, signal, sys, time
pid = int(sys.argv[1])
while os.path.exists(f"/proc/{pid}"):
    time.sleep(0.05)

class CloneArgs(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        "flags", "pidfd", "child_tid", "parent_tid", "exit_signal", "stack", "stack_size", "tls",
        "set_tid", "set_tid_size", "cgroup")]

wanted = ctypes.c_int(pid)
args = CloneArgs(exit_signal=signal.SIGCHLD, set_tid=ctypes.addressof(wanted), set_tid_size=1)
libc = ctypes.CDLL(None, use_errno=True)
child = libc.syscall(435, ctypes.byref(args), ctypes.c_size_t(ctypes.sizeof(args)))
if child == 0:
    os.setsid()
    # 不留住腳本的輸出與鎖。
    null = os.open(os.devnull, os.O_RDWR)
    for fd in range(3):
        os.dup2(null, fd)
    os.closerange(3, 1024)
    os.execv("/usr/bin/python3", ["python3", "-c", sys.argv[2]])
assert child == pid, os.strerror(ctypes.get_errno())
while not os.path.exists("/tmp/taken.ready"):
    time.sleep(0.05)
"""


def _a_reused_process_id_gets_no_signal(container: str, host: list[str]) -> None:
    (engine,) = pids_named(container, "basalt")
    in_host(container, "sh", "-c", "cat > /tmp/take_pid.py", input=_TAKE_PID.encode())
    # 第一次等待時引擎結束，一個無關的程序拿到它的 PID。
    swap = f"""sleep() {{
  if [[ ! -e /tmp/taken.ready ]]; then
    builtin kill -KILL {engine}
    python3 /tmp/take_pid.py {engine} '{_UNRELATED}' >&2
  fi
  command sleep "$@"
}}
"""
    code, err = _run_script(container, "stop", swap)

    assert code == 0, err
    state = in_host(container, "sh", "-c", 'cat /tmp/taken.log 2>/dev/null; kill -0 "$1" 2>/dev/null && echo alive || true', "sh", str(engine))
    assert state == b"alive\n", (state, err)
    assert b"taken.ready" in in_host(container, "cat", f"/proc/{engine}/cmdline")
    assert pids_named(container, "caddy*") == []
    send_signal(container, engine, "KILL")
    wait_until_gone(container, engine)


def _stop_while_unreadable(container: str, pid: int, waiting: str = "引擎") -> tuple[int, str]:
    """執行 stop，它開始等 waiting 之後讓 pid 的狀態讀不到，直到 stop 結束。回傳 exit status 與 stderr。"""
    # 寬限長一點，讓下面的遮蔽在強制結束之前完成。
    run = _start_script(container, "stop", engine_grace=10, gateway_grace=10)
    try:
        seen = []
        for line in run.stderr:
            seen.append(line)
            if line.startswith("正在停止".encode()) and waiting.encode() in line.split("：".encode())[0]:
                break
        # stat 讀起來是空的：程序還在，狀態讀不到。
        in_host(container, "mount", "--bind", "/dev/null", f"/proc/{pid}/stat")
        try:
            _, rest = run.communicate(timeout=90)
        finally:
            in_host(container, "umount", f"/proc/{pid}/stat")
    finally:
        run.kill()
    return run.returncode, b"".join([*seen, rest]).decode()


def _a_gateway_whose_state_cannot_be_read_is_reported(container: str, host: list[str]) -> None:
    (gateway,) = pids_named(container, "caddy*")
    send_signal(container, gateway, "STOP")
    code, err = _stop_while_unreadable(container, gateway, "Gateway")

    assert code == 1, err
    assert [line for line in err.splitlines() if "讀不到程序" in line] == [
        f"[ERROR] 讀不到程序 {gateway} 的狀態；服務可能仍在執行，紀錄已保留。"
    ], err
    # 引擎照樣結束；Gateway 與紀錄留著。
    assert pids_named(container, "basalt") == []
    assert pids_named(container, "caddy*") == [gateway]
    in_host(container, "test", "-s", _GATEWAY_PIDFILE)
    send_signal(container, gateway, "CONT")
    _assert_nothing_left_after_stop(container, host)


def _ignores_kill(pid: int) -> str:
    """放在部署腳本之前的 Bash：對 pid 的 SIGKILL 沒有作用，其他訊號照常。"""
    return f'kill() {{ [[ "$1 ${{2-}}" == "-KILL {pid}" ]] || builtin kill "$@"; }}\n'


def _restart_with_a_worker(container: str, host: list[str]) -> tuple[int, int]:
    """讓引擎多開一個不理會 SIGTERM 的子程序；回傳引擎與子程序的 PID。"""
    set_behaviour(container, "worker")
    code, out, err = risu("restart", *host)
    clear_behaviour(container, "worker")
    assert code == 0, out + err
    (engine,), (worker,) = pids_named(container, "basalt"), pids_named(container, "engine-worker")
    return engine, worker


def _a_child_that_outlives_force_is_still_found(container: str, host: list[str]) -> None:
    engine, worker = _restart_with_a_worker(container, host)
    send_signal(container, engine, "STOP")
    # 子程序結束不了時，認得它的父程序不先被結束：再執行一次 stop 仍然找得到它。
    named = f"engine-worker（PID {worker}）"
    for _ in range(2):
        code, err = _run_script(container, "stop", _ignores_kill(worker))
        assert code == 1, err
        assert any("仍在執行：" in line and named in line for line in err.splitlines()), err

    # 讀不到狀態的子程序也一樣：父程序留著，結果是無法判斷。
    code, err = _stop_while_unreadable(container, worker)
    assert code == 1, err
    assert f"[ERROR] 讀不到程序 {worker} 的狀態；服務可能仍在執行，紀錄已保留。" in err.splitlines(), err
    assert (pids_named(container, "basalt"), pids_named(container, "engine-worker")) == ([engine], [worker])

    # 引擎仍暫停著；這次子程序結束得了。
    _assert_nothing_left_after_stop(container, host)
    assert pids_named(container, "engine-worker") == []


def _only_environments_of_root_processes_are_read(container: str, host: list[str]) -> None:
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    services = [*pids_named(container, "basalt"), *pids_named(container, "caddy*")]
    other = int(in_host(container, "sh", "-c", """
        setpriv --reuid=student --regid=student --clear-groups sleep 600 >/dev/null 2>&1 &
        echo $!
    """))
    in_host(container, "kill", "-0", str(other))
    record = 'case $1 in -lsz) printf "%s\\n" "$@" >> /tmp/grep.args ;; esac\nexec /usr/bin/grep "$@"'
    install(container, "/usr/local/bin/grep", record)
    code, out, err = risu("stop", *host)
    in_host(container, "rm", "/usr/local/bin/grep")

    assert code == 0, out + err
    read = in_host(container, "cat", "/tmp/grep.args").decode().splitlines()
    assert {f"/proc/{pid}/environ" for pid in services} <= set(read), read
    assert f"/proc/{other}/environ" not in read, read
    assert pids_named(container, "basalt") == pids_named(container, "caddy*") == []


def _a_host_that_turns_globbing_off_is_still_stopped(container: str, host: list[str]) -> None:
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    # 主機的 root 環境把萬用字元展開關掉。
    in_host(container, "sh", "-c", "echo SHELLOPTS=noglob >> /etc/environment")
    try:
        code, out, err = risu("stop", *host)
    finally:
        in_host(container, "sed", "-i", "/^SHELLOPTS=noglob$/d", "/etc/environment")

    assert code == 0, out + err
    assert pids_named(container, "basalt") == pids_named(container, "caddy*") == []


# 印訊息的途中停頓一下並留下記號：只拖慢遮蔽訊息用的 sed -u。
_SLOW_MESSAGES = """echo $$ > /tmp/operation.pid
sed() { [[ $1 != -u ]] || { : > /tmp/printing; command sleep 2; }; command sed "$@"; }
"""


def _a_signal_while_a_message_is_printed_ends_the_script(container: str, host: list[str]) -> None:
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    services = pids_named(container, "basalt"), pids_named(container, "caddy*")
    home = in_host(container, "sed", "-n", "s/^BASALT_HOME=//p", "/workspace/basalt-llm/risu.env").decode().strip()
    run = _start_script(container, "restart", _SLOW_MESSAGES)
    try:
        deadline = time.monotonic() + 30
        while not in_host(container, "sh", "-c", "test ! -e /tmp/printing || echo printing"):
            assert run.poll() is None and time.monotonic() < deadline
            time.sleep(0.1)
        operation = int(in_host(container, "cat", "/tmp/operation.pid"))
        asked = time.monotonic()
        send_signal(container, operation, "TERM")
        _, err = run.communicate(timeout=30)
        elapsed = time.monotonic() - asked
    finally:
        run.kill()

    assert run.returncode == 143, err
    assert elapsed < 15, elapsed
    assert f"Basalt：{home}" in err.decode().splitlines(), err.decode()
    left = in_host(container, "ps", "-eo", "args=").decode().splitlines()
    assert not [args for args in left if args == "bash -s restart" or args.startswith("tee ")], left
    assert in_host(container, "sh", "-c", "flock -n /workspace/risu/operation.lock true && echo free") == b"free\n"
    record = in_host(container, "cat", "/workspace/risu/basalt-change").decode()
    assert "operation=restart\n" in record and "outcome=" not in record, record
    # 第一個訊息在更動服務之前。
    assert (pids_named(container, "basalt"), pids_named(container, "caddy*")) == services


def test_an_unusable_process_record_never_reaches_another_process(new_host, client_key):
    machine = new_host("--cap-add", "SYS_ADMIN", environment={"RISU_ENGINE_GRACE_SECONDS": "3"})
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
        assert "已停止：推論引擎與 Gateway 都沒有在執行。" in out.splitlines(), (record, out + err)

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
    assert "程序檢查沒有通過：推論引擎沒有在執行。" in out.splitlines(), out + err
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    assert_untouched("restart")

    # 引擎正常執行，紀錄不見了：它仍是這個部署的服務，啟動新的引擎之前先結束它。
    (engine,) = pids_named(name, "basalt")

    def starts() -> int:
        return sum(event["event"] == "started" for event in events(name, "basalt"))

    before = starts()
    in_host(name, "mv", _ENGINE_PIDFILE, "/tmp/basalt.pid")
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    (new_engine,) = pids_named(name, "basalt")
    assert new_engine != engine and starts() == before + 1

    # Gateway 的紀錄不見了也一樣。
    (gateway,) = pids_named(name, "caddy*")
    in_host(name, "mv", "/workspace/basalt-llm/run/caddy.pid", "/tmp/caddy.pid")
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    (new_gateway,) = pids_named(name, "caddy*")
    assert new_gateway != gateway

    # 停不下來、或看不清楚的程序：stop 不說成功。
    _a_gateway_that_outlives_force_is_reported(name, host)
    for check in (
        _a_gateway_that_ends_after_its_deadline_is_reported, _a_reused_process_id_gets_no_signal,
        _a_gateway_whose_state_cannot_be_read_is_reported,
    ):
        code, out, err = risu("restart", *host)
        assert code == 0, out + err
        check(name, host)

    _a_signal_while_a_message_is_printed_ends_the_script(name, host)
    _a_child_that_outlives_force_is_still_found(name, host)
    _only_environments_of_root_processes_are_read(name, host)
    _a_host_that_turns_globbing_off_is_still_stopped(name, host)
