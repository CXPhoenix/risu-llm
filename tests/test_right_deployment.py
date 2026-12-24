"""指令作用在對的 Deployment 上，否則清楚拒絕、什麼都不改。"""

import shlex

from probes import file_hashes, in_host, pids_named
from risu_cli import command_words, risu, ssh_options

_RISU_LOCKS = ("/workspace/risu/operation.lock", "/workspace/risu/stop.lock")
# deploy 建立家族的 run 資料夾時，一併建立它在 v0.1.0 用的鎖檔。
_CLASSIC_OLD_LOCKS = ("/workspace/student-llm/run/setup.lock", "/workspace/student-llm/run/manager.lock")
_CLASSIC_SETTINGS = "/workspace/student-llm/config.json"
_CLASSIC_KEY = "/workspace/student-llm/secrets/api-key.txt"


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

    def refused(command: str, *options: str, left_out: tuple[str, ...] = ()) -> list[str]:
        """command 被拒絕，主機上的檔案與服務沒有改變；回傳說明原因的那幾行。"""
        before = file_hashes(name, *_RISU_LOCKS, *left_out), services()
        code, out, err = risu(command, *host, *options)
        assert (code, out) == (1, ""), (command, out, err)
        assert (file_hashes(name, *_RISU_LOCKS, *left_out), services()) == before, command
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
    (line,) = refused("deploy", *classic_model, left_out=_CLASSIC_OLD_LOCKS)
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
