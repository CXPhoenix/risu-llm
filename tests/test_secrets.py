"""Key 與 Hugging Face token 只到得了該拿到它們的地方：真的 risu、sshd 與 Caddy，引擎是替身。"""

import hashlib
import time
from pathlib import PurePosixPath

import pytest

from exec_record import recording_execs, snapshot
from probes import clear_behaviour, clock, events, files_holding, in_host, set_behaviour, wait_for_download
from risu.transport import SshTransport
from risu_cli import risu, start_risu, ssh_options
from stand_ins import models


_CLASSIC_KEY_FILE = "/workspace/student-llm/secrets/api-key.txt"
_LLAMA_KEY_COPY = "/workspace/student-llm/secrets/engine-api-key.txt"
_CLASSIC_GATEWAY_FILE = "/workspace/student-llm/caddy/Caddyfile"
_VLLM_KEY_FILE = "/workspace/student-llm/secrets/vllm-backend.key"
# 沒有人聽的 port：走 proxy 或被 connect-to 帶走的請求都會失敗。
_NOWHERE = "127.0.0.1:9"
_PROXY_VARIABLES = {
    name: f"http://{_NOWHERE}"
    for name in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
}
_CURLRC = f'proxy = "http://{_NOWHERE}"\nconnect-to = "::{_NOWHERE}"\n'


def _divert_requests(machine, client_key) -> None:
    """寫好 ~/.curlrc，並確認只有直連的請求到得了 loopback（用執行中的下載站）。"""
    in_host(machine.container, "sh", "-c", "cat > /root/.curlrc", input=_CURLRC.encode())
    transport = SshTransport(
        "127.0.0.1", port=machine.port, username="root",
        identity=client_key, known_hosts=machine.known_hosts,
    )
    # 依序：直連、只靠環境變數、不用 proxy 但讀 ~/.curlrc。
    result = transport.run_script(
        "url=http://127.0.0.1:8099/\n"
        "curl -q --noproxy '*' -s -o /dev/null $url; echo $?\n"
        "curl -q -s -o /dev/null $url; echo $?\n"
        "curl --noproxy '*' -s -o /dev/null $url; echo $?\n"
    )
    assert result.stdout == "0\n7\n7\n", result.stdout


def _wait_for_chat(container: str, stand_in: str, since: float) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if any(e["event"] == "chat" and e["time"] > since for e in events(container, stand_in)):
            return
        time.sleep(0.2)
    raise AssertionError("驗證請求沒有到達引擎")


def _verify_with_a_held_reply(container: str, stand_in: str, host: list[str]):
    """在引擎扣住回覆時看一次所有程序，回傳那一刻的快照。"""
    set_behaviour(container, "reply-delay", "5")
    since = clock(container)
    verify = start_risu("verify", *host)
    try:
        _wait_for_chat(container, stand_in, since)
        during = snapshot(container)
        clear_behaviour(container, "reply-delay")
        code, out, err = verify.wait()
    finally:
        verify.kill()
    assert code == 0, out + err
    return during


def _check_key_files(container: str, keys: list[str], expected) -> None:
    """含 Key 的檔案都只有 root 能讀寫。"""
    found = files_holding(container, keys)
    assert set(expected) <= set(found), found
    assert set(found.values()) == {("600", "0")}, found


def _arguments_holding(processes, secrets) -> list[tuple[str, int]]:
    """任何一個參數含有秘密的程序：只回報程式名稱與參數位置，不帶出秘密。"""
    return [
        (PurePosixPath(process.args[0]).name, position)
        for process in processes
        for position, argument in enumerate(process.args)
        if any(secret in argument for secret in secrets)
    ]


def _seen(processes, program: str, *parts: str) -> bool:
    """有沒有一個程序的第一個參數以 program 結尾，而且每個 part 都出現在某個參數裡。"""
    return any(
        process.args[0].endswith(program)
        and all(any(part in argument for argument in process.args) for part in parts)
        for process in processes
    )


