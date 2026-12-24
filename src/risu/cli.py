"""risu 指令列介面。"""

import argparse
import os
import re
import sys
from contextlib import closing
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
from typing import NoReturn

from risu import deploy
from risu.preflight import ProtocolError, run_preflight
from risu.terminal import TextCleaner, clean_text, clean_value
from risu.transport import (
    AuthError,
    ConnectError,
    ConnectionLost,
    HostKeyError,
    LocalSetupError,
    OutputError,
    SshTransport,
)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_UNAVAILABLE = 2

_LABELS = {
    "os": "作業系統",
    "arch": "CPU 架構",
    "root": "root 權限",
    "gpu": "NVIDIA GPU",
    "python3": "Python 3",
    "llama-server": "llama-server",
    "vllm": "vLLM",
    "curl": "curl",
    "glibc": "glibc 版本",
}
_COMMON_CHECKS = ("os", "arch", "root", "gpu")
# 各推論引擎在共同條件之外還需要的檢查。Basalt 本體與 Caddy 由 deploy 下載，不在此列；
# glibc 太舊時 deploy 會改用私有的 glibc，所以它不是必要條件。
_ENGINE_CHECKS = {
    "llama.cpp": ("python3", "llama-server"),
    "vllm": ("python3", "vllm"),
    "basalt": ("curl", "python3"),
}


_FAMILIES = {"classic": "llama.cpp／vLLM", "basalt": "Basalt"}
_MISSING = {"flock": "這台主機缺少 flock（套件 util-linux）", "lock": "這台主機的 /workspace 不支援檔案鎖"}
_SETTINGS = {"engine": "引擎", "model": "模型", "name": "名稱", "context": "context", "parallel": "parallel"}
# 貼到 shell 不需要引號的值。
_PLAIN = re.compile(r"[A-Za-z0-9._/:@+=-]+")
# 直的與彎的引號；PowerShell 把彎引號也當成引號。
_QUOTES = re.compile("['\"\u2018-\u201f]")


def _version() -> str:
    try:
        return version("remote-inference-setup")
    except PackageNotFoundError:
        return "unknown"


def _add_host_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("host", help="[user@]host，或 ~/.ssh/config 裡的主機別名")
    parser.add_argument("-p", "--port", type=int, help="SSH 連接埠")
    parser.add_argument("-i", "--identity", help="SSH 私鑰檔（不可有密碼保護；有的話請用 ssh-agent）")
    parser.add_argument("--known-hosts", help="known_hosts 檔（預設 ~/.ssh/known_hosts）")


