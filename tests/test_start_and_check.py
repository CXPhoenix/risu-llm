"""啟動服務的順序與首次 deploy：引擎的檢查通過才開 Gateway，沒有通過就停止全部。"""

import json
import subprocess
import time

from deploy_host import HUB_ENDPOINT
from probes import (
    ENGINE_PORT, GATEWAY_PORT, clear_behaviour, clock, events, in_host, listening_ports, loaded_model, pids_named,
    send_signal, set_behaviour, shows_no_key, wait_for_download,
)
from risu_cli import risu, start_risu, ssh_options
from stand_ins import models

from risu.deploy import runnable_script

_APP = "/workspace/student-llm"
_SETTINGS = f"{_APP}/config.json"
_KEY = f"{_APP}/secrets/api-key.txt"
_LIMITS = {
    "RISU_LOAD_LIMIT_SECONDS": "15", "RISU_ANSWER_LIMIT_SECONDS": "5",
    "RISU_ENGINE_GRACE_SECONDS": "5", "RISU_GATEWAY_GRACE_SECONDS": "5",
    "HF_HUB_DOWNLOAD_TIMEOUT": "60",  # 測試把下載停住時，下載端要等得下去。
}
_EMPTY_REPLY = json.dumps({"choices": [{"message": {"content": ""}}]})
_STOPPING = "先停止之前留下的服務；部署完成之前沒有服務。"


def _wait_for_event(container: str, stand_in: str, event: str, since: float, run) -> float:
    """等到替身在 since 之後記下 event，回傳那個時間。"""
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            found = [e["time"] for e in events(container, stand_in) if e["event"] == event and e["time"] > since]
        except subprocess.CalledProcessError:
            found = []  # 第一個事件之前沒有這個檔。
        if found:
            return found[0]
        assert run.process.poll() is None, run.output()
        time.sleep(0.2)
    raise AssertionError(run.output())


def _assert_all_stopped(container: str) -> None:
    """沒有引擎與 Gateway，兩個 port 都沒有監聽，沒有保存的設定。"""
    assert pids_named(container, "llama-server") == pids_named(container, "caddy*") == []
    assert not {ENGINE_PORT, GATEWAY_PORT} & listening_ports(container)
    in_host(container, "test", "!", "-e", _SETTINGS)


def _leave_services_behind(container: str) -> list[list[int]]:
    """保存的設定與程序紀錄移走，服務留著；回傳引擎與 Gateway 的 PID。"""
    move = 'mkdir -p /root/away && cd "$1" && mv -f config.json run/*.json /root/away/'
    in_host(container, "sh", "-c", move, "sh", _APP)
    services = [pids_named(container, "llama-server"), pids_named(container, "caddy*")]
    assert all(services), services
    return services


def _deploy_script(container: str, before: str) -> tuple[int, str]:
    """在容器裡直接執行部署腳本的首次 deploy；before 是放在腳本前面的 Bash。回傳 exit status 與 stderr。"""
    environment = {
        "HF_ENDPOINT": HUB_ENDPOINT, **_LIMITS,
        "MODEL_SOURCE": "huggingface", "MODEL_REPO": "risu-test/llama", "MODEL_FILE": "model.gguf",
    }
    options = [word for name, value in environment.items() for word in ("-e", f"{name}={value}")]
    run = subprocess.run(
        ["docker", "exec", "-i", *options, container, "bash", "-s", "deploy"],
        input=(before + runnable_script("deploy_student_llama.sh")).encode(), capture_output=True, timeout=90,
    )
    return run.returncode, run.stderr.decode()


