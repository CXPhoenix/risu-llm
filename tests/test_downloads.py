"""下載模型：中斷後接續，另一版不動到使用中的檔案。真的 risu、sshd 與下載函式庫，下載站是替身。"""

import hashlib
import re
import shlex
import time
from functools import partial

from probes import (
    clear_behaviour, clock, events, in_host, loaded_model, pids_named, point_main, send_signal, set_behaviour,
)
from risu_cli import risu, start_risu, ssh_options
from stand_ins import models

_REPO = "risu-test/large"
_VLLM_REPO = "risu-test/large-vllm"
_BASALT_REPO = "risu-test/large-basalt"
_SHARD_REPO = "risu-test/large-shards"
_WEIGHTS = "model.safetensors"
_SIZE = 24 * 1024 * 1024
# 傳輸停住或被重設的位置。huggingface_hub 每收滿 10 MiB 寫一次，這裡讓檔案裡剛好有一段。
_HALF = 15 * 1024 * 1024
_KEY = "/workspace/student-llm/secrets/api-key.txt"
_BASALT_KEY = "/workspace/basalt-llm/secrets/api-key.txt"
_CONFIG = "/workspace/student-llm/config.json"
_KEPT = "已下載的部分留著，再執行相同的指令會接續。"

# 在下載站放一個版本：模型檔的內容由 commit 決定，每次相同（GGUF 與 safetensors 有各自的標頭）。印出它的 SHA-256。
# vLLM 的版本另有設定等小檔，以及一個不該下載的 pytorch_model.bin；"shards" 是兩片權重，第一片 1 MiB。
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
    def safetensors(size):
        def header(n):
            return json.dumps({"weight": {"dtype": "U8", "shape": [n], "data_offsets": [0, n]}}).encode()
        n = size - 8 - len(header(size))
        return struct.pack("<Q", len(header(n))) + header(n) + body(n)
    small = {"config.json": b'{"model_type": "risu-test"}', "tokenizer.json": b'{"version": "1.0"}',
             "merges.txt": b"risu test", "pytorch_model.bin": b"other format"}
    if file == "shards":
        small["model-00001-of-00002.safetensors"] = safetensors(1 << 20)
        file = "model-00002-of-00002.safetensors"
    data = safetensors(size)
    for name, content in small.items():
        (folder / name).write_bytes(content)
