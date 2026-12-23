"""`prepare` 中斷後再執行一次就能完成：真的 risu 與 sshd，下載與解壓用的指令是替身。"""

import io
import shlex
import tarfile
import time

from deploy_host import vllm_wheels
from probes import in_host, send_signal
from risu_cli import command_words, risu, start_risu, ssh_options

_HERE = "/opt/risu-test"
_HELD = f"{_HERE}/held"
_LLAMA = "llama-b12864"
_CUDART = f"cudart-{_LLAMA}-bin-ubuntu-cuda-12.8-x64"
_LIBRARIES = {"libcublas.so.12": b"cublas\n" * 100, "libcudart.so.12": b"cudart\n" * 100}
_APP = "/workspace/risu-llama"
_VLLM = "/workspace/risu-vllm"

# 下載：把 -o 指定的檔案寫成和網址同名的壓縮檔。
# 停住時只寫一部分，留下一個不理會 SIGTERM 的子程序，之後沒有任何輸出。
_CURL = f"""#!/bin/sh
for word; do
    [ "$before" != -o ] || out=$word
    before=$word
done
archive={_HERE}/${{word##*/}}
if [ -e {_HERE}/hold-curl ]; then
    head -c 20 "$archive" > "$out"
    sh -c 'trap "" TERM; exec sleep 600' &
    : > {_HELD}
    exec sleep 600
fi
cp "$archive" "$out"
"""
# sha256sum -c：指名的檔案存在而且不是空的就算相符。
_SHA256SUM = """#!/bin/sh
read -r _ file
[ -s "$file" ]
"""


# 解壓；停住時，CUDA 函式庫的壓縮檔解開後 libcublas.so.12 只剩開頭。
_TAR = f"""#!/bin/sh
/usr/bin/tar "$@" || exit
if [ -e {_HERE}/hold-tar ] && [ "${{2##*/}}" = {_CUDART}.tar.gz ]; then
    printf cut > "$4/{_CUDART}/libcublas.so.12"
    : > {_HELD}
    exec sleep 600
fi
"""
# 官方安裝腳本的下載；安裝出來的 uv 是真 uv 外面包一層。
_CURL_UV_INSTALLER = f"""#!/bin/sh
cat {_HERE}/install-uv.sh
"""
# 停住時留下一個可以執行、但不能用的 uv。
_UV_INSTALLER = f"""
if [ -e {_HERE}/hold-uv ]; then
    head -c 4096 {_HERE}/uv-real > "$UV_UNMANAGED_INSTALL/uv"
    chmod 755 "$UV_UNMANAGED_INSTALL/uv"
    : > {_HELD}
    exec sleep 600
fi
cp {_HERE}/uv-wrapper "$UV_UNMANAGED_INSTALL/uv"
"""
# 真 uv；停住時，套件裝完之後 vllm 少一個模組，dist-info 還在。
_UV_WRAPPER = f"""#!/bin/sh
{_HERE}/uv-real "$@" || exit
if [ "$1" = pip ] && [ -e {_HERE}/hold-pip ]; then
    rm {_VLLM}/venv/lib/python3.12/site-packages/vllm/version.py
    : > {_HELD}
    exec sleep 600
fi
"""
# 服務這次連線的 sshd 程序，不是監聽連線的那一個。
_SESSION_SSHD = """
for p in /proc/[0-9]*; do
    case $(tr '\\0' ' ' < $p/cmdline 2>/dev/null) in "sshd: root@"*) echo ${p#/proc/} ;; esac
done
"""
# 除了監聽連線的 sshd（PID 1）、這支程式自己與部署用容器的模型下載站以外的程序。
_OTHER_PROCESSES = """
import os
for pid in filter(str.isdigit, os.listdir("/proc")):
    if int(pid) not in (1, os.getpid()):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as file:
                line = file.read().replace(b"\\0", b" ").decode(errors="replace")
            if "/opt/risu-test/hub.py" not in line:
                print(pid, line)
        except OSError:
            pass
"""


def _assert_nothing_left(container: str, ended: float) -> None:
    """ended 之後 60 秒內，這次執行的程序全部消失，操作的鎖放開。"""
    while left := in_host(container, "python3", "-c", _OTHER_PROCESSES):
        assert time.monotonic() < ended + 60, left.decode()
        time.sleep(1)
    in_host(container, "flock", "-n", "/workspace/risu/operation.lock", "true")


def _write(container: str, path: str, content: bytes) -> None:
    write = 'mkdir -p "$(dirname "$1")" && cat > "$1" && chmod 755 "$1"'
    in_host(container, "sh", "-c", write, "sh", path, input=content)


def _archive(files: dict[str, bytes]) -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        for name, content in files.items():
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(content), 0o755
            tar.addfile(member, io.BytesIO(content))
    return packed.getvalue()


def _lay_out(container: str) -> None:
    for name, script in (("curl", _CURL), ("sha256sum", _SHA256SUM), ("tar", _TAR)):
        _write(container, f"/usr/local/bin/{name}", script.encode())
    _write(container, f"{_HERE}/{_LLAMA}-bin-ubuntu-cuda-12.8-x64.tar.gz",
           _archive({f"{_LLAMA}/llama-server": b"#!/bin/sh\nexit 0\n"}))
    _write(container, f"{_HERE}/{_CUDART}.tar.gz",
           _archive({f"{_CUDART}/{name}": content for name, content in _LIBRARIES.items()}))


