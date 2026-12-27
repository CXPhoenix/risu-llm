"""RISU 只把自己啟動的程序當成自己的服務：真的 risu、sshd 與 Caddy，引擎是替身。"""

import json
import shlex
import subprocess
import time
from contextlib import contextmanager

import pytest

from probes import (
    GATEWAY_PORT, clear_behaviour, clock, end_foreign, ended_children, events, file_hashes, foreign_received, in_host,
    install, listening_ports, pids_named, send_signal, set_behaviour, shows_no_key, start_foreign, wait_until_gone,
    workspace_state,
)
from risu_cli import command_text, command_words, risu, start_risu, ssh_options

_RECORD = "/workspace/student-llm/run/llama.json"
_PARTLY = "部分執行：推論引擎與 Gateway 沒有都正常執行。"

# 現有格式的紀錄：PID、參數與啟動時間是那個程序的；第三個參數加到啟動時間上。
_RECORD_OF = r"""
import json, sys
from pathlib import Path

process, record = Path("/proc", sys.argv[1]), Path(sys.argv[2])
start = (process / "stat").read_text().rpartition(") ")[2].split()[19]
cmd = [part.decode() for part in (process / "cmdline").read_bytes().split(b"\0") if part]
identity = {"start": str(int(start) + int(sys.argv[3])), "cmd": cmd}
record.write_text(json.dumps({"pid": int(sys.argv[1]), "identity": identity}, indent=2) + "\n")
"""

# 參數與環境都是空的程序：正在結束的程序在核心釋放它的記憶體後就是這個樣子。程式由 stdin 讀入。
_WITHOUT_ARGUMENTS = r"""
echo 'import time; time.sleep(600)' > /tmp/sleep.py
python3 -c 'import ctypes; none = (ctypes.c_char_p * 1)(None)
ctypes.CDLL(None).execve(b"/usr/bin/python3", none, none)' < /tmp/sleep.py >/dev/null 2>&1 &
while [ -n "$(tr -d '\0' < /proc/$!/cmdline)" ]; do sleep 0.1; done
echo $!
"""


def test_a_record_that_points_at_another_process_never_reaches_it(new_host, client_key):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)

    def run(command: str, *options: str) -> str:
        code, out, err = risu(command, *host, *options)
        assert code == 0, (command, out + err)
        return out

    run("deploy", "--model-path", "/models/local.gguf")
    run("stop")
    # 不是 RISU 啟動的程序，參數裡有 RISU 的資料夾；收到 SIGTERM 會記下來，不結束。
    other = in_host(name, "sh", "-c", """
        bash -c 'trap "echo TERM >> /tmp/other.log" TERM; while :; do sleep 0.2; done' \\
            llama-server /workspace/student-llm/secrets/api-key.txt >/dev/null 2>&1 &
        echo $!
    """).decode().strip()

    def another_start_time() -> None:
        in_host(name, "python3", "-", other, _RECORD, "1", input=_RECORD_OF.encode())

    def damaged() -> None:
        in_host(name, "sh", "-c", 'cat > "$1"', "sh", _RECORD, input=f'{{"pid": {other}, "identity"'.encode())

    for write_record in (another_start_time, damaged):
        write_record()
        told = run("status").splitlines()
        assert told[0] == "已停止：推論引擎與 Gateway 都沒有在執行。", told
        assert not any(line.startswith("推論引擎：PID") for line in told), told
        code, out, err = risu("verify", *host)
        assert code == 1, (write_record.__name__, out + err)
        restart = command_text(["risu", *command_words(machine, client_key, "restart", "--engine", "llama.cpp")])
        assert out.splitlines() == [
            "程序檢查沒有通過：推論引擎沒有在執行。", "程序檢查沒有通過：Gateway 沒有在執行。", f"重新啟動：{restart}",
        ], err
        assert "[ERROR] 程序檢查沒有通過。" in err.splitlines(), out + err
        run("stop")
        # 紀錄還在：不必先清理就能啟動。stop 會刪掉紀錄，所以再放一次。
        write_record()
        run("restart")
        state = in_host(name, "sh", "-c", 'cat /tmp/other.log 2>/dev/null; kill -0 "$1" && echo alive', "sh", other)
        assert state == b"alive\n", (write_record.__name__, state)
        run("stop")

    # 紀錄的 PID 與啟動時間都相同、參數是空的：是同一個程序，還沒結束。
    ending = in_host(name, "sh", "-c", _WITHOUT_ARGUMENTS).decode().strip()
    in_host(name, "python3", "-", ending, _RECORD, "0", input=_RECORD_OF.encode())
    told = run("status").splitlines()
    assert told[0] == _PARTLY and f"推論引擎：PID {ending}，port 18080" in told, told
    in_host(name, "sh", "-c", 'kill -KILL "$1"; rm "$2"', "sh", ending, _RECORD)

    # 引擎的 port 被別的程式占用：說出 port、PID 與程式，要先處理它；它收不到任何請求。
    run("restart")
    (engine,) = pids_named(name, "llama-server")
    send_signal(name, engine, "KILL")
    wait_until_gone(name, engine)
    foreign = start_foreign(name, 18080)
    told = run("status").splitlines()
    restart = command_text(["risu", *command_words(machine, client_key, "restart", "--engine", "llama.cpp")])
    assert told[0] == _PARTLY and f"Port 18080 被別的程式占用：python3（PID {foreign}）。" in told, told
    assert "推論引擎的 port 被別的程式占用，所以沒有檢查 Gateway 有沒有檢查 API Key。" in told, told
    assert told[-2:] == ["先處理占用 port 的那個程式，再做下面的步驟。", f"重新啟動：{restart}"], told
    assert foreign_received(name, 18080) == [], told
    # 程式名稱是主機給的值：和 API Key 檔的 Key 相同時不顯示。
    key_file = "/workspace/student-llm/secrets/api-key.txt"
    key = in_host(name, "cat", key_file)
    in_host(name, "sh", "-c", 'echo python3 > "$1"', "sh", key_file)
    told = run("status").splitlines()
    assert f"Port 18080 被別的程式占用：[REDACTED]（PID {foreign}）。" in told, told
    assert foreign_received(name, 18080) == [], told
    in_host(name, "sh", "-c", 'cat > "$1"', "sh", key_file, input=key)
    end_foreign(name, foreign)
    run("stop")

    # Gateway 的 port 被別的程式占用：status 照樣回答並說出它，它收不到任何請求。
    run("restart")
    _kill(name, *pids_named(name, "caddy*"))
    foreign = start_foreign(name, 18081)
    told = run("status").splitlines()
    assert told[0] == _PARTLY and f"Port 18081 被別的程式占用：python3（PID {foreign}）。" in told, told
    assert foreign_received(name, 18081) == [], told
    end_foreign(name, foreign)
    run("stop")

    # 讀不到紀錄裡的程序：不能說它不是服務，紀錄與服務都不動。用讀環境與參數時失敗的 grep 造出這個情形。
    run("restart")
    services = pids_named(name, "llama-server"), pids_named(name, "caddy*")
    assert all(services), services
    install(name, "/usr/local/bin/grep", 'case "$*" in */cmdline*|*/environ*) exit 2 ;; esac\nexec /usr/bin/grep "$@"')
    # status 說原因，以 1 結束。
    code, out, err = risu("status", *host)
    assert code == 1 and "讀不到程序" in err and "[ERROR] 無法判斷服務的狀態。" in err.splitlines(), out + err
    code, out, err = risu("stop", *host)
    in_host(name, "rm", "/usr/local/bin/grep")
    assert code == 1, out + err
    (engine,), (gateway,) = services
    for pid in (gateway, engine):
        assert f"[ERROR] 讀不到程序 {pid} 的狀態；服務可能仍在執行，紀錄已保留。" in err.splitlines(), out + err
    assert (pids_named(name, "llama-server"), pids_named(name, "caddy*")) == services
    in_host(name, "test", "-s", _RECORD, "-a", "-s", "/workspace/student-llm/run/caddy.json")


