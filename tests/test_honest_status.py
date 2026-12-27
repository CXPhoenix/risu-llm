"""llama.cpp、vLLM 與 Basalt 的 `status` 與 `verify` 詢問執行中的服務，結論與下一步不憑紀錄推測：真的 risu、sshd 與 Caddy，引擎是替身。"""

import json
import re
import shlex
import time

from probes import (
    clear_behaviour, clock, end_foreign, events, foreign_received, in_host, install, pids_named, replace_gateway,
    send_signal, service_pids, set_behaviour, shows_no_key, start_foreign, wait_until_gone, workspace_state,
)
from risu_cli import command_text, command_words, risu, start_risu, ssh_options

_APP = "/workspace/student-llm"
_ENVIRONMENT = {"RISU_ANSWER_LIMIT_SECONDS": "3"}
_WEIGHTS = "/models/local.gguf"
_PARTLY = "部分執行：推論引擎與 Gateway 沒有都正常執行。"
_STOPPED = "已停止：推論引擎與 Gateway 都沒有在執行。"
_NOT_ASKED = "推論引擎沒有在監聽，所以沒有問它載入的模型。"
_PASSED = "本機驗證完成。公開 HTTPS 入口仍需從學生電腦驗證。"
_PROGRESS = "已驗證 1 把金鑰與公開路由，執行一次短推論……"
_ENGINE, _MOVED = "/usr/local/bin/llama-server", "/opt/risu-test/real/llama-server"
# 包裝引擎的腳本：要求的 context 是指定的值時，引擎實際以 2048 啟動。
_SMALLER_CONTEXT = 'for arg do shift; [ "$arg" != {} ] || arg=2048; set -- "$@" "$arg"; done\nexec ' + _MOVED + ' "$@"'
_NO_ANSWER = "沒有回應：服務可能正忙，或還在載入模型。"
_UNKNOWN = "無法判斷狀態，原因如下："
_SAVED = f"已保存的設定：引擎 llama.cpp，名稱 class-llm，模型 {_WEIGHTS}，context 8192，parallel 2"


class _Deployment:
    """剛部署好一個模型的主機。"""

    def __init__(self, new_host, client_key, engine: str = "llama.cpp", model: str = _WEIGHTS) -> None:
        self.machine, self.client_key = new_host(environment=_ENVIRONMENT), client_key
        self.name, self.host = self.machine.container, ssh_options(self.machine, client_key)
        self.engine, self.stand_in = engine, "llama-server" if engine == "llama.cpp" else engine
        self.run("deploy", "--engine", engine, "--model-path", model)

    def run(self, command: str, *options: str) -> str:
        code, out, err = risu(command, *self.host, *options)
        assert code == 0, (command, out + err)
        return out

    def status(self, code: int = 0) -> list[str]:
        """status 的輸出；logs/ 之外它什麼都不建立、更改或刪除。"""
        before = workspace_state(self.name), service_pids(self.name)
        exit_status, out, err = risu("status", *self.host)
        assert (exit_status, err) == (code, ""), out + err
        assert (workspace_state(self.name), service_pids(self.name)) == before
        return out.splitlines()

    def verify(self, code: int = 1) -> tuple[list[str], list[str]]:
        """verify 的 stdout 與 stderr 各行；它不改變服務，也不改變 logs/ 之外的檔案。"""
        before = workspace_state(self.name), service_pids(self.name)
        exit_status, out, err = risu("verify", *self.host)
        assert exit_status == code, out + err
        assert (workspace_state(self.name), service_pids(self.name)) == before
        return out.splitlines(), err.splitlines()

    def chats(self) -> list[dict]:
        """引擎收到的、帶有效 Key 的對話請求。"""
        return [event for event in events(self.name, self.stand_in) if event["event"] == "chat"]

    def streams(self) -> int:
        """引擎收到的串流請求數。"""
        return sum(chat["stream"] for chat in self.chats())

    def command(self, name: str) -> str:
        """status 應該給出的指令。"""
        return command_text(["risu", *command_words(self.machine, self.client_key, name, "--engine", self.engine)])

    def services(self) -> list[str]:
        """兩個服務都在執行時的兩行。"""
        engine, (gateway,) = "、".join(map(str, self.engine_pids())), pids_named(self.name, "caddy*")
        return [f"推論引擎：PID {engine}，port 18080", f"Gateway：PID {gateway}，port 18081"]

    def engine_pids(self) -> list[int]:
        """推論引擎的程序；vLLM 另有監管程序（引擎的父程序），排在引擎之前。"""
        if self.engine != "vllm":
            return pids_named(self.name, self.stand_in)
        (engine,) = pids_named(self.name, self.stand_in)
        return [int(in_host(self.name, "awk", "/^PPid:/ {print $2}", f"/proc/{engine}/status")), engine]

    def kill_the_engine(self) -> None:
        (engine,) = pids_named(self.name, self.stand_in)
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
    # verify 指出程序檢查，不做模型與回覆檢查。
    assert host.verify() == (
        ["程序檢查沒有通過：推論引擎沒有在執行。", f"看原因與下一步：{host.command('status')}"], ["[ERROR] 程序檢查沒有通過。"]
    )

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
    # verify 指出模型檢查，不做回覆檢查。
    sent = len(host.chats())
    out, err = host.verify()
    assert out == [
        "模型檢查沒有通過：名稱：已保存 class-llm；執行中 course",
        f"模型檢查沒有通過：模型：已保存 {_WEIGHTS}；執行中 {other}",
        "模型檢查沒有通過：context：已保存 8192；執行中 4096",
        "模型檢查沒有通過：parallel：已保存 2；執行中 3",
    ], err
    assert err == ["[ERROR] 模型檢查沒有通過。"]
    assert len(host.chats()) == sent


