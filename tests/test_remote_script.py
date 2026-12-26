"""在容器內直接執行隨套件發行的腳本：Preflight 的原始 line protocol，以及釘住的 Ubuntu 套件從哪裡下載。"""

import re
import subprocess
from importlib.resources import files

import pytest

# v0.1.0 只接受 x86_64；測試容器跑在 x86_64 的 Docker 上。
_ARCH_PASS = ("check\tarch\tpass\tx86_64",)


def run_bundled_script(container: str, *exec_options: str):
    script = files("risu").joinpath("remote/preflight.sh").read_bytes()
    return subprocess.run(
        ["docker", "exec", "-i", *exec_options, container, "bash", "-s"],
        input=script,
        capture_output=True,
    )


def test_root_on_a_host_without_gpu_fails_only_the_gpu_check(host_a):
    result = run_bundled_script(host_a.container)

    header, os_line, arch_line, root_line, gpu_line, python_line, llama_line, *engine_lines = (
        result.stdout.decode().splitlines()
    )
    assert result.returncode == 0
    assert header == "RISU-PREFLIGHT 1"
    assert os_line == "check\tos\tpass\tLinux"
    assert arch_line in _ARCH_PASS
    assert root_line == "check\troot\tpass\tuid=0"
    assert gpu_line == "check\tgpu\tfail\tnvidia-smi not found"
    assert python_line.startswith("check\tpython3\tpass\tPython 3.")
    assert llama_line == "check\tllama-server\tfail\tllama-server not found"
    assert [line.split("\t")[1:3] for line in engine_lines] == [
        ["vllm", "fail"],
        ["curl", "pass"],
        ["glibc", "pass"],
    ]


def test_root_on_a_host_with_a_gpu_passes_every_check(host_b):
    result = run_bundled_script(host_b.container)

    header, os_line, arch_line, root_line, gpu_line, python_line, llama_line, *engine_lines = (
        result.stdout.decode().splitlines()
    )
    assert result.returncode == 0
    assert header == "RISU-PREFLIGHT 1"
    assert os_line == "check\tos\tpass\tLinux"
    assert arch_line in _ARCH_PASS
    assert root_line == "check\troot\tpass\tuid=0"
    assert gpu_line == "check\tgpu\tpass\tFake RTX 3090, 24576 MiB"
    assert python_line.startswith("check\tpython3\tpass\tPython 3.")
    assert llama_line == "check\tllama-server\tpass\t/usr/local/bin/llama-server"


def test_non_root_user_fails_the_root_check(host_a):
    result = run_bundled_script(host_a.container, "-u", "student")

    header, os_line, arch_line, root_line, gpu_line, python_line, llama_line, *engine_lines = (
        result.stdout.decode().splitlines()
    )
    assert result.returncode == 0
    assert header == "RISU-PREFLIGHT 1"
    assert root_line == "check\troot\tfail\tuid=1001"


# 釘住的 Ubuntu 24.04 套件與 SHA-256；2026-12-26 從 Launchpad 下載，算出來的值相同。
_UBUNTU_PACKAGES = {
    "libc6_2.39-0ubuntu8.13_amd64.deb": "e6fe66bfd5bbb40043020611458689937464965f928832128bb952deb6c4e37f",
    "libgcc-s1_14.2.0-4ubuntu2~24.04.2_amd64.deb": "7f73898296df2842701361260233d9938c7d3b4a8bbdf358db315ad7f156f193",
    "libstdc++6_14.2.0-4ubuntu2~24.04.2_amd64.deb": "6bbdae98df0b6ecaa52f552a6c09669f9b36421fa7f1062b364b08eef4caf82d",
}
# 替身：下載的內容就是網址最後的檔名，雜湊與檔名成對時才算相符；做了什麼寫到 stdout。
# $1 是 curl 的 exit status，$2 是 cached 時三個檔案已經在快取裡，其餘是「雜湊 檔名」。
_PACKAGE_STAND_INS = """
set -Eeuo pipefail
status=$1 state=$2; shift 2; pinned=("$@")
APP=$(mktemp -d); SYSROOT="$APP/sysroot"; mkdir "$APP/cache"
finish() { cd "$APP/cache"; for f in *.deb; do [[ ! -e "$f" ]] || echo "kept $f"; done; rm -rf "$APP"; }
trap finish EXIT
[[ "$state" != cached ]] || for pair in "${pinned[@]}"; do printf %s "${pair#* }" > "$APP/cache/${pair#* }"; done
say() { :; }
fail() { printf '[ERROR] %s\n' "$*" >&2; exit 1; }
curl() {
  local out='' before='' word
  # 只用 HTTPS（轉址後也是），失敗時不留下錯誤頁，並跟隨轉址：Launchpad 一定會轉址。
  [[ " $* " == *" --proto =https --proto-redir =https -fsSL "* ]] || { echo "curl options: $*"; return 2; }
  for word; do [[ "$before" != -o ]] || out=$word; before=$word; done
  echo "download $word"
  printf %s "${word##*/}" > "$out"
  return "$status"
}
sha256sum() {
  local sum file pair
  read -r sum file
  [[ -e "$file" ]] || return 1
  for pair in "${pinned[@]}"; do [[ "$pair" != "$sum $(cat "$file")" ]] || { echo "matched ${pair#* }"; return 0; }; done
  return 1
}
dpkg-deb() { echo "unpacked ${2##*/}"; }
"""


