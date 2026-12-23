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
SHUTDOWN_GRACE_SECONDS="${SHUTDOWN_GRACE_SECONDS:-}" # first use: 20; Caddy restart grace
CLASSROOM_TEST_MAX_TOKENS="${CLASSROOM_TEST_MAX_TOKENS:-}" # first use: 512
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
export BODY_LIMIT_BYTES CONNECT_TIMEOUT_SECONDS RESPONSE_TIMEOUT_SECONDS CLASSROOM_TEST_MAX_TOKENS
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
# 可由 RISU_*_SECONDS 指定的時間限制（秒）只有這一份定義：limits 動作直接執行它，manager.py 匯入它
# （service.sh 啟動 manager.py 時不經過本腳本的開頭）。
# 用單引號字串：TMPDIR 指定之前不用需要暫存檔的寫法。Python 的部分只用雙引號。
LIMITS_PY='@@limits.py@@'
# limits 只讀環境變數並印出結果：不需要 Deployment，也不寫任何檔案。
if [[ "$ACTION" == limits ]]; then
  python3 -IB -c "$LIMITS_PY"
  exit
fi
[[ "$EUID" -eq 0 ]] || { echo '請在 Linux 伺服器的 root Bash 執行，不是在 Windows PowerShell。' >&2; exit 1; }
[[ "$(uname -s)" == Linux ]] || { echo '僅支援 Linux AMD64／ARM64 與 NVIDIA CUDA；Apple Silicon 請用 deploy_mlx.sh。' >&2; exit 1; }
case "$(uname -m)" in x86_64) ACTUAL_CPU_ARCH=amd64 ;; aarch64) ACTUAL_CPU_ARCH=arm64 ;; *) echo '僅支援 Linux AMD64 / ARM64。' >&2; exit 1 ;; esac
[[ -z "$EXPECTED_CPU_ARCH" || "$EXPECTED_CPU_ARCH" == "$ACTUAL_CPU_ARCH" ]] || { echo '所選 CPU 架構與這台機器不符；請重新選擇相容範本。' >&2; exit 1; }
command -v python3 >/dev/null || { echo '請先準備 Python 3、CUDA 與所選推論引擎。' >&2; exit 1; }
if [[ "$ACTION" != deploy && ! -s "$APP/config.json" ]]; then
  echo '尚未完成首次部署。請先執行對應 deploy 腳本；其他部署目錄不會被接管。' >&2
  exit 1
fi
mkdir -p "$APP"/{secrets,logs,scripts,nginx,caddy,bin,data,run,tmp,cache/pip,cache/huggingface} /workspace/models
chmod 755 "$APP" "$APP/logs" "$APP/tmp"
chmod 700 "$APP/secrets" "$APP/run" "$APP/caddy" "$APP/nginx" "$APP/bin" "$APP/data"
command -v flock >/dev/null || { echo '缺少 flock，請先安裝 util-linux。' >&2; exit 1; }
exec 9> "$APP/run/setup.lock"
flock -n 9 || { echo '另一份安裝程式正在執行。' >&2; exit 1; }
export HF_HOME="$APP/cache/huggingface"
export HF_HUB_CACHE="$HF_HOME/hub"
export XDG_CACHE_HOME="$APP/cache"
export XDG_DATA_HOME="$APP/data"
export XDG_CONFIG_HOME="$APP/caddy"
export PIP_CACHE_DIR="$APP/cache/pip"
export TMPDIR="$APP/tmp"
export HF_HUB_DISABLE_TELEMETRY=1
cat > "$APP/scripts/nginx-audit.py.tmp" <<'CANTUS_NGINX_AUDIT_PY'
@@nginx_audit.py@@
CANTUS_NGINX_AUDIT_PY
chmod 700 "$APP/scripts/nginx-audit.py.tmp"
mv -f "$APP/scripts/nginx-audit.py.tmp" "$APP/scripts/nginx-audit.py"
printf '%s\n' "$LIMITS_PY" > "$APP/limits.py.tmp"
chmod 700 "$APP/limits.py.tmp"
mv -f "$APP/limits.py.tmp" "$APP/limits.py"
cat > "$APP/manager.py.tmp" <<'CANTUS_MANAGER_PY'
@@manager.py@@
CANTUS_MANAGER_PY
chmod 700 "$APP/manager.py.tmp"
mv -f "$APP/manager.py.tmp" "$APP/manager.py"
# Refuse unknown listeners before dependency installation or service changes.
if [[ "$ACTION" != key && "$ACTION" != status ]]; then
  python3 "$APP/manager.py" check
fi
if [[ "$ACTION" == deploy || "$ACTION" == switch || "$ACTION" == restart ]]; then
  python3 "$APP/manager.py" check-key
fi
cat > "$APP/service.sh.tmp" <<'CANTUS_SERVICE_SH'
#!/usr/bin/env bash
set +x
set -Eeuo pipefail
umask 077
export -n HF_TOKEN HUGGING_FACE_HUB_TOKEN
export HF_HOME=/workspace/student-llm/cache/huggingface
export HF_HUB_CACHE="$HF_HOME/hub"
export XDG_CACHE_HOME=/workspace/student-llm/cache
export XDG_DATA_HOME=/workspace/student-llm/data
export XDG_CONFIG_HOME=/workspace/student-llm/caddy
export PIP_CACHE_DIR=/workspace/student-llm/cache/pip
export TMPDIR=/workspace/student-llm/tmp
export HF_HUB_DISABLE_TELEMETRY=1
if [[ $# -eq 0 ]]; then set -- status; fi
APP=/workspace/student-llm
manager_python=python3
if [[ "$1" == switch || ( "$1" == deploy && ! -s "$APP/config.json" ) ]]; then
  model_source="$(python3 "$APP/manager.py" model-source)"
  if [[ "$model_source" == huggingface ]]; then
    exec 8> "$APP/run/hf-setup.lock"
    flock 8
    manager_python="$APP/hf-venv/bin/python"
    if [[ ! -x "$manager_python" ]]; then
      if ! python3 -m venv "$APP/hf-venv"; then
        python3 "$APP/manager.py" dependencies
        python3 -m venv "$APP/hf-venv"
      fi
    fi
    if ! "$manager_python" -c 'import huggingface_hub' 2>/dev/null; then
      "$manager_python" -m pip install 'huggingface_hub>=0.34,<2'
    fi
    exec 8>&-
    # 只有真的要下載模型的 manager.py 拿得到 token，一律用 HF_TOKEN 這個名稱；沒有 token 就不設。
    [[ "${HF_TOKEN:-}" == *[![:space:]]* ]] || HF_TOKEN="${HUGGING_FACE_HUB_TOKEN:-}"
    [[ -z "$HF_TOKEN" ]] || export HF_TOKEN
  fi
fi
exec "$manager_python" "$APP/manager.py" "$@"
CANTUS_SERVICE_SH
chmod 700 "$APP/service.sh.tmp"
mv -f "$APP/service.sh.tmp" "$APP/service.sh"
# deploy 與 switch 可能下載模型，token 交給 service.sh；其他動作不交出去。
if [[ "$ACTION" == deploy || "$ACTION" == switch ]]; then export HF_TOKEN HUGGING_FACE_HUB_TOKEN; fi
# Nothing follows the manager: its exit status is the script's.
if [[ -n "$VALUE" ]]; then
  exec "$APP/service.sh" "$ACTION" "$VALUE"
else
  exec "$APP/service.sh" "$ACTION"
fi