def test_status_says_a_service_that_does_not_answer_apart_from_one_that_answers_an_error(new_host, client_key):
    host = _Deployment(new_host, client_key)
    assert host.streams() == 0  # deploy 的結尾不送串流請求

    # verify 的回覆檢查：回了 HTTP 200 不算通過，要有回答的文字。
    def reply_failed(reason: str) -> None:
        out, err = host.verify()
        assert out == [f"回覆檢查沒有通過：{reason}"], err
        assert err == [_PROGRESS, "[ERROR] 回覆檢查沒有通過。"]

    assert host.verify(0) == ([_PASSED], [
        _PROGRESS,
        "Chat Completion 最終文字回覆驗證通過。",
        "SSE 串流事件與結束訊號驗證通過；公開入口仍需從學生端確認即時送達。",
    ])
    # Nginx 的稽核沒有通過只是警告：四項檢查通過時仍以 0 結束。這台主機沒有 Nginx，稽核過不了。
    config = f"{_APP}/config.json"
    kept = in_host(host.name, "cat", config)
    in_host(host.name, "sed", "-i", 's/"gateway_kind": "caddy"/"gateway_kind": "nginx"/', config)
    out, err = host.verify(0)
    assert out == [_PASSED] and err[-1].startswith("警告：沒有確認 Nginx 的安全稽核："), (out, err)
    in_host(host.name, "sh", "-c", 'cat > "$1"', "sh", config, input=kept)
    for message, reason in (
        ({"content": ""}, "模型的回覆是空的。"),
        ({"content": None, "reasoning_content": "想一想"},
         "模型在 512 tokens 內只給了推理文字，沒有給出回答。請換另一個模型。"),
        ({"content": " ", "reasoning": "想一想"}, "模型在 512 tokens 內只給了推理文字，沒有給出回答。請換另一個模型。"),
    ):
        set_behaviour(host.name, "reply-text", json.dumps({"choices": [{"message": message}]}))
        reply_failed(reason)
    set_behaviour(host.name, "reply-text", '{"choices": []}')
    reply_failed("看不懂模型的回覆。")
    clear_behaviour(host.name, "reply-text")
    set_behaviour(host.name, "reply-status", "500")
    reply_failed("對話請求得到 HTTP 500。")
    # HTTP 400 時去掉要求不推理的欄位再送一次，以第二次的回應判斷。
    set_behaviour(host.name, "reply-status", "400")
    sent = len(host.chats())
    reply_failed("對話請求得到 HTTP 400。")
    assert len(host.chats()) == sent + 2
    clear_behaviour(host.name, "reply-status")

    # switch 的結尾用同一組檢查：沒有通過就說出是哪一項，恢復原本的 Deployment。
    in_host(host.name, "sh", "-c", 'mkdir -p "${2%/*}" && mv "$1" "$2"', "sh", _ENGINE, _MOVED)
    install(host.name, _ENGINE, _SMALLER_CONTEXT.format(4096))
    config = in_host(host.name, "cat", f"{_APP}/config.json")
    streams = host.streams()
    code, out, err = risu("switch", *host.host, "--model-path", _WEIGHTS, "--context", "4096")
    lines = err.splitlines()
    assert code == 1, out + err
    for line in ("模型檢查沒有通過：context：這次要求 4096；執行中 2048", "[ERROR] 模型檢查沒有通過。", "推論引擎已重新載入已保存的模型；目前的狀態請看 risu status。"):
        assert line in lines, err
    assert not any(line.startswith("恢復原本的設定後") for line in lines), err
    assert in_host(host.name, "cat", f"{_APP}/config.json") == config
    assert host.status()[0] == "正在執行：程序、模型與 Key 的檢查都通過。"

    # restart 比對的是保存的設定；沒有通過就停止全部，不回到原本的服務。
    install(host.name, _ENGINE, _SMALLER_CONTEXT.format(8192))
    code, out, err = risu("restart", *host.host)
    lines = err.splitlines()
    assert code == 1, out + err
    reason = "模型檢查沒有通過：context：已保存 8192；執行中 2048"
    for line in (reason, "重新啟動沒有成功；已停止全部服務，設定與 API Key 保留。"):
        assert line in lines, err
    assert not any(line.startswith("恢復原本的設定後") for line in lines), err
    assert service_pids(host.name) == [[], [], [], []], err
    in_host(host.name, "mv", "-f", _MOVED, _ENGINE)
    host.run("restart")
    assert host.streams() == streams  # switch 與 restart 的結尾不送串流請求

    again = [f"稍後再看一次：{host.command('status')}", f"一直這樣時重新啟動：{host.command('restart')}"]
    facts = [_SAVED, *host.services()]

    set_behaviour(host.name, "models-delay", "held")
    reasons = ["推論引擎沒有回答模型的查詢。", "檢查 API Key 的請求沒有得到回應。"]
    assert host.status() == [_NO_ANSWER, *reasons, *facts, *again]
    clear_behaviour(host.name, "models-delay")

    set_behaviour(host.name, "models-status", "503")
    reasons = ["推論引擎以 HTTP 503 回應模型清單的查詢。", "Gateway 以 HTTP 503 回應模型清單的查詢。"]
    assert host.status() == [_NO_ANSWER, *reasons, *facts, *again]

    set_behaviour(host.name, "models-status", "502")
    reasons = ["推論引擎以 HTTP 502 回應，無法得知載入的模型。", "Gateway 以 HTTP 502 回應模型清單的查詢。"]
    assert host.status() == [_NO_ANSWER, *reasons, *facts, *again]

    set_behaviour(host.name, "models-status", "500")
    reasons = ["推論引擎以 HTTP 500 回應，無法得知載入的模型。",
               "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 500。"]
    assert host.status(1) == [_UNKNOWN, *reasons, *facts, *again]

    # 回了 200，內容不是模型清單。
    set_behaviour(host.name, "models-status", "200")
    assert host.status(1) == [_UNKNOWN, "看不懂推論引擎的回答，無法得知載入的模型。", *facts, *again]
    clear_behaviour(host.name, "models-status")

    # 載入中的引擎不看 Key，每個請求都回 503：是沒有回應，不是引擎接受錯誤的 Key。
    set_behaviour(host.name, "loading", "503")
    reasons = ["推論引擎以 HTTP 503 回應模型清單的查詢。", "Gateway 以 HTTP 503 回應模型清單的查詢。"]
    assert host.status() == [_NO_ANSWER, *reasons, *facts, *again]
    assert host.verify() == (
        [f"模型檢查沒有通過：{reasons[0]}", f"Key 檢查沒有通過：{reasons[1]}"],
        ["[ERROR] 模型檢查、Key 檢查沒有通過。"],
    )
    clear_behaviour(host.name, "loading")

    # /props 沒有給出路徑：看不懂回答，載入的設定不印 None；問得到的差異照樣比出來。
    unread = "看不懂推論引擎的回答，無法得知載入的模型。"
    without_path = "載入的設定：名稱 class-llm，context 8192，parallel 2"
    set_behaviour(host.name, "props-text", '{"model_path": null}')
    assert host.status(1) == [_UNKNOWN, unread, _SAVED, without_path, *host.services(), *again]
    path = f"{_APP}/config.json"
    kept = in_host(host.name, "cat", path)
    in_host(host.name, "sed", "-i", 's/"name": "class-llm"/"name": "course"/', path)
    assert host.status() == [
        "和保存的設定不同：執行中的模型或設定不是已保存的。", unread, "名稱：已保存 course；執行中 class-llm",
        _SAVED.replace("class-llm", "course"), without_path, *host.services(),
        f"載入已保存的設定：{host.command('restart')}",
    ]
    in_host(host.name, "sh", "-c", 'cat > "$1"', "sh", path, input=kept)
    clear_behaviour(host.name, "props-text")
    # 模型清單以外的請求回 503 不算沒有回應。
    set_behaviour(host.name, "props-status", "503")
    reason = "推論引擎以 HTTP 503 回應，無法得知載入的模型。"
    assert host.status(1) == [_UNKNOWN, reason, _SAVED, without_path, *host.services(), *again]
    clear_behaviour(host.name, "props-status")

    # 暫停的 Gateway 仍握著監聽的 port，但什麼請求都不回。
    (gateway,) = pids_named(host.name, "caddy*")
    send_signal(host.name, gateway, "STOP")
    try:
        loaded = f"載入的設定：名稱 class-llm，模型 {_WEIGHTS}，context 8192，parallel 2"
        assert host.status() == [
            _NO_ANSWER, "Gateway 沒有回應測試用的請求，無法確認它有沒有檢查 API Key。",
            _SAVED, loaded, *host.services(), *again,
        ]
        assert host.verify() == (
            ["Key 檢查沒有通過：Gateway 沒有回應測試用的請求，無法確認它有沒有檢查 API Key。"],
            ["[ERROR] Key 檢查沒有通過。"],
        )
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