_STOP_HINT = "這個部署的 Gateway 仍在執行，要停止它："
_NOT_SHOWN = "，這台主機沒有顯示是哪個程式。"


@pytest.mark.parametrize(
    "engine, model_path, app, options, marked",
    [
        # 標記不屬於任何家族：有 RISU_SERVICE 不代表是 RISU 啟動的。
        pytest.param(
            "basalt", "/models/local.basalt", "/workspace/basalt-llm", (), ("env", "RISU_SERVICE=other"),
            id="basalt",
        ),
        # 這個家族的標記，但在另一個 PID namespace 裡；unshare 自己不帶標記。
        pytest.param(
            "vllm", "/models/local-transformers", "/workspace/student-llm", ("--cap-add", "SYS_ADMIN"),
            ("unshare", "-p", "-f", "env", "RISU_SERVICE=classic"), id="vllm",
        ),
    ],
)
def test_a_foreign_process_on_a_port_is_named_and_left_alone(
    new_host, client_key, engine, model_path, app, options, marked
):
    machine = new_host(*options)
    name, host = machine.container, ssh_options(machine, client_key)
    # 引擎替身的程序名稱和引擎同名。
    process = engine
    chosen = ("--engine", engine)
    model = [*chosen, "--model-path", model_path]
    basalt = engine == "basalt"
    saved = f"{app}/{'risu.env' if basalt else 'config.json'}"

    def services() -> tuple[list[int], list[int]]:
        return pids_named(name, process), pids_named(name, "caddy*")

    def run(command: str, *options: str) -> None:
        code, out, err = risu(command, *host, *options)
        assert code == 0, (command, out + err)

    def turned_away(port: int, holder: str, command: str, *options: str, stop=None) -> None:
        """command 因為別的程式占住 port 而被拒絕：主機上的檔案、資料夾、權限、服務與那個程式都沒有被碰。

        holder 是訊息第一行在「占用」之後的部分；stop 是停止指令應有的選項，None 表示不該提到它。
        """
        before = workspace_state(name), services()
        code, out, err = risu(command, *host, *options)
        assert (code, out) == (1, ""), (command, out, err)
        first, *hint, last = err.splitlines()
        assert first == f"Port {port} 被別的程式占用{holder}", err
        assert last == f"這次的 {command} 沒有執行，主機上沒有任何變更。", err
        if stop is None:
            assert not hint, err
        else:
            (line,) = hint
            assert line.startswith(_STOP_HINT), err
            program, *words = shlex.split(line.removeprefix(_STOP_HINT))
            assert (program, words) == ("risu", command_words(machine, client_key, "stop", *stop)), line
        assert (workspace_state(name), services()) == before, command
        assert foreign_received(name, port) == [], command

    # 首次部署之前。已經存在的資料夾，權限不是部署會設的值。
    in_host(name, "install", "-d", "-m", "750", f"{app}/secrets")
    foreign = start_foreign(name, 18080, *marked)
    turned_away(18080, f"：python3（PID {foreign}）。", "deploy", *model)
    in_host(name, "test", "!", "-e", saved)
    end_foreign(name, foreign)
    run("deploy", *model)

    if engine == "vllm":
        # 監管程序被強制結束，它的子程序仍在監聽：還是這個部署的服務，啟動新的引擎之前先結束它。
        _kill(name, _supervisor(name))
        (child,) = pids_named(name, process)
        run("verify")
        run("deploy", *model)
        (engine_after,) = pids_named(name, process)
        assert engine_after != child
        # 引擎自己退出：看得到這次啟動的日誌，內部金鑰與 API Key 都遮掉。
        keys = [in_host(name, "cat", f"{app}/secrets/{file}").decode().strip()
                for file in ("vllm-backend.key", "api-key.txt")]
        log, earlier = _vllm_log(*keys)
        set_behaviour(name, "log-text", log)
        code, out, err = risu("restart", *host)
        clear_behaviour(name, "log-text")
        lines = [line.rstrip() for line in err.splitlines()]
        assert code == 1, out + err
        assert "重新啟動沒有成功；已停止全部服務，設定與 API Key 保留。" in lines, out + err
        # 最後幾行之前，列出較早的錯誤：最早的三個，同樣的文字一次，最後幾行已有的不列。
        first = lines.index("vllm 這次啟動較早的錯誤：")
        assert lines[first + 1:lines.index("vllm 這次啟動的日誌最後幾行：")] == earlier, out + err
        assert sum("Engine core initialization failed" in line for line in lines) == 1, out + err
        assert shows_no_key(out + err, *keys), out + err
        run("restart")

        # 引擎載入之後才退出，而監管程序還在收工作程序：一樣印出這次啟動的日誌。
        set_behaviour(name, "worker")
        set_behaviour(name, "reply-delay", "held")
        since = clock(name)
        run_held = start_risu("restart", *host)
        try:
            deadline = time.monotonic() + 120
            while not any(e["event"] == "chat" and e["time"] > since for e in events(name, "vllm")):
                assert run_held.process.poll() is None and time.monotonic() < deadline, run_held.output()
                time.sleep(0.2)
            append = 'echo printed-while-the-reply-was-being-checked >> "$1"'
            in_host(name, "sh", "-c", append, "sh", f"{app}/logs/vllm.log")
            (main_process,) = pids_named(name, process)
            send_signal(name, main_process, "KILL")
            code, out, err = run_held.wait(180)
        finally:
            run_held.kill()
        clear_behaviour(name, "reply-delay")
        clear_behaviour(name, "worker")
        lines = err.splitlines()
        assert code == 1, out + err
        assert lines.count("vllm 這次啟動的日誌最後幾行：") == 1, out + err
        error = next(number for number, line in enumerate(lines) if line.startswith("[ERROR] "))
        assert lines.index("printed-while-the-reply-was-being-checked") < error, out + err
        assert "重新啟動沒有成功；已停止全部服務，設定與 API Key 保留。" in lines, out + err
        assert services() == ([], []) and not pids_named(name, "engine-worker"), out + err
        assert shows_no_key(out + err, *keys), out + err

        # 首次 deploy（沒有保存的設定）：執行檔缺少參數或不在，只叫人 prepare；--help 以 0 結束時不附原因。
        program, kept = "/usr/local/bin/vllm", "/root/vllm.kept"
        in_host(name, "cp", "-p", program, kept)
        in_host(name, "mv", saved, "/root/config.kept")
        install(name, program, "echo --host; echo some-warning >&2")
        code, out, err = risu("deploy", *host, *model)
        assert code == 1, out + err
        assert ("[ERROR] vllm serve 缺少必要參數或無法執行；請先在自己的電腦執行 risu prepare --engine vllm，"
                "再試一次。") in err.splitlines(), out + err
        in_host(name, "rm", program)
        code, out, err = risu("deploy", *host, *model)
        assert code == 1, out + err
        assert "[ERROR] 找不到 vllm。請先在自己的電腦執行 risu prepare --engine vllm。" in err.splitlines(), out + err
        in_host(name, "cp", "-p", kept, program)
        in_host(name, "mv", "/root/config.kept", saved)
        run("restart")

        # 保存的執行檔以非 0 結束：附上 stderr 最後一行，多一條 switch 的出路；服務不動。
        install(name, program, r"printf 'first line\n\033[31mImportError: libcuda.so.1\033[0m\n\n' >&2; exit 1")
        running = services()
        code, out, err = risu("restart", *host)
        assert code == 1, out + err
        assert ("[ERROR] vllm serve 缺少必要參數或無法執行（ImportError: libcuda.so.1）；"
                "請先在自己的電腦執行 risu prepare --engine vllm，再試一次；"
                "仍然失敗時，用 risu switch --engine vllm 重新指定模型。") in err.splitlines(), out + err
        assert services() == running
        in_host(name, "cp", "-p", kept, program)

        # 載入時的檔案都沒變，模型目錄多了一個壞掉的索引：停止任何服務之前就停下，說出原因。
        index = f"{model_path}/model.safetensors.index.json"
        broken = b'{"weight_map": {"layer": "gone.safetensors"}}'
        in_host(name, "sh", "-c", 'cat > "$1"', "sh", index, input=broken)
        code, out, err = risu("restart", *host)
        assert code == 1, out + err
        assert "[ERROR] safetensors 索引不完整或缺少對應的權重分片。" in err.splitlines(), out + err
        assert services() == running
        in_host(name, "rm", index)

    # 引擎被強制結束，它的 port 被占住，自己的 Gateway 還在。
    engines = pids_named(name, process)
    assert engines
    if engine == "vllm":
        # 監管程序和它的子程序一起結束。
        engines.append(_supervisor(name))
    _kill(name, *engines)

    if engine == "vllm":
        # 新的引擎還沒監聽就結束：restart 停止全部，原本在執行的 Gateway 也不留。
        set_behaviour(name, "hold-listen")
        run_held = _start_until_engine_starts(name, "vllm", "restart", *host)
        try:
            deadline = time.monotonic() + 30
            # 印出這一句時紀錄已經寫好，RISU 正在等引擎就緒。
            while "等待 vllm 就緒" not in run_held.output()[1]:
                assert run_held.process.poll() is None and time.monotonic() < deadline, run_held.output()
                time.sleep(0.2)
            _kill(name, _supervisor(name), *pids_named(name, process))
            code, out, err = run_held.wait(120)
        finally:
            run_held.kill()
        assert code == 1, out + err
        assert "重新啟動沒有成功；已停止全部服務，設定與 API Key 保留。" in err.splitlines(), out + err
        report = json.loads(in_host(name, "cat", f"{app}/logs/startup-check.json"))
        assert (report["kind"], report["outcome"]) == ("vllm", "process_exited"), report
        assert services() == ([], []), out + err
        assert not {18080, GATEWAY_PORT} & listening_ports(name), out + err
        clear_behaviour(name, "hold-listen")
        # 之後的步驟要自己的 Gateway 還在：重新啟動，再結束引擎。
        run("restart")
        _kill(name, _supervisor(name), *pids_named(name, process))

    foreign = start_foreign(name, 18080, *marked)
    held = f"：python3（PID {foreign}）。"
    turned_away(18080, held, "deploy", *model, stop=chosen)
    turned_away(18080, held, "switch", *model, stop=chosen)
    turned_away(18080, held, "restart", stop=())
    turned_away(18080, held, "verify", stop=())

    # stop 不看 port 被誰占用。
    run("stop")
    assert not pids_named(name, "caddy*")
    in_host(name, "kill", "-0", str(foreign))
    assert foreign_received(name, 18080) == []
    end_foreign(name, foreign)

    # root 看不到其他使用者的程序開了什麼。
    unseen = start_foreign(name, 18081, user="student")
    turned_away(18081, _NOT_SHOWN, "restart")
    end_foreign(name, unseen)

    # 監聽的 socket 不是 root 開的：持有它的程序以 root 執行、帶著這個家族的標記，也不是自己的服務。
    mark = f"RISU_SERVICE={'basalt' if basalt else 'classic'}"
    foreign = start_foreign(name, 18080, "env", mark, "SOCKET_OWNER=student")
    turned_away(18080, f"：python3（PID {foreign}）。", "restart")


