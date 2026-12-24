"""指令作用在對的 Deployment 上，否則清楚拒絕、什麼都不改。"""

import json
import shlex
from contextlib import contextmanager
from functools import partial

from probes import (
    date, in_host, install, loaded_model, pids_named, refused as busy, send_signal, wait_until_gone, workspace_state,
)
from risu_cli import command_words, risu, ssh_options

_CLASSIC_SETTINGS = "/workspace/student-llm/config.json"
_CLASSIC_KEY = "/workspace/student-llm/secrets/api-key.txt"
_CLASSIC_RUN = "/workspace/student-llm/run"
_BASALT_SETTINGS = "/workspace/basalt-llm/risu.env"
_NEEDED = "這台主機同時有兩種部署，請加上 --engine 指定要操作哪一個。"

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
while ! grep -qz '^RISU_SERVICE=basalt$' "/proc/$!/environ"; do sleep 0.1; done"""
# 腳本呼叫這個指令、這個條件成立時出現：建立 run 資料夾時，或更早、第一次檢查 port 時。
_AT_THE_RUN_FOLDER = ("mkdir", f'[ "$*" = "-p {_CLASSIC_RUN}" ]')
_BEFORE_THAT = ("python3", '[ "$*" = "/dev/stdin check" ]')


def _services(container: str) -> list[list[int]]:
    return [pids_named(container, program) for program in ("llama-server", "basalt", "caddy*")]


def _refused(container: str, host: list[str], command: str, *options: str) -> list[str]:
    """command 被拒絕，主機上的檔案、資料夾、權限與服務沒有改變；回傳說明原因的那幾行。"""
    before = workspace_state(container), _services(container)
    code, out, err = risu(command, *host, *options)
    assert (code, out) == (1, ""), (command, out, err)
    assert (workspace_state(container), _services(container)) == before, command
    lines = err.splitlines()
    if command != "status":
        assert lines.pop() == f"這次的 {command} 沒有執行，主機上沒有任何變更。", err
    return lines


def test_a_command_acts_on_the_right_deployment_or_refuses(new_host, client_key):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)
    classic_model = ("--model-path", "/models/local.gguf")

    services = partial(_services, name)
    refused = partial(_refused, name, host)

    def run(command: str, *options: str) -> str:
        code, out, err = risu(command, *host, *options)
        assert code == 0, (command, out + err)
        return out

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
    for command in ("status", "verify", "restart", "stop", "key"):
        assert refused(command) == [_NEEDED], command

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


def test_unreadable_settings_keep_every_operation_but_stop_out(new_host, client_key):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)
    classic_model = ("--model-path", "/models/local.gguf")
    chosen = ("--engine", "llama.cpp")
    basalt_model = ("--engine", "basalt", "--model-path", "/models/local.basalt")
    record = "BASALT_HOME=/opt/basalt\nMODEL=/models/local.basalt\nNAME=class-llm\nCTX=4096\nPORT=18091\nPRIVATE=18090\n"
    advice = (
        "剛改過它的話，改回原來的內容即可。\n"
        "否則把這個檔案移到別處，再重新執行首次 deploy；要再給一次 --engine、模型與原本的選項。"
        "那次 deploy 會先停止這種部署還在執行的舊引擎與 Gateway。"
    )
    unreadable = [f"讀不到已保存的設定：{_CLASSIC_SETTINGS}", *advice.split("\n")]
    basalt_unreadable = [f"讀不到已保存的設定：{_BASALT_SETTINGS}", *advice.split("\n")]
    services = partial(_services, name)
    refused = partial(_refused, name, host)

    def run(command: str, *options: str) -> None:
        code, out, err = risu(command, *host, *options)
        assert code == 0, (command, out + err)

    def write_record(content: str) -> None:
        script = 'mkdir -p "${1%/*}" && cat > "$1"'
        in_host(name, "sh", "-c", script, "sh", _BASALT_SETTINGS, input=content.encode())

    def cut_in_half() -> bytes:
        in_host(name, "sh", "-c", 'truncate -s $(($(stat -c %s "$1") / 2)) "$1"', "sh", _CLASSIC_SETTINGS)
        return in_host(name, "cat", _CLASSIC_SETTINGS)

    run("deploy", *classic_model)
    key = in_host(name, "cat", _CLASSIC_KEY)
    # 開頭有 BOM 的設定照常可讀。
    add_bom = 'cp "$1" /root/config.json.saved && { printf "\\357\\273\\277"; cat /root/config.json.saved; } > "$1"'
    in_host(name, "sh", "-c", add_bom, "sh", _CLASSIC_SETTINGS)
    run("status", *chosen)
    in_host(name, "sh", "-c", 'cat /root/config.json.saved > "$1"', "sh", _CLASSIC_SETTINGS)
    cut_in_half()
    for command, options in (
        ("deploy", classic_model), ("switch", classic_model), ("restart", ()), ("verify", ()), ("key", ()),
        ("status", ()),
    ):
        assert refused(command, *chosen, *options) == unreadable, command

    # 要指定操作哪一個，排在設定讀不到之前；設定讀不到排在另一個家族正在執行之前。
    write_record(record)
    assert refused("verify") == [_NEEDED]
    write_record("")
    assert refused("deploy", *basalt_model) == basalt_unreadable
    in_host(name, "rm", _BASALT_SETTINGS)

    # 檢查設定的 Python 不能執行，不表示設定壞了。
    python = in_host(name, "sh", "-c", "command -v python3").decode().strip()
    in_host(name, "mv", python, "/root/python3.away")
    try:
        code, out, err = risu("status", *host, *chosen)
    finally:
        in_host(name, "mv", "/root/python3.away", python)
    assert code == 1, out + err
    assert "讀不到已保存的設定" not in out + err, out + err
    assert "請先準備 Python 3、CUDA 與所選推論引擎。" in err.splitlines(), out + err

    # 照訊息把檔案移到別處後首次 deploy：停掉舊引擎，載入要求的模型，API Key 不變。
    old_engine = pids_named(name, "llama-server")
    in_host(name, "mv", _CLASSIC_SETTINGS, "/root/config.json.unreadable")
    in_host(name, "cp", "/models/local.gguf", "/models/other.gguf")
    run("deploy", "--model-path", "/models/other.gguf")
    new_engine = pids_named(name, "llama-server")
    assert old_engine and new_engine and not set(old_engine) & set(new_engine), (old_engine, new_engine)
    assert loaded_model(name, "llama.cpp", key.decode().strip())[1] == "/models/other.gguf"
    assert in_host(name, "cat", _CLASSIC_KEY) == key

    # 保存的大小與修改時間是引擎載入時的：沒有啟動引擎的 deploy 保留原值。T-0010 之後改經指令檢查。
    def saved_facts() -> dict:
        return json.loads(in_host(name, "cat", _CLASSIC_SETTINGS))["model_files"]

    def file_facts() -> dict:
        size, mtime = in_host(name, "stat", "-L", "-c", "%s %Y", "/models/other.gguf").split()
        return {"other.gguf": [int(size), int(mtime)]}

    loaded = saved_facts()
    assert loaded == file_facts()
    engine = pids_named(name, "llama-server")
    in_host(name, "touch", "-d", "2001-02-03 04:05:06", "/models/other.gguf")
    run("deploy", *chosen)
    assert pids_named(name, "llama-server") == engine
    assert saved_facts() == loaded
    run("stop", *chosen)
    run("switch", "--model-path", "/models/other.gguf")
    assert saved_facts() == file_facts() != loaded

    # stop 不需要讀得到設定。
    broken = cut_in_half()
    run("stop")
    assert services() == [[], [], []]
    assert in_host(name, "cat", _CLASSIC_SETTINGS) == broken

    in_host(name, "mv", _CLASSIC_SETTINGS, "/root/config.json.unreadable")
    run("deploy", *basalt_model)

    # 紀錄裡的來源。T-0010、T-0012 之後改經指令檢查。
    six = in_host(name, "cat", _BASALT_SETTINGS).decode().splitlines()[:6]
    origin = ("SOURCE", "REPO", "FILE", "REVISION", "COMMIT")

    def restart_with(model: str, *more: str) -> dict[str, str]:
        """紀錄換成原來的六行加 more、模型是 model，restart；六行不變，回傳之後各行的值。"""
        lines = [f"MODEL={model}" if line.startswith("MODEL=") else line for line in six]
        write_record("".join(f"{line}\n" for line in [*lines, *more]))
        run("restart", "--engine", "basalt")
        after = in_host(name, "cat", _BASALT_SETTINGS).decode().splitlines()
        assert after[:6] == lines, after
        added = dict(line.split("=", 1) for line in after[6:])
        assert list(added) == [*origin, "LOCATION", "SIZE", "MTIME"], after
        size, mtime = in_host(name, "stat", "-L", "-c", "%s %Y", model).decode().split()
        assert (added["SIZE"], added["MTIME"]) == (size, mtime), after
        return added

    # v0.1.0 的六行紀錄：下載位置裡的模型由路徑推導，其他是主機上的模型。
    downloaded = "/workspace/basalt-llm/models/some-owner--some--repo/quant/model.basalt"
    link = 'mkdir -p "${1%/*}" && ln -s /models/local.basalt "$1"'
    in_host(name, "sh", "-c", link, "sh", downloaded)
    added = restart_with(downloaded)
    assert [added[key] for key in origin] == ["huggingface", "some-owner/some--repo", "quant/model.basalt", "", ""]
    assert added["LOCATION"] == "/models/local.basalt"
    added = restart_with("/models/local.basalt")
    assert [added[key] for key in origin] == ["local", "", "", "", ""]
    # 紀錄裡已經有來源時保留它。
    known = ["huggingface", "owner/repo", "model.basalt", "v2", "3" * 40]
    added = restart_with("/models/local.basalt", *(f"{key}={value}" for key, value in zip(origin, known)))
    assert [added[key] for key in origin] == known

    write_record("")
    for command in ("status", "key", "restart"):
        assert refused(command) == basalt_unreadable, command
    run("stop")
    assert services() == [[], [], []]
    # T-0026 改成經 `status` 檢查。
    stopped = in_host(name, "cat", "/workspace/risu/basalt-stop").decode()
    assert "earlier=running" in stopped.splitlines(), stopped

    # 六行少一行的紀錄。
    write_record(record.replace("PRIVATE=18090\n", ""))
    assert refused("status") == basalt_unreadable