def test_status_and_verify_ask_the_running_vllm_and_never_create_or_repair_its_internal_key(new_host, client_key):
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
    assert host.verify() == (
        ["模型檢查沒有通過：vLLM 的內部金鑰檔不在，無法得知載入的模型。"],
        ["[ERROR] 模型檢查沒有通過。"],
    )
    host.run("restart")

    model, other, config = "/models/local-transformers", "/models/other-transformers", f"{_APP}/config.json"
    in_host(host.name, "cp", "-r", model, other)
    kept = in_host(host.name, "cat", config)
    host.run("switch", "--engine", "vllm", "--model-path", other, "--name", "course", "--context", "4096",
             "--parallel", "3")
    in_host(host.name, "sh", "-c", 'cat > "$1"', "sh", config, input=kept)
    differences = [
        "名稱：已保存 class-llm；執行中 course",
        f"模型：已保存 {model}；執行中 {other}",
        "context：已保存 8192；執行中 4096",
        "parallel：已保存 2；執行中 3",
    ]
    saved = f"已保存的設定：引擎 vllm，名稱 class-llm，模型 {model}，context 8192，parallel 2"
    assert host.status() == [
        "和保存的設定不同：執行中的模型或設定不是已保存的。",
        *differences,
        saved,
        f"載入的設定：名稱 course，模型 {other}，context 4096，parallel 3",
        *host.services(),
        f"載入已保存的設定：{host.command('restart')}",
    ]
    out, err = host.verify()
    assert out == [f"模型檢查沒有通過：{difference}" for difference in differences], err
    assert err == ["[ERROR] 模型檢查沒有通過。"]
    host.run("restart")

    # 執行中的是另一個引擎：說出引擎，再照那個引擎的方式問它載入的模型。
    def write_config(content: bytes) -> None:
        in_host(host.name, "sh", "-c", 'cat > "$1"', "sh", config, input=content)

    def another_engine(engine: str, path: str, running: str, running_path: str) -> None:
        """保存的是 engine 與 path、執行中的是 running 時的 status 與 verify。"""
        differences = [f"引擎：已保存 {engine}；執行中 {running}", f"模型：已保存 {path}；執行中 {running_path}"]
        told = host.status()
        (gateway,) = pids_named(host.name, "caddy*")
        restart = command_words(host.machine, client_key, "restart", "--engine", engine)
        assert told[:3] == ["和保存的設定不同：執行中的模型或設定不是已保存的。", *differences], told
        assert told[3:5] == [
            f"已保存的設定：引擎 {engine}，名稱 class-llm，模型 {path}，context 8192，parallel 2",
            f"載入的設定：名稱 class-llm，模型 {running_path}，context 8192，parallel 2",
        ], told
        assert told[-2:] == [
            f"Gateway：PID {gateway}，port 18081", f"載入已保存的設定：{command_text(['risu', *restart])}",
        ], told
        assert told[5].startswith("推論引擎：PID ") and len(told) == 8, told
        out, err = host.verify()
        assert out == [f"模型檢查沒有通過：{difference}" for difference in differences], err
        assert err == ["[ERROR] 模型檢查沒有通過。"]

    vllm_config = in_host(host.name, "cat", config)
    host.run("switch", "--engine", "llama.cpp", "--model-path", _WEIGHTS)
    llama_config = in_host(host.name, "cat", config)
    write_config(vllm_config)
    another_engine("vllm", model, "llama.cpp", _WEIGHTS)
    host.run("restart")  # 保存的引擎回來了
    write_config(llama_config)
    another_engine("llama.cpp", _WEIGHTS, "vllm", model)
    write_config(vllm_config)
    assert host.status()[0] == "正在執行：程序、模型與 Key 的檢查都通過。"

    # 回覆檢查：要求不推理的欄位得到 HTTP 400 時，去掉它再送一次，以第二次的回應判斷。
    def reply_requests(code: int) -> tuple[list[str], list[str | None]]:
        """verify 的 stdout，以及它的回覆檢查送到引擎的請求裡那個欄位的值；沒有帶是 None。"""
        sent = len(host.chats())
        out, _ = host.verify(code)
        return out, [chat["reasoning_field"] for chat in host.chats()[sent:] if not chat["stream"]]

    set_behaviour(host.name, "refuse-reasoning-field")
    assert reply_requests(0) == ([_PASSED], ["none", None])
    clear_behaviour(host.name, "refuse-reasoning-field")
    # 兩個請求都得到 400：只送這兩個。
    set_behaviour(host.name, "reply-status", "400")
    assert reply_requests(1) == (["回覆檢查沒有通過：對話請求得到 HTTP 400。"], ["none", None])
    clear_behaviour(host.name, "reply-status")

    # 只有監管程序結束、引擎仍在監聽：服務照常。
    (supervisor, engine), (_, gateway) = host.engine_pids(), host.services()
    send_signal(host.name, supervisor, "KILL")
    wait_until_gone(host.name, supervisor)
    assert host.status() == [
        "正在執行：程序、模型與 Key 的檢查都通過。",
        saved,
        f"載入的設定：名稱 class-llm，模型 {model}，context 8192，parallel 2",
        f"推論引擎：PID {engine}，port 18080",
        gateway,
    ]

    # 引擎結束、模型檔的時間改了：status 沒有給 --engine，印出的指令仍帶保存的引擎。
    send_signal(host.name, engine, "KILL")
    wait_until_gone(host.name, engine)
    in_host(host.name, "touch", "-d", "2001-02-03 04:05:06", f"{model}/model.safetensors")
    switch = command_words(host.machine, client_key, "switch", "--engine", "vllm", "--model-path", model)
    assert host.status() == [
        _PARTLY,
        "推論引擎沒有在執行。",
        _NOT_ASKED,
        saved,
        gateway,
        "已保存的模型檔，大小或修改時間和載入時不同。switch 會載入這個路徑現在的檔案。",
        f"先停止服務：{host.command('stop')}",
        f"重新載入模型：{command_text(['risu', *switch])}",
    ]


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
    assert host.verify() == (
        ["Key 檢查沒有通過：Gateway 沒有檢查 API Key：帶錯誤 Key 的對話請求得到 HTTP 200，不是 401。", stop],
        ["[ERROR] Key 檢查沒有通過。"],
    )

    # 這個部署自己的設定，只多放行改一個字的 Key。這樣的 Key 含有有效的 Key，只在引擎監聽時送。
    key = in_host(host.name, "cat", f"{_APP}/secrets/api-key.txt").decode().strip()
    altered = f'        @altered header Authorization "Bearer {key}x"\n        respond @altered 200\n'
    replace_gateway(host.name, own.replace(refusal, altered + refusal))
    told = host.status()
    assert told == [
        "Key 檢查沒有通過：",
        "Gateway 沒有檢查 API Key：帶錯誤 Key 的模型清單請求得到 HTTP 200，不是 401。",
        *facts, f"載入的設定：名稱 class-llm，模型 {_WEIGHTS}，context 8192，parallel 2", *host.services(), stop,
    ]
    assert shows_no_key("\n".join(told), key)

    # 引擎不在：那把 Key 沒有送出，所以不說 Gateway 沒有檢查 Key。
    host.kill_the_engine()
    (gateway,) = pids_named(host.name, "caddy*")
    assert host.status() == [
        _PARTLY,
        "推論引擎沒有在執行。",
        _NOT_ASKED,
        *facts, f"Gateway：PID {gateway}，port 18081", f"重新啟動：{host.command('restart')}",
    ]

    # 引擎不在，Gateway 連沒帶 Key 的請求都回 200。
    gateway = replace_gateway(host.name, "{\n\tadmin off\n}\nhttp://:18081 {\n\trespond 200\n}\n")
    assert host.status() == [
        _PARTLY,
        "推論引擎沒有在執行。",
        _NOT_ASKED,
        "Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
        *facts, f"Gateway：PID {gateway}，port 18081", stop,
    ]
    assert host.verify() == (
        [
            "程序檢查沒有通過：推論引擎沒有在執行。",
            "Key 檢查沒有通過：Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
            stop,
        ],
        ["[ERROR] 程序檢查、Key 檢查沒有通過。"],
    )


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
    # verify 也只說一次，不做回覆檢查。
    sent = len(host.chats())
    out, err = host.verify()
    assert out == [
        f"模型檢查沒有通過：{reasons[0]}",
        f"Key 檢查沒有通過：{reasons[1]}",
        restart,
    ], err
    assert err == ["[ERROR] 模型檢查、Key 檢查沒有通過。"]
    assert shows_no_key("\n".join(out + err), key)
    assert len(host.chats()) == sent

    # Gateway 又沒有檢查 Key 時，只給停止指令。
    replace_gateway(host.name, "{\n\tadmin off\n}\nhttp://:18081 {\n\trespond 200\n}\n")
    assert host.status() == [
        "Key 檢查沒有通過：",
        *reasons,
        "Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
        _SAVED, *host.services(), f"先停止服務：{host.command('stop')}",
    ]
    out, err = host.verify()
    assert out == [
        f"模型檢查沒有通過：{reasons[0]}",
        f"Key 檢查沒有通過：{reasons[1]}",
        "Key 檢查沒有通過：Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
        f"先停止服務：{host.command('stop')}",
    ], err
    assert shows_no_key("\n".join(out + err), key)


