"""Deployment 的操作：把隨套件發行的部署腳本送到 Remote Host 執行。"""

import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from risu.preflight import DROP_HUB_TOKENS, ENV_PRELUDE, ProtocolError, remote_script
from risu.transport import CommandResult, OutputCallback, Transport

ENGINES = ("llama.cpp", "vllm", "basalt")
ACTIONS = ("deploy", "switch", "status", "verify", "restart", "stop")


@dataclass(frozen=True)
class _Stack:
    """一種部署方式：隨套件發行的腳本與它在 Remote Host 上保存狀態的地方。"""

    script: str
    # operation.sh 與訊息用的家族名稱。
    family: str
    key_file: str
    settings_file: str


# llama.cpp 與 vLLM 共用參考網站的腳本；Basalt 用 RISU 自己的腳本。三者的 Gateway 都是 Caddy。
_CLASSIC = _Stack(
    script="deploy_student_llama.sh",
    family="classic",
    key_file="/workspace/student-llm/secrets/api-key.txt",
    settings_file="/workspace/student-llm/config.json",
)
_BASALT = _Stack(
    script="deploy_basalt.sh",
    family="basalt",
    key_file="/workspace/basalt-llm/secrets/api-key.txt",
    settings_file="/workspace/basalt-llm/risu.env",
)


# 操作的鎖；組在每一段操作的文字裡，只放一次。
_OPERATION = "operation.sh"
# session 結束時跟著結束的步驟；組在 operation.sh 之後。
_SESSION = "session.sh"
# 辨認並結束自己啟動的服務程序；組在部署腳本之前。
_PROCESSES = "processes.sh"
# 決定操作哪一個家族，或拒絕；組在 processes.sh 之後。
_SETTINGS = "settings.sh"

# manager.py 匯入的模組；在 Remote Host 上沒有檔案，和它組在同一段文字裡。
_MODULES = ("hub_download", "limits", "nginx_audit", "supervise_vllm")


def runnable_script(name: str) -> str:
    """部署腳本與它用到的檔案組成的一段文字；存成檔案可以用 `bash <檔案> <動作>` 執行。"""
    family = _BASALT.family if name == _BASALT.script else _CLASSIC.family
    shared = [remote_script(_OPERATION), remote_script(_PROCESSES), remote_script(_SETTINGS)]
    return "\n".join([*shared, f"risu_select {family}", _script(name)])


def _script(name: str) -> str:
    """部署腳本與它用到的 Python；operation.sh、processes.sh 與 settings.sh 由呼叫端組在前面。"""
    script = remote_script(name)
    if name == _BASALT.script:
        # deploy_basalt.sh 只用下載模型的程式，以 python -c 執行。參數依主機的 locale 解碼，
        # 用 ascii() 寫成字串，程式裡的中文訊息才不受它影響。
        source = ascii(remote_script("hub_download.py"))
        variables = {"HUB_PROGRAM": f"exec(compile({source}, 'hub_download.py', 'exec'))"}
    else:
        # Python 3.8 讀不了 stdin 裡很長的非 ASCII 行，所以各檔內容用 ascii() 寫成字串。
        program = ["import sys, types"]
        for module in _MODULES:
            program += [
                f"module = sys.modules[{module!r}] = types.ModuleType({module!r})",
                f"module.SOURCE = {ascii(remote_script(module + '.py'))}",
                f"exec(compile(module.SOURCE, '{module}.py', 'exec'), module.__dict__)",
            ]
        # processes.sh 不是 Python：manager.py 只取它的文字，交給 bash 子程序執行。
        program += [
            "module = sys.modules['processes'] = types.ModuleType('processes')",
            f"module.SOURCE = {ascii(remote_script(_PROCESSES))}",
        ]
        program.append(f"exec(compile({ascii(remote_script('manager.py'))}, 'manager.py', 'exec'))")
        variables = {"LIMITS_PY": remote_script("limits.py"), "RISU_PYTHON": "\n".join(program) + "\n"}
    # 主機可能匯出過同名的變數；先移除，整段程式才不會進到每個子程序的環境。
    lines = [f"unset {' '.join(variables)}", *(f"{key}={shlex.quote(value)}" for key, value in variables.items())]
    return "\n".join([*lines, script])


