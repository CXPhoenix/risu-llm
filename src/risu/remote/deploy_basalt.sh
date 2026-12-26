#!/usr/bin/env bash
# RISU：在 Remote Host 上部署 Basalt（https://github.com/jesdga95/basalt）。
# 用法：deploy_basalt.sh [deploy|switch|status|verify|restart|stop]
# 要由 runnable_script() 和 operation.sh、processes.sh、settings.sh 組在一起執行，不能單獨執行。
# 設定一律由環境變數傳入；留白代表沿用已保存的設定。
#   MODEL_SOURCE=local        LOCAL_MODEL_PATH=/abs/model.basalt
#   MODEL_SOURCE=huggingface  MODEL_REPO=owner/repo  MODEL_FILE=name.basalt  [HF_REVISION=main]
#   MODEL_NAME（API 的模型名稱） CTX_SIZE（max-context）
#   PUBLIC_PORT（Gateway，預設 18081） PRIVATE_PORT（Basalt，只綁 loopback，預設 18080）
#   BASALT_HOME（已安裝的 Basalt 資料夾；留白則尋找，找不到就下載釘住版本的官方 release）
#   RISU_*_SECONDS（時間限制，見下方）；診斷用的 limits 動作只印出這些秒數
# Gateway 是 Caddy：它完整比對 Bearer Key、限制方法與路徑，再轉給只綁 loopback 的 Basalt。
# v0.1.0 只支援 x86_64。
set +ax
set -Eeuo pipefail
umask 077
# API Key、token、引擎的回應與未遮蔽的訊息只留在這支腳本裡，不經環境變數交給它啟動的程式。
export -n API_KEY HF_TOKEN HUGGING_FACE_HUB_TOKEN HUB_TOKEN reply text ANSWER refusals bad

ACTION="${1:-deploy}"
APP=/workspace/basalt-llm
CONFIG=''   # 這次啟動的設定檔
LOST=''     # 檢查途中服務不是由這個部署監聽了
SAVED="$APP/risu.env"
KEY="$APP/secrets/api-key.txt"
ENGINE_KEY="$APP/secrets/engine-api-key.txt"   # Basalt 讀的副本：去掉頭尾空白的 Key，每次啟動重寫，stop 移除
PIDFILE="$APP/run/basalt.pid"
LOG="$APP/logs/basalt.log"
CADDYFILE="$APP/caddy/Caddyfile"
CADDY_PIDFILE="$APP/run/caddy.pid"
CADDY_LOG="$APP/logs/caddy.log"

# 釘住的官方 release 與其 SHA-256（取自該 release 的 release.json，2026-12-22）。
BASALT_VERSION=0.10.0
BASALT_SHA256_AMD64=9770620da927d1cb6e6d3e0a5235f04f3cd12d49457ae837060ded0833251392
# 下載模型用的 huggingface-hub，由 uv 裝在它的工具環境。
HUB_VERSION=2.8.0
# Ubuntu 22.04 這類 glibc 低於 2.38 的主機：官方預先編譯版無法直接執行。做法是把 Ubuntu 24.04 的
# glibc 與 libstdc++ 解到私有目錄，再用 patchelf 讓 Basalt 的執行檔改用它們；不動系統的函式庫。
SYSROOT_URL=https://archive.ubuntu.com/ubuntu/pool/main/g
LIBC_DEB=glibc/libc6_2.39-0ubuntu8.13_amd64.deb
LIBC_SHA256=e6fe66bfd5bbb40043020611458689937464965f928832128bb952deb6c4e37f
LIBGCC_DEB=gcc-14/libgcc-s1_14.2.0-4ubuntu2~24.04.2_amd64.deb
LIBGCC_SHA256=7f73898296df2842701361260233d9938c7d3b4a8bbdf358db315ad7f156f193
LIBSTDCPP_DEB=gcc-14/libstdc++6_14.2.0-4ubuntu2~24.04.2_amd64.deb
LIBSTDCPP_SHA256=6bbdae98df0b6ecaa52f552a6c09669f9b36421fa7f1062b364b08eef4caf82d
PATCHELF_WHEEL=b3/d8/b261671a4064a145ae8129c5585ac79d121d852055043d03b66ee0aa4653/patchelf-0.19.3.0-py3-none-manylinux1_x86_64.manylinux_2_5_x86_64.musllinux_1_1_x86_64.whl
PATCHELF_SHA256=1668a30fcc414debbb1604cd0a361b2f28a33a0ff6e74a74bc71766ee746e21f
# 主機沒有 CUDA 13 的 cuBLAS 時，改用 llama.cpp 官方 release 附的 CUDA 13.5 執行期函式庫。
CUDART_TAG=b12864
CUDART_FILE=cudart-llama-b12864-bin-ubuntu-cuda-13.5-x64.tar.gz
CUDART_SHA256=c8bac87371713312b3eef65b616c87356c718bbb218e8287b220d942b5c91782

# Caddy 的版本與 SHA-256 與 deploy_student_llama.sh 查核的相同（2026-11-20）。
CADDY_VERSION=2.11.9
CADDY_SHA256_AMD64=5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb

API_KEY=''
HUB_TOKEN=''
WRONG_KEY='invalid-class-test-key'   # 檢查 Key 用的固定錯誤 Key
# 把 API Key、token 與 RISU 產生的 Key 格式換成 [REDACTED]；控制字元由 CLI 清理。
hide_keys() {
  local line
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "$API_KEY" ]] || line="${line//"$API_KEY"/[REDACTED]}"
    [[ -z "$HUB_TOKEN" ]] || line="${line//"$HUB_TOKEN"/[REDACTED]}"
    printf '%s\n' "$line"
  done | LC_ALL=C sed -u -E 's/sk-[A-Za-z0-9_-]{40,}/[REDACTED]/g'
}
# 一則含有外部值的訊息：併成一行，遮蔽 Key 與 token。要縮短的話，在這之後。
shown() { local text="$*"; printf '%s\n' "${text//[$'\t\r\n']/ }" | hide_keys; }
say() { shown "$*" >&2; }
# 指令的答案寫到 stdout；進度、警告與錯誤用 say 與 fail。
answer() { shown "$*"; }
fail() { say "[ERROR] $*"; exit 1; }

# load_key：讀一次 Key 檔，結果放進 KEY_STATE（usable、absent、unusable、unreadable）與 API_KEY。
# 可用：一般檔案，內容是一段英文字母、數字、- 或 _，前後只能有空白、tab、CR 或 LF。absent 是不存在或空的檔案。
load_key() {
  local LC_ALL=C content pattern=$'^[ \t\r\n]*([A-Za-z0-9_-]+)[ \t\r\n]*$'
  API_KEY=''
  [[ -e "$KEY" ]] || { KEY_STATE=absent; return 0; }
  [[ -f "$KEY" ]] || { KEY_STATE=unusable; return 0; }
  # 變數放不下 NUL，先換成不合法的字元；結尾的 x 讓命令替換留住換行。
  content="$({ cat -- "$KEY" | tr '\000' '!'; } 2>/dev/null && printf x)" || { KEY_STATE=unreadable; return 0; }
  content="${content%x}"
  [[ -n "$content" ]] || { KEY_STATE=absent; return 0; }
  KEY_STATE=unusable
  if [[ "$content" =~ $pattern ]]; then KEY_STATE=usable; API_KEY="${BASH_REMATCH[1]}"; fi
}

# 不能用或讀不到的 Key 檔：在下載與更動服務之前就停下，檔案留在原處。
require_key() {
  case "$KEY_STATE" in
    unusable) fail "API Key 檔的內容不能用：$KEY。它必須是一行英文字母、數字、- 或 _。Key 檔與服務都沒有變動。" ;;
    unreadable) fail "讀不到 API Key 檔：$KEY。Key 檔與服務都沒有變動。" ;;
  esac
}

