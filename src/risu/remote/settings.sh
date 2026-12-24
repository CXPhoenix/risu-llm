# RISU：取得鎖之後、部署腳本之前，決定操作哪一個家族；不能進行時回報事實後以 1 結束。
# deploy.py 把本檔組在 operation.sh 與 processes.sh 之後。
# 這裡不用 here-document 與 here-string：磁碟滿時 status、stop 與 key 也要能用。

# 另一個家族的服務正在執行時回報事實後結束，無法判斷時說出原因後結束：
# risu_refuse_other_running <這次要操作的家族>。
risu_refuse_other_running() {
    local other=basalt rc=0
    [[ $1 != basalt ]] || other=classic
    risu_services "$other" || rc=$?
    (( rc != 2 )) || risu_refuse_unknown
    (( rc )) || { printf 'RISU-FACT\tother-running\t%s\n' "$other"; exit 1; }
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
