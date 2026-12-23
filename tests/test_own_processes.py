"""RISU 只把自己啟動的程序當成自己的服務：真的 risu、sshd 與 Caddy，引擎是替身。"""

import shlex

import pytest

from probes import (
    end_foreign, file_hashes, foreign_received, in_host, install, pids_named, send_signal, start_foreign,
    wait_until_gone,
)
from risu_cli import command_words, risu, ssh_options

_RECORD = "/workspace/student-llm/run/llama.json"

# 現有格式的紀錄：PID、參數與啟動時間是那個程序的；第三個參數加到啟動時間上。
_RECORD_OF = r"""
import json, sys
from pathlib import Path

process, record = Path("/proc", sys.argv[1]), Path(sys.argv[2])
start = (process / "stat").read_text().rpartition(") ")[2].split()[19]
cmd = [part.decode() for part in (process / "cmdline").read_bytes().split(b"\0") if part]
identity = {"start": str(int(start) + int(sys.argv[3])), "cmd": cmd}
record.write_text(json.dumps({"pid": int(sys.argv[1]), "identity": identity}, indent=2) + "\n")
"""

# 參數與環境都是空的程序：正在結束的程序在核心釋放它的記憶體後就是這個樣子。程式由 stdin 讀入。
_WITHOUT_ARGUMENTS = r"""
echo 'import time; time.sleep(600)' > /tmp/sleep.py
python3 -c 'import ctypes; none = (ctypes.c_char_p * 1)(None)
ctypes.CDLL(None).execve(b"/usr/bin/python3", none, none)' < /tmp/sleep.py >/dev/null 2>&1 &
while [ -n "$(tr -d '\0' < /proc/$!/cmdline)" ]; do sleep 0.1; done
echo $!
"""


def test_a_record_that_points_at_another_process_never_reaches_it(new_host, client_key):
    machine = new_host()
    name, host = machine.container, ssh_options(machine, client_key)

    def run(command: str, *options: str, expected: int = 0) -> str:
        code, out, err = risu(command, *host, *options)
        assert code == expected, (command, out + err)
        return out

    run("deploy", "--model-path", "/models/local.gguf")
    run("stop")
    # 不是 RISU 啟動的程序，參數裡有 RISU 的資料夾；收到 SIGTERM 會記下來，不結束。
    other = in_host(name, "sh", "-c", """
        bash -c 'trap "echo TERM >> /tmp/other.log" TERM; while :; do sleep 0.2; done' \\
            llama-server /workspace/student-llm/secrets/api-key.txt >/dev/null 2>&1 &
        echo $!
    """).decode().strip()

    def another_start_time() -> None:
        in_host(name, "python3", "-", other, _RECORD, "1", input=_RECORD_OF.encode())

    def damaged() -> None:
        in_host(name, "sh", "-c", 'cat > "$1"', "sh", _RECORD, input=f'{{"pid": {other}, "identity"'.encode())

    for write_record in (another_start_time, damaged):
        write_record()
        assert "llama: stopped" in run("status").splitlines()
        run("verify", expected=1)
        run("stop")
        # 紀錄還在：不必先清理就能啟動。
        run("restart")
        state = in_host(name, "sh", "-c", 'cat /tmp/other.log 2>/dev/null; kill -0 "$1" && echo alive', "sh", other)
        assert state == b"alive\n", (write_record.__name__, state)
        run("stop")

    # 紀錄的 PID 與啟動時間都相同、參數是空的：是同一個程序，還沒結束。
    ending = in_host(name, "sh", "-c", _WITHOUT_ARGUMENTS).decode().strip()
    in_host(name, "python3", "-", ending, _RECORD, "0", input=_RECORD_OF.encode())
    assert f"llama: running PID {ending}" in run("status").splitlines()
    in_host(name, "sh", "-c", 'kill -KILL "$1"; rm "$2"', "sh", ending, _RECORD)

    # 讀不到紀錄裡的程序：不能說它不是服務，紀錄與服務都不動。用讀環境與參數時失敗的 grep 造出這個情形。
    run("restart")
    services = pids_named(name, "llama-server"), pids_named(name, "caddy*")
    assert all(services), services
    install(name, "/usr/local/bin/grep", 'case "$*" in */cmdline*|*/environ*) exit 2 ;; esac\nexec /usr/bin/grep "$@"')
    code, out, err = risu("stop", *host)
    in_host(name, "rm", "/usr/local/bin/grep")
    assert code == 1 and "讀不到程序" in err, out + err
    assert "的狀態" in err, out + err
    assert (pids_named(name, "llama-server"), pids_named(name, "caddy*")) == services
    in_host(name, "test", "-s", _RECORD, "-a", "-s", "/workspace/student-llm/run/caddy.json")


