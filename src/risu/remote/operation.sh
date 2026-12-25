# RISU：一台 Remote Host 同一時間只執行一個操作。deploy.py 把本檔組在部署腳本之前；$1 是動作，
# 家族（classic、basalt）確定之後呼叫 risu_family。
# 這裡不用 here-document 與 here-string：磁碟滿時 status 與 stop 也要能用。
# 單獨執行組好的檔案時，和經 CLI 一樣：tee 等子程序拿不到 token。
export -n HF_TOKEN HUGGING_FACE_HUB_TOKEN
risu_action=${1:-deploy}
risu_lock=/workspace/risu/operation.lock
risu_stop_lock=/workspace/risu/stop.lock   # stop 另有自己的鎖，才能和 prepare 同時進行
risu_beside_prepare=''                     # stop 在 prepare 旁邊執行，operation.lock 是 prepare 的
risu_running=''   # status 看到的進行中操作屬於哪個家族
risu_unlocked=''  # 鎖不能用而指令照常進行
risu_record_file=''  # 這次操作的紀錄；空的表示結束時不寫
risu_old_held=''   # 已經取得 v0.1.0 鎖的家族
risu_had_state=''  # deploy 開始時自己的家族已經有部署
risu_unknown=()    # 無法判斷的服務程序（PID → 類）；grep 不能執行時在 0
# 兩個家族保存設定的位置。
risu_config=/workspace/student-llm/config.json
risu_env=/workspace/basalt-llm/risu.env

