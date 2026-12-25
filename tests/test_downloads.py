"""下載模型：中斷後接續，另一版不動到使用中的檔案。真的 risu、sshd 與下載函式庫，下載站是替身。"""

import re
import shlex
import time
from functools import partial

from probes import (
    clear_behaviour, clock, events, in_host, loaded_model, pids_named, send_signal, set_behaviour,
)
from risu_cli import risu, start_risu, ssh_options
from stand_ins import models

_REPO = "risu-test/large"
_VLLM_REPO = "risu-test/large-vllm"
_BASALT_REPO = "risu-test/large-basalt"
_WEIGHTS = "model.safetensors"
_SIZE = 24 * 1024 * 1024
# 傳輸停住或被重設的位置。huggingface_hub 每收滿 10 MiB 寫一次，這裡讓檔案裡剛好有一段。
_HALF = 15 * 1024 * 1024
_KEY = "/workspace/student-llm/secrets/api-key.txt"
_BASALT_KEY = "/workspace/basalt-llm/secrets/api-key.txt"
_CONFIG = "/workspace/student-llm/config.json"

# 在下載站放一個版本：模型檔的內容由 commit 決定，每次相同（GGUF 與 safetensors 有各自的標頭）。印出它的 SHA-256。
# vLLM 的版本另有設定等小檔，以及一個不該下載的 pytorch_model.bin。
_PUBLISH = """
import hashlib, json, pathlib, struct, sys
repo, commit, size, file = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
folder = pathlib.Path("/opt/risu-test/hub/repos", repo, commit)
folder.mkdir(parents=True)
body = hashlib.shake_256(commit.encode()).digest
if file == "model.gguf":
    data = b"GGUF" + struct.pack("<I", 3) + body(size - 8)
elif file == "model.basalt":
    data = body(size)
else:
    def header(n):
        return json.dumps({"weight": {"dtype": "U8", "shape": [n], "data_offsets": [0, n]}}).encode()
    n = size - 8 - len(header(size))
    data = struct.pack("<Q", len(header(n))) + header(n) + body(n)
    small = {"config.json": b'{"model_type": "risu-test"}', "tokenizer.json": b'{"version": "1.0"}',
             "merges.txt": b"risu test", "pytorch_model.bin": b"other format"}
    for name, content in small.items():
        (folder / name).write_bytes(content)
(folder / file).write_bytes(data)
print(hashlib.sha256(data).hexdigest())
"""

# 正在下載模型的 python：llama.cpp 與 vLLM 的是 manager.py，Basalt 的是 uv 工具環境裡的（不是 uv 自己）。
_DOWNLOADER = (
    "for p in /proc/[0-9]*; do tr '\\0' ' ' 2>/dev/null < $p/cmdline "
    "| grep -qE '^(/workspace/student-llm/hf-venv/bin/python /dev/stdin |([^ ]*/)?python[0-9.]* -I -c )' "
    "&& echo ${p#/proc/}; done; true"
)


def _publish(container: str, commit: str, repo: str = _REPO, file: str = "model.gguf") -> str:
    return in_host(container, "python3", "-c", _PUBLISH, repo, commit, str(_SIZE), file).decode().strip()


def _copy_published(container: str, commit: str, path: str, repo: str = _REPO, file: str = "model.gguf") -> None:
    """把下載站上 commit 那一版的檔案寫到 path。"""
    in_host(container, "cp", f"/opt/risu-test/hub/repos/{repo}/{commit}/{file}", path)


def _hashes(container: str, folder: str) -> dict[str, str]:
    """資料夾裡每個檔案的 SHA-256。"""
    script = 'cd "$1" && find . -type f -exec sha256sum {} +'
    lines = in_host(container, "sh", "-c", script, "sh", folder).decode().splitlines()
    return {path.removeprefix("./"): digest for digest, path in (line.split(maxsplit=1) for line in lines)}


def _published(container: str, commit: str) -> dict[str, str]:
    """vLLM 的版本裡應該下載的檔案。"""
    found = _hashes(container, f"/opt/risu-test/hub/repos/{_VLLM_REPO}/{commit}")
    del found["pytorch_model.bin"]
    return found


def _run(host: list[str], command: str, *options: str, expected: int = 0) -> str:
    code, out, err = risu(command, *host, *options)
    assert code == expected, (command, out + err)
    return out + err


