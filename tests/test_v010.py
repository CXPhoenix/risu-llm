"""v0.1.0 fixture：凍結的腳本經 SSH 建立健康的 Deployment，目前的 risu 能操作它，只有 risu key 顯示 Key。"""

import hashlib
import shlex
from pathlib import PurePosixPath

import pytest

from deploy_host import vllm_wheels
from exec_record import snapshot
from probes import (
    ENGINE_PORT, GATEWAY_PORT, clock, events, gateway_status, in_host, listening_ports, loaded_model, pids_named,
    shows_no_key,
)
from risu_cli import command_words, risu, ssh_options
from stand_ins import models
from v010 import FOLDER

# commit 6f55788032aec1a5b47bce82576f826f54ede6a0 的內容。
_FROZEN = {
    "deploy_student_llama.sh": "49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd",
    "deploy_basalt.sh": "1ad72f877052774f5015bffaa7b8528dfd9cbdfe4c57397fca9afadac241a3c4",
    "env_prelude.sh": "17c2761e8a2a0a7979f2bd3e5e47e14e373339572bef79ac4a78cd6c7c60a1d5",
}


def test_the_frozen_v010_files_are_unchanged():
    for name, digest in _FROZEN.items():
        assert hashlib.sha256((FOLDER / name).read_bytes()).hexdigest() == digest, name


_KEY_HINT = "要顯示 API Key："
_TOKENS = ["hf_madeup_earlier", "hf_madeup_operator"]