def test_status_says_which_part_of_the_key_check_failed(new_host, client_key):
    host = _Deployment(new_host, client_key)
    own = in_host(host.name, "cat", f"{_APP}/caddy/Caddyfile").decode()
    key_file = f"{_APP}/secrets/api-key.txt"
    loaded = f"載入的設定：名稱 class-llm，模型 {_WEIGHTS}，context 8192，parallel 2"
    restart = f"重新啟動：{host.command('restart')}"

    def failed(*reasons: str) -> list[str]:
        return ["Key 檢查沒有通過：", *reasons, _SAVED, loaded, *host.services(), restart]

    def verify_says(reason: str) -> None:
        assert host.verify() == ([f"Key 檢查沒有通過：{reason}"], ["[ERROR] Key 檢查沒有通過。"])

    # Gateway 對 API 以外的路徑回 200。
    assert own.count('respond "Not Found" 404') == 1
    replace_gateway(host.name, own.replace('respond "Not Found" 404', 'respond "Found" 200'))
    assert host.status() == failed("/ 不是 API 的路徑，Gateway 卻回應 HTTP 200，不是 404。")
    verify_says("/ 不是 API 的路徑，Gateway 卻回應 HTTP 200，不是 404。")
    replace_gateway(host.name, own)

    set_behaviour(host.name, "accept-any-key")
    assert host.status() == failed("推論引擎沒有以 401 或 403 拒絕錯誤的 Key（HTTP 200）。")
    verify_says("推論引擎沒有以 401 或 403 拒絕錯誤的 Key（HTTP 200）。")
    clear_behaviour(host.name, "accept-any-key")

    # Key 檔換成另一把可用的 Key，執行中的服務仍是原來的。
    in_host(host.name, "sh", "-c", 'echo another_made_up_key_2026 > "$1"', "sh", key_file)
    assert host.status() == [
        "Key 檢查沒有通過：",
        "推論引擎不接受 API Key 檔現在的 Key（HTTP 401），無法得知載入的模型。",
        "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。",
        _SAVED, *host.services(), restart,
    ]
    assert host.verify() == (
        [
            "模型檢查沒有通過：推論引擎不接受 API Key 檔現在的 Key（HTTP 401），無法得知載入的模型。",
            "Key 檢查沒有通過：帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。",
        ],
        ["[ERROR] 模型檢查、Key 檢查沒有通過。"],
    )

    # /props 拒絕現在的 Key 和模型清單拒絕時一樣是 Key 的問題。引擎放行任何 Key，模型清單才問得過、輪到 /props。
    set_behaviour(host.name, "accept-any-key")
    set_behaviour(host.name, "props-status", "401")
    assert host.status() == [
        "Key 檢查沒有通過：",
        "推論引擎不接受 API Key 檔現在的 Key（HTTP 401），無法得知載入的模型。",
        "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。",
        "推論引擎沒有以 401 或 403 拒絕錯誤的 Key（HTTP 200）。",
        _SAVED, "載入的設定：名稱 class-llm，context 8192，parallel 2", *host.services(), restart,
    ]
    clear_behaviour(host.name, "props-status")
    clear_behaviour(host.name, "accept-any-key")

    # 很短的 Key 只遮蔽主機給的值，RISU 自己的字詞照常讀得懂。
    for short, path in (("model", "/[REDACTED]s/local.gguf"), ("llama", _WEIGHTS)):
        in_host(host.name, "sh", "-c", 'echo "$2" > "$1"', "sh", key_file, short)
        host.run("restart")
        assert host.status() == [
            "正在執行：程序、模型與 Key 的檢查都通過。",
            _SAVED.replace(_WEIGHTS, path),
            f"載入的設定：名稱 class-llm，模型 {path}，context 8192，parallel 2",
            *host.services(),
        ], short

    # 名稱與路徑裡含 Key 時遮蔽：保存的、執行中的、兩者的差異，和被拒絕的 deploy 列出的差異。
    in_host(host.name, "sh", "-c", 'echo class > "$1"', "sh", key_file)
    host.run("restart")
    config, other = f"{_APP}/config.json", "/models/class.gguf"
    kept = in_host(host.name, "cat", config)
    in_host(host.name, "sed", "-i", 's/"name": "class-llm"/"name": "class-x"/', config)
    told = host.status()
    for line in (
        "名稱：已保存 [REDACTED]-x；執行中 [REDACTED]-llm",
        f"已保存的設定：引擎 llama.cpp，名稱 [REDACTED]-x，模型 {_WEIGHTS}，context 8192，parallel 2",
        f"載入的設定：名稱 [REDACTED]-llm，模型 {_WEIGHTS}，context 8192，parallel 2",
    ):
        assert line in told, told
    # 看不懂的保存設定會原樣印出那一行：裡面的值也遮蔽。
    in_host(host.name, "sed", "-i", 's/"parallel": 2/"parallel": "class"/', config)
    told = host.status(1)
    assert f"RISU-FACT\tsaved\tllama.cpp\t[REDACTED]-x\t{_WEIGHTS}\t8192\t[REDACTED]" in told, told
    assert "無法判斷狀態：檢查沒有做完。" in told and "parallel：已保存 [REDACTED]；執行中 2" in told, told
    # 被拒絕的 deploy 列出的引擎：認得的名稱照原樣（test_different_settings.py），其他的遮蔽。
    # Key 可以全是數字：引擎不會是數字，太長的數字也不會是 context 或 parallel。
    digits = "1234567890123456"
    in_host(host.name, "sh", "-c", 'echo "$2" > "$1"', "sh", key_file, digits)
    in_host(host.name, "sh", "-c", 'cat > "$1"', "sh", config, input=kept)
    in_host(host.name, "sed", "-i", f's/"engine": "llama.cpp"/"engine": "{digits}"/', config)
    in_host(host.name, "sed", "-i", f's/"parallel": 2/"parallel": {digits}/', config)
    told = host.status(1)
    assert f"RISU-FACT\tsaved\t[REDACTED]\tclass-llm\t{_WEIGHTS}\t8192\t[REDACTED]" in told, told
    assert digits not in "\n".join(told), told
    code, out, err = risu("deploy", *host.host, "--engine", "llama.cpp")
    assert (code, digits in out + err) == (1, False), out + err
    assert "  引擎：已保存 [REDACTED]；這次要求 llama.cpp" in err.splitlines(), out + err
    in_host(host.name, "sh", "-c", 'echo class > "$1"', "sh", key_file)
    in_host(host.name, "sh", "-c", 'cat > "$1"', "sh", config, input=kept)
    in_host(host.name, "cp", _WEIGHTS, other)
    code, out, err = risu("deploy", *host.host, "--model-path", other, "--name", "class-y")
    assert code == 1, out + err
    for line in (
        f"  模型：已保存 --model-path {_WEIGHTS}；這次要求 --model-path /models/[REDACTED].gguf",
        "  名稱：已保存 [REDACTED]-llm；這次要求 [REDACTED]-y",
    ):
        assert line in err.splitlines(), out + err


