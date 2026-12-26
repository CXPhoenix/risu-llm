"""一台 Remote Host 同一時間只執行一個操作：真的 risu、sshd 與 Caddy，引擎是替身。"""

import time

import v010
from probes import (
    ENGINE_PORT, GATEWAY_PORT, assert_line_with_start_time, clear_behaviour, clock, date, events, file_hashes, hold_lock,
    in_host, install, listening_ports, pids_named, refused, refused_unchanged, send_signal, service_pids, set_behaviour,
    workspace_state,
)
from risu_cli import risu, start_risu, ssh_options

_CLASSIC_LABEL = "llama.cpp／vLLM"
# 被拒絕的 stop 也會建立或清空它自己的鎖檔。
_STOP_LOCK = "/workspace/risu/stop.lock"
# status 的結論那一行的開頭。
_CONCLUSIONS = (
    "操作進行中", "正在執行", "已停止", "部分執行", "沒有回應", "和保存的設定不同", "無法判斷狀態", "Key 檢查沒有通過", "殘留服務",
)
_BASALT_SAVED = "已保存的設定：引擎 basalt，名稱 class-llm，模型 /models/local.basalt，context 8192"


def _hold_next_engine(container: str, stand_in: str) -> float:
    """之後啟動的引擎不監聽，啟動它的操作就停在原處。回傳現在的 monotonic clock。"""
    set_behaviour(container, "never-listen")
    in_host(container, "touch", f"/opt/risu-test/log/{stand_in}.jsonl")
    return clock(container)


def _wait_for_engine(container: str, stand_in: str, record: str, since: float, run=None) -> None:
    """等到替身記下 started、它的 PID 也寫進紀錄檔；run 是啟動它的 risu，不應該先結束。"""
    deadline = time.monotonic() + 90
    while not (
        any(e["event"] == "started" and e["time"] > since for e in events(container, stand_in))
        and in_host(container, "sh", "-c", 'if [ -s "$1" ]; then echo yes; fi', "sh", record)
    ):
        assert (run is None or run.process.poll() is None) and time.monotonic() < deadline, run and run.output()
        time.sleep(0.2)


def _start_held(container: str, stand_in: str, record: str, host: list[str], command: str, *options: str):
    """開始一個停在等引擎監聽的操作。"""
    since = _hold_next_engine(container, stand_in)
    run = start_risu(command, *host, *options)
    try:
        _wait_for_engine(container, stand_in, record, since, run)
    except BaseException:
        run.kill()
        raise
    return run