@pytest.mark.parametrize(
    "engine, process, script, app, repo, file, weights, model",
    [
        pytest.param(
            "llama.cpp", "llama-server", "deploy_student_llama.sh", "student-llm", "risu-test/llama", "model.gguf",
            None, "local.gguf", id="llama.cpp",
        ),
        pytest.param(
            "vllm", "vllm", "deploy_student_llama.sh", "student-llm", "risu-test/vllm", None,
            "model.safetensors", "local-transformers", id="vllm",
        ),
        pytest.param(
            "basalt", "basalt", "deploy_basalt.sh", "basalt-llm", "risu-test/basalt", "model.basalt",
            None, "local.basalt", id="basalt",
        ),
    ],
)
def test_the_commands_work_on_a_v010_deployment_and_keep_its_key(
    new_host, client_key, v010_deployment, engine, process, script, app, repo, file, weights, model
):
    machine = new_host()
    container, host = machine.container, ssh_options(machine, client_key)
    # llama.cpp 的舊版設定存著驗證用的 token 數；RISU 不再用它，也不把它當成差異。
    tokens = {"CLASSROOM_TEST_MAX_TOKENS": "1024"} if engine == "llama.cpp" else {}
    v010_deployment(machine, engine, {"HF_TOKEN": _TOKENS[0], **tokens})
    if tokens:
        assert b'"test_tokens": 1024' in in_host(container, "cat", f"/workspace/{app}/config.json")
    key_file = f"/workspace/{app}/secrets/api-key.txt"
    original = in_host(container, "cat", key_file)
    key = original.decode().strip()
    secrets = [key]
    if engine == "vllm":
        secrets.append(in_host(container, "cat", f"/workspace/{app}/secrets/vllm-backend.key").decode().strip())

    # fixture 本身：凍結的腳本、健康的服務；部署時 main 指向較舊的版本，之後才移到較新的版本。
    assert in_host(container, "cat", f"/workspace/risu/{script}") == (FOLDER / script).read_bytes()
    assert {ENGINE_PORT, GATEWAY_PORT} <= listening_ports(container)
    assert gateway_status(container, "/v1/models") == "401"
    assert gateway_status(container, "/v1/models", key) == "200"
    _, path = loaded_model(container, engine, key)
    loaded = f"{path}/{weights}" if weights else path
    assert in_host(container, "cat", loaded) == models.REPOS[repo][models.OLDER][weights or file]
    assert in_host(container, "cat", "/opt/risu-test/hub/main").decode().strip() == models.NEWER

    # v0.1.0 放在固定路徑的檔案；之後的指令都不更動它們。
    left = [f"/workspace/risu/{script}"]
    if engine == "basalt":
        left.append(f"/workspace/{app}/basalt_config.json")
    else:
        left += [f"/workspace/{app}/{name}" for name in ("manager.py", "service.sh", "scripts/nginx-audit.py")]
    as_left = in_host(container, "sha256sum", *left)

    def run(*words: str, expected: int = 0, env=None) -> str:
        """執行一個不是 key 的指令：Key 檔沒有變動，輸出沒有任何 Key。"""
        code, out, err = risu(words[0], *host, *words[1:], env=env)
        assert code == expected, (words, out + err)
        assert in_host(container, "cat", key_file) == original, words
        assert shows_no_key(out + err, *secrets), (words, out + err)
        return out + err

    def follow_the_key_hint(output: str, *chosen: str) -> None:
        """訊息裡的指令帶同一組參數，執行它印出原來的 Key。"""
        hints = [line.split(_KEY_HINT, 1)[1] for line in output.splitlines() if _KEY_HINT in line]
        assert len(hints) == 1, output
        program, *words = shlex.split(hints[0])
        assert (program, words) == ("risu", command_words(machine, client_key, "key", *chosen)), hints[0]
        code, out, err = risu(*words)
        assert (code, out.strip()) == (0, key), err

    def services_without_tokens() -> None:
        running = snapshot(container)
        assert {process, "caddy-2.11.9"} <= {PurePosixPath(p.args[0]).name for p in running}
        assert not [p.args for p in running for token in _TOKENS if token in "".join(p.environment.values())]

    running = "正在執行：程序、模型與 Key 的檢查都通過。"
    # v0.1.0 的 Basalt 用固定的設定檔：執行中的 context 讀不到。
    unread = "讀不到執行中的 context，沒有列入檢查。"
    told = run("status").splitlines()
    assert running in told, told
    assert (unread in told) == (engine == "basalt"), told
    since = clock(container)
    run("verify")
    if engine in ("llama.cpp", "basalt"):
        # 回覆檢查固定要 512 tokens。
        chats = [e for e in events(container, process) if e["event"] == "chat" and e["time"] > since]
        assert [e["max_tokens"] for e in chats if not e["stream"]] == [512], chats
    code, out, err = risu("key", *host)
    assert (code, out.strip()) == (0, key), err

    source = ["--engine", engine, "--repo", repo] + (["--file", file] if file else [])

    def file_requests() -> int:
        return sum(event["event"] == "file" for event in events(container, "hub"))

    asked = file_requests()
    follow_the_key_hint(run("deploy", *source, env={"HF_TOKEN": _TOKENS[1]}), "--engine", engine)
    services_without_tokens()

    if engine == "vllm":
        # 腳本接受的最短內部金鑰；restart 之後的服務使用它，訊息同樣不顯示它。
        secrets[1] = "sk-Zq3Vb7Nw9Xc2Lm5Kj8Hg4Fd6Sa1Pt0Yr"
        backend_key = f"/workspace/{app}/secrets/vllm-backend.key"
        in_host(container, "sh", "-c", 'cat > "$1"', "sh", backend_key, input=f"{secrets[1]}\n".encode())
    follow_the_key_hint(run("restart"))
    services_without_tokens()
    assert unread not in run("status").splitlines()
    assert gateway_status(container, "/v1/models", key) == "200"
    if engine == "basalt":
        # v0.1.0 的紀錄沒有 revision：給了也沒得比，照常完成。
        output = run("deploy", *source, "--revision", "main")
        assert "已保存的設定沒有記錄 revision，沒有比較這一項。" in output.splitlines(), output
    # main 已經移到新版，同樣的 deploy 之後載入的仍是舊版的內容，也沒有向下載站取檔案。
    _, path = loaded_model(container, engine, key)
    loaded = f"{path}/{weights}" if weights else path
    assert in_host(container, "cat", loaded) == models.REPOS[repo][models.OLDER][weights or file]
    assert file_requests() == asked

    if engine == "basalt":
        # v0.1.0 的檔案在倉庫資料夾本身：switch 到它的 commit 並換名稱時沿用它，不取檔、不更動它。
        assert path == f"/workspace/{app}/models/risu-test--basalt/{file}"
        state = ("sh", "-c", 'sha256sum "$1" && stat -c "%s %y" "$1"', "sh", path)
        before = in_host(container, *state)
        run("switch", *source, "--revision", models.OLDER, "--name", "renamed")
        assert file_requests() == asked
        assert in_host(container, *state) == before
        alias, now = loaded_model(container, engine, key)
        assert alias == "renamed" and now != path
        assert in_host(container, "cat", now) == models.REPOS[repo][models.OLDER][file]

    # 路徑裡含 Key（vLLM 再加內部金鑰）與 U+202E 的模型。路徑由 stdin 傳進容器。
    with_keys = f"/models/at-{'/'.join(secrets)}\u202e/{model}"
    copy = 'IFS= read -r to && mkdir -p "$(dirname "$to")" && cp -r "$1" "$to"'
    in_host(container, "sh", "-c", copy, "sh", f"/models/{model}", input=f"{with_keys}\n".encode())

    switched = run("switch", "--engine", engine, "--model-path", with_keys)
    assert "\u202e" not in switched, switched
    if engine != "basalt":
        assert "[REDACTED]" in switched, switched
    follow_the_key_hint(switched, "--engine", engine)
    assert gateway_status(container, "/v1/models", key) == "200"
    told = run("status")
    if engine == "basalt":
        # 模型路徑裡含 Key：以原始值比對仍是同一個模型，顯示時遮蔽。
        assert running in told.splitlines() and "/models/at-[REDACTED]" in told, told

    # 模型不存在的 switch 失敗；訊息仍看得懂是哪一類路徑，服務照常。
    missing = with_keys.replace("/models/at-", "/models/gone-")
    failed = run("switch", "--engine", engine, "--model-path", missing, expected=1)
    assert "\u202e" not in failed and "/models/gone-[REDACTED]" in failed, failed
    assert gateway_status(container, "/v1/models", key) == "200"
    run("status")

    if engine == "vllm":
        # 服務中再執行一次 prepare：輸出沒有任何 Key，服務程序不換。
        for name, content in vllm_wheels().items():
            in_host(container, "sh", "-c", 'cat > "/opt/risu-test/packages/$1"', "sh", name, input=content)
        services = [pids_named(container, name) for name in (process, "caddy*")]
        assert all(services), services
        run("prepare", "--engine", "vllm")
        assert [pids_named(container, name) for name in (process, "caddy*")] == services

    run("stop")
    assert not listening_ports(container) & {ENGINE_PORT, GATEWAY_PORT}
    code, out, err = risu("key", *host)
    assert (code, out.strip()) == (0, key), err
    assert in_host(container, "cat", key_file) == original
    assert in_host(container, "sha256sum", *left) == as_left