_BASALT = "/workspace/basalt-llm"


def _configurations(container: str) -> list[str]:
    """主機上 RISU 給 Basalt 的設定檔。"""
    listed = f"find {_BASALT}/run/engine-config -type f"
    return in_host(container, "sh", "-c", listed).decode().splitlines()


def _configuration_of_the_engine(container: str) -> str:
    """執行中的 Basalt 啟動參數裡的那一個設定檔。"""
    (engine,) = pids_named(container, "basalt")
    arguments = in_host(container, "cat", f"/proc/{engine}/cmdline").decode().split("\0")
    (path,) = [a for a in arguments if re.fullmatch(rf"{_BASALT}/run/engine-config/[^/]+\.json", a)]
    return path


def test_basalt_status_and_verify_ask_the_running_engine_and_every_start_has_its_own_configuration(
    new_host, client_key
):
    host = _Deployment(new_host, client_key, "basalt", "/models/local.basalt")
    name = host.name

    def run(command: str, *options: str, expected: int = 0) -> str:
        code, out, err = risu(command, *host.host, *options)
        assert code == expected, (command, out + err)
        return err

    passed = "正在執行：程序、模型與 Key 的檢查都通過。"

    def saved(model: str) -> str:
        return f"已保存的設定：引擎 basalt，名稱 class-llm，模型 {model}，context 8192"

    def loaded(model: str, alias: str = "class-llm", context: int = 8192) -> str:
        return f"載入的設定：名稱 {alias}，模型 {model}，context {context}"

    first = _configuration_of_the_engine(name)
    assert _configurations(name) == [first]
    assert in_host(name, "stat", "-c", "%U %a", f"{_BASALT}/run/engine-config") == b"root 700\n"

    # verify 的回覆檢查：回答開頭有換行、前後有引號照樣算有回答。它用回覆的時限，比其他回答的時限（3 秒）久仍通過。
    set_behaviour(name, "reply-delay", "4")
    sent = len(host.chats())
    assert host.verify(0) == ([_PASSED], [_PROGRESS])
    clear_behaviour(name, "reply-delay")
    asked = [(chat["max_tokens"], chat["reasoning_field"], chat["stream"]) for chat in host.chats()[sent:]]
    assert asked == [(512, "none", False)]
    # 回了 HTTP 200 不算通過，要有回答的文字；別的字串裡長得像 content 欄位的文字不算。
    for message, reason in (
        ({"content": " \n\t\r\n "}, "模型的回覆是空的。"),
        ({"reasoning_content": '先想："content": "x"', "content": None},
         "模型在 512 tokens 內只給了推理文字，沒有給出回答。請換另一個模型。"),
        (None, "看不懂模型的回覆。"),
    ):
        answer = {"choices": [] if message is None else [{"message": message}]}
        set_behaviour(name, "reply-text", json.dumps(answer, ensure_ascii=False))
        assert host.verify() == ([f"回覆檢查沒有通過：{reason}"], [_PROGRESS, "[ERROR] 回覆檢查沒有通過。"])
        clear_behaviour(name, "reply-text")

    # 引擎要讀的 Key 副本寫不出來：switch 在寫好這次的設定檔之後、停止服務之前失敗。
    blocked = f"{_BASALT}/secrets/engine-api-key.txt.tmp"

    def left() -> tuple:
        return service_pids(name), in_host(name, "sha256sum", first, f"{_BASALT}/risu.env")

    before = left()
    in_host(name, "mkdir", blocked)
    run(
        "switch", "--engine", "basalt", "--model-path", "/models/local.basalt", "--context", "4096",
        expected=1,
    )
    assert left() == before
    # 失敗的 switch 寫下的設定檔不是執行中引擎讀的那一個：context 照舊是 8192。
    assert host.status() == [passed, saved("/models/local.basalt"), loaded("/models/local.basalt"), *host.services()]

    # 下一次啟動用新的設定檔；舊服務結束之後，之前啟動的設定檔都刪除。別人放在那裡的檔案不動。
    in_host(name, "rmdir", blocked)
    copies = [f"{_BASALT}/run/config.old.json", f"{_BASALT}/run/risu-config.8k-bak.json"]
    for copy in copies:
        in_host(name, "cp", first, copy)
    run("restart")
    in_host(name, "ls", *copies)
    second = _configuration_of_the_engine(name)
    assert second != first
    assert _configurations(name) == [second]

    # 設定檔建不出來，或寫不進去：以一句說明結束，服務沒有停止。
    wrapper = 'case "$1" in */run/engine-config/*) {};; esac\nexec /usr/bin/mktemp "$@"'
    running = service_pids(name)
    for failure, path in (
        ("exit 1", f"{_BASALT}/run/engine-config/XXXXXX.json"), ("echo /dev/full; exit 0", "/dev/full"),
    ):
        install(name, "/usr/local/bin/mktemp", wrapper.format(failure))
        told = run("restart", expected=1).splitlines()
        assert f"[ERROR] 寫不出引擎的設定檔：{path}。服務沒有停止。" in told, told
        assert service_pids(name) == running
    in_host(name, "rm", "/usr/local/bin/mktemp")

    # 路徑有中文，開頭是 //，中間有 /./ 與 ..：引擎回報整理過的路徑，指的是同一個檔。
    typed, tidied = "//models/./課堂/../課堂/模型.basalt", "//models/課堂/模型.basalt"
    in_host(name, "sh", "-c", "mkdir -p /models/課堂 && cp /models/local.basalt /models/課堂/模型.basalt")
    host.run("switch", "--engine", "basalt", "--model-path", typed)
    assert host.status() == [passed, saved(typed), loaded(tidied), *host.services()]

    # 換成路徑、名稱與 context 都不同的模型，再把原來的 risu.env 放回去：執行中的仍是換過的。
    record = f"{_BASALT}/risu.env"
    kept = in_host(name, "cat", record)
    host.run("switch", "--engine", "basalt", "--model-path", "/models/local.basalt", "--name", "course",
             "--context", "4096")
    in_host(name, "sh", "-c", 'cat > "$1"', "sh", record, input=kept)
    assert host.status() == [
        "和保存的設定不同：執行中的模型或設定不是已保存的。",
        "名稱：已保存 class-llm；執行中 course",
        f"模型：已保存 {typed}；執行中 /models/local.basalt",
        "context：已保存 8192；執行中 4096",
        saved(typed), loaded("/models/local.basalt", "course", 4096), *host.services(),
        f"載入已保存的設定：{host.command('restart')}",
    ]
    # verify 指出模型檢查，不做回覆檢查。
    sent = len(host.chats())
    assert host.verify() == (
        [
            "模型檢查沒有通過：名稱：已保存 class-llm；執行中 course",
            f"模型檢查沒有通過：模型：已保存 {typed}；執行中 /models/local.basalt",
            "模型檢查沒有通過：context：已保存 8192；執行中 4096",
        ],
        ["[ERROR] 模型檢查沒有通過。"],
    )
    assert len(host.chats()) == sent
    host.run("restart")  # 照那個指令做，保存的與執行中的又相同

    # 引擎不回答模型的查詢：是沒有回應。
    again = [f"稍後再看一次：{host.command('status')}", f"一直這樣時重新啟動：{host.command('restart')}"]
    facts = [saved(typed), *host.services()]
    set_behaviour(name, "props-delay", "held")
    assert host.status() == [_NO_ANSWER, "推論引擎沒有回答模型的查詢。", *facts, *again]
    clear_behaviour(name, "props-delay")

    # 回了錯誤：無法判斷，不算沒有回應。
    set_behaviour(name, "props-status", "500")
    assert host.status(1) == [_UNKNOWN, "推論引擎以 HTTP 500 回應，無法得知載入的模型。", *facts, *again]
    assert host.verify() == (
        ["模型檢查沒有通過：推論引擎以 HTTP 500 回應，無法得知載入的模型。"], ["[ERROR] 模型檢查沒有通過。"],
    )
    clear_behaviour(name, "props-status")

    # 回答裡沒有路徑：看不懂，不說「不同」。
    set_behaviour(name, "props-text", '{"model_alias": "class-llm"}')
    unread = "看不懂推論引擎的回答，無法得知載入的模型。"
    told = [_UNKNOWN, unread, saved(typed), "載入的設定：名稱 class-llm，context 8192", *host.services(), *again]
    assert host.status(1) == told
    clear_behaviour(name, "props-text")

    # 回答完整，但引擎說它沒有載入模型，或名稱含跳脫字元：看不懂，不說「不同」。
    for answer, answered in (
        ({"model_alias": "class-llm", "model_path": typed, "is_sleeping": True}, loaded(typed)),
        ({"model_alias": 'class"llm', "model_path": typed}, f"載入的設定：模型 {typed}，context 8192"),
    ):
        set_behaviour(name, "props-text", json.dumps(answer, ensure_ascii=False))
        assert host.status(1) == [_UNKNOWN, unread, saved(typed), answered, *host.services(), *again]
        clear_behaviour(name, "props-text")

    # Gateway 以 503 回應帶有效 Key 的模型清單查詢：是沒有回應。
    set_behaviour(name, "models-status", "503")
    facts = [saved(typed), loaded(tidied), *host.services()]
    assert host.status() == [_NO_ANSWER, "Gateway 以 HTTP 503 回應模型清單的查詢。", *facts, *again]
    assert host.verify() == (
        ["Key 檢查沒有通過：Gateway 以 HTTP 503 回應模型清單的查詢。"], ["[ERROR] Key 檢查沒有通過。"],
    )
    clear_behaviour(name, "models-status")
    # 暫停的 Gateway 仍握著監聽的 port，但什麼請求都不回。
    (gateway,) = pids_named(name, "caddy*")
    send_signal(name, gateway, "STOP")
    try:
        unconfirmed = "Gateway 沒有回應測試用的請求，無法確認它有沒有檢查 API Key。"
        assert host.status() == [_NO_ANSWER, unconfirmed, *facts, *again]
    finally:
        send_signal(name, gateway, "CONT")

    # 引擎結束：部分執行。
    model = "/models/local.basalt"
    host.run("switch", "--engine", "basalt", "--model-path", model)
    host.kill_the_engine()
    (gateway,) = pids_named(name, "caddy*")
    partly = [_PARTLY, "推論引擎沒有在執行。", _NOT_ASKED, saved(model), f"Gateway：PID {gateway}，port 18081"]
    assert host.status() == [*partly, f"重新啟動：{host.command('restart')}"]
    # verify 指出程序檢查，不做模型與回覆檢查。
    assert host.verify() == (
        ["程序檢查沒有通過：推論引擎沒有在執行。", f"看原因與下一步：{host.command('status')}"], ["[ERROR] 程序檢查沒有通過。"]
    )

    # 保存的模型檔不完好：不給 restart，改給停止與重新載入。
    in_host(name, "touch", "-d", "2001-02-03 04:05:06", model)
    switch = command_words(host.machine, client_key, "switch", "--engine", "basalt", "--model-path", model)
    assert host.status() == [
        *partly,
        "已保存的模型檔，大小或修改時間和載入時不同。switch 會載入這個路徑現在的檔案。",
        f"先停止服務：{host.command('stop')}",
        f"重新載入模型：{command_text(['risu', *switch])}",
    ]

    run("stop")
    in_host(name, "ls", *copies)
    assert host.status() == [_STOPPED, _NOT_ASKED, saved(model)]
    assert _configurations(name) == []

    # 設定檔的資料夾是連到別處的連結時，不清理那邊的檔案。
    away = "/root/elsewhere/config.json"
    move = 'mkdir "$1" && touch "$2" && rmdir "$3" && ln -s "$1" "$3"'
    in_host(name, "sh", "-c", move, "sh", "/root/elsewhere", away, f"{_BASALT}/run/engine-config")
    run("stop")
    in_host(name, "ls", away)