def _vllm_log(internal: str, api: str) -> tuple[str, list[str]]:
    """照 vLLM 0.24.0 格式寫的啟動失敗日誌，加上 RISU 應列出的較早錯誤。

    logger 的多行訊息每一行都重複前綴，以 CRLF 分行；直接印到 stderr 的行只有程序前綴。
    """
    engine, api_server = "(EngineCore pid=201) ", "(APIServer pid=101) "

    def logged(prefix: str, where: str, *messages: str, level: str = "ERROR") -> str:
        return "\r\n".join(f"{prefix}{level} 12-27 10:00:00 [{where}] {message}" for message in messages)

    def plain(prefix: str, messages: list[str]) -> list[str]:
        return [prefix + message for message in messages]

    def traceback(*frames: tuple[str, int, str, str]) -> list[str]:
        lines = ["Traceback (most recent call last):"]
        for file, number, function, source in frames:
            path = file if file.startswith("/") else f"/usr/local/lib/python3.12/dist-packages/{file}"
            lines += [f'  File "{path}", line {number}, in {function}', f"    {source}", "    " + "^" * len(source)]
        return lines

    core = "vllm/v1/engine/core.py"
    cache = "vllm/v1/core/kv_cache_utils.py"
    engine_core = traceback(
        (core, 1220, "run_engine_core", "engine_core = EngineCoreProc(*args, engine_index=dp_rank, **kwargs)"),
        ("vllm/tracing/otel.py", 178, "sync_wrapper", "return func(*args, **kwargs)"),
        (core, 961, "__init__", "super().__init__(vllm_config, executor_class, log_stats, executor_fail_callback)"),
        (core, 139, "__init__", "kv_cache_config = self._initialize_kv_caches(vllm_config)"),
        ("vllm/tracing/otel.py", 178, "sync_wrapper", "return func(*args, **kwargs)"),
        (core, 320, "_initialize_kv_caches", "kv_cache_configs = get_kv_cache_configs(self.vllm_config, memory)"),
        (cache, 1745, "get_kv_cache_configs", "kv_cache_config_from_groups(vllm_config, kv_cache_groups, memory)"),
        (cache, 1617, "get_kv_cache_config_from_groups", "_check_enough_kv_cache_memory(memory, vllm_config)"),
        (cache, 870, "_check_enough_kv_cache_memory", "raise ValueError(error_message)"),
    )
    client = "vllm/v1/engine/core_client.py"
    runners = "/usr/lib/python3.12/asyncio/runners.py"
    server = "vllm/entrypoints/openai/api_server.py"
    api_trace = traceback(
        ("/usr/local/bin/vllm", 8, "<module>", "sys.exit(main())"),
        ("vllm/entrypoints/cli/main.py", 92, "main", "args.dispatch_function(args)"),
        ("vllm/entrypoints/cli/serve.py", 122, "cmd", "uvloop.run(run_server(args))"),
        ("uvloop/__init__.py", 96, "run", "return __asyncio.run(wrapper(), loop_factory=loop_factory, **run_kwargs)"),
        (runners, 194, "run", "return runner.run(main)"),
        (runners, 118, "run", "return self._loop.run_until_complete(task)"),
        ("uvloop/__init__.py", 48, "wrapper", "return await main"),
        (server, 671, "run_server", "await run_server_worker(listen_address, sock, args, **uvicorn_kwargs)"),
        (server, 685, "run_server_worker", "async with build_async_engine_client(args) as engine_client:"),
        ("/usr/lib/python3.12/contextlib.py", 210, "__aenter__", "return await anext(self.gen)"),
        (server, 104, "build_async_engine_client", "async_llm = AsyncLLM.from_vllm_config(vllm_config=vllm_config)"),
        ("vllm/v1/engine/async_llm.py", 222, "from_vllm_config", "return cls(vllm_config=vllm_config)"),
        ("vllm/v1/engine/async_llm.py", 148, "__init__", "self.engine_core = EngineCoreClient.make_async_mp_client()"),
        (client, 127, "make_async_mp_client", "return AsyncMPClient(*client_args)"),
        (client, 918, "__init__", "super().__init__(asyncio_mode=True, vllm_config=vllm_config)"),
        (client, 579, "__init__", "with launch_core_engines(vllm_config, executor_class, log_stats) as engines:"),
        ("/usr/lib/python3.12/contextlib.py", 144, "__exit__", "next(self.gen)"),
        ("vllm/v1/engine/utils.py", 964, "launch_core_engines", "wait_for_engine_startup(handshake_socket)"),
        ("vllm/v1/engine/utils.py", 1023, "wait_for_engine_startup", "raise RuntimeError("),
    )

    cause = (
        "ValueError: To serve at least one request with the model's max seq len (8192), (2.0 GiB KV cache is needed, "
        "which is larger than the available KV cache memory (1.0 GiB). Based on the available memory, the estimated "
        "maximum model length is 4096. Try increasing `gpu_memory_utilization` or decreasing `max_model_len` when "
        "initializing the engine."
    )
    final = (
        "RuntimeError: Engine core initialization failed. See root cause above. "
        "Failed core proc(s): {'EngineCore': 1}"
    )
    first_error = "torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB while serving key "
    reset = logged(engine, "multiproc_executor.py:233", "ConnectionResetError: [Errno 104] Connection reset by peer")
    fourth = logged(api_server, "core_client.py:600", "zmq.error.ZMQError: Context was terminated")
    started = f"non-default args: {{'api_key': ['{internal}'], 'model': '/models/local-transformers'}}"
    lines = [
        logged(api_server, "api_utils.py:300", started, level="INFO"),
        logged(engine, "core.py:1231", first_error + api, "See the PyTorch documentation."),
        logged(engine, "core.py:1231", "EngineCore failed to start.", *engine_core, cause),
        logged(engine, "core.py:1231", final, "Shutting down."),  # 最後幾行也有的錯誤，不列在較早的錯誤。
        *plain(engine, ["Process EngineCore:", *engine_core, cause]),
        reset,
        fourth,
        *plain(api_server, api_trace),
        # 跳脫序列吃掉 Key 的開頭：只有照值比對才認得出來。
        logged(api_server, "launcher.py:47", f"engine key \x1b{internal}", level="INFO"),
        api_server + final,
    ]
    earlier = [
        logged(engine, "core.py:1231", first_error + "[REDACTED]"),
        logged(engine, "core.py:1231", cause)[:300],
        reset,
    ]
    return "\n".join(lines), earlier