def _partial_files(container: str) -> dict[str, int]:
    """還沒下載完的檔案與大小。"""
    where = ["/workspace", "-path", "*/models/*", "-name", "*.part"]
    found = in_host(container, "find", *where, "-printf", "%s %p\\n").decode()
    return {path: int(size) for size, path in (line.split(" ", 1) for line in found.splitlines())}


def _file_requests(container: str, since: float, keys: tuple[str, ...] = ("event", "start")) -> list[tuple]:
    """since 之後取檔內容的請求：第一個 port 的 GET（file）與轉址後第二個 port 的（content），附起點。"""
    return [
        tuple(e[key] for key in keys) for e in events(container, "hub")
        if e["time"] > since and (e["event"] == "content" or e["event"] == "file" and e["method"] == "GET")
    ]


def _sha256(container: str, path: str) -> str:
    return in_host(container, "sha256sum", path).decode().split()[0]


def _loaded(container: str, engine: str = "llama.cpp") -> tuple[str, str]:
    """引擎載入的路徑與權重檔的 SHA-256；vLLM 的路徑是資料夾。"""
    key = in_host(container, "cat", _BASALT_KEY if engine == "basalt" else _KEY).decode().strip()
    path = loaded_model(container, engine, key)[1]
    return path, _sha256(container, f"{path}/{_WEIGHTS}" if engine == "vllm" else path)


def _file_state(container: str, path: str) -> str:
    """檔案（path 是資料夾時，裡面每一個）的內容、大小與修改時間。"""
    script = '{ find "$1" -type f -exec sha256sum {} + -exec stat -c "%n %s %y" {} +; } | sort'
    return in_host(container, "sh", "-c", script, "sh", path).decode()


def _wait_until_held(container: str, since: float, run) -> None:
    """等到下載站停在半路，而且收到的部分已經寫進檔案。"""
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        held = any(e["event"] == "held" and e["time"] > since for e in events(container, "hub"))
        if held and any(_partial_files(container).values()):
            return
        assert run.process.poll() is None, run.output()
        time.sleep(0.2)
    raise AssertionError("傳輸沒有停在半路，或沒有寫進 .part")


def _kill_half_way(container: str, host: list[str], command: str, *options: str) -> tuple[int, str, str]:
    """command 下載到一半時以 SIGKILL 結束下載的程序，回傳指令的結果與留下的 .part。"""
    set_behaviour(container, "hold-transfer", str(_HALF))
    since = clock(container)
    run = start_risu(command, *host, *options)
    try:
        _wait_until_held(container, since, run)
        (pid,) = in_host(container, "sh", "-c", _DOWNLOADER).decode().split()
        send_signal(container, int(pid), "KILL")
        code, out, err = run.wait()
    finally:
        run.kill()
    clear_behaviour(container, "hold-transfer")
    ((part, size),) = _partial_files(container).items()
    assert 0 < size < _SIZE, size
    return code, out + err, part


def _refused_switch(
    name: str, host: list[str], behaviour: str, *options: str, value: str = "403", engine: str = "llama.cpp"
) -> tuple[str, list]:
    """下載站照行為檔回應（預設以 403 拒絕）時 switch 以 1 結束，引擎仍是原來的程序與模型；回傳輸出與取檔請求。"""
    process = "llama-server" if engine == "llama.cpp" else engine
    before = pids_named(name, process), _loaded(name, engine)
    set_behaviour(name, behaviour, value)
    since = clock(name)
    output = _run(host, "switch", *options, expected=1)
    clear_behaviour(name, behaviour)
    assert (pids_named(name, process), _loaded(name, engine)) == before
    return output, _file_requests(name, since)


def _without_a_size(name: str, host: list[str], source: list[str]) -> None:
    """下載站不給大小與 SHA-256：照常下載。"""
    sixth = _publish(name, "6" * 40)
    set_behaviour(name, "stated-size", "none")
    _run(host, "switch", *source, "--revision", "6" * 40)
    clear_behaviour(name, "stated-size")
    assert _loaded(name)[1] == sixth


