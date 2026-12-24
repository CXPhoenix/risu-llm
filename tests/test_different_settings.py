"""設定不同的 deploy 被拒絕、什麼都不改，並給出讓變更生效的 switch 指令。"""

import json
import shlex
from contextlib import contextmanager
from functools import partial

from exec_record import recording_execs
from probes import (
    clear_behaviour, end_foreign, events, gateway_status, in_host, install, listening_ports, loaded_model, pids_named,
    refused_unchanged, send_signal, service_pids, set_behaviour, start_foreign, wait_until_gone, workspace_state,
)
from risu_cli import command_text, command_words, risu, ssh_options
from stand_ins import models

_APP = "/workspace/student-llm"
_CONFIG = f"{_APP}/config.json"
_KEY = f"{_APP}/secrets/api-key.txt"
_DIFFERS = "這次要求的設定和已保存的不同："
_NO_MODEL = "這台主機還沒有部署，首次 deploy 要指定模型：--model-path，或 --repo（llama.cpp 與 basalt 另加 --file）。"


def _run(host: list[str], command: str, *options: str) -> str:
    code, out, err = risu(command, *host, *options)
    assert code == 0, (command, out + err)
    return out


def _write(name: str, path: str, content: str) -> None:
    in_host(name, "sh", "-c", 'mkdir -p "${1%/*}" && cat > "$1"', "sh", path, input=content.encode())


def _switch_line(machine, client_key, engine: str, *options: str) -> str:
    words = command_words(machine, client_key, "switch", "--engine", engine, *options)
    return f"執行這個變更：{command_text(['risu', *words])}"


def _last_change(name: str, family: str) -> list[str]:
    """主機上最後一次操作的紀錄。"""
    return in_host(name, "cat", f"/workspace/risu/{family}-change").decode().splitlines()


def _differs(refused, last_change, switch_line, options: tuple, differences: list[str], switch: tuple) -> None:
    """deploy 被拒絕：逐項列出 differences，最後是帶 switch 這些選項的指令；上一次操作的紀錄保持原樣。"""
    before = last_change()
    assert refused("deploy", *options) == [_DIFFERS, *differences, switch_line(*switch)]
    assert last_change() == before


def _printed_switch(refused, *options: str) -> list[str]:
    """deploy 被拒絕時印出的 switch 指令，不含程式名稱。"""
    program, *words = shlex.split(refused("deploy", *options)[-1].removeprefix("執行這個變更："))
    assert program == "risu", words
    return words


def _follow(words: list[str]) -> None:
    code, out, err = risu(*words)
    assert code == 0, (words, out + err)


def _stop_and_switch(refused, options: tuple, difference: str, explanation: str) -> None:
    """deploy 被拒絕：先停止服務再 switch，兩個指令照貼可完成。"""
    lines = refused("deploy", *options)
    assert lines[:3] == [_DIFFERS, difference, explanation], lines
    assert len(lines) == 5, lines
    for line, prefix in zip(lines[3:], ("先停止服務：", "執行這個變更：")):
        assert line.startswith(prefix), lines
        _follow(shlex.split(line.removeprefix(prefix))[1:])