def _start_until_engine_starts(container: str, stand_in: str, *command: str):
    """開始一個 risu 指令，等到它啟動的引擎記下 started。"""
    since = clock(container)
    run = start_risu(*command)
    deadline = time.monotonic() + 90
    while True:
        try:
            if any(e["event"] == "started" and e["time"] > since for e in events(container, stand_in)):
                return run
        except subprocess.CalledProcessError:
            pass  # 第一個引擎啟動之前沒有事件紀錄。
        if run.process.poll() is not None or time.monotonic() > deadline:
            run.kill()
            raise AssertionError(run.output())
        time.sleep(0.2)


def _start_until_file_appears(container: str, path: str, *command: str):
    """開始一個 risu 指令，等到容器裡出現 path。"""
    run = start_risu(*command)
    deadline = time.monotonic() + 90
    while in_host(container, "sh", "-c", 'test ! -e "$1" || echo there', "sh", path) != b"there\n":
        if run.process.poll() is not None or time.monotonic() > deadline:
            run.kill()
            raise AssertionError(run.output())
        time.sleep(0.2)
    return run


def _fails_before_the_foreign_hears_anything(container: str, run, port: int, line: str) -> list[str]:
    """run 以 exit 1 結束並印出 line；占住 port 的外來程序沒有收到任何請求。回傳 stderr 各行。"""
    try:
        code, out, err = run.wait(120)
    finally:
        run.kill()
    assert foreign_received(container, port) == [], out + err
    assert code == 1, out + err
    assert f"[ERROR] {line}" in err.splitlines(), out + err
    return err.splitlines()


