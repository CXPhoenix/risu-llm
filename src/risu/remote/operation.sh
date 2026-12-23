# RISU：一台 Remote Host 同一時間只執行一個操作。deploy.py 把本檔組在部署腳本之前；$1 是動作，
# 家族（classic、basalt）確定之後呼叫 risu_family。
# 這裡不用 here-document 與 here-string：磁碟滿時 status 與 stop 也要能用。
risu_action=${1:-deploy}
risu_lock=/workspace/risu/operation.lock
risu_running=''   # status 看到的進行中操作屬於哪個家族

# 回報另一個操作正在執行：操作、家族、開始時間；讀不出是哪一個時不帶值。
risu_fact() {
    printf 'RISU-FACT\tbusy'
    (( $# == 0 )) || printf '\t%s' "$@"
    printf '\n'
}

# 回報鎖檔那一行寫的操作；那一行是空的或看不懂時不帶值。
risu_busy() {
    local line=''
    { IFS= read -r line < "$risu_lock"; } 2>/dev/null || true
    if [[ $line =~ ^(deploy|switch|restart|stop|prepare)\ (classic|basalt|-)\ ([0-9]{1,10})$ ]]; then
        risu_running=${BASH_REMATCH[2]}
        risu_fact "${BASH_REMATCH[@]:1}"
    else
        risu_fact
    fi
}

# 以 >> 把鎖檔開在 <fd>，不清掉內容、不改修改時間。
# 建不了的鎖檔也沒有人能持有，所以 stop 略過它，其他操作停下。
risu_open() {
    if (umask 077 && : >> "$2") 2>/dev/null; then
        eval "exec $1>> \"\$2\""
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
    flock -w 1 "$1" || { risu_fact v0.1.0 "$2" "${since:-$(stat -c %Y "$3")}"; exit 1; }
}

# 取得一個家族在 v0.1.0 用的鎖；它的 run 資料夾不存在時沒有鎖可取。
risu_old_locks() {
    if [[ $1 == classic && -d /workspace/student-llm/run ]]; then
        risu_old_lock 4 classic /workspace/student-llm/run/setup.lock
        risu_old_lock 5 classic /workspace/student-llm/run/manager.lock
    elif [[ $1 == basalt && -d /workspace/basalt-llm/run ]]; then
        risu_old_lock 6 basalt /workspace/basalt-llm/run/setup.lock
    fi
}

# 看一眼 v0.1.0 的一個鎖：<家族> <鎖檔>。唯讀開啟、看完放開，不建立任何東西；有人持有時回報並回傳 1。
risu_look() {
    [[ -f $2 ]] || return 0
    exec 4< "$2"
    flock -s -w 1 4 || { risu_running=$1; risu_fact v0.1.0 "$1" "$(stat -c %Y "$2")"; return 1; }
    exec 4<&-
}

# 依序看 v0.1.0 的三個鎖，回報第一個有人持有的。
risu_look_old() {
    risu_look classic /workspace/student-llm/run/setup.lock &&
        risu_look classic /workspace/student-llm/run/manager.lock &&
        risu_look basalt /workspace/basalt-llm/run/setup.lock
}

# 家族確定後立刻記下這次的操作，給被拒絕的指令與 status 看。
risu_family() {
    local app=/workspace/student-llm state=config.json
    [[ $1 != basalt ]] || { app=/workspace/basalt-llm; state=risu.env; }
    # 其他的鎖都取得了，deploy 才建立自己家族的 run 資料夾並取得它的鎖；被拒絕時不留下空資料夾。
    if [[ $risu_action == deploy && ! -d $app/run ]]; then
        (umask 077 && mkdir -p "$app/run") || exit 1
        risu_old_locks "$1"
    fi
    case $risu_action in
        deploy|switch|restart|stop|prepare)
            { printf '%s %s %(%s)T\n' "$risu_action" "$1" -1 > "$risu_lock"; } 2>/dev/null || true ;;
        status)
            # 這個家族的首次部署還在進行、沒有設定可以回報：只說明進行中的操作。
            [[ $1 != "$risu_running" || -s $app/$state ]] || exit 0 ;;
    esac
}

case $risu_action in
    deploy|switch|restart|stop|prepare)
        # fd 3 是 RISU 的鎖，4 到 6 是 v0.1.0 的鎖，都持有到 Bash 結束。
        (umask 077 && mkdir -p /workspace/risu) 2>/dev/null || true
        if risu_open 3 "$risu_lock"; then
            flock -w 1 3 || { risu_busy; exit 1; }
        fi
        if [[ $risu_action == prepare ]]; then
            # prepare 不持有 v0.1.0 的鎖，只看一眼。
            risu_look_old || exit 1
        else
            risu_old_locks classic
            risu_old_locks basalt
        fi ;;
    status|verify|key)
        # 只看一眼：共享鎖看完立即放開。鎖檔不存在就沒有人持有，不建立任何東西。
        if [[ -f $risu_lock ]] && { exec 3< "$risu_lock"; ! flock -s -w 1 3; }; then
            risu_busy
            [[ $risu_action == status ]] || exit 1
        else
            risu_look_old || [[ $risu_action == status ]] || exit 1
        fi
        # 看 v0.1.0 的鎖時仍持有 RISU 的共享鎖，RISU 的操作不會在中途取得它們而被當成 v0.1.0 的。
        exec 3<&- ;;
esac
