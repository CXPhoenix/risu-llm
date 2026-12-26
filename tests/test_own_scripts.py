"""一次執行的腳本只經 stdin 送到 Remote Host：不寫到磁碟，也不用磁碟上的其他腳本。"""

import json
from importlib.resources import files

import pytest

from probes import (
    clear_behaviour, clock, ended_children, files_holding, gateway_status, in_host, set_behaviour, wait_for_download,
    wait_until_gone,
)
from risu_cli import risu, start_risu, ssh_options

# 其他版本放腳本的固定路徑，以及執行起來會留下的記號。
_FIXED_PATHS = [
    "/workspace/risu/deploy_student_llama.sh",
    "/workspace/risu/deploy_basalt.sh",
    "/workspace/student-llm/manager.py",
    "/workspace/student-llm/limits.py",
    "/workspace/student-llm/service.sh",
    "/workspace/student-llm/scripts/nginx-audit.py",
]
_MARKS = "/workspace/risu-test-marks"


def _other_script(path: str) -> str:
    """放在固定路徑的另一支腳本：一執行就留下記號並失敗。"""
    mark = f"{_MARKS}/{path.rsplit('/', 1)[1]}"
    if path.endswith(".py"):
        return f'open("{mark}", "w")\nraise SystemExit(97)\n'
    return f"#!/bin/sh\n: > {mark}\nexit 97\n"


def _write(container: str, path: str, text: str) -> None:
    write = 'mkdir -p "$(dirname "$1")" && cat > "$1" && chmod 700 "$1"'
    in_host(container, "sh", "-c", write, "sh", path, input=text.encode())


def _plant(container: str) -> None:
    in_host(container, "sh", "-c", 'umask 077 && mkdir -p "$1"', "sh", _MARKS)
    for path in _FIXED_PATHS:
        _write(container, path, _other_script(path))


def _script_lines() -> dict[str, str]:
    """每個隨套件發行的腳本各取一行：純 ASCII、沒有引號與反斜線，組進送出的文字後仍是原樣。"""
    lines = {}
    for path in files("risu").joinpath("remote").iterdir():
        if path.name.endswith((".sh", ".py")):
            plain = [
                line for line in path.read_text("utf-8").splitlines()
                if line.isascii() and not set("\"'\\") & set(line)
            ]
            lines[path.name] = max(plain, key=len)
    return lines