def _stack(engine: str) -> _Stack:
    if engine not in ENGINES:
        raise ValueError(f"不支援的推論引擎：{engine}")
    return _BASALT if engine == "basalt" else _CLASSIC


def _trimmed(hf_token: str | None) -> str:
    """貼上的 token 常帶空白或換行：移除 CR、LF 與頭尾空白。之後是空的就當作沒有給。"""
    return (hf_token or "").replace("\r", "").replace("\n", "").strip()


def hide_token(text: str, hf_token: str | None) -> str:
    """把 text 裡的 token 換成 [REDACTED]。太短的 token 不找：一般的文字也會剛好含有它。"""
    token = _trimmed(hf_token)
    return text.replace(token, "[REDACTED]") if len(token) >= 8 else text


def model_settings(
    *,
    engine: str = "llama.cpp",
    model_path: str | None = None,
    repo: str | None = None,
    file: str | None = None,
    revision: str | None = None,
    name: str | None = None,
    context: int | None = None,
    parallel: int | None = None,
    hf_token: str | None = None,
) -> dict[str, str]:
    """把 Operator 的模型選項轉成部署腳本讀取的環境變數。

    兩種來源擇一：Remote Host 上已下載的模型（model_path），或 Hugging Face 上的 repo。
    llama.cpp 用單檔 GGUF，Basalt 用單檔 .basalt，兩者從 Hugging Face 下載時要給檔名；
    vLLM 用整個 Transformers 模型目錄，不給檔名。兩種來源都沒給時不含模型設定，
    腳本會沿用 Remote Host 上既有的設定。
    """
    _stack(engine)
    token = _trimmed(hf_token)
    # 貼錯欄位的 token 會被保存與顯示：連線之前拒絕。
    for value, option in (
        (model_path, "--model-path"), (repo, "--repo"), (file, "--file"), (revision, "--revision"), (name, "--name"),
    ):
        if value and hide_token(value, hf_token) != value:
            raise ValueError(f"{option} 的值看起來含有 Hugging Face token")
    needs_file = engine != "vllm"
    if model_path and (repo or file):
        raise ValueError("--model-path 與 --repo/--file 只能擇一")
    if file and not repo:
        raise ValueError("--file 必須與 --repo 一起給")
    if revision and not repo:
        raise ValueError("--revision 必須與 --repo 一起給")
    if repo and needs_file and not file:
        raise ValueError(f"{engine} 從 Hugging Face 下載時，--repo 必須與 --file 一起給")
    if repo and not needs_file and file:
        raise ValueError("vllm 下載整個模型倉庫，不接受 --file")
    extension = {"llama.cpp": ".gguf", "basalt": ".basalt"}.get(engine)
    for value, option in ((model_path, "--model-path"), (file, "--file")):
        if value and extension and not value.endswith(extension):
            raise ValueError(f"{engine} 的 {option} 必須是 {extension} 檔")
    if name and re.fullmatch(r"sk-[A-Za-z0-9_-]{32,}", name.strip()):
        raise ValueError("--name 是模型名稱，給的值看起來像 API Key")
    # v0.1.0 只支援 x86_64；參考腳本以這個變數核對 Remote Host 的架構。
    settings: dict[str, str] = {"EXPECTED_CPU_ARCH": "amd64"}
    if engine != "basalt":
        settings["INFERENCE_ENGINE"] = engine
    if model_path:
        if not model_path.startswith("/"):
            raise ValueError("--model-path 必須是 Remote Host 上的絕對路徑")
        settings |= {"MODEL_SOURCE": "local", "LOCAL_MODEL_PATH": model_path}
    elif repo:
        settings |= {"MODEL_SOURCE": "huggingface", "MODEL_REPO": repo}
        if file:
            settings["MODEL_FILE"] = file
        if revision:
            settings["HF_REVISION"] = revision
        if re.search(r"[\s\x00-\x1f\x7f-\x9f]", token):
            raise ValueError("環境變數 HF_TOKEN 中間有空白或控制字元，請重新設定")
        if token:
            settings["HF_TOKEN"] = token
    if name:
        settings["MODEL_NAME"] = name
    if context is not None:
        settings["CTX_SIZE"] = str(context)
    if parallel is not None:
        settings["PARALLEL"] = str(parallel)
    return settings


