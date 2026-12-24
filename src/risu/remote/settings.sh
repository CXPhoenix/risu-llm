# RISU：取得鎖之後、部署腳本之前，決定操作哪一個家族；不能進行時回報事實後以 1 結束。
# deploy.py 把本檔組在 operation.sh 與 processes.sh 之後。
# 這裡不用 here-document 與 here-string：磁碟滿時 status、stop 與 key 也要能用。

# risu_select <classic|basalt|空字串>：空字串時選有狀態的那個家族。選定的家族放進 risu_kind。
risu_select() {
    [[ $risu_action != limits ]] || return 0
    local family=$1 classic='' basalt='' other=basalt
    if [[ -z $family ]]; then
        ! risu_has_state classic || classic=1
        ! risu_has_state basalt || basalt=1
        if [[ $classic && $basalt ]]; then
            printf 'RISU-FACT\tengine-needed\n'
            exit 1
        elif [[ $basalt ]]; then family=basalt
        elif [[ $classic ]]; then family=classic
        else risu_report_no_deployment classic
        fi
    fi
    risu_kind=$family
    # 鎖檔那一行在下面的判斷之前寫好，同時執行的指令才看得到是哪個操作。
    risu_family "$family"
    [[ $risu_action == deploy ]] || risu_has_state "$family" || risu_report_no_deployment "$family"
    case $risu_action in
        deploy|switch|restart)
            [[ $family != basalt ]] || other=classic
            local -a MEMBERS=() UNKNOWN=()
            list_services "$other"
            if (( ${#MEMBERS[@]} )); then
                printf 'RISU-FACT\tother-running\t%s\n' "$other"
                exit 1
            fi ;;
    esac
}