def _refused_for_space(name: str, host: list[str], source: list[str]) -> None:
    """放不下的模型：取檔之前就拒絕，服務不動。"""
    _publish(name, "7" * 40)
    output, asked = _refused_switch(
        name, host, "stated-size", *source, "--revision", "7" * 40, value=str(10**13)
    )
    assert asked == [], asked
    told = re.search(
        r"磁碟空間不足，沒有開始下載：model\.gguf 還需要 10000\.00 GB，模型資料夾 /workspace/models 的磁碟只剩 (\d+\.\d\d) GB。"
        "請空出空間後再執行相同的指令；不要刪除使用中的模型，risu status 會列出它的路徑。",
        output,
    )
    # 剩餘空間是模型資料夾所在的 tmpfs（400 MiB），不是別的檔案系統。
    assert told and 0 < float(told[1]) < 0.42, output


def _only_the_missing_part_needs_space(name: str, host: list[str], source: list[str]) -> None:
    """整個檔案放不下、還沒下載的部分放得下：照常接續。"""
    _publish(name, "8" * 40)
    to_eighth = [*source, "--revision", "8" * 40]
    part = _kill_half_way(name, host, "switch", *to_eighth)[2]
    # sparse 檔：很大而不占空間。下載站實際的檔案比它小，回 416 而失敗，這裡只看請求。
    have = 10**12 - 10**6
    in_host(name, "truncate", "-s", str(have), part)
    set_behaviour(name, "stated-size", str(10**12))
    since = clock(name)
    _run(host, "switch", *to_eighth, expected=1)
    assert _file_requests(name, since) == [("file", have), ("content", have)]
    clear_behaviour(name, "stated-size")
    in_host(name, "rm", part)


def _a_full_disk_stops_the_download(name: str, host: list[str], source: list[str]) -> None:
    """下載途中磁碟被別的東西填滿：不重試、服務不動、收到的部分留著；有空間後接續。"""
    ninth = _publish(name, "9" * 40)
    to_ninth = [*source, "--revision", "9" * 40]
    before = pids_named(name, "llama-server"), _loaded(name)
    set_behaviour(name, "hold-transfer", str(_HALF))
    since = clock(name)
    run = start_risu("switch", *host, *to_ninth)
    try:
        _wait_until_held(name, since, run)
        in_host(name, "sh", "-c", "cat /dev/zero > /workspace/models/filler 2>/dev/null; true")
        clear_behaviour(name, "hold-transfer")
        code, out, err = run.wait()
    finally:
        run.kill()
    assert code == 1, out + err
    assert _file_requests(name, since) == [("file", None), ("content", None)]
    full = (
        "下載 model.gguf 時磁碟滿了：已下載的部分留著，空出 /workspace/models 的磁碟空間後執行相同的指令會接續；"
        "不要刪除使用中的模型，risu status 會列出它的路徑。"
    )
    assert full in out + err, out + err
    assert (pids_named(name, "llama-server"), _loaded(name)) == before
    ((_, size),) = _partial_files(name).items()
    assert size > 0

    in_host(name, "rm", "/workspace/models/filler")
    since = clock(name)
    _run(host, "switch", *to_ninth)
    assert _file_requests(name, since) == [("file", size), ("content", size)]
    assert _loaded(name)[1] == ninth


def _the_same_content_is_reused(name: str, host: list[str], source: list[str], older: str) -> None:
    """新的 commit 只改了 README：主機上已有相同內容的模型檔，不再取檔。"""
    commit = "a" * 40
    repo = f"/opt/risu-test/hub/repos/{_REPO}"
    script = 'mkdir "$2" && cp "$1/model.gguf" "$2/" && echo changed > "$2/README.md"'
    in_host(name, "sh", "-c", script, "sh", f"{repo}/{models.OLDER}", f"{repo}/{commit}")
    since = clock(name)
    _run(host, "switch", *source, "--revision", commit)
    assert _file_requests(name, since) == []
    assert _loaded(name)[1] == older


def _stop_and_follow_deploy(name: str, host: list[str], source: list[str], change) -> list[str]:
    """停止服務、以 change 改動保存的模型檔後，原本的 deploy 被拒絕；回傳它印出的 switch 指令，不含程式名稱。"""
    _run(host, "stop")
    change()
    output = _run(host, "deploy", *source, expected=1)
    (line,) = [line for line in output.splitlines() if line.startswith("重新載入模型：")]
    program, *words = shlex.split(line.removeprefix("重新載入模型："))
    assert program == "risu", line
    return words


