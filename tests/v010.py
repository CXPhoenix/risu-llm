"""照 v0.1.0 指令列的做法建立 Deployment：只用凍結的檔案與 asyncssh，不匯入 risu。"""

import asyncio
import shlex
import subprocess
import warnings
from contextlib import contextmanager
from pathlib import Path

import asyncssh

from probes import in_host, pids_named, point_main, send_signal
from stand_ins import models

FOLDER = Path(__file__).parent / "v0_1_0"

# 引擎 -> (腳本, 模型倉庫, 倉庫內的檔名)
_ENGINES = {
    "llama.cpp": ("deploy_student_llama.sh", "risu-test/llama", "model.gguf"),
    "vllm": ("deploy_student_llama.sh", "risu-test/vllm", None),
    "basalt": ("deploy_basalt.sh", "risu-test/basalt", "model.basalt"),
}

# 部署前先把快取的 Caddy 壓縮檔解到 bin/，fixture 不需要下載 Caddy。
_UNPACK_CADDY = (
    "cd /workspace/basalt-llm && mkdir -p bin && chmod 700 bin && "
    "tar -xzOf cache/caddy_2.11.9_linux_amd64.tar.gz caddy > bin/caddy-2.11.9 && chmod 700 bin/caddy-2.11.9"
)


def _frozen(name: str) -> str:
    return (FOLDER / name).read_bytes().decode("utf-8")


def _settings(engine: str, extra: dict[str, str]) -> dict[str, str]:
    """`deploy --engine E --repo R [--file F]` 送出的環境變數與順序；extra 另外加上或取代。"""
    _, repo, file = _ENGINES[engine]
    settings = {"EXPECTED_CPU_ARCH": "amd64"}
    if engine != "basalt":
        settings["INFERENCE_ENGINE"] = engine
    if extra.get("MODEL_SOURCE") == "local":
        settings["MODEL_SOURCE"] = "local"
    else:
        settings |= {"MODEL_SOURCE": "huggingface", "MODEL_REPO": repo}
        if file:
            settings["MODEL_FILE"] = file
    settings["MODEL_NAME"] = "class-llm"
    return settings | extra


def _script_text(path: str, settings: dict[str, str]) -> str:
    """v0.1.0 送給 `bash -s` 的文字：以 settings 執行 path 上的腳本做 deploy。"""
    lines = [_frozen("env_prelude.sh"), "set -euo pipefail"]
    lines += [f"export {key}={shlex.quote(value)}" for key, value in settings.items()]
    lines += [f"script={shlex.quote(path)}", 'exec bash "$script" deploy </dev/null']
    return "\n".join(lines) + "\n"


async def _run(
    machine, client_key, script: str, settings: dict[str, str], attempts: int = 2, timeout: float = 600
) -> None:
    path = f"/workspace/risu/{script}"
    quoted = shlex.quote(path)

    async with asyncssh.connect(
        "127.0.0.1", port=machine.port, username="root", client_keys=[str(client_key)],
        known_hosts=str(machine.known_hosts), connect_timeout=10,
        # 不把 agent 或 X11 轉給容器，和 risu 一樣。
        agent_forwarding=False, x11_forwarding=False,
    ) as connection:
        upload = (
            f"umask 077 && d=\"$(dirname {quoted})\" && mkdir -p \"$d\" && "
            f"[ ! -L \"$d\" ] && [ -O \"$d\" ] && chmod 700 \"$d\" && "
            f"rm -f {quoted}.tmp && cat > {quoted}.tmp && "
            f"chmod 700 {quoted}.tmp && mv -f {quoted}.tmp {quoted}"
        )
        await connection.run(upload, input=_frozen(script), check=True, request_pty=False, timeout=60)
        # 這個 fixture 提供健康的 Deployment：第一次沒有成功時再執行一次。
        failures = []
        for _ in range(attempts):
            result = await connection.run(
                "bash -s", input=_script_text(path, settings), request_pty=False,
                encoding="utf-8", errors="replace", timeout=timeout,
            )
            if result.exit_status == 0:
                if failures:
                    warnings.warn(f"v0.1.0 的部署第二次才成功。第一次{failures[0]}")
                return
            failures.append(
                f"以 {result.exit_status} 結束。\nstdout：\n{result.stdout}\nstderr：\n{result.stderr}"
            )
    raise RuntimeError("v0.1.0 的部署沒有成功。\n" + "\n".join(failures))


def deploy(machine, client_key, engine: str, settings: dict[str, str] | None = None) -> None:
    """部署期間 main 指向較舊的版本，結束後移到較新的版本。"""
    script, _, _ = _ENGINES[engine]
    if engine == "basalt":
        in_host(machine.container, "sh", "-c", _UNPACK_CADDY)
    point_main(machine.container, models.OLDER)
    asyncio.run(_run(machine, client_key, script, _settings(engine, settings or {})))
    point_main(machine.container, models.NEWER)


def refused_deploy(machine, client_key, engine: str, settings: dict[str, str] | None = None) -> str:
    """執行一次 v0.1.0 的部署，回傳它的 exit status 與輸出；成功，或 60 秒還沒結束，就讓測試失敗。"""
    script = _ENGINES[engine][0]
    try:
        asyncio.run(_run(machine, client_key, script, _settings(engine, settings or {}), attempts=1, timeout=60))
    except RuntimeError as error:
        return str(error)
    raise AssertionError("v0.1.0 的部署沒有被擋下")


@contextmanager
def held_deploy(container: str, engine: str, settings: dict[str, str]):
    """在容器裡開始一次 v0.1.0 的首次部署、不等它結束；離開時結束它與它啟動的引擎。

    先設定 never-listen，它就停在等引擎監聽。
    """
    script = _ENGINES[engine][0]
    path = f"/workspace/risu/{script}"
    if engine == "basalt":
        in_host(container, "sh", "-c", _UNPACK_CADDY)
    upload = f"umask 077 && mkdir -p /workspace/risu && cat > {path}"
    in_host(container, "sh", "-c", upload, input=_frozen(script).encode())
    text = "echo $$ > /tmp/risu-v010.pid\n" + _script_text(path, _settings(engine, settings))
    in_host(container, "sh", "-c", "cat > /tmp/risu-v010.sh", input=text.encode())
    # setsid 讓它自成一個 process group，結束時整組結束。
    subprocess.run(
        ["docker", "exec", "-d", container, "setsid", "bash", "/tmp/risu-v010.sh"],
        capture_output=True, check=True, timeout=60,
    )
    try:
        yield
    finally:
        in_host(container, "bash", "-c", 'kill -KILL -- "-$(cat /tmp/risu-v010.pid)" || true')
        # 引擎在自己的 session 裡。
        for pid in pids_named(container, "llama-server" if engine == "llama.cpp" else engine):
            send_signal(container, pid, "KILL")
