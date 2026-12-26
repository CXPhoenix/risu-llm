"""三種 Inference Engine 的首次部署：真的 risu、sshd 與 Caddy，引擎與模型下載站是替身。"""

import json
import re
import shlex

import pytest

from probes import (
    ENGINE_PORT, GATEWAY_PORT, gateway_status, in_host, listening_ports, loaded_model, refused_unchanged, shows_no_key,
)
from risu_cli import command_text, command_words, risu, ssh_options
from stand_ins import models


def _assert_answer(out: str, *expected: str) -> None:
    """stdout 逐行等於 expected；{pid} 的位置是任一 PID。"""
    patterns = [re.escape(line).replace(re.escape("{pid}"), r"\d+") for line in expected]
    lines = out.splitlines()
    assert len(lines) == len(patterns) and all(map(re.fullmatch, patterns, lines)), out


def _assert_saved_facts(machine, client_key, engine: str, repo: str, file: str | None, path: str) -> None:
    """保存的來源、版本、大小與修改時間和主機上的檔案相符；以被拒絕的 deploy 查看。path 是引擎載入的路徑。"""
    name, host = machine.container, ssh_options(machine, client_key)
    source = ["--repo", repo] + (["--file", file] if file else [])

    def told(*options: str) -> list[str]:
        return refused_unchanged(name, host, "deploy", "--engine", engine, *source, *options)

    def switch(*options: str) -> str:
        words = command_words(machine, client_key, "switch", "--engine", engine, *options)
        return f"執行這個變更：{command_text(['risu', *words])}"

    # 只改名稱：印出的 switch 指向保存的倉庫與檔案，固定在當時的 commit。
    renamed = [
        "這次要求的設定和已保存的不同：",
        "  名稱：已保存 class-llm；這次要求 other",
        switch(*source, "--revision", models.NEWER, "--name", "other"),
    ]
    assert told("--name", "other") == renamed
    # 要求舊版：列出保存的 revision 是 main。
    asked = " ".join(source)
    assert told("--revision", models.OLDER) == [
        "這次要求的設定和已保存的不同：",
        f"  模型：已保存 {asked} --revision main；這次要求 {asked} --revision {models.OLDER}",
        switch(*source, "--revision", models.OLDER),
    ]

    # 記下的大小與時間是這些檔案的：任一個的時間改了，同樣的指令都說出來。
    names = ("config.json", "tokenizer.json", "merges.txt", "model.safetensors")
    for loaded in [f"{path}/{each}" for each in names] if engine == "vllm" else [path]:
        in_host(name, "touch", "-r", loaded, "/root/loaded-at")
        in_host(name, "touch", "-d", "2001-02-03 04:05:06", loaded)
        assert "已保存的模型檔，大小或修改時間和載入時不同。" in told("--name", "other"), loaded
        in_host(name, "touch", "-r", "/root/loaded-at", loaded)
    if engine == "vllm":  # 不是模型的檔案沒有記下
        in_host(name, "touch", "-d", "2001-02-03 04:05:06", f"{path}/README.md", f"{path}/LICENSE.txt")
    assert told("--name", "other") == renamed

    if engine == "basalt":
        # 下載的模型記下的位置沒有指令會用到或顯示，只有紀錄看得出來。
        record = in_host(name, "cat", "/workspace/basalt-llm/risu.env").decode().splitlines()
        assert f"LOCATION={in_host(name, 'realpath', path).decode().strip()}" in record, record