def test_a_first_deploy_in_progress_keeps_other_operations_out(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    model = ["--model-path", "/models/local.gguf"]
    earliest = date(container)
    deploy = _start_held(
        container, "llama-server", "/workspace/student-llm/run/llama.json", host, "deploy", *model
    )
    try:
        files, services = file_hashes(container, _STOP_LOCK), pids_named(container, "llama-server")
        assert "/workspace/student-llm/secrets/engine-api-key.txt" in files and services

        def kept_out(command: str, *options: str) -> None:
            refused(container, host, f"risu deploy（{_CLASSIC_LABEL}）正在這台主機上執行", earliest, command, *options)

        kept_out("deploy", *model)
        kept_out("deploy", "--engine", "basalt", "--model-path", "/models/local.basalt")
        kept_out("switch", *model)
        kept_out("restart")
        kept_out("verify")
        kept_out("key")
        kept_out("stop")
        kept_out("prepare")

        code, out, err = risu("status", *host)
        assert code == 0, out + err
        assert_line_with_start_time(container, out, f"操作進行中：deploy（{_CLASSIC_LABEL}），開始時間 ", earliest)
        # 指定家族時同樣只回報進行中的操作，不建議停止它。
        code, out, err = risu("status", *host, "--engine", "llama.cpp")
        assert code == 0 and "risu stop" not in out + err, out + err

        # 另一個家族有保存的設定時，還沒有設定的首次部署仍算有部署。
        lay_out = 'mkdir -p "${1%/*}" && printf "$2" > "$1"'
        saved = "BASALT_HOME=/opt/basalt\\nMODEL=/models/local.basalt\\nNAME=class-llm\\nCTX=4096\\nPORT=18091\\nPRIVATE=18090\\n"
        in_host(container, "sh", "-c", lay_out, "sh", "/workspace/basalt-llm/risu.env", saved)
        code, out, err = risu("status", *host)
        assert code == 1, out + err
        assert_line_with_start_time(container, out, f"操作進行中：deploy（{_CLASSIC_LABEL}），開始時間 ", earliest)
        assert "這台主機同時有兩種部署，請加上 --engine 指定要操作哪一個。" in err.splitlines(), out + err
        kept_out("key")
        in_host(container, "rm", "/workspace/basalt-llm/risu.env")

        code, out, err = risu("preflight", *host)
        assert code == 0, out + err
        tunnel = start_risu("tunnel", *host, "--local-port", "0")
        try:
            deadline = time.monotonic() + 30
            while "Tunnel 已開啟" not in tunnel.output()[0]:
                assert tunnel.process.poll() is None and time.monotonic() < deadline, tunnel.output()
                time.sleep(0.2)
            tunnel.interrupt()
            code, out, err = tunnel.wait(30)
        finally:
            tunnel.kill()
        assert code == 0, out + err

        assert (file_hashes(container, _STOP_LOCK), pids_named(container, "llama-server")) == (files, services)

        # v0.1.0 的 deploy 也被擋下；它只放上自己固定路徑的那支腳本。
        # 進行中的 deploy 啟動引擎時已經讀過行為檔，清掉之後它仍停在原處。
        clear_behaviour(container, "never-listen")
        output = v010.refused_deploy(
            machine, client_key, "llama.cpp", {"MODEL_SOURCE": "local", "LOCAL_MODEL_PATH": "/models/local.gguf"}
        )
        assert "另一份安裝程式正在執行。" in output, output
        uploaded = "/workspace/risu/deploy_student_llama.sh"
        assert (file_hashes(container, uploaded, _STOP_LOCK), pids_named(container, "llama-server")) == (files, services)
    finally:
        deploy.kill()


# 結束所有開著鎖檔的程序，直到沒有為止；參數列出的服務程序不動。
_END_LOCK_HOLDERS = """
import os, signal, sys, time

def holders():
    for pid in filter(str.isdigit, os.listdir("/proc")):
        fds = f"/proc/{pid}/fd"
        try:
            if any(os.readlink(f"{fds}/{fd}") == "/workspace/risu/operation.lock" for fd in os.listdir(fds)):
                if pid not in sys.argv[1:]:
                    yield int(pid)
        except OSError:
            pass

ended = 0
deadline = time.monotonic() + 10
while found := list(holders()):
    assert time.monotonic() < deadline, found
    for pid in found:
        try:
            os.kill(pid, signal.SIGKILL)
            ended += 1
        except ProcessLookupError:
            pass
    time.sleep(0.1)
print(ended)
"""


def _end_lock_holders(container: str, services: list[int]) -> None:
    ended = in_host(container, "python3", "-", *map(str, services), input=_END_LOCK_HOLDERS.encode())
    assert int(ended) > 0, "沒有找到持有鎖的程序"


def test_a_restart_in_progress_keeps_other_operations_out_until_it_is_ended(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    model = ["--engine", "basalt", "--model-path", "/models/local.basalt"]
    code, out, err = risu("deploy", *host, *model)
    assert code == 0, out + err

    earliest = date(container)
    restart = _start_held(container, "basalt", "/workspace/basalt-llm/run/basalt.pid", host, "restart")
    try:
        files, services = file_hashes(container), pids_named(container, "basalt")
        assert "/workspace/basalt-llm/secrets/engine-api-key.txt" in files and services

        for command, options in (("key", []), ("switch", model)):
            refused(container, host, "risu restart（Basalt）正在這台主機上執行", earliest, command, *options)

        code, out, err = risu("status", *host)
        assert code == 0, out + err
        started = assert_line_with_start_time(container, out, "操作進行中：restart（Basalt），開始時間 ", earliest)
        assert [line.split("：")[0] for line in out.splitlines() if line.startswith(_CONCLUSIONS)] == ["操作進行中"], out
        assert _BASALT_SAVED in out.splitlines(), out + err
        assert (file_hashes(container), pids_named(container, "basalt")) == (files, services)

        # 指定的另一個家族只有保存的設定：status 一樣以進行中的操作為唯一的結論，什麼都不改。
        config = "/workspace/student-llm/config.json"
        lay_out = 'mkdir -p "${1%/*}" && printf "$2" > "$1"'
        saved = '{"name": "class-llm", "path": "/models/local.gguf"}'
        in_host(container, "sh", "-c", lay_out, "sh", config, saved)
        left = workspace_state(container), service_pids(container)
        code, out, err = risu("status", *host, "--engine", "llama.cpp")
        assert code == 0, out + err
        assert [line.split("：")[0] for line in out.splitlines() if line.startswith(_CONCLUSIONS)] == ["操作進行中"], out
        assert "已保存的設定：引擎 llama.cpp，名稱 class-llm，模型 /models/local.gguf" in out.splitlines(), out + err
        assert (workspace_state(container), service_pids(container)) == left
        in_host(container, "rm", "-r", "/workspace/student-llm")

        # 按一次 Ctrl+C 指令就結束；主機上的操作照常進行。
        restart.interrupt()
        code, out, err = restart.wait(20)
        assert code == 2 and "risu status" in err, out + err
        code, out, err = risu("status", *host)
        assert code == 0, out + err
        again = assert_line_with_start_time(container, out, "操作進行中：restart（Basalt），開始時間 ", earliest)
        assert again == started, (started, again)

        # 操作被強制結束後，服務仍在，鎖不留在服務上。
        _end_lock_holders(container, services)
        assert pids_named(container, "basalt") == services

        # 還沒監聽、紀錄也不見了的引擎：restart 啟動新的之前先結束它。
        in_host(container, "mv", "/workspace/basalt-llm/run/basalt.pid", "/tmp/basalt.pid")
        clear_behaviour(container, "never-listen")
        code, out, err = start_risu("restart", *host).wait(90)
        assert code == 0, out + err
        (engine,) = pids_named(container, "basalt")
        assert engine not in services

        code, out, err = start_risu("stop", *host).wait(60)
        assert code == 0, out + err
        assert not listening_ports(container) & {ENGINE_PORT, GATEWAY_PORT}
    finally:
        restart.kill()


_NVIDIA_SMI = "/usr/local/bin/nvidia-smi"
_HELD = "/tmp/risu-test-held"


def test_a_prepare_in_progress_keeps_operations_out(fresh_host_b, client_key):
    container, host = fresh_host_b.container, ssh_options(fresh_host_b, client_key)
    # 缺少 flock 在建立任何檔案之前就發現。
    _take_flock_away(container)
    code, out, err = risu("prepare", *host)
    assert (code, out) == (1, ""), (out, err)
    assert f"這台主機{_NO_FLOCK}，無法確保一次只有一個操作。" in err.splitlines(), err
    assert "這次的 prepare 沒有執行，主機上沒有任何變更。" in err.splitlines(), err
    assert "沒有完成" not in err, err
    in_host(container, "test", "!", "-e", "/workspace")
    in_host(container, "mv", "/root/flock.away", "/usr/bin/flock")

    original = in_host(container, "cat", _NVIDIA_SMI)
    # prepare 檢查 GPU 時停住。
    install(container, _NVIDIA_SMI, f": > {_HELD}\nexec sleep 600")
    earliest = date(container)
    prepare = start_risu("prepare", *host)
    try:
        deadline = time.monotonic() + 60
        while not in_host(container, "sh", "-c", 'if [ -e "$1" ]; then echo yes; fi', "sh", _HELD):
            assert prepare.process.poll() is None and time.monotonic() < deadline, prepare.output()
            time.sleep(0.2)
        files = file_hashes(container)

        def kept_out(command: str, *options: str) -> None:
            refused(container, host, "risu prepare 正在這台主機上安裝推論引擎", earliest, command, *options)

        kept_out("deploy", "--model-path", "/models/local.gguf")
        kept_out("key")
        kept_out("prepare")

        # status 說正在安裝推論引擎；主機還沒有部署，結論與 exit status 照舊。
        code, out, err = risu("status", *host)
        assert code == 1, out + err
        assert_line_with_start_time(container, out, "正在安裝推論引擎（risu prepare），開始時間 ", earliest)
        assert "操作" not in out, out
        assert "尚未完成首次部署。請先執行 risu deploy。" in err.splitlines(), err

        assert file_hashes(container) == files

        # 持有者被強制結束後，鎖就放開了。
        _end_lock_holders(container, [])
        code, out, err = risu("key", *host)
        assert (code, out) == (1, ""), (out, err)
        assert "尚未完成首次部署" in err and "正在這台主機上" not in err, err
    finally:
        prepare.kill()

    # 從原始碼建置：停在腳本自己對主機的檢查（容器裡沒有 nvcc），不是抱怨位置參數。
    in_host(container, "sh", "-c", 'cat > "$1"', "sh", _NVIDIA_SMI, input=original)
    code, out, err = risu("prepare", *host, "--from-source")
    assert code == 1, out + err
    assert "缺少 CUDA Toolkit 的 nvcc" in err and "位置參數" not in err, out + err

    # 安裝工具印到 stdout 的內容出現在 stderr；stdout 只留給 risu 自己的完成訊息。
    install(container, "/usr/local/bin/nvcc", "echo 'Cuda compilation tools, release 12.8, V12.8.93'")
    install(container, "/usr/local/bin/apt-get", "echo 'stand-in apt-get output'\nexit 1")
    code, out, err = risu("prepare", *host, "--from-source")
    assert (code, out) == (1, ""), (out, err)
    assert "stand-in apt-get output" in err.splitlines(), err

    # 不是 root 時照舊只說明要用 root。
    code, out, err = risu("prepare", "student@127.0.0.1", *host[1:])
    assert (code, out) == (1, ""), (out, err)
    assert "請以 root" in err and "鎖" not in err, err


def _wait_until_waiting_for_the_engine(run) -> None:
    """等到 run（一個 risu stop）正在等引擎結束。"""
    deadline = time.monotonic() + 60
    while "正在停止引擎" not in run.output()[1]:
        assert run.process.poll() is None and time.monotonic() < deadline, run.output()
        time.sleep(0.2)


def test_stop_goes_on_next_to_a_prepare(new_host, client_key):
    # 寬限時間長：暫停中的引擎要等到下面的指令都問完。
    machine = new_host(environment={"RISU_ENGINE_GRACE_SECONDS": "120"})
    container, host = machine.container, ssh_options(machine, client_key)
    code, out, err = risu("deploy", *host, "--model-path", "/models/local.gguf")
    assert code == 0, out + err
    stopping = f"risu stop（{_CLASSIC_LABEL}）正在這台主機上執行"

    def kept() -> bytes:
        app = "/workspace/student-llm"
        files = ["/models/local.gguf", f"{app}/config.json", f"{app}/secrets/api-key.txt"]
        return in_host(container, "sha256sum", *files)

    def assert_all_stopped() -> None:
        assert pids_named(container, "llama-server") == pids_named(container, "caddy*") == []
        assert not {ENGINE_PORT, GATEWAY_PORT} & listening_ports(container)

    def pause_the_engine() -> int:
        (engine,) = pids_named(container, "llama-server")
        send_signal(container, engine, "STOP")
        return engine

    # 進行中的 prepare：stop 照常停止，不取代它。
    original = in_host(container, "cat", _NVIDIA_SMI)
    install(container, _NVIDIA_SMI, f": > {_HELD}\nexec sleep 600")
    earliest = date(container)
    prepare = start_risu("prepare", *host)
    try:
        deadline = time.monotonic() + 60
        while not in_host(container, "sh", "-c", 'if [ -e "$1" ]; then echo yes; fi', "sh", _HELD):
            assert prepare.process.poll() is None and time.monotonic() < deadline, prepare.output()
            time.sleep(0.2)
        code, out, of_prepare = risu("key", *host)
        assert (code, out) == (1, ""), (out, of_prepare)
        assert_line_with_start_time(
            container, of_prepare, "risu prepare 正在這台主機上安裝推論引擎，開始時間 ", earliest, "。"
        )
        time.sleep(1.1)  # 之後開始的操作，開始時間不同。
        files, engine, since = kept(), pause_the_engine(), date(container)
        stop = start_risu("stop", *host)
        try:
            _wait_until_waiting_for_the_engine(stop)
            assert risu("key", *host) == (1, "", of_prepare)
            code, out, err = risu("status", *host)
            assert code == 0, out + err
            assert_line_with_start_time(container, out, "正在安裝推論引擎（risu prepare），開始時間 ", earliest)
            assert_line_with_start_time(container, out, f"操作進行中：stop（{_CLASSIC_LABEL}），開始時間 ", since)
            refused(container, host, stopping, since, "stop")
            send_signal(container, engine, "CONT")
            code, out, err = stop.wait(60)
        finally:
            stop.kill()
            send_signal(container, engine, "CONT")
        assert code == 0, out + err
        assert_all_stopped()
        assert kept() == files
        assert prepare.process.poll() is None, prepare.output()
        assert risu("key", *host) == (1, "", of_prepare)
    finally:
        prepare.kill()

    _end_lock_holders(container, [])
    in_host(container, "sh", "-c", 'cat > "$1"', "sh", _NVIDIA_SMI, input=original)
    code, out, err = risu("restart", *host)
    assert code == 0, out + err

    # operation.lock 的持有者起初看不出是誰，後來才知道是 prepare，而且在 stop 途中結束。
    lock = "/workspace/risu/operation.lock"
    in_host(container, "sh", "-c", ': > "$1"', "sh", lock)
    hold_lock(container, lock)
    files, engine, since = kept(), pause_the_engine(), date(container)
    stop = start_risu("stop", *host)
    try:
        # stop 拿到自己的鎖之後約 2 秒，持有者才寫下自己是誰。
        deadline = time.monotonic() + 60
        while not in_host(container, "sh", "-c", "flock -n /workspace/risu/stop.lock true || echo held"):
            assert stop.process.poll() is None and time.monotonic() < deadline, stop.output()
            time.sleep(0.2)
        time.sleep(2)
        in_host(container, "sh", "-c", 'printf "prepare - %s\\n" "$(date +%s)" > "$1"', "sh", lock)
        _wait_until_waiting_for_the_engine(stop)
        _end_lock_holders(container, [])
        # prepare 結束後，仍在執行的 stop 照樣讓其他指令等它。
        refused(container, host, stopping, since, "key")
        refused(container, host, stopping, since, "deploy", "--model-path", "/models/local.gguf")
        refused(container, host, stopping, since, "prepare")
        code, out, err = risu("status", *host)
        assert code == 0, out + err
        assert_line_with_start_time(container, out, f"操作進行中：stop（{_CLASSIC_LABEL}），開始時間 ", since)
        assert "prepare" not in out, out
        send_signal(container, engine, "CONT")
        code, out, err = stop.wait(60)
    finally:
        stop.kill()
        send_signal(container, engine, "CONT")
    assert code == 0, out + err
    assert_all_stopped()
    assert kept() == files
    record = _record(container, "classic-stop")
    assert (record.get("operation"), record.get("outcome")) == ("stop", "completed"), record
    code, out, err = risu("key", *host)
    assert code == 0, out + err


# v0.1.0 的兩個家族：引擎、替身、主機上的模型、引擎的 PID 紀錄、訊息裡的名稱。
_V010 = [
    ("llama.cpp", "llama-server", "/models/local.gguf", "/workspace/student-llm/run/llama.json", _CLASSIC_LABEL),
    ("basalt", "basalt", "/models/local.basalt", "/workspace/basalt-llm/run/basalt.pid", "Basalt"),
]


def test_an_operation_of_v010_in_progress_keeps_operations_out(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)

    for engine, stand_in, model_path, record, label in _V010:
        since, earliest = _hold_next_engine(container, stand_in), date(container)
        with v010.held_deploy(container, engine, {"MODEL_SOURCE": "local", "LOCAL_MODEL_PATH": model_path}):
            _wait_for_engine(container, stand_in, record, since)

            def kept_out(command: str, *options: str) -> None:
                running = f"RISU v0.1.0 的操作（{label}）正在這台主機上執行"
                refused(container, host, running, earliest, command, *options)

            # 只看一眼的指令什麼都不建立。
            files, services = file_hashes(container), pids_named(container, stand_in)
            assert services
            code, out, err = risu("status", *host)
            assert code == 0, out + err
            assert_line_with_start_time(container, out, f"操作進行中：RISU v0.1.0 的操作（{label}），開始時間 ", earliest)
            kept_out("key")
            kept_out("verify")
            assert file_hashes(container) == files

            # 要變更主機的指令最多建立 RISU 自己的鎖檔。
            locks = ("/workspace/risu/operation.lock", _STOP_LOCK)
            files = file_hashes(container, *locks)
            kept_out("prepare")
            kept_out("stop")
            kept_out("deploy", "--model-path", "/models/local.gguf")
            if engine == "llama.cpp":
                kept_out("switch", "--model-path", model_path)
                kept_out("restart")
            assert (file_hashes(container, *locks), pids_named(container, stand_in)) == (files, services)

    # v0.1.0 只有 manager.lock 被持有時一樣擋下。
    manager_lock = "/workspace/student-llm/run/manager.lock"
    earliest = date(container)
    in_host(container, "touch", manager_lock)
    hold_lock(container, manager_lock)
    for command in ("stop", "key"):
        refused(container, host, f"RISU v0.1.0 的操作（{_CLASSIC_LABEL}）正在這台主機上執行", earliest, command)


_NO_FLOCK = "缺少 flock（套件 util-linux）"


def _take_flock_away(container: str) -> None:
    in_host(container, "sh", "-c", 'mv "$(command -v flock)" /root/flock.away')


def test_a_host_without_flock_only_reports_and_stops(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    model = ["--engine", "basalt", "--model-path", "/models/local.basalt"]
    code, out, err = risu("deploy", *host, *model)
    assert code == 0, out + err
    _take_flock_away(container)
    files, services = file_hashes(container), pids_named(container, "basalt")
    assert services

    for command, options in (
        ("deploy", model), ("switch", model), ("restart", []), ("verify", []), ("key", []), ("prepare", []),
    ):
        code, out, err = risu(command, *host, *options)
        assert (code, out) == (1, ""), (command, out, err)
        assert f"這台主機{_NO_FLOCK}，無法確保一次只有一個操作。" in err.splitlines(), (command, err)
        assert f"這次的 {command} 沒有執行，主機上沒有任何變更。" in err.splitlines(), (command, err)
        assert "沒有完成" not in err, (command, err)
    assert (file_hashes(container), pids_named(container, "basalt")) == (files, services)

    code, out, err = risu("status", *host)
    assert code == 0, out + err
    assert f"無法判斷是否有操作進行中：這台主機{_NO_FLOCK}。" in out.splitlines(), out
    assert _BASALT_SAVED in out.splitlines(), out + err

    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    assert "flock" not in out + err, out + err
    assert not listening_ports(container) & {ENGINE_PORT, GATEWAY_PORT}


def test_llama_cpp_stop_is_not_held_back_and_an_ended_restart_has_no_outcome(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    code, out, err = risu("deploy", *host, "--model-path", "/models/local.gguf")
    assert code == 0, out + err
    record = _record(container, "classic-change")
    assert (record.get("operation"), record.get("earlier"), record.get("outcome")) == (
        "deploy", "none", "completed",
    ), record

    # 剛取得鎖、還沒記下自己是哪個操作時，不會被說成上一個操作。
    # v0.1.0 的鎖檔換成 FIFO，restart 就停在開啟它的地方。
    old_lock = "/workspace/student-llm/run/setup.lock"
    in_host(container, "sh", "-c", 'mv "$1" /root/setup.lock.away && mkfifo "$1"', "sh", old_lock)
    restart = start_risu("restart", *host)
    try:
        deadline = time.monotonic() + 60
        while not in_host(container, "sh", "-c", "flock -n /workspace/risu/operation.lock true || echo held"):
            assert restart.process.poll() is None and time.monotonic() < deadline, restart.output()
            time.sleep(0.2)
        code, out, err = risu("key", *host)
        assert (code, out) == (1, ""), (out, err)
        assert "另一個 risu 指令正在這台主機上執行，開始時間不明。" in err.splitlines(), err
    finally:
        restart.kill()
    _end_lock_holders(container, [])
    in_host(container, "mv", "/root/setup.lock.away", old_lock)

    # 等回覆中的 verify 不擋住變更。
    set_behaviour(container, "reply-delay", "60")
    since = clock(container)
    verify = start_risu("verify", *host)
    try:
        deadline = time.monotonic() + 60
        while not any(e["event"] == "chat" and e["time"] > since for e in events(container, "llama-server")):
            assert verify.process.poll() is None and time.monotonic() < deadline, verify.output()
            time.sleep(0.2)
        code, out, err = risu("stop", *host)
        assert code == 0, out + err
    finally:
        verify.kill()
    clear_behaviour(container, "reply-delay")
    record = _record(container, "classic-stop")
    assert (record.get("operation"), record.get("earlier"), record.get("outcome")) == (
        "stop", "running", "completed",
    ), record

    # 執行 restart 的 Python 被 SIGTERM 結束：紀錄沒有結果。
    restart = _start_held(container, "llama-server", "/workspace/student-llm/run/llama.json", host, "restart")
    try:
        # 操作進行中就是結論：引擎這時回答不了，status 仍以 0 結束，也沒有第二個結論。
        left = workspace_state(container), service_pids(container)
        code, out, err = risu("status", *host)
        assert code == 0, out + err
        assert (workspace_state(container), service_pids(container)) == left
        assert [line.split("：")[0] for line in out.splitlines() if line.startswith(_CONCLUSIONS)] == ["操作進行中"], out
        assert "推論引擎沒有在監聽，所以沒有問它載入的模型。" in out.splitlines(), out
        (python,) = in_host(container, "sh", "-c", _RESTART_PYTHON).split()
        send_signal(container, int(python), "TERM")
        code, out, err = restart.wait(60)
    finally:
        restart.kill()
    assert code == 1, out + err
    _assert_unfinished(container, "classic-change", "restart", "stopped")

    _take_flock_away(container)
    code, out, err = risu("status", *host)
    assert code == 0, out + err
    assert f"無法判斷是否有操作進行中：這台主機{_NO_FLOCK}。" in out.splitlines(), out
    saved = "已保存的設定：引擎 llama.cpp，名稱 class-llm，模型 /models/local.gguf，context 8192，parallel 2"
    assert saved in out.splitlines(), out + err

    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    assert not listening_ports(container) & {ENGINE_PORT, GATEWAY_PORT}
    assert not pids_named(container, "llama-server")


# 持有鎖而父程序不是 bash 的 bash，就是執行操作的那一個（它的子 shell 不算）。
_OPERATION_BASH = """
for p in /proc/[0-9]*; do
    [ "$(cat $p/comm 2>/dev/null)" = bash ] || continue
    ls -l $p/fd 2>/dev/null | grep -q /workspace/risu/operation.lock || continue
    parent=$(sed -n 's/^PPid:[[:space:]]*//p' $p/status)
    [ "$(cat /proc/$parent/comm)" = bash ] || echo ${p#/proc/}
done
"""


# classic 的 restart 裡執行 manager.py 的 Python。
_RESTART_PYTHON = """
for p in /proc/[0-9]*; do
    case $(tr '\\0' ' ' < $p/cmdline 2>/dev/null) in *"/dev/stdin restart ") echo ${p#/proc/} ;; esac
done
"""


def _assert_unfinished(container: str, name: str, operation: str, earlier: str) -> None:
    """紀錄停在開始：沒有結束時間與結果。"""
    record = _record(container, name)
    assert (record.get("operation"), record.get("earlier")) == (operation, earlier), record
    assert "ended" not in record and "outcome" not in record, record


# T-0026 改成經 `status` 檢查。
def _record(container: str, name: str) -> dict[str, str]:
    text = in_host(container, "sh", "-c", 'cat "$1" 2>/dev/null || true', "sh", f"/workspace/risu/{name}").decode()
    return dict(line.split("=", 1) for line in text.splitlines())


def test_a_basalt_restart_goes_on_without_the_operator_and_is_recorded(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    # 收到 SIGTERM 的引擎多留幾秒，Operator 的程序在這期間被結束。
    set_behaviour(container, "linger", "8")
    code, out, err = risu("deploy", *host, "--engine", "basalt", "--model-path", "/models/local.basalt")
    assert code == 0, out + err

    def services() -> tuple[list[int], list[int]]:
        return pids_named(container, "basalt"), pids_named(container, "caddy*")

    engine, gateway = services()
    assert engine and gateway
    since, earliest = clock(container), date(container)
    restart = start_risu("restart", *host)
    try:
        deadline = time.monotonic() + 60
        while not any(e["event"] == "ending" and e["time"] > since for e in events(container, "basalt")):
            assert restart.process.poll() is None and time.monotonic() < deadline, restart.output()
            time.sleep(0.2)
    finally:
        restart.kill()
    # 連線確實在操作途中斷掉：紀錄還沒有結果。
    record = _record(container, "basalt-change")
    assert (record.get("operation"), "outcome" in record) == ("restart", False), record
    lock = in_host(container, "cat", "/workspace/risu/operation.lock").decode()
    assert lock.startswith(f"restart basalt {record['started']}"), lock
    clear_behaviour(container, "linger")

    deadline = time.monotonic() + 90
    while "操作進行中" in (answer := risu("status", *host))[1]:
        assert time.monotonic() < deadline, answer
        time.sleep(1)
    new_engine, new_gateway = services()
    assert new_engine and new_gateway, answer
    assert new_engine != engine and new_gateway != gateway
    code, out, err = risu("verify", *host)
    assert code == 0, out + err

    record = _record(container, "basalt-change")
    assert (record.get("operation"), record.get("earlier"), record.get("outcome")) == (
        "restart", "running", "completed",
    ), record
    assert earliest <= int(record["started"]) <= int(record["ended"]) <= date(container), record

    # 沒有做成的操作記為 failed。
    code, out, err = risu("switch", *host, "--engine", "basalt", "--model-path", "/models/missing.basalt")
    assert code == 1, out + err
    record = _record(container, "basalt-change")
    assert (record.get("operation"), record.get("earlier"), record.get("outcome")) == (
        "switch", "running", "failed",
    ), record

    # 讀不到服務程序的狀態時，紀錄寫 unknown，每個這樣的程序說一次。用讀環境與參數時失敗的 grep 造出這個情形。
    broken = 'case "$*" in */cmdline*|*/environ*) exit 2 ;; esac\nexec /usr/bin/grep "$@"'
    install(container, "/usr/local/bin/grep", broken)
    engine, gateway = services()
    # status 以 1 結束，仍列出保存的模型路徑：空間不足的訊息請人到這裡看。
    code, out, err = risu("status", *host)
    assert (code, out.splitlines()) == (1, ["無法判斷狀態：查不出服務是否正在執行。", _BASALT_SAVED]), out + err
    # 原因寫在 stderr；status 遇到第一個讀不到的程序就回答，所以只點名一個。
    (why,) = [line for line in err.splitlines() if "讀不到程序" in line]
    assert why in [f"[ERROR] 讀不到程序 {pid} 的狀態；服務可能仍在執行，紀錄已保留。" for pid in engine + gateway], err
    code, out, err = risu("stop", *host)
    in_host(container, "rm", "/usr/local/bin/grep")
    assert code == 1, out + err
    assert sorted(line for line in err.splitlines() if "讀不到程序" in line) == sorted(
        f"[ERROR] 讀不到程序 {pid} 的狀態；服務可能仍在執行，紀錄已保留。" for pid in engine + gateway
    ), err
    record = _record(container, "basalt-stop")
    assert (record.get("operation"), record.get("earlier"), record.get("outcome")) == ("stop", "unknown", "failed"), record

    # 主機沒有系統 python3 時，status、verify、key、restart 照常成功，stop 照常完成並留下紀錄。
    python = in_host(container, "sh", "-c", 'command -v python3').decode().strip()
    in_host(container, "mv", python, "/root/python3.away")
    try:
        # status 與 verify 不改任何檔案與程序。
        left = workspace_state(container), service_pids(container)
        code, out, err = risu("status", *host)
        assert code == 0, out + err
        assert "正在執行：程序、模型與 Key 的檢查都通過。" in out.splitlines(), out + err
        assert (workspace_state(container), service_pids(container)) == left
        code, out, err = risu("verify", *host)
        assert code == 0, out + err
        assert (workspace_state(container), service_pids(container)) == left
        code, key, err = risu("key", *host)
        assert code == 0 and key.strip(), err
        # restart 記下模型檔現在的大小與修改時間：之後被拒絕的 deploy 不說它和載入時不同，時間再改才說。
        def model_changed() -> bool:
            told = refused_unchanged(container, host, "deploy", "--engine", "basalt", "--name", "other")
            return any("大小或修改時間" in line for line in told)

        in_host(container, "touch", "-d", "2001-02-03 04:05:06", "/models/local.basalt")
        code, out, err = risu("restart", *host)
        assert code == 0, out + err
        assert not model_changed()
        in_host(container, "touch", "-d", "2002-02-03 04:05:06", "/models/local.basalt")
        assert model_changed()

        # 再沒有 grep：無法判斷另一個家族的服務。只回答的指令照樣回答，要啟動服務的停下。
        grep = in_host(container, "sh", "-c", 'command -v grep').decode().strip()
        in_host(container, "mv", grep, "/root/grep.away")
        try:
            code, out, err = risu("key", *host)
            assert (code, out) == (0, key), (out, err)
            assert "無法判斷 llama.cpp／vLLM 的服務是否正在執行。" in err.splitlines(), err
            running = services()
            reason = "[ERROR] 不能執行 grep（exit 127），無法判斷服務是否仍在執行；紀錄已保留。"
            for options in ([], ["--engine", "basalt"]):
                code, out, err = risu("restart", *host, *options)
                assert code == 1, (options, out, err)
                assert reason in err.splitlines(), (options, out, err)
                assert services() == running, options
            # 沒有哪個家族確定有部署時說原因，不說沒有部署。
            saved = "/workspace/basalt-llm/risu.env"
            in_host(container, "mv", saved, "/root/risu.env")
            try:
                code, out, err = risu("status", *host)
            finally:
                in_host(container, "mv", "/root/risu.env", saved)
            assert (code, out) == (1, ""), (out, err)
            assert reason in err.splitlines(), err
            assert "尚未完成首次部署" not in err, err
        finally:
            in_host(container, "mv", "/root/grep.away", grep)

        # 一個家族只剩服務程序、另一個無法判斷時也是說原因。用只在找 llama.cpp／vLLM 的服務時失敗的 grep 造出這個情形。
        broken = 'case "$*" in *RISU_SERVICE=classic*) exit 3 ;; esac\nexec /usr/bin/grep "$@"'
        install(container, "/usr/local/bin/grep", broken)
        in_host(container, "mv", saved, "/root/risu.env")
        try:
            code, out, err = risu("status", *host)
        finally:
            in_host(container, "mv", "/root/risu.env", saved)
            in_host(container, "rm", "/usr/local/bin/grep")
        assert (code, out) == (1, ""), (out, err)
        assert "[ERROR] 不能執行 grep（exit 3），無法判斷服務是否仍在執行；紀錄已保留。" in err.splitlines(), err
        assert "尚未完成首次部署" not in err, err
        code, out, err = risu("stop", *host)
    finally:
        in_host(container, "mv", "/root/python3.away", python)
    assert code == 0, out + err
    record = _record(container, "basalt-stop")
    assert (record.get("operation"), record.get("earlier"), record.get("outcome")) == (
        "stop", "running", "completed",
    ), record

    # 保存的設定與程序紀錄不見、也沒有系統 python3：殘留的服務照樣停得掉。
    # 主機的環境檔帶著家族標記，stop 自己的程序也帶著它，不算在服務裡。
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    away = """cd /workspace/basalt-llm && mv risu.env run/*.pid /root/ && mv "$1" /root/python3.away &&
        echo RISU_SERVICE=basalt >> /etc/environment"""
    back = """mv /root/risu.env /workspace/basalt-llm/ && mv /root/python3.away "$1" &&
        sed -i '/^RISU_SERVICE=basalt$/d' /etc/environment"""
    in_host(container, "sh", "-c", away, "sh", python)
    try:
        code, out, err = risu("stop", *host)
    finally:
        in_host(container, "sh", "-c", back, "sh", python)
    assert code == 0, out + err
    assert services() == ([], [])
    assert not {ENGINE_PORT, GATEWAY_PORT} & listening_ports(container)
    record = _record(container, "basalt-stop")
    assert (record.get("operation"), record.get("earlier"), record.get("outcome")) == (
        "stop", "none", "completed",
    ), record

    # 執行操作的 Bash 被 SIGTERM 結束：紀錄沒有結果。
    restart = _start_held(container, "basalt", "/workspace/basalt-llm/run/basalt.pid", host, "restart")
    try:
        (bash,) = in_host(container, "sh", "-c", _OPERATION_BASH).split()
        send_signal(container, int(bash), "TERM")
        code, out, err = restart.wait(60)
    finally:
        restart.kill()
    assert code == 1, out + err
    _assert_unfinished(container, "basalt-change", "restart", "stopped")