def _engine_processes(services):
    """services 裡引擎本身的程序。"""
    return [service for service in services if service[0].startswith("engines/")]


# 引擎、事件紀錄的名稱、主機上的本機模型，以及一定要看到的程序。
_ENGINES = [
    pytest.param(
        "llama.cpp", "llama-server", "/models/local.gguf",
        [("engines/llama-server", "--model"), ("caddy-2.11.9", "run")],
        [],
        [_CLASSIC_KEY_FILE, _LLAMA_KEY_COPY, _CLASSIC_GATEWAY_FILE],
        id="llama.cpp",
    ),
    pytest.param(
        "vllm", "vllm", "/models/local-transformers",
        # supervisor 與它啟動的 vllm serve 是兩個程序。
        [("python3", "def supervise_vllm("), ("engines/vllm", "serve"), ("caddy-2.11.9", "run")],
        [],
        [_CLASSIC_KEY_FILE, _CLASSIC_GATEWAY_FILE, _VLLM_KEY_FILE],
        id="vllm",
    ),
    pytest.param(
        "basalt", "basalt", "/models/local.basalt",
        [("engines/basalt", "serve"), ("caddy-2.11.9", "run")],
        [("curl", "/v1/chat/completions")],
        [f"/workspace/basalt-llm/{name}" for name in (
            "secrets/api-key.txt", "secrets/engine-api-key.txt", "caddy/Caddyfile",
        )],
        id="basalt",
    ),
]


@pytest.mark.parametrize("engine, stand_in, model_path, services, requests, key_files", _ENGINES)
def test_keys_reach_only_their_recipients(
    new_host, client_key, engine, stand_in, model_path, services, requests, key_files
):
    machine = new_host(
        "--cap-add", "SYS_PTRACE", environment={**_PROXY_VARIABLES, "RISU_LOAD_LIMIT_SECONDS": "20"}
    )
    name, host = machine.container, ssh_options(machine, client_key)
    model = ["--engine", engine, "--model-path", model_path]
    _divert_requests(machine, client_key)

    def run(command: str, *options: str) -> str:
        code, out, err = risu(command, *host, *options)
        assert code == 0, out + err
        return out

    with recording_execs(machine, client_key) as recording:
        run("deploy", *model)
        run("preflight", "--engine", engine)
        during = _verify_with_a_held_reply(name, stand_in, host)
        run("status")
        key = run("key").strip()
        keys = [key]
        if engine == "vllm":
            keys.append(in_host(name, "cat", _VLLM_KEY_FILE).decode().strip())
        run("switch", *model, "--name", "other-name")
        run("restart")
        _check_key_files(name, keys, key_files)
        running = snapshot(name)
        run("stop")
        execs = recording.finish()

    assert all(keys) and len(set(keys)) == len(keys)
    processes = execs + during + running
    family = "basalt" if engine == "basalt" else "classic"
    for service in services:
        assert _seen(running, *service), service
        # 引擎、vLLM 的監管程序與 Gateway 都帶自己家族的標記。
        marks = [p.environment.get("RISU_SERVICE") for p in running if _seen([p], *service)]
        assert set(marks) == {family}, (service, marks)
        # vLLM 改自己標題的程序靠 SPT_NOENV 保留環境。
        if engine == "vllm" and not service[0].startswith("caddy"):
            assert {p.environment.get("SPT_NOENV") for p in running if _seen([p], *service)} == {"1"}, service
    # 回覆被扣住時的快照看得到引擎，以及正在送驗證請求的程序。
    for seen in (*_engine_processes(services), *requests):
        assert _seen(during, *seen), seen
    assert not _arguments_holding(processes, keys)


_TOKEN = "hf_madeup_operator"
# 中間有空白的在送出請求之前就拒絕；另一個由下載站拒絕。
_BLANK_INSIDE, _UNKNOWN = "hf_madeup another", "hf_madeup_unknown"


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# 下載的程序。classic 的完整參數與動作都要相符，可以在環境裡有 token；Basalt 的經 stdin 拿。
_CLASSIC_DOWNLOADER = ("/workspace/student-llm/hf-venv/bin/python", "/dev/stdin")