def test_first_deployment_opens_the_gateway_only_after_the_engine_passed(new_host, client_key):
    machine = new_host(environment=_LIMITS)
    name, host = machine.container, ssh_options(machine, client_key)
    downloaded = ("deploy", *host, "--repo", "risu-test/llama", "--file", "model.gguf")

    # 回覆檢查期間 Gateway 還沒有啟動；空的回覆不算通過。
    set_behaviour(name, "reply-delay", "held")
    run = start_risu(*downloaded)
    try:
        _wait_for_event(name, "llama-server", "chat", 0, run)
        assert GATEWAY_PORT not in listening_ports(name)
        set_behaviour(name, "reply-text", _EMPTY_REPLY)
        clear_behaviour(name, "reply-delay")
        code, out, err = run.wait()
    finally:
        run.kill()
    clear_behaviour(name, "reply-text")
    key = in_host(name, "cat", _KEY).decode().strip()
    assert code == 1, out + err
    assert "回覆檢查沒有通過：模型的回覆是空的。" in err.splitlines(), out + err
    _assert_all_stopped(name)
    assert shows_no_key(out + err, key), out + err

    # 模型檢查沒有回應：同樣停止全部，模型檔不重抓。
    set_behaviour(name, "models-delay", "held")
    since = clock(name)
    code, out, err = risu(*downloaded)
    clear_behaviour(name, "models-delay")
    assert code == 1, out + err
    assert "模型檢查沒有通過：推論引擎沒有回答模型的查詢。" in err.splitlines(), out + err
    _assert_all_stopped(name)
    fetched = [e for e in events(name, "hub") if e["event"] == "file" and e["method"] == "GET" and e["time"] > since]
    assert fetched == [], fetched
    assert shows_no_key(out + err, key), out + err

    # 引擎接受連線但一直不回應：等回應的時間算在載入限制內。
    set_behaviour(name, "loading", "silent")
    since = clock(name)
    run = start_risu(*downloaded)
    try:
        listening = _wait_for_event(name, "llama-server", "listening", since, run)
        code, out, err = run.wait(90)
    finally:
        run.kill()
    elapsed = clock(name) - listening
    clear_behaviour(name, "loading")
    assert code == 1, out + err
    assert "llama 就緒檢查逾時（15s）" in err, out + err
    assert 15 - 2 <= elapsed <= 15 + 15, elapsed
    _assert_all_stopped(name)
    in_host(name, "test", "-s", _KEY)
    assert in_host(name, "find", "/workspace/models", "-name", "model.gguf", "-size", "+0")

    # 檢查途中設定檔的位置變得不能寫：停止全部。
    set_behaviour(name, "reply-delay", "held")
    since = clock(name)
    run = start_risu(*downloaded)
    try:
        _wait_for_event(name, "llama-server", "chat", since, run)
        in_host(name, "sh", "-c", 'mkdir "$1" && : > "$1/content"', "sh", _SETTINGS)
        clear_behaviour(name, "reply-delay")
        code, out, err = run.wait()
    finally:
        run.kill()
    assert code == 1, out + err
    assert "Is a directory" in err and _SETTINGS in err, out + err
    in_host(name, "rm", "-r", _SETTINGS)
    _assert_all_stopped(name)

    # 換另一個模型；引擎先回 503（載入中），之後就緒。
    set_behaviour(name, "loading", "503")
    since = clock(name)
    run = start_risu("deploy", *host, "--model-path", "/models/local.gguf")
    try:
        _wait_for_event(name, "llama-server", "health", since, run)
        clear_behaviour(name, "loading")
        code, out, err = run.wait()
    finally:
        run.kill()
    assert code == 0, out + err
    assert loaded_model(name, "llama.cpp", key) == ("class-llm", "/models/local.gguf")

    # 之前留下的服務（沒有設定，也沒有程序紀錄）：下載之前就停掉，並且說明。
    _leave_services_behind(name)
    set_behaviour(name, "hold-transfer", "1")
    since = clock(name)
    older = (*downloaded, "--revision", models.OLDER)
    run = start_risu(*older)
    try:
        wait_for_download(name, since, run)
        _assert_all_stopped(name)
        assert _STOPPING in run.output()[1].splitlines(), run.output()
        clear_behaviour(name, "hold-transfer")
        code, out, err = run.wait()
    finally:
        run.kill()
    assert code == 0, out + err

    # 指定的模型檔不存在：停止任何服務之前就拒絕。
    running = _leave_services_behind(name)
    code, out, err = risu("deploy", *host, "--model-path", "/models/nothing.gguf")
    assert code == 1, out + err
    assert "[ERROR] 讀不到模型 /models/nothing.gguf；請確認伺服器的路徑、掛載與檔案權限。" in err.splitlines(), out + err
    assert [pids_named(name, "llama-server"), pids_named(name, "caddy*")] == running, out + err
    assert _STOPPING not in err, out + err

    # 停不掉的舊服務：指名那個程序，不下載也不啟動。
    (engine,) = running[0]
    since = clock(name)
    send_signal(name, engine, "STOP")
    # 對這個引擎的 SIGKILL 沒有作用；其他訊號照常。
    code, err = _deploy_script(name, f'kill() {{ [[ "$1 ${{2-}}" == "-KILL {engine}" ]] || builtin kill "$@"; }}\n')
    assert code == 1, err
    assert f"[ERROR] 強制結束後 10 秒仍在執行：llama-server（PID {engine}）。" in err.splitlines(), err
    assert [e for e in events(name, "hub") if e["time"] > since] == [], err
    assert [e for e in events(name, "llama-server") if e["event"] == "started" and e["time"] > since] == [], err