_STOP_HINT = "這個部署的 Gateway 仍在執行，要停止它："
_NOT_SHOWN = "，這台主機沒有顯示是哪個程式。"


@pytest.mark.parametrize(
    "engine, model_path, app, options, marked",
    [
        # 標記不屬於任何家族：有 RISU_SERVICE 不代表是 RISU 啟動的。
        pytest.param(
            "basalt", "/models/local.basalt", "/workspace/basalt-llm", (), ("env", "RISU_SERVICE=other"),
            id="basalt",
        ),
        # 這個家族的標記，但在另一個 PID namespace 裡；unshare 自己不帶標記。
        pytest.param(
            "vllm", "/models/local-transformers", "/workspace/student-llm", ("--cap-add", "SYS_ADMIN"),
            ("unshare", "-p", "-f", "env", "RISU_SERVICE=classic"), id="vllm",
        ),
    ],
)
def test_a_foreign_process_on_a_port_is_named_and_left_alone(
    new_host, client_key, engine, model_path, app, options, marked
):
    machine = new_host(*options)
    name, host = machine.container, ssh_options(machine, client_key)
    # 引擎替身的程序名稱和引擎同名。
    process = engine
    chosen = ("--engine", engine)
    model = [*chosen, "--model-path", model_path]
    basalt = engine == "basalt"
    saved = f"{app}/{'risu.env' if basalt else 'config.json'}"
    # 首次 deploy 取得 v0.1.0 的鎖時會建立空的鎖檔。
    locks = [f"{app}/run/{lock}" for lock in (["setup.lock"] if basalt else ["setup.lock", "manager.lock"])]

    def services() -> tuple[list[int], list[int]]:
        return pids_named(name, process), pids_named(name, "caddy*")

    def run(command: str, *options: str) -> None:
        code, out, err = risu(command, *host, *options)
        assert code == 0, (command, out + err)

    def turned_away(port: int, holder: str, command: str, *options: str, stop=None, locks=()) -> None:
        """command 因為別的程式占住 port 而被拒絕：主機上的檔案、服務與那個程式都沒有被碰。

        holder 是訊息第一行在「占用」之後的部分；stop 是停止指令應有的選項，None 表示不該提到它。
        """
        left_out = ("/workspace/risu/operation.lock", *locks)
        before = file_hashes(name, *left_out), services()
        code, out, err = risu(command, *host, *options)
        assert (code, out) == (1, ""), (command, out, err)
        first, *hint, last = err.splitlines()
        assert first == f"Port {port} 被別的程式占用{holder}", err
        assert last == f"這次的 {command} 沒有執行，主機上沒有任何變更。", err
        if stop is None:
            assert not hint, err
        else:
            (line,) = hint
            assert line.startswith(_STOP_HINT), err
            program, *words = shlex.split(line.removeprefix(_STOP_HINT))
            assert (program, words) == ("risu", command_words(machine, client_key, "stop", *stop)), line
        assert (file_hashes(name, *left_out), services()) == before, command
        assert foreign_received(name, port) == [], command

    # 首次部署之前。
    foreign = start_foreign(name, 18080, *marked)
    turned_away(18080, f"：python3（PID {foreign}）。", "deploy", *model, locks=locks)
    in_host(name, "test", "!", "-e", saved)
    end_foreign(name, foreign)
    run("deploy", *model)

    # 引擎被強制結束，它的 port 被占住，自己的 Gateway 還在。
    engines = pids_named(name, process)
    assert engines
    if engine == "vllm":
        # 監管程序和它的子程序一起結束。
        read = "import json, sys; print(json.load(open(sys.argv[1]))['pid'])"
        engines.append(int(in_host(name, "python3", "-c", read, f"{app}/run/vllm.json")))
    for pid in engines:
        send_signal(name, pid, "KILL")
        wait_until_gone(name, pid)
    foreign = start_foreign(name, 18080, *marked)
    held = f"：python3（PID {foreign}）。"
    turned_away(18080, held, "deploy", *model, stop=chosen)
    turned_away(18080, held, "switch", *model, stop=chosen)
    turned_away(18080, held, "restart", stop=())
    turned_away(18080, held, "verify", stop=())

    # stop 不看 port 被誰占用。
    run("stop")
    assert not pids_named(name, "caddy*")
    in_host(name, "kill", "-0", str(foreign))
    assert foreign_received(name, 18080) == []
    end_foreign(name, foreign)

    # root 看不到其他使用者的程序開了什麼。
    start_foreign(name, 18081, user="student")
    turned_away(18081, _NOT_SHOWN, "restart")
