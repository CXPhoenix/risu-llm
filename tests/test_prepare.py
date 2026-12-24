"""`prepare` 中斷後再執行一次就能完成：真的 risu、sshd、uv 與 git，下載、套件與編譯用的指令是替身。"""

import io
import shlex
import tarfile
import time

from deploy_host import small_wheel, vllm_wheels
from probes import assert_line_with_start_time, date, in_host, refused, send_signal
from risu_cli import command_words, risu, start_risu, ssh_options

_HERE = "/opt/risu-test"
_HELD = f"{_HERE}/held"
_LLAMA = "llama-b12864"
_CUDART = f"cudart-{_LLAMA}-bin-ubuntu-cuda-12.8-x64"
_LIBRARIES = {"libcublas.so.12": b"cublas\n" * 100, "libcudart.so.12": b"cudart\n" * 100}
_APP = "/workspace/risu-llama"
_VLLM = "/workspace/risu-vllm"
_BUILD = "/workspace/linux-server-build"
_ENV_FILE = "/workspace/llama-cpp-env.sh"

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
# 從原始碼建置用的替身；git 是真的，來源指到容器裡的倉庫。
_GITCONFIG = f'''[url "file://{_HERE}/llama.cpp"]
    insteadOf = https://github.com/ggml-org/llama.cpp.git
'''
_MAKE_REPOSITORY = """
set -e
git init -q "$1" && cd "$1"
for name in CMakeLists.txt ggml.c llama.cpp server.cpp; do echo "$name" > "$name"; done
git add .
git -c user.name=risu -c user.email=risu@example.invalid commit -qm source
git tag b12864
"""
# 沒有先下載，或安裝時可以連網路，都算失敗。停住時停在安裝途中，放行後寫幾行輸出與一個記號。
_APT_GET = f"""#!/bin/sh
case " $* " in
    *" update "*) exit 0 ;;
    *" --download-only "*)
        if [ -e {_HERE}/hold-download ]; then : > {_HELD}; exec sleep 600; fi
        : > {_HERE}/downloaded; exit 0 ;;
esac
: > {_HERE}/install-started
[ -e {_HERE}/downloaded ] || {{ echo '安裝之前沒有下載' >&2; exit 100; }}
case " $* " in *" --no-download "*) ;; *) echo '安裝時可以連網路' >&2; exit 100 ;; esac
rm {_HERE}/downloaded
if [ -e {_HERE}/hold-apt ]; then
    : > {_HELD}
    while [ -e {_HERE}/hold-apt ]; do sleep 0.2; done
    for line in 1 2 3 4 5; do echo "安裝中 $line"; done
    : > {_HERE}/installed
fi
"""
# 停住時工具環境只建立了一部分。
_PYTHON3 = f"""#!/bin/sh
if [ "$1 $2" = "-m venv" ] && [ -e {_HERE}/hold-venv ]; then
    mkdir -p "$3/bin" && echo 'home = /usr/bin' > "$3/pyvenv.cfg"
    : > {_HELD}
    exec sleep 600
fi
exec /usr/bin/python3 "$@"
"""
# 停住時只取出一部分檔案，HEAD 還沒有指到任何 commit。
_GIT = f"""#!/bin/sh
if [ "$3" = checkout ] && [ -e {_HERE}/hold-git ]; then
    /usr/bin/git -C "$2" show FETCH_HEAD:ggml.c > "$2/ggml.c"
    : > {_HELD}
    exec sleep 600
fi
exec /usr/bin/git "$@"
"""
# 建出來的 llama-server 看得到 CUDA 裝置。
_CMAKE = '''import os, sys


def main():
    words = sys.argv[1:]
    if words == ["--version"]:
        print("cmake version 3.31.10")
    elif words[0] == "--build":
        server = os.path.join(words[1], "bin", "llama-server")
        os.makedirs(os.path.dirname(server), exist_ok=True)
        with open(server, "w") as file:
            file.write("#!/bin/sh\\necho 'CUDA0: Fake RTX 3090'\\n")
        os.chmod(server, 0o755)
    else:
        os.makedirs(words[words.index("-B") + 1], exist_ok=True)
'''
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
    assert time.monotonic() < ended + 60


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


