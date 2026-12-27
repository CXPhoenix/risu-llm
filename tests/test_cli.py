"""以子程序執行安裝後的 risu，對真正的 sshd 容器驗證輸出與 exit code。"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import closing
from importlib.resources import files
from pathlib import Path

import pytest

from probes import hold_lock, in_host, workspace_state
from risu_cli import (
    command_text, command_words, environment_with_risu, risu, risu_without_a_reader, ssh_options,
)
from risu.cli import _parser, _Stream
from stand_ins import models


def test_preflight_passes_on_a_host_that_meets_every_condition(host_b, client_key):
    code, out, _ = risu("preflight", *ssh_options(host_b, client_key))

    assert code == 0
    checks = [line for line in out.splitlines() if line.startswith("[")]
    assert len(checks) == 6
    assert all(line.startswith("[通過]") for line in checks)


def test_preflight_names_the_failed_checks_and_exits_1(host_a, client_key):
    code, out, _ = risu("preflight", *ssh_options(host_a, client_key))

    assert code == 1
    failed = [line.split("（")[0] for line in out.splitlines() if line.startswith("[未通過]")]
    assert failed == ["[未通過] gpu", "[未通過] llama-server"]


def test_preflight_leaves_no_file_on_the_remote_host(host_a, client_key):
    watched = ("/root", "/home", "/tmp", "/opt", "/usr", "/etc", "/workspace")

    def changed() -> set[str]:
        diff = subprocess.run(
            ["docker", "diff", host_a.container], capture_output=True, check=True
        ).stdout.decode()
        return {line for line in diff.splitlines() if line[2:].startswith(watched)}

    # 第一次 SSH 登入時系統自己會寫檔，先用不寫檔的 key 登入一次。
    risu("key", *ssh_options(host_a, client_key))
    before = changed()
    risu("preflight", *ssh_options(host_a, client_key))

    assert changed() == before


def test_unreachable_host_exits_2_and_says_it_is_a_connection_problem(client_key, tmp_path):
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("", encoding="utf-8")

    code, _, err = risu(
        "preflight", "root@127.0.0.1", "--port", "1", "--identity", str(client_key),
        "--known-hosts", str(known_hosts),
    )

    assert code == 2
    assert "連線失敗" in err


def test_missing_host_argument_exits_2():
    code, _, _ = risu("preflight")

    assert code == 2


def test_status_before_any_deployment_reports_it_and_exits_1(host_a, client_key):
    code, out, err = risu("status", *ssh_options(host_a, client_key))

    assert code == 1
    assert "尚未完成首次部署" in out + err


def test_deploy_passes_the_model_path_to_the_remote_script(fresh_host_b, client_key):
    code, out, err = risu(
        "deploy", *ssh_options(fresh_host_b, client_key), "--model-path", "/models/missing.gguf"
    )

    # 主機上沒有這個檔，部署腳本在檢查它時停下：
    # 這證明腳本與設定都已送達，而且它的失敗會成為 exit 1。
    assert code == 1
    assert "[ERROR] 讀不到模型 /models/missing.gguf；" in err, out + err
    assert "deploy 沒有完成" in err


def test_deploy_rejects_both_model_sources_before_connecting(client_key):
    code, _, err = risu(
        "deploy", "root@127.0.0.1", "--port", "1", "--model-path", "/m.gguf",
        "--repo", "owner/repo", "--file", "m.gguf",
    )

    assert code == 2
    assert "只能擇一" in err


def test_key_before_any_deployment_exits_1(host_a, client_key):
    code, out, err = risu("key", *ssh_options(host_a, client_key))

    assert code == 1
    assert out == ""
    assert "尚未完成首次部署" in err


def test_a_login_without_root_is_told_so_before_the_search_for_a_deployment(host_a, client_key):
    options = ssh_options(host_a, client_key)
    options[0] = "student@127.0.0.1"

    # 主機上沒有 Deployment；訊息仍先說明要用 root。
    for command in ("status", "key"):
        code, out, err = risu(command, *options)

        assert code == 1, out + err
        assert "root" in err and "尚未完成首次部署" not in out + err, out + err


def test_preflight_for_basalt_checks_its_own_requirements(host_b, client_key):
    code, out, _ = risu("preflight", *ssh_options(host_b, client_key), "--engine", "basalt")

    assert code == 0
    checked = [line.split("（")[0] for line in out.splitlines() if line.startswith("[")]
    assert checked == [
        "[通過] os",
        "[通過] arch",
        "[通過] root",
        "[通過] gpu",
        "[通過] curl",
        "[通過] python3",
    ]


def test_switch_without_a_model_is_rejected_before_connecting():
    code, _, err = risu("switch", "root@127.0.0.1", "--port", "1")

    assert code == 2
    assert "switch 需要" in err


@pytest.mark.parametrize("command", ["deploy", "switch"])
@pytest.mark.parametrize("source", [[], ["--model-path", "/models/m.gguf"]], ids=["revision-only", "model-path"])
def test_a_revision_without_a_repository_is_rejected_before_connecting(command, source):
    code, _, err = risu(command, "root@127.0.0.1", "--port", "1", *source, "--revision", "main")

    assert code == 2
    assert err.splitlines() == ["參數錯誤：--revision 必須與 --repo 一起給"]


def test_an_api_key_given_as_the_model_name_is_rejected_before_connecting():
    key = "sk-risu-" + "0123456789abcdef" * 4

    code, out, err = risu(
        "switch", "root@127.0.0.1", "--port", "1", "--model-path", "/models/m.gguf", "--name", f" {key} "
    )

    assert code == 2
    assert "--name" in err and "連線失敗" not in err, err
    assert key not in out + err


_TOKEN = "hf_madeup_operator"


@pytest.mark.parametrize("command", ["deploy", "switch"])
@pytest.mark.parametrize(
    ("option", "options"),
    [
        ("--model-path", ["--model-path", f"/models/{_TOKEN}.gguf"]),
        ("--repo", ["--repo", f"owner/{_TOKEN}", "--file", "m.gguf"]),
        ("--file", ["--repo", "owner/repo", "--file", f"{_TOKEN}.gguf"]),
        ("--revision", ["--repo", "owner/repo", "--file", "m.gguf", "--revision", _TOKEN]),
        ("--name", ["--model-path", "/models/m.gguf", "--name", f"at-{_TOKEN}"]),
    ],
    ids=["model-path", "repo", "file", "revision", "name"],
)
def test_a_value_holding_the_hugging_face_token_is_rejected_before_connecting(command, option, options):
    # 貼上的 token 常帶空白與換行。
    code, out, err = risu(command, "root@127.0.0.1", "--port", "1", *options, env={"HF_TOKEN": f" {_TOKEN}\n"})

    assert code == 2
    assert err.splitlines() == [f"參數錯誤：{option} 的值看起來含有 Hugging Face token"], err
    assert _TOKEN not in out + err


@pytest.mark.parametrize("option", ["--context", "--parallel", "--engine"])
def test_a_rejected_value_holding_the_hugging_face_token_is_not_shown(option):
    given = (option, f"at-{_TOKEN}")
    code, out, err = risu("deploy", "root@127.0.0.1", "--port", "1", *given, env={"HF_TOKEN": f" {_TOKEN}\n"})

    assert (code, out) == (2, "")
    assert option in err and "at-[REDACTED]" in err and _TOKEN not in err, err


@pytest.mark.parametrize("command", ["deploy", "switch"])
@pytest.mark.parametrize("inside", [" ", "\x7f"], ids=["blank", "control character"])
def test_a_token_that_cannot_be_used_is_rejected_before_connecting(command, inside):
    env = {"HF_TOKEN": f" hf_madeup{inside}operator\n"}
    download = ("--repo", "owner/repo", "--file", "m.gguf")
    code, out, err = risu(command, "root@127.0.0.1", "--port", "1", *download, env=env)

    assert (code, out) == (2, "")
    assert err.splitlines() == ["參數錯誤：環境變數 HF_TOKEN 中間有空白或控制字元，請重新設定"], err

    # 不下載模型時用不到 token：照常連線。
    code, out, err = risu(command, "root@127.0.0.1", "--port", "1", "--model-path", "/models/m.gguf", env=env)
    assert "連線失敗" in err and "HF_TOKEN" not in err, out + err


def test_vllm_does_not_accept_a_file_name():
    code, _, err = risu(
        "deploy", "root@127.0.0.1", "--port", "1", "--engine", "vllm",
        "--repo", "owner/repo", "--file", "x.safetensors",
    )

    assert code == 2
    assert "不接受 --file" in err


def test_vllm_deploy_reaches_the_script_which_reports_vllm_missing(fresh_host_b, client_key):
    # 模型目錄先通過檢查，才輪到推論引擎。
    for name, content in models.LOCAL.items():
        if name.startswith("local-transformers/"):
            write = 'mkdir -p "${1%/*}" && cat > "$1"'
            in_host(fresh_host_b.container, "sh", "-c", write, "sh", f"/models/{name}", input=content)
    model = ("--engine", "vllm", "--model-path", "/models/local-transformers")
    code, out, err = risu("deploy", *ssh_options(fresh_host_b, client_key), *model)

    assert code == 1
    assert "[ERROR] 找不到 vllm。" in err, out + err


def _assert_output_could_not_be_written(machine, client_key, code: int, err: str) -> None:
    """指令因為輸出寫不出去而中斷：和按下 Ctrl+C 一樣請 Operator 查看狀態，不說成連線的問題。"""
    assert code == 2, err
    follow = command_text(["risu", *command_words(machine, client_key, "status")])
    assert "無法寫出輸出，指令已中斷。" in err and f"查看進度：{follow}" in err, err
    for wrong in ("無法連到", "連線", "Traceback", "Exception ignored"):
        assert wrong not in err, err


def test_remote_output_that_cannot_be_written_is_not_a_connection_problem(fresh_host_b, client_key):
    container, lock = fresh_host_b.container, "/workspace/risu/operation.lock"
    # 有人持有操作的鎖時，status 在腳本執行途中把這件事寫到 stdout。
    in_host(container, "mkdir", "-p", "/workspace/risu")
    hold_lock(container, lock)

    code, err = risu_without_a_reader("status", *ssh_options(fresh_host_b, client_key))

    _assert_output_could_not_be_written(fresh_host_b, client_key, code, err)


@pytest.mark.parametrize("command", [
    # 結果在腳本結束後才印出，留在緩衝區裡。
    ["preflight"],
    # 連線建立之後印出，指令還在執行。
    ["tunnel", "--local-port", "0"],
], ids=["preflight", "tunnel"])
def test_own_output_that_cannot_be_written_ends_without_a_traceback(host_b, client_key, command):
    code, err = risu_without_a_reader(*command, *ssh_options(host_b, client_key))

    _assert_output_could_not_be_written(host_b, client_key, code, err)


# 第三方腳本取得當下的雜湊（LF 行尾）。寫死在這裡，紀錄的兩欄一起改也會被發現。
_AS_OBTAINED = {
    "deploy_student_llama.sh": "49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd",
    # 原本內嵌在上面那支腳本裡，所以記同一個雜湊。
    "manager.py": "49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd",
    "nginx_audit.py": "49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd",
    "supervise_vllm.py": "49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd",
    "prepare_linux_server.sh": "6fb8820e382949316f2b0fde9d549d8c7f5244ea56c49a5c170ed6809a6c98b8",
}


def _record_rows() -> list[list[str]]:
    """SOURCES.md 的表格列：檔名、來源與其他欄位。"""
    record = files("risu").joinpath("remote", "SOURCES.md").read_text("utf-8")
    return [
        [cell.strip().strip("`") for cell in line.split("|")[1:-1]]
        for line in record.splitlines()
        if line.startswith("| `")
    ]


def test_the_record_lists_exactly_the_shipped_remote_scripts():
    shipped = {path.name for path in files("risu").joinpath("remote").iterdir() if path.name.endswith((".sh", ".py"))}

    assert {name for name, *_ in _record_rows()} == shipped


def test_every_third_party_script_is_recorded_as_obtained_and_as_shipped():
    remote = files("risu").joinpath("remote")
    rows = _record_rows()
    # 來源是網址的那幾列就是第三方腳本。
    third_party = {name: hashes for name, source, _, *hashes in rows if "://" in source}

    assert set(third_party) == set(_AS_OBTAINED)
    for name, hashes in third_party.items():
        shipped = remote.joinpath(name).read_bytes().replace(b"\r\n", b"\n")
        assert hashes == [_AS_OBTAINED[name], hashlib.sha256(shipped).hexdigest()], name


def _paste(command: str, *, shell: str) -> tuple[int, str, list[str]]:
    """在 shell 執行一行指令；回傳 exit status、stdout 與 stderr 的各行。"""
    run = {
        "powershell": ["powershell", "-NoProfile", "-Command", f"{command}; exit $LASTEXITCODE"],
        "cmd": command,
        "sh": ["sh", "-c", command],
    }[shell]
    done = subprocess.run(
        run, shell=shell == "cmd", env=environment_with_risu(), stdin=subprocess.DEVNULL,
        capture_output=True, timeout=120,
    )
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace").splitlines()


def test_the_commands_in_messages_can_be_pasted_into_a_shell(fresh_host_b, client_key, tmp_path, capsys):
    container = fresh_host_b.container
    options = ssh_options(fresh_host_b, client_key)
    windows = sys.platform == "win32"

    # 空的主機。/workspace 先建好，才比對得出被拒絕的指令沒有留下別的東西。
    in_host(container, "mkdir", "-p", "/workspace")
    before = workspace_state(container)
    for command, chosen in (
        ("switch", ["--model-path", "/models/x.gguf"]), ("restart", []), ("verify", []), ("key", []),
    ):
        code, out, err = risu(command, *options, *chosen)
        assert (code, out) == (1, ""), (command, out, err)
        assert "尚未完成首次部署。請先執行 risu deploy。" in err.splitlines(), (command, err)
    assert workspace_state(container) == before

    # 有設定而沒有 Key 檔：key 的訊息給出 restart 指令。
    write = 'mkdir -p "${1%/*}" && cat > "$1"'
    saved = b'{"name": "class-llm", "path": "/models/local.gguf"}\n'
    in_host(container, "sh", "-c", write, "sh", "/workspace/student-llm/config.json", input=saved)

    # 第一種情形要只含安全字元的路徑；暫存資料夾不是的話另外建一個。
    plain = command_text([tmp_path.as_posix()]) == tmp_path.as_posix()
    with tempfile.TemporaryDirectory(dir=tmp_path if plain else os.environ.get("PUBLIC", "/tmp")) as folder:
        base = Path(folder)
        known_hosts = base / "known_hosts"
        shutil.copy(fresh_host_b.known_hosts, known_hosts)

        def key_with(folder_name: str) -> tuple[Path, list[str]]:
            """以放在 folder_name 裡的私鑰執行 risu key；回傳私鑰路徑與訊息裡 Key 檔那一行之後的各行。"""
            identity = base / folder_name / "client"
            identity.parent.mkdir()
            shutil.copy(client_key, identity)
            code, out, err = risu(
                "key", "root@127.0.0.1", "--port", str(fresh_host_b.port),
                "--identity", str(identity), "--known-hosts", str(known_hosts),
            )
            assert (code, out) == (1, ""), err
            first, *rest = err.splitlines()
            assert first == "API Key 檔不存在或內容不能用：/workspace/student-llm/secrets/api-key.txt", err
            return identity, rest

        note = ["在 cmd.exe 執行時，把單引號換成雙引號。"] if windows else []
        # (資料夾, 指令裡的值要不要引號)
        for folder_name, quoted in (("plain", False), ("金鑰 資料夾", True), ("a,b", True)):
            identity, rest = key_with(folder_name)
            words = [
                "risu", "restart", "root@127.0.0.1", "-p", str(fresh_host_b.port),
                "-i", identity.as_posix(), "--known-hosts", known_hosts.as_posix(),
            ]
            expected = command_text(words)
            assert ("'" in expected) == quoted, expected
            assert rest == [f"執行：{expected}", *(note if quoted else [])], (folder_name, rest)

            # 貼到 shell 換成 key 執行，得到一樣的訊息：連線選項都完整傳到。
            pasted = expected.replace("risu restart", "risu key", 1)
            runs = [("sh", pasted)]
            if windows:
                runs = [("powershell", pasted), ("cmd", pasted.replace("'", '"'))]
            message = ["API Key 檔不存在或內容不能用：/workspace/student-llm/secrets/api-key.txt", *rest]
            for shell, command in runs:
                assert _paste(command, shell=shell) == (1, "", message), (folder_name, shell, command)

        # 直引號與彎引號。
        for folder_name in ("it's", "it\u2019s"):
            _, rest = key_with(folder_name)
            assert rest == ["執行：對同一台主機、用同樣的連線選項執行 risu 的 restart"], (folder_name, rest)

        # deploy 被拒絕時給的 switch 指令，Operator 的路徑含空白與中文。risu 換成印出參數的程式，看 shell 傳了什麼。
        probe = base / "argv.py"
        probe.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
        model = "/models/課堂 模型/新 模型.gguf"
        deploy = _parser().parse_args(["deploy", *options, "--model-path", model, "--context", "4096"])
        capsys.readouterr()
        with closing(_Stream(deploy)) as stream:
            for fact in (
                "difference\tcontext\t8192\t4096", "different\tintact\tintact\tstopped",
            ):
                stream("stdout", f"RISU-FACT\t{fact}\n")
        prefix = "執行這個變更："
        command = next(
            line for line in capsys.readouterr().err.splitlines() if line.startswith(prefix)
        ).removeprefix(prefix)
        pasted = command.replace("risu", f"python {probe.as_posix()}", 1)
        runs = [("sh", pasted)]
        if windows:
            runs = [("powershell", pasted), ("cmd", pasted.replace("'", '"'))]
        words = command_words(
            fresh_host_b, client_key, "switch", "--engine", "llama.cpp", "--model-path", model, "--context", "4096"
        )
        for shell, line in runs:
            status, printed, errors = _paste(line, shell=shell)
            assert (status, errors) == (0, []) and json.loads(printed) == words, (shell, line, printed, errors)