def _is_download(engine: str, args: tuple[str, ...]) -> bool:
    if len(args) < 3:
        return False
    if engine != "basalt":
        return args[:-1] == _CLASSIC_DOWNLOADER and args[-1] in ("deploy", "switch")
    # uv 工具環境裡的 python（不是 uv），執行的是 hub_download.py。多出參數的也算，參數的檢查才看得到它。
    return (
        len(args) >= 4 and args[0].rpartition("/")[2].startswith("python") and args[1:3] == ("-I", "-c")
        and args[3].startswith("exec(compile(") and args[3].endswith("'hub_download.py', 'exec'))")
    )


def _may_hold_a_token(engine: str, args: tuple[str, ...]) -> bool:
    return engine != "basalt" and _is_download(engine, args)


def _holding(processes, token: str):
    return [p for p in processes if any(token in value for value in p.environment.values())]


_CLASSIC_INSTALLS = [("python3", "-m", "venv"), ("hf-venv/bin/python", "-m", "pip", "install")]

# 引擎、倉庫、檔名，以及一定要看到的安裝與檢查步驟和服務。
_DOWNLOADS = [
    pytest.param(
        "llama.cpp", "risu-test/llama", "model.gguf",
        [*_CLASSIC_INSTALLS, ("engines/llama-server", "--help")],
        [("engines/llama-server", "--model"), ("caddy-2.11.9", "run")],
        id="llama.cpp",
    ),
    pytest.param(
        "vllm", "risu-test/vllm", None,
        [*_CLASSIC_INSTALLS, ("engines/vllm", "--help")],
        [("python3", "def supervise_vllm("), ("engines/vllm", "serve"), ("caddy-2.11.9", "run")],
        id="vllm",
    ),
    pytest.param(
        "basalt", "risu-test/basalt", "model.basalt",
        [("uv", "sync"), ("engines/basalt", "doctor"), ("uv", "tool", "run")],
        [("engines/basalt", "serve"), ("caddy-2.11.9", "run")],
        id="basalt",
    ),
]


