# RISU：取得鎖之後、部署腳本之前，決定操作哪一個家族；不能進行時回報事實後以 1 結束。
# deploy.py 把本檔組在 operation.sh 與 processes.sh 之後。
# 這裡不用 here-document 與 here-string：磁碟滿時 status、stop 與 key 也要能用。

# classic 設定的檢查：JSON 物件，name 與 path 是非空字串。以 3 表示壞掉。
risu_check_config='
import json, sys
try:
    with open(sys.argv[1], "rb") as file:
        saved = json.load(file)
    good = isinstance(saved, dict) and all(isinstance(saved.get(key), str) and saved[key] for key in ("name", "path"))
except (OSError, ValueError):
    good = False
sys.exit(0 if good else 3)
'

# Basalt 的紀錄：一般檔案、沒有 NUL，六行都在而且格式是部署腳本要求的。
risu_env_readable() {
    local text='' key value port=''
    [[ -f $risu_env ]] || return 1
    # read 讀到 NUL 才會成功。整個內容由它讀進來，Bash 不會印警告。
    ! { IFS= read -r -d '' text < "$risu_env"; } 2>/dev/null || return 1
    text=$'\n'$text
    for key in BASALT_HOME MODEL NAME CTX PORT PRIVATE; do
        [[ $text == *$'\n'"$key="* ]] || return 1
        value=${text#*$'\n'"$key="}
        value=${value%%$'\n'*}
        case $key in
            BASALT_HOME) [[ -n $value ]] ;;
            MODEL) [[ $value == /*.basalt ]] ;;
            NAME) [[ $value =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$ ]] ;;
            CTX) [[ $value =~ ^[1-9][0-9]*$ ]] ;;
            PORT) port=$value; [[ $value =~ ^[1-9][0-9]*$ && $value -le 65535 ]] ;;
            PRIVATE) [[ $value =~ ^[1-9][0-9]*$ && $value -le 65535 && $value != "$port" ]] ;;
        esac || return 1
    done
}

# risu_readable <家族>：保存的設定讀得到時回傳 0。
risu_readable() {
    local rc=0
    if [[ $1 == basalt ]]; then risu_env_readable; return; fi
    [[ -f $risu_config ]] || return 1
    # 只有檢查明確回答壞掉才算；Python 本身不能用時，由之後的步驟說明。
    python3 -IB -c "$risu_check_config" "$risu_config" < /dev/null > /dev/null 2>&1 || rc=$?
    (( rc != 3 ))
}

# 另一個家族的服務正在執行時回報事實後結束，無法判斷時說出原因後結束：
# risu_refuse_other_running <這次要操作的家族>。
risu_refuse_other_running() {
    local other=basalt rc=0
    [[ $1 != basalt ]] || other=classic
    risu_services "$other" || rc=$?
    (( rc != 2 )) || risu_refuse_unknown
    (( rc )) || { printf 'RISU-FACT\tother-running\t%s\n' "$other"; exit 1; }
}

# 首次 deploy 沒有指定模型時回報事實後結束：risu_require_model <classic|basalt>。
# 部署腳本在 port 檢查之後、建立任何東西之前呼叫。
risu_require_model() {
    local other=basalt rc=0
    [[ -z ${MODEL_SOURCE:-}${MODEL_REPO:-}${LOCAL_MODEL_PATH:-} ]] || return 0
    ! risu_saved "$1" || return 0
    [[ $1 != basalt ]] || other=classic
    risu_has_state "$other" || rc=$?
    if (( rc )); then risu_fact no-model "$1"; else risu_fact no-model "$1" other; fi
    exit 1
}

# risu_select <classic|basalt|空字串>：空字串時選有狀態的那個家族。選定的家族放進 risu_kind。
risu_select() {
    [[ $risu_action != limits ]] || return 0
    local family=$1 classic=0 basalt=0 other=basalt rc=0
    if [[ -z $family ]]; then
        risu_has_state classic || classic=$?
        risu_has_state basalt || basalt=$?
        # stop 把無法判斷當成有。
        [[ $risu_action != stop ]] || { classic=${classic/2/0} basalt=${basalt/2/0}; }
        # 兩碼依序是 classic、basalt：0 有、1 沒有、2 無法判斷。
        case $classic$basalt in
            00) printf 'RISU-FACT\tengine-needed\n'; exit 1 ;;
            01) family=classic ;;
            10) family=basalt ;;
            11) risu_report_no_deployment classic ;;
            02 | 20)
                family=classic
                [[ $basalt != 0 ]] || { family=basalt other=classic; }
                # 只回答的指令可以憑保存的設定繼續。
                [[ $risu_action =~ ^(status|verify|key)$ ]] && risu_saved "$family" || risu_refuse_unknown
                risu_note_unknown "$other" ;;
            *) risu_refuse_unknown ;;
        esac
    fi
    risu_kind=$family
    # 鎖檔那一行在下面的判斷之前寫好，同時執行的指令才看得到是哪個操作。
    risu_family "$family"
    # stop 不需要讀得到設定。
    if [[ $risu_action != stop ]] && risu_saved "$family" && ! risu_readable "$family"; then
        printf 'RISU-FACT\tunreadable\t%s\n' "$family"
        exit 1
    fi
    case $risu_action in
        deploy)
            risu_has_state "$family" || rc=$?
            (( rc != 2 )) || risu_refuse_unknown
            (( rc )) || risu_had_state=1 ;;
        stop)
            risu_has_state "$family" || rc=$?
            (( rc != 1 )) || risu_report_no_deployment "$family" ;;
        # 其他指令要有保存的設定；只剩服務程序的部署只能停止。
        *) risu_saved "$family" || risu_report_no_deployment "$family" ;;
    esac
    case $risu_action in
        deploy|switch|restart) risu_refuse_other_running "$family" ;;
    esac
}
