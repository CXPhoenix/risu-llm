"""指令作用在對的 Deployment 上，否則清楚拒絕、什麼都不改。"""

import shlex
from contextlib import contextmanager

from probes import date, in_host, install, pids_named, refused as busy, send_signal, wait_until_gone, workspace_state
from risu_cli import command_words, risu, ssh_options

_CLASSIC_SETTINGS = "/workspace/student-llm/config.json"
_CLASSIC_KEY = "/workspace/student-llm/secrets/api-key.txt"
_CLASSIC_RUN = "/workspace/student-llm/run"

# 首次 deploy 途中出現的東西。它們不留住這次操作的鎖與輸出；PID 記在 /tmp/arrived。
_ALONE = ">/dev/null 2>&1 </dev/null 3>&- 4>&- 5>&- 6>&- 7>&-"
_SETTINGS_OF_ANOTHER = '{"name": "class-llm", "path": "/models/local.gguf", "engine": "llama.cpp"}'
_ANOTHER_DEPLOYMENT = f"echo '{_SETTINGS_OF_ANOTHER}' > {_CLASSIC_SETTINGS}"
_HELD_OLD_LOCK = f"""/usr/bin/mkdir -p {_CLASSIC_RUN}
setsid flock --no-fork {_CLASSIC_RUN}/setup.lock sleep 300 {_ALONE} &
echo $! > /tmp/arrived
while flock -n {_CLASSIC_RUN}/setup.lock true; do sleep 0.1; done"""
_OTHER_SERVICE = f"""RISU_SERVICE=basalt setsid sleep 300 {_ALONE} &
echo $! > /tmp/arrived
sleep 0.5"""
# 腳本呼叫這個指令、這個條件成立時出現：建立 run 資料夾時，或更早、第一次檢查 port 時。
_AT_THE_RUN_FOLDER = ("mkdir", f'[ "$*" = "-p {_CLASSIC_RUN}" ]')
_BEFORE_THAT = ("python3", '[ "$*" = "/dev/stdin check" ]')


def test_a_command_acts_on_the_right_deployment_or_refuses(new_host, client_key):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)
    classic_model = ("--model-path", "/models/local.gguf")

    def services() -> list[list[int]]:
        return [pids_named(name, program) for program in ("llama-server", "basalt", "caddy*")]

    def run(command: str, *options: str) -> str:
        code, out, err = risu(command, *host, *options)
        assert code == 0, (command, out + err)
        return out

    def refused(command: str, *options: str) -> list[str]:
        """command 被拒絕，主機上的檔案、資料夾、權限與服務沒有改變；回傳說明原因的那幾行。"""
        before = workspace_state(name), services()
        code, out, err = risu(command, *host, *options)
        assert (code, out) == (1, ""), (command, out, err)
        assert (workspace_state(name), services()) == before, command
        lines = err.splitlines()
        if command != "status":
            assert lines.pop() == f"這次的 {command} 沒有執行，主機上沒有任何變更。", err
        return lines

    def stop_command(line: str, running: str, engine: str) -> list[str]:
        """訊息給的停止指令（不含程式名稱）。"""
        prefix = f"{running} 的服務正在這台主機上執行。先停止它："
        assert line.startswith(prefix), line
        program, *words = shlex.split(line.removeprefix(prefix))
        assert (program, words) == ("risu", command_words(machine, client_key, "stop", "--engine", engine)), line
        return words

    @contextmanager
    def meanwhile(arrival: str, at: tuple[str, str]):
        """首次 deploy 途中出現 arrival；離開時確認它沒有寫操作紀錄、沒有啟動服務，再清掉出現的東西。"""
        command, condition = at
        wrapper = f"/usr/local/bin/{command}"
        install(name, wrapper, f'if {condition}; then\n{arrival}\nfi\nexec /usr/bin/{command} "$@"')
        yield
        in_host(name, "test", "!", "-e", "/workspace/risu/classic-change")
        assert pids_named(name, "llama-server") == pids_named(name, "caddy*") == []
        arrived = in_host(name, "sh", "-c", "cat /tmp/arrived 2>/dev/null; rm -f /tmp/arrived").strip()
        if arrived:
            send_signal(name, int(arrived), "KILL")
            wait_until_gone(name, int(arrived))
        in_host(name, "rm", "-rf", wrapper, _CLASSIC_RUN, _CLASSIC_SETTINGS)

    # 首次 deploy 途中出現了別的部署：取得舊鎖之後再看一次，不動那個部署。
    with meanwhile(_ANOTHER_DEPLOYMENT, _AT_THE_RUN_FOLDER):
        code, out, err = risu("deploy", *host, *classic_model)
        assert code == 1, out + err
        assert "這段時間這台主機出現了另一個部署，這次的 deploy 沒有執行。請再執行一次。" in err.splitlines(), out + err
        assert in_host(name, "cat", _CLASSIC_SETTINGS).decode() == _SETTINGS_OF_ANOTHER + "\n"
    # v0.1.0 正持有舊鎖；第二次它的 run 資料夾在建立之前就已經出現。
    for at in (_AT_THE_RUN_FOLDER, _BEFORE_THAT):
        with meanwhile(_HELD_OLD_LOCK, at):
            running = "RISU v0.1.0 的操作（llama.cpp／vLLM）正在這台主機上執行"
            earliest = date(name)
            busy(name, host, running, earliest, "deploy", *classic_model)
    with meanwhile(_OTHER_SERVICE, _BEFORE_THAT):
        before = workspace_state(name)
        code, out, err = risu("deploy", *host, *classic_model)
        assert code == 1, out + err
        assert workspace_state(name) == before
        line, last = err.splitlines()
        stop_command(line, "Basalt", "basalt")
        assert last == "這次的 deploy 沒有執行，主機上沒有任何變更。", err

    run("deploy", "--engine", "basalt", "--model-path", "/models/local.basalt")

    # 要操作的家族沒有 Deployment。
    for command, options in (
        ("switch", classic_model), ("restart", ("--engine", "llama.cpp")), ("verify", ("--engine", "vllm")),
    ):
        assert refused(command, *options) == [
            "llama.cpp／vLLM 尚未完成首次部署。",
            "這台主機有另一種部署，要操作它請加 --engine basalt。",
        ], command

    # 另一個家族的服務正在執行；印出的指令停止它之後就能部署。
    (line,) = refused("deploy", *classic_model)
    code, out, err = risu(*stop_command(line, "Basalt", "basalt"))
    assert code == 0, out + err
    assert pids_named(name, "basalt") == pids_named(name, "caddy*") == []
    run("deploy", *classic_model)

    # 兩個家族都有設定：要指定操作哪一個。
    needed = ["這台主機同時有兩種部署，請加上 --engine 指定要操作哪一個。"]
    for command in ("status", "verify", "restart", "stop", "key"):
        assert refused(command) == needed, command

    (line,) = refused("restart", "--engine", "basalt")
    stop_command(line, "llama.cpp／vLLM", "llama.cpp")

    status = run("status", "--engine", "basalt").splitlines()
    assert "basalt: stopped" in status and "caddy: stopped" in status, status
    assert run("key", "--engine", "llama.cpp").strip() == in_host(name, "cat", _CLASSIC_KEY).decode().strip()

    settings = in_host(name, "cat", _CLASSIC_SETTINGS)
    run("stop", "--engine", "llama.cpp")
    run("restart", "--engine", "basalt")
    assert pids_named(name, "basalt") and not pids_named(name, "llama-server")
    assert in_host(name, "cat", _CLASSIC_SETTINGS) == settings
