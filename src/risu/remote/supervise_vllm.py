"""vLLM 的監管程序，隨服務一直執行，所以不依賴任何檔案。

manager.py 以 `python3 -I -c <本檔內容> <工作程序的寬限秒數> <vllm 指令…>` 啟動它。
"""
import contextlib
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def process_children(pid):
    children = set()
    for file in Path(f'/proc/{pid}/task').glob('*/children'):
        with contextlib.suppress(FileNotFoundError, ProcessLookupError):
            children.update(int(number) for number in file.read_text().split())
    return children


def supervise_vllm(cmd, grace):
    # A stable, session-local parent owns vLLM even when workers change process
    # titles, or an engine crash reparents a GPU worker after its launcher exits.
    import ctypes
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError('無法建立 vLLM 工作程序監管。')
    stopping = False
    def terminate(signum, frame):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGINT, terminate)
    server = subprocess.Popen(cmd)
    while not stopping and server.poll() is None:
        time.sleep(.1)
    # Reap all adopted children, including workers that started a new session.
    deadline = time.monotonic() + grace
    signalled = set()
    while True:
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            return server.returncode or 0
        for child in process_children(os.getpid()):
            sig = signal.SIGKILL if time.monotonic() >= deadline else signal.SIGTERM
            if (child, sig) not in signalled:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(child, sig)
                signalled.add((child, sig))
        time.sleep(.1)


if __name__ == '__main__':
    sys.exit(supervise_vllm(sys.argv[2:], int(sys.argv[1])))