case "$ACTION" in
  deploy|switch|status|verify|restart|stop|limits) [[ $# -le 1 ]] || fail '此動作不接受額外參數。' ;;
  *) fail '用法：[deploy|switch|status|verify|restart|stop]' ;;
esac
# 時間限制（秒）；limit_or 與停止服務的寬限在 processes.sh。
LOAD_LIMIT="$(limit_or "${RISU_LOAD_LIMIT_SECONDS:-}" 1800)"
REPLY_LIMIT="$(limit_or "${RISU_REPLY_LIMIT_SECONDS:-}" 300)"
ANSWER_LIMIT="$(limit_or "${RISU_ANSWER_LIMIT_SECONDS:-}" 30)"
# limits 只讀環境變數並印出結果：不需要 Deployment，也不寫任何檔案。
if [[ "$ACTION" == limits ]]; then
  printf '%s\n' "RISU_LOAD_LIMIT_SECONDS=$LOAD_LIMIT" "RISU_REPLY_LIMIT_SECONDS=$REPLY_LIMIT" \
    "RISU_ANSWER_LIMIT_SECONDS=$ANSWER_LIMIT" \
    "RISU_ENGINE_GRACE_SECONDS=$(grace_period basalt engine)" \
    "RISU_GATEWAY_GRACE_SECONDS=$(grace_period basalt gateway)"
  exit 0
fi
[[ "$EUID" -eq 0 ]] || fail '請以 root 執行。'
[[ "$(uname -s)" == Linux ]] || fail '僅支援 Linux。'
[[ "$(uname -m)" == x86_64 ]] || fail 'RISU v0.1.0 僅支援 x86_64。'
PLATFORM=linux-x64; SHA="$BASALT_SHA256_AMD64"
command -v curl >/dev/null || fail '找不到 curl，請先安裝。'
load_key

# ---------- 已保存的設定 ----------
saved() { [[ -s "$SAVED" ]] && sed -n "s/^$1=//p" "$SAVED" | head -n 1 || true; }
S_HOME="$(saved BASALT_HOME)"; S_MODEL="$(saved MODEL)"; S_NAME="$(saved NAME)"
S_CTX="$(saved CTX)"; S_PORT="$(saved PORT)"; S_PRIVATE="$(saved PRIVATE)"
S_REPO="$(saved REPO)"; S_FILE="$(saved FILE)"; S_COMMIT="$(saved COMMIT)"
S_LOCATION="$(saved LOCATION)"; S_SIZE="$(saved SIZE)"; S_MTIME="$(saved MTIME)"
S_SOURCE="$(saved SOURCE)"; S_REVISION="$(saved REVISION)"
S_GUESSED=''
# v0.1.0 的紀錄沒有來源：放在下載位置 models/<owner>--<repo>/ 的是下載的，其他是主機上的模型。
if [[ -z "$S_SOURCE" ]]; then
  S_GUESSED=1 S_SOURCE=local rest=${S_MODEL#"$APP/models/"}
  dir=${rest%%/*}
  if [[ "$S_MODEL" == "$APP/models/"* && "$rest" == */?* && "$dir" == ?*--?* ]]; then
    S_SOURCE=huggingface S_REPO=${dir%%--*}/${dir#*--} S_FILE=${rest#*/}
  fi
fi

# 讀不到一個仍然存在的程序的狀態是錯誤，不等於它已經結束。
unreadable() { fail "讀不到程序 $1 的狀態；服務可能仍在執行，紀錄已保留。"; }

# still_running <pid> <啟動時間>：就是那個程序，而且還沒結束。
still_running() {
  local rc=0
  same_process "$1" "$2" || rc=$?
  (( rc != 2 )) || unreadable "$1"
  return "$rc"
}

# record_process <pidfile> <pid>：記下剛啟動的程序與它的啟動時間；已經回收的記 0，之後的檢查當成沒有在執行。
record_process() {
  process_start "$2" || true
  printf '%s %s\n' "$2" "${PROCESS_START:-0}" > "$1"
}

# 啟動服務之前與 stop：結束這個家族的 Gateway 與引擎（不論有沒有紀錄），再刪除它們的紀錄。
# 結束不了或無法判斷時紀錄保留，以 1 結束。
stop_server() {
  if ! end_services basalt gateway engine; then
    [[ "$ACTION" == stop ]] || say '[ERROR] 舊服務沒有停止，沒有啟動新的服務。'
    exit 1
  fi
  # 刪不掉時 rm 說明系統給的原因，照常繼續。
  rm -f "$CADDY_PIDFILE" "$PIDFILE" || true
  # 之前啟動的設定檔一併刪除；留下這次的（stop 沒有）。
  local file
  for file in "$APP"/run/config.*.json; do
    [[ "$file" == "$CONFIG" ]] || rm -f "$file" || true
  done
}

# 對 loopback 的請求一律直連：不讀 ~/.curlrc，也不用環境變數裡的 proxy。這個函式只給 loopback 用，下載不用它。
loopback_curl() { curl -q --noproxy '*' "$@"; }

# not_ours <port>：listener 說監聽的不是這個部署的服務時，不送請求的原因放進 WHY。
not_ours() {
  if [[ $LISTENER == none ]]; then WHY="Port $1 沒有這個部署的服務在監聽，沒有送出請求。"
  elif [[ -n $HOLDER ]]; then WHY="Port $1 被別的程式占用：$PROGRAM（PID $HOLDER），沒有送出請求。"
  else WHY="Port $1 被別的程式占用，這台主機沒有顯示是哪個程式。沒有送出請求。"; fi
}

# own_listeners <port>…：送請求之前，每個 port 都由這個部署的服務監聽才回傳 0；沒有人監聽時回傳 1。
# 別人在監聽或無法判斷時結束腳本，所以不可在 $( … ) 裡呼叫。
own_listeners() {
  local port why
  for port; do
    if ! listener basalt "$port"; then
      why='讀不到監聽中的 port，需要 find 與 awk'
      [[ -z "$HOLDER" ]] || why="讀不到程序 $HOLDER 的狀態"
      fail "無法判斷 port $port 由誰監聽（$why），沒有送出請求。"
    fi
    case $LISTENER in
      none) return 1 ;;
      foreign) not_ours "$port"; fail "$WHY" ;;
    esac
  done
}

# 直接問 loopback 上的 Basalt，不經 Gateway（Gateway 不轉送 /health）。/health 不需要 Key。
health() { loopback_curl -fsS --max-time 5 "http://127.0.0.1:$1/health" 2>/dev/null; }

# ---------- 保存的模型與執行檔 ----------
# 解開連結後的位置；裡面的換行換成空白，保存的紀錄才是一行。
resolved() {
  local path
  path="$(realpath -- "$1")" || return
  printf '%s' "${path//$'\n'/ }"
}

# 保存的模型與執行檔現在的狀態，不改任何東西。MODEL_STATE 依序第一個符合的：missing、moved、changed、intact。
saved_states() {
  local facts
  MODEL_STATE=missing
  # 先看是不是一般檔案：讀 FIFO 會停住。
  if [[ -f "$S_MODEL" ]] && head -c 1 -- "$S_MODEL" >/dev/null 2>&1 && facts="$(stat -L -c '%s %Y' -- "$S_MODEL")"; then
    MODEL_STATE=intact
    [[ -z "$S_SIZE" || -z "$S_MTIME" || "$facts" == "$S_SIZE $S_MTIME" ]] || MODEL_STATE=changed
    # moved 只用在主機上的模型，而且要有記錄的位置；下載的模型只看要載入的那個檔。
    [[ "$S_SOURCE" != local || -z "$S_LOCATION" || "$(resolved "$S_MODEL" 2>/dev/null)" == "$S_LOCATION" ]] || MODEL_STATE=moved
  fi
  EXECUTABLE_STATE=missing
  [[ ! -f "$S_HOME/bin/basalt" || ! -x "$S_HOME/bin/basalt" || ! -f "$S_HOME/pyproject.toml" ]] \
    || EXECUTABLE_STATE=intact
}

# 模型寫成 switch 的選項與值 <repo> <file> <revision> <path>，放進 OPTIONS；沒有的部分不寫。
model_options() {
  local flag
  OPTIONS=()
  for flag in --repo --file --revision --model-path; do
    [[ -z "$1" ]] || OPTIONS+=("$flag" "$(shown "$1")")
    shift
  done
}

