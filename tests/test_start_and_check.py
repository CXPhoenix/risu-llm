"""啟動服務的順序與首次 deploy：引擎的檢查通過才開 Gateway，沒有通過就停止全部。"""

import json
import subprocess
import time
from contextlib import contextmanager

from deploy_host import HUB_ENDPOINT
from probes import (
    ENGINE_PORT, GATEWAY_PORT, clear_behaviour, clock, events, in_host, install, listening_ports, loaded_model, pids_named,
    send_signal, set_behaviour, shows_no_key, wait_for_download, wait_until_gone,
)
from risu_cli import command_text, command_words, risu, start_risu, ssh_options
from stand_ins import models

from risu.deploy import runnable_script

_APP = "/workspace/student-llm"
_SETTINGS = f"{_APP}/config.json"
_KEY = f"{_APP}/secrets/api-key.txt"
_CADDY_ARCHIVE = f"{_APP}/cache/caddy_2.11.9_linux_amd64.tar.gz"
_LIMITS = {
    "RISU_LOAD_LIMIT_SECONDS": "15", "RISU_ANSWER_LIMIT_SECONDS": "5",
    "RISU_ENGINE_GRACE_SECONDS": "5", "RISU_GATEWAY_GRACE_SECONDS": "5",
    "HF_HUB_DOWNLOAD_TIMEOUT": "60",  # 測試把下載停住時，下載端要等得下去。
}
_EMPTY_REPLY = json.dumps({"choices": [{"message": {"content": ""}}]})
_STOPPING = "先停止之前留下的服務；部署完成之前沒有服務。"
_SWITCHING = "模型與 Gateway 預檢已完成；現在切換服務，進行中的請求會中斷。"
_DEPLOY_AGAIN = "排除原因後，再執行一次同樣的 risu deploy。"
_RELOAD = "要重新啟動推論引擎，而它需要的檔案和載入時不同，或不在。"
_UNTOUCHED = "這次的 restart 沒有執行，主機上沒有任何變更。"
_RESTART_STOPPED = "重新啟動沒有成功；已停止全部服務，設定與 API Key 保留。"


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


def _assert_no_services(container: str) -> None:
    """沒有引擎與 Gateway，兩個 port 都沒有監聽。"""
    assert pids_named(container, "llama-server") == pids_named(container, "caddy*") == []
    assert not {ENGINE_PORT, GATEWAY_PORT} & listening_ports(container)


def _assert_all_stopped(container: str) -> None:
    """沒有服務，也沒有保存的設定。"""
    _assert_no_services(container)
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


@contextmanager
def _wrapped_caddy(container: str, wrapper: str):
    """快取的 Caddy 壓縮檔換成包裝腳本：先執行 wrapper（sh），再 exec 真的 Caddy。離開時放回原本的壓縮檔與環境。

    之後的 RISU 指令解開的就是它。真的 Caddy 的檔名以 caddy 開頭，RISU 仍認得它是 Gateway。
    """
    replace = (
        'set -e; cp "$1" /root/caddy.tar.gz; cp /etc/environment /root/environment.kept; mkdir -p /root/wrapped; '
        'tar -xzOf "$1" caddy > /root/caddy-real; chmod 700 /root/caddy-real; '
        '{ echo "#!/bin/sh"; cat; echo \'exec /root/caddy-real "$@"\'; } > /root/wrapped/caddy; '
        'chmod 700 /root/wrapped/caddy; tar -czf "$1" -C /root/wrapped caddy; '
        'echo "CADDY_SHA256_AMD64=$(sha256sum "$1" | cut -c1-64)" >> /etc/environment'
    )
    in_host(container, "sh", "-c", replace, "sh", _CADDY_ARCHIVE, input=f"{wrapper}\n".encode())
    try:
        yield
    finally:
        restore = 'cp /root/caddy.tar.gz "$1" && cat /root/environment.kept > /etc/environment'
        in_host(container, "sh", "-c", restore, "sh", _CADDY_ARCHIVE)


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
    assert _DEPLOY_AGAIN in err.splitlines(), out + err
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
    assert "看現在的狀態：risu status" in err.splitlines(), err
    assert [e for e in events(name, "hub") if e["time"] > since] == [], err
    assert [e for e in events(name, "llama-server") if e["event"] == "started" and e["time"] > since] == [], err


def _older_model(container: str, key: str) -> str:
    """載入中的模型路徑；它的內容要是下載站舊版的。"""
    path = loaded_model(container, "llama.cpp", key)[1]
    assert in_host(container, "cat", path) == models.REPOS["risu-test/llama"][models.OLDER]["model.gguf"]
    return path