class _Parser(argparse.ArgumentParser):
    """錯誤訊息會印出給錯的值；貼錯欄位的 Hugging Face token 不顯示。子指令沿用同一個類別。"""

    def error(self, message: str) -> NoReturn:
        super().error(deploy.hide_token(message, os.environ.get("HF_TOKEN")))


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="risu",
        description="RISU：經 SSH 在遠端主機上建立與維運 inference service。",
    )
    parser.add_argument("--version", action="version", version=f"risu {_version()}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="<指令>")

    preflight = commands.add_parser("preflight", help="檢查遠端主機是否符合部署條件（唯讀）")
    _add_host_options(preflight)
    preflight.add_argument(
        "--engine", choices=deploy.ENGINES, default="llama.cpp", help="要部署的推論引擎（預設 llama.cpp）"
    )

    prepare = commands.add_parser(
        "prepare", help="在遠端主機上安裝 llama-server 或 vLLM（主機沒有它們時用）"
    )
    _add_host_options(prepare)
    prepare.add_argument(
        "--engine", choices=("llama.cpp", "vllm"), default="llama.cpp", help="要安裝哪一個（預設 llama.cpp）"
    )
    prepare.add_argument(
        "--from-source",
        action="store_true",
        help="改成從原始碼建置（需要主機已有 nvcc，約十幾分鐘）；預設下載官方預先編譯版",
    )

    for name, text in (("deploy", "部署模型並啟動服務"), ("switch", "更換模型或設定（一定要指定模型）")):
        sub = commands.add_parser(name, help=text)
        _add_host_options(sub)
        sub.add_argument(
            "--engine", choices=deploy.ENGINES, default="llama.cpp", help="推論引擎（預設 llama.cpp）"
        )
        sub.add_argument(
            "--model-path",
            help="遠端主機上已下載的模型絕對路徑：llama.cpp 為 .gguf 檔，basalt 為 .basalt 檔，vllm 為模型目錄",
        )
        sub.add_argument("--repo", help="Hugging Face 倉庫（owner/repo）")
        sub.add_argument("--file", help="倉庫內的檔名（llama.cpp 的 .gguf、basalt 的 .basalt；vllm 不用）")
        sub.add_argument(
            "--revision", help="Hugging Face 的 branch、tag 或 commit（預設 main；倉庫與檔案相同時沿用已保存的）"
        )
        sub.add_argument("--name", help="API 的模型名稱（首次部署預設 class-llm，之後沿用已保存的）")
        sub.add_argument("--context", type=int, help="總 context tokens（首次部署預設 8192，之後沿用已保存的）")
        sub.add_argument("--parallel", type=int, help="平行推論槽位（首次部署預設 2，之後沿用已保存的；basalt 不用）")

    for name, text in (
        ("status", "顯示服務狀態"),
        ("verify", "在遠端主機上以 API Key 實際送出一次請求"),
        ("restart", "重新啟動服務"),
        ("stop", "停止服務（保留模型、設定與金鑰）"),
        ("key", "顯示 API Key"),
    ):
        sub = commands.add_parser(name, help=text)
        _add_host_options(sub)
        sub.add_argument(
            "--engine", choices=deploy.ENGINES, help="要操作哪一種部署（預設自動判斷）"
        )

    tunnel = commands.add_parser("tunnel", help="開 SSH tunnel，讓本機能連到遠端的 API")
    _add_host_options(tunnel)
    tunnel.add_argument("--local-port", type=int, default=18081, help="本機連接埠（預設 18081）")
    tunnel.add_argument("--remote-port", type=int, default=18081, help="遠端 Gateway 連接埠（預設 18081）")
    return parser


def _transport(args: argparse.Namespace) -> SshTransport:
    username, _, host = args.host.rpartition("@")
    return SshTransport(
        host,
        port=args.port,
        username=username or None,
        identity=args.identity,
        known_hosts=args.known_hosts,
    )


def _command(
    args: argparse.Namespace, name: str, engine: str | None = None, *options: str, host: tuple[str, ...] = ()
) -> str:
    """訊息裡可以直接貼上的 risu 指令：同一組連線參數，engine 有值時加 --engine，再接 host 與 options。

    指令要排在那一行的最後。有值含引號時不組指令，改用一句話說明要執行什麼。
    host 是主機給的選項與值；有不是安全字元的也一樣改用說明。
    """
    plain = all(map(_PLAIN.fullmatch, host))
    chosen = [*(["--engine", engine] if engine else []), *map(clean_value, host), *options]
    words = [args.host]
    for flag, value in (("-p", args.port), ("-i", args.identity), ("--known-hosts", args.known_hosts)):
        if value is not None:
            # Windows 的路徑改用斜線；PowerShell 與 cmd.exe 都認得。
            if sys.platform == "win32" and flag != "-p":
                value = value.replace("\\", "/")
            words += [flag, str(value)]
    words += chosen
    if not plain or any(_QUOTES.search(word) for word in words):
        said = f"對同一台主機、用同樣的連線選項執行 risu 的 {name}"
        return f"{said}，加上 {' '.join(chosen)}" if chosen else said
    text = " ".join(["risu", name, *(word if _PLAIN.fullmatch(word) else f"'{word}'" for word in words)])
    if sys.platform == "win32" and "'" in text:
        text += "\n在 cmd.exe 執行時，把單引號換成雙引號。"
    return text


def _other_deployment(family: str) -> str:
    """family 沒有 Deployment 而另一個家族有時多出的那一行。"""
    option = "--engine basalt。" if family == "classic" else "--engine llama.cpp（vLLM 亦可）。"
    return f"\n這台主機有另一種部署，要操作它請加 {option}"


def _given(args: argparse.Namespace, *names: str) -> list[str]:
    """Operator 給了值的那幾個選項，寫成指令裡的字詞。"""
    return [
        word
        for name in names
        if (value := getattr(args, name)) is not None
        for word in (f"--{name.replace('_', '-')}", str(value))
    ]


def _switch_command(
    args: argparse.Namespace, engine: str, options: list[str], host: tuple[str, ...] = ()
) -> str:
    """`risu switch` 指令；有值不能放進指令時是文字說明。host 是主機給的已保存模型。"""
    return _command(args, "switch", engine, *options, host=host)


def _reload_steps(
    args: argparse.Namespace,
    engine: str,
    model: str,
    executable: str,
    running: bool,
    options: list[str],
    host: tuple[str, ...],
    same_path: bool,
    verb: str = "重新載入模型",
) -> list[str]:
    """保存的模型與執行檔的狀態說明，要先做的 prepare 與 stop，最後一行一定是 switch 指令。

    model 是 intact、changed、moved 或 missing，executable 是 intact 或 missing；options 是 Operator 的選項，
    host 是主機給的已保存模型；same_path 表示指令用的是已保存的那個路徑。
    """
    lines = []
    # 指令要用的正是讀不到的那個檔：檔案恢復之前不能照做。
    restore_first = model == "missing" and same_path
    if restore_first:
        lines.append("從已保存的路徑讀不到模型檔。請先讓檔案恢復，再執行一次同樣的指令，照那時的說明做。")
        if running:
            lines.append("檔案恢復之前不要停止服務，否則啟動不回來。")
        lines.append("檔案找不回來時，用 risu switch 重新指定模型（--model-path 或 --repo）。")
    elif model == "missing":
        lines.append("讀不到已保存的模型檔，switch 會重新下載它。" if host else "讀不到已保存的模型檔。")
        if running:
            lines.append("停止服務之後，要等 switch 完成才有服務，原本的模型啟動不回來。")
    elif model != "intact":
        said = {
            "changed": "已保存的模型檔，大小或修改時間和載入時不同。",
            "moved": "已保存的模型路徑現在通到別的位置。",
        }[model]
        lines.append(said + ("switch 會載入這個路徑現在的檔案。" if same_path else ""))
    if executable == "missing":
        gone = "已保存的推論引擎程式不在或不能執行，switch 會使用現在安裝的那一個"
        if engine == "basalt":
            lines.append(f"{gone}，沒有安裝時會下載官方版。")
        else:
            lines += [f"{gone}。", f"沒有安裝的話先執行：{_command(args, 'prepare', engine)}"]
    if running and (model, executable) != ("intact", "intact"):
        stop = "檔案恢復後仍說模型檔變了時，才停止服務" if restore_first else "先停止服務"
        lines.append(f"{stop}：{_command(args, 'stop', engine)}")
    if restore_first:
        verb = f"檔案恢復後，{verb}"
    lines.append(f"{verb}：{_switch_command(args, engine, options, host=host)}")
    return lines


def _different(
    args: argparse.Namespace, fact: deploy.Different, differences: list[deploy.Difference]
) -> str:
    """這次要求的和已保存的對不上時的說明，最後是讓變更生效的 switch 指令。"""
    lines = ["這次要求的設定和已保存的相同，但要啟動推論引擎，而它需要的檔案和載入時不同，或不在。"]
    if differences:
        lines = ["這次要求的設定和已保存的不同："]
    lines += [
        f"  {_SETTINGS[item.setting]}：已保存 {clean_value(item.saved)}；這次要求 {clean_value(item.requested)}"
        for item in differences
    ]
    saved = next((item.saved for item in differences if item.setting == "engine"), None)
    if saved is not None and not (args.model_path or args.repo):
        lines.append(
            f"要沿用已保存的部署，加上 --engine {clean_value(saved)} 再執行一次；"
            f"要換成 {args.engine}，請用 --model-path 或 --repo 指定它的模型。"
        )
        return "\n".join(lines)
    # 下面的 switch 指令會用 --model-path 指向已保存的那個路徑。
    same_path = fact.options[:1] == ("--model-path",) or any(
        item.setting == "model" and item.saved == item.requested for item in differences
    )
    changed = {item.setting for item in differences}
    options = [] if fact.options else _given(args, "model_path", "repo", "file", "revision")
    options += _given(args, *(name for name in ("name", "context", "parallel") if name in changed))
    verb = "執行這個變更" if differences else "重新載入模型"
    lines += _reload_steps(
        args, args.engine, fact.model, fact.executable, fact.running, options, fact.options, same_path, verb
    )
    # 指令裡不可放 API Key。
    if any("[REDACTED]" in item.requested for item in differences):
        lines[-1] = (
            "這次要求的值含有 API Key，所以不顯示指令。"
            "要執行這個變更，請對同一台主機、用同樣的連線選項執行 risu switch，加上這次 deploy 的選項。"
        )
    return "\n".join(lines)


def _report_fact(
    args: argparse.Namespace, fact: deploy.Fact, results: list[deploy.Difference] | None = None
) -> None:
    """status 把事實當作回報的一部分；其他指令說明自己被拒絕。"""
    command = args.command
    # status 的拒絕和其他指令一樣寫到 stderr。
    on_stderr = (deploy.NoDeployment, deploy.EngineNeeded, deploy.Unreadable)
    stream = sys.stderr if isinstance(fact, on_stderr) else sys.stdout
    if isinstance(fact, deploy.EngineNeeded):
        report = refusal = "這台主機同時有兩種部署，請加上 --engine 指定要操作哪一個。"
    elif isinstance(fact, deploy.NoModel):
        first = f"{_FAMILIES[fact.family]} 尚未完成首次部署" if fact.other else "這台主機還沒有部署"
        refusal = f"{first}，首次 deploy 要指定模型：--model-path，或 --repo（llama.cpp 與 basalt 另加 --file）。"
        if fact.other:
            refusal += _other_deployment(fact.family)
        report = refusal
    elif isinstance(fact, deploy.Different):
        report = refusal = _different(args, fact, results or [])
    elif isinstance(fact, deploy.OtherRunning):
        engine = "basalt" if fact.family == "basalt" else "llama.cpp"
        refusal = f"{_FAMILIES[fact.family]} 的服務正在這台主機上執行。先停止它：{_command(args, 'stop', engine)}"
        report = refusal
    elif isinstance(fact, deploy.PortTaken):
        refusal = f"Port {fact.port} 被別的程式占用，這台主機沒有顯示是哪個程式。"
        if fact.pid is not None:
            refusal = f"Port {fact.port} 被別的程式占用：{clean_value(fact.program)}（PID {fact.pid}）。"
        if fact.gateway:
            refusal += f"\n這個部署的 Gateway 仍在執行，要停止它：{_command(args, 'stop', args.engine)}"
        report = refusal
    elif isinstance(fact, deploy.Unreadable):
        refusal = (
            f"讀不到已保存的設定：{fact.path}\n"
            "剛改過它的話，改回原來的內容即可。\n"
            "否則把這個檔案移到別處，再重新執行首次 deploy；要再給一次 --engine、模型與原本的選項。"
            "那次 deploy 會先停止這種部署還在執行的舊引擎與 Gateway。"
        )
        report = refusal
    elif isinstance(fact, deploy.NoDeployment):
        refusal = "尚未完成首次部署。請先執行 risu deploy。"
        if fact.other or fact.leftover:
            refusal = f"{_FAMILIES[fact.family]} 尚未完成首次部署。"
        if fact.leftover:
            engine = "basalt" if fact.family == "basalt" else "llama.cpp"
            refusal += f"\n這種部署還有 RISU 啟動的服務在執行。停止它們：{_command(args, 'stop', engine)}"
        if fact.other:
            refusal += _other_deployment(fact.family)
        report = refusal
    elif isinstance(fact, deploy.Missing):
        report = f"無法判斷是否有操作進行中：{_MISSING[fact.what]}。"
        refusal = f"{_MISSING[fact.what]}，無法確保一次只有一個操作。"
    else:
        when = "開始時間不明"
        if fact.started is not None:
            when = f"開始時間 {datetime.fromtimestamp(fact.started):%Y-%m-%d %H:%M:%S}"
        if fact.operation == "prepare":
            # prepare 不算一次操作。
            report, refusal = "正在安裝推論引擎（risu prepare）", "risu prepare 正在這台主機上安裝推論引擎"
            if fact.packages:
                report = "正在安裝系統套件，要等它做完（risu prepare）"
                refusal = "risu prepare 正在這台主機上安裝系統套件，要等它做完"
        else:
            who = "另一個 risu 指令"
            if fact.operation is not None:
                family = clean_value(_FAMILIES.get(fact.family, fact.family))
                name = "RISU v0.1.0 的操作" if fact.operation == "v0.1.0" else f"risu {clean_value(fact.operation)}"
                who = f"{name}（{family}）"
            report, refusal = f"操作進行中：{who.removeprefix('risu ')}", f"{who}正在這台主機上執行"
        report, refusal = f"{report}，{when}", f"{refusal}，{when}。"
    if command == "status":
        print(report, file=stream, flush=True)
    else:
        print(f"{refusal}\n這次的 {command} 沒有執行，主機上沒有任何變更。", file=sys.stderr, flush=True)


class _Stream:
    """即時轉印遠端輸出，並記住是否被拒絕。

    只說明原因的事實收在 results，之後有拒絕就和它一起印。

    stdout 逐行處理，腳本回報事實的行才不會原樣印出。
    """

    def __init__(self, args: argparse.Namespace) -> None:
        self.refused = False
        self.results: list[deploy.Difference] = []
        self._args = args
        self._line = ""  # stdout 還沒收到換行的部分
        self._cleaners = {"stdout": TextCleaner(), "stderr": TextCleaner()}

    def __call__(self, name: str, text: str) -> None:
        if name == "stderr":
            self._print(name, text)
            return
        *lines, self._line = (self._line + text).split("\n")
        for line in lines:
            self._stdout(line + "\n")

    def close(self) -> None:
        """處理 stdout 最後沒有換行的部分：沒有收到換行的行不解讀成事實。"""
        rest, self._line = self._line, ""
        if rest:
            self._print("stdout", rest)

    def _stdout(self, line: str) -> None:
        before, fact = deploy.parse_fact(line)
        if fact is None:
            self._print("stdout", line)
            return
        # 換行讓清理器結束標記之前沒有收尾的跳脫序列。
        before = self._cleaners["stdout"].clean(before + "\n")
        if before.strip():
            sys.stdout.write(before)
        if isinstance(fact, deploy.Difference):
            self.results.append(fact)
            return
        self.refused = self._args.command != "status"
        _report_fact(self._args, fact, self.results)

    def _print(self, name: str, text: str) -> None:
        target = sys.stderr if name == "stderr" else sys.stdout
        target.write(self._cleaners[name].clean(text))
        target.flush()


def _preflight(args: argparse.Namespace) -> int:
    report = run_preflight(_transport(args))
    required = _COMMON_CHECKS + _ENGINE_CHECKS[args.engine]
    found = {check.id: check for check in report.checks}
    passed = True
    for check_id in required:
        check = found.get(check_id)
        label = _LABELS.get(check_id, check_id)
        if check is None:
            raise ProtocolError(f"遠端腳本沒有回報 {check_id}")
        passed = passed and check.passed
        marker = "通過" if check.passed else "未通過"
        print(f"[{marker}] {check.id}（{label}）：{clean_value(check.detail)}")
    if passed:
        print(f"這台主機符合以 {args.engine} 部署的條件。")
        return EXIT_OK
    print(f"這台主機還不符合以 {args.engine} 部署的條件，請先處理標示「未通過」的項目。")
    return EXIT_FAILED


def _deploy(args: argparse.Namespace) -> int:
    try:
        settings = deploy.model_settings(
            engine=args.engine,
            model_path=args.model_path,
            repo=args.repo,
            file=args.file,
            revision=args.revision,
            name=args.name,
            context=args.context,
            parallel=args.parallel,
            hf_token=os.environ.get("HF_TOKEN") or None,
        )
    except ValueError as error:
        print(f"參數錯誤：{error}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    if args.command == "switch" and not (args.model_path or args.repo):
        print("參數錯誤：switch 需要 --model-path，或 --repo（llama.cpp 與 basalt 另加 --file）", file=sys.stderr)
        return EXIT_UNAVAILABLE
    with closing(_Stream(args)) as stream:
        result = deploy.run_action(_transport(args), args.command, settings, stream, args.engine)
    if stream.refused:
        return EXIT_FAILED
    if result.exit_status != 0:
        print(f"\n{args.command} 沒有完成（遠端腳本以 {result.exit_status} 結束）。", file=sys.stderr)
        return EXIT_FAILED
    print(
        f"\n完成。要顯示 API Key：{_command(args, 'key', args.engine)}"
        f"\n在自己的電腦使用：{_command(args, 'tunnel')}"
        "\nBase URL 為 http://127.0.0.1:18081/v1"
    )
    return EXIT_OK


def _prepare(args: argparse.Namespace) -> int:
    with closing(_Stream(args)) as stream:
        result = deploy.run_prepare(_transport(args), stream, args.from_source, args.engine)
    if stream.refused:
        return EXIT_FAILED
    if result.exit_status != 0:
        print(f"\nprepare 沒有完成（遠端腳本以 {result.exit_status} 結束）。", file=sys.stderr)
        return EXIT_FAILED
    print(f"\n完成。接著執行：{_command(args, 'preflight', args.engine)}")
    return EXIT_OK


def _action(args: argparse.Namespace) -> int:
    with closing(_Stream(args)) as stream:
        result = deploy.run_action(_transport(args), args.command, None, stream, args.engine)
    if result.exit_status != 0:
        return EXIT_FAILED
    if args.command == "restart":
        print(f"\n要顯示 API Key：{_command(args, 'key', args.engine)}")
    return EXIT_OK


def _key(args: argparse.Namespace) -> int:
    try:
        result = deploy.read_key(_transport(args), args.engine)
    except deploy.KeyFileError as error:
        path = clean_value(error.path)
        if error.unreadable:
            print(f"讀不到 API Key 檔：{path}", file=sys.stderr)
        else:
            print(f"API Key 檔不存在或內容不能用：{path}\n執行：{_command(args, 'restart', args.engine)}", file=sys.stderr)
        return EXIT_FAILED
    sys.stderr.write(clean_text(result.stderr))
    if result.exit_status != 0:
        # 被拒絕時腳本在 stdout 回報事實。
        for line in result.stdout.splitlines():
            _, fact = deploy.parse_fact(line)
            # difference 只是拒絕的一部分，單獨出現時沒有要印的東西。
            if fact and not isinstance(fact, deploy.Difference):
                _report_fact(args, fact)
        return EXIT_FAILED
    sys.stdout.write(clean_text(result.stdout))
    return EXIT_OK


def _tunnel(args: argparse.Namespace) -> int:
    def ready(port: int) -> None:
        print(f"Tunnel 已開啟：http://127.0.0.1:{port}/v1 → 遠端 127.0.0.1:{args.remote_port}")
        print("保持這個視窗開著；按 Ctrl+C 結束。", flush=True)

    try:
        _transport(args).forward_local_port(args.local_port, args.remote_port, ready)
    except KeyboardInterrupt:
        print("\nTunnel 已關閉。")
    return EXIT_OK


_HANDLERS = {
    "preflight": _preflight,
    "prepare": _prepare,
    "deploy": _deploy,
    "switch": _deploy,
    "status": _action,
    "verify": _action,
    "restart": _action,
    "stop": _action,
    "key": _key,
    "tunnel": _tunnel,
}


def _interrupted(args: argparse.Namespace, what: str) -> None:
    if args.command == "prepare":
        source = ["--from-source"] if args.from_source else []
        follow = f"安裝可能沒有完成。請等一分鐘，再執行一次：{_command(args, 'prepare', args.engine, *source)}"
    else:
        # preflight 的 --engine 是要檢查的條件，不是主機上的部署；tunnel 沒有這個選項。
        engine = None if args.command in ("preflight", "tunnel") else args.engine
        follow = f"遠端的工作可能仍在進行。查看進度：{_command(args, 'status', engine)}"
    print(f"\n{what}。{follow}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    try:
        code = _HANDLERS[args.command](args)
        # 在這裡寫出緩衝區的輸出，寫不出去時由下面處理。
        # 用 print：啟動時沒有 stdout 的指令照常結束。
        print(end="", flush=True)
        return code
    except HostKeyError as error:
        print(
            f"host key 無法驗證：{clean_value(str(error))}\n"
            "請先用 ssh 連線一次（有連接埠時是 ssh -p 連接埠 使用者@主機）並確認主機指紋，再重新執行。",
            file=sys.stderr,
        )
    except AuthError as error:
        print(
            f"認證失敗：遠端主機不接受這組登入憑證（{clean_value(str(error))}）\n"
            "RISU 只用 SSH 金鑰登入；有密碼保護的金鑰請先加入 ssh-agent。",
            file=sys.stderr,
        )
    except LocalSetupError as error:
        print(
            f"本機 SSH 設定無法使用：{clean_value(str(error))}\n"
            "若私鑰有密碼保護，請先用 ssh-add 加入 ssh-agent，並拿掉 --identity。",
            file=sys.stderr,
        )
    except ConnectError as error:
        if args.command == "prepare" and isinstance(error, ConnectionLost):
            _interrupted(args, f"連線中斷（{clean_value(str(error))}）")
        else:
            print(f"連線失敗：無法連到遠端主機（{clean_value(str(error))}）", file=sys.stderr)
    except ProtocolError as error:
        print(f"輸出格式錯誤：遠端腳本的輸出無法解讀（{clean_text(str(error))}）", file=sys.stderr)
    except KeyboardInterrupt:
        _interrupted(args, "已中斷")
    except (OutputError, OSError) as error:
        # 帶檔名的 OSError 不是寫輸出時發生的。
        if getattr(error, "filename", None):
            raise
        # 留在緩衝區的輸出改丟棄，Python 結束時的 flush 才不會再失敗。
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        _interrupted(args, "無法寫出輸出，指令已中斷")
    return EXIT_UNAVAILABLE


if __name__ == "__main__":
    sys.exit(main())