@pytest.mark.parametrize("engine, repo, file, checks, services", _DOWNLOADS)
def test_the_token_reaches_only_the_download_step(
    new_host, client_key, engine, repo, file, checks, services
):
    # 主機的 shell 會印出它讀到的每一行；Operator 的 token 仍不出現在輸出裡。
    machine = new_host("--cap-add", "SYS_PTRACE", environment={"SHELLOPTS": "verbose"})
    name, host = machine.container, ssh_options(machine, client_key)
    set_behaviour(name, "private", _digest(_TOKEN))
    # 下載站在它的回應裡帶上收到的 token。
    set_behaviour(name, "repeat-token")
    source = ["--engine", engine, "--repo", repo] + (["--file", file] if file else [])
    # Operator 貼上的 token 常帶換行，夾在中間或在結尾。
    env = {"HF_TOKEN": "hf_madeup_\r\noperator\r\n"}
    outputs = []

    def run(command: str, *options: str, env=None, expected: int = 0) -> str:
        code, out, err = risu(command, *host, *options, env=env)
        outputs.append(out + err)
        assert code == expected, out + err
        return out + err

    with recording_execs(machine, client_key) as recording:
        assert "Received token: [REDACTED]" in run("deploy", *source, env={"HF_TOKEN": _UNKNOWN}, expected=1)
        since = clock(name)
        set_behaviour(name, "download-delay", "5")
        deploy = start_risu("deploy", *host, *source, env=env)
        try:
            wait_for_download(name, since, deploy)
            during = snapshot(name)
            clear_behaviour(name, "download-delay")
            code, out, err = deploy.wait()
        finally:
            deploy.kill()
        outputs.append(out + err)
        assert code == 0, out + err
        assert "Received token: [REDACTED]" in out + err, out + err
        switching = clock(name)
        run("switch", *source, "--revision", models.OLDER, env=env)
        run("restart")
        running = snapshot(name)
        run("stop")
        execs = recording.finish()

    # Operator 沒有給 token、主機自己的中間有空白：主機端拒絕，也不顯示它。
    _set_host_tokens(name, {"HF_TOKEN": _BLANK_INSIDE})
    assert "Hugging Face token 含有空白或控制字元，請重新設定。" in run("switch", *source, expected=1)
    _set_host_tokens(name, {})

    processes = execs + during + running
    tokens = [_TOKEN, _BLANK_INSIDE, _UNKNOWN]
    unexpected = {
        p.args for token in tokens for p in _holding(processes, token) if not _may_hold_a_token(engine, p.args)
    }
    assert not unexpected, unexpected

    # classic 下載的程序拿到去掉換行的值，名稱只有 HF_TOKEN；Basalt 的環境裡沒有，私人倉庫仍下載得到。
    downloads = [p for p in during if _is_download(engine, p.args)]
    assert downloads, [p.args for p in during]
    for download in downloads:
        assert download.environment.get("HF_TOKEN") == (None if engine == "basalt" else _TOKEN), download.args
        assert "HUGGING_FACE_HUB_TOKEN" not in download.environment, download.args
    if engine == "basalt":
        # 要求的 revision 經 stdin 交給下載的程序，不在它的參數裡。
        switched = [p for p in execs if p.time > switching and _is_download(engine, p.args)]
        assert switched and not _arguments_holding(switched, [models.OLDER])

    for step in checks:
        assert _seen(execs, *step), step
    for service in services:
        assert _seen(running, *service), service
    # 模型檔由轉址後的另一個 port 送出：它收不到 token。
    served = [e for e in events(name, "hub") if e["event"] == "content"]
    assert served and not any(e["authorization"] for e in served), served
    assert not _arguments_holding(processes, tokens)
    assert not [output for output in outputs if any(token in output for token in tokens)]
    assert not files_holding(name, tokens)


_HOST_TOKEN, _HOST_HUB_TOKEN = "hf_madeup_host", "hf_madeup_hub"
_BY_ENGINE = {case.values[0]: case.values[1:] for case in _DOWNLOADS}


def _started_before_risu_has_control(args: tuple[str, ...]) -> bool:
    """主機為 RISU 開的登入 shell 與收腳本的 shell。"""
    return args in (("bash", "-s"), ("bash", "-c", "bash -s"))


_ONLY_HUB = {"HUGGING_FACE_HUB_TOKEN": _HOST_HUB_TOKEN}
_BOTH = {"HF_TOKEN": _HOST_TOKEN, **_ONLY_HUB}

# 依序的每一段：Remote Host 自己的 token、指令、模型、Operator 給的 token、下載步驟應該拿到的那一個。
# 模型 local 是主機上的檔案，不下載；repo 是私人倉庫，older 是它的舊版。
_HOST_TOKENS = [
    pytest.param(
        "llama.cpp",
        [
            (_BOTH, "deploy", "local", None, None),
            (_BOTH, "switch", "repo", None, _HOST_TOKEN),
            (_ONLY_HUB, "switch", "older", None, _HOST_HUB_TOKEN),
        ],
        id="llama.cpp",
    ),
    pytest.param(
        "basalt",
        [
            (_BOTH, "deploy", "repo", _TOKEN, _TOKEN),
            (_ONLY_HUB, "switch", "older", None, _HOST_HUB_TOKEN),
        ],
        id="basalt",
    ),
]


def _set_host_tokens(container: str, variables: dict[str, str]) -> None:
    """換掉 /etc/environment 裡的 token 那幾行，其他行保留；秘密由 stdin 傳入。"""
    script = "sed -i '/^HF_TOKEN=/d;/^HUGGING_FACE_HUB_TOKEN=/d' /etc/environment && cat >> /etc/environment"
    lines = "".join(f"{key}={value}\n" for key, value in variables.items())
    in_host(container, "sh", "-c", script, input=lines.encode())