(folder / file).write_bytes(data)
print(hashlib.sha256(data).hexdigest())
"""

# 正在下載模型的 python：llama.cpp 與 vLLM 的是 manager.py，Basalt 的是 uv 工具環境裡的（不是 uv 自己）。
_DOWNLOADER = (
    "for p in /proc/[0-9]*; do tr '\\0' ' ' 2>/dev/null < $p/cmdline "
    "| grep -qE '^(/workspace/student-llm/hf-venv/bin/python /dev/stdin |([^ ]*/)?python[0-9.]* -I -c exec[(]compile[(])' "
    "&& echo ${p#/proc/}; done; true"
)


def _publish(
    container: str, commit: str, repo: str = _REPO, file: str = "model.gguf", size: int = _SIZE
) -> str:
    return in_host(container, "python3", "-c", _PUBLISH, repo, commit, str(size), file).decode().strip()


def _copy_published(container: str, commit: str, path: str, repo: str = _REPO, file: str = "model.gguf") -> None:
    """把下載站上 commit 那一版的檔案寫到 path。"""
    in_host(container, "cp", f"/opt/risu-test/hub/repos/{repo}/{commit}/{file}", path)


def _hashes(container: str, folder: str) -> dict[str, str]:
    """資料夾裡每個檔案的 SHA-256。"""
    script = 'cd "$1" && find . -type f -exec sha256sum {} +'
    lines = in_host(container, "sh", "-c", script, "sh", folder).decode().splitlines()
    return {path.removeprefix("./"): digest for digest, path in (line.split(maxsplit=1) for line in lines)}


def _published(container: str, commit: str, repo: str = _VLLM_REPO) -> dict[str, str]:
    """vLLM 的版本裡應該下載的檔案。"""
    found = _hashes(container, f"/opt/risu-test/hub/repos/{repo}/{commit}")
    del found["pytorch_model.bin"]
    return found


def _model_path(commit: str) -> str:
    """llama.cpp 下載 commit 的 model.gguf 之後的路徑。"""
    folder = hashlib.sha256(commit.encode()).hexdigest()[:12]
    return f"/workspace/models/risu-test--large/{folder}/model.gguf"


def _commit_with_the_same_model(container: str, source: str, commit: str, repo: str = _REPO) -> None:
    """下載站多一個版本：模型檔和 source 那一版相同，只改了 README。"""
    folder = f"/opt/risu-test/hub/repos/{repo}"
    script = 'cp -r "$1" "$2" && echo changed > "$2/README.md"'
    in_host(container, "sh", "-c", script, "sh", f"{folder}/{source}", f"{folder}/{commit}")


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


def _services(container: str, engine: str = "llama.cpp") -> tuple:
    """引擎與 Gateway 的程序，和引擎載入的模型。"""
    gateway = pids_named(container, "caddy*")
    assert gateway, "Gateway 沒有在執行"
    process = "llama-server" if engine == "llama.cpp" else engine
    return pids_named(container, process), gateway, _loaded(container, engine)


def _file_state(container: str, path: str) -> str:
    """檔案（path 是資料夾時，裡面每一個，下載中的 .part 除外）的內容、大小與修改時間。"""
    script = '{ find "$1" -type f ! -name "*.part" -exec sha256sum {} + -exec stat -c "%n %s %y" {} +; } | sort'
    return in_host(container, "sh", "-c", script, "sh", path).decode()


def _wait_until_held(container: str, since: float, run, written: int = 1) -> None:
    """等到下載站停在半路，而且收到的部分已經寫進檔案，至少 written bytes。"""
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        held = any(e["event"] == "held" and e["time"] > since for e in events(container, "hub"))
        if held and any(size >= written for size in _partial_files(container).values()):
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


def _switch_while_held(name: str, host: list[str], in_use: str, *options: str) -> None:
    """switch 下載到一半時與完成後，使用中的檔案（in_use 是資料夾時，裡面每一個）都不變。"""
    before = _file_state(name, in_use)
    set_behaviour(name, "hold-transfer", str(_HALF))
    since = clock(name)
    run = start_risu("switch", *host, *options)
    try:
        _wait_until_held(name, since, run)
        assert _file_state(name, in_use) == before
        clear_behaviour(name, "hold-transfer")
        code, out, err = run.wait()
    finally:
        run.kill()
    assert code == 0, out + err
    assert _file_state(name, in_use) == before


def _refused_switch(
    name: str, host: list[str], behaviour: str, *options: str, value: str = "403", engine: str = "llama.cpp"
) -> tuple[str, list]:
    """下載站照行為檔回應（預設以 403 拒絕）時 switch 以 1 結束，引擎與 Gateway 仍是原來的程序、模型不變；
    回傳輸出與取檔請求。"""
    before = _services(name, engine)
    set_behaviour(name, behaviour, value)
    since = clock(name)
    output = _run(host, "switch", *options, expected=1)
    clear_behaviour(name, behaviour)
    assert _services(name, engine) == before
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
    # 剩餘空間是模型資料夾所在的 tmpfs（600 MiB），不是別的檔案系統。
    assert told and 0 < float(told[1]) < 0.63, output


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
    output = _run(host, "switch", *to_eighth, expected=1)
    assert _file_requests(name, since) == [("file", have), ("content", have)]
    # 下載站拒絕（416）：收到的部分還在，但再執行也一樣，不說會接續。
    assert _KEPT not in output, output
    clear_behaviour(name, "stated-size")
    in_host(name, "rm", part)


def _a_full_disk_stops_the_download(name: str, host: list[str], source: list[str]) -> None:
    """下載途中磁碟被別的東西填滿：不重試、服務不動、收到的部分留著；清出空間前可以 restart，有空間後接續。"""
    # 比停下後讓出的空間大，留下的部分才看得出可以接續。
    ninth = _publish(name, "9" * 40, size=96 << 20)
    to_ninth = [*source, "--revision", "9" * 40]
    before = _services(name)
    set_behaviour(name, "hold-transfer", str(75 << 20))
    since = clock(name)
    run = start_risu("switch", *host, *to_ninth)
    try:
        # 下載端每 10 MiB 寫一次：等它寫完收到的部分才填滿磁碟。
        _wait_until_held(name, since, run, written=70 << 20)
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
    assert _services(name) == before
    ((part, size),) = _partial_files(name).items()
    assert size > 0

    # 還沒清出空間時：下載停下後讓出的空間夠 restart，載入的仍是原來的模型，收到的部分不動。
    _run(host, "restart")
    engine, _, loaded = _services(name)
    assert engine and loaded == before[2]
    assert _partial_files(name) == {part: size}

    in_host(name, "rm", "/workspace/models/filler")
    since = clock(name)
    _run(host, "switch", *to_ninth)
    assert _file_requests(name, since) == [("file", size), ("content", size)]
    assert _loaded(name)[1] == ninth


def _the_same_content_is_reused(name: str, host: list[str], source: list[str], older: str) -> None:
    """新的 commit 只改了 README：主機上已有相同內容的模型檔，不再取檔。"""
    commit = "a" * 40
    _commit_with_the_same_model(name, models.OLDER, commit)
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
    assert "model.gguf 和下載站的內容不同，重新下載。" in out + err, out + err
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
    assert code == 1 and "403" in err and _KEPT not in err, out + err
    assert (_file_state(name, path), in_host(name, "cat", _CONFIG)) == before
    # 下載站連大小與 SHA-256 都不給、只能整個重新下載時也一樣。
    set_behaviour(name, "stated-size", "none")
    code, out, err = risu(*words)
    clear_behaviour(name, "stated-size")
    clear_behaviour(name, "refuse-files")
    assert code == 1 and "403" in err, out + err
    assert (_file_state(name, path), in_host(name, "cat", _CONFIG)) == before

    # 重新比對而新檔放不下：指出那個舊檔，不取檔，舊檔與保存的設定不動。
    # sparse 檔：下載站宣稱 1 GiB，主機上的舊檔也是 1 GiB 而不占空間。
    in_host(name, "truncate", "-s", str(2**30), path)
    before = _file_state(name, path), in_host(name, "cat", _CONFIG)
    set_behaviour(name, "stated-size", str(2**30))
    since = clock(name)
    code, out, err = risu(*words)
    clear_behaviour(name, "stated-size")
    stale = f"{path} 和下載站的內容不同；確定不需要它時，可以停止服務後刪除它。"
    assert code == 1 and "磁碟空間不足" in err and stale in err, out + err
    assert _file_requests(name, since) == []
    assert (_file_state(name, path), in_host(name, "cat", _CONFIG)) == before


def test_a_download_continues_and_leaves_the_file_in_use_alone(new_host, client_key):
    # 傳輸停住時不讓下載函式庫自己逾時重試。整個 /workspace 在同一個小檔案系統：磁碟滿時連操作紀錄也寫不下。
    machine = new_host(
        "--tmpfs", "/workspace:size=600m,exec", environment={"HF_HUB_DOWNLOAD_TIMEOUT": "60"}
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
    # 下載站一直出錯（4xx 以外）：放棄時收到的部分還在，訊息說明重跑會接續。
    set_behaviour(name, "refuse-files", "501")
    output = _run(host, "deploy", *source, expected=1)
    clear_behaviour(name, "refuse-files")
    assert "501" in output and _KEPT in output and _partial_files(name)[part] == size, output
    # 重跑之前 main 移到只改了 README 的新 commit：模型檔相同，已收到的部分照樣接續。
    _commit_with_the_same_model(name, models.NEWER, "b" * 40)
    point_main(name, "b" * 40)
    since = clock(name)
    _run(host, "deploy", *source)
    assert _file_requests(name, since) == [("file", size), ("content", size)]
    assert _loaded(name)[1] == newer
    assert not _partial_files(name)

    # 另一版還沒下載：下載站拒絕查詢，或只拒絕取檔。
    older = _publish(name, models.OLDER)
    other = [*source, "--revision", models.OLDER]
    output, asked = _refused_switch(name, host, "refuse-look-up", *other)
    assert asked == [] and "查詢下載站失敗：" in output and "403" in output, output
    output, asked = _refused_switch(name, host, "refuse-files", *other)
    assert asked == [("file", None), ("content", None)], asked
    # 轉址後的網址帶著簽章：訊息裡沒有它。
    assert "403" in output and "madeup-signature" not in output and _KEPT not in output, output

    # 切到另一版（同檔名、同大小、內容不同）：傳輸停住時與完成後，使用中的檔案都不變。
    in_use = _loaded(name)[0]
    _switch_while_held(name, host, in_use, *other)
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
    in_host(name, "test", "!", "-e", _model_path("5" * 40))
    _copy_published(name, models.NEWER, part)
    _run(host, "switch", *to_fifth)
    assert _loaded(name) == (_model_path("5" * 40), fifth)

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
    # 取檔之前說一次總量：權重 24 MiB 加幾個小檔。
    total = "還要下載 {} GB（" + f"{_VLLM_REPO} @ {models.NEWER}），可能要很久；中斷後再執行相同的指令會接續。"
    assert output.count("還要下載") == 1 and total.format("0.03") in output, output
    size = _partial_files(name)[part]
    since = clock(name)
    resumed = _run(host, "deploy", *source)
    assert asked_for(since) == [("file", _WEIGHTS, size), ("content", _WEIGHTS, size), ("file", "tokenizer.json", None)]
    # 只算還沒收到的部分（權重剩 14 MiB）。
    assert resumed.count("還要下載") == 1 and total.format("0.01") in resumed, resumed
    path, digest = _loaded(name, "vllm")
    assert digest == newer
    # 資料夾裡就是這些檔案：沒有 .part，也沒有 pytorch_model.bin。
    assert _hashes(name, path) == _published(name, models.NEWER)

    # 另一版還沒下載：下載站拒絕查詢，或只拒絕取檔。
    older = _publish(name, models.OLDER, _VLLM_REPO, _WEIGHTS)
    other = [*source, "--revision", models.OLDER]
    output, asked = _refused_switch(name, host, "refuse-look-up", *other, engine="vllm")
    assert asked == [] and "查詢下載站失敗：" in output and "403" in output, output
    output, asked = _refused_switch(name, host, "refuse-files", *other, engine="vllm")
    assert asked[-1] == ("content", None) and "403" in output and _KEPT not in output, (asked, output)

    # 切到另一版（權重同大小、內容不同）：傳輸停住時與完成後，使用中資料夾的每個檔案都不變。
    _switch_while_held(name, host, path, *other)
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
    # 下載站拒絕取模型檔：已經取到的小檔也不換上，資料夾與部署的設定不變。
    before = _file_state(name, path), in_host(name, "cat", _CONFIG)
    set_behaviour(name, "refuse-files", "403")
    code, out, err = risu(*words)
    clear_behaviour(name, "refuse-files")
    assert code == 1 and "403" in err, out + err
    assert (_file_state(name, path), in_host(name, "cat", _CONFIG)) == before
    code, out, err = risu(*words)
    assert code == 0, out + err
    assert _loaded(name, "vllm") == (path, newer)
    assert _hashes(name, path) == _published(name, models.NEWER)

    # 下載站回報的 commit 不合格式，或倉庫多列出一個指到模型資料夾外面的檔名：不取檔，外面不多出檔案。
    for behaviour, value, told in [
        ("stated-commit", "not-a-commit", "下載站回報的 commit 不是 40 個十六進位字元。"),
        ("extra-file", "../../../../escaped", "模型檔名必須是倉庫內的相對路徑。"),
    ]:
        output, asked = _refused_switch(name, host, behaviour, *other, value=value, engine="vllm")
        assert told in output and asked == [], (asked, output)
        assert not in_host(name, "find", "/workspace", "-name", "escaped*"), behaviour

    # 兩片權重各自放得下、加起來放不下：取檔之前就拒絕。
    _publish(name, "c" * 40, _SHARD_REPO, "shards")
    first, second = (f"model-0000{n}-of-00002.safetensors" for n in (1, 2))
    shards = ["--engine", "vllm", "--repo", _SHARD_REPO]
    set_behaviour(name, f"stated-size-{first}", str(200 << 20))
    output, asked = _refused_switch(
        name, host, f"stated-size-{second}", *shards, "--revision", "c" * 40, value=str(200 << 20), engine="vllm"
    )
    clear_behaviour(name, f"stated-size-{first}")
    assert asked == [], asked
    told = re.search(r"磁碟空間不足.*只剩 (\d+\.\d\d) GB", output)
    # 剩下的空間比任一片（0.21 GB）大，比兩片合起來（0.42 GB）小。
    assert told and 0.21 < float(told[1]) < 0.42, output

    # 兩片權重，主機上有舊版：第二片下載到一半被結束，重跑時直接接續，不再拿舊版的檔來比對。
    for commit in (models.OLDER, models.NEWER):
        _publish(name, commit, _SHARD_REPO, "shards")
    _run(host, "switch", *shards, "--revision", models.OLDER)
    code, output, part = _kill_half_way(name, host, "switch", *shards, "--revision", models.NEWER)
    assert code == 1, output
    output = _run(host, "switch", *shards, "--revision", models.NEWER)
    assert f"正在比對 {second}." in output and f"正在比對 {second} 的 SHA-256" not in output, output

    # 第二片中斷之後倉庫多了一個只改 README 的 commit：第一片沿用已下載完的，第二片接續。
    _publish(name, "d" * 40, _SHARD_REPO, "shards")
    code, output, part = _kill_half_way(name, host, "switch", *shards, "--revision", "d" * 40)
    assert code == 1, output
    size = _partial_files(name)[part]
    _commit_with_the_same_model(name, "d" * 40, "e" * 40, _SHARD_REPO)
    since = clock(name)
    _run(host, "switch", *shards, "--revision", "e" * 40)
    asked = asked_for(since)
    assert [request for request in asked if request[1] == first] == [], asked
    assert [request for request in asked if request[1] == second] == [("file", second, size), ("content", second, size)]
    path = loaded_model(name, "vllm", in_host(name, "cat", _KEY).decode().strip())[1]
    folder = hashlib.sha256(("e" * 40).encode()).hexdigest()[:12]
    assert path == f"/workspace/models/risu-test--large-shards/{folder}/transformers", path
    assert _hashes(name, path) == _published(name, "e" * 40, _SHARD_REPO)

    # A、B 兩版的第一片不同、第二片相同。A 下載到一半、B 下載完之後回到 A：第一片接續，第二片沿用 B 的。
    a, b = "a" * 40, "b" * 40
    published = f"/opt/risu-test/hub/repos/{_SHARD_REPO}"
    for commit in (a, b):
        _publish(name, commit, _SHARD_REPO, "shards")
        # 兩片對調：大的那片（內容隨 commit 不同）排第一，傳輸才停得在它上面。
        script = 'cd "$1" && mv "$2" swap && mv "$3" "$2" && mv swap "$3"'
        in_host(name, "sh", "-c", script, "sh", f"{published}/{commit}", first, second)
    in_host(name, "cp", f"{published}/{a}/{second}", f"{published}/{b}/{second}")
    code, output, part = _kill_half_way(name, host, "switch", *shards, "--revision", a)
    assert code == 1, output
    size = _partial_files(name)[part]
    _run(host, "switch", *shards, "--revision", b)
    key = in_host(name, "cat", _KEY).decode().strip()
    other_path = loaded_model(name, "vllm", key)[1]
    since = clock(name)
    _run(host, "switch", *shards, "--revision", a)
    asked = asked_for(since)
    assert [request for request in asked if request[1] == second] == [], asked
    assert [request for request in asked if request[1] == first] == [("file", first, size), ("content", first, size)]
    path = loaded_model(name, "vllm", key)[1]
    folder = hashlib.sha256(a.encode()).hexdigest()[:12]
    assert path == f"/workspace/models/risu-test--large-shards/{folder}/transformers", path
    assert _hashes(name, path) == _published(name, a, _SHARD_REPO)
    assert _hashes(name, other_path) == _published(name, b, _SHARD_REPO)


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
    output, asked = _refused_switch(name, host, "refuse-look-up", *other, engine="basalt")
    assert asked == [] and "查詢下載站失敗：" in output and "403" in output, output
    output, asked = _refused_switch(name, host, "refuse-files", *other, engine="basalt")
    assert asked == [("file", None), ("content", None)] and "403" in output and _KEPT not in output, (asked, output)
    assert "madeup-signature" not in output, output

    # 切到另一版（同檔名、同大小、內容不同）：傳輸停住時與完成後，使用中的檔案都不變。
    _switch_while_held(name, host, path, *other)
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