# 讓 switch 載入已保存模型的選項：下載的固定在當時的 commit。
saved_model_options() {
  if [[ -n "$S_COMMIT" ]]; then model_options "$S_REPO" "$S_FILE" "$S_COMMIT" ''
  else model_options '' '' '' "$S_MODEL"; fi
}

# ---------- 檢查：只問現在的服務，不啟動也不停止；沒有通過的原因放進 PROBLEMS，格式同 check 事實 ----------
# confirm <port> <Key 或空>：送請求之前確認監聽者。送到引擎的 port 的只看那個 port。送到 Gateway 的兩個 port 都看：
# 帶有效 Key 的要引擎與 Gateway 都是自己的；沒帶 Key 或固定錯誤 Key 的，引擎的 port 可以沒有人監聽。
# 0 可以送，2 不可以，3 無法判斷。
confirm() {
  local port
  local -a ports=("$1")
  [[ $1 == "$PRIVATE" ]] || ports=("$PRIVATE" "$1")
  for port in "${ports[@]}"; do
    listener basalt "$port" || { say_unheard "$port"; return 3; }
    [[ $LISTENER == own ]] && continue
    [[ $LISTENER == none && $port != "$1" && ( -z $2 || $2 == "$WRONG_KEY" ) ]] || { not_ours "$port"; return 2; }
  done
}

# ask <port> <Key 或空> <秒> <路徑> [<body>]：對 loopback 送一個請求，不跟隨轉址；設定 CODE 與 ANSWER。
# 0 有完整的回應；1 沒有，監聽者仍符合；2 與 3 是 confirm 的結果（送之前，或沒有回應之後再看一次）。
ask() {
  local reply
  local -a body=()
  [[ -z ${5-} ]] || body=(-H 'Content-Type: application/json' -d "$5")
  CODE='' ANSWER=''
  confirm "$1" "$2" || return
  # Key 由管線交給 curl：不進參數，也不用 here-string。
  reply=$({ [[ -z $2 ]] || printf 'header = "Authorization: Bearer %s"\n' "$2"; } \
    | loopback_curl -sS -K - --max-time "$3" -w '\n%{http_code}' ${body[@]+"${body[@]}"} \
      "http://127.0.0.1:$1$4" 2>/dev/null) || { confirm "$1" "$2" || return; return 1; }
  CODE=${reply##*$'\n'} ANSWER=${reply%$'\n'*}
}

# cut_short <ask 的 2 或 3>：不能再送請求，也不送 check。2 由呼叫端看 LOST 回報；3 的原因已經說了。
cut_short() { PROBLEMS=(unknown); [[ $1 != 2 ]] || LOST=1; }

# report <項目>：PROBLEMS 每一項一行 check，沒有就是一行 pass。
report() {
  local problem
  local -a fields
  for problem in "${PROBLEMS[@]-pass}"; do
    # 每一欄以 tab 結尾再切開，空的欄位（例如沒有 PID）不會不見。
    mapfile -d $'\t' -t fields < <(printf '%s\t' "$problem")
    risu_fact check "$CHECK_FOR" "$1" "${fields[@]}"
  done
}

# 呼叫端剛問過服務狀態時（STATES_KNOWN）沿用它。
states() { [[ -n ${STATES_KNOWN-} ]] || service_states basalt "$PRIVATE" "$PORT"; }

report_services() {
  service_states basalt "$PRIVATE" "$PORT" || return
  risu_fact service engine "$ENGINE_STATE" "$PRIVATE" "${ENGINE_PIDS[*]}"
  risu_fact service gateway "$GATEWAY_STATE" "$PORT" "${GATEWAY_PIDS[*]}"
}

# process_problems <引擎 port> [<Gateway port>]：依剛問到的服務狀態；沒有給 Gateway port 時不看 Gateway。
process_problems() {
  local name state port holder
  PROBLEMS=()
  for name in engine ${2:+gateway}; do
    if [[ $name == engine ]]; then state=$ENGINE_STATE port=$1; else state=$GATEWAY_STATE port=$2; fi
    case $state in
      silent) PROBLEMS+=($'fail\tsilent\t'"$name"$'\t'"$port") ;;
      stopped) PROBLEMS+=($'fail\tstopped\t'"$name") ;;
    esac
    # FOREIGN 的每一項是 port、PID、程式名稱。
    for holder in ${FOREIGN[@]+"${FOREIGN[@]}"}; do
      [[ $holder != "$port"$'\t'* ]] || PROBLEMS+=($'fail\tforeign\t'"${holder%$'\t'*}"$'\t'"$(shown "${holder##*$'\t'}")")
    done
  done
}

# 別的程式占住引擎的 port：Gateway 會把請求轉給它。
engine_port_taken() { [[ " ${FOREIGN[*]-}" == *" $PRIVATE"$'\t'* ]]; }

# check_process <引擎 port> [<Gateway port>]
check_process() {
  PROBLEMS=()
  [[ -n ${STATES_KNOWN-} ]] || service_states basalt "$1" "${2:-$PORT}" || { PROBLEMS=(unknown); return 0; }
  process_problems "$@"
  report process
}

# json_field <欄位>：ANSWER 裡這個欄位的字串值放進 FIELD；沒有、是空的或含跳脫字元時是空的。
# 字串裡的引號一定有跳脫，所以 chat template 裡的文字不會符合。
json_field() {
  local LC_ALL=C pattern='"'"$1"'"[[:space:]]*:[[:space:]]*"([^"\\]*)"'
  FIELD=''
  [[ ! $ANSWER =~ $pattern ]] || FIELD=${BASH_REMATCH[1]}
}

# engine_context <PID>：它的啟動參數裡 --config 那個檔的 max-context 放進 CONTEXT；讀不到時是空的。
# v0.1.0 的固定檔名不算：它在停止舊服務之前就改寫，不一定是那個程序讀到的。
engine_context() {
  local -a words=()
  local index file='' content
  CONTEXT=''
  { mapfile -d '' -t words < "/proc/$1/cmdline"; } 2>/dev/null || return 0
  for (( index = 1; index < ${#words[@]}; index++ )); do
    [[ ${words[index-1]} != --config ]] || file=${words[index]}
  done
  [[ $file != "$APP/basalt_config.json" && -f $file ]] || return 0
  content=$(cat -- "$file" 2>/dev/null) || return 0
  [[ ! $content =~ \"max-context\"[[:space:]]*:[[:space:]]*([0-9]+) ]] || CONTEXT=${BASH_REMATCH[1]}
}

# differ <項目> <要的> <執行中>
differ() { PROBLEMS+=($'fail\t'"$1"$'\t'"$(shown "$2")"$'\t'"$(shown "$3")"); }

# check_model <名稱> <路徑> <context>：和引擎載入的模型比對。
check_model() {
  local name path rc=0
  PROBLEMS=()
  states || { PROBLEMS=(unknown); return 0; }
  [[ $ENGINE_STATE == listening ]] || { PROBLEMS=($'unknown\tnot-asked'); report model; return 0; }
  [[ $KEY_STATE == usable ]] || { PROBLEMS=($'unknown\tkey-file'); report model; return 0; }
  ask "$PRIVATE" "$API_KEY" "$ANSWER_LIMIT" /props || rc=$?
  case $rc:$CODE in
    0:200)
      json_field model_alias; name=$FIELD
      json_field model_path; path=$FIELD
      # HOLDER 是送這個請求之前確認的引擎 port 監聽者。
      engine_context "$HOLDER"
      risu_fact loaded "$(shown "$name")" "$(shown "$path")" "$(shown "$CONTEXT")" ''
      # is_sleeping 是 true 時引擎沒有載入這個模型。
      local LC_ALL=C sleeping='"is_sleeping"[[:space:]]*:[[:space:]]*([a-z]*)'
      [[ -n $name && -n $path ]] && { [[ ! $ANSWER =~ $sleeping ]] || [[ ${BASH_REMATCH[1]} == false ]]; } \
        || PROBLEMS=($'unknown\tformat')
      # 先比原始值，回報時才遮蔽；讀不到的不比。
      [[ -z $name || $name == "$1" ]] || differ name "$1" "$name"
      [[ -z $path || $path == "$2" || $2 -ef $path ]] || differ path "$2" "$path"
      [[ -z $CONTEXT || $CONTEXT == "$3" ]] || differ context "$3" "$CONTEXT" ;;
    1:) PROBLEMS=($'no-answer\ttimeout') ;;
    [23]:) cut_short "$rc"; return 0 ;;
    0:401|0:403) PROBLEMS=($'unknown\tkey-refused\t'"$CODE") ;;
    0:*) PROBLEMS=($'unknown\thttp\t'"$CODE") ;;
  esac
  report model
}

# 不能用的 Key 檔放進 PROBLEMS。不存在或是空的另有原因：restart 會為它建立新的 Key。
key_file_problems() {
  local reason=key-file
  [[ $KEY_STATE != absent ]] || reason=key-missing
  PROBLEMS=()
  [[ $KEY_STATE == usable ]] || PROBLEMS=($'fail\t'"$reason"$'\t'"$KEY")
}

# check_key：Gateway 拒絕沒帶 Key 與帶錯 Key 的請求、接受有效的 Key、只開放 API 的路徑，引擎的 port 拒絕帶錯 Key 的請求。
# 依序問：沒帶 Key 與固定錯誤 Key 的模型清單、這兩種的對話、改一個字的 Key 的模型清單、有效 Key 的模型清單、
# 引擎 port 的錯誤 Key 對話、API 以外的路徑（有效的 Key 得到 401 時不問）。
# Gateway 沒有在監聽或引擎的 port 被別的程式占用時不送任何請求；Key 檔不能用或引擎沒有在監聽時只送不含有效 Key 的請求。
# 遇到沒有檢查 Key 的 Gateway、沒有回應、Gateway 以 502、503、504 回應有效的 Key，或服務不是由這個部署監聽了就停下。
check_key() {
  local asked bad chat route body given rc i outside='/ /health /slots /props /metrics'
  local -a refusals
  states || { PROBLEMS=(unknown); return 0; }
  key_file_problems
  # Gateway 沒有在監聽，或它會轉給占住引擎 port 的別的程式：不送任何請求。
  if [[ $GATEWAY_STATE != listening ]] || engine_port_taken; then
    PROBLEMS+=($'unknown\tnot-asked'); report key; return 0
  fi
  chat='{"model":"'"$S_NAME"'","messages":[{"role":"user","content":"Reply only: OK"}],"max_tokens":1,"stream":false}'
  refusals=(models '' models "$WRONG_KEY" chat '' chat "$WRONG_KEY")
  # 改一個字的 Key 含有有效的 Key：放在最後，引擎監聽時才送，confirm 對它和有效的 Key 一樣要兩個 port。
  [[ $KEY_STATE != usable || $ENGINE_STATE != listening ]] || refusals+=(models "${API_KEY}x")
  for (( i = 0; i < ${#refusals[@]}; i += 2 )); do
    asked=${refusals[i]} bad=${refusals[i+1]} route=/v1/models body='' given=wrong rc=0
    [[ $asked == models ]] || route=/v1/chat/completions body=$chat
    [[ -n $bad ]] || given=none
    ask "$PORT" "$bad" "$ANSWER_LIMIT" "$route" "$body" || rc=$?
    case $rc:$CODE in
      0:401) continue ;;
      0:*) PROBLEMS+=($'open\t'"$asked"$'\t'"$given"$'\t'"$CODE") ;;
      1:) PROBLEMS+=($'no-answer\tunconfirmed') ;;
      *) cut_short "$rc"; return 0 ;;
    esac
    report key; return 0
  done
  # 帶有效 Key 的請求只在 Key 檔可用、引擎監聽時送。
  [[ $KEY_STATE == usable && $ENGINE_STATE == listening ]] || { report key; return 0; }
  rc=0
  ask "$PORT" "$API_KEY" "$ANSWER_LIMIT" /v1/models || rc=$?
  case $rc:$CODE in
    0:200) ;;
    0:502|0:503|0:504)
      # 引擎正忙或還在載入：之後的請求說明不了什麼。回答的仍要是這個部署的服務。
      confirm "$PORT" "$API_KEY" || { cut_short "$?"; return 0; }
      PROBLEMS=($'no-answer\tbusy\t'"$CODE"); report key; return 0 ;;
    0:*) PROBLEMS=($'fail\tvalid\t'"$CODE") ;;
    1:) PROBLEMS=($'no-answer\ttimeout'); report key; return 0 ;;
    *) cut_short "$rc"; return 0 ;;
  esac
  # Gateway 以 401 拒絕這把 Key 時不看路徑，API 以外的路徑檢查不出什麼。
  [[ $CODE != 401 ]] || outside=''
  rc=0
  ask "$PRIVATE" "$WRONG_KEY" "$ANSWER_LIMIT" /v1/chat/completions "$chat" || rc=$?
  case $rc:$CODE in
    0:401|0:403) ;;
    0:*) PROBLEMS+=($'fail\tengine\t'"$CODE") ;;
    1:) PROBLEMS+=($'no-answer\ttimeout'); report key; return 0 ;;
    *) cut_short "$rc"; return 0 ;;
  esac
  for route in $outside; do
    rc=0
    ask "$PORT" "$API_KEY" "$ANSWER_LIMIT" "$route" || rc=$?
    case $rc:$CODE in
      0:404) continue ;;
      0:*) PROBLEMS+=($'fail\toutside\t'"$route"$'\t'"$CODE") ;;
      1:) PROBLEMS+=($'no-answer\ttimeout') ;;
      *) cut_short "$rc"; return 0 ;;
    esac
    break
  done
  report key
}