def _get_ubuntu_packages(container: str, script: str, *, curl_exit: int = 0, state: str = "empty"):
    """執行腳本裡取得 Ubuntu 套件的那一段：釘住的值、fetch 與逐一處理的迴圈。"""
    shipped = files("risu").joinpath("remote", script).read_text("utf-8")
    parts = [
        re.search(pattern, shipped, re.DOTALL | re.MULTILINE)[0]
        for pattern in (
            r"^SYSROOT_URL=.*?^LIBSTDCPP_SHA256=\w+$",
            r"^fetch\(\) \{$.*?^\}$",
            r'^  for item in "\$LIBC_DEB .*?^  done$',
        )
    ]
    pinned = [f"{digest} {name}" for name, digest in _UBUNTU_PACKAGES.items()]
    result = subprocess.run(
        ["docker", "exec", "-i", container, "bash", "-s", "--", str(curl_exit), state, *pinned],
        input="\n".join([_PACKAGE_STAND_INS, *parts, ""]).encode(), capture_output=True, timeout=60,
    )
    return result.returncode, result.stdout.decode().splitlines(), result.stderr.decode()


_SCRIPTS_WITH_UBUNTU_PACKAGES = pytest.mark.parametrize("script", ["prepare_llama_prebuilt.sh", "deploy_basalt.sh"])


@_SCRIPTS_WITH_UBUNTU_PACKAGES
def test_the_pinned_ubuntu_packages_come_from_launchpad_and_are_checked(host_a, script):
    code, done, err = _get_ubuntu_packages(host_a.container, script)

    assert code == 0, err
    assert done == [
        step
        for name in _UBUNTU_PACKAGES
        for step in (
            f"download https://launchpad.net/ubuntu/+archive/primary/+files/{name}",
            f"matched {name}",
            f"unpacked {name}",
        )
    ] + [f"kept {name}" for name in sorted(_UBUNTU_PACKAGES)]


@_SCRIPTS_WITH_UBUNTU_PACKAGES
def test_ubuntu_packages_in_the_cache_are_not_downloaded_again(host_a, script):
    code, done, err = _get_ubuntu_packages(host_a.container, script, state="cached")

    assert code == 0, err
    # 沒有下載，但快取裡的檔案也要比對過才解開。
    assert done == [step for name in _UBUNTU_PACKAGES for step in (f"matched {name}", f"unpacked {name}")] + [
        f"kept {name}" for name in sorted(_UBUNTU_PACKAGES)
    ]


@_SCRIPTS_WITH_UBUNTU_PACKAGES
def test_a_failed_ubuntu_package_download_names_the_file(host_a, script):
    code, done, err = _get_ubuntu_packages(host_a.container, script, curl_exit=22)

    assert code == 1, err
    assert err == "[ERROR] 下載失敗：libc6_2.39-0ubuntu8.13_amd64.deb\n"
    # 只試了第一個檔案：沒有解開任何套件，也沒有留下正式檔名的檔案。
    assert len(done) == 1 and done[0].startswith("download "), done
