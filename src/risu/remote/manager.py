"""Local teacher classroom lifecycle manager; no request rate limiting."""
import argparse
import atexit
import contextlib
import csv
import io
import fcntl
import hashlib
import json
import logging
import os
from http.client import HTTPException
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

# 只給這個程序自己下載模型用；先從環境取出，之後啟動的程序都拿不到。
HUB_TOKEN = os.environ.pop('HF_TOKEN', '').replace('\r', '').replace('\n', '').strip()

# 以下是 RISU 組在同一段文字裡的模組，Remote Host 上沒有它們的檔案。
import hub_download
import limits
import processes  # processes.sh 的文字
import supervise_vllm

CLASSROOM = False
APP = Path('/workspace/student-llm')
MODELS = Path('/workspace/models')
VAULT = Path('/vault')
KEY = APP / ('secrets/api-keys.txt' if CLASSROOM else 'secrets/api-key.txt')
ROSTER = APP / 'secrets/student-keys.csv'
KEYMAP = APP / 'secrets/nginx-key-map.conf'
ENGINE_KEY = APP / 'secrets/engine-api-key.txt'  # llama-server 讀的副本：去掉頭尾空白的 Key
# 可用的 Key 檔：一段英文字母、數字、- 或 _，前後只能有空白、tab、CR 或 LF。
USABLE_KEY = re.compile(rb'[ \t\r\n]*([A-Za-z0-9_-]+)[ \t\r\n]*')
HIDDEN = [HUB_TOKEN] if HUB_TOKEN else []  # 訊息裡遮蔽的值；啟動時加入現有的 API Key
CONFIG = APP / 'config.json'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # 不跟隨轉址，以第一個回應判斷


HTTP = build_opener(ProxyHandler({}), NoRedirect)  # localhost checks must not use a proxy
BACKEND, GATEWAY = 18080, 18081


def shown(message):
    """含有外部值的訊息：併成一行，遮蔽 API Key 與 token；控制字元由 CLI 清理。"""
    text = re.sub(r'[\t\r\n]', ' ', str(message))
    for secret in sorted(HIDDEN, key=len, reverse=True):  # 很短的 Key 先換會拆掉較長的
        text = text.replace(secret, '[REDACTED]')
    return re.sub(r'sk-[A-Za-z0-9_-]{32,}', '[REDACTED]', text)


def saved_word(item, value):
    """保存的 engine、context 或 parallel：這一項可能的值照原樣，很短的 Key 才不會蓋掉它；其他的遮蔽。"""
    usual = r'llama\.cpp|vllm' if item == 'engine' else '[0-9]{0,7}'  # context 與 parallel 的上限都在 7 位以內
    return value if re.fullmatch(usual, str(value)) else shown(value)


def error_text(exc):
    """例外要顯示的文字。"""
    if isinstance(exc, subprocess.TimeoutExpired):
        # 只印程式名稱與秒數：參數裡是整段腳本。
        return f'{Path(exc.cmd[0]).name} 在 {exc.timeout:.0f} 秒內沒有結束。'
    if isinstance(exc, HTTPError):
        return f'HTTP {exc.code}'
    return str(exc)


def say(message):
    print(shown(message), file=sys.stderr, flush=True)


def answer(message):
    """指令的答案寫到 stdout；進度、警告與其他訊息用 say。"""
    print(shown(message), flush=True)


def fact(name, *values):
    """回報給 CLI 的一行事實；每個值併成一行。這裡不遮蔽：很短的 Key 會蓋掉固定的字詞，外部的值在進來的地方經 shown()。"""
    print('\t'.join(['RISU-FACT', name, *(re.sub(r'[\t\r\n]', ' ', str(value)) for value in values)]), flush=True)


def write_json(path, data):
    # 暫存檔名帶 PID：同時寫同一個檔案的兩個程序互不干擾。
    temp = path.with_suffix(f'{path.suffix}.{os.getpid()}.tmp')
    # 中文照原樣寫，人看得懂；不是 UTF-8 的檔名寫成跳脫字，讀回相同。
    text = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
    temp.write_text(text, encoding='utf-8', errors='backslashreplace')
    os.chmod(temp, 0o600)
    temp.replace(path)


def collect_ended_children():
    # 主機的 PID 1 可能不回收子程序：自己結束之前收走已經結束的，仍在執行的服務不受影響。
    with contextlib.suppress(ChildProcessError):
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass


def config():
    return json.loads(CONFIG.read_bytes()) if CONFIG.exists() else None


def required(name, label):
    value = os.environ.get(name, '')
    if name != 'LOCAL_MODEL_PATH':  # 路徑的前後空白照原樣
        value = value.strip()
    if not value:
        raise ValueError(f'缺少{label}：請設定 {name}。')
    return value


def positive(name, default, upper):
    value = os.environ.get(name) or str(default)
    if not value.isdecimal() or not 1 <= int(value) <= upper:
        raise ValueError(f'{name} 必須是 1–{upper} 的整數。')
    return int(value)


def input_base_url(previous):
    # Prefer the SDK name; keep the legacy server input compatible. Blank means retain.
    base = (os.getenv('OPENAI_BASE_URL', '').strip()
            or os.getenv('CLASS_LLM_BASE_URL', '').strip()
            or previous.get('base_url', '')).rstrip('/')
    if base:
        u = urlsplit(base)
        if u.scheme != 'https' or not u.netloc or u.username or u.password or u.query or u.fragment:
            raise ValueError('OPENAI_BASE_URL（舊名 CLASS_LLM_BASE_URL 亦可）請填控制台的 HTTPS 網址，不可含帳密、參數或 #。')
        if u.path not in ('', '/v1'):
            raise ValueError('Base URL 只接受根網址或 /v1，不要填 /chat/completions。')
        base = f'https://{u.netloc}/v1'
    return base


def requested_source(old):
    default = (old or {}).get('model_source', 'huggingface')
    if os.getenv('MODEL_REPO') or os.getenv('MODEL_FILE'):
        default = 'huggingface'  # Existing scripts supply these without MODEL_SOURCE.
    source = os.getenv('MODEL_SOURCE') or default
    if source not in ('huggingface', 'local', 'vault'):
        raise ValueError('MODEL_SOURCE 請使用 huggingface 或 local。舊版 vault 設定亦可沿用。')
    return source


def check_single_gguf(filename):
    if re.search(r'-\d{5}-of-\d{5}\.gguf$', filename, re.IGNORECASE):
        raise ValueError('這是分片 GGUF。此入門腳本只處理單一 GGUF，請改選單檔版本。')


def input_config(old):
    """首次部署與 switch 的設定：這次要求的，沒有給的沿用保存的或用預設值。"""
    previous = old or {}
    source = requested_source(old)
    engine = os.getenv('INFERENCE_ENGINE') or previous.get('engine', 'llama.cpp')
    if engine not in ('llama.cpp', 'vllm'):
        raise ValueError('INFERENCE_ENGINE 只接受 llama.cpp 或 vllm。')
    if source in ('local', 'vault'):
        path_var = 'LOCAL_MODEL_PATH' if source == 'local' else 'VAULT_MODEL_PATH'
        label = '伺服器上完整 Transformers 模型目錄的絕對路徑' if engine == 'vllm' else '伺服器上單檔 GGUF 的絕對路徑'
        model = {path_var.lower(): required(path_var, label)}
    else:
        repo = required('MODEL_REPO', 'Hugging Face 倉庫（owner/repo）')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*', repo):
            raise ValueError('MODEL_REPO 請填 owner/repo，不是完整網址。')
        model = {'repo': repo}
        if engine == 'llama.cpp':
            filename = required('MODEL_FILE', 'GGUF 完整檔名（含倉庫內子目錄）')
            path = PurePosixPath(filename)
            if not filename.endswith('.gguf') or path.is_absolute() or '..' in path.parts or '\\' in filename or any(ord(c) < 32 for c in filename):
                raise ValueError('MODEL_FILE 必須是倉庫內安全的相對 .gguf 路徑。')
            check_single_gguf(filename)
            model['file'] = filename
        # 同一個倉庫與檔案而沒給 revision：沿用保存的，不換成 main。
        same = (previous.get('repo'), previous.get('file')) == (repo, model.get('file'))
        revision = os.environ.get('HF_REVISION', previous.get('revision', 'main') if same else 'main').strip()
        if not revision or any(ord(c) < 32 for c in revision):
            raise ValueError('HF_REVISION 不可空白或含控制字元。')
        model['revision'] = revision
    name = os.getenv('MODEL_NAME', '').strip() or previous.get('name', 'class-llm')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', name):
        raise ValueError('MODEL_NAME 請用英數、點、底線、連字號，最多 80 字元。')
    return {**model, 'engine': engine, 'model_source': source, 'name': name,
            'context': positive('CTX_SIZE', previous.get('context', 8192), 1048576),
            'parallel': positive('PARALLEL', previous.get('parallel', 2), 64),
            'base_url': previous.get('base_url', '')}


def check_context(context):
    if type(context) is not int or not 1024 <= context <= 1048576:
        raise ValueError('CTX_SIZE 請填 1,024 至 1,048,576 之間的整數（tokens）。')


def requested_llama_options():
    mode = os.getenv('SPEC_MODE', 'off')
    if mode not in ('off', 'mtp', 'dspark'):
        raise ValueError('SPEC_MODE 必須是 off、mtp 或 dspark。')
    options = {'mode': mode}
    if mode == 'dspark':
        options['draft'] = os.getenv('DRAFT_MODEL_PATH', '')
        options['length'] = positive('DRAFT_LENGTH', 3, 2147483647)
    if os.getenv('MMPROJ_PATH'):
        options['mmproj'] = os.environ['MMPROJ_PATH']
    return options


def llama_option_args(options, help_text):
    args = []
    mode = options.get('mode', 'off')
    def require(flag):
        if flag not in help_text:
            raise RuntimeError(f'llama-server 缺少 {flag}；請確認使用支援所選功能的 CUDA 版本（例如 b12864）。')

    def addon_path(label, path):
        try:
            return existing_model_path(path, 'llama.cpp', 'local')
        except ValueError as exc:
            raise ValueError(f'{label}：{exc}') from exc

    if mode != 'off':
        spec_type = 'draft-' + mode
        require('--spec-type')
        require(spec_type)
        args.extend(['--spec-type', spec_type])
    if mode == 'dspark':
        require('--spec-draft-model')
        require('--spec-draft-n-max')
        args.extend(['--spec-draft-model', addon_path('草稿模型', options['draft']),
                     '--spec-draft-n-max', str(options['length'])])
    if options.get('mmproj'):
        require('--mmproj')
        args.extend(['--mmproj', addon_path('mmproj', options['mmproj'])])
    return args


def vllm_binary(old, conf):
    explicit = os.getenv('VLLM_BIN')
    candidates = [explicit] if explicit else [(old or {}).get('binary'), shutil.which('vllm')]
    binary = next((str(Path(p).resolve()) for p in candidates if p and Path(p).is_file() and os.access(p, os.X_OK)), None)
    if not binary:
        raise RuntimeError('找不到 vllm。請先在自己的電腦執行 risu prepare --engine vllm。')
    check_vllm(binary, conf)
    return binary


def check_vllm(binary, conf, saved=False):
    """saved：檢查的是保存的執行檔，多給一條用 switch 重新指定模型的出路。"""
    required = ['--host', '--port', '--served-model-name', '--max-model-len', '--max-num-seqs', '--load-format', '--api-key']
    required.extend(flag for flag, _ in vllm_memory_options(conf))
    failed = 'vllm serve 缺少必要參數或無法執行'
    remedy = '；請先在自己的電腦執行 risu prepare --engine vllm，再試一次' + (
        '；仍然失敗時，用 risu switch --engine vllm 重新指定模型。' if saved else '。')
    for option in ('--help=all', '--help'):
        try:
            result = subprocess.run([binary, 'serve', option], capture_output=True, text=True, timeout=120, env=clean_env())
        except OSError as exc:
            raise RuntimeError(f'{failed}（{exc}）{remedy}') from exc
        if result.returncode == 0 and all(flag in result.stdout + result.stderr for flag in required):
            return
    raise RuntimeError(failed + (stderr_reason(result.stderr) if result.returncode else '') + remedy)


def server_binary(old):
    explicit = os.getenv('LLAMA_SERVER_BIN')
    candidates = [explicit] if explicit else [
        (old or {}).get('binary'), shutil.which('llama-server'),
        str(APP / 'llama.cpp/build/bin/llama-server'),
        '/opt/llama.cpp/build/bin/llama-server', '/workspace/llama.cpp/build/bin/llama-server',
        '/app/llama-server', '/app/build/bin/llama-server', '/usr/local/bin/llama-server']
    binary = next((str(Path(p).resolve()) for p in candidates if p and os.access(p, os.X_OK)), None)
    if not binary:
        raise RuntimeError('找不到 llama-server。請先在自己的電腦執行 risu prepare。')
    return binary, check_server(binary)


def check_server(binary, saved=False):
    """llama-server 要能執行、有需要的參數、看得到 CUDA 裝置；回傳 --help 的內容。saved 同 check_vllm。"""
    failed = 'llama-server --help 執行失敗'
    remedy = '；請先在自己的電腦執行 risu prepare，再試一次' + ('；仍然失敗時，用 risu switch 重新指定模型。' if saved else '。')
    try:
        help_result = subprocess.run([binary, '--help'], capture_output=True, text=True, timeout=45, env=clean_env())
    except OSError as exc:
        raise RuntimeError(f'{failed}（{exc}）{remedy}') from exc
    help_text = help_result.stdout + help_result.stderr
    if help_result.returncode:
        raise RuntimeError(failed + stderr_reason(help_result.stderr) + remedy)
    required = ['--api-key-file', '--alias', '--parallel', '--model', '--host', '--port', '--ctx-size', '--n-gpu-layers', '--list-devices']
    missing = [flag for flag in required if flag not in help_text]
    if missing:
        raise RuntimeError(f'llama.cpp 缺少參數 {missing}，請更新相容版本；腳本不會自動改動 CUDA。')
    (APP / 'logs/llama-help.txt').write_text(help_text)
    if '--list-devices' in help_text:
        probe = subprocess.run([binary, '--list-devices'], capture_output=True, text=True, timeout=45, env=clean_env())
        devices = probe.stdout + probe.stderr
        (APP / 'logs/llama-devices.txt').write_text(devices)
        if probe.returncode or not re.search(r'CUDA\d+\s*:', devices):
            raise RuntimeError('llama.cpp 未列出 CUDA GPU，請檢查 GPU 驅動、CUDA build 與 logs/llama-devices.txt。')
    return help_text


