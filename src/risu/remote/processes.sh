# RISU：回答「紀錄裡的服務是否仍在執行」與「誰在監聽這個 port」，列出並結束服務程序；llama.cpp、vLLM 與 Basalt 共用。
# 只定義函式，不執行任何事；deploy.py 把本檔組在部署腳本之前。
# 這裡不用 here-document 與 here-string，不寫檔案，也不用 Python：磁碟滿或沒有系統 python3 時 status 與 stop 也要能用。

# process_start <pid>：0 在執行，1 已經結束，2 程序還在但讀不到狀態。
# PROCESS_DIR 是讀它的環境與參數的目錄；PROCESS_START 是啟動時間，已結束而尚未回收的程序也填上。
# PROCESS_PARENT 是父程序的 PID，PROCESS_SESSION 是 session 的 ID。
process_start() {
  local -a lines fields
  local stat
  PROCESS_DIR=/proc/$1 PROCESS_START=''
  if ! mapfile -t lines 2>/dev/null < "/proc/$1/stat" || (( ${#lines[@]} == 0 )); then
    ! kill -0 "$1" 2>/dev/null || return 2
    return 1
  fi
  # 程式名稱可能含空白、括號與換行：併成一行，取最後一個 ") " 之後的欄位（全是狀態字母與數字）。
  stat="${lines[*]}"
  fields=(${stat##*\) })
  # fields[0] 是狀態，fields[1] 是父程序，fields[3] 是 session，fields[17] 是執行緒數，fields[19] 是啟動時間。
  PROCESS_PARENT=${fields[1]} PROCESS_SESSION=${fields[3]} PROCESS_START=${fields[19]}
  # Z、X 只表示主執行緒結束；還有其他執行緒時，port 與記憶體尚未釋放，不算結束。
  [[ "${fields[0]}" == [ZXx] ]] || return 0
  (( fields[17] > 1 )) || return 1
  # 主執行緒結束後它自己的環境與參數是空的，改從還活著的執行緒讀。
  local task
  for task in /proc/"$1"/task/*; do
    stat=''
    { stat=$(cat "$task/stat"); } 2>/dev/null || true
    [[ -z $stat || "${stat##*\) }" == [ZXx]* ]] || { PROCESS_DIR=$task; break; }
  done
}

# same_process <pid> <啟動時間>：PID 會被重複使用，兩者都相同才是同一個程序。回傳值同 process_start。
same_process() { process_start "$1" && [[ "$PROCESS_START" == "$2" ]]; }

# process_has <environ|cmdline> <樣式>：PROCESS_DIR 的程序有沒有相符的一項。0 有，1 沒有或程序已經結束，2 讀不到。
process_has() {
  local rc=0
  grep -qz -- "$2" "$PROCESS_DIR/$1" 2>/dev/null || rc=$?
  (( rc > 1 )) || return "$rc"
  [[ -d $PROCESS_DIR ]] || return 1
  return 2
}

# root_process：PROCESS_DIR 的程序的 real uid 是 0。
root_process() {
  local key='' uid=''
  while read -r key uid _; do [[ $key != Uid: ]] || break; done 2>/dev/null < "$PROCESS_DIR/status" || return 1
  [[ $key == Uid: && $uid == 0 ]]
}

# marked <家族>：PROCESS_DIR 的程序屬於 root、環境帶著這個家族的標記、和本腳本在同一個 PID namespace。2 是環境讀不到。
marked() {
  root_process || return 1
  process_has environ "^RISU_SERVICE=$1\$" || return
  [[ $PROCESS_DIR/ns/pid -ef /proc/self/ns/pid ]]
}

# read_record <紀錄檔>：把紀錄的 PID 放進 SERVICE_PID、啟動時間放進 SERVICE_START（v0.1.0 的 Basalt 紀錄沒有）。
# 不是非空的一般檔案、讀不到或格式不認得時回傳 1。$(cat) 去掉結尾的換行，所以紀錄後面的空行不影響。
read_record() {
  local text=''
  SERVICE_PID='' SERVICE_START=''
  [[ -f $1 && -s $1 ]] || return 1
  # 內容有 NUL 時，做命令替換的 shell 會印警告，所以導向包在指定式外面。
  { text=$(cat "$1"); } 2>/dev/null || true
  if [[ $text =~ ^([1-9][0-9]*)(\ ([0-9]+))?$ ]]; then
    SERVICE_PID=${BASH_REMATCH[1]} SERVICE_START=${BASH_REMATCH[3]}
  elif [[ $text =~ \"pid\":\ ([1-9][0-9]*) ]]; then
    SERVICE_PID=${BASH_REMATCH[1]}
    [[ $text =~ \"start\":\ \"([0-9]+)\" ]] || return 1
    SERVICE_START=${BASH_REMATCH[1]}
  else
    return 1
  fi
}

# recorded_service <classic|basalt> <紀錄檔>：紀錄裡的服務是否仍在執行。
# 0 在執行（SERVICE_PID 與 PROCESS_START 是它的），1 沒有在執行，2 無法判斷（SERVICE_PID 是紀錄的 PID）。
recorded_service() {
  local family=$1 app=/workspace/student-llm rc=0 environment
  [[ $family != basalt ]] || app=/workspace/basalt-llm
  read_record "$2" || return 1
  process_start "$SERVICE_PID" || return
  [[ -z $SERVICE_START || $SERVICE_START == "$PROCESS_START" ]] || return 1
  root_process || return 1
  marked "$family" || rc=$?
  (( rc != 0 )) || return 0
  # 沒有標記或環境讀不到：看參數。v0.1.0 的 Basalt 紀錄沒有啟動時間，要求比較嚴。
  environment=$rc rc=0
  if [[ -n $SERVICE_START ]]; then
    process_has cmdline "$app/\|def supervise_vllm(" || rc=$?
    # 正在結束的程序先被釋放記憶體，參數成了空的，但它還沒結束。
    (( rc != 1 )) || process_has cmdline . || (( $? != 1 )) || rc=0
  elif [[ $2 == */caddy.pid ]]; then
    process_has cmdline "^$app/caddy/Caddyfile\$" && process_has cmdline '/caddy-[^/]*$' || rc=$?
  else
    process_has cmdline "^$app/basalt_config.json\$" && process_has cmdline '\(^\|/\)basalt$' || rc=$?
  fi
  # 啟動時間相同而參數不符、環境又讀不到：不能說它不是。
  [[ -z $SERVICE_START ]] || (( rc != 1 || environment != 2 )) || rc=2
  return "$rc"
}

# own_process <家族> <pid>：這個程序或它的某個父程序帶這個家族的標記，或是這個家族的紀錄認得的服務。
# 0 是，1 不是，2 無法判斷。
own_process() {
  local family=$1 pid=$2 parent file rc records=/workspace/student-llm/run/*.json
  [[ $family != basalt ]] || records=/workspace/basalt-llm/run/*.pid
  while (( pid > 1 )); do
    process_start "$pid" || return
    parent=$PROCESS_PARENT
    ! marked "$family" || return 0
    for file in $records; do
      rc=0
      recorded_service "$family" "$file" || rc=$?
      [[ $SERVICE_PID != "$pid" ]] || (( rc == 1 )) || return "$rc"
    done
    pid=$parent
  done
  return 1
}

# listening_sockets <port 的十六進位> <清單>…：監聽中的 socket，每行「inode:開啟它的使用者的 uid」。
# 狀態 0A 是監聽中；第 8 欄是 uid，第 10 欄是 inode。
listening_sockets() {
  awk -v port=":$1" '$4 == "0A" && substr($2, length($2) - 4) == port { print $10 ":" $8 }' "${@:2}" 2>/dev/null
}

# listener <家族> <port>：誰在監聽。0：LISTENER 是 none（沒有人）、own（每個 socket 都由 root 開啟、由這個家族持有）或 foreign。
# HOLDER 與 PROGRAM 是持有者（foreign 時是占用者）的 PID 與程式名稱，主機沒有顯示時是空的。
# 2：無法判斷，HOLDER 是讀不到的程序；監聽清單本身讀不到時是空的。
listener() {
  local family=$1 hex entry inode sockets current path pid rc unknown
  local -a found name earlier tables=(/proc/net/tcp)
  LISTENER=none HOLDER='' PROGRAM=''
  printf -v hex '%04X' "$2"
  [[ ! -e /proc/net/tcp6 ]] || tables+=(/proc/net/tcp6)
  sockets=$(listening_sockets "$hex" "${tables[@]}") || return 2
  [[ -z $sockets ]] || command -v find >/dev/null || return 2
  for entry in $sockets; do
    inode=${entry%:*} earlier=("$LISTENER" "$HOLDER" "$PROGRAM")
    LISTENER=foreign HOLDER='' unknown=''
    mapfile -t found < <(find /proc/[0-9]*/fd -maxdepth 1 -lname "socket:\[$inode\]" 2>/dev/null)
    # 主執行緒已經結束的程序，只有 task 底下看得到它開著的檔案；一個持有者都沒找到時才找那裡。
    (( ${#found[@]} )) || mapfile -t found < <(
      find /proc/[0-9]*/task/[0-9]*/fd -maxdepth 1 -lname "socket:\[$inode\]" 2>/dev/null)
    for path in ${found[@]+"${found[@]}"}; do
      pid=${path#/proc/} pid=${pid%%/*}
      rc=1
      # 不是 root 開啟的 socket 不必問持有者是誰。
      [[ ${entry#*:} != 0 ]] || { rc=0; own_process "$family" "$pid" || rc=$?; }
      (( rc != 0 )) || { LISTENER=own HOLDER=$pid unknown=''; break; }
      (( rc != 2 )) || unknown=$pid
      HOLDER=$pid
    done
    HOLDER=${unknown:-$HOLDER} name=()
    [[ -z $HOLDER ]] || { mapfile -t name < "/proc/$HOLDER/comm"; } 2>/dev/null || true
    PROGRAM=${name[*]-} PROGRAM=${PROGRAM//$'\t'/ }
    [[ $LISTENER == foreign ]] || continue
    # 服務可能在查的途中結束：socket 已經不在清單裡，就當成沒有它。
    current=$(listening_sockets "$hex" "${tables[@]}") || return 2
    if [[ $'\n'$current$'\n' != *$'\n'"$entry"$'\n'* ]]; then
      LISTENER=${earlier[0]} HOLDER=${earlier[1]} PROGRAM=${earlier[2]}
      continue
    fi
    [[ -z $unknown ]] || return 2
    return 0
  done
}

# port_free <家族> <port>：啟動服務之前，port 要沒有任何監聽者，自己的舊程序也算；最多等 10 秒，每 0.5 秒看一次。
# 仍被占用或無法判斷時在 stdout 印一句原因並回傳 1。
port_free() {
  local left
  for (( left = 20; ; left-- )); do
    if listener "$1" "$2"; then
      [[ $LISTENER != none ]] || return 0
    elif [[ -z $HOLDER ]]; then
      echo "讀不到監聽中的 port（需要 find 與 awk），無法判斷 port $2 是否被占用，沒有啟動新的服務。"
      return 1
    fi
    (( left > 0 )) || break
    sleep 0.5
  done
  if [[ -n $HOLDER ]]; then
    echo "Port $2 仍由 $PROGRAM（PID $HOLDER）使用，沒有啟動新的服務。"
  else
    echo "Port $2 仍在使用中，這台主機沒有顯示是哪個程式，沒有啟動新的服務。"
  fi
  return 1
}

# say_unheard <port>：listener 以 2 結束之後說出原因。
say_unheard() {
  if [[ -n $HOLDER ]]; then
    echo "讀不到程序 $HOLDER 的狀態，無法判斷是誰占用 port $1。" >&2
  else
    echo "讀不到監聽中的 port（需要 find 與 awk），無法判斷 port $1 是否被占用。" >&2
  fi
}

# check_ports <家族> <port>…：都沒有被別人占用時回傳 0。第一個被占用的在 stdout 印一行事實並回傳 1；
# 事實的值是 port、PID、程式名稱，以及這個家族自己的 Gateway 仍在執行時的 gateway。無法判斷時說明並回傳 2。
check_ports() {
  local family=$1 app=/workspace/student-llm port record gateway=''
  [[ $family != basalt ]] || app=/workspace/basalt-llm
  shift
  for port; do
    listener "$family" "$port" || { say_unheard "$port"; return 2; }
    [[ $LISTENER == foreign ]] || continue
    for record in "$app"/run/caddy.pid "$app"/run/caddy.json "$app"/run/nginx.json; do
      ! recorded_service "$family" "$record" || gateway=gateway
    done
    printf 'RISU-FACT\tport\t%s\t%s\t%s\t%s\n' "$port" "$HOLDER" "$PROGRAM" "$gateway"
    return 1
  done
}

# limit_or <值> <預設>：只接受 1 到 999999；其他（含空字串）一律用預設值，不另外拒絕。
limit_or() { if [[ "$1" =~ ^[1-9][0-9]{0,5}$ ]]; then printf '%s' "$1"; else printf '%s' "$2"; fi; }

# grace_period <classic|basalt> <gateway|engine>：停止服務的寬限秒數，只在這裡定義。
grace_period() {
  case $1.$2 in
    *.gateway) limit_or "${RISU_GATEWAY_GRACE_SECONDS:-}" 45 ;;
    basalt.*) limit_or "${RISU_ENGINE_GRACE_SECONDS:-}" 60 ;;
    *) limit_or "${RISU_ENGINE_GRACE_SECONDS:-}" 45 ;;
  esac
}

# program_of <pid>：PROGRAM 是程式名稱；SERVICE_KIND 是 gateway（名稱以 caddy 或 nginx 開頭）或 engine。
program_of() {
  local -a name=()
  { mapfile -t name < "/proc/$1/comm"; } 2>/dev/null || true
  PROGRAM=${name[*]-} PROGRAM=${PROGRAM//$'\t'/ } SERVICE_KIND=engine
  [[ $PROGRAM != caddy* && $PROGRAM != nginx* ]] || SERVICE_KIND=gateway
}

# list_services <家族>：把這個家族現在的服務程序併進呼叫端的 MEMBERS（PID → 啟動時間），已經列入的不拿掉。
# 服務程序是紀錄指著的、帶這個家族標記的（父程序不在也算），以及它們的子孫；和本腳本同一個 session 的程序與
# 本腳本的祖先永遠不算。無法判斷的放進呼叫端的 UNKNOWN（PID → 類）；grep 不能執行時是 UNKNOWN[0]。
list_services() {
  local family=$1 records='/workspace/student-llm/run/*.json' file found pid up rc added=1
  local -a start=() parent=() session=() environment=() own=()
  [[ $family != basalt ]] || records='/workspace/basalt-llm/run/*.pid'
  for file in /proc/[0-9]*; do
    pid=${file#/proc/} rc=0
    process_start "$pid" || rc=$?
    (( rc != 1 )) || continue
    # 只讀 real uid 是 0 的程序的環境；其他使用者的程序仍記在 start 與 parent，靠父子關係找到。
    ! root_process || environment+=("$PROCESS_DIR/environ")
    (( rc == 0 )) || continue
    start[pid]=$PROCESS_START parent[pid]=$PROCESS_PARENT session[pid]=$PROCESS_SESSION
  done
  pid=$$
  while (( pid > 0 )); do own[pid]=1; pid=${parent[pid]:-0}; done
  for pid in "${!start[@]}"; do
    [[ ${session[pid]} != "${session[$$]-}" ]] || own[pid]=1
  done
  for file in $records; do
    rc=0
    recorded_service "$family" "$file" || rc=$?
    (( rc != 1 )) && [[ -z ${own[SERVICE_PID]-} ]] || continue
    if (( rc == 0 )); then
      MEMBERS[SERVICE_PID]=$PROCESS_START
    else
      program_of "$SERVICE_PID"; UNKNOWN[SERVICE_PID]=$SERVICE_KIND
    fi
  done
  # root 的程序的環境一次看完。讀不到的讓 grep 以 2 結束，照樣列出相符的。
  rc=0
  found=$(grep -lsz -- "^RISU_SERVICE=$family\$" "${environment[@]}" 2>/dev/null) || rc=$?
  (( rc < 3 )) || UNKNOWN[0]=$rc
  for file in $found; do
    PROCESS_DIR=${file%/environ} pid=${file#/proc/} pid=${pid%%/*}
    [[ -z ${own[pid]-} ]] && root_process && [[ $PROCESS_DIR/ns/pid -ef /proc/self/ns/pid ]] || continue
    if [[ -n ${start[pid]-} ]]; then
      MEMBERS[pid]=${start[pid]}
    else
      program_of "$pid"; UNKNOWN[pid]=$SERVICE_KIND
    fi
  done
  while (( added )); do
    added=0
    for pid in "${!start[@]}"; do
      up=${parent[pid]}
      [[ -z ${own[pid]-} && ${MEMBERS[pid]-} != "${start[pid]}" && -n ${MEMBERS[up]-} ]] || continue
      [[ ${MEMBERS[up]} == "${start[up]-}" ]] || continue
      MEMBERS[pid]=${start[pid]} added=1
    done
  done
  for pid in "${!MEMBERS[@]}"; do unset "UNKNOWN[$pid]"; done
}

# running_members <類>：MEMBERS 裡這一類還沒結束的，放進呼叫端的 alive（PID → 父程序）。
# 讀不到狀態的不算結束；父程序沿用呼叫端 PARENTS 裡最後一次讀到的，沒有讀到過記 0。
running_members() {
  local pid rc
  alive=()
  for pid in "${!MEMBERS[@]}"; do
    rc=0
    same_process "$pid" "${MEMBERS[pid]}" || rc=$?
    (( rc != 1 )) || continue
    (( rc != 0 )) || PARENTS[pid]=$PROCESS_PARENT
    program_of "$pid"
    [[ $SERVICE_KIND == "$1" ]] || continue
    alive[pid]=${PARENTS[pid]-0}
  done
}

# named <PID>…：每個是「程式（PID n）」，以頓號分隔。
named() {
  local pid text=''
  for pid; do program_of "$pid"; text+="${text:+、}$PROGRAM（PID $pid）"; done
  printf '%s' "$text"
}

# end_kind <家族> <類>：結束這一類的服務程序。最上層的先收到 SIGTERM，它結束後還在的子程序再直接送；
# 寬限時間整組共用。到了就由下往上送 SIGKILL：子程序還在（或讀不到）的父程序先不送，沒有標記的子程序
# 才不會失去認得它的依據；最多再等 10 秒。都不在之後再列一次，抓途中新增的。
# 期限到時還在的由 report_left 說出；全部做完後 end_services 再確認一次。
end_kind() {
  local family=$1 kind=$2 label=' Gateway' grace ticks pid
  local -a alive=() asked=() waiting=()
  [[ $kind == gateway ]] || label='引擎'
  grace=$(grace_period "$family" "$kind")
  # 每輪至少 0.2 秒，所以寬限時間不會縮短。
  for (( ticks = 0; ; ticks++ )); do
    running_members "$kind"
    # 強制結束之前也再列一次，寬限期間新增的子程序才會一起結束。
    if (( ! ${#alive[@]} || ticks == grace * 5 )); then
      list_services "$family"
      running_members "$kind"
      (( ${#alive[@]} )) || return 0
    fi
    (( ticks < grace * 5 + 50 )) || break
    (( ticks )) || echo "正在停止$label：$(named "${!alive[@]}")，最多等 $grace 秒。" >&2
    (( ticks != grace * 5 )) || echo "$grace 秒後仍在執行，強制結束：$(named "${!alive[@]}")。" >&2
    waiting=()
    for pid in "${!alive[@]}"; do waiting[alive[pid]]=1; done
    for pid in "${!alive[@]}"; do
      # 送訊號之前確認仍是同一個程序。
      if (( ticks >= grace * 5 )); then
        [[ -n ${waiting[pid]-} ]] || ! same_process "$pid" "${MEMBERS[pid]}" || kill -KILL "$pid" 2>/dev/null || true
      elif [[ -z ${asked[pid]-} && -z ${alive[alive[pid]]-} ]]; then
        asked[pid]=1
        ! same_process "$pid" "${MEMBERS[pid]}" || kill "$pid" 2>/dev/null || true
      fi
    done
    sleep 0.2
  done
  # 期限到了就說：之後處理別的類時它才結束，也不算結束得了。
  report_left '強制結束後 10 秒仍在執行'
}

# report_left <說明>：說出 alive 裡還在的程序，每個只說一次（記在 told）；結果放進 end_services 的 rc。
report_left() {
  local pid state
  local -a left=()
  for pid in "${!alive[@]}"; do
    [[ -z ${told[pid]-} ]] || continue
    state=0
    same_process "$pid" "${MEMBERS[pid]}" || state=$?
    case $state in 0) left+=("$pid") told[pid]=1 ;; 2) report_unreadable "$pid" ;; esac
  done
  (( ${#left[@]} )) || return 0
  echo "[ERROR] $1：$(named "${left[@]}")。" >&2
  (( rc )) || rc=1
}
report_unreadable() {
  say_unreadable "$1"
  told[$1]=1 rc=2
}

# 無法判斷的兩種原因：say_unreadable <PID>；say_no_grep <grep 的結束碼>。
say_unreadable() { echo "[ERROR] 讀不到程序 $1 的狀態；服務可能仍在執行，紀錄已保留。" >&2; }
say_no_grep() { echo "[ERROR] 不能執行 grep（exit $1），無法判斷服務是否仍在執行；紀錄已保留。" >&2; }

# end_services <家族> <gateway|engine>…：依序結束這些類的服務程序；前一類結束不了時後面的照樣處理。
# 0 都結束了，1 仍有程序在，2 無法判斷。原因寫到 stderr。
end_services() {
  local family=$1 kind pid rc=0
  # 途中不丟掉列過的程序：父程序結束後，沒有標記的子程序只剩這份清單認得。
  local -a MEMBERS=() UNKNOWN=() told=() PARENTS=() alive=()
  shift
  list_services "$family"
  for kind; do end_kind "$family" "$kind"; done
  # 處理後面的類時會重列；全部做完才對每一類再確認，先前讀不到的才不會當成已經結束。
  for kind; do
    running_members "$kind"
    report_left '沒有結束，仍在執行'
  done
  for kind; do
    for pid in "${!UNKNOWN[@]}"; do
      [[ ${UNKNOWN[pid]} == "$kind" && -z ${told[pid]-} ]] || continue
      # 之後已經結束的不算。
      process_start "$pid" || (( $? != 1 )) || continue
      report_unreadable "$pid"
    done
  done
  if [[ -n ${UNKNOWN[0]-} ]]; then
    say_no_grep "${UNKNOWN[0]}"
    rc=2
  fi
  return "$rc"
}

# earlier_state <家族> <保存的設定檔>：操作紀錄的 earlier，是 none、running、partly、stopped 或 unknown。
earlier_state() {
  local up=''
  local -a MEMBERS=() UNKNOWN=() alive=() PARENTS=()
  [[ -e $2 || -L $2 ]] || { echo none; return; }
  list_services "$1"
  (( ! ${#UNKNOWN[@]} )) || { echo unknown; return; }
  running_members gateway
  (( ! ${#alive[@]} )) || up+=x
  running_members engine
  (( ! ${#alive[@]} )) || up+=x
  case $up in xx) echo running ;; x) echo partly ;; *) echo stopped ;; esac
}

# service_states <家族> <引擎的 port> <Gateway 的 port>：ENGINE_STATE、GATEWAY_STATE 是 listening、silent（有程序但沒有自己的監聽）
# 或 stopped；ENGINE_PIDS、GATEWAY_PIDS 是仍在執行的服務程序（含監管程序與子程序）；FOREIGN 的每一項是占住 port 的別的程式：
# port、PID（可能是空的）、程式名稱，以 tab 分隔。不印到 stdout。2 是無法判斷，原因寫到 stderr。
service_states() {
  local family=$1 pid port
  local -a MEMBERS=() UNKNOWN=() alive=() PARENTS=()
  list_services "$family"
  for pid in "${!UNKNOWN[@]}"; do
    (( pid )) || { say_no_grep "${UNKNOWN[0]}"; return 2; }
    # 之後已經結束的不算。
    process_start "$pid" || (( $? != 1 )) || continue
    say_unreadable "$pid"
    return 2
  done
  running_members engine
  ENGINE_PIDS=("${!alive[@]}")
  running_members gateway
  GATEWAY_PIDS=("${!alive[@]}")
  ENGINE_STATE=silent GATEWAY_STATE=silent FOREIGN=()
  (( ${#ENGINE_PIDS[@]} )) || ENGINE_STATE=stopped
  (( ${#GATEWAY_PIDS[@]} )) || GATEWAY_STATE=stopped
  for port in "$2" "$3"; do
    listener "$family" "$port" || { say_unheard "$port"; return 2; }
    case $LISTENER in
      foreign) FOREIGN+=("$port"$'\t'"$HOLDER"$'\t'"$PROGRAM") ;;
      own) if [[ $port == "$2" ]]; then ENGINE_STATE=listening; else GATEWAY_STATE=listening; fi ;;
    esac
  done
}