# 回報另一個操作正在執行：操作、家族、開始時間，安裝系統套件時再加 packages；讀不出是哪一個時不帶值。
risu_report_busy() {
    printf 'RISU-FACT\tbusy'
    (( $# == 0 )) || printf '\t%s' "$@"
    printf '\n'
}

# 回報一個事實：risu_fact <名稱> <值>…。值裡的 tab、CR、LF 換成空白，欄位才不會錯位。
risu_fact() {
    local value
    printf 'RISU-FACT\t%s' "$1"
    shift
    for value; do printf '\t%s' "${value//[$'\t\r\n']/ }"; done
    printf '\n'
}

# 回報鎖檔（預設 operation.lock）那一行寫的操作；那一行是空的或看不懂時不帶值。
risu_report_holder() {
    local line=''
    { IFS= read -r line < "${1:-$risu_lock}"; } 2>/dev/null || true
    if [[ $line =~ ^(deploy|switch|restart|stop|prepare)\ (classic|basalt|-)\ ([0-9]{1,10})(\ packages)?$ ]]; then
        risu_running=${BASH_REMATCH[2]}
        risu_report_busy "${BASH_REMATCH[@]:1:3}" ${BASH_REMATCH[4]:+packages}
    else
        risu_report_busy
    fi
}

# 不能確保一次只有一個操作：<flock（沒有這個指令）或 lock（檔案系統不支援）>。
# stop 照常停止，status 照常回報並說明，其他指令停下。
risu_cannot_lock() {
    risu_unlocked=1
    [[ $risu_action != stop ]] || return 0
    printf 'RISU-FACT\tmissing\t%s\n' "$1"
    [[ $risu_action == status ]] || exit 1
}

# 取鎖，最多等 1 秒：0 取得，1 有人持有；flock 以其他狀態結束是鎖不能用。
risu_flock() {
    local rc=0
    [[ -z $risu_unlocked ]] || return 0
    flock -w 1 "$@" || rc=$?
    (( rc < 2 )) || { risu_cannot_lock lock; return 0; }
    return "$rc"
}

# 輸出經 tee 轉出：Operator 的連線消失後 tee 繼續讀完，腳本與它的子程序不會收到寫入錯誤。
# 在取得鎖之前呼叫，tee 才不持有鎖。
risu_relay() {
    exec > >(tee -p /dev/null); risu_out=$!
    exec 2> >(tee -p /dev/null >&2); risu_err=$!
    trap risu_end EXIT
    # 被訊號結束不算結束：沒有這個 trap，EXIT trap 看到的 $? 是 0；有了它是 143，risu_end 不記錄。
    trap 'exit 143' TERM HUP INT
}

# 首次 deploy 到寫操作紀錄時才建立自己家族的 run 資料夾、取得它的舊鎖，在那之前被拒絕不建立部署的資料夾，也不改權限。
# 判斷之後到這裡可能已經出現另一個部署：再看一次。另一個家族的在建立資料夾之前看，拒絕時才不留下它。
# risu_refuse_other_running 在 settings.sh。
risu_first_deploy() {
    local app=/workspace/student-llm
    [[ $risu_kind != basalt ]] || app=/workspace/basalt-llm
    risu_refuse_other_running "$risu_kind"
    (umask 077 && mkdir -p "$app/run") || exit 1
    risu_old_locks "$risu_kind"
    [[ -z $risu_had_state ]] || return 0
    local rc=0
    risu_has_state "$risu_kind" || rc=$?
    (( rc != 2 )) || risu_refuse_unknown
    if (( rc == 0 )); then
        echo '這段時間這台主機出現了另一個部署，這次的 deploy 沒有執行。請再執行一次。' >&2
        exit 1
    fi
}

# 記下這次操作的開始：<之前的服務狀態：none、running、partly、stopped、unknown>。
# 先寫暫存檔再改名，紀錄不會只有一半。寫不下時 stop 照常停止，其他操作停下。
risu_record() {
    local file=/workspace/risu/$risu_kind-change
    [[ $risu_action != stop ]] || file=/workspace/risu/$risu_kind-stop
    # 看的是這次有沒有取得舊鎖，不是 run 資料夾在不在：它可能在途中由別人建立。
    [[ $risu_action != deploy || $risu_old_held == *"$risu_kind"* ]] || risu_first_deploy
    if (umask 077 && printf 'operation=%s\nstarted=%s\nearlier=%s\n' "$risu_action" "$risu_started" "$1" > "$file.tmp") &&
        mv -f "$file.tmp" "$file"; then
        risu_record_file=$file
    elif [[ $risu_action != stop ]]; then
        echo "寫不了操作紀錄：$file" >&2
        exit 1
    fi
}

# 結束時寫下紀錄的結果、放開鎖、關閉輸出，等兩個 tee 結束（最多約 5 秒），主機上才不會留下它們。
risu_end() {
    local rc=$? outcome=completed
    (( rc == 0 )) || outcome=failed
    # 大於 128 是被訊號結束，不算結束。
    if [[ -n $risu_record_file ]] && (( rc <= 128 )); then
        # 一次寫完兩行。
        { printf 'ended=%(%s)T\noutcome=%s\n' -1 "$outcome" >> "$risu_record_file"; } 2>/dev/null || true
    fi
    # stop.lock 先放開：拿到 operation.lock 的下一個指令才不會又看到它。
    exec 7>&- 3>&- 4>&- 5>&- 6>&- >&- 2>&-
    # 在帶重導向呼叫的函式裡結束時，Bash 5.2 把原本的輸出留在 10 以上的 fd；不關掉，tee 等不到結尾。
    exec 10>&- 11>&- 12>&- 13>&-
    # Bash 5.0 與更早的 wait 只等得到最後一個；逐次查看讓 Bash 把兩個都回收。
    # 最多等約 5 秒：到了只是不再等，輸出由 tee 自己寫完。
    local ticks=250
    while (( ticks-- )) && { kill -0 "$risu_out" 2>/dev/null || kill -0 "$risu_err" 2>/dev/null; }; do
        sleep 0.02 || break
    done
    exit "$rc"
}

# 以 >> 把鎖檔開在 <fd>，不清掉內容、不改修改時間。
# 建不了的鎖檔也沒有人能持有，所以 stop 略過它，其他操作停下。
risu_open() {
    if (umask 077 && : >> "$2") && eval "exec $1>> \"\$2\""; then
        return 0
    elif [[ $risu_action == stop ]]; then
        return 1
    else
        echo "寫不了鎖檔：$2" >&2
        exit 1
    fi
}

# 取得 v0.1.0 的一個鎖：<fd> <家族> <鎖檔>。
risu_old_lock() {
    local since
    # 開啟之前讀：這是持有者開始的時間。
    since=$(stat -c %Y "$3" 2>/dev/null) || since=''
    risu_open "$1" "$3" || return 0
    risu_flock "$1" || { risu_report_busy v0.1.0 "$2" "${since:-$(stat -c %Y "$3")}"; exit 1; }
}

# 取得一個家族在 v0.1.0 用的鎖；它的 run 資料夾不存在時沒有鎖可取。
risu_old_locks() {
    if [[ $1 == classic && -d /workspace/student-llm/run ]]; then
        risu_old_lock 4 classic /workspace/student-llm/run/setup.lock
        risu_old_lock 5 classic /workspace/student-llm/run/manager.lock
        risu_old_held+=$1
    elif [[ $1 == basalt && -d /workspace/basalt-llm/run ]]; then
        risu_old_lock 6 basalt /workspace/basalt-llm/run/setup.lock
        risu_old_held+=$1
    fi
}

# 看一眼 v0.1.0 的一個鎖：<家族> <鎖檔>。唯讀開啟、看完放開，不建立任何東西；有人持有時回報並回傳 1。
risu_look() {
    [[ -f $2 ]] || return 0
    exec 4< "$2"
    risu_flock -s 4 || { risu_running=$1; risu_report_busy v0.1.0 "$1" "$(stat -c %Y "$2")"; return 1; }
    exec 4<&-
}

# 依序看 v0.1.0 的三個鎖，回報第一個有人持有的。
risu_look_old() {
    risu_look classic /workspace/student-llm/run/setup.lock &&
        risu_look classic /workspace/student-llm/run/manager.lock &&
        risu_look basalt /workspace/basalt-llm/run/setup.lock
}

# 鎖檔寫上這次的操作與開始時間；正在安裝系統套件時 $1 是 packages。
# stop 寫在 stop.lock；不在 prepare 旁邊時 operation.lock 也寫。
risu_note() {
    local line="$risu_action $risu_kind $risu_started${1:+ $1}"
    [[ $risu_action != stop ]] || { printf '%s\n' "$line" > "$risu_stop_lock"; } 2>/dev/null || true
    [[ -n $risu_beside_prepare ]] || { printf '%s\n' "$line" > "$risu_lock"; } 2>/dev/null || true
}

# 取 operation.lock（fd 3）。stop 看到那一行是空的，表示持有者還沒寫下自己是誰：
# 最多再看約 5 秒（risu_flock 每次最多等 1 秒）。
risu_take_lock() {
    local line _
    for _ in 1 2 3 4 5; do
        ! risu_flock 3 || return 0
        line=''
        { IFS= read -r line < "$risu_lock"; } 2>/dev/null || true
        [[ $risu_action == stop && -z $line ]] || break
    done
    return 1
}

# operation.lock 那一行寫的是不是 prepare。
risu_prepare_holds() {
    local line=''
    { IFS= read -r line < "$risu_lock"; } 2>/dev/null || true
    [[ $line == 'prepare '* ]]
}

# 看一眼 stop.lock：唯讀開啟、看完放開，不建立任何東西；有人持有時回報並回傳 1。
# 不等待：呼叫端可能正持有 operation.lock，等的期間會讓同時執行的變更指令被誤拒。
risu_look_stop() {
    [[ -f $risu_stop_lock ]] || return 0
    exec 7< "$risu_stop_lock"
    risu_flock -n -s 7 || { risu_report_holder "$risu_stop_lock"; return 1; }
    exec 7<&-
}

# risu_saved <家族>：保存設定的位置上有東西時回傳 0；讀不讀得到由 settings.sh 判斷。
risu_saved() {
    local state=$risu_config
    [[ $1 != basalt ]] || state=$risu_env
    [[ -e $state || -L $state ]]
}

# risu_services <家族>：0 有它的服務程序、1 沒有、2 無法判斷（原因記在 risu_unknown）。
# list_services 在 processes.sh。
risu_services() {
    local pid
    local -a MEMBERS=() UNKNOWN=()
    list_services "$1"
    (( ! ${#MEMBERS[@]} )) || return 0
    (( ${#UNKNOWN[@]} )) || return 1
    for pid in "${!UNKNOWN[@]}"; do risu_unknown[pid]=${UNKNOWN[pid]}; done
    return 2
}

# risu_has_state <家族>：0 有、1 沒有、2 無法判斷；呼叫端要分開處理 2。
# 保存的設定、屬於它的進行中操作、它的服務程序都算有。
risu_has_state() {
    ! risu_saved "$1" && [[ $risu_running != "$1" ]] || return 0
    risu_services "$1"
}

# 不影響這次指令的那個家族無法判斷時說一聲，不當成沒有：risu_note_unknown <家族>。
risu_note_unknown() {
    local label='llama.cpp／vLLM'
    [[ $1 != basalt ]] || label=Basalt
    echo "無法判斷 $label 的服務是否正在執行。" >&2
}

# 無法判斷而不能往下走：說出原因後結束。
risu_refuse_unknown() {
    local pid
    for pid in "${!risu_unknown[@]}"; do
        if (( pid )); then say_unreadable "$pid"; else say_no_grep "${risu_unknown[0]}"; fi
    done
    exit 1
}

# 要操作的家族沒有 Deployment：回報事實後結束。
# 另一個家族確定有狀態時多 other，這個家族還有服務程序時多 leftover；無法判斷有沒有時只說原因。
# status 遇到服務程序時改回報 leftover 事實，以 0 結束。
risu_report_no_deployment() {
    local other=basalt extra='' rc=0
    [[ $1 != basalt ]] || other=classic
    risu_services "$1" || rc=$?
    (( rc != 2 )) || risu_refuse_unknown
    (( rc )) || extra=$'\tleftover'
    rc=0
    risu_has_state "$other" || rc=$?
    case $rc in 0) extra=$'\tother'$extra ;; 2) risu_note_unknown "$other" ;; esac
    # status 把只剩服務程序當成它查到的狀態，不是被拒絕。
    if [[ $risu_action == status && $extra == *leftover ]]; then
        printf 'RISU-FACT\tleftover\t%s%s\n' "$1" "${extra%$'\tleftover'}"
        exit 0
    fi
    printf 'RISU-FACT\tno-deployment\t%s%s\n' "$1" "$extra"
    exit 1
}

# 家族確定後立刻記下這次的操作，給被拒絕的指令與 status 看。
risu_family() {
    case $risu_action in
        deploy|switch|restart|stop|prepare)
            risu_kind=$1
            printf -v risu_started '%(%s)T' -1
            risu_note ;;
        status)
            # 這個家族的首次部署還在進行、沒有設定可以回報：只說明進行中的操作。
            [[ $1 != "$risu_running" ]] || risu_saved "$1" || exit 0 ;;
    esac
}

case $risu_action in
    deploy|switch|restart|stop|prepare)
        risu_relay
        # 在建立任何東西之前檢查。
        command -v flock >/dev/null || risu_cannot_lock flock
        # fd 3 是 RISU 的鎖，4 到 6 是 v0.1.0 的鎖，7 是 stop 的鎖，都持有到 Bash 結束。
        (umask 077 && mkdir -p /workspace/risu) || true
        # 順序不可顛倒：stop 一律先取 stop.lock，再取 operation.lock。
        if [[ $risu_action == stop ]] && risu_open 7 "$risu_stop_lock"; then
            if risu_flock 7; then { : > "$risu_stop_lock"; } 2>/dev/null || true
            else risu_report_holder "$risu_stop_lock"; exit 1; fi
        fi
        if risu_open 3 "$risu_lock"; then
            # 取得之後清掉上一個操作那一行，寫上自己的之前不會被當成上一個。
            if risu_take_lock; then { : > "$risu_lock"; } 2>/dev/null || true
            elif [[ $risu_action == stop ]] && risu_prepare_holds; then
                # 照常停止：不持有 prepare 的鎖，也不改它那一行。
                exec 3>&-; risu_beside_prepare=1
            else risu_report_holder; exit 1; fi
        fi
        # 在看或取 v0.1.0 的鎖之前：持有它們的 stop 不可被當成 v0.1.0 的操作。
        [[ $risu_action == stop ]] || risu_look_stop || exit 1
        if [[ $risu_action == prepare ]]; then
            # prepare 不持有 v0.1.0 的鎖，只看一眼。
            risu_look_old || exit 1
        else
            risu_old_locks classic
            risu_old_locks basalt
        fi ;;
    status|verify|key)
        command -v flock >/dev/null || risu_cannot_lock flock
        # 只看一眼：共享鎖看完立即放開。鎖檔不存在就沒有人持有，不建立任何東西。
        if [[ -f $risu_lock ]] && { exec 3< "$risu_lock"; ! risu_flock -s 3; }; then
            risu_report_holder
            [[ $risu_action == status ]] || exit 1
            # prepare 旁邊可能還有一個 stop，兩個都回報。
            ! risu_prepare_holds || risu_look_stop || true
        else
            risu_look_stop && risu_look_old || [[ $risu_action == status ]] || exit 1
        fi
        # 看 v0.1.0 的鎖時仍持有 RISU 的共享鎖，RISU 的操作不會在中途取得它們而被當成 v0.1.0 的。
        exec 3<&- ;;
esac