def write_private(path, text):
    temp = path.with_suffix(path.suffix + '.tmp')
    with temp.open('w', encoding='utf-8', newline='\n') as handle:
        handle.write(text)
    os.chmod(temp, 0o600)
    temp.replace(path)


def validate_rows(rows):
    if not rows or rows[0][0] != 'teacher':
        raise ValueError('金鑰清單的第一筆必須是 teacher；保留原檔，請檢查。')
    ids, keys = set(), set()
    for ident, key in rows:
        if not re.fullmatch(r'teacher|student-[0-9]{2,3}', ident):
            raise ValueError('student-keys.csv 學生代號格式錯誤；保留原檔。')
        if not re.fullmatch(r'sk-[A-Za-z0-9_-]{32,}' if CLASSROOM else r'[A-Za-z0-9_-]+', key):
            raise ValueError('student-keys.csv 金鑰格式錯誤；保留原檔。')
        if ident in ids or key in keys:
            raise ValueError('金鑰或學生代號重複；保留原檔。')
        ids.add(ident); keys.add(key)
    if len(rows) > 501:
        raise ValueError('本課腳本最多管理 500 個學生代號。')


def selected_key(rows, ident):
    for student, key in rows:
        if student == ident:
            return key
    raise ValueError('找不到該代號；使用 teacher 或已分配的 student-01 等代號。')


def proc_identity(pid):
    try:
        text = Path(f'/proc/{pid}/stat').read_text()
        stat = text[text.rfind(')') + 2:].split()
        if stat[0] == 'Z':
            return None
        cmd = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
        if not any(cmd):  # Can exit between reading stat and cmdline.
            return None
        return {'start': stat[19], 'cmd': [c.decode(errors='replace') for c in cmd if c]}
    except (FileNotFoundError, ProcessLookupError):
        return None


# 接在 processes.sh 之後的呼叫：回答 running <PID>、stopped 或 unknown <PID>。
ASK_RECORD = r'''
set -Eeuo pipefail
rc=0; recorded_service classic "$1" || rc=$?
case $rc in
  0) printf 'running %s\n' "$SERVICE_PID" ;;
  1) echo stopped ;;
  2) printf 'unknown %s\n' "$SERVICE_PID" ;;
esac
'''


# 接在 processes.sh 之後的呼叫：參數是 port，被別人占用時由它自己在 stdout 回報事實。
CHECK_PORTS = r'''
set -Eeuo pipefail
check_ports classic "$@"
'''


# 接在 processes.sh 之後的呼叫：回答 <own、none、foreign 或 unknown> <PID> <程式>，看不到的值是空的。
ASK_LISTENER = r'''
set -Eeuo pipefail
listener classic "$1" || { printf 'unknown\t%s\t\n' "$HOLDER"; exit 0; }
printf '%s\t%s\t%s\n' "$LISTENER" "$HOLDER" "$PROGRAM"
'''


# 接在 processes.sh 之後的呼叫：參數是引擎與 Gateway 的 port。每個服務一行：類、狀態、port、PID；
# 之後每個占住 port 的別的程式一行：foreign、port、PID、程式。
ASK_STATES = r'''
set -Eeuo pipefail
service_states classic "$1" "$2"
printf 'engine\t%s\t%s\t%s\n' "$ENGINE_STATE" "$1" "${ENGINE_PIDS[*]-}"
printf 'gateway\t%s\t%s\t%s\n' "$GATEWAY_STATE" "$2" "${GATEWAY_PIDS[*]-}"
for holder in ${FOREIGN[@]+"${FOREIGN[@]}"}; do printf 'foreign\t%s\n' "$holder"; done
'''


# 接在 processes.sh 之後的呼叫：參數是要結束的類（gateway、engine），原因由它寫到 stderr。
END_SERVICES = r'''
set -Eeuo pipefail
end_services classic "$@"
'''


def end_services(*kinds):
    """結束這個家族這些類的服務程序，不論有沒有紀錄；有程序結束不了或無法判斷時丟出例外。"""
    command = ['bash', '-p', '-c', processes.SOURCE + END_SERVICES, 'risu', *kinds]
    # 逾時要大於它可能等的時間（每一類是寬限時間加 10 秒）；寬限的預設值只定義在 processes.sh，600 秒容得下。
    timeout = 600 + sum(limits.given(f'RISU_{kind.upper()}_GRACE_SECONDS') or 0 for kind in kinds)
    if subprocess.run(command, stdin=subprocess.DEVNULL, timeout=timeout, env=clean_env()).returncode:
        raise RuntimeError('無法確認舊服務都已在期限內結束。')


class ForeignListener(RuntimeError):
    """port 由別的程式監聽，沒有送出請求。"""


def require_listeners(port, engine_may_be_absent=False):
    """送往 port 的請求之前：由這個部署的服務監聽才回傳。Gateway 會轉給引擎，送往它時兩個 port 都查。

    engine_may_be_absent：送往 Gateway 時，引擎的 port 沒有人監聽也可以。只給沒有帶可用 Key 的請求用：
    等 Gateway 就緒、沒帶 Key、固定的錯誤 Key、換掉的舊 Key。
    沒有人監聽丟 ConnectionError，別的程式監聽丟 ForeignListener，無法判斷丟 RuntimeError。
    """
    for checked in (BACKEND, GATEWAY) if port == GATEWAY else (port,):
        command = ['bash', '-p', '-c', processes.SOURCE + ASK_LISTENER, 'risu', str(checked)]
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace',
                                timeout=60, env=clean_env())
        found = re.fullmatch(r'(own|none|foreign|unknown)\t([0-9]*)\t([^\n]*)\n', result.stdout)
        state, holder, program = found.groups() if found and not result.returncode else ('', '', '')
        if state == 'own' or (state == 'none' and engine_may_be_absent and checked != port):
            continue
        if state == 'none':
            raise ConnectionError(f'Port {checked} 沒有這個部署的服務在監聽，沒有送出請求。')
        if state == 'foreign':
            who = f'：{program}（PID {holder}），' if holder else '，這台主機沒有顯示是哪個程式。'
            raise ForeignListener(f'Port {checked} 被別的程式占用{who}沒有送出請求。')
        unread = result.stderr.strip() or '讀不到監聽中的 port（需要 find 與 awk）'
        reason = f'讀不到程序 {holder} 的狀態' if holder else unread
        raise RuntimeError(f'無法判斷 port {checked} 由誰監聽，沒有送出請求：{reason}')


# 接在 processes.sh 之後的呼叫：port 一直有人監聽時，它在 stdout 印出原因。
ASK_FREE = r'''
set -Eeuo pipefail
port_free classic "$1"
'''


def require_free(port):
    """啟動服務之前：port 沒有任何監聽者。"""
    command = ['bash', '-p', '-c', processes.SOURCE + ASK_FREE, 'risu', str(port)]
    # port_free 最多看 21 次；時限給得寬，主機很慢時才等得到它說出是誰占用。
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace',
                            timeout=300, env=clean_env())
    if result.returncode:
        raise RuntimeError(result.stdout.strip() or f'無法判斷 port {port} 是否被占用：{result.stderr.strip()}')


def check_ports(*confs):
    """設定裡的 port 沒有被別的程式占用；有的話或無法判斷時，以 1 結束。"""
    ports = [str(conf[field]) for conf in confs if conf for field in ('private_port', 'public_port')]
    command = ['bash', '-p', '-c', processes.SOURCE + CHECK_PORTS, 'risu', *ports]
    status = subprocess.run(command, stdin=subprocess.DEVNULL, timeout=60, env=clean_env()).returncode
    if status:
        sys.exit(1)


def service_states(conf):
    """回傳（類 → (狀態, port, 以空白分隔的 PID)，占住 port 的別的程式 (port, PID, 程式)）；無法判斷時丟出例外。"""
    ports = [str(conf[field]) for field in ('private_port', 'public_port')]
    command = ['bash', '-p', '-c', processes.SOURCE + ASK_STATES, 'risu', *ports]
    # stderr 不收：無法判斷的原因直接給 Operator。
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, errors='replace',
                            timeout=60, env=clean_env())
    if result.returncode:
        raise RuntimeError('無法判斷服務的狀態。')
    rows = [line.split('\t') for line in result.stdout.split('\n') if line]
    states = {name: (state, port, pids) for name, state, port, pids in rows if name != 'foreign'}
    return states, [(int(port), pid, shown(program)) for name, port, pid, program in rows if name == 'foreign']


def owned(kind):
    """紀錄裡的服務仍在執行時回傳它的 pid，沒有在執行是 None；無法判斷時丟出例外。"""
    command = ['bash', '-p', '-c', processes.SOURCE + ASK_RECORD, 'risu', str(APP / f'run/{kind}.json')]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            timeout=60, env=clean_env())
    found = re.fullmatch(r'(?:running ([0-9]+)|(stopped)|unknown ([0-9]+))\n', result.stdout)
    if result.returncode or not found:
        raise RuntimeError(f'無法判斷 {kind} 是否在執行（exit {result.returncode}）：{result.stderr.strip()}')
    pid, stopped, unknown = found.groups()
    if unknown:
        raise RuntimeError(f'讀不到程序 {unknown} 的狀態；服務可能仍在執行，紀錄已保留。')
    return None if stopped else {'pid': int(pid)}


# 終端機的跳脫序列：CSI，OSC 等帶字串的，其他兩三個字元的。字串遇到下一個起始字元就停，沒收尾的很多時才不會比很久。
ESCAPES = re.compile(r'(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]'
                     r'|(?:\x1b[\]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x90\x98\x9c-\x9f]*(?:\x07|\x1b\\|\x9c)'
                     r'|\x1b[ -/]*[0-~]')
# 例外的訊息行；名稱只從字的開頭比對，很長的一行才不會比很久。
ERROR_TEXT = re.compile(r'(?<![\w.])[\w.]+(?:Error|Exception): .*\S')


def log_line(raw, last=False):
    """日誌的一行整理成可以顯示的：去掉跳脫序列與控制字元，再遮蔽；截短由呼叫端在最後做。

    last：日誌的最後一行，而且沒有換行：引擎可能寫到一半就停（例如磁碟滿）。
    """
    line = raw.decode(errors='replace')
    text = ''.join(c for c in ESCAPES.sub('', line) if c in '\t\r' or unicodedata.category(c) not in ('Cc', 'Cf'))
    # 跳脫序列吃掉 Key 的開頭時，剩下的部分認不出來：整行不顯示。
    if any(line.count(secret) > text.count(secret) for secret in HIDDEN):
        return '[REDACTED]'
    # 半把 Key 不能照值遮蔽：有任何一把的連續 4 個字就整行不顯示。前 3 個字（sk-、hf_）是公開的格式。
    if last and any(secret[n:n + 4] in text for secret in HIDDEN for n in range(len(secret) - 3)):
        return '[REDACTED]'
    return shown(text)


def stderr_reason(text):
    """stderr 最後一行非空白的內容，整理方式同日誌，放進括號；沒有就是空的。"""
    lines = [line.strip() for line in map(log_line, text.encode().split(b'\n'))]
    return next((f'（{line[:300]}）' for line in reversed(lines) if line), '')


def show_log(kind, since):
    """引擎自己退出時，把這次啟動較早的錯誤與最後幾行日誌寫到 stderr；讀不到就不寫。"""
    # 這次啟動才建立的 Key 與 vLLM 的內部金鑰也要照值遮蔽。
    for read in (usable_key, lambda: (APP / 'secrets/vllm-backend.key').read_text().strip()):
        with contextlib.suppress(Exception):
            if value := read():
                HIDDEN.append(value)
    with contextlib.suppress(OSError), (APP / f'logs/{kind}.log').open('rb') as log:
        start = max(since, log.seek(0, os.SEEK_END) - 65536)
        skipped = int(start > since)
        log.seek(start - skipped)
        # 還有程序在寫時，讀到底會讀不完：多讀 1 個 byte，只為了知道後面還有沒有。
        content = log.read(skipped + 65536 + 1)
        more = len(content) > skipped + 65536
        # 前面略過了內容時第一段、後面還有內容時最後一段，都是不完整的一行（或空的）：丟掉，才不會露出半把 Key。
        rows = content.split(b'\n')[skipped:-1 if more else None]
        lines = [log_line(row, last=number == len(rows) and not more) for number, row in enumerate(rows, 1)]
        if lines := [line for line in lines if line.strip()]:
            # 真正的原因常在最後 20 行之前。同樣的錯誤文字取最早的一行，最後 20 行已有的不列。
            errors = {}
            for line in lines:
                if found := ERROR_TEXT.search(line):
                    errors.setdefault(found[0], line)
            for found in filter(None, map(ERROR_TEXT.search, lines[-20:])):
                errors.pop(found[0], None)
            if errors:
                say(f'{kind} 這次啟動較早的錯誤：')
                print(*(line[:300] for line in list(errors.values())[:3]), sep='\n', file=sys.stderr, flush=True)
            say(f'{kind} 這次啟動的日誌最後幾行：')
            print(*(line[:300] for line in lines[-20:]), sep='\n', file=sys.stderr, flush=True)


