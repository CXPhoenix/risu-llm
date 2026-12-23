# RISU：一台 Remote Host 同一時間只執行一個操作。deploy.py 把本檔組在部署腳本之前；$1 是動作，
# 家族（classic、basalt）確定之後呼叫 risu_family。
# 這裡不用 here-document 與 here-string：磁碟滿時 status 與 stop 也要能用。
risu_action=${1:-deploy}
risu_lock=/workspace/risu/operation.lock
risu_running=''   # status 看到的進行中操作屬於哪個家族

# 回報另一個操作正在執行：操作、家族、開始時間。鎖檔那一行是空的或看不懂時不帶值。
risu_busy() {
    local line=''
    { IFS= read -r line < "$risu_lock"; } 2>/dev/null || true
    printf 'RISU-FACT\tbusy'
    if [[ $line =~ ^(deploy|switch|restart|stop|prepare)\ (classic|basalt|-)\ ([0-9]{1,10})$ ]]; then
        risu_running=${BASH_REMATCH[2]}
        printf '\t%s' "${BASH_REMATCH[@]:1}"
    fi
    printf '\n'
}

# 家族確定後立刻記下這次的操作，給被拒絕的指令與 status 看。
risu_family() {
    local state=/workspace/student-llm/config.json
    [[ $1 != basalt ]] || state=/workspace/basalt-llm/risu.env
    case $risu_action in
        deploy|switch|restart|stop)
            { printf '%s %s %(%s)T\n' "$risu_action" "$1" -1 > "$risu_lock"; } 2>/dev/null || true ;;
        status)
            # 這個家族的首次部署還在進行、沒有設定可以回報：只說明進行中的操作。
            [[ $1 != "$risu_running" || -s $state ]] || exit 0 ;;
    esac
}

case $risu_action in
    deploy|switch|restart|stop)
        # fd 3 持有到 Bash 結束；以 >> 開啟，取得之前不清掉持有者寫的那一行。
        if (umask 077 && mkdir -p /workspace/risu && : >> "$risu_lock") 2>/dev/null; then
            exec 3>> "$risu_lock"
            flock -w 1 3 || { risu_busy; exit 1; }
        elif [[ $risu_action != stop ]]; then
            # 建不了的鎖檔也沒有人能持有，所以 stop 照常停止。
            echo "寫不了鎖檔：$risu_lock" >&2
            exit 1
        fi ;;
    status|verify|key)
        # 只看一眼：共享鎖看完立即放開。鎖檔不存在就沒有人持有，不建立任何東西。
        if [[ -f $risu_lock ]]; then
            exec 3< "$risu_lock"
            if ! flock -s -w 1 3; then
                risu_busy
                [[ $risu_action == status ]] || exit 1
            fi
            exec 3<&-
        fi ;;
esac