def test_a_deploy_runs_its_own_scripts_and_stores_none(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    lines = _script_lines()

    def holding() -> set[str]:
        return set(files_holding(container, list(lines.values())))

    # 搜尋本身找得到每一行。
    planted = {f"/tmp/risu-planted-{name}" for name in lines}
    for name, line in lines.items():
        _write(container, f"/tmp/risu-planted-{name}", f"{line}\n")
    assert holding() == planted
    in_host(container, "rm", *planted)

    # 監管程序的參數記在這個檔案裡。
    record = {"/workspace/student-llm/run/vllm.json"}
    _plant(container)
    set_behaviour(container, "download-delay", "8")
    # 第一個請求之前沒有這個紀錄檔。
    in_host(container, "touch", "/opt/risu-test/log/hub.jsonl")
    since = clock(container)
    deploy = start_risu("deploy", *host, "--engine", "vllm", "--repo", "risu-test/vllm")
    try:
        wait_for_download(container, since, deploy)
        # 先搜尋再重新放，重新放才不會蓋掉這次執行寫下的檔案。
        during = holding()
        _plant(container)
        assert deploy.process.poll() is None, "重新放好之前 deploy 已經結束"
        clear_behaviour(container, "download-delay")
        code, out, err = deploy.wait()
    finally:
        deploy.kill()

    assert code == 0, out + err
    assert not in_host(container, "ls", "-A", _MARKS)
    for path in _FIXED_PATHS:
        assert in_host(container, "cat", path).decode() == _other_script(path), path
    assert during <= record, during
    assert holding() <= record, holding()
    code, key, err = risu("key", *host)
    assert code == 0, err
    assert gateway_status(container, "/v1/models", key.strip()) == "200"


# 依 RISU 的格式放好兩種 Deployment 的資料夾、lock、設定與紀錄；引擎與 Gateway 用帶標記、只會睡覺的程序代替。
_LAY_OUT = r"""
import json, os, subprocess

def write(path, text):
    with open(path, "w") as file:
        file.write(text)

def stand_in(name, family, program="/bin/sleep"):
    quiet = subprocess.DEVNULL
    return subprocess.Popen([name, "600"], executable=program, start_new_session=True,
                            stdin=quiet, stdout=quiet, stderr=quiet, env={**os.environ, "RISU_SERVICE": family}).pid

def start_time(pid):
    with open(f"/proc/{pid}/stat") as file:
        return file.read().rpartition(") ")[2].split()[19]

os.umask(0o077)
classic, basalt = "/workspace/student-llm", "/workspace/basalt-llm"
for name in "secrets logs scripts nginx caddy bin data run tmp cache/pip cache/huggingface".split():
    os.makedirs(f"{classic}/{name}", exist_ok=True)
for name in "secrets logs run models tools bin caddy data cache".split():
    os.makedirs(f"{basalt}/{name}", exist_ok=True)
os.makedirs("/workspace/models", exist_ok=True)
for path in (f"{classic}/run/setup.lock", f"{classic}/run/manager.lock", f"{basalt}/run/setup.lock"):
    write(path, "")
for app in (classic, basalt):
    write(f"{app}/secrets/api-key.txt", "sk-madeup-for-a-full-disk\n")

write(f"{classic}/config.json", json.dumps({
    "local_model_path": "/models/local.gguf", "path": "/models/local.gguf", "engine": "llama.cpp",
    "model_source": "local", "name": "class-llm", "context": 8192, "parallel": 2, "base_url": "",
    "test_tokens": 512, "public_port": 18081, "private_port": 18080, "gpu_layers": 999,
    "body_limit": 4194304, "connect_timeout": 20, "response_timeout": 3600, "shutdown_grace": 20,
    "gateway_bind": "0.0.0.0", "gateway_kind": "caddy", "gateway_binary": f"{classic}/bin/caddy-2.11.9",
    "binary": "/usr/local/bin/llama-server", "extra": [],
}, indent=2) + "\n")
write(f"{basalt}/risu.env", "BASALT_HOME=/opt/basalt\nMODEL=/models/local.basalt\n"
      "NAME=class-llm\nCTX=8192\nPORT=18091\nPRIVATE=18090\n")

pids = {"llama.cpp": {}, "basalt": {}}
# 程序名稱要是 Caddy 的：以它分辨引擎與 Gateway。
os.symlink("/bin/sleep", f"{classic}/bin/caddy-2.11.9")
for kind, name, program in (("llama", "llama-server", "/bin/sleep"),
                            ("caddy", "caddy-2.11.9", f"{classic}/bin/caddy-2.11.9")):
    pid = pids["llama.cpp"][kind] = stand_in(name, "classic", program)
    write(f"{classic}/run/{kind}.json",
          json.dumps({"pid": pid, "identity": {"start": start_time(pid), "cmd": [name, "600"]}}, indent=2) + "\n")
os.symlink("/bin/sleep", f"{basalt}/bin/caddy-2.11.9")
for kind, name, program in (("basalt", "basalt", "/bin/sleep"),
                            ("caddy", "caddy-2.11.9", f"{basalt}/bin/caddy-2.11.9")):
    pid = pids["basalt"][kind] = stand_in(name, "basalt", program)
    write(f"{basalt}/run/{kind}.pid", f"{pid} {start_time(pid)}\n")
print(json.dumps(pids))
"""

# 先用完空間，再用完 inode；可以重複執行。
_FILL = """
for mount in /tmp /workspace; do
    cat /dev/zero >> $mount/risu-fill 2>/dev/null
    number=0
    while touch $mount/risu-inode-$$-$number 2>/dev/null; do number=$((number + 1)); done
done
"""


@pytest.mark.parametrize("image", [
    pytest.param("ssh_image", id="ubuntu-24.04"),
    pytest.param("ssh_image_2004", id="ubuntu-20.04"),
])
def test_status_and_stop_work_without_free_disk_space(request, one_host, client_key, image):
    machine = one_host(
        request.getfixturevalue(image),
        "--tmpfs", "/tmp:rw,exec,size=1m,nr_inodes=64",
        "--tmpfs", "/workspace:rw,exec,size=4m,nr_inodes=256",
        # PID 1 是 sleep，不回收子程序。
        command=("sh", "-c", "/usr/sbin/sshd -D -e & exec sleep infinity"),
    )
    container, host = machine.container, ssh_options(machine, client_key)
    pids = json.loads(in_host(container, "python3", "-", input=_LAY_OUT.encode()))
    in_host(container, "sh", "-c", _FILL)
    assert in_host(container, "stat", "-f", "-c", "%f %d", "/tmp", "/workspace") == b"0 0\n0 0\n"

    def status_names_the_services(engine: str) -> None:
        """替身不監聽：有程序的兩個服務各說出 PID；Basalt 的保存設定與模型路徑照樣列出。"""
        code, out, err = risu("status", *host, "--engine", engine)
        assert code == 0, out + err
        lines = out.splitlines()
        program, engine_port, gateway_port = ("basalt", 18090, 18091) if engine == "basalt" else ("llama", 18080, 18081)
        assert lines[0] == "部分執行：推論引擎與 Gateway 沒有都正常執行。", out + err
        assert f"推論引擎：PID {pids[engine][program]}，port {engine_port}" in lines, out + err
        assert f"Gateway：PID {pids[engine]['caddy']}，port {gateway_port}" in lines, out + err
        if engine == "basalt":
            saved = "已保存的設定：引擎 basalt，名稱 class-llm，模型 /models/local.basalt，context 8192"
            assert saved in lines, out + err

    for engine in pids:
        status_names_the_services(engine)

    for engine, services in pids.items():
        if engine == "basalt":
            # llama.cpp 的服務在時 restart 會先因此被拒絕，所以這一段在它停止之後。
            # 鎖檔已經存在（之前的操作留下的）而操作紀錄寫不下：restart 停下，服務照舊。
            make_lock = "rm /workspace/risu-inode-* && mkdir -p /workspace/risu && : > /workspace/risu/operation.lock"
            in_host(container, "sh", "-c", make_lock)
            in_host(container, "sh", "-c", _FILL)
            assert in_host(container, "stat", "-f", "-c", "%f %d", "/tmp", "/workspace") == b"0 0\n0 0\n"
            code, out, err = risu("restart", *host, "--engine", "basalt")
            assert code == 1, out + err
            assert "寫不了操作紀錄：/workspace/risu/basalt-change" in err.splitlines(), out + err
            # 系統給的原因一起顯示。
            assert "No space left on device" in err, out + err
            status_names_the_services("basalt")
            in_host(container, "rm", "/workspace/risu/operation.lock")
        # 前一個 stop 移除紀錄，會空出一點空間；再用完一次。
        in_host(container, "sh", "-c", _FILL)
        assert in_host(container, "stat", "-f", "-c", "%f %d", "/tmp", "/workspace") == b"0 0\n0 0\n"
        code, out, err = risu("stop", *host, "--engine", engine)
        assert code == 0, out + err
        # 鎖檔建不了時，系統給的原因一起顯示。
        assert "No space left on device" in err, out + err
        for pid in services.values():
            wait_until_gone(container, pid)

    # 上面的 stop 是在鎖檔與操作紀錄都寫不下的主機上完成的。
    assert not in_host(container, "sh", "-c", "find /workspace/risu -type f 2>/dev/null; true")
    # 假服務是 sleep，不算在內。
    assert ended_children(container, "tee", "bash", "python3") == []