def _not_sent(port: int, pid: int) -> str:
    return f"Port {port} 被別的程式占用：python3（PID {pid}），沒有送出請求。"


def _not_started(port: int, pid: int) -> str:
    return f"Port {port} 仍由 python3（PID {pid}）使用，沒有啟動新的服務。"


def test_a_port_taken_while_llama_cpp_gets_ready_receives_nothing(new_host, client_key):
    # PID 1 是 sleep，不回收子程序。
    machine = new_host(command=("sh", "-c", "/usr/sbin/sshd -D -e & exec sleep infinity"))
    name, host = machine.container, ssh_options(machine, client_key)
    deploy = ("deploy", *host, "--model-path", "/models/local.gguf")

    # 引擎載入模型期間，它的 port 被占住。
    set_behaviour(name, "hold-listen")
    run = _start_until_engine_starts(name, "llama-server", *deploy)
    foreign = start_foreign(name, 18080, body='{"loaded": true}')
    lines = _fails_before_the_foreign_hears_anything(name, run, 18080, _not_sent(18080, foreign))
    assert "部署沒有完成；這種部署現在沒有服務在執行。" in lines, lines
    assert ended_children(name, "llama-server", "bash", "python3", "caddy*") == []
    end_foreign(name, foreign)

    # Gateway 啟動之前，它的 port 被占住：引擎開始監聽之後才輪到 Gateway。
    run = _start_until_engine_starts(name, "llama-server", *deploy)
    foreign = start_foreign(name, 18081, status=401)
    clear_behaviour(name, "hold-listen")
    _fails_before_the_foreign_hears_anything(name, run, 18081, _not_started(18081, foreign))
    assert ended_children(name, "llama-server", "bash", "python3", "caddy*") == []


# 放在 /usr/local/bin 的 curl：照樣執行真的 curl。/tmp/swap 存在時，數經 Gateway、帶 -K 的模型清單請求得到 401 的
# 次數（沒有 -K 的是就緒檢查）。第三次是改一個字的 Key，下一個請求帶有效的 Key：這時換掉監聽者之後才返回。
# 結束 /tmp/swap 寫的 port 上自己的服務；第四個欄位不是空的時，讓外來程序占住它。
_CURL_THAT_SWAPS_THE_LISTENER = r"""out=$(/usr/bin/curl "$@")
code=$?
printf '%s' "$out"
case "$*" in *" -K "*18081/v1/models)
    if [ -e /tmp/swap ] && [ "$(printf '%s\n' "$out" | tail -n 1)" = 401 ]; then
        echo >> /tmp/swap.count
        if [ "$(wc -l < /tmp/swap.count)" -eq 3 ]; then
            read -r port hex name taken < /tmp/swap
            rm /tmp/swap /tmp/swap.count
            read -r pid _ < "/workspace/basalt-llm/run/$name.pid"
            kill -KILL "$pid"
            # 舊的監聽者釋放 port 之後才返回；外來程序也要等它才綁得上。
            while grep -q ":$hex [0-9A-F:]* 0A " /proc/net/tcp /proc/net/tcp6; do sleep 0.1; done
            if [ -n "$taken" ]; then
                rm -f "/tmp/foreign-$port.pid" "/tmp/foreign-$port.jsonl"
                python3 /tmp/foreign_server.py "$port" 401 '{}' >/dev/null 2>&1 3>&- 4>&- 5>&- 6>&- &
                until [ -s "/tmp/foreign-$port.pid" ]; do sleep 0.1; done
            fi
        fi
    fi ;;
esac
exit $code"""


