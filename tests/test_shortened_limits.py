"""縮短的時間限制確實生效。CLI 不提供這些限制，測試由容器的 SSH 環境變數設定。"""

from concurrent.futures import ThreadPoolExecutor

import pytest

from probes import (
    ENGINE_PORT, GATEWAY_PORT, assert_line_with_start_time, clear_behaviour, clock, date, events, in_host,
    listening_ports, pids_named, refused, send_signal, set_behaviour, wait_until_gone, watching_sigterm,
)
from risu_cli import risu, start_risu, ssh_options

# 斷言範圍的容許誤差（秒）。「早」是起點比限制實際起算晚一點；「晚」是指令收尾與排程的延遲。
_EVENT_EARLY = 0.5  # 起點是替身記下的事件
# 起點是輪詢看到的 SIGTERM。觀察者在 stop 之前就在看，看到的時間最多比送出晚一個輪詢間隔，量到的值偏短。
_SIGNAL_EARLY = 0.5
_LOAD_LATE = 12
_REPLY_LATEST = 9  # 回覆限制 4 秒的總上限，要低於沒有指定時的 10 秒請求逾時
_STREAM_LIMIT = 12  # 串流的上限是 RISU_ANSWER_LIMIT_SECONDS；和回覆限制不同，用錯哪一個都看得出來
_STREAM_LATE = 5
_ENGINE_LATE = 10
_GATEWAY_LATE = 6  # 3 + 6 低於引擎那段的下限 9.5，兩個寬限時間用錯就會有一段失敗

# llama.cpp 與 Basalt 各走一支部署腳本。
_BOTH_SCRIPTS = pytest.mark.parametrize(
    "engine, stand_in, model",
    [
        pytest.param("llama.cpp", "llama-server", "/models/local.gguf", id="llama.cpp"),
        pytest.param("basalt", "basalt", "/models/local.basalt", id="basalt"),
    ],
)


# 兩支腳本因為超過載入限制而放棄時的訊息。
_LOAD_GIVE_UP = {"llama.cpp": "就緒檢查逾時（4s）", "basalt": "等了 4 秒模型仍未載入完成"}


@_BOTH_SCRIPTS
def test_a_shortened_load_limit_is_obeyed(new_host, client_key, engine, stand_in, model):
    machine = new_host(environment={"RISU_LOAD_LIMIT_SECONDS": "4"})
    set_behaviour(machine.container, "never-listen")

    # 引擎永遠不監聽；不照限制做的話，指令會超過這裡的等待時間。
    run = start_risu("deploy", *ssh_options(machine, client_key), "--engine", engine, "--model-path", model)
    code, out, err = run.wait(40)
    ended = clock(machine.container)

    assert code == 1, out + err
    assert _LOAD_GIVE_UP[engine] in out + err, out + err
    (started,) = [e["time"] for e in events(machine.container, stand_in) if e["event"] == "started"]
    assert 4 - _EVENT_EARLY <= ended - started <= 4 + _LOAD_LATE, ended - started


def _verify_with_a_held_answer(container: str, host: list[str], stand_in: str, behaviour: str, streaming: bool):
    """讓替身拖住一種對話回覆後執行 verify。

    回傳從替身收到該請求到指令結束的秒數，以及指令的 (exit status, stdout, stderr)。
    """
    set_behaviour(container, behaviour, "60")
    since = clock(container)
    answer = start_risu("verify", *host).wait(40)
    ended = clock(container)
    (asked,) = [
        e["time"] for e in events(container, stand_in)
        if e["event"] == "chat" and e["stream"] == streaming and e["time"] > since
    ]
    clear_behaviour(container, behaviour)
    return ended - asked, answer


# 停止服務不可以改動的檔案：模型、保存的設定與 Key。
_KEPT = {
    "llama.cpp": [
        "/models/local.gguf", "/workspace/student-llm/config.json", "/workspace/student-llm/secrets/api-key.txt",
    ],
    "basalt": [
        "/models/local.basalt", "/workspace/basalt-llm/risu.env", "/workspace/basalt-llm/secrets/api-key.txt",
    ],
}


# stop 會刪除的 Gateway 程序紀錄與引擎讀的 Key 副本。
_NOT_REMOVABLE = {
    "llama.cpp": ["/workspace/student-llm/run/caddy.json", "/workspace/student-llm/secrets/engine-api-key.txt"],
    "basalt": ["/workspace/basalt-llm/run/caddy.pid", "/workspace/basalt-llm/secrets/engine-api-key.txt"],
}