def test_basalt_status_and_verify_say_which_part_of_the_key_check_failed_and_status_names_leftovers(
    new_host, client_key
):
    host = _Deployment(new_host, client_key, "basalt", "/models/local.basalt")
    name, record = host.name, f"{_BASALT}/risu.env"

    # 保存的設定不在，服務還在：是殘留服務，印出的 stop 指令可以直接執行。
    in_host(name, "mv", record, "/root/risu.env")
    conclusion, step = host.status()
    assert conclusion == "殘留服務：Basalt 沒有保存的設定，但 RISU 啟動的服務還在執行。"
    program, *words = shlex.split(step.removeprefix("停止它們："))
    assert (program, words) == ("risu", command_words(host.machine, client_key, "stop", "--engine", "basalt")), step
    code, out, err = risu(*words)
    assert code == 0, out + err
    assert service_pids(name) == [[], [], [], []]
    in_host(name, "mv", "/root/risu.env", record)

    # 引擎的 port 被別的程式占用：說出 port、PID 與程式，要先處理它；Gateway 還在，它收不到任何請求。
    host.run("restart")
    host.kill_the_engine()
    foreign = start_foreign(name, 18080)
    (gateway,) = pids_named(name, "caddy*")
    assert host.status() == [
        _PARTLY,
        "推論引擎沒有在執行。",
        f"Port 18080 被別的程式占用：python3（PID {foreign}）。",
        _NOT_ASKED,
        "推論引擎的 port 被別的程式占用，所以沒有檢查 Gateway 有沒有檢查 API Key。",
        "已保存的設定：引擎 basalt，名稱 class-llm，模型 /models/local.basalt，context 8192",
        f"Gateway：PID {gateway}，port 18081",
        "先處理占用 port 的那個程式，再做下面的步驟。",
        f"重新啟動：{host.command('restart')}",
    ]
    assert foreign_received(name, 18080) == []

    # Key 檢查的各部分：每次以這個部署自己的 Gateway 設定改一處。
    end_foreign(name, foreign)
    host.run("restart")
    own = in_host(name, "cat", f"{_BASALT}/caddy/Caddyfile").decode()
    model = "/models/local.basalt"
    saved = f"已保存的設定：引擎 basalt，名稱 class-llm，模型 {model}，context 8192"
    loaded = f"載入的設定：名稱 class-llm，模型 {model}，context 8192"
    stop = f"先停止服務：{host.command('stop')}"
    refusal = '        respond @unauthorized "Unauthorized" 401\n'
    assert own.count(refusal) == 1

    def opened(request: str) -> list[str]:
        return [
            "Key 檢查沒有通過：",
            f"Gateway 沒有檢查 API Key：帶錯誤 Key 的{request}請求得到 HTTP 200，不是 401。",
            saved, loaded, *host.services(), stop,
        ]

    # 只多放行帶錯 Key 的對話請求。
    let_through = (
        '        @wrong {\n            method POST\n'
        '            header Authorization "Bearer invalid-class-test-key"\n        }\n        respond @wrong 200\n'
    )
    replace_gateway(name, own.replace(refusal, let_through + refusal), family="basalt")
    assert host.status() == opened("對話")
    assert host.verify() == (
        ["Key 檢查沒有通過：Gateway 沒有檢查 API Key：帶錯誤 Key 的對話請求得到 HTTP 200，不是 401。", stop],
        ["[ERROR] Key 檢查沒有通過。"],
    )

    # 只多放行改一個字的 Key。這樣的 Key 含有有效的 Key，只在引擎監聽時送。
    key = in_host(name, "cat", f"{_BASALT}/secrets/api-key.txt").decode().strip()
    altered = f'        @altered header Authorization "Bearer {key}x"\n        respond @altered 200\n'
    replace_gateway(name, own.replace(refusal, altered + refusal), family="basalt")
    told = host.status()
    assert told == opened("模型清單")
    assert shows_no_key("\n".join(told), key)

    # 引擎不在：那把 Key 沒有送出，所以不說 Gateway 沒有檢查 Key。
    host.kill_the_engine()
    (gateway,) = pids_named(name, "caddy*")
    partly = [_PARTLY, "推論引擎沒有在執行。", _NOT_ASKED]
    assert host.status() == [
        *partly, saved, f"Gateway：PID {gateway}，port 18081", f"重新啟動：{host.command('restart')}",
    ]
    # 引擎不在，Gateway 連沒帶 Key 的請求都回 200。
    gateway = replace_gateway(name, "{\n\tadmin off\n}\nhttp://:18081 {\n\trespond 200\n}\n", family="basalt")
    assert host.status() == [
        *partly,
        "Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
        saved, f"Gateway：PID {gateway}，port 18081", stop,
    ]
    assert host.verify() == (
        [
            "程序檢查沒有通過：推論引擎沒有在執行。",
            "Key 檢查沒有通過：Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
            stop,
        ],
        ["[ERROR] 程序檢查、Key 檢查沒有通過。"],
    )
    host.run("restart")

    def failed(*reasons: str) -> list[str]:
        restart = f"重新啟動：{host.command('restart')}"
        return ["Key 檢查沒有通過：", *reasons, saved, loaded, *host.services(), restart]

    def verify_says(reason: str) -> None:
        assert host.verify() == ([f"Key 檢查沒有通過：{reason}"], ["[ERROR] Key 檢查沒有通過。"])

    # Gateway 對 API 以外的路徑回 200。
    assert own.count('respond "Not Found" 404') == 1
    replace_gateway(name, own.replace('respond "Not Found" 404', 'respond "Found" 200'), family="basalt")
    assert host.status() == failed("/ 不是 API 的路徑，Gateway 卻回應 HTTP 200，不是 404。")
    verify_says("/ 不是 API 的路徑，Gateway 卻回應 HTTP 200，不是 404。")
    replace_gateway(name, own, family="basalt")

    set_behaviour(name, "accept-any-key")
    assert host.status() == failed("推論引擎沒有以 401 或 403 拒絕錯誤的 Key（HTTP 200）。")
    verify_says("推論引擎沒有以 401 或 403 拒絕錯誤的 Key（HTTP 200）。")
    clear_behaviour(name, "accept-any-key")

    # Key 檔換成另一把可用的 Key，執行中的服務仍是原來的。
    key_file, other_key = f"{_BASALT}/secrets/api-key.txt", "another_made_up_key_2026"
    write_key = 'echo "$2" > "$1"'
    in_host(name, "sh", "-c", write_key, "sh", key_file, other_key)
    told = host.status()
    assert told == [
        "Key 檢查沒有通過：",
        "推論引擎不接受 API Key 檔現在的 Key（HTTP 401），無法得知載入的模型。",
        "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。",
        saved, *host.services(), f"重新啟動：{host.command('restart')}",
    ]
    assert shows_no_key("\n".join(told), key, other_key)
    out, err = host.verify()
    assert (out, err) == (
        [
            "模型檢查沒有通過：推論引擎不接受 API Key 檔現在的 Key（HTTP 401），無法得知載入的模型。",
            "Key 檢查沒有通過：帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。",
        ],
        ["[ERROR] 模型檢查、Key 檢查沒有通過。"],
    )
    assert shows_no_key("\n".join(out + err), key, other_key)
    # 很短的 Key 只遮蔽主機給的值，RISU 自己的字詞照常讀得懂。
    in_host(name, "sh", "-c", write_key, "sh", key_file, "basalt")
    host.run("restart")
    told = host.status()
    hidden = "/models/local.[REDACTED]"
    assert told == [
        "正在執行：程序、模型與 Key 的檢查都通過。",
        saved.replace(model, hidden), loaded.replace(model, hidden), *host.services(),
    ]
    assert shows_no_key("\n".join(told), key, other_key)
