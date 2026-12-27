#!/usr/bin/env bash
# Provider-neutral Linux AMD64 / ARM64 CUDA deployment with llama.cpp or vLLM. Service files: /workspace; existing local weights are read in place.
# INFERENCE_ENGINE=llama.cpp (single GGUF) or vllm (Transformers/safetensors directory).
# MODEL_SOURCE=huggingface (default) or local with an absolute LOCAL_MODEL_PATH on this Linux host.
# Older MODEL_SOURCE=vault deployments continue using VAULT_MODEL_PATH under /vault.
# Export HF_TOKEN separately for Hugging Face if needed. Do not paste real tokens into this script.
# No request rate limits.
set +x
set -Eeuo pipefail
umask 077
# token 只給模型下載步驟，不讓這支腳本啟動的其他程序繼承。
export -n HF_TOKEN HUGGING_FACE_HUB_TOKEN

# ---------- Common / advanced settings ----------
# Blank means: retain saved configuration; first deployment uses the stated default.
# The wizard fills model, context, parallel, gateway and optional vLLM memory settings.
GATEWAY_KIND="${GATEWAY_KIND:-}"             # caddy | nginx; first use: caddy
GATEWAY_BIND="${GATEWAY_BIND:-}"             # initial 0.0.0.0 for managed ingress; self-host: 127.0.0.1
OPENAI_BASE_URL="${OPENAI_BASE_URL:-}"       # optional public HTTPS API URL; blank falls back to legacy CLASS_LLM_BASE_URL / saved URL
EXPECTED_CPU_ARCH="${EXPECTED_CPU_ARCH:-}"   # optional amd64 | arm64; checked against uname
PUBLIC_PORT="${PUBLIC_PORT:-}"               # first use: 18081, forward only through your trusted HTTPS ingress
PRIVATE_PORT="${PRIVATE_PORT:-}"             # first use: 18080, bound to 127.0.0.1 only
CTX_SIZE="${CTX_SIZE:-}"                     # first use: 8192; tune for model / GPU memory
PARALLEL="${PARALLEL:-}"                     # first use: 2; scheduling slots, not rate limiting
VLLM_KV_CACHE_GIB="${VLLM_KV_CACHE_GIB:-}"   # integer GiB per GPU | auto; blank retains saved value
VLLM_GPU_MEMORY_UTILIZATION="${VLLM_GPU_MEMORY_UTILIZATION:-}"  # optional (0, 1]; image default when unset
N_GPU_LAYERS="${N_GPU_LAYERS:-}"             # first use: 999; GPU offload layers
BODY_LIMIT_BYTES="${BODY_LIMIT_BYTES:-}"     # first use: 4194304; request size, not request rate
CONNECT_TIMEOUT_SECONDS="${CONNECT_TIMEOUT_SECONDS:-}"   # first use: 20
RESPONSE_TIMEOUT_SECONDS="${RESPONSE_TIMEOUT_SECONDS:-}" # first use: 3600
SHUTDOWN_GRACE_SECONDS="${SHUTDOWN_GRACE_SECONDS:-}" # first use: 20; Caddy restart grace. RISU ends the Gateway after 45 seconds
STUDENT_COUNT="${STUDENT_COUNT:-}"           # teacher first use: 40; existing keys retained
LLAMA_SERVER_BIN="${LLAMA_SERVER_BIN:-}"     # blank: discover compatible existing llama-server
CADDY_VERSION="${CADDY_VERSION:-}"           # first use: 2.11.9; saved version otherwise
# Review date 2026-11-20; official release asset SHA-256 (not a promise of zero vulnerabilities):
# https://github.com/caddyserver/caddy/releases/tag/v2.11.9
# AMD64: 5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb
# ARM64: 5e377cff994fc9362a6fcf695c53f226cfca3a3ef85bd3a3687cf252d6310165
# When changing CADDY_VERSION, supply the corresponding official archive checksum below.
CADDY_SHA256_AMD64="${CADDY_SHA256_AMD64:-}"
CADDY_SHA256_ARM64="${CADDY_SHA256_ARM64:-}"
export OPENAI_BASE_URL
export GATEWAY_KIND GATEWAY_BIND EXPECTED_CPU_ARCH PUBLIC_PORT PRIVATE_PORT CTX_SIZE PARALLEL N_GPU_LAYERS
export VLLM_KV_CACHE_GIB VLLM_GPU_MEMORY_UTILIZATION
export BODY_LIMIT_BYTES CONNECT_TIMEOUT_SECONDS RESPONSE_TIMEOUT_SECONDS
export SHUTDOWN_GRACE_SECONDS
export STUDENT_COUNT LLAMA_SERVER_BIN CADDY_VERSION CADDY_SHA256_AMD64 CADDY_SHA256_ARM64
# -----------------------------------------------
ACTION="${1:-deploy}"
VALUE="${2:-}"
APP=/workspace/student-llm
case "$ACTION" in
  deploy|switch|restart|status|stop|verify|limits) [[ $# -le 1 ]] || { echo '此動作不接受額外參數。' >&2; exit 2; } ;;
  key|rotate-key|add-students) [[ $# -eq 2 ]] || { echo 'key/rotate-key 需代號；add-students 需人數（教師版）。' >&2; exit 2; } ;;
  *) echo '用法：[deploy|switch|restart|status|stop|verify]；教師另有 key/rotate-key ID、add-students N。' >&2; exit 2 ;;
esac
# 本腳本由 runnable_script() 和 operation.sh、processes.sh、settings.sh 組在一起執行，不能單獨執行。
# RISU 在本腳本之前放了兩個不匯出的變數：LIMITS_PY 是 limits.py，RISU_PYTHON 是 manager.py 與它的模組。
# 可由 RISU_*_SECONDS 指定的時間限制（秒）：停止服務的寬限定義在 processes.sh，其他在 limits.py。
# limits 只讀環境變數並印出結果：不需要 Deployment，也不寫任何檔案。
if [[ "$ACTION" == limits ]]; then
  python3 -IB -c "$LIMITS_PY"
  printf '%s\n' "RISU_ENGINE_GRACE_SECONDS=$(grace_period classic engine)" \
    "RISU_GATEWAY_GRACE_SECONDS=$(grace_period classic gateway)"
  exit
fi
[[ "$EUID" -eq 0 ]] || { echo '請在 Linux 伺服器的 root Bash 執行，不是在 Windows PowerShell。' >&2; exit 1; }
[[ "$(uname -s)" == Linux ]] || { echo '僅支援 Linux AMD64／ARM64 與 NVIDIA CUDA；Apple Silicon 請用 deploy_mlx.sh。' >&2; exit 1; }
case "$(uname -m)" in x86_64) ACTUAL_CPU_ARCH=amd64 ;; aarch64) ACTUAL_CPU_ARCH=arm64 ;; *) echo '僅支援 Linux AMD64 / ARM64。' >&2; exit 1 ;; esac
[[ -z "$EXPECTED_CPU_ARCH" || "$EXPECTED_CPU_ARCH" == "$ACTUAL_CPU_ARCH" ]] || { echo '所選 CPU 架構與這台機器不符；請重新選擇相容範本。' >&2; exit 1; }
# stop 不需要 Python。
[[ "$ACTION" == stop ]] || command -v python3 >/dev/null || { echo '請先準備 Python 3、CUDA 與所選推論引擎。' >&2; exit 1; }
export HF_HOME="$APP/cache/huggingface"
export HF_HUB_CACHE="$HF_HOME/hub"
export XDG_CACHE_HOME="$APP/cache"
export XDG_DATA_HOME="$APP/data"
export XDG_CONFIG_HOME="$APP/caddy"
export PIP_CACHE_DIR="$APP/cache/pip"
export TMPDIR="$APP/tmp"
export HF_HUB_DISABLE_TELEMETRY=1
# Python 由 stdin 讀程式：不寫到磁碟，也不匯入目前資料夾裡同名的檔案。
manager() { printf '%s' "$RISU_PYTHON" | python3 /dev/stdin "$@"; }
# Refuse unknown listeners before dependency installation or service changes.
if [[ "$ACTION" != key && "$ACTION" != status && "$ACTION" != stop ]]; then
  manager check