# 部署腳本讀成設定的變數。主機環境裡的同名變數不是這次要求的設定，執行之前移除。
_SETTING_VARIABLES = (
    "MODEL_SOURCE MODEL_REPO MODEL_FILE MODEL_NAME HF_REVISION LOCAL_MODEL_PATH VAULT_MODEL_PATH INFERENCE_ENGINE "
    "CTX_SIZE PARALLEL PUBLIC_PORT PRIVATE_PORT GATEWAY_KIND GATEWAY_BIND OPENAI_BASE_URL CLASS_LLM_BASE_URL "
    "N_GPU_LAYERS VLLM_KV_CACHE_GIB VLLM_GPU_MEMORY_UTILIZATION BODY_LIMIT_BYTES CONNECT_TIMEOUT_SECONDS "
    "RESPONSE_TIMEOUT_SECONDS SHUTDOWN_GRACE_SECONDS SPEC_MODE DRAFT_MODEL_PATH DRAFT_LENGTH MMPROJ_PATH"
)


# 不是 root 時讀不到 /workspace，不能據此判斷主機上有沒有 Deployment。
_REQUIRE_ROOT = "[[ $EUID -eq 0 ]] || { echo '請以 root 登入 Remote Host。' >&2; exit 1; }"


# 傳回 Key 檔的內容；不是一般檔案（不存在、指向不存在的 link、資料夾、FIFO）時不開啟它。
# 回應是 header、路徑、內容；header 之前可能有 login shell 印出的文字。
_KEY_HEADER = "RISU-KEY 1"
_READ_KEY = f"""
printf '{_KEY_HEADER}\\n%s\\n' "$key"
if [[ ! -f $key ]]; then exit 3; fi
cat -- "$key" 2>/dev/null || exit 4
"""
# 可用的 Key 檔內容。字元逐一列出範圍，只含 ASCII。
_USABLE_KEY = re.compile(r"[ \t\r\n]*([A-Za-z0-9_-]+)[ \t\r\n]*")


def run_action(
    transport: Transport,
    action: str,
    settings: Mapping[str, str] | None = None,
    on_output: OutputCallback | None = None,
    engine: str | None = None,
) -> CommandResult:
    """在 Remote Host 上以指定動作執行部署腳本。engine 為 None 時自動判斷。"""
    if action not in ACTIONS:
        raise ValueError(f"不支援的動作：{action}")
    lines = [ENV_PRELUDE, "set -euo pipefail", f"unset {_SETTING_VARIABLES}"]
    for key, value in (settings or {}).items():
        lines.append(f"export {key}={shlex.quote(value)}")
    if (settings or {}).get("MODEL_SOURCE") == "huggingface":
        # 要從 Hugging Face 下載模型時，token 是腳本的 shell 變數；腳本只把它交給下載的程序。
        lines.append("export -n HF_TOKEN HUGGING_FACE_HUB_TOKEN")
    else:
        lines.append(DROP_HUB_TOKENS)
    lines += [_REQUIRE_ROOT, f"set -- {action}", remote_script(_OPERATION), remote_script(_PROCESSES)]
    lines.append(remote_script(_SETTINGS))
    if engine:
        stack = _stack(engine)
        lines += [f"risu_select {stack.family}", _script(stack.script)]
    else:
        lines += [
            "risu_select ''",
            "if [[ $risu_kind == basalt ]]; then",
            _script(_BASALT.script),
            "else",
            _script(_CLASSIC.script),
            "fi",
        ]
    return transport.run_script("\n".join(lines) + "\n", on_output=on_output)