# 放在 /usr/local/bin 的 find：第一次找持有某個 socket 的程序時，先在引擎的記錄寫一行、強制結束引擎，
# 等它的 port（18080 = 46A0）放開，才照常尋找。
_FIND_AFTER_THE_ENGINE_ENDED = r"""case "$*" in *socket:*)
    if mkdir /tmp/find-acted 2>/dev/null; then
        echo 'engine-last-words' >> /workspace/basalt-llm/logs/basalt.log
        read -r pid _ < /workspace/basalt-llm/run/basalt.pid
        kill -KILL "$pid"
        while grep -q ':46A0 [0-9A-F:]* 0A ' /proc/net/tcp /proc/net/tcp6; do sleep 0.1; done
    fi ;;
esac
exec /usr/bin/find "$@"
"""


def test_a_port_taken_while_basalt_gets_ready_receives_nothing(new_host, client_key):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)
    deploy = ("deploy", *host, "--engine", "basalt", "--model-path", "/models/local.basalt")

    # 引擎在檢查它的 port 的途中結束：指出它結束了，不說 port 被別的程式占用。
    install(name, "/usr/local/bin/find", _FIND_AFTER_THE_ENGINE_ENDED)
    code, out, err = risu(*deploy)
    in_host(name, "rm", "/usr/local/bin/find")
    assert code == 1, out + err
    assert "[ERROR] basalt 啟動後隨即結束。請看 /workspace/basalt-llm/logs/basalt.log" in err.splitlines(), out + err
    assert "engine-last-words" in err.splitlines(), out + err
    assert "被別的程式占用" not in err, out + err

    # 引擎載入模型期間，它的 port 被占住。
    set_behaviour(name, "hold-listen")
    run = _start_until_engine_starts(name, "basalt", *deploy)
    foreign = start_foreign(name, 18080, body='{"loaded": true}')
    _fails_before_the_foreign_hears_anything(name, run, 18080, _not_sent(18080, foreign))
    end_foreign(name, foreign)
    clear_behaviour(name, "hold-listen")

    # 把 Caddy 換成開始前先停住的包裝，測試移除 /tmp/caddy-held 才繼續。
    caddy = "/workspace/basalt-llm/bin/caddy-2.11.9"
    wait = 'if [ "$1" = run ]; then : > /tmp/caddy-held; while [ -e /tmp/caddy-held ]; do sleep 0.1; done; fi'
    in_host(name, "mv", caddy, f"{caddy}.real")
    install(name, caddy, f'{wait}\nexec {caddy}.real "$@"')

    # Gateway 開始監聽之前，它的 port 被占住。
    run = _start_until_file_appears(name, "/tmp/caddy-held", *deploy)
    foreign = start_foreign(name, 18081, status=401)
    in_host(name, "rm", "/tmp/caddy-held")
    _fails_before_the_foreign_hears_anything(name, run, 18081, _not_sent(18081, foreign))
    end_foreign(name, foreign)

    # Gateway 開始監聽之前引擎結束了：Gateway 照樣認得出就緒，缺少引擎由之後的檢查指出。
    run = _start_until_file_appears(name, "/tmp/caddy-held", *deploy)
    try:
        _kill(name, *pids_named(name, "basalt"))
        in_host(name, "rm", "/tmp/caddy-held")
        code, out, err = run.wait(120)
    finally:
        run.kill()
    assert code == 1, out + err
    assert "程序檢查沒有通過：推論引擎沒有在執行。" in err.splitlines(), out + err
    assert "[ERROR] 程序檢查沒有通過。" in err.splitlines(), out + err
    in_host(name, "mv", "-f", f"{caddy}.real", caddy)

    # 帶有效 Key 經 Gateway 的請求之前，監聽者換了。外來程序的程式已由前面的 start_foreign 放進容器。
    install(name, "/usr/local/bin/curl", _CURL_THAT_SWAPS_THE_LISTENER)

    def restart_and_swap(port: int, record: str, *taken: str) -> list[str]:
        """restart 途中結束 port 上的服務；taken 不是空的時外來程序占住它。回傳 stderr 各行。"""
        in_host(name, "sh", "-c", 'echo "$@" > /tmp/swap', "sh", str(port), f"{port:04X}", record, *taken)
        run = start_risu("restart", *host)
        try:
            code, out, err = run.wait(120)
        finally:
            run.kill()
        assert code == 1, out + err
        return err.splitlines()

    def swapped_for_another_program(port: int, record: str) -> None:
        lines = restart_and_swap(port, record, "taken")
        pid = int(in_host(name, "cat", f"/tmp/foreign-{port}.pid"))
        assert foreign_received(name, port) == [], lines
        assert f"程序檢查沒有通過：Port {port} 被別的程式占用：python3（PID {pid}）。" in lines, lines
        assert f"[ERROR] 程序檢查沒有通過：{_not_sent(port, pid)}" in lines, lines
        end_foreign(name, pid)

    swapped_for_another_program(18081, "caddy")
    # 引擎換了：經 Gateway 的請求會把 Key 轉給引擎的 port。
    swapped_for_another_program(18080, "basalt")
    # 引擎結束而沒有人接手它的 port：同樣不送。
    lines = restart_and_swap(18080, "basalt")
    assert "程序檢查沒有通過：推論引擎沒有在執行。" in lines, lines
    absent = "[ERROR] 程序檢查沒有通過：Port 18080 沒有這個部署的服務在監聽，沒有送出請求。"
    assert absent in lines, lines


