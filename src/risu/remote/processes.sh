# RISU：回答「紀錄裡的服務是否仍在執行」與「誰在監聽這個 port」，llama.cpp、vLLM 與 Basalt 共用。
# 只定義函式，不執行任何事；deploy.py 把本檔組在部署腳本之前。
# 這裡不用 here-document 與 here-string，不寫檔案，也不用 Python：磁碟滿或沒有系統 python3 時 status 與 stop 也要能用。

# process_start <pid>：0 在執行，1 已經結束，2 程序還在但讀不到狀態。
# PROCESS_DIR 是讀它的環境與參數的目錄；PROCESS_START 是啟動時間，已結束而尚未回收的程序也填上。
# PROCESS_PARENT 是父程序的 PID。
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
  # fields[0] 是狀態，fields[1] 是父程序，fields[17] 是執行緒數，fields[19] 是啟動時間。
  PROCESS_PARENT=${fields[1]} PROCESS_START=${fields[19]}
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

# check_ports <家族> <port>…：都沒有被別人占用時回傳 0。第一個被占用的在 stdout 印一行事實並回傳 1；
# 事實的值是 port、PID、程式名稱，以及這個家族自己的 Gateway 仍在執行時的 gateway。無法判斷時說明並回傳 2。
check_ports() {
  local family=$1 app=/workspace/student-llm port record gateway=''
  [[ $family != basalt ]] || app=/workspace/basalt-llm
  shift
  for port; do
    if ! listener "$family" "$port"; then
      if [[ -n $HOLDER ]]; then
        echo "讀不到程序 $HOLDER 的狀態，無法判斷是誰占用 port $port。" >&2
      else
        echo "讀不到監聽中的 port（需要 find 與 awk），無法判斷 port $port 是否被占用。" >&2
      fi
      return 2
    fi
    [[ $LISTENER == foreign ]] || continue
    for record in "$app"/run/caddy.pid "$app"/run/caddy.json "$app"/run/nginx.json; do
      ! recorded_service "$family" "$record" || gateway=gateway
    done
    printf 'RISU-FACT\tport\t%s\t%s\t%s\t%s\n' "$port" "$HOLDER" "$PROGRAM" "$gateway"
    return 1
  done
}