# 腳本回報事實的一行：標記、名稱、值，以 tab 分隔。
_FACT = "RISU-FACT\t"


@dataclass(frozen=True)
class Busy:
    """Remote Host 上另一個操作正在執行；讀不出是哪一個時前三個值都是 None。

    packages 表示它正在安裝系統套件。
    """

    operation: str | None = None
    family: str | None = None
    started: int | None = None
    packages: bool = False


@dataclass(frozen=True)
class Missing:
    """Remote Host 不能確保一次只有一個操作：what 是 flock（沒有這個指令）或 lock（檔案系統不支援）。"""

    what: str


@dataclass(frozen=True)
class PortTaken:
    """Deployment 要用的 port 被別的程式占用；主機沒有顯示是哪個程式時 pid 是 None、program 是空的。

    gateway 表示這個 Deployment 自己的 Gateway 仍在執行。
    """

    port: int
    pid: int | None
    program: str
    gateway: bool


@dataclass(frozen=True)
class NoDeployment:
    """要操作的家族在 Remote Host 上沒有 Deployment。

    other 表示另一個家族有；leftover 表示這個家族還有 RISU 啟動的服務在執行。
    """

    family: str
    other: bool
    leftover: bool


@dataclass(frozen=True)
class EngineNeeded:
    """Remote Host 上兩個家族都有狀態，而指令沒有指定要操作哪一個。"""


@dataclass(frozen=True)
class OtherRunning:
    """要啟動服務時，另一個家族 family 的服務正在 Remote Host 上執行。"""

    family: str


@dataclass(frozen=True)
class Unreadable:
    """要操作的家族有保存的設定，但讀不到；path 是它在 Remote Host 上的位置。"""

    path: str


@dataclass(frozen=True)
class NoModel:
    """family 在 Remote Host 上沒有 Deployment，而這次 deploy 沒有指定模型；other 表示另一個家族有。"""

    family: str
    other: bool


@dataclass(frozen=True)
class Difference:
    """這次要求的一項設定和已保存的不同。"""

    setting: str
    saved: str
    requested: str


@dataclass(frozen=True)
class Different:
    """deploy 或 restart 因為和已保存的部署對不上（要求不同，或保存的檔案不能用）而被拒絕；要求不同的項目由之前的 Difference 回報。

    model 是已保存的模型檔的狀態，executable 是已保存的推論引擎程式的狀態；
    running 表示服務正在執行，或無法判斷。options 是主機給的已保存模型，寫成 switch 的選項與值；
    模型是差異時沒有。
    """

    model: str
    executable: str
    running: bool
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Saved:
    """Remote Host 上已保存的設定；context 與 parallel 可能是空的。"""

    engine: str
    name: str
    model: str
    context: str
    parallel: str


@dataclass(frozen=True)
class Files:
    """保存的模型檔與推論引擎程式的狀態，與讓 switch 載入已保存模型的選項；意思同 Different。"""

    model: str
    executable: str
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Service:
    """name（engine 或 gateway）這個服務的狀態：listening、silent（有程序沒有監聽）或 stopped。"""

    name: str
    state: str
    port: int
    pids: tuple[str, ...]


@dataclass(frozen=True)
class Loaded:
    """執行中的推論引擎載入的模型；問不到的值是空的。"""

    name: str
    model: str
    context: str
    parallel: str


@dataclass(frozen=True)
class Check:
    """一項檢查的結果。when 是檢查時比對的設定：saved、requested 或 earlier；通過時沒有 reason。"""

    when: str
    item: str
    result: str
    reason: str = ""
    values: tuple[str, ...] = ()


@dataclass(frozen=True)
class Leftover:
    """family 沒有保存的設定，但 RISU 啟動的服務還在執行；other 表示另一個家族有部署。"""

    family: str
    other: bool