def test_a_deploy_with_different_settings_is_refused_and_says_how_to_switch(new_host, client_key):
    # 主機自己匯出的同名變數不是這次要求的設定。
    machine = new_host(environment={
        "MODEL_NAME": "host-name", "CTX_SIZE": "4096", "PUBLIC_PORT": "19081",
        "MODEL_SOURCE": "local", "LOCAL_MODEL_PATH": "/models/local.gguf", "PARALLEL": "5",
    })
    name, host = machine.container, ssh_options(machine, client_key)
    refused = partial(refused_unchanged, name, host)
    run, write = partial(_run, host), partial(_write, name)

    def saved() -> dict:
        return json.loads(in_host(name, "cat", _CONFIG))

    # 首次 deploy 沒有指定模型：port 被占住時先說 port，之後才說沒有模型。
    foreign = start_foreign(name, 18080)
    assert refused("deploy") == [f"Port 18080 被別的程式占用：python3（PID {foreign}）。"]
    end_foreign(name, foreign)
    assert refused("deploy") == [_NO_MODEL]
    write("/workspace/basalt-llm/risu.env", "MODEL=/models/local.basalt\n")
    assert refused("deploy") == [
        _NO_MODEL.replace("這台主機還沒有部署", "llama.cpp／vLLM 尚未完成首次部署"),
        "這台主機有另一種部署，要操作它請加 --engine basalt。",
    ]
    in_host(name, "rm", "/workspace/basalt-llm/risu.env")

    # 首次部署的預設由遠端腳本填。
    run("deploy", "--model-path", "/models/local.gguf")
    assert [saved()[key] for key in ("name", "context", "public_port")] == ["class-llm", 8192, 18081]
    key = in_host(name, "cat", _KEY).decode().strip()
    assert loaded_model(name, "llama.cpp", key) == ("class-llm", "/models/local.gguf")
    assert 18081 in listening_ports(name)

    local = ("--model-path", "/models/local.gguf")
    other = ("--model-path", "/models/other.gguf")
    in_host(name, "cp", "/models/local.gguf", "/models/other.gguf")

    switch_line = partial(_switch_line, machine, client_key, "llama.cpp")
    last_change = partial(_last_change, name, "classic")
    differs = partial(_differs, refused, last_change, switch_line)

    # 有給而且不同的項目逐項列出；模型不是差異時，指令用已保存的模型。
    context = ("--context", "4096")
    context_differs = "  context：已保存 8192；這次要求 4096"
    differs(("--name", "course"), ["  名稱：已保存 class-llm；這次要求 course"], (*local, "--name", "course"))
    differs(context, [context_differs], (*local, *context))
    differs(("--parallel", "4"), ["  parallel：已保存 2；這次要求 4"], (*local, "--parallel", "4"))
    repository = ("--repo", "risu-test/llama", "--file", "local.gguf")
    saved_model = "  模型：已保存 --model-path /models/local.gguf；這次要求 "
    differs(repository, [saved_model + " ".join(repository)], repository)
    everything = ("--name", "course", *context, "--parallel", "4")
    differs(
        (*other, *everything),
        [
            saved_model + " ".join(other),
            "  名稱：已保存 class-llm；這次要求 course",
            context_differs,
            "  parallel：已保存 2；這次要求 4",
        ],
        (*other, *everything),
    )

    # Key 檔同時不能用時，說的是設定不同。
    usable = in_host(name, "cat", _KEY)
    write(_KEY, "two\nlines\n")
    differs(context, [context_differs], (*local, *context))
    write(_KEY, usable.decode())

    # 服務停止、只剩 Gateway 時同樣拒絕。
    run("stop")
    differs(context, [context_differs], (*local, *context))
    run("restart")
    (engine,) = pids_named(name, "llama-server")
    send_signal(name, engine, "KILL")
    wait_until_gone(name, engine)
    differs(context, [context_differs], (*local, *context))

    # 比的是保存的設定，不是執行中的模型。
    run("restart")
    kept = in_host(name, "cat", _CONFIG).decode()

    def rewrite(**changes) -> None:
        """改寫保存的設定；值是 None 的項目移除。"""
        settings = {**json.loads(kept), **changes}
        write(_CONFIG, json.dumps({key: value for key, value in settings.items() if value is not None}))

    rewrite(path="/models/other.gguf", local_model_path="/models/other.gguf")
    differs(local, ["  模型：已保存 --model-path /models/other.gguf；這次要求 --model-path /models/local.gguf"], local)

    # 保存的設定沒有某一項時，那一項不比。
    rewrite(parallel=None)
    before = workspace_state(name), service_pids(name)
    code, out, err = risu("deploy", *host, "--parallel", "9", *context)
    assert (code, out) == (1, ""), err
    assert (workspace_state(name), service_pids(name)) == before
    # 提示來自主機的 stderr，和拒絕訊息誰先到不固定。
    lines = err.splitlines()
    lines.remove("已保存的設定沒有記錄 parallel，沒有比較這一項。")
    assert lines == [
        _DIFFERS, context_differs, switch_line(*local, *context), "這次的 deploy 沒有執行，主機上沒有任何變更。",
    ]

    # 記錄的大小與時間屬於另一個路徑時不拿來比。
    rewrite(model_files={"path": "/models/elsewhere.gguf", "files": {"local.gguf": [1, 1]}})
    engine = pids_named(name, "llama-server")
    code, out, err = risu("deploy", *host, *local)
    assert code == 0, out + err
    assert "已保存的設定沒有記錄模型檔的大小與時間，沒有比較這一項。" in err.splitlines(), err
    assert pids_named(name, "llama-server") == engine
    write(_CONFIG, kept)

    # 不必重啟引擎的 deploy 沒通過驗證，保存的模型檔又不完好：引擎照常服務，不停也不重啟。
    weights, away = "/models/local.gguf", "/root/local.gguf.away"

    def fails_and_keeps_the_engine(process: str = "llama-server", *options: str) -> None:
        engine = pids_named(name, process)
        code, out, err = risu("deploy", *host, *options)
        assert (code, pids_named(name, process)) == (1, engine) and engine, out + err
        # 沒有檢查模型，就不說檢查過。
        assert "Gateway 預檢已完成；現在切換服務，進行中的請求會中斷。" in err.splitlines(), err
        assert "原服務狀態已恢復。" in err.splitlines() and pids_named(name, "caddy*"), out + err

    set_behaviour(name, "reply-text", "x")
    in_host(name, "mv", weights, away)
    fails_and_keeps_the_engine()
    in_host(name, "mv", away, weights)
    in_host(name, "touch", "-d", "2001-02-03 04:05:06", weights)
    fails_and_keeps_the_engine()
    clear_behaviour(name, "reply-text")
    run("deploy")

    # 設定相同的 deploy 沿用保存的模型：main 已經移到新版也不查下載站，引擎不換。
    downloaded = ("--repo", "risu-test/llama", "--file", "model.gguf")
    older = ("--revision", models.OLDER)
    run("switch", *downloaded, *older, "--name", "course", "--parallel", "3")
    engine = pids_named(name, "llama-server")
    asked = len(events(name, "hub"))
    for revision in ((), older):
        run("deploy", *downloaded, *revision)
        assert pids_named(name, "llama-server") == engine
    assert len(events(name, "hub")) == asked
    # 保存時去掉的前後空白，比對時也去掉。
    run("deploy", "--repo", "risu-test/llama ", "--file", " model.gguf")

    # 不同的 revision、用路徑指同一個檔，都是不同的模型。
    saved_download = f"  模型：已保存 {' '.join(downloaded)} --revision {models.OLDER}；這次要求 "
    newer = (*downloaded, "--revision", "main")
    differs(newer, [saved_download + " ".join(newer)], newer)
    by_path = ("--model-path", loaded_model(name, "llama.cpp", key)[1])
    differs(by_path, [saved_download + " ".join(by_path)], by_path)

    # 主機的環境檔指向另一個 llama-server：仍用保存的那一個。
    server, env_file = "/usr/local/bin/llama-server", "/workspace/llama-cpp-env.sh"
    in_host(name, "sh", "-c", 'mkdir -p /root/other && cp -p "$1" /root/other/', "sh", server)
    another_server = "export LLAMA_SERVER_BIN=/root/other/llama-server\n"
    write(env_file, another_server)
    run("deploy")
    assert saved()["binary"] == server
    in_host(name, "rm", env_file)

    # 檔案換過：引擎在執行時不受影響；停止後不啟動它，指出 switch。
    weights = loaded_model(name, "llama.cpp", key)[1]
    in_host(name, "touch", "-d", "2001-02-03 04:05:06", weights)
    run("deploy")
    assert pids_named(name, "llama-server") == engine
    run("stop")
    unusable = "這次要求的設定和已保存的相同，但要啟動推論引擎，而它需要的檔案和載入時不同，或不在。"
    changed = "已保存的模型檔，大小或修改時間和載入時不同。"
    reload = switch_line(*downloaded, *older).replace("執行這個變更", "重新載入模型")
    # 這個拒絕寫下操作紀錄；紀錄以外的都不變。
    recorded = partial(refused, left_out=("/workspace/risu/classic-change",))
    assert recorded("deploy") == [unusable, changed, reload]
    record = last_change()
    assert (record[0], record[-1]) == ("operation=deploy", "outcome=failed"), record
    in_host(name, "mv", server, "/root/llama-server.away")
    lines = recorded("deploy")
    in_host(name, "mv", "/root/llama-server.away", server)
    prepare = command_text(["risu", *command_words(machine, client_key, "prepare", "--engine", "llama.cpp")])
    gone = "已保存的推論引擎程式不在或不能執行，switch 會使用現在安裝的那一個。"
    assert lines == [unusable, changed, gone, f"沒有安裝的話先執行：{prepare}", reload]

    def stops_nothing(message: str, *options: str) -> str:
        """deploy 失敗，沒有停止或更換任何服務；回傳含 message 的那一行。"""
        before = service_pids(name), in_host(name, "cat", _CONFIG)
        code, out, err = risu("deploy", *host, *options)
        assert (code, out) == (1, ""), err
        assert (service_pids(name), in_host(name, "cat", _CONFIG)) == before
        (line,) = [line for line in err.splitlines() if message in line]
        return line

    # 引擎在執行、Key 檔改過要重啟，保存的模型檔卻換過：在停止任何服務之前拒絕。
    run("restart")
    in_host(name, "touch", "-d", "2002-03-04 05:06:07", weights)
    usable = in_host(name, "cat", _KEY).decode()
    write(_KEY, "Class_room-2026\n")
    stop_llama = command_text(["risu", *command_words(machine, client_key, "stop", "--engine", "llama.cpp")])
    assert recorded("deploy") == [unusable, changed, f"先停止服務：{stop_llama}", reload]
    write(_KEY, usable)

    # 只剩 Gateway：啟動引擎之前，保存的執行檔要通過和首次部署相同的檢查，別處的 llama-server 不能代替它。
    run("restart")
    (engine_pid,) = pids_named(name, "llama-server")
    send_signal(name, engine_pid, "KILL")
    wait_until_gone(name, engine_pid)
    write(env_file, another_server)
    in_host(name, "cp", "-p", server, "/root/llama-server.kept")
    install(name, server, "exit 1")
    stops_nothing("llama-server --help 執行失敗")
    in_host(name, "cp", "-p", "/root/llama-server.kept", server)
    run("deploy")
    assert pids_named(name, "llama-server") and saved()["binary"] == server
    in_host(name, "rm", env_file)

    printed_switch = partial(_printed_switch, refused)

    def kept_settings() -> list:
        return [saved()[item] for item in ("name", "context", "parallel", "revision", "commit")]

    def serves(commit: str) -> bool:
        weights = loaded_model(name, "llama.cpp", key)[1]
        return in_host(name, "cat", weights) == models.REPOS["risu-test/llama"][commit]["model.gguf"]

    # 印出的指令照貼：仍是舊版，沒有改的項目與保存的 revision 不變。同一個倉庫與檔案沒給 revision 時也一樣。
    _follow(printed_switch("--context", "4096"))
    assert kept_settings() == ["course", 4096, 3, models.OLDER, models.OLDER] and serves(models.OLDER)
    run("switch", *downloaded)
    assert kept_settings() == ["course", 4096, 3, models.OLDER, models.OLDER] and serves(models.OLDER)

    # 保存的 revision 是 main 時，印出的指令給 commit；照做之後保存的仍是 main。
    run("switch", *downloaded, "--revision", "main")
    assert kept_settings()[3:] == ["main", models.NEWER] and serves(models.NEWER)
    words = printed_switch("--context", "8192")
    assert words[words.index("--revision") + 1] == models.NEWER, words
    _follow(words)
    assert kept_settings() == ["course", 8192, 3, "main", models.NEWER]
    engine = pids_named(name, "llama-server")
    # 保存的名稱與保存的 commit 都算相同。
    for revision in ("main", models.NEWER):
        run("deploy", *downloaded, "--revision", revision)
        assert pids_named(name, "llama-server") == engine
    assert "部署完成；Model：other；" in run("switch", *downloaded, "--name", "other")

    # 換引擎：沒給模型時沒有指令；給了模型時印出的指令照貼可完成，之後同樣的 deploy 算相同。
    assert refused("deploy", "--engine", "vllm") == [
        _DIFFERS,
        "  引擎：已保存 llama.cpp；這次要求 vllm",
        "要沿用已保存的部署，加上 --engine llama.cpp 再執行一次；要換成 vllm，請用 --model-path 或 --repo 指定它的模型。",
    ]
    folder = "/models/local-transformers"
    vllm = ("--engine", "vllm", "--model-path", folder)
    _follow(printed_switch(*vllm))
    engine = pids_named(name, "vllm")
    assert engine and saved()["engine"] == "vllm" and saved()["name"] == "other"
    run("deploy", *vllm)
    assert pids_named(name, "vllm") == engine

    # 目錄裡記錄過的檔換過就是不同的模型；多出來的檔案不算。
    tokenizer = f"{folder}/tokenizer.json"
    in_host(name, "cp", "-p", tokenizer, "/root/tokenizer.kept")
    in_host(name, "touch", "-d", "2001-02-03 04:05:06", tokenizer)
    same_path = f"--model-path {folder}"
    stop = command_text(["risu", *command_words(machine, client_key, "stop", "--engine", "vllm")])
    lines = refused("deploy", *vllm)
    assert lines[:-1] == [
        _DIFFERS,
        f"  模型：已保存 {same_path}；這次要求 {same_path}",
        "已保存的模型檔，大小或修改時間和載入時不同。switch 會載入這個路徑現在的檔案。",
        f"先停止服務：{stop}",
    ]
    assert lines[-1].startswith("執行這個變更："), lines
    in_host(name, "cp", "-p", "/root/tokenizer.kept", tokenizer)
    write(f"{folder}/extra.json", "{}")
    run("deploy", *vllm)
    assert pids_named(name, "vllm") == engine

    # 本機的 GGUF 換過、連結改指別處：先停止再 switch，兩個指令照貼可完成。
    link, first, second = "/models/link.gguf", "/models/first.gguf", "/models/second.gguf"
    make = 'cp /models/local.gguf "$1" && cp /models/local.gguf "$2" && ln -s "$1" "$3"'
    in_host(name, "sh", "-c", make, "sh", first, second, link)
    _follow(printed_switch("--model-path", link))
    moved_to = f"  模型：已保存 --model-path {link}；這次要求 --model-path {link}"

    stop_and_switch = partial(_stop_and_switch, refused, ("--model-path", link), moved_to)

    in_host(name, "touch", "-d", "2001-02-03 04:05:06", first)
    stop_and_switch("已保存的模型檔，大小或修改時間和載入時不同。switch 會載入這個路徑現在的檔案。")
    # 連結改指新檔、舊檔刪掉：讀得到，通到的位置不同。
    in_host(name, "sh", "-c", 'ln -sfn "$1" "$2" && rm "$3"', "sh", second, link, first)
    stop_and_switch("已保存的模型路徑現在通到別的位置。switch 會載入這個路徑現在的檔案。")
    assert loaded_model(name, "llama.cpp", key) == ("other", second)

    # 連結刪掉、目標還在：從保存的路徑讀不到。
    in_host(name, "rm", link)
    assert refused("deploy", "--model-path", link)[:3] == [
        _DIFFERS, moved_to, "從已保存的路徑讀不到模型檔。請先讓檔案恢復，再執行一次同樣的指令，照那時的說明做。",
    ]
    in_host(name, "ln", "-s", second, link)
    run("deploy", "--model-path", link)

    # 被拒絕的 deploy 不動正在執行的服務，包括換過設定的 Gateway。
    (gateway,) = pids_named(name, "caddy*")
    send_signal(name, gateway, "TERM")
    wait_until_gone(name, gateway)
    write("/root/open.Caddyfile", "{\n\tadmin off\n}\nhttp://:18081 {\n\trespond 200\n}\n")
    open_gateway = (
        "RISU_SERVICE=classic XDG_DATA_HOME=/tmp/open XDG_CONFIG_HOME=/tmp/open setsid "
        f"{_APP}/bin/caddy-2.11.9 run --config /root/open.Caddyfile --adapter caddyfile >/tmp/open.log 2>&1 </dev/null & "
        "until curl -s -o /dev/null http://127.0.0.1:18081/; do sleep 0.1; done"
    )
    in_host(name, "timeout", "30", "sh", "-c", open_gateway)
    assert refused("deploy", "--context", "2048")[0] == _DIFFERS
    assert gateway_status(name, "/v1/models") == "200"

    # vLLM 保存的執行檔也要通過檢查，引擎沒在執行時不啟動任何服務。
    _follow(printed_switch(*vllm))
    run("stop")
    program = "/usr/local/bin/vllm"
    in_host(name, "cp", "-p", program, "/root/vllm.kept")
    install(name, program, "exit 1")
    stops_nothing("vllm serve 缺少必要參數或無法執行", "--engine", "vllm")
    in_host(name, "cp", "-p", "/root/vllm.kept", program)
    run("deploy", "--engine", "vllm")
    (engine_pid,) = pids_named(name, "vllm")

    # 保存的設定沒有檔案紀錄、模型目錄是空的：執行中的引擎不停；只剩 Gateway 時在停止它之前拒絕。
    write(_CONFIG, json.dumps({key: value for key, value in saved().items() if key != "model_files"}))
    in_host(name, "sh", "-c", 'mv "$1" /root/folder.away && mkdir "$1"', "sh", folder)
    set_behaviour(name, "reply-text", "x")
    fails_and_keeps_the_engine("vllm", "--engine", "vllm")
    clear_behaviour(name, "reply-text")
    supervisor = json.loads(in_host(name, "cat", f"{_APP}/run/vllm.json"))["pid"]
    send_signal(name, engine_pid, "KILL")
    wait_until_gone(name, supervisor)
    assert pids_named(name, "caddy*")
    assert recorded("deploy", "--engine", "vllm")[:2] == [
        unusable, "從已保存的路徑讀不到模型檔。請先讓檔案恢復，再執行一次同樣的指令，照那時的說明做。",
    ]