# content_of <欄位>：ANSWER 裡第一個這個欄位。它是字串或 null 時回傳 0；是字串而且除了空白以及
# 空白的跳脫（\n、\t、\r）之外還有字，TEXT_GIVEN 是 1。字串裡的引號一定有跳脫，別的字串裡的文字不會符合。
content_of() {
  local LC_ALL=C text pattern='"'"$1"'"[[:space:]]*:[[:space:]]*(null|"([^"\\]*(\\.[^"\\]*)*)")'
  TEXT_GIVEN=''
  [[ $ANSWER =~ $pattern ]] || return
  text=${BASH_REMATCH[2]//\\[ntr]/}
  [[ $text != *[![:space:]]* ]] || TEXT_GIVEN=1
}

# check_reply <port>：帶有效的 Key 要得到有回答文字的回覆。
check_reply() {
  local chat rc=0
  PROBLEMS=()
  chat='{"model":"'"$S_NAME"'","messages":[{"role":"user","content":"Reply only: OK"}],"max_tokens":512,"stream":false,"reasoning_effort":"none"}'
  ask "$1" "$API_KEY" "$REPLY_LIMIT" /v1/chat/completions "$chat" || rc=$?
  case $rc:$CODE in
    0:200)
      if ! content_of content; then
        PROBLEMS=($'fail\tformat')
      elif [[ -z $TEXT_GIVEN ]]; then
        content_of reasoning_content || true
        if [[ -n $TEXT_GIVEN ]]; then PROBLEMS=($'fail\treasoning'); else PROBLEMS=($'fail\tempty'); fi
      fi ;;
    0:*) PROBLEMS=($'fail\thttp\t'"$CODE") ;;
    1:) PROBLEMS=($'fail\ttimeout') ;;
    *) cut_short "$rc"; return 0 ;;
  esac
  report reply
}