def spawn(kind, cmd, environment=None):
    """啟動服務並寫下程序紀錄；回傳啟動前的日誌大小。"""
    # 標記由子程序繼承，processes.sh 以它認出 RISU 啟動的服務。
    environment = dict(environment if environment is not None else clean_env(), RISU_SERVICE='classic')
    if kind == 'vllm':
        environment['SPT_NOENV'] = '1'  # 改自己標題的程序保留環境，標記才讀得到。
    # 啟動之前，同家族同類的程序一個都不留，不論有沒有紀錄、有沒有監聽。
    end_services('engine' if is_engine(kind) else 'gateway')
    require_free(BACKEND if is_engine(kind) else GATEWAY)
    with (APP / f'logs/{kind}.log').open('ab') as log, open(os.devnull, 'rb') as devnull:
        since = log.tell()
        process = subprocess.Popen(cmd, stdin=devnull, stdout=log, stderr=log,
                                   start_new_session=True, close_fds=True, env=environment)
    # 等參數穩定才寫紀錄：紀錄保留完整參數（shebang 啟動器可能再 exec 一次），也藉此發現立刻退出的程序。
    identity = proc_identity(process.pid)
    for _ in range(20):
        time.sleep(.1)
        current = proc_identity(process.pid)
        if current == identity:
            break
        identity = current
    if not identity:
        if is_engine(kind):
            show_log(kind, since)
        raise RuntimeError(f'{kind} 立即退出，請查看 logs/{kind}.log。')
    write_json(APP / f'run/{kind}.json', {'pid': process.pid, 'identity': identity})
    return since


def is_engine(kind):
    return kind in ('llama', 'vllm')


def request(port, route, key=None, payload=None, timeout=10, engine_may_be_absent=False):
    headers = {'Accept': 'application/json'}
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(payload).encode()
    req = Request(f'http://127.0.0.1:{port}{route}', headers=headers, data=data)
    if key:
        req.add_unredirected_header('Authorization', 'Bearer ' + key)
    require_listeners(port, engine_may_be_absent)
    try:
        with HTTP.open(req, timeout=timeout) as result:
            return result.status, result.read(1048576)
    except HTTPError as exc:
        return exc.code, exc.read(8192)


def ask(port, route, key=None, payload=None, engine_may_be_absent=False, timeout=None):
    """檢查用的請求：沒有得到 HTTP 回應時再看一次誰在監聽，仍是這個部署的服務就回傳 None。

    服務已經不是由這個部署監聽時，丟出 require_listeners 的例外。
    """
    try:
        timeout = timeout or limits.limit('RISU_ANSWER_LIMIT_SECONDS')
        return request(port, route, key, payload, timeout, engine_may_be_absent)
    except (OSError, HTTPException, ForeignListener):
        require_listeners(port, engine_may_be_absent)
        return None


class OpenGateway(RuntimeError):
    """沒有帶 Key 的請求沒有被 Gateway 拒絕；status 是它得到的 HTTP status。"""

    def __init__(self, status):
        super().__init__(f'Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP {status}，不是 401。')
        self.status = status


def wait_for(kind, port, route, wanted, since=None):
    """since 是這次啟動引擎之前的日誌大小；引擎原本就在執行、或是 Gateway 時不給。"""
    started = time.monotonic()
    timeout_seconds = limits.limit('RISU_LOAD_LIMIT_SECONDS') if is_engine(kind) else 20
    deadline = started + timeout_seconds
    url = f'http://127.0.0.1:{port}{route}'
    report_path = APP / 'logs/startup-check.json'
    log_path = APP / ('logs/nginx-error.log' if kind == 'nginx' else f'logs/{kind}.log')
    last_status, last_error = None, None
    last_report = 0

    def save_failure(outcome):
        # Failure-only report: rollback readiness checks must not erase evidence.
        # Never record request headers, response bodies, exception text or keys.
        write_json(report_path, {
            'checked_at_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'kind': kind, 'url': url, 'expected_status': wanted,
            'last_http_status': last_status, 'last_error_type': last_error,
            'outcome': outcome, 'elapsed_seconds': round(time.monotonic() - started, 1),
        })

    while time.monotonic() < deadline:
        if not owned(kind):
            save_failure('process_exited')
            if since is not None:
                show_log(kind, since)
            raise RuntimeError(f'{kind} 已退出。請查看 {log_path}；本次檢查記錄：{report_path}。')
        try:
            last_status, _ = request(port, route, timeout=3, engine_may_be_absent=True)
            last_error = None
            if last_status == wanted:
                return
            if not is_engine(kind):  # Gateway 沒帶 Key 只該回 401：不用等到時限
                save_failure('unexpected_status')
                raise OpenGateway(last_status)
        except (URLError, TimeoutError, ConnectionError) as exc:
            last_status = None
            last_error = type(exc).__name__
            reason = getattr(exc, 'reason', None)
            if isinstance(reason, BaseException):
                last_error += ' (' + type(reason).__name__ + ')'
        if time.monotonic() - last_report > 30:
            say(f'等待 {kind} 就緒……')
            last_report = time.monotonic()
        time.sleep(2)
    save_failure('timeout')
    observed = f'HTTP {last_status}' if last_status is not None else (last_error or '尚無回應')
    if is_engine(kind):
        hint = f'請由 {kind} 日誌確認模型載入、context 與記憶體狀態。'
    else:
        hint = '請由 Gateway 的日誌確認監聽介面與 Port；此錯誤不是模型記憶體不足的判定。'
    raise RuntimeError(f'{kind} 就緒檢查逾時（{timeout_seconds}s）：GET {url} 預期 HTTP {wanted}，最後 {observed}。'
                       f'{hint} 日誌：{log_path}；檢查記錄：{report_path}。')


INTERNAL_KEY = re.compile(r'sk-[A-Za-z0-9_-]{32,}')


def vllm_backend_key():
    path = APP / 'secrets/vllm-backend.key'
    if not path.exists():
        write_private(path, 'sk-' + secrets.token_urlsafe(32) + '\n')
    if path.stat().st_mode & 0o077:
        path.chmod(0o600)
    key = path.read_text().strip()
    if not INTERNAL_KEY.fullmatch(key):
        raise ValueError('vLLM 內部金鑰格式錯誤；請檢查私有 secrets/vllm-backend.key。')
    return key


VLLM_MEMORY_SETTINGS = (
    ('vllm_kv_cache_bytes', '--kv-cache-memory-bytes'),
    ('vllm_memory_utilization', '--gpu-memory-utilization'),
)


def vllm_memory_options(conf):
    return [(flag, str(conf[field])) for field, flag in VLLM_MEMORY_SETTINGS if conf.get(field) is not None]


def model_files(conf):
    """模型檔的大小與修改時間（秒），跟著連結。vLLM 取模型目錄第一層的設定、tokenizer 與權重檔。"""
    path = Path(conf['path'])
    files = [path]
    if conf.get('engine') == 'vllm':
        suffixes = ('.json', '.model', '.tiktoken', '.jinja', '.safetensors')
        files = [file for file in path.iterdir()
                 if (file.name.endswith(suffixes) or file.name in ('vocab.txt', 'merges.txt')) and file.is_file()]
    return {'path': conf['path'], 'files': {file.name: file_facts(file) for file in files}}


