"""llama.cpp 的 `status` 詢問執行中的服務，結論與下一步不憑紀錄推測：真的 risu、sshd 與 Caddy，引擎是替身。"""

import time

from probes import (
    clear_behaviour, clock, events, in_host, pids_named, replace_gateway, send_signal, service_pids, set_behaviour,
    shows_no_key, wait_until_gone, workspace_state,
)
from risu_cli import command_text, command_words, risu, start_risu, ssh_options

_APP = "/workspace/student-llm"
_ENVIRONMENT = {"RISU_ANSWER_LIMIT_SECONDS": "3"}
_WEIGHTS = "/models/local.gguf"
_PARTLY = "部分執行：推論引擎與 Gateway 沒有都正常執行。"
_STOPPED = "已停止：推論引擎與 Gateway 都沒有在執行。"
_NOT_ASKED = "推論引擎沒有在監聽，所以沒有問它載入的模型。"
_NO_ANSWER = "沒有回應：服務可能正忙，或還在載入模型。"
_UNKNOWN = "無法判斷狀態：下列原因。"
_SAVED = f"已保存的設定：引擎 llama.cpp，名稱 class-llm，模型 {_WEIGHTS}，context 8192，parallel 2"


class _Deployment:
    """剛部署好一個模型的主機。"""

    def __init__(self, new_host, client_key, engine: str = "llama.cpp", model: str = _WEIGHTS) -> None:
        self.machine, self.client_key = new_host(environment=_ENVIRONMENT), client_key
        self.name, self.host = self.machine.container, ssh_options(self.machine, client_key)
        self.engine = engine
        self.run("deploy", "--engine", engine, "--model-path", model)

    def run(self, command: str, *options: str) -> str:
        code, out, err = risu(command, *self.host, *options)
        assert code == 0, (command, out + err)
        return out

    def status(self, code: int = 0) -> list[str]:
        """status 的輸出；它什麼都不建立、更改或刪除。"""
        before = workspace_state(self.name), service_pids(self.name)
        exit_status, out, err = risu("status", *self.host)
        assert (exit_status, err) == (code, ""), out + err
        assert (workspace_state(self.name), service_pids(self.name)) == before
        return out.splitlines()

    def command(self, name: str) -> str:
        """status 應該給出的指令。"""
        return command_text(["risu", *command_words(self.machine, self.client_key, name, "--engine", self.engine)])

    def services(self) -> list[str]:
        """兩個服務都在執行時的兩行。"""
        (engine,), (gateway,) = pids_named(self.name, "llama-server"), pids_named(self.name, "caddy*")
        return [f"推論引擎：PID {engine}，port 18080", f"Gateway：PID {gateway}，port 18081"]

    def kill_the_engine(self) -> None:
        (engine,) = pids_named(self.name, "llama-server")
        send_signal(self.name, engine, "KILL")
        wait_until_gone(self.name, engine)


def test_status_tells_a_partly_running_deployment_from_a_stopped_one(new_host, client_key):
    host = _Deployment(new_host, client_key)

    host.kill_the_engine()
    (gateway,) = pids_named(host.name, "caddy*")
    assert host.status() == [
        _PARTLY,
        "推論引擎沒有在執行。",
        _NOT_ASKED,
        _SAVED,
        f"Gateway：PID {gateway}，port 18081",
        f"重新啟動：{host.command('restart')}",
    ]

    # 保存的模型檔不完好：不給 restart，改給停止與重新載入。
    in_host(host.name, "touch", "-d", "2001-02-03 04:05:06", _WEIGHTS)
    switch = command_words(host.machine, client_key, "switch", "--engine", "llama.cpp", "--model-path", _WEIGHTS)
    assert host.status() == [
        _PARTLY,
        "推論引擎沒有在執行。",
        _NOT_ASKED,
        _SAVED,
        f"Gateway：PID {gateway}，port 18081",
        "已保存的模型檔，大小或修改時間和載入時不同。switch 會載入這個路徑現在的檔案。",
        f"先停止服務：{host.command('stop')}",
        f"重新載入模型：{command_text(['risu', *switch])}",
    ]

    host.run("stop")
    assert host.status() == [_STOPPED, _NOT_ASKED, _SAVED]