fi
# deploy 在建立任何東西之前：有保存的設定就和這次要求的比對，沒有就要指定模型。
if [[ "$ACTION" == deploy ]]; then
  if risu_saved classic; then
    rc=0
    risu_services classic || rc=$?
    running=running
    (( rc != 1 )) || running=stopped
    manager compare "$running"
  else
    risu_require_model classic
  fi
fi
# 把這次操作寫進紀錄，連同之前的服務狀態。
if [[ "$ACTION" == deploy || "$ACTION" == switch || "$ACTION" == restart || "$ACTION" == stop ]]; then
  earlier="$(earlier_state classic "$APP/config.json" 2>/dev/null)" || earlier=unknown
  # restart 在任何變更之前：Gateway 不檢查 Key 時停止全部服務。結果如何都寫紀錄，用停止之前讀到的狀態。
  rc=0
  [[ "$ACTION" != restart ]] || manager open-gateway || rc=$?
  risu_record "$earlier"
  (( rc == 0 )) || exit 1
fi
# restart 只在有服務執行時說會中斷請求：由程序判斷的 earlier 交給 manager.py，指令列不變。
[[ "$ACTION" != restart ]] || export RISU_EARLIER=$earlier
# 操作紀錄之後才檢查：因為 Key 檔或保存的檔案而停下的指令也留下紀錄。
if [[ "$ACTION" == deploy || "$ACTION" == switch || "$ACTION" == restart ]]; then
  manager check-key