def file_facts(file):
    """大小與修改時間（秒），跟著連結。"""
    info = file.stat()
    return [info.st_size, info.st_mtime_ns // 10**9]


def recorded_files(conf):
    """啟動引擎時記下的檔案；沒有記錄、記的是別的路徑或形狀不對時是空的。"""
    record = conf.get('model_files')
    if isinstance(record, dict) and record.get('path') == conf['path'] and isinstance(record.get('files'), dict):
        return record['files']
    return {}


def model_state(conf):
    """保存的模型現在的狀態，依序第一個符合的：missing（要載入的路徑讀不到）、moved（主機上的模型通到的位置和記錄的不同）、
    changed（和記錄的大小或時間不同）、intact。"""
    entered = conf.get('local_model_path') or conf.get('vault_model_path')  # 下載的模型沒有
    if entered:
        try:
            location = str(Path(entered).resolve(strict=True))
        except (OSError, RuntimeError):
            return 'missing'
        if location != conf['path']:
            # 記錄的大小與時間屬於原來的路徑，這裡只看新位置讀不讀得到。
            return 'missing' if files_state({**conf, 'path': location}) == 'missing' else 'moved'
    return files_state(conf)


def files_state(conf):
    """保存的模型檔本身：missing、changed 或 intact。"""
    path = Path(conf['path'])
    recorded = recorded_files(conf)
    vllm = conf.get('engine') == 'vllm'  # path 是模型目錄
    folder = path if vllm else path.parent
    try:
        if vllm and not recorded:
            transformers_directory(path)  # 沒有紀錄可以比對：目錄要通過首次部署的檢查
        for file in [*([] if vllm else [path]), *(folder / name for name in recorded)]:
            if not file.is_file():
                return 'missing'
            with file.open('rb') as handle:
                handle.read(1)
        changed = any(file_facts(folder / name) != facts for name, facts in recorded.items())
    except (OSError, RuntimeError, ValueError, AttributeError, TypeError):  # 後四種來自目錄檢查，例如奇怪的 JSON
        return 'missing'
    return 'changed' if changed else 'intact'


def executable_state(conf):
    """保存的推論引擎程式：missing（不在或不能執行）或 intact。"""
    binary = conf.get('binary') or ''
    return 'intact' if os.path.isfile(binary) and os.access(binary, os.X_OK) else 'missing'


def model_options(repo=None, file=None, revision=None, path=None):
    """模型寫成 switch 的選項與值；沒有的部分不寫。"""
    pairs = (('--repo', repo), ('--file', file), ('--revision', revision), ('--model-path', path))
    return [word for flag, value in pairs if value for word in (flag, shown(value))]


def saved_path(conf):
    """當初要求的模型路徑。"""
    return conf.get('local_model_path') or conf.get('vault_model_path') or conf['path']


def saved_model_options(conf):
    """讓 switch 載入已保存模型的選項：下載的固定在當時的 commit。"""
    if conf.get('commit'):
        return model_options(conf.get('repo'), conf.get('file'), conf['commit'])
    return model_options(path=saved_path(conf))


def model_difference(conf):
    """這次要求的模型和已保存的不同時回傳兩者的寫法，相同時是 None。來源不同就是不同。"""
    source = os.environ['MODEL_SOURCE']
    downloaded = conf.get('model_source', 'huggingface') == 'huggingface'
    if source == 'huggingface':
        # 和保存時（required）一樣去掉前後空白。
        # vLLM 沒有檔名，保存的設定裡沒有這一項。
        repo, file = os.getenv('MODEL_REPO', '').strip(), os.getenv('MODEL_FILE', '').strip() or None
        revision = os.getenv('HF_REVISION', '').strip()
        requested = model_options(repo, file, revision)
        same = (downloaded and (conf.get('repo'), conf.get('file')) == (repo, file)
                and revision in ('', conf.get('revision'), conf.get('commit')))
    else:
        path = os.getenv('VAULT_MODEL_PATH' if source == 'vault' else 'LOCAL_MODEL_PATH', '')
        requested = model_options(path=path)
        try:
            same = (not downloaded and str(Path(path).resolve(strict=True)) == conf['path']
                    and files_state(conf) == 'intact')
        except (OSError, RuntimeError):
            same = False
        if same and not recorded_files(conf):
            say('已保存的設定沒有記錄模型檔的大小與時間，沒有比較這一項。')
    if same:
        return None
    if downloaded:
        saved = model_options(conf.get('repo'), conf.get('file'), conf.get('revision'))
    else:
        saved = model_options(path=saved_path(conf))
    return ' '.join(saved), ' '.join(requested)


def refuse_different(conf, differences, running):
    """回報逐項的差異、保存的模型與執行檔的狀態，然後以 1 結束。"""
    for difference in differences:
        fact('difference', *difference)
    options = [] if any(item == 'model' for item, *_ in differences) else saved_model_options(conf)
    fact('different', model_state(conf), executable_state(conf), running, *options)
    sys.exit(1)


def compare(conf, running):
    """這次要求的和保存的不同時拒絕。只比這次有給的；不寫任何檔案。"""
    differences = []
    engine, saved_engine = os.getenv('INFERENCE_ENGINE'), conf.get('engine', 'llama.cpp')
    if engine and engine != saved_engine:
        differences.append(('engine', saved_word('engine', saved_engine), engine))
    if os.getenv('MODEL_SOURCE') and (model := model_difference(conf)):
        differences.append(('model', *model))
    for item, variable in (('name', 'MODEL_NAME'), ('context', 'CTX_SIZE'), ('parallel', 'PARALLEL')):
        wanted = os.getenv(variable, '').strip()
        if not wanted:
            continue
        if item not in conf:
            say(f'已保存的設定沒有記錄 {item}，沒有比較這一項。')
        elif str(conf[item]) != wanted:
            differences.append((item, shown(conf[item]), shown(wanted)))
    if differences:
        refuse_different(conf, differences, running)


def require_intact(conf, running):
    """保存的模型或推論引擎程式不完好時，回報保存的設定與兩者的狀態後以 1 結束。"""
    if (model_state(conf), executable_state(conf)) != ('intact', 'intact'):
        report_saved(conf)
        refuse_different(conf, [], running)
    if conf.get('engine') == 'vllm':
        transformers_directory(conf['path'])  # 載入時的檔案都沒變，目錄仍可能多了壞掉的索引


def check_saved(conf, running):
    """設定相同的 deploy：要啟動引擎（沒在執行，或 Key 改過）時，保存的模型與執行檔要完好。"""
    if (not owned('vllm' if conf.get('engine') == 'vllm' else 'llama')
            or ENGINE_KEY.exists() and ENGINE_KEY.read_text().strip() != usable_key()):
        require_intact(conf, running)


def start_backend(conf):
    """回傳這次啟動引擎之前的日誌大小；引擎原本就在執行時是 None。"""
    if conf.get('engine') == 'vllm':
        since = None
        if not owned('vllm'):
            if owned('llama'):
                raise RuntimeError('舊 llama.cpp 後端仍在執行。')
            env = clean_env()
            env['PATH'] = str(Path(conf['binary']).parent) + os.pathsep + env.get('PATH', os.defpath)
            env.update(VLLM_API_KEY=vllm_backend_key(), HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
            # 監管程序給子程序的時間等於引擎的停止寬限；它只定義在 processes.sh。
            grace = subprocess.run(['bash', '-p', '-c', processes.SOURCE + 'grace_period classic engine'],
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                                   env=clean_env())
            if grace.returncode or not grace.stdout:
                raise RuntimeError(f'讀不到引擎的停止寬限：{grace.stderr.strip()}')
            cmd = [sys.executable, '-I', '-c', supervise_vllm.SOURCE,
                   grace.stdout,
                   conf['binary'], 'serve', conf['path'], '--served-model-name', conf['name'],
                   '--host', '127.0.0.1', '--port', str(BACKEND), '--load-format', 'safetensors',
                   '--max-model-len', str(conf['context']), '--max-num-seqs', str(conf['parallel'])]
            for flag, value in vllm_memory_options(conf):
                cmd.extend((flag, value))
            conf['model_files'] = model_files(conf)
            since = spawn('vllm', cmd, environment=env)
        wait_for('vllm', BACKEND, '/health', 200, since)
        return since
    if owned('vllm'):
        raise RuntimeError('舊 vLLM 後端仍在執行。')
    if owned('llama'):
        wait_for('llama', BACKEND, '/health', 200)
        return
    cmd = [conf['binary'], '--model', conf['path'], '--n-gpu-layers', str(conf.get('gpu_layers', 999)),
           '--ctx-size', str(conf['context']), '--parallel', str(conf['parallel']),
           '--host', '127.0.0.1', '--port', str(BACKEND), '--alias', conf['name'],
           '--api-key-file', str(KEY if CLASSROOM else ENGINE_KEY), *conf.get('extra', [])]
    spec = conf.get('llama_options', {}).get('mode', 'off')
    if not CLASSROOM:  # 教師版的 Key 檔一行一把，引擎直接讀它
        write_private(ENGINE_KEY, usable_key() + '\n')
    conf['model_files'] = model_files(conf)
    since = spawn('llama', cmd)
    wait_for('llama', BACKEND, '/health', 200, since)
    # b12864 can serve ordinary completions after rejecting a drafter.
    if spec != 'off':
        with (APP / 'logs/llama.log').open('a+b') as log:
            log.seek(since)
            for line in log:
                if (b'failed to initialize speculative decoding context' in line or
                        b'speculative decoding not supported by this context' in line):
                    raise RuntimeError(f'{spec} 推測解碼初始化失敗。請核對模型配對與 logs/llama.log。')
    return since


def check_process(conf, found=None, engine_only=False):
    """兩個 port 是否由這個部署的服務監聽；回傳沒有通過的（結果, 原因, 值…）。

    found 是已經問到的 service_states；engine_only 只看引擎（Gateway 還沒啟動時）。
    """
    states, foreign = found or service_states(conf)
    problems = []
    for name, (state, port, _) in states.items():
        if engine_only and name != 'engine':
            continue
        if state != 'listening':
            problems.append(('fail', state, name, *([port] if state == 'silent' else [])))
        problems += [('fail', 'foreign', *holder) for holder in foreign if holder[0] == int(port)]
    return problems


def engine_options(pids, *flags):
    """第一個帶著這些參數的引擎程序給它們的值；讀不到的是空的。"""
    for pid in pids:
        with contextlib.suppress(OSError):
            words = Path(f'/proc/{pid}/cmdline').read_bytes().decode(errors='replace').split('\0')
            given = dict(zip(words, words[1:]))
            if any(flag in given for flag in flags):
                return [given.get(flag, '') for flag in flags]
    return [''] * len(flags)


# 各引擎啟動參數裡的 context 與 parallel。
ENGINE_FLAGS = {'llama.cpp': ('--ctx-size', '--parallel'), 'vllm': ('--max-model-len', '--max-num-seqs')}


def check_model(conf, key, found=None):
    """引擎載入的模型與它啟動時的參數和 conf 相同；回傳沒有通過的，並回報問得到的 loaded。"""
    found = found or service_states(conf)
    state, _, pids = found[0]['engine']
    if state != 'listening':
        return [('unknown', 'not-asked')]
    vllm = conf.get('engine') == 'vllm'
    saved, other = ('vllm', 'llama.cpp') if vllm else ('llama.cpp', 'vllm')
    # 沒有一個程序帶著保存引擎的參數、而有一個帶著另一個引擎的：執行中的是另一個引擎，照它的方式問。
    if (not any(engine_options(pids.split(), *ENGINE_FLAGS[saved]))
            and any(engine_options(pids.split(), *ENGINE_FLAGS[other]))):
        return [('fail', 'engine', saved, other), *check_model({**conf, 'engine': other}, key, found)]
    if vllm:  # vLLM 的 port 只接受內部金鑰；只讀它，vllm_backend_key() 會建立檔案並收回權限
        path = APP / 'secrets/vllm-backend.key'
        try:
            key = path.read_text().strip() if path.is_file() else ''  # 不開啟資料夾、FIFO
        except (OSError, ValueError):
            key = ''
        if not INTERNAL_KEY.fullmatch(key):
            return [('unknown', 'internal-key', 'unusable' if path.exists() else 'missing')]
    elif key is None:
        return [('unknown', 'key-file')]
    answered = ask(BACKEND, '/v1/models', key)
    if answered is None:
        return [('no-answer', 'timeout')]
    status, raw = answered
    if status in (401, 403):
        return [('unknown', 'internal-key', 'refused') if vllm else ('unknown', 'key-refused', status)]
    if status != 200:
        return [('no-answer', 'busy', status) if status == 503 else ('unknown', 'http', status)]
    try:
        models = json.loads(raw)['data']
        model = next((item for item in models if item['id'] == conf['name']), models[0])
        name, path, problems = model['id'], model['root'] if vllm else '', []
    except (ValueError, LookupError, TypeError):
        return [('unknown', 'format')]
    if not vllm:  # llama.cpp 的模型清單沒有路徑
        answered = ask(BACKEND, '/props', key)
        if answered is None:
            problems = [('no-answer', 'timeout')]
        elif answered[0] in (401, 403):
            problems = [('unknown', 'key-refused', answered[0])]
        elif answered[0] != 200:
            problems = [('unknown', 'http', answered[0])]
        else:
            try:
                path = json.loads(answered[1])['model_path']
            except (ValueError, LookupError, TypeError):
                problems = [('unknown', 'format')]
    # 不是文字的名稱與路徑當作沒有問到；/props 失敗時已經說了為什麼沒有路徑。
    name, path = (value if isinstance(value, str) else '' for value in (name, path))
    if (not name or not path and not problems) and ('unknown', 'format') not in problems:
        problems.append(('unknown', 'format'))
    context, parallel = engine_options(pids.split(), *ENGINE_FLAGS[saved])
    fact('loaded', *map(shown, (name, path, context, parallel)))
    running = (('name', name), ('path', path), ('context', context), ('parallel', parallel))
    # 讀不到的、保存的設定沒有的不比。
    return problems + [('fail', item, shown(conf[item]), shown(value)) for item, value in running
                       if value and item in conf and str(conf[item]) != str(value)]


def check_key(conf, key, found=None, revoked=None):
    """Gateway 拒絕沒帶 Key 與帶錯 Key 的請求、接受有效的 Key、只開放 API 的路徑，引擎的 port 拒絕帶錯 Key 的請求。

    回傳沒有通過的；遇到沒有檢查 Key 的 Gateway、沒有回應，或 Gateway 以 502、503、504 回應有效的 Key 就停下。
    """
    states, foreign = found or service_states(conf)
    problems = [] if key is not None else [('fail', 'key-file', KEY)]
    # 這兩種情形不能送任何請求：Gateway 沒有在監聽，或它會轉給占住引擎 port 的別的程式。
    if states['gateway'][0] != 'listening' or any(port == BACKEND for port, _, _ in foreign):
        return problems + [('unknown', 'not-asked')]
    wrong = 'invalid-class-test-key'
    chat = {'model': conf['name'], 'messages': [{'role': 'user', 'content': 'Reply only: OK'}],
            'max_tokens': 1, 'stream': False}
    wrongs = (None, wrong, revoked) if revoked else (None, wrong)  # revoked 是換掉的舊 Key
    refusals = [('models', '/v1/models', None, bad) for bad in wrongs]
    refusals += [('chat', '/v1/chat/completions', chat, bad) for bad in wrongs]
    # 改一個字的 Key 含有有效的 Key：放在最後，引擎在監聽時才送，而且兩個 port 都要確認。
    if key is not None and states['engine'][0] == 'listening':
        refusals.append(('models', '/v1/models', None, key + 'x'))
    for asked, route, payload, bad in refusals:
        answered = ask(GATEWAY, route, bad, payload, engine_may_be_absent=bad in wrongs)
        if answered is None:
            return problems + [('no-answer', 'unconfirmed')]
        if answered[0] != 401:
            return problems + [('open', asked, 'none' if bad is None else 'wrong', answered[0])]
    if key is None or states['engine'][0] != 'listening':
        return problems
    answered = ask(GATEWAY, '/v1/models', key)
    if answered is None:
        return [('no-answer', 'timeout')]
    if answered[0] in (502, 503, 504):
        # 引擎正忙或還在載入：之後的請求說明不了什麼。回答的仍要是這個部署的服務。
        require_listeners(GATEWAY)
        return [('no-answer', 'busy', answered[0])]
    if answered[0] != 200:
        problems = [('fail', 'valid', answered[0])]
    # Gateway 以 401 拒絕這把 Key 時不看路徑，API 以外的路徑檢查不出什麼。
    outside = () if answered[0] == 401 else ('/', '/health', '/slots', '/props', '/metrics')
    answered = ask(BACKEND, '/v1/chat/completions', wrong, chat)
    if answered is None:
        return problems + [('no-answer', 'timeout')]
    if answered[0] not in (401, 403):
        problems.append(('fail', 'engine', answered[0]))
    for route in outside:
        answered = ask(GATEWAY, route, key)
        if answered is None:
            return problems + [('no-answer', 'timeout')]
        if answered[0] != 404:
            return problems + [('fail', 'outside', route, answered[0])]
    return problems


def check_reply(conf, key, port=None):
    """帶有效的 Key 要得到有回答文字的回覆；回傳沒有通過的。port 沒給時經 Gateway，給引擎的 port 時直接問引擎。"""
    port = port or GATEWAY  # 呼叫時才取：activate_runtime 會改它
    if port == BACKEND and conf.get('engine') == 'vllm':
        key = vllm_backend_key()  # vLLM 的 port 只接受內部金鑰
    payload = {'model': conf['name'], 'messages': [{'role': 'user', 'content': 'Reply only: OK'}],
               'max_tokens': 512, 'stream': False, 'reasoning_effort': 'none'}
    deadline = time.monotonic() + limits.limit('RISU_REPLY_LIMIT_SECONDS')

    def send():
        left = deadline - time.monotonic()
        return ask(port, '/v1/chat/completions', key, payload, timeout=left) if left > 0 else None

    answered = send()
    if answered and answered[0] == 400:  # vLLM 對有些模型不接受 none
        del payload['reasoning_effort']
        answered = send()
    if answered is None:
        return [('fail', 'timeout')]
    status, raw = answered
    try:
        message = json.loads(raw)['choices'][0]['message']
        content, reasoning = message.get('content'), message.get('reasoning_content') or message.get('reasoning')
    except (ValueError, LookupError, TypeError, AttributeError):
        return [('fail', 'http', status) if status != 200 else ('fail', 'format')]
    if status != 200:
        return [('fail', 'http', status)]
    if isinstance(content, str) and content.strip():
        return []
    return [('fail', 'reasoning' if isinstance(reasoning, str) and reasoning.strip() else 'empty')]


def report(item, problems, when='saved'):
    """一項檢查的結果：沒有問題是一行 pass，每個問題各一行。when 是 saved、requested 或 earlier。"""
    for values in problems or [('pass',)]:
        fact('check', when, item, *values)


def report_services(conf):
    """問現在的服務狀態，回報後回傳 service_states 的結果。"""
    found = service_states(conf)
    for name, (state, port, pids) in found[0].items():
        fact('service', name, state, port, pids)
    return found


def report_saved(conf):
    # CLI 看不懂 saved 的值時會原樣印出那一行。
    context, parallel = (saved_word(item, conf.get(item, '')) for item in ('context', 'parallel'))
    fact('saved', saved_word('engine', conf.get('engine', 'llama.cpp')), shown(conf['name']), shown(conf['path']),
         context, parallel)


def report_gone(conf, found, before, when='saved', engine_only=False):
    """問到一半服務不是由這個部署監聽了：回報程序檢查現在多出的原因。"""
    if gone := [problem for problem in check_process(conf, found, engine_only) if problem not in before]:
        report('process', gone, when)


def status(conf):
    """回報保存的設定、服務與檢查結果；結論與下一步由 CLI 決定。不寫任何檔案。"""
    report_saved(conf)
    found = report_services(conf)
    process = check_process(conf, found)
    report('process', process)
    try:
        key = read_keys()[0][1]
    except (OSError, RuntimeError, ValueError):
        key = None  # 不能用的 Key 檔由 Key 檢查說明
    model = None
    try:
        model = check_model(conf, key, found)
        report('model', model)
        report('key', check_key(conf, key, found))
    except (ConnectionError, ForeignListener):
        # 問到一半服務不是由這個部署監聽了：回報現在的原因，不再送任何請求。
        now = report_services(conf)
        report_gone(conf, now, process)
        if model is None:
            report('model', [('unknown', 'not-asked')])
        lost = [] if key is not None else [('fail', 'key-file', KEY)]
        # key 的 not-asked 說的是引擎的 port 被別的程式占用，只在這種情形送。
        if any(port == BACKEND for port, _, _ in now[1]):
            lost.append(('unknown', 'not-asked'))
        if lost:
            report('key', lost)
    fact('files', model_state(conf), executable_state(conf), *saved_model_options(conf))


def verify(conf, rows, when='saved', revoked=None):
    """依序做程序、模型、Key 與回覆檢查，結果以 when 回報；沒有全部通過就丟出指出是哪幾項的例外。

    程序檢查沒有通過時仍做 Key 檢查：沒有檢查 Key 的 Gateway 一定要說出來。rows 是 None 表示 API Key 檔不能用。
    """
    found = service_states(conf)
    process, model = check_process(conf, found), []
    report('process', process, when)
    key = rows[0][1] if rows else None  # 不能用的 Key 檔由模型與 Key 檢查說明
    try:
        if not process:
            model = check_model(conf, key, found)
            report('model', model, when)
        keys = check_key(conf, key, found, revoked)
        if not process and not keys:  # 教師版的其他 Key 也要被接受
            for _, other in rows[1:]:
                answered = ask(GATEWAY, '/v1/models', other)
                if not answered or answered[0] != 200:
                    keys = [('fail', 'valid', answered[0]) if answered else ('no-answer', 'timeout')]
                    break
        report('key', keys, when)
        # 沒有做的 Key 檢查不算沒有通過。
        checks = (('程序檢查', process), ('模型檢查', model), ('Key 檢查', keys))
        failed = [label for label, result in checks if result not in ([], [('unknown', 'not-asked')])]
        if not failed:
            say(f'已驗證 {len(rows)} 把金鑰與公開路由，執行一次短推論……')
            reply = check_reply(conf, key)
            report('reply', reply, when)
            if reply:
                failed = ['回覆檢查']
    except (ConnectionError, ForeignListener) as lost:
        # 服務不是由這個部署監聽了：是程序檢查沒有通過，之後不再送任何請求。
        report_gone(conf, service_states(conf), process, when)
        raise RuntimeError(f'程序檢查沒有通過：{lost}') from None
    if failed:
        raise RuntimeError('、'.join(failed) + '沒有通過。')
    say('Chat Completion 最終文字回覆驗證通過。')


@contextlib.contextmanager
def services_kept(conf, when, engine_only=False):
    """啟動途中的檢查：服務不是由這個部署監聽了算程序檢查沒有通過，之後不再送任何請求。"""
    try:
        yield
    except (ConnectionError, ForeignListener) as lost:
        report_gone(conf, service_states(conf), [], when, engine_only)
        raise RuntimeError(f'程序檢查沒有通過：{lost}') from None


def start_and_check(conf, key, label, reply_may_fail=False):
    """啟動引擎，它的程序、模型與回覆檢查通過才啟動 Gateway，再檢查兩個服務與 Key；前一項沒過就丟例外。

    回傳回覆檢查的問題；reply_may_fail 為真時回覆沒過仍繼續。
    """
    def require(name, item, problems):
        report(item, problems, label)
        if problems:
            raise RuntimeError(name + '沒有通過。')

    since = start_backend(conf)
    try:
        with services_kept(conf, label, engine_only=True):
            found = service_states(conf)
            require('程序檢查', 'process', check_process(conf, found, engine_only=True))
            require('模型檢查', 'model', check_model(conf, key, found))
            say('執行一次短推論……')
            reply = check_reply(conf, key, BACKEND)
            if reply and reply_may_fail:
                report('reply', reply, label)
            else:
                require('回覆檢查', 'reply', reply)
                say('Chat Completion 最終文字回覆驗證通過。')
        try:
            start_gateway(conf)
        except OpenGateway as opened:
            require('Key 檢查', 'key', [('open', 'models', 'none', opened.status)])
        with services_kept(conf, label):
            found = service_states(conf)
            require('程序檢查', 'process', check_process(conf, found))
            require('Key 檢查', 'key', check_key(conf, key, found))
    except Exception:
        # 這次啟動的引擎不再監聽它的 port（監管程序可能還在收工作程序）：在原本的錯誤之前印出它的日誌。
        # 問不到狀態時不印，原本的錯誤照常丟出。
        with contextlib.suppress(Exception):
            if since is not None and service_states(conf)[0]['engine'][0] != 'listening':
                show_log('vllm' if conf.get('engine') == 'vllm' else 'llama', since)
        raise
    return reply


def close_open_gateway(conf):
    """restart 變更之前：Gateway 不檢查 Key 時說出原因、停止全部服務，以 3 結束。其他檢查結果留到啟動之後。"""
    try:
        keys = check_key(conf, None)
    except (ConnectionError, ForeignListener):
        return  # 查到一半不再由這個部署監聽：沒有看到不檢查 Key 的 Gateway
    if not (opened := [problem for problem in keys if problem[0] == 'open']):
        return
    report('key', opened)
    try:
        stop_services()
        say('已停止全部服務，設定與 API Key 保留。')
    except Exception:
        say('服務沒有全部停止，可能仍在執行。設定與 API Key 保留。')
    with contextlib.suppress(Exception):
        report_services(conf)
    sys.exit(3)


def download(conf, recheck=False):
    # 要在裝 filter 之前匯入：函式庫的 log handler 匯入後才存在。
    import huggingface_hub.utils.logging  # noqa: F401

    # 函式庫把下載站的警告直接印到 stderr，不經過最後的錯誤處理，所以在這裡遮掉 token。
    def hide_token(record):
        record.msg, record.args = shown(record.getMessage()), ()
        return True
    for handler in logging.getLogger('huggingface_hub').handlers:
        handler.addFilter(hide_token)
    token = HUB_TOKEN or None
    # 首次 deploy 停止服務之前，deploy_student_llama.sh 先做同樣的檢查：改的時候兩邊一起改。
    if re.search(r'[\s\x00-\x1f\x7f-\x9f]', HUB_TOKEN):
        raise ValueError('Hugging Face token 含有空白或控制字元，請重新設定。')
    if conf.get('engine') == 'vllm':
        say(f"下載／檢查 Transformers 模型：{conf['repo']}")
        conf['commit'], directory = hub_download.fetch(
            MODELS, conf['repo'], conf['revision'], token, say, recheck=recheck)
        conf['path'] = str(transformers_directory(directory))
        return
    say(f"下載／檢查：{conf['repo']} / {conf['file']}")
    commit, path = hub_download.fetch(MODELS, conf['repo'], conf['revision'], token, say, conf['file'], recheck)
    check_gguf_header(path)
    conf['commit'], conf['path'] = commit, str(path)


def check_gguf_header(path):
    with path.open('rb') as f:
        header = f.read(8)
    if len(header) != 8 or header[:4] != b'GGUF' or struct.unpack('<I', header[4:])[0] not in (2, 3):
        raise ValueError('模型檔不是支援的 GGUF v2/v3；請確認檔案已完整寫入。')


def transformers_directory(path, allowed_roots=()):
    path = Path(path).resolve(strict=True)
    if not path.is_dir():
        raise ValueError('vLLM 需要含有 config.json、tokenizer 與 safetensors 權重的模型目錄。')
    cfg_path = path / 'config.json'
    if not cfg_path.is_file():
        raise ValueError('模型目錄缺少 config.json。')
    if allowed_roots:
        # Validate linked tokenizers, templates and shards before starting a local model.
        for folder, dirs, files in os.walk(path):
            for name in dirs + files:
                item = Path(folder) / name
                if item.is_symlink():
                    dest = item.resolve(strict=True)
                    if not any(root in dest.parents for root in allowed_roots) or not dest.is_file():
                        raise ValueError('模型目錄的連結必須指向同一模型儲存區的檔案。')
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    if not isinstance(cfg, dict) or not (cfg.get('model_type') or cfg.get('architectures')):
        raise ValueError('模型的 config.json 缺少 Transformers 架構。')
    tokenizers = ['tokenizer.json', 'tokenizer.model', 'spiece.model', 'tekken.json', 'vocab.txt']
    def nonempty(file):
        return file.is_file() and file.stat().st_size > 0
    if not (any(nonempty(path / name) for name in tokenizers) or any(nonempty(file) for file in path.glob('*.tiktoken'))
            or (nonempty(path / 'vocab.json') and nonempty(path / 'merges.txt'))):
        raise ValueError('模型目錄缺少 tokenizer 檔案。')
    weights = sorted(path.glob('*.safetensors'))
    if not weights:
        raise ValueError('模型目錄缺少 .safetensors 權重。')
    index = path / 'model.safetensors.index.json'
    if index.exists():
        if not index.is_file():
            raise ValueError('safetensors 索引必須是一般檔案。')
        mapping = json.loads(index.read_text(encoding='utf-8')).get('weight_map')
        if not isinstance(mapping, dict) or not mapping or not set(mapping.values()).issubset({p.name for p in weights}):
            raise ValueError('safetensors 索引不完整或缺少對應的權重分片。')
    # Sharded HF filenames include both the shard number and the total count.
    shard_sets = {}
    for weight in weights:
        m = re.fullmatch(r'(.+)-(\d{5})-of-(\d{5})\.safetensors', weight.name)
        if m:
            shard_sets.setdefault((m[1], int(m[3])), set()).add(int(m[2]))
        if not weight.is_file():
            raise ValueError('safetensors 權重必須是可讀的一般檔案。')
        with weight.open('rb') as handle:
            size = int.from_bytes(handle.read(8), 'little')
            payload_size = os.fstat(handle.fileno()).st_size - 8 - size
            if not 0 < size <= 100_000_000 or payload_size < 0:
                raise ValueError(f'safetensors 權重標頭或檔案長度不符：{weight.name}')
            metadata = json.loads(handle.read(size))
        if not isinstance(metadata, dict):
            raise ValueError(f'safetensors 權重標頭無效：{weight.name}')
        ranges = []
        for tensor, info in metadata.items():
            if tensor == '__metadata__':
                continue
            offsets = info.get('data_offsets') if isinstance(info, dict) else None
            if not isinstance(offsets, list) or len(offsets) != 2 or not all(type(n) is int for n in offsets) or not 0 <= offsets[0] <= offsets[1]:
                raise ValueError(f'safetensors 權重位移無效：{weight.name}')
            ranges.append(offsets)
        end = 0
        for begin, next_end in sorted(ranges):
            if begin != end:
                raise ValueError(f'safetensors 權重資料不連續：{weight.name}')
            end = next_end
        if not ranges or end != payload_size:
            raise ValueError(f'safetensors 權重尚未完整寫入：{weight.name}')
    if any(numbers != set(range(1, total + 1)) for (_, total), numbers in shard_sets.items()):
        raise ValueError('safetensors 權重缺少分片。')
    return path


def existing_model_path(value, engine, source):
    path = Path(value)
    legacy_vault = source == 'vault'
    path_var = 'VAULT_MODEL_PATH' if legacy_vault else 'LOCAL_MODEL_PATH'
    if not path.is_absolute() or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f'{path_var} 請填伺服器上模型的絕對路徑。')
    if legacy_vault and (VAULT not in path.parents or '..' in path.parts or '\\' in value):
        raise ValueError('舊版 VAULT_MODEL_PATH 必須在 /vault/ 內。')
    try:
        resolved = path.resolve(strict=True)
        if resolved == Path('/'):
            raise ValueError('請指定模型所在的目錄或檔案。')
        if legacy_vault and VAULT.resolve(strict=True) not in resolved.parents:
            raise ValueError('舊版 Vault 模型連結的目標必須在 /vault/ 內。')
        if engine == 'vllm':
            roots = [VAULT.resolve(strict=True)] if legacy_vault else [resolved]
            # Standard Hugging Face snapshots keep their immutable blobs beside snapshots/.
            if not legacy_vault and resolved.parent.name == 'snapshots':
                blobs = resolved.parent.parent / 'blobs'
                if blobs.is_dir() and not blobs.is_symlink():
                    roots.append(blobs)
            return str(transformers_directory(resolved, roots))
        if path.suffix.lower() != '.gguf' or (legacy_vault and resolved.suffix.lower() != '.gguf'):
            raise ValueError('llama.cpp 請選擇 .gguf 模型檔。')
        # An ordinary HF cache snapshot may point a named GGUF at an extensionless blob.
        check_single_gguf(path.name)
        check_single_gguf(resolved.name)
        if not resolved.is_file():
            raise ValueError('GGUF 路徑必須指向可讀的一般檔案。')
        check_gguf_header(resolved)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f'讀不到模型 {path}；請確認伺服器的路徑、掛載與檔案權限。') from exc
    return str(resolved)