def _assert_asked_to_run_again(
    machine, client_key, result: tuple[int, str, str], reason: str, *options: str
) -> list[str]:
    """exit 2，說明原因，請 Operator 等一分鐘再執行同一個指令；不說成連不到主機。回傳訊息裡指令的字詞。"""
    code, out, err = result
    assert code == 2, out + err
    asked = "安裝可能沒有完成。請等一分鐘，再執行一次："
    hints = [line.split(asked, 1)[1] for line in err.splitlines() if asked in line]
    assert len(hints) == 1, err
    program, *words = shlex.split(hints[0])
    again = command_words(machine, client_key, "prepare", *options)
    assert (program, words) == ("risu", again), hints[0]
    assert reason in err and "無法連到" not in err, err
    return words


def test_an_interrupted_prepare_ends_and_can_be_run_again(fresh_host_b, client_key):
    container, host = fresh_host_b.container, ssh_options(fresh_host_b, client_key)
    _lay_out(container)

    # 下載途中按 Ctrl+C。
    prepare = _start_held(container, host, "hold-curl")
    try:
        ended = time.monotonic()
        prepare.interrupt()
        _assert_asked_to_run_again(
            fresh_host_b, client_key, prepare.wait(20), "已中斷", "--engine", "llama.cpp"
        )
    finally:
        prepare.kill()
    _assert_nothing_left(container, ended)

    # 解壓 CUDA 函式庫途中，主機上服務這次連線的 sshd 程序被結束。
    prepare = _start_held(container, host, "hold-tar")
    try:
        (sshd,) = in_host(container, "sh", "-c", _SESSION_SSHD).split()
        ended = time.monotonic()
        send_signal(container, int(sshd), "KILL")
        _assert_asked_to_run_again(
            fresh_host_b, client_key, prepare.wait(20), "連線中斷", "--engine", "llama.cpp"
        )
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

    # 安裝 uv 途中 Operator 端的程序被結束。
    _kill_held(container, host, "hold-uv", *engine)

    # 再執行一次，套件裝完、vllm 少一個模組時 Operator 端的程序又被結束。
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

    # 完成後 venv 被刪掉，重建途中 Operator 端的程序被結束：再執行一次仍能完成。
    in_host(container, "rm", "-rf", f"{_VLLM}/venv")
    _kill_held(container, host, "hold-pip", *engine)
    in_host(container, "sh", "-c", f"rm -f {_HERE}/hold-*")
    code, out, err = risu("prepare", *host, *engine)
    assert code == 0, out + err
    assert in_host(container, f"{_VLLM}/venv/bin/vllm", "--version") == b"0.24.0\n"


def _lay_out_build(container: str) -> None:
    for path, content in (
        ("/usr/local/bin/nvidia-smi", "#!/bin/sh\necho 'Fake RTX 3090, 24576 MiB'\n"),
        ("/usr/local/bin/nvcc", "#!/bin/sh\necho 'Cuda compilation tools, release 12.8, V12.8.93'\n"),
        ("/usr/local/bin/c++", "#!/bin/sh\n"),
        ("/usr/local/bin/apt-get", _APT_GET),
        ("/usr/local/bin/python3", _PYTHON3),
        ("/usr/local/bin/git", _GIT),
        ("/etc/gitconfig", _GITCONFIG),
        ("/etc/pip.conf", f"[global]\nno-index = true\nfind-links = {_HERE}/packages\n"),
    ):
        _write(container, path, content.encode())
    name, content = small_wheel("cmake", "3.31.10", {"cmake/__init__.py": _CMAKE}, "cmake = cmake:main\n")
    _write(container, f"{_HERE}/packages/{name}", content)
    in_host(container, "sh", "-c", _MAKE_REPOSITORY, "sh", f"{_HERE}/llama.cpp")


def _wait_until_the_session_is_gone(container: str) -> None:
    deadline = time.monotonic() + 30
    while in_host(container, "sh", "-c", _SESSION_SSHD):
        assert time.monotonic() < deadline
        time.sleep(0.2)


