"""RISU 只把自己啟動的程序當成自己的服務：真的 risu、sshd 與 Caddy，引擎是替身。"""

from probes import in_host
from risu_cli import risu, ssh_options

_RECORD = "/workspace/student-llm/run/llama.json"

# 現有格式的紀錄：PID 與參數是那個程序的，只有啟動時間不同。
_OTHER_START_TIME = r"""
import json, sys
from pathlib import Path

process, record = Path("/proc", sys.argv[1]), Path(sys.argv[2])
start = (process / "stat").read_text().rpartition(") ")[2].split()[19]
cmd = [part.decode() for part in (process / "cmdline").read_bytes().split(b"\0") if part]
identity = {"start": str(int(start) + 1), "cmd": cmd}
record.write_text(json.dumps({"pid": int(sys.argv[1]), "identity": identity}, indent=2) + "\n")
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
        in_host(name, "python3", "-", other, _RECORD, input=_OTHER_START_TIME.encode())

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