def test_status_names_every_setting_in_which_the_running_model_differs_from_the_saved_one(new_host, client_key):
    host = _Deployment(new_host, client_key)
    other, config = "/models/other.gguf", f"{_APP}/config.json"
    in_host(host.name, "cp", _WEIGHTS, other)
    kept = in_host(host.name, "cat", config)
    host.run("switch", "--model-path", other, "--name", "course", "--context", "4096", "--parallel", "3")
    # 保存的設定放回原來的內容：執行中的仍是換過的。
    in_host(host.name, "sh", "-c", 'cat > "$1"', "sh", config, input=kept)

    assert host.status() == [
        "和保存的設定不同：執行中的模型或設定不是已保存的。",
        "名稱：已保存 class-llm；執行中 course",
        f"模型：已保存 {_WEIGHTS}；執行中 {other}",
        "context：已保存 8192；執行中 4096",
        "parallel：已保存 2；執行中 3",
        _SAVED,
        f"載入的設定：名稱 course，模型 {other}，context 4096，parallel 3",
        *host.services(),
        f"載入已保存的設定：{host.command('restart')}",
    ]


def test_status_says_a_service_that_does_not_answer_apart_from_one_that_answers_an_error(new_host, client_key):
    host = _Deployment(new_host, client_key)
    again = [f"稍後再看一次：{host.command('status')}", f"一直這樣時重新啟動：{host.command('restart')}"]
    facts = [_SAVED, *host.services()]

    set_behaviour(host.name, "models-delay", "held")
    reasons = ["推論引擎沒有回答模型的查詢。", "檢查 API Key 的請求沒有得到回應。"]
    assert host.status() == [_NO_ANSWER, *reasons, *facts, *again]
    clear_behaviour(host.name, "models-delay")

    set_behaviour(host.name, "models-status", "503")
    reasons = ["推論引擎以 HTTP 503 回應模型清單的查詢。", "Gateway 以 HTTP 503 回應模型清單的查詢。"]
    assert host.status() == [_NO_ANSWER, *reasons, *facts, *again]

    set_behaviour(host.name, "models-status", "500")
    reasons = ["推論引擎以 HTTP 500 回應，無法得知載入的模型。",
               "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 500。"]
    assert host.status(1) == [_UNKNOWN, *reasons, *facts, *again]

    # 回了 200，內容不是模型清單。
    set_behaviour(host.name, "models-status", "200")
    assert host.status(1) == [_UNKNOWN, "看不懂推論引擎的回答，無法得知載入的模型。", *facts, *again]
    clear_behaviour(host.name, "models-status")

    # 暫停的 Gateway 仍握著監聽的 port，但什麼請求都不回。
    (gateway,) = pids_named(host.name, "caddy*")
    send_signal(host.name, gateway, "STOP")
    try:
        loaded = f"載入的設定：名稱 class-llm，模型 {_WEIGHTS}，context 8192，parallel 2"
        assert host.status() == [
            _NO_ANSWER, "Gateway 沒有回應測試用的請求，無法確認它有沒有檢查 API Key。",
            _SAVED, loaded, *host.services(), *again,
        ]
    finally:
        send_signal(host.name, gateway, "CONT")

    # 問到一半引擎不在了：說現在的原因，之後不再送任何請求。
    services = host.services()
    set_behaviour(host.name, "models-delay", "held")
    since = clock(host.name)
    run = start_risu("status", *host.host)
    try:
        deadline = time.monotonic() + 60
        while not any(e["event"] == "models" and e["time"] > since for e in events(host.name, "llama-server")):
            assert run.process.poll() is None and time.monotonic() < deadline, run.output()
            time.sleep(0.1)
        host.kill_the_engine()
        code, out, err = run.wait()
    finally:
        run.kill()
    assert (code, err) == (0, ""), out + err
    restart = f"重新啟動：{host.command('restart')}"
    assert out.splitlines() == [_PARTLY, "推論引擎沒有在執行。", _NOT_ASKED, _SAVED, services[1], restart]


def test_status_reads_the_vllm_internal_key_and_neither_creates_nor_repairs_it(new_host, client_key):
    host = _Deployment(new_host, client_key, "vllm", "/models/local-transformers")
    path = f"{_APP}/secrets/vllm-backend.key"

    def write(content: str) -> None:
        in_host(host.name, "sh", "-c", 'cat > "$1"', "sh", path, input=content.encode())

    def told(reason: str) -> list[str]:
        """status 無法判斷時的開頭兩行，之後是保存的設定與服務。"""
        lines = host.status(1)
        assert lines[:2] == [_UNKNOWN, reason], lines
        return lines

    # 權限比部署時寬：status 照常讀它，權限留給會改變部署的指令收回。
    in_host(host.name, "chmod", "644", path)
    assert host.status()[0] == "正在執行：程序、模型與 Key 的檢查都通過。"

    restart = f"重新啟動：{host.command('restart')}"
    write("sk-madeup_internal_key_for_a_test_000000\n")
    assert told("vLLM 不接受內部金鑰檔現在的金鑰，無法得知載入的模型。")[-1] == restart

    write("not-a-key\n")
    assert restart not in told("vLLM 的內部金鑰檔不能用，無法得知載入的模型。")

    in_host(host.name, "rm", path)
    assert told("vLLM 的內部金鑰檔不在，無法得知載入的模型。")[-1] == restart