# 只回報狀況的事實：CLI 先收著，最後一起使用。
Result = Difference | Saved | Files | Service | Loaded | Check | Leftover


def conclude(results: Sequence[Result]) -> str | None:
    """status 的結論：依序第一個符合的。沒有回報保存的設定時是 None。"""
    if any(isinstance(item, Leftover) for item in results):
        return "leftover"
    if not any(isinstance(item, Saved) for item in results):
        return None
    process, model, key = (
        [check for check in results if isinstance(check, Check) and check.item == item]
        for item in ("process", "model", "key")
    )
    if not process:
        return "no-processes"
    stopped = {item.name for item in results if isinstance(item, Service) and item.state == "stopped"}
    if stopped == {"engine", "gateway"}:
        return "stopped"
    if any(check.result == "fail" for check in process):
        return "partly"
    if any(check.result == "no-answer" for check in model + key):
        return "no-answer"
    if any(check.result == "fail" for check in model):
        return "different"
    # 因為 Key 而問不到模型時不停在這裡：先看 Key 檢查。
    if not model or any(check.reason in ("http", "format", "not-asked") for check in model):
        return "unknown"
    if any(check.result in ("fail", "open") for check in key) or any(check.reason == "key-refused" for check in model):
        return "key-failed"
    if not key or any(check.result == "unknown" for check in key) or any(check.result != "pass" for check in model):
        return "unknown"
    return "running"


Fact = (
    Busy | Missing | PortTaken | NoDeployment | EngineNeeded | OtherRunning | Unreadable
    | NoModel | Different | Result
)


# different 最後的已保存模型：只接受完整的一組選項。
_SAVED_MODEL = ([], ["--model-path"], ["--repo", "--revision"], ["--repo", "--file", "--revision"])


def _saved_files(model: str, executable: str, options: list[str]) -> bool:
    """different 與 files 共用的部分：保存的模型與執行檔的狀態，和已保存模型的選項。"""
    names, given = options[0::2], options[1::2]
    if model not in ("missing", "moved", "changed", "intact") or executable not in ("missing", "intact"):
        return False
    return names in _SAVED_MODEL and len(names) == len(given) and all(given)


# check 的每一種原因與它後面的值的格式。
_NUMBER = "[0-9]{1,5}"
_SERVICE = "engine|gateway"
_ASKED = ("none|wrong", _NUMBER)
_CHECKS = {
    ("process", "fail", "stopped"): (_SERVICE,),
    ("process", "fail", "silent"): (_SERVICE, _NUMBER),
    ("process", "fail", "foreign"): (_NUMBER, "[0-9]{0,10}", ".*"),
    **{("model", "fail", setting): (".*", ".*") for setting in ("engine", "name", "path", "context", "parallel")},
    ("model", "no-answer", "timeout"): (),
    ("model", "no-answer", "busy"): (_NUMBER,),
    ("model", "unknown", "http"): (_NUMBER,),
    ("model", "unknown", "format"): (),
    ("model", "unknown", "key-refused"): (_NUMBER,),
    ("model", "unknown", "key-file"): (),
    ("model", "unknown", "internal-key"): ("missing|unusable|refused",),
    ("model", "unknown", "not-asked"): (),
    ("key", "open", "models"): _ASKED,
    ("key", "open", "chat"): _ASKED,
    ("key", "no-answer", "unconfirmed"): (),
    ("key", "no-answer", "timeout"): (),
    ("key", "no-answer", "busy"): (_NUMBER,),
    ("key", "fail", "engine"): (_NUMBER,),
    ("key", "fail", "valid"): (_NUMBER,),
    ("key", "fail", "outside"): (".*", _NUMBER),
    ("key", "fail", "key-file"): (".*",),
    ("key", "fail", "key-missing"): (".*",),
    ("key", "unknown", "not-asked"): (),
    ("reply", "fail", "empty"): (),
    ("reply", "fail", "reasoning"): (),
    ("reply", "fail", "format"): (),
    ("reply", "fail", "http"): (_NUMBER,),
    ("reply", "fail", "timeout"): (),
}