def test_an_interrupted_build_from_source_can_be_run_again(one_host, ssh_image_git, client_key):
    machine = one_host(ssh_image_git)
    container, host = machine.container, ssh_options(machine, client_key)
    _lay_out_build(container)
    source = ["--from-source"]

    # 下載系統套件途中 Operator 端的程序被結束：沒有開始安裝。
    _kill_held(container, host, "hold-download", *source)
    in_host(container, "test", "!", "-e", f"{_HERE}/install-started")

    # 安裝系統套件途中 Operator 端的程序被結束。
    earliest = date(container)
    prepare = _start_held(container, host, "hold-apt", *source)
    prepare.kill()
    _wait_until_the_session_is_gone(container)

    # 安裝還在做：其他指令看得到原因。
    code, out, err = risu("status", *host)
    assert code == 1, out + err
    assert_line_with_start_time(container, out, "正在安裝系統套件，要等它做完（risu prepare），開始時間 ", earliest)
    refused(container, host, "risu prepare 正在這台主機上安裝系統套件，要等它做完", earliest, "prepare", *source)

    # 放行：安裝沒有被中斷，寫得完輸出；之後什麼都不再開始，鎖放開。
    in_host(container, "rm", f"{_HERE}/hold-apt")
    _assert_nothing_left(container, time.monotonic())
    in_host(container, "test", "-e", f"{_HERE}/installed")
    in_host(container, "test", "!", "-e", f"{_BUILD}/tools-venv")

    # 再執行一次，建立工具環境途中 Operator 端的程序被結束。
    _kill_held(container, host, "hold-venv", *source)

    # 再執行一次，取出原始碼途中按 Ctrl+C。
    prepare = _start_held(container, host, "hold-git", *source)
    try:
        ended = time.monotonic()
        prepare.interrupt()
        again = _assert_asked_to_run_again(
            machine, client_key, prepare.wait(20), "已中斷", "--engine", "llama.cpp", *source
        )
    finally:
        prepare.kill()
    _assert_nothing_left(container, ended)

    # 不停住，執行訊息給的指令。環境檔是改名換上的：原有的檔案不是原地改寫。
    in_host(container, "sh", "-c", f"rm -f {_HERE}/hold-*")
    _write(container, _ENV_FILE, b"# earlier\n")
    earlier = in_host(container, "stat", "-c", "%i", _ENV_FILE)
    code, out, err = risu(*again)
    assert code == 0, out + err
    assert in_host(container, "stat", "-c", "%i", _ENV_FILE) != earlier
    in_host(container, "test", "!", "-e", f"{_ENV_FILE}.tmp")
    code, out, err = risu("preflight", *host)
    assert code == 0, out + err
    server = f"{_BUILD}/src/llama.cpp-b12864/build/bin/llama-server"
    assert f"[通過] llama-server（llama-server）：{server}" in out.splitlines(), out

    # 既有、完整、沒有修改的原始碼沿用，再執行一次照樣完成。
    code, out, err = risu("prepare", *host, *source)
    assert code == 0, out + err

    # 老師在原始碼裡開了還沒有 commit 的 branch 並修改：建置停下，修改與建好的 llama-server 都留著。
    source_dir = f"{_BUILD}/src/llama.cpp-b12864"
    built = in_host(container, "stat", "-c", "%i", _ENV_FILE)
    in_host(container, "git", "-C", source_dir, "checkout", "-q", "--orphan", "mine")
    _write(container, f"{source_dir}/ggml.c", b"mine\n")

    def stops_at_the_source(reason: str) -> None:
        code, out, err = risu("prepare", *host, *source)
        assert code == 1, out + err
        assert in_host(container, "cat", f"{source_dir}/ggml.c") == b"mine\n"
        in_host(container, "test", "-x", f"{source_dir}/build/bin/llama-server")
        assert in_host(container, "stat", "-c", "%i", _ENV_FILE) == built
        assert f"{reason}：{source_dir}" in err, err

    stops_at_the_source("來源已有修改")
    # git 本身失敗、讀不到狀態時也一樣。
    _write(container, "/root/.gitconfig", b"[broken\n")
    stops_at_the_source("讀不到來源的狀態")