def _a_changed_file_is_compared(name: str, host: list[str], source: list[str], newer: str) -> None:
    """保存的模型檔和載入時不同：deploy 印出的 switch 比對內容，不只看大小。"""
    _run(host, "switch", *source, "--revision", "main")
    path = _loaded(name)[0]
    stop_and_follow = partial(_stop_and_follow_deploy, name, host, source)
    replace = partial(_copy_published, name, models.OLDER, path)  # 同大小、別的內容，修改時間是現在

    words = stop_and_follow(replace)
    code, out, err = risu(*words)
    assert code == 0, out + err
    assert _loaded(name) == (path, newer)

    # 只有修改時間不同：比對相符，不取檔。
    words = stop_and_follow(partial(in_host, name, "touch", "-d", "2001-02-03 04:05:06", path))
    since = clock(name)
    code, out, err = risu(*words)
    assert code == 0, out + err
    assert _file_requests(name, since) == []
    assert _loaded(name) == (path, newer)

    # 下載站拒絕取檔：舊檔與保存的設定不動。
    words = stop_and_follow(replace)
    before = _file_state(name, path), in_host(name, "cat", _CONFIG)
    set_behaviour(name, "refuse-files", "403")
    code, out, err = risu(*words)
    assert code == 1 and "403" in err, out + err
    assert (_file_state(name, path), in_host(name, "cat", _CONFIG)) == before
    # 下載站連大小與 SHA-256 都不給、只能整個重新下載時也一樣。
    set_behaviour(name, "stated-size", "none")
    code, out, err = risu(*words)
    clear_behaviour(name, "stated-size")
    clear_behaviour(name, "refuse-files")
    assert code == 1 and "403" in err, out + err
    assert (_file_state(name, path), in_host(name, "cat", _CONFIG)) == before


def test_a_download_continues_and_leaves_the_file_in_use_alone(new_host, client_key):
    # 傳輸停住時不讓下載函式庫自己逾時重試。
    machine = new_host(
        "--tmpfs", "/workspace/models:size=400m", environment={"HF_HUB_DOWNLOAD_TIMEOUT": "60"}
    )
    name, host = machine.container, ssh_options(machine, client_key)
    # 第一個請求之前沒有這個紀錄檔。
    in_host(name, "touch", "/opt/risu-test/log/hub.jsonl")
    newer = _publish(name, models.NEWER)
    source = ["--repo", _REPO, "--file", "model.gguf"]

    # 首次 deploy 下載到一半被結束；同一個指令從已經收到的位置接續。
    code, output, part = _kill_half_way(name, host, "deploy", *source)
    assert code == 1, output
    size = _partial_files(name)[part]
    since = clock(name)
    _run(host, "deploy", *source)
    assert _file_requests(name, since) == [("file", size), ("content", size)]
    assert _loaded(name)[1] == newer
    assert not _partial_files(name)

    # 另一版還沒下載：下載站拒絕查詢，或只拒絕取檔。
    older = _publish(name, models.OLDER)
    other = [*source, "--revision", models.OLDER]
    assert _refused_switch(name, host, "refuse-look-up", *other)[1] == []
    output, asked = _refused_switch(name, host, "refuse-files", *other)
    assert asked == [("file", None), ("content", None)], asked
    # 轉址後的網址帶著簽章：訊息裡沒有它。
    assert "403" in output and "madeup-signature" not in output, output

    # 切到另一版（同檔名、同大小、內容不同）：傳輸停住時與完成後，使用中的檔案都不變。
    in_use = _loaded(name)[0]
    before = _file_state(name, in_use)
    set_behaviour(name, "hold-transfer", str(_HALF))
    since = clock(name)
    run = start_risu("switch", *host, *other)
    try:
        _wait_until_held(name, since, run)
        assert _file_state(name, in_use) == before
        clear_behaviour(name, "hold-transfer")
        code, out, err = run.wait()
    finally:
        run.kill()
    assert code == 0, out + err
    assert _file_state(name, in_use) == before
    assert _loaded(name)[1] == older

    # 切回前一版：它還完整地在主機上，不再取檔。
    since = clock(name)
    _run(host, "switch", *source, "--revision", "main")
    assert _file_requests(name, since) == []
    assert _loaded(name) == (in_use, newer)

    # 傳到一半連線被重設（RST）一次：同一次指令從已經收到的位置接續。
    third = _publish(name, "3" * 40)
    set_behaviour(name, "reset-transfer", str(_HALF))
    since = clock(name)
    _run(host, "switch", *source, "--revision", "3" * 40)
    starts = [start for event, start in _file_requests(name, since) if event == "content"]
    assert len(starts) == 2 and starts[0] is None and 0 < starts[1] <= _HALF, starts
    assert _loaded(name)[1] == third

    # .part 已經是完整的檔案、下載站拒絕取檔：不必送出請求。
    fourth = _publish(name, "4" * 40)
    to_fourth = [*source, "--revision", "4" * 40]
    code, output, part = _kill_half_way(name, host, "switch", *to_fourth)
    assert code == 1, output
    _copy_published(name, "4" * 40, part)
    set_behaviour(name, "refuse-files", "403")
    since = clock(name)
    _run(host, "switch", *to_fourth)
    assert _file_requests(name, since) == []
    assert _loaded(name)[1] == fourth
    clear_behaviour(name, "refuse-files")

    # .part 大小完整、開頭也是合法的 GGUF，內容卻不同：下載站拒絕取檔時不載入，正常時重新下載。
    fifth = _publish(name, "5" * 40)
    to_fifth = [*source, "--revision", "5" * 40]
    code, output, part = _kill_half_way(name, host, "switch", *to_fifth)
    assert code == 1, output
    _copy_published(name, models.NEWER, part)
    _refused_switch(name, host, "refuse-files", *to_fifth)
    # 沒有比對通過的內容不會拿到最終檔名。
    in_host(name, "test", "!", "-e", part.removesuffix(".part"))
    _copy_published(name, models.NEWER, part)
    _run(host, "switch", *to_fifth)
    assert _loaded(name) == (part.removesuffix(".part"), fifth)

    _without_a_size(name, host, source)
    _refused_for_space(name, host, source)
    _only_the_missing_part_needs_space(name, host, source)
    _a_full_disk_stops_the_download(name, host, source)
    _the_same_content_is_reused(name, host, source, older)
    _a_changed_file_is_compared(name, host, source, newer)