# report_new_problems <先前的程序原因>…：回報程序檢查現在多出的原因。呼叫端要先重新問過服務狀態。
report_new_problems() {
  local problem old
  local -a gone=()
  process_problems "$PRIVATE" "$PORT"
  for problem in ${PROBLEMS[@]+"${PROBLEMS[@]}"}; do
    for old; do [[ $problem != "$old" ]] || continue 2; done
    gone+=("$problem")
  done
  PROBLEMS=(${gone[@]+"${gone[@]}"})
  (( ! ${#PROBLEMS[@]} )) || report process
}

# 問到一半服務不是由這個部署監聽了：回報現在的服務與新多出的程序原因，其餘和 manager.py 的 status 在這時回報的相同。
# report_gone <模型回報過時非空> <先前的程序原因>…
report_gone() {
  local modeled=$1
  shift
  report_services || return
  report_new_problems "$@"
  [[ -n $modeled ]] || { PROBLEMS=($'unknown\tnot-asked'); report model; }
  key_file_problems
  ! engine_port_taken || PROBLEMS+=($'unknown\tnot-asked')
  (( ! ${#PROBLEMS[@]} )) || report key
}

# show_log <記錄檔> <啟動前的大小> <行數>：只摘錄這次啟動寫下的最後幾行。
show_log() { tail -c "+$(($2 + 1))" "$1" | tail -n "$3" | hide_keys >&2 || true; }

# 把這次操作寫進紀錄，連同之前的服務狀態。
record_start() {
  local word
  word=$(earlier_state basalt "$SAVED" 2>/dev/null) || word=unknown
  risu_record "$word"
}

# 保存的設定：status 與 verify 最先送它，CLI 由它得知引擎。
report_saved() {
  local context=$S_CTX
  [[ ${#context} -le 7 ]] || context=$(shown "$context")
  risu_fact saved basalt "$(shown "$S_NAME")" "$(shown "$S_MODEL")" "$context" ''
}

# status 只回報事實，結論與下一步由 CLI 決定。保存的設定最先送，查不出服務時也看得到模型路徑。
if [[ "$ACTION" == status ]]; then
  PORT=$S_PORT PRIVATE=$S_PRIVATE CHECK_FOR=saved
  report_saved
  report_services || exit 1
  STATES_KNOWN=1 check_process "$PRIVATE" "$PORT"
  before=(${PROBLEMS[@]+"${PROBLEMS[@]}"}) modeled='' failed=0
  STATES_KNOWN=1 check_model "$S_NAME" "$S_MODEL" "$S_CTX"
  [[ ${PROBLEMS[0]-} == unknown ]] || { modeled=1; STATES_KNOWN=1 check_key; }
  if [[ -n $LOST ]]; then
    report_gone "$modeled" ${before[@]+"${before[@]}"} || exit 1
  elif [[ ${PROBLEMS[0]-} == unknown ]]; then
    failed=1   # 無法判斷誰在監聽
  fi
  saved_states
  saved_model_options
  risu_fact files "$MODEL_STATE" "$EXECUTABLE_STATE" "${OPTIONS[@]}"
  exit "$failed"
fi
if [[ "$ACTION" == stop ]]; then
  record_start
  stop_server
  rm -f "$ENGINE_KEY" || true
  answer '本腳本管理的服務已停止；模型、設定與金鑰均保留。'
  exit 0
fi

# 檢查已保存的與這次要求的 port 沒有被別的程式占用：在檢查 Key 檔、寫操作紀錄與任何安裝之前。
PORT="${PUBLIC_PORT:-${S_PORT:-18081}}"
PRIVATE="${PRIVATE_PORT:-${S_PRIVATE:-18080}}"
[[ "$PORT" =~ ^[1-9][0-9]*$ && "$PORT" -le 65535 ]] || fail 'PUBLIC_PORT 必須是 1–65535。'
[[ "$PRIVATE" =~ ^[1-9][0-9]*$ && "$PRIVATE" -le 65535 && "$PRIVATE" != "$PORT" ]] \
  || fail 'PRIVATE_PORT 必須是 1–65535，且不同於 PUBLIC_PORT。'
check_ports basalt $S_PRIVATE $S_PORT "$PRIVATE" "$PORT" || exit 1
[[ "$ACTION" != deploy ]] || risu_require_model basalt

# ---------- 和已保存的設定比對 ----------
# 回報保存的模型與執行檔的狀態，然後以 1 結束；OPTIONS 是給 switch 的已保存模型，模型是差異時是空的。
refuse_different() {
  local rc=0 running=running
  saved_states
  risu_services basalt || rc=$?
  (( rc != 1 )) || running=stopped
  risu_fact different "$MODEL_STATE" "$EXECUTABLE_STATE" "$running" "${OPTIONS[@]}"
  exit 1
}

# 要求的路徑是不是保存的模型：和它是同一個檔，而且保存的模型完好。
# 要求的路徑可能含有誤貼的 Key：只用內建的比較，不交給外部程序。
same_path() {
  [[ "$1" -ef "$S_MODEL" ]] || return
  saved_states
  [[ "$MODEL_STATE" == intact ]]
}

# difference <項目> <已保存> <這次要求>
differs='' model_differs=''
difference() {
  risu_fact difference "$1" "$(shown "$2")" "$(shown "$3")"
  differs=1
  [[ "$1" != model ]] || model_differs=1
}

# 這次要求的和保存的不同時拒絕。只比這次有給的；不寫任何檔案。
compare_saved() {
  local same='' requested
  case "${MODEL_SOURCE:-}" in
    '') same=1 ;;
    huggingface)
      model_options "${MODEL_REPO:-}" "${MODEL_FILE:-}" "${HF_REVISION:-}" ''
      if [[ "$S_SOURCE" == huggingface && "${MODEL_REPO:-}" == "$S_REPO" && "${MODEL_FILE:-}" == "$S_FILE" ]]; then
        case "${HF_REVISION:-}" in ''|"$S_REVISION"|"$S_COMMIT") same=1 ;; esac
        if [[ -z "$same" && -z "$S_REVISION$S_COMMIT" ]]; then
          same=1
          say '已保存的設定沒有記錄 revision，沒有比較這一項。'
        fi
      fi ;;
    local)
      model_options '' '' '' "${LOCAL_MODEL_PATH:-}"
      # 來源不是記錄的（推導的）時，路徑通到保存的模型就算相同。
      if [[ "$S_SOURCE" == local || -n "$S_GUESSED" ]] && same_path "${LOCAL_MODEL_PATH:-}"; then
        same=1
        local unrecorded=大小與時間
        [[ -n "$S_LOCATION" ]] || unrecorded=位置、大小與時間
        [[ -n "$S_SIZE" && -n "$S_MTIME" ]] || say "已保存的設定沒有記錄模型檔的$unrecorded，沒有比較這一項。"
      fi ;;
    *) fail 'MODEL_SOURCE 只接受 local 或 huggingface。' ;;
  esac
  if [[ -z "$same" ]]; then
    requested="${OPTIONS[*]}"
    if [[ "$S_SOURCE" == huggingface ]]; then model_options "$S_REPO" "$S_FILE" "$S_REVISION" ''
    else model_options '' '' '' "$S_MODEL"; fi
    difference model "${OPTIONS[*]}" "$requested"
  fi
  [[ -z "${MODEL_NAME:-}" || "$MODEL_NAME" == "$S_NAME" ]] || difference name "$S_NAME" "$MODEL_NAME"
  [[ -z "${CTX_SIZE:-}" || "$CTX_SIZE" == "$S_CTX" ]] || difference context "$S_CTX" "$CTX_SIZE"
  [[ -n "$differs" ]] || return 0
  if [[ -n "$model_differs" ]]; then OPTIONS=(); else saved_model_options; fi
  refuse_different
}

# 有保存設定的 deploy 用保存的模型。
REUSED=''
[[ "$ACTION" != deploy ]] || ! risu_saved basalt || REUSED=1
[[ -z "$REUSED" ]] || compare_saved

# settle <檢查名稱>：剛做的檢查沒有通過時記進 verify 的 failed；沒有做的檢查（not-asked）不算。
# 問到一半服務不是由這個部署監聽了，是程序檢查沒有通過，之後不再送任何請求；無法判斷時原因已經說了。
settle() {
  if [[ -n $LOST ]]; then
    service_states basalt "$PRIVATE" "$PORT" || exit 1
    report_new_problems ${before[@]+"${before[@]}"}
    fail "程序檢查沒有通過：$WHY"
  fi
  [[ ${PROBLEMS[0]-} != unknown ]] || exit 1
  [[ -z ${PROBLEMS[*]-} || ${PROBLEMS[*]} == $'unknown\tnot-asked' ]] || failed+="${failed:+、}$1"
}

# 依序做程序、模型、Key 與回覆檢查，結果以 CHECK_FOR 回報；沒有全部通過就指出是哪幾項，以 1 結束。
# 比對的設定是 S_NAME、S_MODEL 與 S_CTX。服務照舊不動。
verify() {
  local failed=''
  local -a before=()
  check_process "$PRIVATE" "$PORT"
  settle 程序檢查
  before=(${PROBLEMS[@]+"${PROBLEMS[@]}"})
  if [[ -z $failed ]]; then
    STATES_KNOWN=1 check_model "$S_NAME" "$S_MODEL" "$S_CTX"
    settle 模型檢查
  fi
  # 程序檢查沒有通過也做：沒有檢查 Key 的 Gateway 一定要說出來。
  STATES_KNOWN=1 check_key
  settle 'Key 檢查'
  [[ -z $failed ]] || fail "${failed}沒有通過。"
  say '已驗證 1 把金鑰與公開路由，執行一次短推論……'
  check_reply "$PORT"
  settle 回覆檢查
  # 引擎回了錯誤或沒有回完：原因在它的記錄檔。
  local hint=''
  case ${PROBLEMS[0]-} in $'fail\thttp\t'*|$'fail\ttimeout') hint="請看 $LOG" ;; esac
  [[ -z $failed ]] || fail "${failed}沒有通過。$hint"
  answer '本機驗證完成。公開 HTTPS 入口仍需從學生電腦驗證。'
}

if [[ "$ACTION" == verify ]]; then
  CHECK_FOR=saved
  report_saved
  verify
  exit 0
fi

# ---------- deploy / switch / restart ----------
require_key
record_start
# deploy 一律重啟服務：保存的模型或執行檔不能用就停在這裡。這個拒絕留下紀錄，在建立資料夾與任何安裝之前。
if [[ -n "$REUSED" ]]; then
  saved_states
  [[ "$MODEL_STATE $EXECUTABLE_STATE" == 'intact intact' ]] || { saved_model_options; refuse_different; }
fi
# 資料夾與權限在操作紀錄之後才動：在那之前被拒絕的指令不建立部署的資料夾，也不改權限。
mkdir -p "$APP"/{secrets,logs,run,models,tools,bin,caddy,data,cache}
chmod 700 "$APP/secrets" "$APP/caddy"

# uv：Basalt 的伺服器環境與模型下載都需要它。
UV="$(command -v uv || true)"
[[ -n "$UV" || ! -x "$APP/tools/uv" ]] || UV="$APP/tools/uv"
if [[ -z "$UV" ]]; then
  say '找不到 uv，安裝到 '"$APP/tools"'（官方安裝腳本，不修改 shell 設定）…'
  curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$APP/tools" sh >&2
  UV="$APP/tools/uv"
  [[ -x "$UV" ]] || fail 'uv 安裝失敗。'
fi

# Basalt 本體。
find_basalt() {
  local dir
  for dir in "${BASALT_HOME:-}" "$S_HOME" "$APP/basalt-v$BASALT_VERSION-$PLATFORM" /workspace/basalt /opt/basalt; do
    [[ -n "$dir" && -x "$dir/bin/basalt" && -f "$dir/pyproject.toml" ]] && { printf '%s' "$dir"; return 0; }
  done
  return 1
}
if ! HOME_DIR="$(find_basalt)"; then
  [[ -z "${BASALT_HOME:-}" ]] || fail "BASALT_HOME=$BASALT_HOME 裡找不到 bin/basalt 與 pyproject.toml。"
  archive="basalt-v$BASALT_VERSION-$PLATFORM.tar.gz"
  say "下載 Basalt v$BASALT_VERSION（$PLATFORM）…"
  curl -fL --retry 3 -o "$APP/tools/$archive" \
    "https://github.com/jesdga95/basalt/releases/download/v$BASALT_VERSION/$archive"
  printf '%s  %s\n' "$SHA" "$APP/tools/$archive" | sha256sum -c - >&2 \
    || { rm -f "$APP/tools/$archive"; fail 'Basalt 壓縮檔的 SHA-256 不符，已刪除。'; }
  tar -xzf "$APP/tools/$archive" -C "$APP"
  rm -f "$APP/tools/$archive"
  HOME_DIR="$(find_basalt)" || fail '解壓後找不到 bin/basalt。'
fi
say "Basalt：$HOME_DIR"

# fetch <網址> <sha256> <存放路徑>：已存在且雜湊相符就不重抓；雜湊不符一律拒絕。
fetch() {
  if ! printf '%s  %s\n' "$2" "$3" | sha256sum -c --status 2>/dev/null; then
    if [[ -e "$3" ]]; then say "快取檔的 SHA-256 不符，重新下載：$3"; fi
    curl -q --proto '=https' --proto-redir '=https' -fsSL --retry 3 -o "$3.part" "$1"
    printf '%s  %s\n' "$2" "$3.part" | sha256sum -c --status || { rm -f "$3.part"; fail "SHA-256 不符：$1"; }
    mv -f "$3.part" "$3"
  fi
}

if ! ( cd "$HOME_DIR" && ./bin/basalt --version >/dev/null 2>&1 ); then
  say '這台主機的 glibc 太舊，改讓 Basalt 使用私有的 Ubuntu 24.04 glibc 與 libstdc++…'
  for tool in dpkg-deb python3; do command -v "$tool" >/dev/null || fail "需要 $tool 才能處理舊版 glibc。"; done
  SYSROOT="$APP/sysroot-amd64"; LIBDIR="$SYSROOT/usr/lib/x86_64-linux-gnu"
  mkdir -p "$SYSROOT"
  for item in "$LIBC_DEB $LIBC_SHA256" "$LIBGCC_DEB $LIBGCC_SHA256" "$LIBSTDCPP_DEB $LIBSTDCPP_SHA256"; do
    set -- $item
    fetch "$SYSROOT_URL/$1" "$2" "$APP/cache/${1##*/}"
    dpkg-deb -x "$APP/cache/${1##*/}" "$SYSROOT"
  done
  set --
  fetch "https://files.pythonhosted.org/packages/$PATCHELF_WHEEL" "$PATCHELF_SHA256" "$APP/cache/patchelf.whl"
  python3 -c 'import sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    (member,) = [n for n in z.namelist() if n.endswith("/scripts/patchelf")]
    open(sys.argv[2], "wb").write(z.read(member))' "$APP/cache/patchelf.whl" "$APP/tools/patchelf"
  chmod 700 "$APP/tools/patchelf"
  [[ -x "$LIBDIR/ld-linux-x86-64.so.2" ]] || fail '私有 glibc 解開後找不到動態載入器。'
  for file in "$HOME_DIR"/bin/basalt "$HOME_DIR"/bin/basalt-bench "$HOME_DIR"/bin/basalt-device "$HOME_DIR"/bin/basalt-vision; do
    [[ -f "$file" ]] || continue
    "$APP/tools/patchelf" --set-interpreter "$LIBDIR/ld-linux-x86-64.so.2" --force-rpath --set-rpath "$LIBDIR" "$file"
  done
  ( cd "$HOME_DIR" && ./bin/basalt --version >&2 ) || fail '套用私有 glibc 後 Basalt 仍無法執行。'
fi

# CUDA 13 的 cuBLAS：只加進 Basalt 自己的 LD_LIBRARY_PATH。
CUBLAS_DIR=''
for dir in /usr/local/cuda-13*/lib64 /usr/local/cuda/lib64 "$APP/cuda/${CUDART_FILE%.tar.gz}"; do
  [[ -r "$dir/libcublas.so.13" && -r "$dir/libcublasLt.so.13" ]] && { CUBLAS_DIR="$dir"; break; }
done
if [[ -z "$CUBLAS_DIR" ]]; then
  say '主機沒有 CUDA 13 的 cuBLAS，下載 llama.cpp 官方附的 CUDA 13.5 執行期函式庫（約 600 MB）…'
  mkdir -p "$APP/cuda"
  fetch "https://github.com/ggml-org/llama.cpp/releases/download/$CUDART_TAG/$CUDART_FILE" "$CUDART_SHA256" "$APP/cache/$CUDART_FILE"
  tar -xzf "$APP/cache/$CUDART_FILE" -C "$APP/cuda"
  CUBLAS_DIR="$(dirname "$(find "$APP/cuda" -name 'libcublas.so.13' | head -n 1)")"
  [[ -r "$CUBLAS_DIR/libcublas.so.13" ]] || fail '解壓後找不到 libcublas.so.13。'
  rm -f "$APP/cache/$CUDART_FILE"
fi
say "cuBLAS 13：$CUBLAS_DIR"
export LD_LIBRARY_PATH="$CUBLAS_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

( cd "$HOME_DIR" && "$UV" sync >&2 ) || fail 'uv sync 失敗。'
( cd "$HOME_DIR" && PATH="$(dirname "$UV"):$PATH" ./bin/basalt doctor >&2 ) \
  || fail 'basalt doctor 沒有通過；請依上面每一行的說明處理（驅動 R580+、Blackwell GPU、CUDA 13 cuBLAS）。'

# Gateway：Caddy，釘住版本並比對 SHA-256。
CADDY="$APP/bin/caddy-$CADDY_VERSION"
if [[ ! -x "$CADDY" ]]; then
  archive="caddy_${CADDY_VERSION}_linux_amd64.tar.gz"
  say "準備 Caddy $CADDY_VERSION 並比對已查核 SHA-256…"
  fetch "https://github.com/caddyserver/caddy/releases/download/v$CADDY_VERSION/$archive" \
    "$CADDY_SHA256_AMD64" "$APP/cache/$archive"
  tar -xzf "$APP/cache/$archive" -C "$APP/cache" caddy
  install -m 700 "$APP/cache/caddy" "$CADDY"
  rm -f "$APP/cache/caddy" "$APP/cache/$archive"
fi

# token 的整理：移除所有 CR 與 LF，再去頭尾空白。
trimmed() {
  local v="${1//$'\r'/}"
  v="${v//$'\n'/}"
  v="${v#"${v%%[![:space:]]*}"}"
  printf '%s' "${v%"${v##*[![:space:]]}"}"
}

# fetch_model <repo> <file> <revision> <recheck>：下載到 $APP/models 底下；recheck 非空時，已有的檔案也比對內容。
# stdout 只有一行「commit<TAB>路徑」（經 fd 9），其他輸出都經 hide_keys 到 stderr。
# HUB_PROGRAM（hub_download.py）的參數以 NUL 分隔經 stdin 交給它：token 不在任何程序的參數或環境裡。
fetch_model() {
  {
    printf '%s\0' "$APP/models" "$1" "$2" "$3" "$HUB_TOKEN" "$4" \
      | "$UV" tool run --python '>=3.10' --from "huggingface-hub==$HUB_VERSION" python -I -c "$HUB_PROGRAM" \
        2>&1 >&9 9>&- \
      | hide_keys >&2
  } 9>&1
}

# 模型與設定。
NAME="${MODEL_NAME:-${S_NAME:-class-llm}}"; CTX="${CTX_SIZE:-${S_CTX:-8192}}"
MODEL="$S_MODEL"
# 模型的來源；這次沒有給模型就沿用紀錄裡的。
SOURCE="$S_SOURCE"; REPO="$S_REPO"; FILE="$S_FILE"
REVISION="$S_REVISION"; COMMIT="$S_COMMIT"
# 有保存設定的 deploy 通過比對之後用保存的模型：不查詢、不下載。
if [[ "$ACTION" != restart && -z "$REUSED" ]]; then
  case "${MODEL_SOURCE:-}" in
    local)
      MODEL="${LOCAL_MODEL_PATH:-}"
      [[ "$MODEL" == /* ]] || fail 'LOCAL_MODEL_PATH 必須是絕對路徑。'
      SOURCE=local REPO='' FILE='' REVISION='' COMMIT=''
      ;;
    huggingface)
      [[ "${MODEL_REPO:-}" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || fail 'MODEL_REPO 請填 owner/repo。'
      [[ "${MODEL_FILE:-}" =~ ^[A-Za-z0-9][A-Za-z0-9_./-]*\.basalt$ && "$MODEL_FILE" != *..* ]] \
        || fail 'MODEL_FILE 必須是倉庫內的 .basalt 檔名。'
      # 同一個倉庫與檔案而沒給 revision：沿用保存的，不換成 main。
      wanted="${HF_REVISION:-}"
      [[ -n "$wanted" || "$S_SOURCE" != huggingface || "$MODEL_REPO" != "$S_REPO" || "$MODEL_FILE" != "$S_FILE" ]] \
        || wanted=$S_REVISION
      wanted="${wanted:-main}"
      HUB_TOKEN="$(trimmed "${HF_TOKEN:-}")"
      [[ -n "$HUB_TOKEN" ]] || HUB_TOKEN="$(trimmed "${HUGGING_FACE_HUB_TOKEN:-}")"
      say "下載／檢查：$MODEL_REPO / $MODEL_FILE"
      [[ ! "$HUB_TOKEN" =~ [[:space:][:cntrl:]] ]] || fail 'Hugging Face token 含有空白或控制字元，請重新設定。'
      # 同一個倉庫而保存的模型和載入時不同：大小相符的檔案也比對內容。
      recheck=''
      if [[ "$ACTION" == switch && "$S_SOURCE" == huggingface && "$MODEL_REPO" == "$S_REPO" ]]; then
        saved_states
        [[ "$MODEL_STATE" == intact ]] || recheck=1
      fi
      fetched="$(fetch_model "$MODEL_REPO" "$MODEL_FILE" "$wanted" "$recheck")" || fail '模型下載失敗。'
      MODEL=${fetched#*$'\t'}
      SOURCE=huggingface REPO=$MODEL_REPO FILE=$MODEL_FILE REVISION=$wanted COMMIT=${fetched%%$'\t'*}
      # 要求的就是保存的 commit（倉庫與檔案也相同）：保存的 revision 維持原來的名稱。
      [[ -z "$S_COMMIT" || "$wanted" != "$S_COMMIT" || "$REPO" != "$S_REPO" || "$FILE" != "$S_FILE" ]] \
        || REVISION=$S_REVISION
      ;;
    '') [[ -n "$MODEL" ]] || fail '首次部署需要指定模型（--model-path，或 --repo 加 --file）。' ;;
    *) fail 'MODEL_SOURCE 只接受 local 或 huggingface。' ;;
  esac
fi
[[ -f "$MODEL" && "$MODEL" == *.basalt ]] || fail "找不到 .basalt 模型檔：$MODEL"
[[ "$NAME" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$ ]] || fail 'MODEL_NAME 請用英數、點、底線、連字號，最多 80 字元。'
[[ "$CTX" =~ ^[1-9][0-9]*$ ]] || fail 'CTX_SIZE 必須是正整數。'
[[ "$MODEL" != *'"'* && "$MODEL" != *\\* && "$MODEL" != *$'\n'* ]] || fail '模型路徑不可含引號、反斜線或換行。'
# 建立 Key 與寫設定用的是 Key 檔此刻的內容。
load_key; require_key
if [[ "$KEY_STATE" == absent ]]; then
  ( set +o pipefail; head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' | sed 's/^/sk-risu-/' > "$KEY.tmp" )
  mv -f "$KEY.tmp" "$KEY"
  load_key
  ! risu_saved basalt || say '原本的 API Key 檔不存在或是空的，已建立新的 Key：先前發出的 Key 全部失效。執行 risu key 查看新的 Key。'
fi
chmod 600 "$KEY"

# Basalt 只綁 loopback；Host 檢查交給 Gateway，所以這裡放行轉送進來的 Host。
# 每次啟動一個新的設定檔，之後不改寫：執行中引擎的設定檔一直是它啟動時讀的內容。
template="$APP/run/config.XXXXXX.json"
CONFIG="$(mktemp "$template")" \
  && printf '{\n  "version": 2,\n  "models": [{ "model": "%s", "alias": "%s", "gpu": 0, "max-context": %s }],\n  "server": { "host": "127.0.0.1", "port": %s, "allowed-host": ["*"] }\n}\n' \
    "$MODEL" "$NAME" "$CTX" "$PRIVATE" > "$CONFIG" \
  || fail "寫不出引擎的設定檔：${CONFIG:-$template}。服務沒有停止。"

# Caddyfile 與 deploy_student_llama.sh 產生的相同：完整比對 Key、只放行三條 API 路徑。
# 可用的 Key 只含英文字母、數字、- 與 _，不含 Caddyfile 的特殊字元。
cat > "$CADDYFILE.tmp" <<CADDYFILE_EOF
{
    admin off
    persist_config off
    auto_https off
    grace_period 20s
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
http://:$PORT {
    bind 0.0.0.0
    @unauthorized {
        not vars_regexp auth {http.request.header.Authorization} "^Bearer (?:$API_KEY)\$"
    }
    @models {
        method GET
        path_regexp models ^/v1/models\$
    }
    @inference {
        method POST
        path_regexp inference ^/v1/(chat/completions|completions)\$
    }
    route {
        header Cache-Control no-store
        respond @unauthorized "Unauthorized" 401
        request_body {
            max_size 4194304
        }
        reverse_proxy @models 127.0.0.1:$PRIVATE {
            transport http {
                dial_timeout 20s
                response_header_timeout 3600s
                read_timeout 3600s
                write_timeout 3600s
            }
        }
        reverse_proxy @inference 127.0.0.1:$PRIVATE {
            transport http {
                dial_timeout 20s
                response_header_timeout 3600s
                read_timeout 3600s
                write_timeout 3600s
            }
        }
        respond "Not Found" 404
    }
}
CADDYFILE_EOF
chmod 600 "$CADDYFILE.tmp"
mv -f "$CADDYFILE.tmp" "$CADDYFILE"
export XDG_DATA_HOME="$APP/data" XDG_CONFIG_HOME="$APP/caddy"
"$CADDY" validate --config "$CADDYFILE" --adapter caddyfile 2>&1 | hide_keys >&2 || fail 'Caddyfile 驗證失敗。'

# Basalt 讀這份副本。寫不出來就不停止現有的服務，也不啟動引擎。
printf '%s\n' "$API_KEY" > "$ENGINE_KEY.tmp" && mv -f "$ENGINE_KEY.tmp" "$ENGINE_KEY" \
  || fail "寫不出引擎要讀的 API Key 副本：$ENGINE_KEY。服務沒有停止。"

# 解開連結後的位置，以及這次要載入的檔案的大小與修改時間。
LOCATION="$(resolved "$MODEL")"
facts="$(stat -L -c '%s %Y' -- "$MODEL")"
printf 'BASALT_HOME=%s\nMODEL=%s\nNAME=%s\nCTX=%s\nPORT=%s\nPRIVATE=%s\n' \
  "$HOME_DIR" "$MODEL" "$NAME" "$CTX" "$PORT" "$PRIVATE" > "$SAVED.tmp"
printf 'SOURCE=%s\nREPO=%s\nFILE=%s\nREVISION=%s\nCOMMIT=%s\nLOCATION=%s\nSIZE=%s\nMTIME=%s\n' \
  "$SOURCE" "$REPO" "$FILE" "$REVISION" "$COMMIT" "$LOCATION" "${facts% *}" "${facts#* }" >> "$SAVED.tmp"
mv -f "$SAVED.tmp" "$SAVED"

stop_server
# 啟動服務之前它的 port 要是空的，之後的回應才一定來自這次啟動的服務。
busy="$(port_free basalt "$PRIVATE")" || fail "$busy"
log_size="$(stat -c %s "$LOG" 2>/dev/null || echo 0)"
say "啟動 basalt serve（loopback port $PRIVATE，模型 $NAME）…"
# 背景子 shell 以 exec 換成 basalt，$! 才是 basalt 自己的 PID；輸出全部導向記錄檔，
# 否則留著的子 shell 會握住 SSH 的輸出管線，讓 Operator 端永遠等不到結束。
# 啟動服務時關閉的 fd 3 到 6 是操作的鎖，意義見 operation.sh。
(
  cd "$HOME_DIR" || exit 1
  export PATH="$(dirname "$UV"):$PATH"
  export RISU_SERVICE=basalt   # 標記由子程序繼承，processes.sh 以它認出 RISU 啟動的服務
  exec setsid nohup ./bin/basalt serve --config "$CONFIG" --api-key-file "$ENGINE_KEY"
) >> "$LOG" 2>&1 < /dev/null 3>&- 4>&- 5>&- 6>&- &
pid=$!
record_process "$PIDFILE" "$pid"
started=$PROCESS_START

loaded=0
waited=0
reported=0
# waited 是自己數的秒數：每輪 sleep 1 秒；health 用滿它的 5 秒上限（curl 的 exit status 28）再加 5。
while (( waited <= LOAD_LIMIT )); do
  # 每次檢查前先等 1 秒。
  sleep 1
  waited=$((waited + 1))
  # 剛啟動時 exec 可能還沒完成：只比 PID 與啟動時間。
  still_running "$pid" "$started" || { show_log "$LOG" "$log_size" 30; fail "basalt 啟動後隨即結束。請看 $LOG"; }
  # 引擎還沒監聽時不送請求，繼續等。
  health_status=1 reply=''
  if own_listeners "$PRIVATE"; then health_status=0; reply="$(health "$PRIVATE")" || health_status=$?; fi
  if (( health_status == 0 )) && [[ "$reply" =~ \"loaded\"[[:space:]]*:[[:space:]]*true ]]; then loaded=1; break; fi
  if (( health_status == 28 )); then waited=$((waited + 5)); fi
  if (( waited - reported >= 60 )); then say "仍在載入模型…（已等 $waited 秒）"; reported=$waited; fi
done
(( loaded )) || fail "等了 $LOAD_LIMIT 秒模型仍未載入完成。請看 $LOG"

say "啟動 Gateway（caddy，port $PORT）…"
busy="$(port_free basalt "$PORT")" || fail "$busy"
caddy_log_size="$(stat -c %s "$CADDY_LOG" 2>/dev/null || echo 0)"
(
  export RISU_SERVICE=basalt
  exec setsid nohup "$CADDY" run --config "$CADDYFILE" --adapter caddyfile
) >> "$CADDY_LOG" 2>&1 < /dev/null 3>&- 4>&- 5>&- 6>&- &
pid=$!
record_process "$CADDY_PIDFILE" "$pid"
started=$PROCESS_START
for i in $(seq 1 40); do
  # 每次檢查前先等 0.5 秒。
  sleep 0.5
  code=000
  # 引擎的 port 只多容許沒有人監聽：這個請求不帶 Key，引擎是否還在由 verify 查。
  own_listeners "$PRIVATE" || true
  ! own_listeners "$PORT" \
    || code="$(loopback_curl -sS --max-time 3 -o /dev/null -w '%{http_code}' \
      "http://127.0.0.1:$PORT/v1/models" 2>/dev/null || true)"
  [[ "$code" == 401 ]] && break
  still_running "$pid" "$started" || { show_log "$CADDY_LOG" "$caddy_log_size" 20; fail "caddy 啟動後隨即結束。請看 $CADDY_LOG"; }
done
[[ "$code" == 401 ]] || fail "Gateway 沒有就緒（未帶 Key 的請求得到 $code，應為 401）。請看 $CADDY_LOG"
# 之後的檢查比對這次操作寫下的設定。
S_NAME=$NAME S_MODEL=$MODEL S_CTX=$CTX CHECK_FOR=requested
[[ "$ACTION" != restart ]] || CHECK_FOR=saved
verify
answer "Base URL（經 risu tunnel）：http://127.0.0.1:$PORT/v1　模型名稱：$NAME"