def _start_held(container: str, host: list[str], hold: str, *options: str):
    """開始一次停在 hold 指定位置的 prepare。"""
    in_host(container, "sh", "-c", f"rm -f {_HELD} {_HERE}/hold-*; : > {_HERE}/{hold}")
    prepare = start_risu("prepare", *host, *options)
    try:
        deadline = time.monotonic() + 60
        while not in_host(container, "sh", "-c", f"[ ! -e {_HELD} ] || echo held"):
            assert prepare.process.poll() is None and time.monotonic() < deadline, prepare.output()
            time.sleep(0.2)
    except BaseException:
        prepare.kill()
        raise
    return prepare


def _kill_held(container: str, host: list[str], hold: str, *options: str) -> None:
    """開始一次停在 hold 的 prepare，結束 Operator 端的程序；主機上的工作隨著結束。"""
    prepare = _start_held(container, host, hold, *options)
    ended = time.monotonic()
    prepare.kill()
    _assert_nothing_left(container, ended)


def _assert_asked_to_run_again(machine, client_key, result: tuple[int, str, str], reason: str) -> None:
    """exit 2，說明原因，請 Operator 等一分鐘再執行同一個指令；不說成連不到主機。"""
    code, out, err = result
    assert code == 2, out + err
    asked = "安裝沒有完成。請等一分鐘，再執行一次："
    hints = [line.split(asked, 1)[1] for line in err.splitlines() if asked in line]
    assert len(hints) == 1, err
    program, *words = shlex.split(hints[0])
    again = command_words(machine, client_key, "prepare", "--engine", "llama.cpp")
    assert (program, words) == ("risu", again), hints[0]
    assert reason in err and "無法連到" not in err, err


def test_an_interrupted_prepare_ends_and_can_be_run_again(fresh_host_b, client_key):
    container, host = fresh_host_b.container, ssh_options(fresh_host_b, client_key)
    _lay_out(container)

    # 下載途中按 Ctrl+C。
    prepare = _start_held(container, host, "hold-curl")
    try:
        ended = time.monotonic()
        prepare.interrupt()
        _assert_asked_to_run_again(fresh_host_b, client_key, prepare.wait(20), "已中斷")
    finally:
        prepare.kill()
    _assert_nothing_left(container, ended)

    # 解壓 CUDA 函式庫途中，主機上服務這次連線的 sshd 程序被結束。
    prepare = _start_held(container, host, "hold-tar")
    try:
        (sshd,) = in_host(container, "sh", "-c", _SESSION_SSHD).split()
        ended = time.monotonic()
        send_signal(container, int(sshd), "KILL")
        _assert_asked_to_run_again(fresh_host_b, client_key, prepare.wait(20), "連線中斷")
    finally:
        prepare.kill()
    _assert_nothing_left(container, ended)

    # 不停住，再執行一次。
    in_host(container, "sh", "-c", f"rm -f {_HERE}/hold-*")
    code, out, err = risu("prepare", *host)
    assert code == 0, out + err
    for name, content in _LIBRARIES.items():
        assert in_host(container, "cat", f"{_APP}/cuda/{_CUDART}/{name}") == content, name
    code, out, err = risu("preflight", *host)
    assert code == 0, out + err
    assert f"[通過] llama-server（llama-server）：{_APP}/{_LLAMA}/llama-server" in out.splitlines(), out


def test_an_interrupted_vllm_prepare_can_be_run_again(new_host, client_key):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    engine = ["--engine", "vllm"]
    # 主機沒有 uv；套件只有替身的 wheel。
    in_host(container, "mv", "/usr/local/bin/uv", f"{_HERE}/uv-real")
    for name, script in (
        ("/usr/local/bin/curl", _CURL_UV_INSTALLER),
        (f"{_HERE}/install-uv.sh", _UV_INSTALLER),
        (f"{_HERE}/uv-wrapper", _UV_WRAPPER),
    ):
        _write(container, name, script.encode())
    for name, content in vllm_wheels().items():
        _write(container, f"{_HERE}/packages/{name}", content)

    # 安裝 uv 途中 client 被結束。
    _kill_held(container, host, "hold-uv", *engine)

    # 再執行一次，套件裝完、vllm 少一個模組時 client 又被結束。
    _kill_held(container, host, "hold-pip", *engine)

    # 不停住，再執行一次。
    in_host(container, "sh", "-c", f"rm -f {_HERE}/hold-*")
    code, out, err = risu("prepare", *host, *engine)
    assert code == 0, out + err
    assert in_host(container, f"{_VLLM}/venv/bin/vllm", "--version") == b"0.24.0\n"

    # 完成的環境沿用，不重建。
    in_host(container, "touch", f"{_VLLM}/venv/kept-by-the-test")
    code, out, err = risu("prepare", *host, *engine)
    assert code == 0, out + err
    in_host(container, "test", "-e", f"{_VLLM}/venv/kept-by-the-test")