def gateway_kind(conf):
    # Older managed deployments used Nginx and did not store this field.
    return conf.get('gateway_kind', 'nginx') if conf else 'caddy'


def runtime_config(conf, use_overrides=False):
    result = dict(conf or {})
    values = [('public_port', 'PUBLIC_PORT', 18081, 65535),
              ('private_port', 'PRIVATE_PORT', 18080, 65535),
              ('gpu_layers', 'N_GPU_LAYERS', 999, 999),
              ('body_limit', 'BODY_LIMIT_BYTES', 4194304, 1073741824),
              ('connect_timeout', 'CONNECT_TIMEOUT_SECONDS', 20, 600),
              ('response_timeout', 'RESPONSE_TIMEOUT_SECONDS', 3600, 86400),
              ('shutdown_grace', 'SHUTDOWN_GRACE_SECONDS', 20, 600)]
    for field, env, fallback, upper in values:
        raw = os.getenv(env, '') if use_overrides else ''
        raw = raw or str(result.get(field, fallback))
        if not raw.isdecimal() or not 1 <= int(raw) <= upper:
            raise ValueError(f'{env} 必須是 1–{upper} 的整數。')
        result[field] = int(raw)
    if min(result['public_port'], result['private_port']) < 1024:
        raise ValueError('PUBLIC_PORT 與 PRIVATE_PORT 請使用 1024–65535。')
    if result['public_port'] == result['private_port']:
        raise ValueError('公開 Port 與 Backend Port 不可相同。')
    result['gateway_bind'] = (os.getenv('GATEWAY_BIND', '') if use_overrides else '') or result.get('gateway_bind', '0.0.0.0')
    if result['gateway_bind'] not in ('127.0.0.1', '0.0.0.0'):
        raise ValueError('GATEWAY_BIND 只接受 127.0.0.1 或 0.0.0.0。')
    result['gateway_kind'] = (os.getenv('GATEWAY_KIND', '') if use_overrides else '') or gateway_kind(conf)
    if result['gateway_kind'] not in ('caddy', 'nginx'):
        raise ValueError('GATEWAY_KIND 只接受 caddy 或 nginx。')
    if result['gateway_kind'] == 'nginx':
        result.setdefault('gateway_binary', shutil.which('nginx') or '/usr/sbin/nginx')
    if result.get('engine') == 'vllm' and use_overrides:
        gib = os.getenv('VLLM_KV_CACHE_GIB', '')
        if gib == 'auto':
            result.pop('vllm_kv_cache_bytes', None)
        elif gib:
            if not re.fullmatch(r'[0-9]{1,4}', gib) or not 1 <= int(gib) <= 1024:
                raise ValueError('VLLM_KV_CACHE_GIB 請填 1–1024 的整數（GiB），或填 auto。')
            result['vllm_kv_cache_bytes'] = int(gib) * 1024**3
        utilization = os.getenv('VLLM_GPU_MEMORY_UTILIZATION', '')
        if utilization:
            if not re.fullmatch(r'[01](?:\.[0-9]+)?', utilization) or not 0 < float(utilization) <= 1:
                raise ValueError('VLLM_GPU_MEMORY_UTILIZATION 必須大於 0 且不超過 1，例如 0.80。')
            result['vllm_memory_utilization'] = float(utilization)
    return result