def _while_paused(container: str, host: list[str], pid: int, command: str, meanwhile=lambda: None):
    """暫停 pid 後執行 risu command，它收到 SIGTERM 之後呼叫 meanwhile。

    回傳從 SIGTERM 到 pid 結束的秒數，以及指令的 (exit status, stdout, stderr)。
    """
    send_signal(container, pid, "STOP")
    with watching_sigterm(container, pid) as sigterm_time, ThreadPoolExecutor(1) as watcher:
        run = start_risu(command, *host)
        try:
            asked = sigterm_time()
            gone = watcher.submit(wait_until_gone, container, pid)
            meanwhile()
            elapsed = gone.result() - asked
            return elapsed, run.wait(60)
        finally:
            run.kill()
            send_signal(container, pid, "CONT")


def _assert_announced(err: str, label: str, program: str, pid: int, grace: int) -> None:
    (waiting,) = [line for line in err.splitlines() if line.startswith(f"正在停止{label}：")]
    assert f"{program}（PID {pid}）" in waiting and waiting.endswith(f"，最多等 {grace} 秒。"), err
    forced = [line for line in err.splitlines() if "強制結束" in line]
    assert any(f"{program}（PID {pid}）" in line for line in forced), err


def _assert_all_stopped(container: str, stand_in: str) -> None:
    for name in (stand_in, "engine-worker", "caddy*"):
        assert pids_named(container, name) == [], name
    assert not {ENGINE_PORT, GATEWAY_PORT} & listening_ports(container)


def _unwilling_services_are_ended(container: str, host: list[str], engine: str, stand_in: str) -> None:
    """引擎或 Gateway 不肯結束：寬限時間過後強制結束，連同不理會要求的子程序。"""

    def kept() -> bytes:
        return in_host(container, "sha256sum", *_KEPT[engine])

    def pids() -> tuple[int, int, int]:
        (engine_pid,) = pids_named(container, stand_in)
        (worker,) = pids_named(container, "engine-worker")
        (gateway,) = pids_named(container, "caddy*")
        return engine_pid, worker, gateway

    engine_pid, worker, _ = pids()
    files, earliest = kept(), date(container)

    def others_are_told_of_the_stop() -> None:
        # 第二個 stop 要先試：status 向引擎發問，可能到引擎結束才回來，那時第一個 stop 已經做完。
        refused(container, host, "risu stop（Basalt）正在這台主機上執行", earliest, "stop")
        code, out, err = risu("status", *host)
        assert code == 0, out + err
        assert len([line for line in out.splitlines() if "進行中" in line]) == 1, out
        assert_line_with_start_time(container, out, "操作進行中：stop（Basalt），開始時間 ", earliest)
        # 服務在查詢途中結束，不說成執行中的服務沒有回答。
        assert "推論引擎沒有回答模型的查詢。" not in out.splitlines(), out

    # 停不下來的引擎：Basalt 用 stop，另一支用 restart。
    command, meanwhile = ("stop", others_are_told_of_the_stop) if engine == "basalt" else ("restart", lambda: None)
    elapsed, (code, out, err) = _while_paused(container, host, engine_pid, command, meanwhile)
    assert code == 0, out + err
    assert 10 - _SIGNAL_EARLY <= elapsed < 10 + _ENGINE_LATE, elapsed
    _assert_announced(err, "引擎", stand_in, engine_pid, 10)

    if command == "stop":
        _assert_all_stopped(container, stand_in)
        assert kept() == files
        code, out, err = risu("stop", *host)
        assert code == 0, out + err
        code, out, err = risu("restart", *host)
        assert code == 0, out + err
    new_engine, new_worker, gateway_pid = pids()
    assert new_engine != engine_pid and new_worker != worker
    engine_pid, worker = new_engine, new_worker

    # 停不下來的 Gateway；等它的期間引擎結束了，留下的子程序仍要結束。
    def engine_ends_while_the_gateway_is_waited_for() -> None:
        send_signal(container, engine_pid, "KILL")
        wait_until_gone(container, engine_pid)
        assert pids_named(container, "engine-worker") == [worker]

    files = kept()
    elapsed, (code, out, err) = _while_paused(
        container, host, gateway_pid, "stop", engine_ends_while_the_gateway_is_waited_for
    )
    assert code == 0, out + err
    assert 3 - _SIGNAL_EARLY <= elapsed < 3 + _GATEWAY_LATE, elapsed
    _assert_announced(err, " Gateway", "caddy-2.11.9", gateway_pid, 3)
    _assert_all_stopped(container, stand_in)
    assert kept() == files

    # 刪不掉的程序紀錄與 Key 副本：服務照樣停止，逐一說明。
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    for path in _NOT_REMOVABLE[engine]:
        in_host(container, "sh", "-c", 'rm -f "$1" && mkdir "$1" && : > "$1/content"', "sh", path)
    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    _assert_all_stopped(container, stand_in)
    assert all(path in err for path in _NOT_REMOVABLE[engine]), err
    assert kept() == files