def test_a_whole_repository_download_continues_and_leaves_the_loaded_folder_alone(new_host, client_key):
    machine = new_host(
        "--tmpfs", "/workspace/models:size=400m", environment={"HF_HUB_DOWNLOAD_TIMEOUT": "60"}
    )
    name, host = machine.container, ssh_options(machine, client_key)
    in_host(name, "touch", "/opt/risu-test/log/hub.jsonl")
    newer = _publish(name, models.NEWER, _VLLM_REPO, _WEIGHTS)
    source = ["--engine", "vllm", "--repo", _VLLM_REPO]
    # 不下載的那個檔宣稱放不下：下載、計入空間或檢查它都會失敗。
    set_behaviour(name, "stated-size-pytorch_model.bin", str(10**13))
    asked_for = partial(_file_requests, name, keys=("event", "file", "start"))

    # 首次 deploy 下載到一半被結束；同一個指令從已經收到的位置接續，下載完的小檔不再取。
    since = clock(name)
    code, output, part = _kill_half_way(name, host, "deploy", *source)
    assert code == 1, output
    assert {file for _, file, _ in asked_for(since)} == {"config.json", "merges.txt", _WEIGHTS}
    size = _partial_files(name)[part]
    since = clock(name)
    _run(host, "deploy", *source)
    assert asked_for(since) == [("file", _WEIGHTS, size), ("content", _WEIGHTS, size), ("file", "tokenizer.json", None)]
    path, digest = _loaded(name, "vllm")
    assert digest == newer
    # 資料夾裡就是這些檔案：沒有 .part，也沒有 pytorch_model.bin。
    assert _hashes(name, path) == _published(name, models.NEWER)

    # 另一版還沒下載：下載站拒絕查詢，或只拒絕取檔。
    older = _publish(name, models.OLDER, _VLLM_REPO, _WEIGHTS)
    other = [*source, "--revision", models.OLDER]
    assert _refused_switch(name, host, "refuse-look-up", *other, engine="vllm")[1] == []
    output, asked = _refused_switch(name, host, "refuse-files", *other, engine="vllm")
    assert asked[-1] == ("content", None) and "403" in output, (asked, output)

    # 切到另一版（權重同大小、內容不同）：傳輸停住時與完成後，使用中資料夾的每個檔案都不變。
    before = _file_state(name, path)
    set_behaviour(name, "hold-transfer", str(_HALF))
    since = clock(name)
    run = start_risu("switch", *host, *other)
    try:
        _wait_until_held(name, since, run)
        assert _file_state(name, path) == before
        clear_behaviour(name, "hold-transfer")
        code, out, err = run.wait()
    finally:
        run.kill()
    assert code == 0, out + err
    assert _file_state(name, path) == before
    other_path, digest = _loaded(name, "vllm")
    assert digest == older and other_path != path
    assert _hashes(name, other_path) == _published(name, models.OLDER)

    # 切回前一版：它還完整地在主機上，不再取檔。
    since = clock(name)
    _run(host, "switch", *source, "--revision", "main")
    assert _file_requests(name, since) == []
    assert _loaded(name, "vllm") == (path, newer)

    # 保存的模型檔和載入時不同（大小相同）：deploy 印出的 switch 比對內容，沒有 SHA-256 的重新下載。
    def change():
        _copy_published(name, models.OLDER, f"{path}/{_WEIGHTS}", _VLLM_REPO, _WEIGHTS)
        in_host(name, "sed", "-i", "s/risu-test/risu-tesz/", f"{path}/config.json")

    words = _stop_and_follow_deploy(name, host, source, change)
    code, out, err = risu(*words)
    assert code == 0, out + err
    assert _loaded(name, "vllm") == (path, newer)
    assert _hashes(name, path) == _published(name, models.NEWER)