@pytest.mark.parametrize("engine, phases", _HOST_TOKENS)
def test_the_hosts_own_token_reaches_only_the_download_step(new_host, client_key, engine, phases):
    repo, file, checks, services = _BY_ENGINE[engine]
    # 主機匯出過和腳本變數同名的變數，token 的去向也不變。
    machine = new_host("--cap-add", "SYS_PTRACE", environment={**phases[0][0], "HUB_TOKEN": "unrelated"})
    name, host = machine.container, ssh_options(machine, client_key)
    source = ["--engine", engine, "--repo", repo] + (["--file", file] if file else [])
    options = {
        "local": ["--engine", engine, "--model-path", "/models/local.gguf"],
        "repo": source,
        "older": [*source, "--revision", models.OLDER],
    }
    tokens = list({
        token
        for host_tokens, _, _, operator_token, _ in phases
        for token in (*host_tokens.values(), operator_token)
        if token
    })
    outputs = []

    def run(command: str, *options: str, env=None) -> None:
        code, out, err = risu(command, *host, *options, env=env)
        outputs.append(out + err)
        assert code == 0, out + err

    with recording_execs(machine, client_key) as recording:
        run("preflight", "--engine", engine)
        # 每一段開始的時間，最後一個是全部結束的時間。
        marks = []
        for number, (host_tokens, command, model, operator_token, winner) in enumerate(phases):
            if number:
                _set_host_tokens(name, host_tokens)
            if winner:
                set_behaviour(name, "private", _digest(winner))
            marks.append(clock(name))
            run(command, *options[model], env={"HF_TOKEN": operator_token} if operator_token else None)
            if not number:
                running = snapshot(name)
        marks.append(clock(name))
        run("restart")
        run("key")
        if engine == "llama.cpp":
            # 容器裡沒有 vLLM 的套件，安裝不會成功；要看的是安裝步驟拿到什麼。
            outputs.append("".join(risu("prepare", *host, "--engine", "vllm")[1:]))
        run("stop")
        execs = recording.finish()

    processes = execs + running
    unexpected = {
        p.args
        for token in tokens
        for p in _holding(processes, token)
        if not _may_hold_a_token(engine, p.args) and not _started_before_risu_has_control(p.args)
    }
    assert not unexpected, unexpected

    for (_, command, model, _, winner), begun, ended in zip(phases, marks, marks[1:]):
        during = [p for p in execs if begun < p.time < ended]
        downloads = [p for p in during if _is_download(engine, p.args)]
        if winner is None:
            # 沒有東西要下載：RISU 啟動的程序都沒有 token。
            assert during and not downloads, [p.args for p in downloads]
            held = {p.args for token in tokens for p in _holding(during, token)}
            assert held and all(map(_started_before_risu_has_control, held)), held
            continue
        # 用的是哪一個 token，由只收 winner 的私人倉庫證明；Basalt 的不在環境裡。
        assert downloads, (command, model, [p.args for p in during])
        for download in downloads:
            expected = None if engine == "basalt" else winner
            assert download.environment.get("HF_TOKEN") == expected, (command, model, download.args)
            assert "HUGGING_FACE_HUB_TOKEN" not in download.environment, download.args
        if engine == "basalt" and model == "older":  # 只有這一段給了 --revision
            assert not _arguments_holding(downloads, [models.OLDER])

    for check in checks:
        assert _seen(execs, *check), check
    for service in services:
        assert _seen(running, *service), service
    if engine == "llama.cpp":
        assert _seen(execs, "uv", "pip", "install", "vllm=="), [p.args for p in execs]

    assert not _arguments_holding(processes, tokens)
    assert not [output for output in outputs if any(token in output for token in tokens)]
    # /etc/environment 是主機原本就放 token 的地方。
    assert set(files_holding(name, tokens)) == {"/etc/environment"}