fi
# stop 不讀設定：先 Gateway 再引擎，都結束了才刪除程序紀錄與引擎讀的 Key 副本。
if [[ "$ACTION" == stop ]]; then
  end_services classic gateway engine || exit 1
  # 刪不掉時 rm 說明系統給的原因，照常繼續。
  rm -f "$APP"/run/{nginx,caddy,llama,vllm}.json "$APP/secrets/engine-api-key.txt" || true
  echo '本腳本管理的服務已停止；模型、設定與金鑰均保留。'
  exit 0
fi
# 首次 deploy：之前留下的服務在建立環境與下載之前停止；停不掉就不繼續。
if [[ "$ACTION" == deploy ]] && ! risu_saved classic; then
  # 停止之前先看下載要用的 token（不下載時 RISU 已經移除它）。規則和 manager.py 的 HUB_TOKEN 與 download() 相同，
  # 改的時候兩邊一起改。token 只經 stdin 交給 Python。
  [[ "${HF_TOKEN:-}" == *[![:space:]]* ]] || HF_TOKEN="${HUGGING_FACE_HUB_TOKEN:-}"
  printf '%s' "$HF_TOKEN" | python3 -IB -c '
import re, sys
token = sys.stdin.buffer.read().decode("utf-8", "replace").replace("\r", "").replace("\n", "").strip()
sys.exit(1 if re.search(r"[\s\x00-\x1f\x7f-\x9f]", token) else 0)' || { echo 'Hugging Face token 含有空白或控制字元，請重新設定。' >&2; exit 1; }
  rc=0
  risu_services classic || rc=$?
  if (( rc != 1 )); then
    echo '先停止之前留下的服務；部署完成之前沒有服務。' >&2
    end_services classic gateway engine || { echo '看現在的狀態：risu status' >&2; exit 1; }
  fi
fi
# 保存的模型或執行檔不能用而拒絕的 deploy 也留下紀錄；在建立資料夾與任何安裝之前。
if [[ "$ACTION" == deploy ]] && risu_saved classic; then
  manager check-saved "$running"
fi
# restart 在停止任何服務之前，保存的模型與推論引擎程式要完好。
if [[ "$ACTION" == restart ]]; then
  running=running
  [[ "$earlier" != stopped ]] || running=stopped
  manager check-restart "$running"
fi
# 資料夾與權限在操作紀錄之後才動：在那之前被拒絕的指令不建立部署的資料夾，也不改權限。
if [[ "$ACTION" == deploy || "$ACTION" == switch || "$ACTION" == restart ]]; then
  mkdir -p "$APP"/{secrets,logs,nginx,caddy,bin,data,run,tmp,cache/pip,cache/huggingface} /workspace/models
  chmod 755 "$APP" "$APP/logs" "$APP/tmp"
  chmod 700 "$APP/secrets" "$APP/run" "$APP/caddy" "$APP/nginx" "$APP/bin" "$APP/data"
elif [[ "$ACTION" == verify ]]; then
  # verify 只在 logs/ 不見時建立它（放 Nginx 稽核的結果），不改資料夾與 API Key 檔的權限。
  mkdir -p "$APP/logs"
fi
# 下載模型要用 hf-venv 裡的套件；其他動作用系統的 python3。
manager_python=python3
give_token=''
if [[ "$ACTION" == switch ]] || { [[ "$ACTION" == deploy ]] && ! risu_saved classic; }; then
  model_source="$(manager model-source)"
  if [[ "$model_source" == huggingface ]]; then
    exec 8> "$APP/run/hf-setup.lock"
    flock 8
    manager_python="$APP/hf-venv/bin/python"
    if [[ ! -x "$manager_python" ]]; then
      if ! python3 -m venv "$APP/hf-venv" >&2; then
        manager dependencies
        python3 -m venv "$APP/hf-venv" >&2
      fi
    fi
    if ! "$manager_python" -c 'import huggingface_hub' 2>/dev/null; then
      "$manager_python" -m pip install 'huggingface_hub>=0.34,<2' >&2
    fi
    exec 8>&-
    # 只有真的要下載模型的 manager.py 拿得到 token，一律用 HF_TOKEN 這個名稱；沒有 token 就不設。
    [[ "${HF_TOKEN:-}" == *[![:space:]]* ]] || HF_TOKEN="${HUGGING_FACE_HUB_TOKEN:-}"
    [[ -z "$HF_TOKEN" ]] || give_token=1
  fi
fi
# Nothing follows the manager: its exit status is the script's.
(
  [[ -z "$give_token" ]] || export HF_TOKEN
  exec "$manager_python" /dev/stdin "$ACTION" ${VALUE:+"$VALUE"} < <(printf '%s' "$RISU_PYTHON")
)