# 放在 /usr/local/bin 的 awk：/tmp/hold 寫著一個 port（十六進位）時，第一次為了送請求而查它的監聽者時停住，
# 直到測試移除 /tmp/held。
_AWK_THAT_WAITS = """if [ -e /tmp/hold ] && grep -qF 'listener classic "$1"' /proc/$PPID/cmdline; then
    case "$*" in *port=:"$(cat /tmp/hold)"*)
        mv /tmp/hold /tmp/held
        while [ -e /tmp/held ]; do sleep 0.1; done ;;
    esac
fi
exec /usr/bin/awk "$@\""""


@contextmanager
def _verify_held_before_a_request(container: str, host: list[str], port: int):
    """開始 verify，讓它停在第一次送請求到 port 之前：開始時的檢查已經通過。

    給出執行中的指令；離開區塊時讓它繼續。容器裡要已經放好 _AWK_THAT_WAITS。
    """
    in_host(container, "sh", "-c", 'echo "$1" > /tmp/hold', "sh", f"{port:04X}")
    run = start_risu("verify", *host)
    try:
        deadline = time.monotonic() + 30
        while in_host(container, "sh", "-c", "test ! -e /tmp/held || echo held") != b"held\n":
            assert run.process.poll() is None and time.monotonic() < deadline, run.output()
            time.sleep(0.2)
        yield run
        in_host(container, "rm", "/tmp/held")
    except BaseException:
        run.kill()
        raise


def _supervisor(container: str) -> int:
    """紀錄裡的 vLLM 監管程序的 PID。"""
    read = "import json, sys; print(json.load(open(sys.argv[1]))['pid'])"
    return int(in_host(container, "python3", "-c", read, "/workspace/student-llm/run/vllm.json"))


def _kill(container: str, *pids: int) -> None:
    for pid in pids:
        send_signal(container, pid, "KILL")
        wait_until_gone(container, pid)


def test_a_listener_replaced_during_a_vllm_verify_receives_nothing(new_host, client_key):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)

    def run_to_success(*command: str) -> None:
        code, out, err = risu(command[0], *host, *command[1:])
        assert code == 0, (command, out + err)

    def kill_the_engine() -> None:
        _kill(name, _supervisor(name), *pids_named(name, "vllm"))

    run_to_success("deploy", "--engine", "vllm", "--model-path", "/models/local-transformers")
    install(name, "/usr/local/bin/awk", _AWK_THAT_WAITS)

    # 通過的 verify 不把模型的回覆存到主機上。
    run_to_success("verify")
    in_host(name, "test", "!", "-e", "/workspace/student-llm/logs/inference-test.json")

    # 服務把帶 Key 的請求轉到別的網址：以第一個回應判斷，不跟隨轉址。
    foreign = start_foreign(name, 18099)
    set_behaviour(name, "models-redirect", "http://127.0.0.1:18099")
    code, out, err = risu("verify", *host)
    assert code == 1, out + err
    assert out.splitlines() == [
        "模型檢查沒有通過：推論引擎以 HTTP 302 回應，無法得知載入的模型。",
        "Key 檢查沒有通過：帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 302。",
    ], err
    assert foreign_received(name, 18099) == [], out + err
    clear_behaviour(name, "models-redirect")
    # 串流請求只是警告。
    set_behaviour(name, "stream-redirect", "http://127.0.0.1:18099")
    code, out, err = risu("verify", *host)
    assert code == 0, out + err
    assert "警告：沒有確認串流回覆（SSE）：HTTP 302" in err.splitlines(), err
    assert foreign_received(name, 18099) == [], out + err
    clear_behaviour(name, "stream-redirect")
    end_foreign(name, foreign)

    def lost(port: int, pid: int) -> str:
        return f"程序檢查沒有通過：{_not_sent(port, pid)}"

    # 送出內部金鑰之前，引擎換了。
    with _verify_held_before_a_request(name, host, 18080) as run:
        kill_the_engine()
        foreign = start_foreign(name, 18080)
    _fails_before_the_foreign_hears_anything(name, run, 18080, lost(18080, foreign))
    end_foreign(name, foreign)

    # 送出內部金鑰之前都還在；之後經 Gateway 的請求帶著 Key，這時 Gateway 換了。
    run_to_success("restart")
    with _verify_held_before_a_request(name, host, 18080) as run:
        _kill(name, *pids_named(name, "caddy*"))
        foreign = start_foreign(name, 18081, status=401)
    _fails_before_the_foreign_hears_anything(name, run, 18081, lost(18081, foreign))
    look = command_text(["risu", *command_words(machine, client_key, "status", "--engine", "vllm")])
    assert run.output()[0].splitlines() == [
        "程序檢查沒有通過：Gateway 沒有在執行。",
        f"程序檢查沒有通過：Port 18081 被別的程式占用：python3（PID {foreign}）。",
        f"看原因與下一步：{look}",
    ]
    end_foreign(name, foreign)

    # 回覆與串流回覆之間 Gateway 換了：回覆還沒送回時 Caddy 收到 SIGTERM，立刻放開 port，做完這個請求才結束。
    run_to_success("restart")
    # 回覆停到外來程序就緒、行為檔移除為止；要短於 Caddy 的 grace period（20 秒）。
    set_behaviour(name, "reply-delay", "held")
    since = clock(name)
    run = start_risu("verify", *host)
    deadline = time.monotonic() + 90
    while not any(e["event"] == "chat" and e["time"] > since for e in events(name, "vllm")):
        if run.process.poll() is not None or time.monotonic() > deadline:
            run.kill()
            raise AssertionError(run.output())
        time.sleep(0.2)
    try:
        (gateway,) = pids_named(name, "caddy*")
        send_signal(name, gateway, "TERM")
        deadline = time.monotonic() + 10
        while GATEWAY_PORT in listening_ports(name):
            assert time.monotonic() < deadline, run.output()
            time.sleep(0.1)
        foreign = start_foreign(name, 18081, status=401)
        clear_behaviour(name, "reply-delay")
    except BaseException:
        run.kill()
        raise
    try:
        code, out, err = run.wait(120)
    finally:
        run.kill()
    assert foreign_received(name, 18081) == [], out + err
    # 四項檢查在回覆回來時都通過了；串流沒有送出只是警告。
    assert code == 0, out + err
    assert f"警告：沒有確認串流回覆（SSE）：{_not_sent(18081, foreign)}" in err.splitlines(), out + err
    end_foreign(name, foreign)

    # 沒有人監聽 Gateway 的 port：檢查不通過。
    wait_until_gone(name, gateway)
    code, out, err = risu("verify", *host)
    assert code == 1, out + err
    assert out.splitlines() == ["程序檢查沒有通過：Gateway 沒有在執行。", f"看原因與下一步：{look}"], err

    # 經 Gateway 的請求會把 Key 轉給引擎：引擎的檢查都通過之後、Gateway 轉送之前，引擎結束了，
    # 它的 port 沒有人監聽，或由外來程序監聽。
    for replaced in (False, True):
        run_to_success("restart")
        with _verify_held_before_a_request(name, host, 18081) as run:
            kill_the_engine()
            foreign = start_foreign(name, 18080) if replaced else None
        if replaced:
            _fails_before_the_foreign_hears_anything(name, run, 18080, lost(18080, foreign))
        else:
            try:
                code, out, err = run.wait(120)
            finally:
                run.kill()
            assert code == 1, out + err
            absent = "[ERROR] 程序檢查沒有通過：Port 18080 沒有這個部署的服務在監聽，沒有送出請求。"
            assert absent in err.splitlines(), out + err