def test_a_basalt_download_continues_and_leaves_the_file_in_use_alone(new_host, client_key):
    machine = new_host(environment={"HF_HUB_DOWNLOAD_TIMEOUT": "60"})
    name, host = machine.container, ssh_options(machine, client_key)
    in_host(name, "touch", "/opt/risu-test/log/hub.jsonl")
    newer = _publish(name, models.NEWER, _BASALT_REPO, "model.basalt")
    source = ["--engine", "basalt", "--repo", _BASALT_REPO, "--file", "model.basalt"]

    # 首次 deploy 下載到一半被結束；同一個指令從已經收到的位置接續。
    code, output, part = _kill_half_way(name, host, "deploy", *source)
    assert code == 1, output
    size = _partial_files(name)[part]
    since = clock(name)
    _run(host, "deploy", *source)
    assert _file_requests(name, since) == [("file", size), ("content", size)]
    path, digest = _loaded(name, "basalt")
    assert digest == newer
    # 和 llama.cpp、vLLM 一樣，每個 commit 各有自己的資料夾。
    assert re.fullmatch("/workspace/basalt-llm/models/risu-test--large-basalt/[0-9a-f]{12}/model.basalt", path), path
    assert not _partial_files(name)

    # 另一版還沒下載：下載站拒絕查詢，或只拒絕取檔；主機上有現在這一版，也不改用它。
    older = _publish(name, models.OLDER, _BASALT_REPO, "model.basalt")
    other = [*source, "--revision", models.OLDER]
    assert _refused_switch(name, host, "refuse-look-up", *other, engine="basalt")[1] == []
    output, asked = _refused_switch(name, host, "refuse-files", *other, engine="basalt")
    assert asked == [("file", None), ("content", None)] and "403" in output, (asked, output)
    assert "madeup-signature" not in output, output

    # 切到另一版（同檔名、同大小、內容不同）：傳輸停住時與完成後，使用中的檔案都不變。
    before = _file_state(name, path)
    set_behaviour(name, "hold-transfer", str(_HALF))
    since = clock(name)
    run = start_risu("switch", *host, *other)
    try:
        _wait_until_held(name, since, run)
        assert _file_state(name, path) == before
        clear_behaviour(name, "hold-transfer")
        code, out, err = run.wait()
    finally:
        run.kill()
    assert code == 0, out + err
    assert _file_state(name, path) == before
    assert _loaded(name, "basalt")[1] == older

    # 切回前一版：它還完整地在主機上，不再取檔。
    since = clock(name)
    _run(host, "switch", *source, "--revision", "main")
    assert _file_requests(name, since) == []
    assert _loaded(name, "basalt") == (path, newer)

    # 保存的模型檔和載入時不同（大小相同）：deploy 印出的 switch 比對內容，不只看大小。
    replace = partial(_copy_published, name, models.OLDER, path, _BASALT_REPO, "model.basalt")
    words = _stop_and_follow_deploy(name, host, source, replace)
    code, out, err = risu(*words)
    assert code == 0, out + err
    assert _loaded(name, "basalt") == (path, newer)
