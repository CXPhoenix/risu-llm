"""一台 Remote Host 同一時間只執行一個操作：真的 risu、sshd 與 Caddy，引擎是替身。"""

import re
import time
from datetime import datetime

import v010
from probes import clear_behaviour, clock, events, in_host, pids_named, set_behaviour
from risu_cli import risu, start_risu, ssh_options

_CLASSIC_LABEL = "llama.cpp／vLLM"
_TIME = r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"


def _date(container: str) -> int:
    return int(in_host(container, "date", "+%s"))


def _start_held(container: str, stand_in: str, record: str, host: list[str], command: str, *options: str):
    """開始一個停在等引擎監聽的操作：替身記下 started、它的 PID 也寫進紀錄檔之後才回傳。"""
    set_behaviour(container, "never-listen")
    in_host(container, "touch", f"/opt/risu-test/log/{stand_in}.jsonl")
    since = clock(container)
    run = start_risu(command, *host, *options)
    try:
        deadline = time.monotonic() + 90
        while not (
            any(e["event"] == "started" and e["time"] > since for e in events(container, stand_in))
            and in_host(container, "sh", "-c", 'if [ -s "$1" ]; then echo yes; fi', "sh", record)
        ):
            assert run.process.poll() is None and time.monotonic() < deadline, run.output()
            time.sleep(0.2)
    except BaseException:
        run.kill()
        raise
    return run


def _files(container: str, *left_out: str) -> str:
    """/workspace 底下每個檔案的雜湊；logs 資料夾裡的與 left_out 不算。"""
    find = "find /workspace -name logs -prune -o -type f -exec sha256sum {} + | sort -k 2"
    lines = in_host(container, "sh", "-c", find).decode().splitlines()
    return "\n".join(line for line in lines if line.split(maxsplit=1)[1] not in left_out)


def _assert_started_between(shown: str, earliest: int, latest: int) -> None:
    """shown 是這台電腦時區的時間，落在容器的兩次 date 之間（容許 1 秒的捨去）。"""
    started = datetime.strptime(shown, "%Y-%m-%d %H:%M:%S").timestamp()
    assert earliest - 1 <= started <= latest + 1, (shown, earliest, latest)


def _refused(container: str, host: list[str], operation: str, earliest: int, command: str, *options: str) -> None:
    """command 因為 operation 正在執行而被拒絕。"""
    code, out, err = risu(command, *host, *options)

    assert (code, out) == (1, ""), (command, out, err)
    lines = "\n".join(err.splitlines())
    named = re.search(rf"^risu {re.escape(operation)}正在這台主機上執行，開始時間 {_TIME}。$", lines, re.MULTILINE)
    assert named, (command, err)
    _assert_started_between(named[1], earliest, _date(container))
    assert f"這次的 {command} 沒有執行，主機上沒有任何變更。" in err.splitlines(), (command, err)


def test_a_first_deploy_in_progress_keeps_other_operations_out(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    model = ["--model-path", "/models/local.gguf"]
    earliest = _date(container)
    deploy = _start_held(
        container, "llama-server", "/workspace/student-llm/run/llama.json", host, "deploy", *model
    )
    try:
        files, services = _files(container), pids_named(container, "llama-server")
        assert "/workspace/student-llm/secrets/engine-api-key.txt" in files and services

        def refused(command: str, *options: str) -> None:
            _refused(container, host, f"deploy（{_CLASSIC_LABEL}）", earliest, command, *options)

        refused("deploy", *model)
        refused("deploy", "--engine", "basalt", "--model-path", "/models/local.basalt")
        refused("switch", *model)
        refused("restart")
        refused("verify")
        refused("key")
        refused("stop")

        code, out, err = risu("status", *host)
        assert code == 0, out + err
        named = re.search(
            rf"^操作進行中：deploy（{_CLASSIC_LABEL}），開始時間 {_TIME}$", "\n".join(out.splitlines()), re.MULTILINE
        )
        assert named, out + err
        _assert_started_between(named[1], earliest, _date(container))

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

        assert (_files(container), pids_named(container, "llama-server")) == (files, services)

        # v0.1.0 的 deploy 也被擋下；它只放上自己固定路徑的那支腳本。
        # 進行中的 deploy 啟動引擎時已經讀過行為檔，清掉之後它仍停在原處。
        clear_behaviour(container, "never-listen")
        output = v010.refused_deploy(
            machine, client_key, "llama.cpp", {"MODEL_SOURCE": "local", "LOCAL_MODEL_PATH": "/models/local.gguf"}
        )
        assert "另一份安裝程式正在執行。" in output, output
        uploaded = "/workspace/risu/deploy_student_llama.sh"
        assert (_files(container, uploaded), pids_named(container, "llama-server")) == (files, services)
    finally:
        deploy.kill()
