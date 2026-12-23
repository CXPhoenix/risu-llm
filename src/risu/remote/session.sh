# RISU：SSH session 一結束就結束進行中的步驟。deploy.py 把本檔組在 operation.sh 之後。
# 看的是程序的父程序有沒有換掉：安靜的工作寫不出輸出可看，RISU 傳完腳本就結束 stdin。

# 程序的父程序 PID；程序已經不在就是空的。
parent_of() {
    local key value
    while read -r key value; do
        [[ $key != PPid: ]] || { printf '%s' "$value"; return; }
    done 2>/dev/null < "/proc/$1/status" || true
}

# 最近的 sshd 祖先，以及它底下的那個程序；找不到 sshd（其他 SSH 伺服器）就用 Bash 啟動時的父程序。
session_child=$$
while session_parent=$(parent_of "$session_child"); [[ ${session_parent:-0} -gt 1 ]]; do
    read -r session_name < "/proc/$session_parent/comm" || break
    [[ $session_name != sshd* ]] || break
    session_child=$session_parent
done
if [[ ${session_parent:-0} -le 1 ]]; then session_child=$$; session_parent=$PPID; fi
session_alive() { [[ $(parent_of "$session_child") == "$session_parent" ]]; }

# 在自己的程序群組執行一個函式；session 結束時整組收到 SIGTERM，10 秒後 SIGKILL。回傳它的 exit status。
# 使用限制：函式在子程序執行，變數不會傳回來；exit 只結束這一步；
# 不要接 || 或放在 if 裡，Bash 會讓函式裡的 set -e 失效，失敗之後繼續做。
while_connected() {
    local job _
    session_alive || return 1
    set -m; "$@" </dev/null & job=$!; set +m
    while kill -0 "$job" 2>/dev/null; do
        if ! session_alive; then
            kill -TERM -- "-$job" 2>/dev/null || true
            for _ in {1..10}; do kill -0 -- "-$job" 2>/dev/null || break; sleep 1; done
            kill -KILL -- "-$job" 2>/dev/null || true
            break
        fi
        sleep 1
    done
    wait "$job"
}