@pytest.mark.parametrize(
    "engine, process, repo, file, weights",
    [
        pytest.param("llama.cpp", "llama", "risu-test/llama", "model.gguf", None, id="llama.cpp"),
        pytest.param("vllm", "vllm", "risu-test/vllm", None, "model.safetensors", id="vllm"),
        pytest.param("basalt", "basalt", "risu-test/basalt", "model.basalt", None, id="basalt"),
    ],
)
def test_first_deployment_serves_the_newer_revision_until_stopped(
    new_host, client_key, engine, process, repo, file, weights
):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)
    source = ["--repo", repo] + (["--file", file] if file else [])

    code, out, err = risu("preflight", *host, "--engine", engine)
    assert code == 0, out + err

    if engine == "basalt":
        passed = "本機驗證完成：經 Gateway 帶 API Key 的請求成功，未帶 Key 的請求得到 401。"
        deployed = [passed, "Base URL（經 risu tunnel）：http://127.0.0.1:18081/v1　模型名稱：class-llm"]
        progress = "啟動 basalt serve（loopback port 18080，模型 class-llm）…"
    else:
        passed = "本機驗證完成。公開 HTTPS 入口仍需從學生電腦驗證。"
        deployed = [
            "",
            f"部署完成；Model：class-llm；引擎：{engine}；Gateway：caddy",
            "本機 Base URL：http://127.0.0.1:18081/v1",
            *(["vLLM 後端日誌：/workspace/student-llm/logs/vllm.log"] if engine == "vllm" else []),
            "請將已驗證的 HTTPS 入口轉送至 Gateway HTTP 18081；後端不對外公開。"
            "若用雲端入口，取消互動式登入頁，複製實際 HTTPS 網址並加 /v1。",
            "Backend 18080 保持不公開。沒有 RPS/RPM 限流；硬體與槽位仍有限。",
            "Cantus 學生端 .env：OPENAI_BASE_URL 填已驗證的公開 HTTPS 網址；",
            "  OPENAI_MODEL=class-llm；OPENAI_API_KEY 填各人自己的 Key。",
            "服務管理（在自己的電腦執行）：risu status|restart|stop|verify <主機>",
            "Gateway 設定：/workspace/student-llm/caddy/Caddyfile（含金鑰，不要分享）",
            "API Key 檔案：/workspace/student-llm/secrets/api-key.txt（內容不顯示）",
        ]
        progress = "已驗證 1 把金鑰與公開路由，執行一次短推論……"
    host_words = command_text(command_words(machine, client_key, "key")[1:])

    code, out, err = risu("deploy", *host, "--engine", engine, *source)
    assert code == 0, out + err
    printed, completion = out + err, out
    _assert_answer(
        out,
        *deployed,
        "",
        f"完成。要顯示 API Key：risu key {host_words} --engine {engine}",
        f"在自己的電腦使用：risu tunnel {host_words}",
        "Base URL 為 http://127.0.0.1:18081/v1",
    )
    assert progress in err.splitlines() and progress not in out, err

    code, out, err = risu("status", *host)
    assert code == 0, out + err
    if engine == "basalt":
        services = ["basalt: running PID {pid}", "caddy: running PID {pid}"]
        engine_line = "推論引擎：basalt（/opt/basalt）"
        basalt_key = in_host(name, "cat", "/workspace/basalt-llm/secrets/api-key.txt").decode().strip()
        model_line = f"模型檔：{loaded_model(name, engine, basalt_key)[1]}"
        _assert_answer(
            out, *services, "模型：class-llm", model_line, engine_line,
            "Gateway：caddy；公開 Port：18081；Backend：18080",
        )
        # 要引擎自己那一行的明確狀態：「not running」、「stopped」與只有 Gateway 在執行都不算。
        assert re.search(rf"^{process}: running\b", out + err, re.MULTILINE), out + err
    else:
        served = json.loads(in_host(name, "cat", "/workspace/student-llm/config.json"))["path"]
        # vLLM 有監管程序與引擎兩個程序。
        engine_pids = "{pid}、{pid}" if engine == "vllm" else "{pid}"
        _assert_answer(
            out,
            "正在執行：程序、模型與 Key 的檢查都通過。",
            f"已保存的設定：引擎 {engine}，名稱 class-llm，模型 {served}，context 8192，parallel 2",
            f"載入的設定：名稱 class-llm，模型 {served}，context 8192，parallel 2",
            f"推論引擎：PID {engine_pids}，port 18080",
            "Gateway：PID {pid}，port 18081",
        )
    printed += out + err

    code, out, err = risu("preflight", *host, "--engine", engine)
    assert code == 0, out + err
    printed += out + err

    code, out, err = risu("verify", *host)
    assert code == 0, out + err
    printed += out + err
    _assert_answer(out, passed)
    if engine != "basalt":
        # Basalt 的 verify 沒有進度訊息。
        assert progress in err.splitlines() and progress not in out, err

    code, out, err = risu("key", *host)
    assert code == 0, err
    key = out.strip()
    # vLLM 的 Gateway 另外用一把內部金鑰和引擎溝通。
    secrets = [key]
    if engine == "vllm":
        secrets.append(in_host(name, "cat", "/workspace/student-llm/secrets/vllm-backend.key").decode().strip())
    assert shows_no_key(printed, *secrets), printed

    # 完成訊息給的指令可以直接執行，印出同一把 Key。
    commands = [line.removeprefix("完成。要顯示 API Key：") for line in completion.splitlines() if line.startswith("完成。要顯示 API Key：")]
    assert len(commands) == 1, completion
    program, *words = shlex.split(commands[0])
    assert (program, words[0], words[-2:]) == ("risu", "key", ["--engine", engine]), commands[0]
    code, out, err = risu(*words)
    assert (code, out.strip()) == (0, key), err

    alias, path = loaded_model(name, engine, key)
    assert alias == "class-llm"
    # weights 是模型目錄裡的權重檔；單檔模型的路徑就是檔案本身。
    loaded = f"{path}/{weights}" if weights else path
    assert in_host(name, "cat", loaded) == models.REPOS[repo][models.NEWER][weights or file]

    _assert_saved_facts(machine, client_key, engine, repo, file, path)

    assert gateway_status(name, "/v1/models") == "401"
    assert gateway_status(name, "/v1/models", "sk-wrong-key") == "401"
    assert gateway_status(name, "/v1/models", key) == "200"
    assert gateway_status(name, "/health", key) == "404"

    code, out, err = risu("stop", *host)
    assert code == 0, out + err
    _assert_answer(out, "本腳本管理的服務已停止；模型、設定與金鑰均保留。")
    assert shows_no_key(out + err, *secrets), out + err
    assert not listening_ports(name) & {ENGINE_PORT, GATEWAY_PORT}

    code, out, err = risu("key", *host)
    assert (code, out.strip()) == (0, key), err