def test_restart_checks_the_saved_deployment_before_it_stops_anything(new_host, client_key, v010_deployment):
    machine = new_host(environment=_LIMITS)
    name, host = machine.container, ssh_options(machine, client_key)
    v010_deployment(machine, "llama.cpp")
    key_file = in_host(name, "cat", _KEY)
    key = key_file.decode().strip()

    # v0.1.0 的部署，第一個指令就是 restart：Key 不換，載入的仍是當時的版本。
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    assert _SWITCHING in err.splitlines(), out + err
    assert in_host(name, "cat", _KEY) == key_file
    _older_model(name, key)

    def command(word: str, *options: str) -> str:
        return command_text(["risu", *command_words(machine, client_key, word, *options)])

    def saved_files() -> list[bytes]:
        return [in_host(name, "cat", path) for path in (_SETTINGS, _KEY)]

    # 啟動之後模型清單回 500：停止全部，不再試一次；設定與 Key 不變。
    kept = saved_files()
    set_behaviour(name, "models-status", "500")
    since = clock(name)
    code, out, err = risu("restart", *host)
    clear_behaviour(name, "models-status")
    lines = err.splitlines()
    assert code == 1, out + err
    assert "[ERROR] 模型檢查沒有通過。" in lines and _RESTART_STOPPED in lines, out + err
    assert lines[-1] == f"重新啟動：{command('restart')}", out + err
    _assert_no_services(name)
    started = [e for e in events(name, "llama-server") if e["event"] == "started" and e["time"] > since]
    assert len(started) == 1, started
    assert saved_files() == kept
    assert shows_no_key(out + err, key), out + err

    # 只剩 Gateway，執行中換過另一個模型、保存的設定放回原來的：載入的是保存的模型。
    # Gateway 沒有程序紀錄：有沒有服務在執行由程序判斷。
    settings = in_host(name, "cat", _SETTINGS)
    code, out, err = risu("switch", *host, "--model-path", "/models/local.gguf")
    assert code == 0, out + err
    in_host(name, "sh", "-c", 'cat > "$1"', "sh", _SETTINGS, input=settings)
    (engine,) = pids_named(name, "llama-server")
    send_signal(name, engine, "KILL")
    wait_until_gone(name, engine)
    in_host(name, "rm", f"{_APP}/run/caddy.json")
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    assert _SWITCHING in err.splitlines(), out + err
    _older_model(name, key)

    def saved_state() -> list[bytes]:
        """設定與 Key 的內容，加上設定檔有沒有重寫過。"""
        return [*saved_files(), in_host(name, "stat", "-c", "%i %y", _SETTINGS)]

    # 只有回覆沒過：服務留著，不寫設定。
    kept = saved_state()
    set_behaviour(name, "reply-text", _EMPTY_REPLY)
    code, out, err = risu("restart", *host)
    clear_behaviour(name, "reply-text")
    lines = err.splitlines()
    assert code == 1, out + err
    assert "回覆檢查沒有通過：模型的回覆是空的。" in lines, out + err
    assert "服務已重新啟動並留著執行，但沒有得到可用的回覆。" in lines, out + err
    assert lines[-1] == f"再確認一次：{command('verify')}", out + err
    assert len(pids_named(name, "llama-server")) == len(pids_named(name, "caddy*")) == 1, out + err
    assert {ENGINE_PORT, GATEWAY_PORT} <= listening_ports(name)
    assert saved_state() == kept
    assert shows_no_key(out + err, key), out + err

    # 回覆檢查途中引擎結束：不是「只有回覆沒過」，全部停止，Gateway 沒有啟動。
    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    gateway_log = in_host(name, "cat", f"{_APP}/logs/caddy.log")
    set_behaviour(name, "reply-delay", "held")
    since = clock(name)
    run = start_risu("restart", *host)
    try:
        _wait_for_event(name, "llama-server", "chat", since, run)
        (engine,) = pids_named(name, "llama-server")
        send_signal(name, engine, "KILL")
        code, out, err = run.wait()
    finally:
        run.kill()
    clear_behaviour(name, "reply-delay")
    lines = err.splitlines()
    assert code == 1, out + err
    assert "程序檢查沒有通過：推論引擎沒有在執行。" in lines and _RESTART_STOPPED in lines, out + err
    assert _SWITCHING not in lines, out + err
    assert lines[-1] == f"重新啟動：{command('restart')}", out + err
    _assert_no_services(name)
    assert in_host(name, "cat", f"{_APP}/logs/caddy.log") == gateway_log

    def last_change() -> tuple[str, str]:
        """主機上最後一次操作的紀錄：操作與結果。"""
        lines = in_host(name, "cat", "/workspace/risu/classic-change").decode().splitlines()
        record = dict(line.split("=", 1) for line in lines)
        return record["operation"], record.get("outcome")

    def services() -> list[list[int]]:
        return [pids_named(name, "llama-server"), pids_named(name, "caddy*")]

    # 保存的模型檔換過而服務在執行（沒有程序紀錄）：停止任何服務之前就拒絕。
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    model = json.loads(in_host(name, "cat", _SETTINGS))["path"]
    change = 'rm "$1"/run/*.json && touch -r "$2" /root/model.time && touch -d "2001-02-03 04:05:06" "$2"'
    in_host(name, "sh", "-c", change, "sh", _APP, model)
    running = services()
    chosen = ("--engine", "llama.cpp")
    saved_model = ("--repo", "risu-test/llama", "--file", "model.gguf", "--revision", models.OLDER)
    reload = f"重新載入模型：{command('switch', *chosen, *saved_model)}"
    code, out, err = risu("restart", *host)
    assert code == 1, out + err
    assert err.splitlines() == [
        _RELOAD,
        "已保存的模型檔，大小或修改時間和載入時不同。",
        f"先停止服務：{command('stop', *chosen)}",
        reload,
        _UNTOUCHED,
    ], out + err
    assert services() == running
    assert last_change() == ("restart", "failed")
    in_host(name, "touch", "-r", "/root/model.time", model)

    # Key 檔不能用而停下的指令也留下紀錄。
    key_bytes = in_host(name, "cat", _KEY)
    in_host(name, "sh", "-c", 'printf "two\\nlines\\n" > "$1"', "sh", _KEY)
    code, out, err = risu("switch", *host, "--model-path", "/models/local.gguf")
    assert code == 1 and "API Key 檔的內容不能用" in err, out + err
    assert services() == running
    assert last_change() == ("switch", "failed")
    in_host(name, "sh", "-c", 'cat > "$1"', "sh", _KEY, input=key_bytes)

    # 保存的執行檔列不出 GPU、或執行不起來：停止任何服務之前就停下。
    server, kept_server = json.loads(in_host(name, "cat", _SETTINGS))["binary"], "/root/llama-server.kept"
    in_host(name, "cp", "-p", server, kept_server)
    install(name, server, f'case "$1" in --list-devices) exit 1 ;; esac\nexec {kept_server} "$@"')
    code, out, err = risu("restart", *host)
    assert code == 1, out + err
    assert "[ERROR] llama.cpp 未列出 CUDA GPU，請檢查 GPU 驅動、CUDA build 與 logs/llama-devices.txt。" in err.splitlines(), err
    assert services() == running
    install(name, server, f'case "$1" in --help) exit 1 ;; esac\nexec {kept_server} "$@"')
    code, out, err = risu("restart", *host)
    gone = "已保存的推論引擎程式不在或不能執行，switch 會使用現在安裝的那一個。"
    prepare = f"沒有安裝的話先執行：{command('prepare', *chosen)}"
    assert code == 1, out + err
    assert err.splitlines() == [_RELOAD, gone, prepare, f"先停止服務：{command('stop', *chosen)}", reload, _UNTOUCHED], err
    assert services() == running
    in_host(name, "cp", "-p", kept_server, server)

    # 已停止、保存的執行檔不在而 PATH 裡有另一個：不改用它，什麼都不啟動。
    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    other, away = "/usr/local/sbin/llama-server", "/root/llama-server.away"
    in_host(name, "sh", "-c", 'cp -p "$1" "$2" && mv "$1" "$3"', "sh", server, other, away)
    since = clock(name)
    code, out, err = risu("restart", *host)
    assert code == 1, out + err
    assert err.splitlines() == [_RELOAD, gone, prepare, reload, _UNTOUCHED], out + err
    assert services() == [[], []]
    assert [e for e in events(name, "llama-server") if e["event"] == "started" and e["time"] > since] == []
    in_host(name, "sh", "-c", 'mv "$1" "$2" && rm "$3"', "sh", away, server, other)
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    assert _SWITCHING not in err.splitlines(), out + err

    # Gateway 組態驗證不過：停止任何服務之前就停下。
    running = services()
    with _wrapped_caddy(name, '[ "$1" != validate ] || exit 1'):
        code, out, err = risu("restart", *host)
    assert code == 1, out + err
    invalid = "[ERROR] Gateway 設定驗證失敗，這一步沒有停止或啟動服務，詳見私有 logs/gateway-config-test.log。"
    assert invalid in err.splitlines(), out + err
    assert services() == running
