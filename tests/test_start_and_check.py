"""首次 deploy 與 restart：引擎的檢查通過才開 Gateway；restart 先確認保存的部署；失敗就停止全部，什麼都不再啟動；
restart 只有回覆沒過時服務留著。
"""

import json
import subprocess
import time
from contextlib import contextmanager

from deploy_host import HUB_ENDPOINT
from probes import (
    ENGINE_PORT, GATEWAY_PORT, clear_behaviour, clock, events, gateway_status, in_host, install, listening_ports,
    loaded_model, pids_named, replace_gateway, send_signal, set_behaviour, shows_no_key, wait_for_download,
    wait_until_gone,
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
_DEPLOY_AGAIN = "排除原因後，再執行一次 risu deploy。"
_RELOAD = "要重新啟動推論引擎，而它需要的檔案和載入時不同，或不在。"
_UNTOUCHED = "這次的 restart 沒有執行，主機上沒有任何變更。"
_RESTART_STOPPED = "重新啟動沒有成功；已停止全部服務，設定與 API Key 保留。"
_OPEN_GATEWAY = "Key 檢查沒有通過：Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。"
_OPEN_CADDYFILE = "{\n\tadmin off\n}\nhttp://:18081 {\n\trespond 200\n}\n"  # 不檢查 Key，任何請求都回 200。
_OPEN_STOPPED = "已停止全部服務，設定與 API Key 保留。"
_OPEN_LEFT = "服務沒有全部停止，可能仍在執行。設定與 API Key 保留。"
# 放在 /usr/local/bin/bash：停止服務的呼叫（bash -p -c <程式> risu <類>…）每次取走 /root/unkillable 的一行，
# 那一次對那個 PID 的 SIGKILL 沒有作用。其他呼叫原樣交給 /usr/bin/bash。
_UNKILLABLE_BASH = r'''#!/usr/bin/bash
rounds=/root/unkillable
if [[ "${1-} ${2-}" == "-p -c" && "${3-}" == *'end_services classic "$@"'* && -s $rounds ]]; then
  read -r pid < $rounds
  sed -i 1d $rounds
  ignore="kill() { [[ \"\$1 \${2-}\" == \"-KILL $pid\" ]] || builtin kill \"\$@\"; }"
  set -- -p -c "$ignore"$'\n'"$3" "${@:4}"
fi
exec /usr/bin/bash "$@"
'''


def _append_to_engine_log(container: str, line: str) -> None:
    """引擎替身不寫日誌：由測試把一行附加到它的日誌。"""
    in_host(container, "sh", "-c", 'echo "$1" >> "$2"', "sh", line, f"{_APP}/logs/llama.log")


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


def _started(container: str, since: float) -> list[dict]:
    """since 之後啟動過的引擎。"""
    return [e for e in events(container, "llama-server") if e["event"] == "started" and e["time"] > since]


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


def _caddy_serving(port: int) -> str:
    """給 _wrapped_caddy 的 wrapper：Gateway 改在 port 上監聽，不檢查 Key，任何請求都回 200。"""
    return f"""[ "$1" != run ] || {{
    printf '{{\\n\\tadmin off\\n}}\\nhttp://:{port} {{\\n\\trespond 200\\n}}\\n' > /root/open.Caddyfile
    set -- run --config /root/open.Caddyfile --adapter caddyfile
}}"""


@contextmanager
def _outlives_one_stop(container: str, pid: int):
    """pid 暫停著，下一次停止服務結束不了它，再下一次可以。離開時移除包裝，讓它結束。"""
    wrap = 'cat > /usr/local/bin/bash && chmod 755 /usr/local/bin/bash && echo "$1" > /root/unkillable'
    try:
        send_signal(container, pid, "STOP")
        in_host(container, "sh", "-c", wrap, "sh", str(pid), input=_UNKILLABLE_BASH.encode())
        yield
    finally:
        in_host(container, "rm", "-f", "/usr/local/bin/bash")
        send_signal(container, pid, "CONT")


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
        _append_to_engine_log(name, "printed-while-the-engine-is-still-running")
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
    assert "這次啟動的日誌" not in out + err, out + err  # 引擎沒有自己退出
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

    # 要下載，而主機自己的 token 中間有空白（這裡是不換行空白）：同樣在停止任何服務之前拒絕，不顯示它。
    add = 'cp /etc/environment /root/environment.own && echo "HF_TOKEN=hf_madeup\u00a0blank" >> /etc/environment'
    in_host(name, "sh", "-c", add)
    code, out, err = risu(*downloaded)
    in_host(name, "sh", "-c", "cat /root/environment.own > /etc/environment")
    assert code == 1, out + err
    assert "Hugging Face token 含有空白或控制字元，請重新設定。" in err and "hf_madeup" not in out + err, out + err
    assert [pids_named(name, "llama-server"), pids_named(name, "caddy*")] == running, out + err
    assert _STOPPING not in err, out + err

    # 停不掉的舊服務：指名那個程序，不下載也不啟動。
    (engine,) = running[0]
    since = clock(name)
    try:
        send_signal(name, engine, "STOP")
        # 對這個引擎的 SIGKILL 沒有作用；其他訊號照常。
        code, err = _deploy_script(name, f'kill() {{ [[ "$1 ${{2-}}" == "-KILL {engine}" ]] || builtin kill "$@"; }}\n')
        assert code == 1, err
        assert f"[ERROR] 強制結束後 10 秒仍在執行：llama-server（PID {engine}）。" in err.splitlines(), err
        assert "看現在的狀態：risu status" in err.splitlines(), err
        assert [e for e in events(name, "hub") if e["time"] > since] == [], err
        assert _started(name, since) == [], err
    finally:
        send_signal(name, engine, "CONT")  # 等著的 SIGTERM 讓它結束。
    wait_until_gone(name, engine)

    # 新啟動的 Gateway 不檢查 Key：立刻說出是哪個請求得到什麼，不等到 20 秒；停止全部。
    startup_check = f"{_APP}/logs/startup-check.json"
    in_host(name, "rm", "-f", startup_check)  # 之後讀到的一定是這一次寫的。
    with _wrapped_caddy(name, _caddy_serving(GATEWAY_PORT)):
        code, out, err = risu(*downloaded)
    lines = err.splitlines()
    assert code == 1, out + err
    assert _OPEN_GATEWAY in lines and _DEPLOY_AGAIN in lines, out + err
    report = json.loads(in_host(name, "cat", startup_check))
    assert (report["kind"], report["outcome"]) == ("caddy", "unexpected_status"), report
    assert report["elapsed_seconds"] < 20, report
    _assert_all_stopped(name)
    assert shows_no_key(out + err, key), out + err

    # Gateway 一直不監聽：從它啟動起等約 20 秒就放棄，停止全部。
    started = '[ "$1" != run ] || python3 -c "import time; print(time.monotonic())" > /root/gateway-started'
    with _wrapped_caddy(name, f"{_caddy_serving(18099)}\n{started}"):
        code, out, err = risu(*downloaded)
    elapsed = clock(name) - float(in_host(name, "cat", "/root/gateway-started"))
    assert code == 1, out + err
    assert 20 - 2 <= elapsed <= 20 + 15, (elapsed, err)
    assert "caddy 就緒檢查逾時（20s）" in err, out + err
    _assert_all_stopped(name)
    assert shows_no_key(out + err, key), out + err

    # 首次 deploy 選到的執行檔執行不起來：只叫人 prepare；stderr 沒有內容時不附原因。
    install(name, "/usr/local/bin/llama-server", "exit 1")
    code, out, err = risu(*downloaded)
    assert code == 1, out + err
    refused = "[ERROR] llama-server --help 執行失敗；請先在自己的電腦執行 risu prepare，再試一次。"
    assert refused in err.splitlines(), out + err
    _assert_all_stopped(name)


def _older_model(container: str, key: str) -> str:
    """載入中的模型路徑；它的內容要是下載站舊版的。"""
    path = loaded_model(container, "llama.cpp", key)[1]
    assert in_host(container, "cat", path) == models.REPOS["risu-test/llama"][models.OLDER]["model.gguf"]
    return path


def test_restart_checks_first_and_starts_nothing_after_a_failure(new_host, client_key, v010_deployment):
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
    assert shows_no_key(out + err, key), out + err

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
    started = _started(name, since)
    assert len(started) == 1, started
    assert saved_files() == kept
    assert shows_no_key(out + err, key), out + err

    # 啟動之後才發現新的 Gateway 不檢查 Key：同樣停止全部。
    with _wrapped_caddy(name, _caddy_serving(GATEWAY_PORT)):
        code, out, err = risu("restart", *host)
    lines = err.splitlines()
    assert code == 1, out + err
    assert _OPEN_GATEWAY in lines and _RESTART_STOPPED in lines, out + err
    assert lines[-1] == f"重新啟動：{command('restart')}", out + err
    _assert_no_services(name)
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
    assert "這次啟動的日誌" not in out + err, out + err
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
        _append_to_engine_log(name, "printed-while-the-reply-was-being-checked")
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
    # 引擎載入之後才自己退出：同樣印出這次啟動的日誌，一次，在錯誤之前。
    assert lines.count("llama 這次啟動的日誌最後幾行：") == 1, out + err
    error = next(number for number, line in enumerate(lines) if line.startswith("[ERROR] "))
    assert lines.index("printed-while-the-reply-was-being-checked") < error, out + err

    def change_record() -> dict[str, str]:
        """主機上最後一次操作的紀錄。"""
        lines = in_host(name, "cat", "/workspace/risu/classic-change").decode().splitlines()
        return dict(line.split("=", 1) for line in lines)

    def last_change() -> tuple[str, str]:
        """最後一次操作與結果。"""
        record = change_record()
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

    def cannot_run(reason: str = "") -> None:
        """restart 因為保存的執行檔執行不起來而停下：服務不動，說出出路。reason 是系統或執行檔給的原因。"""
        code, out, err = risu("restart", *host)
        assert code == 1, out + err
        assert err.splitlines()[-2:] == [
            f"[ERROR] llama-server --help 執行失敗{reason}；請先在自己的電腦執行 risu prepare，再試一次；"
            "仍然失敗時，用 risu switch 重新指定模型。",
            f"看現在的狀態：{command('status')}",
        ], out + err
        assert services() == running
        assert last_change() == ("restart", "failed")

    failing = r"printf 'first line\n\033[31merror while loading shared libraries: libcuda.so.1\033[0m\n\n' >&2"
    install(name, server, f'case "$1" in --help) {failing}; exit 1 ;; esac\nexec {kept_server} "$@"')
    cannot_run("（error while loading shared libraries: libcuda.so.1）")
    missing = "#!/opt/risu-test/nothing\n"  # 執行檔在，而它指定的程式不在
    in_host(name, "sh", "-c", 'printf %s "$1" > "$2"', "sh", missing, server)
    cannot_run(f"（[Errno 2] No such file or directory: '{server}'）")
    in_host(name, "cp", "-p", kept_server, server)

    # 只剩 Gateway 也算服務在執行：保存的模型檔換過時拒絕，並給出停止服務的指令。
    (engine,) = pids_named(name, "llama-server")
    send_signal(name, engine, "KILL")
    wait_until_gone(name, engine)
    in_host(name, "touch", "-d", "2001-02-03 04:05:06", model)
    code, out, err = risu("restart", *host)
    assert code == 1, out + err
    assert err.splitlines() == [
        _RELOAD,
        "已保存的模型檔，大小或修改時間和載入時不同。",
        f"先停止服務：{command('stop', *chosen)}",
        reload,
        _UNTOUCHED,
    ], out + err
    assert "RISU-FACT" not in out + err, out + err
    in_host(name, "touch", "-r", "/root/model.time", model)

    # 已停止、保存的執行檔不在而 PATH 裡有另一個：不改用它，什麼都不啟動。
    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    other, away = "/usr/local/sbin/llama-server", "/root/llama-server.away"
    gone = "已保存的推論引擎程式不在或不能執行，switch 會使用現在安裝的那一個。"
    prepare = f"沒有安裝的話先執行：{command('prepare', *chosen)}"
    in_host(name, "sh", "-c", 'cp -p "$1" "$2" && mv "$1" "$3"', "sh", server, other, away)
    since = clock(name)
    code, out, err = risu("restart", *host)
    assert code == 1, out + err
    assert err.splitlines() == [_RELOAD, gone, prepare, reload, _UNTOUCHED], out + err
    assert services() == [[], []]
    assert _started(name, since) == []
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

    # Gateway 沒有回應（暫停著）：不算不檢查 Key，restart 照常換成新的服務。
    ((engine,), (gateway,)) = running
    send_signal(name, gateway, "STOP")
    try:
        code, out, err = risu("restart", *host)
    finally:
        send_signal(name, gateway, "CONT")
    assert code == 0, out + err
    ((new_engine,), (new_gateway,)) = services()
    assert new_engine != engine and new_gateway != gateway, (running, services())
    assert {ENGINE_PORT, GATEWAY_PORT} <= listening_ports(name)
    assert gateway_status(name, "/v1/models", key) == "200"

    # 變更之前就看到不檢查 Key 的 Gateway：原因是它（不是不能用的 Key 檔），停止全部，什麼都不啟動。
    replace_gateway(name, _OPEN_CADDYFILE)
    key_bytes = in_host(name, "cat", _KEY)
    in_host(name, "sh", "-c", 'printf "two\\nlines\\n" > "$1"', "sh", _KEY)
    since = clock(name)
    code, out, err = risu("restart", *host)
    lines = err.splitlines()
    assert code == 1, out + err
    assert _OPEN_GATEWAY in lines and _OPEN_STOPPED in lines, out + err
    assert "API Key 檔" not in out + err, out + err
    assert lines[-1] == f"重新啟動：{command('restart')}", out + err
    _assert_no_services(name)
    assert _started(name, since) == []
    record = change_record()
    assert (record["operation"], record["outcome"], record["earlier"]) == ("restart", "failed", "running")
    assert shows_no_key(out + err, key), out + err
    in_host(name, "sh", "-c", 'cat > "$1"', "sh", _KEY, input=key_bytes)

    # 同樣的 Gateway，而引擎停不掉：指名它，紀錄照樣寫下失敗與停止前的狀態，什麼都不啟動。
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    replace_gateway(name, _OPEN_CADDYFILE)
    (engine,) = pids_named(name, "llama-server")
    since = clock(name)
    with _outlives_one_stop(name, engine):
        code, out, err = risu("restart", *host)
        left = services()
    lines = err.splitlines()
    assert code == 1, out + err
    assert f"[ERROR] 強制結束後 10 秒仍在執行：llama-server（PID {engine}）。" in lines, out + err
    assert _OPEN_GATEWAY in lines and _OPEN_LEFT in lines, out + err
    assert left == [[engine], []], (left, err)
    assert lines[-1] == f"看現在的狀態：{command('status')}", out + err
    assert _started(name, since) == []
    record = change_record()
    assert (record["operation"], record["outcome"], record["earlier"]) == ("restart", "failed", "running")
    assert shows_no_key(out + err, key), out + err
    wait_until_gone(name, engine)

    # 舊引擎第二次才停得掉：全部停了，這次仍算失敗，什麼都不啟動。
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    (engine,) = pids_named(name, "llama-server")
    since = clock(name)
    with _outlives_one_stop(name, engine):
        code, out, err = risu("restart", *host)
        _assert_no_services(name)
    lines = err.splitlines()
    assert code == 1, out + err
    assert f"[ERROR] 強制結束後 10 秒仍在執行：llama-server（PID {engine}）。" in lines, out + err
    assert _RESTART_STOPPED in lines, out + err
    assert _started(name, since) == []
    assert lines[-1] == f"重新啟動：{command('restart')}", out + err
    assert shows_no_key(out + err, key), out + err

    # 引擎自己退出：印出這次啟動寫下的日誌結尾；先去掉跳脫序列、遮蔽，最後才截短。Key 是自訂的格式。
    custom = "Class_room-2026"
    in_host(name, "sh", "-c", 'cat > "$1"', "sh", _KEY, input=f"{custom}\n".encode())
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    in_host(name, "sh", "-c", 'echo earlier-start-line >> "$1"', "sh", f"{_APP}/logs/llama.log")

    def exits_on_its_own(reason: str, secret: str = custom) -> list[str]:
        """restart 因為引擎自己退出而失敗：全部停止，輸出沒有 Key，也沒有回報事實的行。回傳 stderr 各行。"""
        code, out, err = risu("restart", *host)
        lines = err.splitlines()
        assert code == 1, out + err
        assert any(line.startswith(f"[ERROR] {reason}") for line in lines), out + err
        assert _RESTART_STOPPED in lines and lines[-1] == f"重新啟動：{command('restart')}", out + err
        assert "earlier-start-line" not in out + err, out + err
        assert shows_no_key(out + err, secret), out + err
        assert "RISU-FACT\t" not in out + err and "--engine 指定要操作哪一個" not in out + err, out + err
        _assert_no_services(name)
        return lines

    written = [
        "ValueError: printed-before-the-last-lines",
        *(f"filler-{number:02d}" for number in range(1, 31)),
        "",
        f"api key: {custom}",
        f"colored: {custom[:6]}\x1b[31m{custom[6:]}\x1b[0m",
        f"unfinished sequence: \x1b[{custom}",
        "RISU-FACT\tengine-needed",
        "unfinished string: \x90still shown\x9dhidden\x07",
        "y" * 400,
        "x" * 287 + custom,
        "last-line-of-this-start",
    ]
    set_behaviour(name, "log-text", "\n".join(written))
    lines = exits_on_its_own("llama 已退出。")
    clear_behaviour(name, "log-text")
    for line in ("last-line-of-this-start", "api key: [REDACTED]", "colored: [REDACTED]", "y" * 300,
                 "x" * 287 + "[REDACTED]", "RISU-FACT engine-needed", "unfinished string: still shown", "filler-19"):
        assert line in lines, (line, lines)
    assert "filler-18" not in lines and "" not in lines, lines  # 最多 20 行，空行不算
    assert lines[lines.index("llama 這次啟動較早的錯誤：") + 1] == "ValueError: printed-before-the-last-lines", lines

    # 啟動後立刻結束也一樣。日誌很長時只看結尾，讀取起點切到的那一行不顯示。寫到一半的最後一行，
    # 有任何一把 Key 或 vLLM 內部金鑰的連續 4 個字就整行不顯示。
    in_host(name, "cp", "-p", server, kept_server)
    marker, internal = "printed-before-an-immediate-exit", "sk-" + "Ab1_" * 10 + "xyz"
    overlapping = "A---Class2026A"
    for key, secret, unfinished in (
        (custom, internal, f"\x1b{internal[:-1]}"),  # 跳脫序列吃掉內部金鑰的開頭，結尾又沒寫完。
        (overlapping, overlapping, f"{overlapping}---"),  # 寫完的 Key 後面，又接著它自己的開頭。
        ("sk-", internal, internal[:4]),  # 自訂的 Key 是內部金鑰更短的開頭。
    ):
        for path, value in ((_KEY, key), (f"{_APP}/secrets/vllm-backend.key", internal)):
            in_host(name, "sh", "-c", 'umask 077; cat > "$1"', "sh", path, input=f"{value}\n".encode())
        cut = f"cut short: {unfinished}"
        padding = 65536 + 2 - len(key) - 1 - len(marker) - 1 - len(cut)  # 結尾的 65536 bytes 從 Key 的第三個字開始
        install(name, server, f'case "$1" in --help|--list-devices) exec {kept_server} "$@" ;; esac\n'
                f'printf %s {key}; head -c {padding} /dev/zero | tr "\\0" z; echo; echo {marker}; printf %s "{cut}"; exit 1')
        lines = exits_on_its_own("llama 立即退出", secret)
        assert not any("zzz" in line for line in lines), lines
        assert lines[lines.index(marker) + 1] == "[REDACTED]", lines

    # 讀不完的日誌（還有程序一直在寫）：只讀到上限，照樣停止全部並說出原因。記憶體上限讓讀不停的程式失敗，不拖垮電腦。
    limit = ("--memory", "512m", "--memory-swap", "512m")
    subprocess.run(["docker", "update", *limit, name], check=True, capture_output=True)
    in_host(name, "ln", "-sf", "/dev/zero", f"{_APP}/logs/llama.log")
    install(name, server, f'case "$1" in --help|--list-devices) exec {kept_server} "$@" ;; esac\nexit 1')
    exits_on_its_own("llama 立即退出", internal)