_BASALT_APP = "/workspace/basalt-llm"
_BASALT_SETTINGS = f"{_BASALT_APP}/risu.env"


def test_a_basalt_deploy_compares_with_the_saved_settings(new_host, client_key):
    # 主機自己匯出的同名變數不是這次要求的設定。
    machine = new_host("--cap-add", "SYS_PTRACE", environment={"MODEL_NAME": "host-name", "CTX_SIZE": "4096"})
    name, host = machine.container, ssh_options(machine, client_key)
    engine = ("--engine", "basalt")
    refused = partial(refused_unchanged, name, host)
    run, write = partial(_run, host), partial(_write, name)
    switch_line = partial(_switch_line, machine, client_key, "basalt")
    last_change = partial(_last_change, name, "basalt")
    differs = partial(_differs, refused, last_change, switch_line)

    def saved() -> dict[str, str]:
        return dict(line.split("=", 1) for line in in_host(name, "cat", _BASALT_SETTINGS).decode().splitlines())

    @contextmanager
    def without_python():
        """主機沒有系統 python3。"""
        python = in_host(name, "sh", "-c", "command -v python3").decode().strip()
        in_host(name, "mv", python, "/root/python3.away")
        try:
            yield
        finally:
            in_host(name, "mv", "/root/python3.away", python)

    local = ("--model-path", "/models/local.basalt")
    # 沒給模型而 port 被占住：先說 port。
    foreign = start_foreign(name, 18080)
    assert refused("deploy", *engine) == [f"Port 18080 被別的程式占用：python3（PID {foreign}）。"]
    end_foreign(name, foreign)
    with without_python():
        assert refused("deploy", *engine) == [_NO_MODEL]
    run("deploy", *engine, *local)
    assert [saved()[item] for item in ("NAME", "CTX")] == ["class-llm", "8192"]

    # 有給而且不同的名稱與 context 逐項列出；指令用已保存的模型。
    context = ("--context", "4096")
    context_differs = "  context：已保存 8192；這次要求 4096"
    with without_python():
        differs(
            (*engine, "--name", "course"), ["  名稱：已保存 class-llm；這次要求 course"], (*local, "--name", "course")
        )
        differs((*engine, *context), [context_differs], (*local, *context))

    # Key 檔同時不能用時，說的是設定不同。
    key_file = f"{_BASALT_APP}/secrets/api-key.txt"
    usable = in_host(name, "cat", key_file)
    write(key_file, "two\nlines\n")
    differs((*engine, *context), [context_differs], (*local, *context))
    write(key_file, usable.decode())

    other = ("--model-path", "/models/other.basalt")
    in_host(name, "cp", "/models/local.basalt", "/models/other.basalt")
    saved_model = "  模型：已保存 --model-path /models/local.basalt；這次要求 "
    with without_python():
        differs((*engine, *other), [saved_model + " ".join(other)], other)
        repository = ("--repo", "risu-test/basalt", "--file", "model.basalt")
        differs((*engine, *repository), [saved_model + " ".join(repository)], repository)
        everything = ("--name", "course", *context)
        differs(
            (*engine, *other, *everything),
            [saved_model + " ".join(other), "  名稱：已保存 class-llm；這次要求 course", context_differs],
            (*other, *everything),
        )

    # 要求的路徑含 API Key 時，不論檔案在不在，輸出與程序參數都沒有 Key，也沒有指令。
    key = in_host(name, "cat", f"{_BASALT_APP}/secrets/api-key.txt").decode().strip()
    copy = 'IFS= read -r to && cp /models/local.basalt "$to"'
    in_host(name, "sh", "-c", copy, input=f"/models/at-{key}.basalt\n".encode())
    with recording_execs(machine, client_key) as recording:
        with without_python():
            for place in ("at", "gone"):
                assert refused("deploy", *engine, "--model-path", f"/models/{place}-{key}.basalt") == [
                    _DIFFERS,
                    f"{saved_model}--model-path /models/{place}-[REDACTED].basalt",
                    "這次要求的值含有 API Key，所以不顯示指令。"
                    "要執行這個變更，請對同一台主機、用同樣的連線選項執行 risu switch，加上這次 deploy 的選項。",
                ]
        execs = recording.finish()
    assert execs and not [e.args for e in execs if any(key in arg for arg in e.args)]

    # 引擎結束、只剩 Gateway 時同樣拒絕，Gateway 不動。
    (engine_pid,) = pids_named(name, "basalt")
    send_signal(name, engine_pid, "KILL")
    wait_until_gone(name, engine_pid)
    assert pids_named(name, "caddy*")
    with without_python():
        differs((*engine, *context), [context_differs], (*local, *context))

    # 服務停止時同樣拒絕。
    run("stop", *engine)
    with without_python():
        differs((*engine, *context), [context_differs], (*local, *context))
    # --parallel 對 Basalt 不算差異。
    run("deploy", *engine, "--parallel", "4")

    # 主機上的模型檔搬走再連回來：讀得到，通到的位置不同。檔案不在：讀不到。
    weights = "/models/local.basalt"
    stop = command_text(["risu", *command_words(machine, client_key, "stop", *engine)])
    unusable = "這次要求的設定和已保存的相同，但要啟動推論引擎，而它需要的檔案和載入時不同，或不在。"
    reload = [f"先停止服務：{stop}", switch_line(*local).replace("執行這個變更", "重新載入模型")]
    recorded = partial(refused, left_out=("/workspace/risu/basalt-change",))
    in_host(name, "sh", "-c", 'mv "$1" /root/moved.basalt && ln -s /root/moved.basalt "$1"', "sh", weights)
    assert recorded("deploy", *engine) == [
        unusable, "已保存的模型路徑現在通到別的位置。switch 會載入這個路徑現在的檔案。", *reload,
    ]
    in_host(name, "rm", weights)
    assert recorded("deploy", *engine)[:2] == [unusable, "從已保存的路徑讀不到模型檔。請先讓檔案恢復，再執行一次同樣的指令，照那時的說明做。"]
    in_host(name, "mv", "/root/moved.basalt", weights)
    run("deploy", *engine)

    # 本機模型檔換過、連結改指別處：先停止再 switch，兩個指令照貼可完成。
    link, first, second = "/models/link.basalt", "/models/first.basalt", "/models/second.basalt"
    make = 'cp /models/local.basalt "$1" && cp /models/local.basalt "$2" && ln -s "$1" "$3"'
    in_host(name, "sh", "-c", make, "sh", first, second, link)
    run("switch", *engine, "--model-path", link)
    linked = (*engine, "--model-path", link)
    moved_to = f"  模型：已保存 --model-path {link}；這次要求 --model-path {link}"
    stop_and_switch = partial(_stop_and_switch, refused, linked, moved_to)

    in_host(name, "touch", "-d", "2001-02-03 04:05:06", first)
    with without_python():
        refused("deploy", *linked)
    stop_and_switch("已保存的模型檔，大小或修改時間和載入時不同。switch 會載入這個路徑現在的檔案。")
    in_host(name, "ln", "-sfn", second, link)
    stop_and_switch("已保存的模型路徑現在通到別的位置。switch 會載入這個路徑現在的檔案。")
    assert [saved()[item] for item in ("MODEL", "LOCATION")] == [link, second]
    # 連結通到的那個路徑也是同一個模型。
    run("deploy", *engine, "--model-path", second)

    # 連結的目標名稱有換行：保存的位置是一行，同樣的 deploy 仍算相同。
    broken = "/models/two\nlines.basalt"
    in_host(name, "sh", "-c", 'cp /models/local.basalt "$1" && ln -sfn "$1" "$2"', "sh", broken, link)
    run("switch", *engine, "--model-path", link)
    run("deploy", *linked)
    assert saved()["LOCATION"] == "/models/two lines.basalt"

    # 保存的設定沒有記錄大小與時間：位置相同就算相同，並說沒有比較。
    in_host(name, "sed", "-i", "/^SIZE=/d; /^MTIME=/d", _BASALT_SETTINGS)
    code, out, err = risu("deploy", *host, *linked)
    assert code == 0, out + err
    assert "已保存的設定沒有記錄模型檔的大小與時間，沒有比較這一項。" in err.splitlines(), err

    # 設定相同的 deploy 沿用保存的模型：main 已經移到新版也不查下載站，載入同一個檔。
    downloaded = ("--repo", "risu-test/basalt", "--file", "model.basalt")
    older = ("--revision", models.OLDER)
    run("switch", *engine, *downloaded, *older, "--name", "course", "--context", "4096")

    def kept_settings() -> list[str]:
        return [saved()[item] for item in ("NAME", "CTX", "REVISION", "COMMIT")]

    def serves(commit: str) -> bool:
        weights = loaded_model(name, "basalt", key)[1]
        return in_host(name, "cat", weights) == models.REPOS["risu-test/basalt"][commit]["model.basalt"]

    asked = len(events(name, "hub"))
    for revision in ((), older):
        run("deploy", *engine, *downloaded, *revision)
        assert kept_settings() == ["course", "4096", models.OLDER, models.OLDER] and serves(models.OLDER)
        assert saved()["SOURCE"] == "huggingface"
    assert len(events(name, "hub")) == asked

    newer = (*downloaded, "--revision", "main")
    saved_download = f"  模型：已保存 {' '.join(downloaded)} --revision {models.OLDER}；這次要求 "
    differs((*engine, *newer), [saved_download + " ".join(newer)], newer)

    # 印出的指令照貼：仍是舊版，沒有改的項目與保存的 revision 不變。同一個倉庫與檔案沒給 revision 時也一樣。
    printed_switch = partial(_printed_switch, refused)
    _follow(printed_switch(*engine, "--context", "8192"))
    assert kept_settings() == ["course", "8192", models.OLDER, models.OLDER] and serves(models.OLDER)
    run("switch", *engine, *downloaded)
    assert kept_settings() == ["course", "8192", models.OLDER, models.OLDER] and serves(models.OLDER)

    # 保存的 revision 是 main 時，印出的指令給 commit；照做之後保存的仍是 main。
    run("switch", *engine, *downloaded, "--revision", "main")
    assert kept_settings()[2:] == ["main", models.NEWER] and serves(models.NEWER)
    words = printed_switch(*engine, "--context", "4096")
    assert words[words.index("--revision") + 1] == models.NEWER, words
    _follow(words)
    assert kept_settings() == ["course", "4096", "main", models.NEWER]
    # 保存的名稱與保存的 commit 都算相同。
    for revision in ("main", models.NEWER):
        run("deploy", *engine, *downloaded, "--revision", revision)
    assert "模型名稱：other" in run("switch", *engine, *downloaded, "--name", "other")

    # 來源不同就是不同的模型，即使路徑通到保存的那個檔。
    weights = saved()["MODEL"]
    by_path = ("--model-path", weights)
    differs(
        (*engine, *by_path),
        [f"  模型：已保存 --repo risu-test/basalt --file model.basalt --revision main；這次要求 --model-path {weights}"],
        by_path,
    )

    # v0.1.0 的紀錄沒有來源與位置：路徑通到保存的模型就算相同，並說沒有比較哪些。
    record = in_host(name, "cat", _BASALT_SETTINGS).decode()
    write(_BASALT_SETTINGS, "".join(record.splitlines(keepends=True)[:6]))
    code, out, err = risu("deploy", *host, *engine, *by_path)
    assert code == 0, out + err
    assert "已保存的設定沒有記錄模型檔的位置、大小與時間，沒有比較這一項。" in err.splitlines(), err
    assert saved()["MODEL"] == weights

    # 下載的模型檔搬到別處、原來的路徑連過去，之後又搬回來：檢查的是要載入的那個檔，都算相同。
    run("switch", *engine, *downloaded, *older)
    in_host(name, "sh", "-c", 'mv "$1" "$2" && ln -s "$2" "$1"', "sh", weights, "/root/moved.basalt")
    run("deploy", *engine)
    in_host(name, "sh", "-c", 'rm "$1" && mv "$2" "$1"', "sh", weights, "/root/moved.basalt")
    run("deploy", *engine)

    # 設定相同但保存的模型檔換過、或執行檔不在：寫下操作紀錄後拒絕，服務不停，指出 stop 與 switch。
    stop = command_text(["risu", *command_words(machine, client_key, "stop", *engine)])
    unusable = "這次要求的設定和已保存的相同，但要啟動推論引擎，而它需要的檔案和載入時不同，或不在。"
    reload = [f"先停止服務：{stop}", switch_line(*downloaded, *older).replace("執行這個變更", "重新載入模型")]
    recorded = partial(refused, left_out=("/workspace/risu/basalt-change",))

    def assert_refused(*reasons: str) -> None:
        assert recorded("deploy", *engine) == [unusable, *reasons, *reload]
        record = last_change()
        assert (record[0], record[-1]) == ("operation=deploy", "outcome=failed"), record

    in_host(name, "touch", "-r", weights, "/root/loaded-at")
    in_host(name, "touch", "-d", "2001-02-03 04:05:06", weights)
    assert_refused("已保存的模型檔，大小或修改時間和載入時不同。")
    in_host(name, "touch", "-r", "/root/loaded-at", weights)
    program = "/opt/basalt/bin/basalt"
    in_host(name, "mv", program, "/root/basalt.away")
    with without_python():
        assert_refused("已保存的推論引擎程式不在或不能執行，switch 會使用現在安裝的那一個，沒有安裝時會下載官方版。")
    in_host(name, "mv", "/root/basalt.away", program)
    run("deploy", *engine)