def activate_runtime(conf):
    global BACKEND, GATEWAY
    BACKEND, GATEWAY = conf['private_port'], conf['public_port']


def live_gateways():
    return [kind for kind in ('nginx', 'caddy') if owned(kind)]


def audit_module():
    import nginx_audit
    return nginx_audit


def nginx_audit(installed_only=False, require_running=False):
    module = audit_module()
    report, code = module.audit(require_running=require_running, installed_only=installed_only)
    report_path = APP / 'logs/nginx-audit.json'
    write_json(report_path, report)
    if code:
        if report['overall'] == 'UNKNOWN_RUNTIME':
            installed = report.get('installed', {}).get('status', 'UNKNOWN')
            running = report.get('running', {})
            status = running.get('status', 'UNKNOWN')
            errors = running.get('inspection_errors', 'UNKNOWN')
            raise RuntimeError(f'Nginx 執行中程序稽核未完成：UNKNOWN_RUNTIME；已安裝套件={installed}，'
                               f'執行中程序={status}，/proc 檢查錯誤={errors}。詳見 {report_path}。'
                               '容器權限可能限制讀取 /proc；未把 UNKNOWN 視為通過。'
                               '可改用 Caddy，或請管理者確認程序檢查權限。')
        raise RuntimeError('Nginx 未通過已查核安全基準：' + report['overall'] + f'；詳見 {report_path}。可改用 Caddy，或先處理原廠套件來源／版本。')
    return report

def reject_unmanaged_nginx():
    master = owned('nginx')
    root_pid = master['pid'] if master else None
    for entry in Path('/proc').glob('[0-9]*'):
        try:
            if (entry / 'comm').read_text().strip() != 'nginx':
                continue
            pid = int(entry.name)
            cursor, visited = pid, set()
            while cursor > 1 and cursor not in visited and cursor != root_pid:
                visited.add(cursor)
                text = Path(f'/proc/{cursor}/stat').read_text()
                cursor = int(text[text.rfind(')') + 2:].split()[1])
            if cursor != root_pid:
                raise RuntimeError('發現非本腳本管理的 Nginx 程序；為避免套件升級影響其他服務，請先由原管理方式處理，或選 Caddy。')
        except (FileNotFoundError, ProcessLookupError):
            continue


def package_command(command):
    environment = clean_env()
    environment.update(DEBIAN_FRONTEND='noninteractive', NEEDRESTART_MODE='l', LC_ALL='C')
    with (APP / 'logs/package-install.log').open('ab') as log:
        result = subprocess.run(command, stdout=log, stderr=log, env=environment)
    if result.returncode:
        raise RuntimeError('原廠套件安裝／更新失敗；這一步沒有停止或啟動服務，詳見 logs/package-install.log。')