def test_stop_ends_services_that_no_settings_and_no_records_name(new_host, client_key):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)
    key_file = "/workspace/student-llm/secrets/api-key.txt"
    basalt_settings = "/workspace/basalt-llm/risu.env"
    none_deployed = "尚未完成首次部署。請先執行 risu deploy。"

    def services() -> list[int]:
        return sorted(pids_named(name, "vllm") + pids_named(name, "caddy*"))

    def files() -> str:
        return file_hashes(name, "/workspace/risu/operation.lock", "/workspace/risu/stop.lock")

    def leave_services_behind() -> None:
        """部署後監管程序被強制結束，保存的設定與程序紀錄移走：只剩服務程序。"""
        code, out, err = risu("deploy", *host, "--engine", "vllm", "--model-path", "/models/local-transformers")
        assert code == 0, out + err
        _kill(name, _supervisor(name))
        move = "cd /workspace/student-llm && mkdir -p /root/away && mv -f config.json run/*.json /root/away/"
        in_host(name, "sh", "-c", move)
        assert len(services()) == 2

    def all_stopped() -> None:
        assert services() == []
        assert not {18080, GATEWAY_PORT} & listening_ports(name)

    leave_services_behind()
    key = in_host(name, "cat", key_file)
    # 沒有保存的設定、只剩服務時，其他指令說明沒有部署並給停止指令，不動任何東西，也不給 Key。
    before, running = workspace_state(name), services()
    hint_start = "這種部署還有 RISU 啟動的服務在執行。停止它們："
    for command, options in (
        ("verify", ()), ("key", ()),
        ("switch", ("--engine", "vllm", "--model-path", "/models/local-transformers")), ("restart", ()),
    ):
        code, out, err = risu(command, *host, *options)
        assert (code, out) == (1, ""), (command, out, err)
        assert "llama.cpp／vLLM 尚未完成首次部署。" in err.splitlines(), (command, err)
        (hint,) = [line for line in err.splitlines() if line.startswith(hint_start)]
        program, *words = shlex.split(hint.removeprefix(hint_start))
        assert (program, words) == ("risu", command_words(machine, client_key, "stop", "--engine", "llama.cpp")), hint
        assert key.decode().strip() not in err, command
    # status 答得出來：是殘留服務，並給停止指令。
    code, out, err = risu("status", *host)
    assert (code, err) == (0, ""), (out, err)
    conclusion, step = out.splitlines()
    assert conclusion == "殘留服務：llama.cpp／vLLM 沒有保存的設定，但 RISU 啟動的服務還在執行。", out
    program, *words = shlex.split(step.removeprefix("停止它們："))
    assert (program, words) == ("risu", command_words(machine, client_key, "stop", "--engine", "llama.cpp")), step
    assert (workspace_state(name), services()) == (before, running)

    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    all_stopped()
    assert in_host(name, "cat", key_file) == key

    before = files()
    code, out, err = risu("stop", *host)
    assert code == 1, out + err
    assert none_deployed in err.splitlines(), out + err
    assert files() == before

    # 另一個家族有保存的設定（v0.1.0 的格式）。
    leave_services_behind()
    saved = "BASALT_HOME=/opt/basalt\\nMODEL=/models/local.basalt\\nNAME=class-llm\\nCTX=4096\\nPORT=18091\\nPRIVATE=18090\\n"
    lay_out = 'mkdir -p "${1%/*}" && printf "$2" > "$1"'
    in_host(name, "sh", "-c", lay_out, "sh", basalt_settings, saved)
    other_settings, running = in_host(name, "cat", basalt_settings), services()
    # 只剩服務的家族也算有狀態：另一個家族有設定時，verify 和 stop 一樣要求指定。
    for command in ("verify", "status", "key", "stop"):
        code, out, err = risu(command, *host)
        assert code == 1, (command, out, err)
        assert "--engine" in err, (command, out, err)
        assert services() == running, command

    code, out, err = risu("stop", *host, "--engine", "vllm")
    assert code == 0, out + err
    all_stopped()
    assert in_host(name, "cat", key_file) == key
    assert in_host(name, "cat", basalt_settings) == other_settings

    before = files()
    code, out, err = risu("stop", *host, "--engine", "vllm")
    assert code == 1, out + err
    assert err.splitlines() == [
        "llama.cpp／vLLM 尚未完成首次部署。",
        "這台主機有另一種部署，要操作它請加 --engine basalt。",
        "這次的 stop 沒有執行，主機上沒有任何變更。",
    ], out + err
    assert files() == before