def _port(text: str) -> bool:
    return bool(re.fullmatch(_NUMBER, text)) and 1 <= int(text) <= 65535


def _check(values: list[str]) -> Check | None:
    """check 之後的值：哪一次、項目、結果，沒有通過時再加原因與它的值。"""
    if len(values) < 3 or values[0] not in ("saved", "requested", "earlier"):
        return None
    when, item, result, *rest = values
    if result == "pass":
        return Check(when, item, result) if item in ("process", "model", "key", "reply") and not rest else None
    shapes = _CHECKS.get((item, result, *rest[:1]))
    if shapes is None or len(rest) != len(shapes) + 1 or not all(map(re.fullmatch, shapes, rest[1:])):
        return None
    return Check(when, item, result, rest[0], tuple(rest[1:]))


def parse_fact(line: str) -> tuple[str, Fact | None]:
    """找出一行輸出裡的事實，回傳它之前的文字（login shell 可能先印出文字）與事實。

    不是認得的事實時回傳整行與 None。
    """
    before, marker, rest = line.rstrip("\r\n").partition(_FACT)
    values = rest.split("\t")
    # 安裝系統套件時多一個值。
    packages = len(values) == 5 and values[0] == "busy" and values[4] == "packages"
    if packages:
        values.pop()
    if marker and values == ["busy"]:
        return before, Busy()
    if marker and len(values) == 4 and values[0] == "busy" and re.fullmatch(r"[0-9]{1,10}", values[3]):
        return before, Busy(values[1], values[2], int(values[3]), packages)
    if marker and values in (["missing", "flock"], ["missing", "lock"]):
        return before, Missing(values[1])
    if marker and len(values) == 5 and values[0] == "port" and values[4] in ("", "gateway"):
        port, pid = values[1], values[2]
        if _port(port) and re.fullmatch(r"[0-9]{0,10}", pid):
            return before, PortTaken(int(port), int(pid) if pid else None, values[3], values[4] == "gateway")
    families = ([_CLASSIC.family], [_BASALT.family])
    extras = ([], ["other"], ["leftover"], ["other", "leftover"])
    if marker and values[0] == "no-deployment" and values[1:2] in families and values[2:] in extras:
        return before, NoDeployment(values[1], "other" in values[2:], "leftover" in values[2:])
    if marker and values[0] == "no-model" and values[1:2] in families and values[2:] in ([], ["other"]):
        return before, NoModel(values[1], "other" in values[2:])
    if marker and values[0] == "unreadable" and values[1:] in families:
        return before, Unreadable((_BASALT if values[1] == _BASALT.family else _CLASSIC).settings_file)
    if marker and values == ["engine-needed"]:
        return before, EngineNeeded()
    if marker and values[0] == "other-running" and values[1:] in families:
        return before, OtherRunning(values[1])
    if marker and len(values) == 4 and values[0] == "difference":
        if values[1] in ("engine", "model", "name", "context", "parallel"):
            return before, Difference(*values[1:])
    if marker and len(values) >= 4 and values[0] == "different":
        model, executable, service, *options = values[1:]
        if service in ("running", "stopped") and _saved_files(model, executable, options):
            return before, Different(model, executable, service == "running", tuple(options))
    if marker and len(values) >= 3 and values[0] == "files" and _saved_files(values[1], values[2], values[3:]):
        return before, Files(values[1], values[2], tuple(values[3:]))
    if marker and len(values) == 6 and values[0] == "saved" and values[1] in ENGINES:
        if all(re.fullmatch("[0-9]*", value) for value in values[4:]):
            return before, Saved(*values[1:])
    if marker and len(values) == 5 and values[0] == "service" and values[1] in ("engine", "gateway"):
        state, port, pids = values[2:]
        if state in ("listening", "silent", "stopped") and _port(port) and re.fullmatch("[0-9 ]*", pids):
            return before, Service(values[1], state, int(port), tuple(pids.split()))
    if marker and len(values) == 5 and values[0] == "loaded":
        return before, Loaded(*values[1:])
    if marker and values[0] == "leftover" and values[1:2] in families and values[2:] in ([], ["other"]):
        return before, Leftover(values[1], "other" in values[2:])
    if marker and values[0] == "check" and (check := _check(values[1:])):
        return before, check
    return line, None