@contextlib.contextmanager
def block_package_service_actions():
    # Package maintainer scripts must not restart either our old server or an
    # unrelated service. Restore an existing policy byte-for-byte afterward.
    policy = Path('/usr/sbin/policy-rc.d')
    package_lock = Path('/workspace/cantus-package-install.lock').open('a')
    try:
        fcntl.flock(package_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        package_lock.close()
        raise RuntimeError('另一份課堂部署正在更新系統套件；請稍後重試，這一步沒有停止或啟動服務。') from None
    existed = policy.exists() or policy.is_symlink()
    link = os.readlink(policy) if policy.is_symlink() else None
    metadata = policy.lstat() if existed else None
    original = policy.read_bytes() if existed and link is None else None
    installed = f'#!/bin/sh\n# Temporary Cantus policy for {APP}\nexit 101\n'.encode()
    backup = APP / 'tmp/policy-rc.d.backup.json'
    if backup.exists():
        package_lock.close()
        raise RuntimeError(f'發現上次中斷的套件服務策略備份：{backup}。請管理者依備份恢復 /usr/sbin/policy-rc.d 後移除備份，再重跑。')
    import base64
    write_json(backup, {'existed': existed, 'symlink': link,
                       'content_base64': base64.b64encode(original).decode() if original is not None else None,
                       'mode': metadata.st_mode & 0o7777 if metadata else None,
                       'uid': metadata.st_uid if metadata else None,
                       'gid': metadata.st_gid if metadata else None})
    temp = policy.with_name('.cantus-policy-' + secrets.token_hex(8))
    temp.write_bytes(installed)
    temp.chmod(0o755)
    os.replace(temp, policy)
    try:
        yield
    finally:
        try:
            if policy.is_symlink() or policy.read_bytes() != installed:
                raise RuntimeError('套件安裝期間 policy-rc.d 被其他程序修改；未覆寫該檔，原策略備份保留在 tmp/policy-rc.d.backup.json。')
            if not existed:
                policy.unlink()
            elif link is not None:
                temp.symlink_to(link)
                os.replace(temp, policy)
            else:
                temp.write_bytes(original)
                os.chmod(temp, metadata.st_mode & 0o7777)
                os.chown(temp, metadata.st_uid, metadata.st_gid)
                os.replace(temp, policy)
            backup.unlink()
        finally:
            package_lock.close()


def install_venv_package():
    if not shutil.which('apt-get'):
        raise RuntimeError('範本缺少 python3-venv 且沒有 apt-get；請安裝對應 Python 的 venv／ensurepip，或使用支援 apt 的 Debian／Ubuntu 準備流程。')
    options = ['-o', 'Acquire::AllowInsecureRepositories=false',
               '-o', 'Acquire::AllowDowngradeToInsecureRepositories=false',
               '-o', 'APT::Get::AllowUnauthenticated=false']
    package_command(['apt-get', *options, 'update'])
    with block_package_service_actions():
        package_command(['apt-get', *options, 'install', '-y', '--no-install-recommends', 'python3-venv'])


def install_nginx():
    module = audit_module()
    release = module.os_release()
    baseline = module.VENDOR_BASELINES.get((release.get('ID'), release.get('VERSION_ID')))
    if not baseline or not shutil.which('apt-get'):
        raise RuntimeError('此 OS 不在已查核 Nginx 套件基準內。請使用 Caddy，或由管理者建立並驗證原廠安全基準。')
    reject_unmanaged_nginx()
    existing = shutil.which('nginx')
    if existing:
        package = module.find_package(Path(existing).resolve())
        if not package or not re.fullmatch(baseline[2], package['version']):
            raise RuntimeError('現有 Nginx 不是已查核的原廠套件系譜；不覆寫自訂／PPA binary，請使用 Caddy 或人工處理。')
    options = ['-o', 'Acquire::AllowInsecureRepositories=false',
               '-o', 'Acquire::AllowDowngradeToInsecureRepositories=false',
               '-o', 'APT::Get::AllowUnauthenticated=false']
    say('更新原廠 Nginx 套件索引與安全修補；舊服務保持執行……')
    package_command(['apt-get', *options, 'update'])
    global_policy = module.run(['apt-cache', 'policy'])
    if not global_policy or global_policy.returncode:
        raise RuntimeError('無法驗證 apt 原廠來源。')
    releases = module.release_indexes(global_policy.stdout)
    codename, minimum, lineage = baseline
    vendor = 'Ubuntu' if release['ID'] == 'ubuntu' else 'Debian'
    codenames = {codename, codename + '-security', codename + '-updates'}
    packages = {'nginx'}
    installed = module.nginx_source_packages()
    if installed is None:
        raise RuntimeError('無法讀取 Nginx 相依模組套件狀態。')
    packages.update(item['name'] for item in installed)
    specifications = []
    for package in sorted(packages):
        policy = module.run(['apt-cache', 'policy', package])
        if not policy or policy.returncode:
            raise RuntimeError('無法驗證 Nginx 套件候選版本。')
        versions = re.findall(r'^\s+(?:\*\*\*\s+)?(\S+)\s+[0-9]+\s*$', policy.stdout, re.MULTILINE)
        accepted = []
        for version in versions:
            if not re.fullmatch(lineage, version) or not module.version_meets(version, minimum):
                continue
            indexes = module.package_indexes(policy.stdout, version)
            if any(releases.get(index, {}).get('o') == vendor and releases.get(index, {}).get('n') in codenames for index in indexes):
                accepted.append(version)
        if not accepted:
            raise RuntimeError(f'{package} 找不到達安全基準的原廠版本；停止部署且保留舊服務。')
        selected = accepted[0]
        for version in accepted[1:]:
            if module.version_meets(version, selected):
                selected = version
        specifications.append(package + '=' + selected)
    with block_package_service_actions():
        package_command(['apt-get', *options, '-o', 'Dpkg::Options::=--force-confold',
                         'install', '-y', '--no-install-recommends', *specifications])
    nginx_audit(installed_only=True)
    import pwd
    user = pwd.getpwnam('www-data')
    for folder in (APP / 'tmp/client', APP / 'tmp/proxy'):
        folder.mkdir(parents=True, exist_ok=True)
        os.chown(folder, user.pw_uid, user.pw_gid)
        folder.chmod(0o700)
    return str(Path(shutil.which('nginx')).resolve())


def install_caddy(conf):
    import platform
    import tarfile
    version = os.getenv('CADDY_VERSION') or conf.get('caddy_version', '2.11.9')
    if not re.fullmatch(r'2\.[0-9]+\.[0-9]+', version):
        raise ValueError('CADDY_VERSION 必須是明確版本，例如 2.11.9。')
    if tuple(int(part) for part in version.split('.')) < (2, 11, 9):
        raise ValueError('Caddy 版本低於 2026-11-20 已查核基準 2.11.9；請選 2.11.9 或較新版本並同步官方 SHA-256。')
    architecture = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(platform.machine())
    if not architecture:
        raise RuntimeError('Caddy 快速部署只支援 Linux AMD64 / ARM64。')
    reviewed = {
        'amd64': '5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb',
        'arm64': '5e377cff994fc9362a6fcf695c53f226cfca3a3ef85bd3a3687cf252d6310165',
    }
    digest = os.getenv('CADDY_SHA256_' + architecture.upper()) or (
        reviewed[architecture] if version == '2.11.9' else conf.get('caddy_archive_sha256', '') if version == conf.get('caddy_version') else '')
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('更換 Caddy 版本時，請同步填入該架構官方 CADDY_SHA256_AMD64 / ARM64。')
    asset = f'caddy_{version}_linux_{architecture}.tar.gz'
    archive = APP / 'cache' / asset
    url = f'https://github.com/caddyserver/caddy/releases/download/v{version}/{asset}'
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        say(f'下載 Caddy {version}（{architecture}）並比對已查核 SHA-256……')
        temporary = archive.with_suffix('.download')
        try:
            with build_opener().open(url, timeout=60) as response, temporary.open('wb') as output:
                shutil.copyfileobj(response, output)
            if hashlib.sha256(temporary.read_bytes()).hexdigest() != digest:
                raise RuntimeError('Caddy SHA-256 不符，拒絕執行下載內容。')
            temporary.replace(archive)
        finally:
            temporary.unlink(missing_ok=True)
    binary = APP / 'bin' / ('caddy-' + version)
    temporary = binary.with_suffix('.new')
    with tarfile.open(archive, 'r:gz') as bundle:
        member = bundle.getmember('caddy')
        if not member.isfile() or member.size > 268435456:
            raise RuntimeError('Caddy 官方 archive 結構異常。')
        try:
            with bundle.extractfile(member) as source, temporary.open('wb') as output:
                shutil.copyfileobj(source, output)
            temporary.chmod(0o700)
            result = subprocess.run([str(temporary), 'version'], capture_output=True, text=True, timeout=20,
                                    env=clean_env())
            if result.returncode or not result.stdout.startswith('v' + version + ' '):
                raise RuntimeError('Caddy binary 版本檢查失敗。')
            temporary.replace(binary)
        finally:
            # 解到一半的檔案不可占著剩下的空間；改名成功後已經沒有它。刪不掉時保留原本的錯誤。
            with contextlib.suppress(OSError):
                temporary.unlink()
    conf.update(caddy_version=version, caddy_archive_sha256=digest)
    write_json(APP / 'logs/caddy-install.json', {'version': version, 'architecture': architecture,
               'archive_sha256': digest, 'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
               'source': url, 'reviewed_on': '2026-11-20'})
    return str(binary)


def prepare_gateway(conf, install=False):
    if conf['gateway_kind'] == 'caddy':
        conf['gateway_binary'] = install_caddy(conf)
    elif install:
        conf['gateway_binary'] = install_nginx()
    else:
        nginx_audit(installed_only=True)
        conf['gateway_binary'] = str(Path(shutil.which('nginx')).resolve())


def gateway_path(conf):
    return APP / ('caddy/Caddyfile' if conf['gateway_kind'] == 'caddy' else 'nginx/nginx.conf')


def gateway_text(conf, rows):
    validate_rows(rows)
    public, private = conf['public_port'], conf['private_port']
    body, connect, response = conf['body_limit'], conf['connect_timeout'], conf['response_timeout']
    backend_key = vllm_backend_key() if conf.get('engine') == 'vllm' else None
    if conf['gateway_kind'] == 'caddy':
        upstream_auth = f'header_up Authorization "Bearer {backend_key}"' if backend_key else ''
        keys = '|'.join(key for _, key in rows)
        # Key alphabet excludes Caddyfile interpolation/control characters.
        return '''{
    admin off
    persist_config off
    auto_https off
    grace_period @@GRACE@@s
    servers {
        protocols h1
        timeouts {
            read_header 20s
            read_body 60s
            write 0s
            idle 120s
        }
    }
}
http://:@@PUBLIC@@ {
    bind @@BIND@@
    @unauthorized {
        # Caddy's header placeholder joins duplicate values with a comma.
        # Match that entire value: repeated Authorization fields cannot pass.
        not vars_regexp auth {http.request.header.Authorization} "^Bearer (?:@@KEYS@@)$"
    }
    @models {
        method GET
        path_regexp models ^/v1/models$
    }
    @inference {
        method POST
        path_regexp inference ^/v1/(chat/completions|completions)$
    }
    route {
        header Cache-Control no-store
        respond @unauthorized "Unauthorized" 401
        request_body {
            max_size @@BODY@@
        }
        reverse_proxy @models 127.0.0.1:@@PRIVATE@@ {
            @@UPSTREAM_AUTH@@
            transport http {
                dial_timeout @@CONNECT@@s
                response_header_timeout @@RESPONSE@@s
                read_timeout @@RESPONSE@@s
                write_timeout @@RESPONSE@@s
            }
        }
        reverse_proxy @inference 127.0.0.1:@@PRIVATE@@ {
            @@UPSTREAM_AUTH@@
            transport http {
                dial_timeout @@CONNECT@@s
                response_header_timeout @@RESPONSE@@s
                read_timeout @@RESPONSE@@s
                write_timeout @@RESPONSE@@s
            }
        }
        respond "Not Found" 404
    }
}
'''.replace('@@UPSTREAM_AUTH@@', upstream_auth).replace('@@BIND@@', conf.get('gateway_bind', '0.0.0.0')).replace('@@PUBLIC@@', str(public)).replace('@@PRIVATE@@', str(private)).replace('@@KEYS@@', keys).replace('@@BODY@@', str(body)).replace('@@CONNECT@@', str(connect)).replace('@@RESPONSE@@', str(response)).replace('@@GRACE@@', str(conf['shutdown_grace']))
    upstream_auth = f'"Bearer {backend_key}"' if backend_key else '$http_authorization'
    keys = '\n'.join(f'        "~^Bearer {key}$" "{ident}";' for ident, key in rows)
    return '''user www-data;
worker_processes auto;
daemon off;
pid /workspace/student-llm/run/nginx.pid;
error_log /workspace/student-llm/logs/nginx-error.log warn;
events { worker_connections 4096; }
http {
    default_type application/json;
    server_tokens off;
    map $http_authorization $classroom_id {
        default "";
@@KEYS@@
    }
    log_format classroom '$remote_addr $request_method $uri $status $request_time student=$classroom_id';
    access_log /workspace/student-llm/logs/nginx-access.log classroom;
    client_body_temp_path /workspace/student-llm/tmp/client;
    proxy_temp_path /workspace/student-llm/tmp/proxy;
    server {
        listen @@BIND@@:@@PUBLIC@@;
        server_name _;
        client_max_body_size @@BODY@@;
        proxy_http_version 1.1;
        proxy_connect_timeout @@CONNECT@@s;
        proxy_read_timeout @@RESPONSE@@s;
        proxy_send_timeout @@RESPONSE@@s;
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_cache off;
        proxy_next_upstream off;
        proxy_set_header Authorization @@UPSTREAM_AUTH@@;
        proxy_set_header Host $host;
        proxy_set_header Connection "";
        add_header Cache-Control "no-store" always;
        location = /v1/models {
            if ($request_method != GET) { return 405; }
            if ($classroom_id = "") { return 401; }
            proxy_pass http://127.0.0.1:@@PRIVATE@@;
        }
        location ~ ^/v1/(chat/completions|completions)$ {
            if ($request_method != POST) { return 405; }
            if ($classroom_id = "") { return 401; }
            proxy_pass http://127.0.0.1:@@PRIVATE@@;
        }
        location / { return 404; }
    }
}
'''.replace('/workspace/student-llm', str(APP)).replace('@@UPSTREAM_AUTH@@', upstream_auth).replace('@@BIND@@', conf.get('gateway_bind', '0.0.0.0')).replace('@@PUBLIC@@', str(public)).replace('@@PRIVATE@@', str(private)).replace('@@KEYS@@', keys).replace('@@BODY@@', str(body)).replace('@@CONNECT@@', str(connect)).replace('@@RESPONSE@@', str(response))


def gateway_config(conf, rows, candidate=False):
    destination = gateway_path(conf)
    if candidate:
        destination = destination.with_name(destination.name + '.candidate')
    write_private(destination, gateway_text(conf, rows))
    if conf['gateway_kind'] == 'caddy':
        command = [conf['gateway_binary'], 'validate', '--config', str(destination), '--adapter', 'caddyfile']
    else:
        command = [conf['gateway_binary'], '-p', str(APP) + '/', '-c', str(destination), '-t']
    result = subprocess.run(command, capture_output=True, text=True, timeout=30, env=clean_env())
    write_private(APP / 'logs/gateway-config-test.log', result.stdout + result.stderr)
    if result.returncode:
        raise RuntimeError('Gateway 設定驗證失敗，這一步沒有停止或啟動服務，詳見私有 logs/gateway-config-test.log。')
    return destination


def stop_services(backends=True):
    """停止 Gateway，backends 時連同引擎；刪除它們的紀錄與引擎讀的 Key 副本。"""
    end_services('gateway', *(['engine'] if backends else []))
    for kind in ('nginx', 'caddy', *(('llama', 'vllm') if backends else ())):
        (APP / f'run/{kind}.json').unlink(missing_ok=True)
    if backends:
        ENGINE_KEY.unlink(missing_ok=True)


def start_gateway(conf, audit=True):
    kind = conf['gateway_kind']
    if owned(kind):
        return
    if live_gateways():
        raise RuntimeError('另一個受管理 Gateway 仍在執行；拒絕同時啟動。')
    if kind == 'caddy':
        command = [conf['gateway_binary'], 'run', '--config', str(gateway_path(conf)), '--adapter', 'caddyfile']
    else:
        command = [conf['gateway_binary'], '-p', str(APP) + '/', '-c', str(gateway_path(conf))]
    spawn(kind, command)
    wait_for(kind, GATEWAY, '/v1/models', 401)
    if kind == 'nginx' and audit:
        nginx_audit(require_running=True)


def restore_state(old, rows, was_llama, was_gateway, snapshots, engine=True):
    """engine 為假時不停引擎，也不重新驗證它。"""
    stop_services(engine)
    for path, content in snapshots.items():
        if content is None:
            path.unlink(missing_ok=True)
        else:
            write_private(path, content)
    old = runtime_config(old)
    activate_runtime(old)
    if was_llama:
        start_backend(old)
    if was_gateway:
        # Legacy binary/config paths remain available for an explicit rollback.
        start_gateway(old, audit=False)
    if engine and was_llama and was_gateway:
        verify(old, rows, 'earlier')


def gateway_snapshots():
    paths = [APP / 'nginx/nginx.conf', APP / 'caddy/Caddyfile']
    return {path: path.read_text() if path.exists() else None for path in paths}


def store_keys(rows):
    validate_rows(rows)
    if not CLASSROOM:
        if len(rows) != 1:
            raise ValueError('學生版只管理一把 API Key。')
        write_private(KEY, rows[0][1] + '\n')
        return
    output = io.StringIO(newline='')
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow(['student_id', 'api_key'])
    writer.writerows(rows)
    write_private(ROSTER, output.getvalue())
    write_private(KEY, ''.join(key + '\n' for _, key in rows))


def usable_key():
    """單一 API Key 檔裡去掉前後空白的 Key。不能用或讀不到就丟出例外，檔案留在原處。"""
    try:
        # 不是一般檔案（資料夾、FIFO、指向不存在的 link）時不開啟它。
        found = USABLE_KEY.fullmatch(KEY.read_bytes()) if KEY.is_file() else None
    except OSError:
        raise RuntimeError(f'讀不到 API Key 檔：{KEY}。檔案與服務都沒有變動。') from None
    if not found:
        raise ValueError(f'API Key 檔的內容不能用：{KEY}。它必須是一行英文字母、數字、- 或 _。檔案與服務都沒有變動。')
    return found[1].decode('ascii')


def read_keys(create=False):
    if not CLASSROOM:
        if not KEY.exists():
            if not create:
                raise ValueError('找不到 API Key；請先完成部署。')
            store_keys([('teacher', 'sk-' + secrets.token_urlsafe(32))])
        rows = [('teacher', usable_key())]
        validate_rows(rows)
        return rows
    if KEY.exists() != ROSTER.exists():
        raise ValueError('api-keys.txt 與 student-keys.csv 只有一份存在；不覆寫既有金鑰，請檢查備份。')
    if not KEY.exists():
        if not create:
            raise ValueError('找不到班級金鑰；請先完成部署。')
        count = positive('STUDENT_COUNT', 40, 500)
        rows = [('teacher', 'sk-' + secrets.token_urlsafe(32))]
        rows += [(f'student-{i:02d}', 'sk-' + secrets.token_urlsafe(32)) for i in range(1, count + 1)]
        store_keys(rows)
        return rows
    with ROSTER.open(newline='', encoding='utf-8') as handle:
        reader = csv.reader(handle)
        if next(reader, None) != ['student_id', 'api_key']:
            raise ValueError('student-keys.csv 欄位不符；保留原檔。')
        rows = list(reader)
    if any(len(row) != 2 for row in rows):
        raise ValueError('student-keys.csv 資料格式錯誤。')
    rows = [(row[0], row[1]) for row in rows]
    validate_rows(rows)
    if KEY.read_bytes() != ''.join(key + '\n' for _, key in rows).encode():
        raise ValueError('兩份金鑰檔不一致（包含 CRLF 或空白差異）；保留原檔，不自動覆寫。')
    KEY.chmod(0o600)
    ROSTER.chmod(0o600)
    return rows


def clean_env():
    environment = {k: v for k, v in os.environ.items()
                   if k not in ('VLLM_API_KEY', 'HF_TOKEN', 'HUGGING_FACE_HUB_TOKEN', 'LLAMA_API_KEY', 'CLASS_LLM_API_KEY', 'OPENAI_API_KEY')
                   and not k.startswith('LLAMA_ARG_')}
    environment['XDG_DATA_HOME'] = str(APP / 'data')
    environment['XDG_CONFIG_HOME'] = str(APP / 'caddy')
    return environment


def announce(conf, rows):
    answer('')
    answer(f"部署完成；Model：{conf['name']}；引擎：{conf.get('engine', 'llama.cpp')}；Gateway：{conf['gateway_kind']}")
    answer(f"本機 Base URL：http://127.0.0.1:{conf['public_port']}/v1")
    if conf.get('engine') == 'vllm':
        answer(f'vLLM 後端日誌：{APP}/logs/vllm.log')
    if conf.get('base_url'):
        answer('你提供的公開 Base URL（尚未外部驗證）：' + conf['base_url'])
    answer(f"請將已驗證的 HTTPS 入口轉送至 Gateway HTTP {conf['public_port']}；後端不對外公開。若用雲端入口，取消互動式登入頁，複製實際 HTTPS 網址並加 /v1。")
    answer(f"Backend {conf['private_port']} 保持不公開。沒有 RPS/RPM 限流；硬體與槽位仍有限。")
    answer('Cantus 學生端 .env：OPENAI_BASE_URL 填已驗證的公開 HTTPS 網址；')
    answer('  OPENAI_MODEL=' + conf['name'] + '；OPENAI_API_KEY 填各人自己的 Key。')
    answer('服務管理（在自己的電腦執行）：risu status|restart|stop|verify <主機>')
    answer('Gateway 設定：' + str(gateway_path(conf)) + '（含金鑰，不要分享）')
    if CLASSROOM:
        answer(f'班級金鑰表：{ROSTER}（請勿整份分享給學生）')
        answer(f'單人 Key：bash {APP}/service.sh key student-01')
        answer('teacher 是分配標籤，沒有額外 API 管理權限。最後一行是老師的 API Key：')
        print(selected_key(rows, 'teacher'), flush=True)
    else:
        answer(f'API Key 檔案：{KEY}（內容不顯示）')


def change_keys(action, value, old, rows):
    if not CLASSROOM:
        raise ValueError('此管理動作只適用教師版。')
    changed, previous = list(rows), None
    if action == 'rotate-key':
        previous = selected_key(rows, value)
        changed = [(ident, 'sk-' + secrets.token_urlsafe(32) if ident == value else key) for ident, key in rows]
    else:
        if not value or not value.isdecimal() or not 1 <= int(value) <= 500:
            raise ValueError('add-students 後方請填新增學生數量（1–500）。')
        numbers = [int(ident.split('-')[1]) for ident, _ in rows if ident.startswith('student-')]
        first = max(numbers, default=0) + 1
        last = first + int(value) - 1
        if last > 500 or len(rows) + int(value) > 501:
            raise ValueError('本課腳本最多管理 500 個學生代號。')
        changed += [(f'student-{i:02d}', 'sk-' + secrets.token_urlsafe(32)) for i in range(first, last + 1)]
    validate_rows(changed)
    was_llama, was_gateway = bool(owned('llama') or owned('vllm')), bool(live_gateways())
    if not (was_llama and was_gateway):
        raise RuntimeError('修改金鑰前，請先用 restart 啟動服務並確認 verify 通過。')
    prepare_gateway(old, install=False)
    candidate = gateway_config(old, changed, candidate=True)
    snapshots = gateway_snapshots()
    say('新 Gateway 設定已驗證；現在更新金鑰並重新載入，進行中的請求會中斷。')
    try:
        stop_services()
        store_keys(changed)
        candidate.replace(gateway_path(old))
        start_backend(old)
        start_gateway(old)
        verify(old, changed, revoked=previous)
        write_json(CONFIG, old)
    except BaseException:
        say('新金鑰設定未通過；嘗試恢復原金鑰與服務……')
        # Stop new readers before restoring the two private key files.
        with contextlib.suppress(Exception): stop_services()
        store_keys(rows)
        try:
            restore_state(old, rows, was_llama, was_gateway, snapshots)
            say('原金鑰與服務已恢復。')
        except Exception:
            say('原金鑰檔已恢復，但服務恢復失敗；請檢查私有日誌後執行 restart。')
        raise
    if action == 'rotate-key':
        say(f'{value} 的新金鑰已生效；舊金鑰的推論與 Gateway 均已拒絕。')
        print(selected_key(changed, value), flush=True)
    else:
        say(f'已新增 student-{first:02d} 到 student-{last:02d}；既有金鑰均保留。')
        say('以 key student-XX 逐人查看；完整表格仍保存在 secrets/student-keys.csv。')


def main(action, value=None):
    saved = config()
    old = runtime_config(saved) if saved else None
    activate_runtime(runtime_config(saved))
    if action == 'key':
        if not CLASSROOM:
            raise ValueError('學生版金鑰保存在 secrets/api-key.txt。')
        print(selected_key(read_keys(), value), flush=True)
        return
    if action == 'status':
        status(old)
        return
    if action == 'check':
        # 在安裝依賴與下載之前：已保存的與這次要求的 port。
        check_ports(old, runtime_config(saved, use_overrides=True))
        return
    checks = {'compare': compare, 'check-saved': check_saved, 'check-restart': require_intact}
    if action in checks:
        checks[action](old, value)
        return
    if action == 'model-source':
        print(requested_source(saved))
        return
    if action == 'dependencies':
        install_venv_package()
        return
    if action == 'check-key':
        # 在安裝依賴與下載之前檢查：不能用的 Key 檔讓動作在這裡結束。首次部署沒有 Key 檔時留到之後建立。
        if old or KEY.exists():
            read_keys()
        if not old:  # 首次 deploy：停止任何服務之前，先查不花時間的輸入
            target = input_config(saved)
            check_context(target['context'])
            source = target['model_source']
            if source in ('local', 'vault'):
                existing_model_path(target[f'{source}_model_path'], target['engine'], source)
        return
    if action != 'deploy' and not old:
        raise RuntimeError('請先完成首次部署。')
    if action == 'open-gateway':
        close_open_gateway(old)
        return
    if action == 'verify':
        report_saved(old)
        try:
            rows = read_keys()
        except (OSError, RuntimeError, ValueError):
            rows = None
        verify(old, rows)
        # 四項檢查都通過之後再確認串流與 Nginx 稽核；沒有確認到只是警告。
        try:
            verify_stream(old, rows[0][1])
        except Exception as exc:
            say(f'警告：沒有確認串流回覆（SSE）：{error_text(exc)}')
        if old['gateway_kind'] == 'nginx':
            try:
                nginx_audit(require_running=True)
            except Exception as exc:
                say(f'警告：沒有確認 Nginx 的安全稽核：{error_text(exc)}')
        answer('本機驗證完成。公開 HTTPS 入口仍需從學生電腦驗證。')
        return
    if action in ('rotate-key', 'add-students'):
        change_keys(action, value, old, read_keys())
        return
    # restart 和設定相同的 deploy（compare 已通過）從保存的設定出發。
    reused = action == 'restart' or action == 'deploy' and bool(old)
    target = old.copy() if reused else input_config(saved)
    target['base_url'] = input_base_url(target)
    # Keep runtime settings across a switch, but never inherit the other source's model.
    model_fields = ('repo', 'file', 'revision', 'commit', 'path', 'local_model_path', 'vault_model_path', 'llama_options')
    previous_runtime = {k: v for k, v in (old or {}).items() if k not in model_fields}
    target = runtime_config({**previous_runtime, **target}, use_overrides=True)
    target.setdefault('model_source', 'huggingface')
    # A new configuration has no legacy engine to inherit.
    if not saved and not os.getenv('GATEWAY_KIND'):
        target['gateway_kind'] = 'caddy'
    for field, env, fallback, upper in [('context', 'CTX_SIZE', 8192, 1048576), ('parallel', 'PARALLEL', 2, 64)]:
        if os.getenv(env):
            target[field] = positive(env, fallback, upper)
        else:
            target.setdefault(field, fallback)
    check_context(target['context'])
    engine = target.setdefault('engine', 'llama.cpp')
    saved_binary = old if old and old.get('engine', 'llama.cpp') == engine else None
    if reused:
        pass  # 模型、路徑、執行檔與它的參數照用保存的
    elif engine == 'vllm':
        target.pop('llama_options', None)
        target['binary'] = vllm_binary(saved_binary, target)
        target['extra'] = []
    else:
        binary, help_text = server_binary(saved_binary)
        target['binary'] = binary
        target['extra'] = [flag for flag in ['--cont-batching', '--no-ui', '--no-slots'] if flag in help_text]
        # A model switch starts with fresh options.
        if action == 'switch' or (action == 'deploy' and
                any(k in os.environ for k in ('SPEC_MODE', 'MMPROJ_PATH'))):
            target['llama_options'] = requested_llama_options()
        options = target.get('llama_options', {})
        target['extra'].extend(llama_option_args(options, help_text))
    # 套件安裝、版本稽核與設定驗證都在停止舊服務之前；首次 deploy 之前留下的服務由腳本更早停止。
    prepare_gateway(target, install=action in ('deploy', 'switch'))
    source = target['model_source']
    if reused:
        pass  # 不查下載站，也不重做模型檔檢查
    elif source in ('local', 'vault'):
        field = 'local_model_path' if source == 'local' else 'vault_model_path'
        target['path'] = existing_model_path(target[field], engine, source)
        say(f"使用伺服器上已有的模型：{target['path']}")
    else:
        # 同一個倉庫而保存的模型和載入時不同：大小相符的檔案也比對內容。
        download(target, recheck=bool(old) and target['repo'] == old.get('repo') and model_state(old) != 'intact')
        # 要求的就是保存的 commit（倉庫與檔案也相同）：保存的 revision 維持原來的名稱。
        requested = (target['repo'], target.get('file'), target['revision'])
        if old and requested == (old.get('repo'), old.get('file'), old.get('commit')):
            target['revision'] = old['revision']
    rows = read_keys(create=not old)
    KEY.chmod(0o600)  # 只有改變部署的動作收緊權限；verify 與被拒絕的指令不改。
    if CLASSROOM and old and os.getenv('STUDENT_COUNT') and os.getenv('STUDENT_COUNT') != str(len(rows)-1):
        say('既有金鑰數保持不變；新增學生請用 add-students。')
    candidate = gateway_config(target, rows, candidate=True)
    snapshots = gateway_snapshots()
    was_llama, was_gateway = bool(owned('llama') or owned('vllm')), bool(live_gateways())
    memory_changed = old and engine == 'vllm' and any(
        target.get(field) != old.get(field) for field, _ in VLLM_MEMORY_SETTINGS
    )
    # llama-server 啟動時才讀 Key：Key 檔改過就要重啟它。
    key_changed = ENGINE_KEY.exists() and ENGINE_KEY.read_text().strip() != rows[0][1]
    # 沒有保存的設定時，還在執行的引擎不沿用。
    restart_backend = action in ('switch', 'restart') or not old or bool(
        target['private_port'] != old['private_port'] or memory_changed or key_changed
    )
    # 照保存的設定（重新）啟動引擎之前，在停止任何服務之前確認它起得來。
    if reused and (restart_backend or not was_llama):
        # 只檢查保存的那一個：LLAMA_SERVER_BIN、VLLM_BIN 不取代它。
        if engine == 'vllm':
            check_vllm(target['binary'], target, saved=True)
        else:
            check_server(target['binary'], saved=True)
    try:
        interrupts = was_gateway or (restart_backend and was_llama)
        if action == 'restart':  # 腳本在操作之前由程序判斷的狀態
            interrupts = os.environ.get('RISU_EARLIER') != 'stopped'
        if interrupts:
            checked = 'Gateway' if reused and was_llama and not restart_backend else '模型與 Gateway'
            say(f'{checked} 預檢已完成；現在切換服務，進行中的請求會中斷。')
        stop_services(restart_backend)
        candidate.replace(gateway_path(target))
        activate_runtime(target)
        if action == 'restart':
            reply = start_and_check(target, rows[0][1], 'saved', reply_may_fail=True)
        else:
            reply = start_and_check(target, rows[0][1], 'requested')
        if not reply:  # 只有 restart 會帶著沒過的回覆回來：服務留著，不寫設定
            try:
                write_json(CONFIG, target)
            except OSError as exc:
                if action != 'restart':
                    raise
                say(f'警告：服務已通過檢查，但存不了這次的設定（{error_text(exc)}）；保存的設定和之前一樣。')
    except BaseException:
        if action == 'restart' or not old:  # 不回到原狀：停止全部，什麼都不再啟動
            if not old:
                say('部署沒有完成，正在停止服務……')
            try:
                stop_services()
                told = (['重新啟動沒有成功；已停止全部服務，設定與 API Key 保留。'] if old else
                        ['部署沒有完成；這種部署現在沒有服務在執行。', '排除原因後，再執行一次 risu deploy。'])
            except Exception:
                told = (['重新啟動沒有成功；服務沒有全部停止，可能仍在執行。設定與 API Key 保留。'] if old else
                        ['服務沒有全部停止，可能仍在執行；API Key 仍保留。', '看現在的狀態：risu status'])
            for line in told:
                say(line)
            if action == 'restart':
                with contextlib.suppress(Exception):
                    report_services(target)
            raise
        say('新設定未通過，嘗試恢復原設定與服務狀態……')
        try:
            # 這次沒有動過的引擎，保存的檔案不完好時停了就啟動不回來：不停它。
            stop_engine = (restart_backend or not was_llama
                           or (model_state(old), executable_state(old)) == ('intact', 'intact'))
            restore_state(old, rows, was_llama, was_gateway, snapshots, stop_engine)
            if was_llama:
                say('推論引擎已重新載入已保存的模型；目前的狀態請看 risu status。' if stop_engine else '原服務狀態已恢復。')
            else:
                say('原設定已恢復；引擎沒有啟動。要啟動請執行 risu restart。')
        except Exception:
            say('服務恢復失敗；原設定與金鑰仍保留，請檢查私有日誌。')
        raise
    if reply:
        say('服務已重新啟動並留著執行，但沒有得到可用的回覆。')
        with contextlib.suppress(Exception):
            report_services(target)
        sys.exit(1)
    announce(target, rows)


def verify_stream(conf, key):
    payload = {'model': conf['name'], 'messages': [{'role': 'user', 'content': 'Reply OK'}],
               'max_tokens': 32, 'stream': True}
    headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream'}
    req = Request(f'http://127.0.0.1:{GATEWAY}/v1/chat/completions',
                  data=json.dumps(payload).encode(), headers=headers)
    req.add_unredirected_header('Authorization', 'Bearer ' + key)
    saw_data, saw_done = False, False
    require_listeners(GATEWAY)

    def expired(*_):
        raise TimeoutError('SSE 測試超時。')
    # 整個串流的上限：單次讀取的逾時管不到一行一行慢慢送來的回覆。
    signal.signal(signal.SIGALRM, expired)
    signal.alarm(limits.limit('RISU_ANSWER_LIMIT_SECONDS'))
    try:
        with HTTP.open(req) as response:
            if response.status != 200 or 'text/event-stream' not in response.headers.get('Content-Type', '').lower():
                raise RuntimeError('SSE 回應狀態或 Content-Type 不正確。')
            for raw in response:
                if not raw.startswith(b'data:'):
                    continue
                data = raw[5:].strip()
                if data == b'[DONE]':
                    saw_done = True
                    break
                if data:
                    event = json.loads(data)
                    for choice in event.get('choices', []):
                        delta = choice.get('delta') or {}
                        saw_data = saw_data or any(isinstance(delta.get(field), str) and delta[field]
                                                   for field in ('content', 'reasoning_content', 'reasoning'))
    finally:
        signal.alarm(0)
    if not (saw_data and saw_done):
        raise RuntimeError('未收到 SSE 文字事件及 [DONE]；不視為完整串流成功。')
    say('SSE 串流事件與結束訊號驗證通過；公開入口仍需從學生端確認即時送達。')


if __name__ == '__main__':
    atexit.register(collect_ended_children)
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['deploy', 'switch', 'restart', 'status', 'check', 'compare', 'check-saved', 'check-restart', 'open-gateway', 'check-key', 'dependencies', 'model-source', 'verify', 'key', 'rotate-key', 'add-students'])
    parser.add_argument('value', nargs='?')
    args = parser.parse_args()
    if args.action in ('key', 'rotate-key', 'add-students') and not args.value:
        parser.error(args.action + ' 需要學生代號或人數。')
    if args.action not in ('compare', 'check-saved', 'check-restart', 'key', 'rotate-key', 'add-students') and args.value:
        parser.error('此動作不接受第二個參數。')
    os.umask(0o077)
    try:
        with contextlib.suppress(Exception): HIDDEN.append(usable_key())
        main(args.action, args.value)
    except KeyboardInterrupt:
        print('\n已中止。', file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        detail = shown(error_text(exc))
        sensitive = [os.getenv('CLASS_LLM_API_KEY', ''), os.getenv('OPENAI_API_KEY', '')]
        for secret in sensitive:
            if secret:
                detail = detail.replace(secret, '[REDACTED]')
        print('[ERROR] ' + detail, file=sys.stderr)
        sys.exit(1)