def test_status_says_a_gateway_that_does_not_check_the_key_and_only_says_to_stop_it(new_host, client_key):
    host = _Deployment(new_host, client_key)
    own = in_host(host.name, "cat", f"{_APP}/caddy/Caddyfile").decode()
    facts, stop = [_SAVED], f"先停止服務：{host.command('stop')}"

    # 這個部署自己的設定，只多放行帶錯 Key 的對話請求。
    refusal = '        respond @unauthorized "Unauthorized" 401\n'
    let_through = (
        '        @wrong {\n            method POST\n'
        '            header Authorization "Bearer invalid-class-test-key"\n        }\n        respond @wrong 200\n'
    )
    assert own.count(refusal) == 1
    replace_gateway(host.name, own.replace(refusal, let_through + refusal))
    assert host.status() == [
        "Key 檢查沒有通過：",
        "Gateway 沒有檢查 API Key：帶錯誤 Key 的對話請求得到 HTTP 200，不是 401。",
        *facts, f"載入的設定：名稱 class-llm，模型 {_WEIGHTS}，context 8192，parallel 2", *host.services(), stop,
    ]

    # 引擎不在，Gateway 連沒帶 Key 的請求都回 200。
    host.kill_the_engine()
    gateway = replace_gateway(host.name, "{\n\tadmin off\n}\nhttp://:18081 {\n\trespond 200\n}\n")
    assert host.status() == [
        _PARTLY,
        "推論引擎沒有在執行。",
        _NOT_ASKED,
        "Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
        *facts, f"Gateway：PID {gateway}，port 18081", stop,
    ]


def test_status_reports_an_unusable_key_file_once_and_changes_nothing(new_host, client_key):
    host = _Deployment(new_host, client_key)
    key_file = f"{_APP}/secrets/api-key.txt"
    key = in_host(host.name, "cat", key_file).decode().strip()
    in_host(host.name, "sh", "-c", 'printf "two\\nlines\\n" > "$1"', "sh", key_file)
    reasons = [
        "API Key 檔不能用，所以沒有問推論引擎載入的模型。",
        f"API Key 檔不存在、讀不到或內容不能用：{key_file}",
    ]

    told = host.status()
    restart = f"重新啟動：{host.command('restart')}"
    assert told == ["Key 檢查沒有通過：", *reasons, _SAVED, *host.services(), restart]
    assert shows_no_key("\n".join(told), key)

    # Gateway 又沒有檢查 Key 時，只給停止指令。
    replace_gateway(host.name, "{\n\tadmin off\n}\nhttp://:18081 {\n\trespond 200\n}\n")
    assert host.status() == [
        "Key 檢查沒有通過：",
        *reasons,
        "Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
        _SAVED, *host.services(), f"先停止服務：{host.command('stop')}",
    ]


def test_status_says_which_part_of_the_key_check_failed(new_host, client_key):
    host = _Deployment(new_host, client_key)
    own = in_host(host.name, "cat", f"{_APP}/caddy/Caddyfile").decode()
    key_file = f"{_APP}/secrets/api-key.txt"
    loaded = f"載入的設定：名稱 class-llm，模型 {_WEIGHTS}，context 8192，parallel 2"
    restart = f"重新啟動：{host.command('restart')}"

    def failed(*reasons: str) -> list[str]:
        return ["Key 檢查沒有通過：", *reasons, _SAVED, loaded, *host.services(), restart]

    # Gateway 對 API 以外的路徑回 200。
    assert own.count('respond "Not Found" 404') == 1
    replace_gateway(host.name, own.replace('respond "Not Found" 404', 'respond "Found" 200'))
    assert host.status() == failed("/ 不是 API 的路徑，Gateway 卻回應 HTTP 200，不是 404。")
    replace_gateway(host.name, own)

    set_behaviour(host.name, "accept-any-key")
    assert host.status() == failed("推論引擎沒有以 401 或 403 拒絕錯誤的 Key（HTTP 200）。")
    clear_behaviour(host.name, "accept-any-key")

    # Key 檔換成另一把可用的 Key，執行中的服務仍是原來的。
    in_host(host.name, "sh", "-c", 'echo another_made_up_key_2026 > "$1"', "sh", key_file)
    assert host.status() == [
        "Key 檢查沒有通過：",
        "推論引擎不接受 API Key 檔現在的 Key（HTTP 401），無法得知載入的模型。",
        "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。",
        _SAVED, *host.services(), restart,
    ]