class KeyFileError(Exception):
    """Key 檔讀不出可用的 API Key。訊息只有它在 Remote Host 上的路徑，不含內容。

    unreadable 為 True 表示讀取失敗；False 表示檔案不存在或內容不能用。
    """

    def __init__(self, path: str, *, unreadable: bool = False) -> None:
        super().__init__(path)
        self.path = path
        self.unreadable = unreadable


def read_key(transport: Transport, engine: str | None = None) -> CommandResult:
    """讀出 Deployment 的 API Key；它保存在 Remote Host，不在 Operator 的電腦。

    成功時 stdout 只有去掉前後空白的 Key 與一個換行。Key 檔不能用或讀不到時丟出 KeyFileError。
    """
    family = _stack(engine).family if engine else "''"
    lines = [DROP_HUB_TOKENS, _REQUIRE_ROOT, "set -- key"]
    lines += [remote_script(_OPERATION), remote_script(_PROCESSES), remote_script(_SETTINGS)]
    lines += [
        f"risu_select {family}",
        f"if [[ $risu_kind == basalt ]]; then key={shlex.quote(_BASALT.key_file)}; "
        f"else key={shlex.quote(_CLASSIC.key_file)}; fi",
        _READ_KEY,
    ]
    result = transport.run_script("\n".join(lines))
    if result.exit_status not in (0, 3, 4):
        return result
    _, header, answer = result.stdout.partition(f"{_KEY_HEADER}\n")
    if not header:
        raise ProtocolError("讀取 API Key 的回應中找不到 header")
    path, _, content = answer.partition("\n")
    if result.exit_status != 0:
        raise KeyFileError(path, unreadable=result.exit_status == 4)
    usable = _USABLE_KEY.fullmatch(content)
    if usable is None:
        raise KeyFileError(path)
    return replace(result, stdout=usable[1] + "\n")


def run_prepare(
    transport: Transport,
    on_output: OutputCallback | None = None,
    from_source: bool = False,
    engine: str = "llama.cpp",
) -> CommandResult:
    """在 Remote Host 上準備 llama-server，給沒有它的主機用。

    預設下載 llama.cpp 官方預先編譯的 CUDA 12.8 版，約一分鐘；from_source 改成從原始碼建置，
    需要主機已有 nvcc，約十幾分鐘。兩者都不安裝也不更動 NVIDIA 驅動。
    """
    if engine == "vllm":
        name = "prepare_vllm.sh"
    elif engine == "llama.cpp":
        name = "prepare_linux_server.sh" if from_source else "prepare_llama_prebuilt.sh"
    else:
        raise ValueError("prepare 只用於 llama.cpp 與 vllm；basalt 由 deploy 自行安裝")
    lines = [ENV_PRELUDE, "set -euo pipefail", "export EXPECTED_CPU_ARCH=amd64", DROP_HUB_TOKENS]
    # prepare 不分家族。安裝腳本不接受位置參數，所以執行它之前清掉；
    # 它的輸出都改到 stderr，stdout 只留給 operation.sh 回報事實。
    lines += [_REQUIRE_ROOT, "set -- prepare", remote_script(_OPERATION), "risu_family -"]
    script = remote_script(name)
    if name != "prepare_linux_server.sh":
        # 整支腳本在 session 結束時跟著結束；prepare_linux_server.sh 自己分段呼叫 while_connected。
        script = f"risu_prepare() {{\n{script}\n}}\nwhile_connected risu_prepare"
    lines += [remote_script(_SESSION), "set --", "exec >&2", script]
    return transport.run_script("\n".join(lines), on_output=on_output)