@_BOTH_SCRIPTS
def test_shortened_reply_limit_and_grace_periods_are_obeyed(new_host, client_key, engine, stand_in, model):
    machine = new_host(environment={
        "RISU_REPLY_LIMIT_SECONDS": "4", "RISU_ENGINE_GRACE_SECONDS": "10", "RISU_GATEWAY_GRACE_SECONDS": "3",
        "RISU_ANSWER_LIMIT_SECONDS": str(_STREAM_LIMIT),
    })
    container, host = machine.container, ssh_options(machine, client_key)
    # 引擎多開一個不理會 SIGTERM 的子程序。
    set_behaviour(container, "worker")
    code, out, err = risu("deploy", *host, "--engine", engine, "--model-path", model)
    assert code == 0, out + err

    # 健康的 Deployment 之後才讓引擎延遲回覆。
    elapsed, (code, out, err) = _verify_with_a_held_answer(
        container, host, stand_in, "reply-delay", streaming=False
    )
    assert code == 1, out + err
    assert 4 - _EVENT_EARLY <= elapsed <= _REPLY_LATEST, elapsed
    assert out.splitlines() == ["回覆檢查沒有通過：對話請求沒有得到完整的回應。"], out + err
    if engine == "basalt":
        assert "[ERROR] 回覆檢查沒有通過。請看 /workspace/basalt-llm/logs/basalt.log" in err.splitlines(), out + err
    else:
        # 這支腳本的 verify 接著送一個串流請求：沒有等到只是警告。
        elapsed, (code, out, err) = _verify_with_a_held_answer(
            container, host, stand_in, "stream-delay", streaming=True
        )
        assert code == 0, out + err
        assert any(line.startswith("警告：沒有確認串流回覆") for line in err.splitlines()), err
        assert _STREAM_LIMIT - _EVENT_EARLY <= elapsed <= _STREAM_LIMIT + _STREAM_LATE, elapsed

    _unwilling_services_are_ended(container, host, engine, stand_in)


def test_stop_gives_a_vllm_worker_the_engine_grace_period(new_host, client_key):
    machine = new_host(environment={"RISU_ENGINE_GRACE_SECONDS": "30"})
    container, host = machine.container, ssh_options(machine, client_key)
    # 工作程序收到要求後 23 秒才自己結束；引擎寬限是 30 秒。
    set_behaviour(container, "linger", "23")
    code, out, err = risu("deploy", *host, "--engine", "vllm", "--model-path", "/models/local-transformers")
    assert code == 0, out + err

    def worker_and_supervisor() -> tuple[int, int]:
        (worker,) = pids_named(container, "vllm")
        read_parent = "sed -n 's/^PPid:[[:space:]]*//p' /proc/$1/status"
        return worker, int(in_host(container, "sh", "-c", read_parent, "sh", str(worker)))

    worker, supervisor = worker_and_supervisor()
    since = clock(container)
    with ThreadPoolExecutor(1) as watcher:
        gone = watcher.submit(wait_until_gone, container, worker)
        code, out, err = start_risu("stop", *host).wait(90)
        ended = gone.result()

    (ending,) = [e["time"] for e in events(container, "vllm") if e["event"] == "ending" and e["time"] > since]
    assert ended - ending >= 23, ended - ending
    assert code == 0, out + err
    assert "強制結束" not in err, err
    assert pids_named(container, "vllm") == pids_named(container, "caddy*") == []
    assert in_host(container, "sh", "-c", 'test -e "/proc/$1" || echo gone', "sh", str(supervisor)) == b"gone\n"
    assert not {ENGINE_PORT, GATEWAY_PORT} & listening_ports(container)

    # 監管程序自己的強制結束：不經 stop，直接要它結束；暫停的工作程序到寬限時間過後才被結束。
    clear_behaviour(container, "linger")
    code, out, err = risu("restart", *host)
    assert code == 0, out + err
    worker, supervisor = worker_and_supervisor()
    send_signal(container, worker, "STOP")
    since = clock(container)
    send_signal(container, supervisor, "TERM")
    ended = wait_until_gone(container, worker)
    wait_until_gone(container, supervisor)
    assert 30 <= ended - since < 40, ended - since
