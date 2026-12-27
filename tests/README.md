# 測試基礎使用說明

寫給要實作 T-0002 到 T-0028 的人。測試用 Docker 容器充當 Remote Host；Docker 無法使用時測試會失敗，不會略過。

## 怎麼跑

```bash
uv sync
uv run pytest tests/test_basalt.py                          # 一個檔案（開發時只跑受影響的測試）
uv run pytest tests/test_basalt.py -k nobody                # 一個測試
uv run pytest -n 4 --cov=risu --cov-report=term-missing     # final gate 之一：全部，在 Linux（WSL）
uv run pytest -n 2 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py tests/test_terminal.py
                                                            # final gate 之二：Operator 這一端，在 Windows
uv run pytest --cov=risu --cov-report=term-missing          # 循序，在 Windows：每批 ticket 結束後與發佈前各一次
```

`-n` 最多 4。session 共用的主機 fixture 每個 worker 各開一份，4 個 worker 時最多 12 個容器。實測過 8 個：兩次都通過，但只快約 1 分鐘，電腦也更忙，檢查秒數的測試較容易誤判。

final gate 的兩部分同時跑，都通過才算通過，測的是已 commit 的同一個 SHA。

平行執行時失敗要查出原因，不可重跑到通過為止。每個測試都要能單獨執行，不依賴其他測試的順序。

第一次執行需要網路：建置測試用的 image，以及從 GitHub 與 PyPI 下載 `tests/downloads.txt` 列出的檔案。

不要加 `-p no:cacheprovider`：下載快取放在 pytest 的 cache 目錄。

## new_host：自己的部署容器

每呼叫一次開一個容器，測試結束時移除，失敗也一樣。容器裡有假的 `nvidia-smi`、引擎替身、模型下載站替身、`/models` 底下的本機模型與預先放好的 Caddy 壓縮檔。容器解析不到公開的網域名稱，套件只能從 `/opt/risu-test/packages` 安裝。

```python
def test_example(new_host, client_key):
    machine = new_host(environment={"RISU_LOAD_LIMIT_SECONDS": "4"})
    code, out, err = risu("deploy", *ssh_options(machine, client_key), "--model-path", "/models/local.gguf")
```

- 位置參數是額外的 `docker run` 選項，例如 `new_host("--memory", "2g")`。
- `command=(...)` 取代 image 的啟動指令，要自己啟動 sshd。例如讓 PID 1 不回收子程序：`new_host(command=("sh", "-c", "/usr/sbin/sshd -D -e & exec sleep infinity"))`。
- `environment` 寫進 `/etc/environment`。不要用 `docker run -e`：sshd 為每個 session 重新建立環境變數，容器的環境變數傳不到 SSH session（例外：RISU 會從 PID 1 補回 `PATH`、`LD_LIBRARY_PATH`、`CUDA_*`、`NVIDIA_*` 與 `VIRTUAL_ENV`）。

`one_host(image, ...)` 以指定的 image 開一個空的主機（`command` 參數和 `new_host` 的相同）；`ssh_image_2004` 是同一個 Dockerfile 換成 Ubuntu 20.04（Bash 5.0）；`ssh_image_git` 是共用的 image 加上真的 `git`，名稱是 `risu-prepare-git`。

不做部署、只讀取的測試用 session 共用的 `host_a`（沒有 GPU）與 `host_b`（有假 GPU、沒有參數說明的 `llama-server`，沒有 vLLM）。會在這種主機上留下檔案的測試改用 `fresh_host_b`：條件和 `host_b` 相同，但只給一個測試用。

## risu() 與 start_risu()

```python
code, out, err = risu("status", *ssh_options(machine, client_key))   # 最多等 120 秒
run = start_risu("tunnel", *ssh_options(machine, client_key))
try:
    run.output()      # 到目前為止的 (stdout, stderr)
    run.interrupt()   # 像按下 Ctrl+C
    run.wait(30)      # 逾時會結束整個程序樹並丟出 TimeoutError
finally:
    run.kill()
```

兩者執行的都是安裝好的 `risu`。`HF_TOKEN` 與 `HUGGING_FACE_HUB_TOKEN` 會從繼承的環境移除，測試需要時用 `env={"HF_TOKEN": "假的值"}` 給。

## 引擎替身

三個都是 Python 程式，共用 `stand_ins/standin.py`。帶有效 Key 的 `POST /v1/chat/completions` 回固定內容 `OK`（`basalt` 非串流的回答是錄下的真實回答），`stream` 為真時回一段 SSE 加 `[DONE]`。回應內容依下列固定版本的原始碼：

| 替身 | 回報內容 | 依據 |
|---|---|---|
| `llama-server` | `/health` 與 `/v1/health` 公開；`/props`（`model_alias`、`model_path`）與 `/v1/models` 要 Key | llama.cpp b12864 `tools/server/server-http.cpp`、`server-context.cpp` |
| `vllm` | 只有 `/v1` 開頭的路徑要 Key；`/v1/models` 的 `root` 是模型路徑 | vLLM 0.24.0 `vllm/entrypoints/openai/models/serving.py`、`vllm/entrypoints/serve/utils/server_utils.py` |
| `basalt` | `/health`（含 `loaded`）公開；`/props` 與 `/v1/models` 要 Key。`/props` 的 `model_path` 是整理過的絕對路徑，`chat_template`（縮短）裡有看起來像欄位的文字；JSON 不跳脫非 ASCII 字元。測試回覆檢查用的 `reasoning_content` 欄位取自真實 Basalt v0.10.0 的錄下回答：非串流的對話請求，tokens 全被推理用完，`content` 是 null | Basalt v0.10.0 `serve/handler.py`（`/health`；JSON 第 342–389 行）、`serve/handler_pages.py` 第 23–56 行、`serve/frontend.py` 第 114–133 行 |

讀 Key 的方式也照固定版本：

| 替身 | 從哪裡讀、怎麼讀 | 依據 |
|---|---|---|
| `llama-server` | `--api-key-file`，只以 LF 分行；每個非空、不以 `#` 開頭的行是一把 Key，不修剪空白（CR 也算 Key 的一部分） | llama.cpp b12864 `common/arg.cpp` |
| `vllm` | 環境變數 `VLLM_API_KEY` | vLLM 0.24.0 |
| `basalt` | `--api-key-file`，以 `utf-8-sig` 讀，只取第一行並去掉前後空白；空白時以錯誤結束 | Basalt v0.10.0 `serve/security.py` |

例：`probes.loaded_model(machine.container, "basalt", key)` 回傳服務回報的模型名稱與路徑。

## 占住 port 的外來程序

`probes.start_foreign(container, port, *wrapper, user="root")` 在容器裡啟動不是 RISU 啟動的 HTTP server（`stand_ins/foreign_server.py`），回傳它的 PID；`wrapper` 放在 `python3` 之前（例如 `env`、`unshare`），`status` 與 `body` 是每個請求的回應（預設 200 與 `{}`）。`user="student"` 時，容器的 root 看不到它開著的檔案。`wrapper` 用 `env` 給 `SOCKET_OWNER=student` 時，監聽的 socket 以 `student` 的身分開啟，程序仍以 root 執行。`foreign_received()` 讀它收到的請求與 SIGTERM，`end_foreign()` 結束它。

## 行為檔與事件紀錄

行為檔在容器的 `/opt/risu-test/behaviour/`，指令執行前設定。`set_behaviour()` 由 stdin 傳值，值可以含 Key；替身讀到的值會去掉前後空白：

| 名稱 | 效果 |
|---|---|
| `never-listen` | 記下 `started` 後不開始監聽；收到 SIGTERM 仍會結束。引擎啟動前設定 |
| `hold-listen` | 記下 `started` 後先不監聽，每 0.2 秒看一次，檔案移除後開始監聽。引擎啟動前設定 |
| `linger` | 內容是秒數；收到 SIGTERM 後主執行緒先結束，另一個執行緒繼續監聽這麼久，程序才結束。引擎啟動前設定 |
| `reply-delay` | 內容是秒數，或 `held`（等到行為檔移除）；帶有效 Key 的對話請求記下 `chat` 後才延遲回覆 |
| `stream-delay` | 內容是秒數；只延遲串流的對話請求 |
| `models-redirect` | 內容是網址開頭；帶有效 Key 的 `GET /v1/models` 回 302，`Location` 是它加上原本的路徑 |
| `chat-redirect` | 同 `models-redirect`，用在非串流的對話請求（記下 `chat` 之後） |
| `stream-redirect` | 同 `models-redirect`，用在串流的對話請求（記下 `chat` 之後） |
| `models-delay` | 內容是秒數，或 `held`（等到行為檔移除）；帶有效 Key 的 `GET /v1/models` 記下 `models` 後延遲回覆 |
| `models-status` | 內容是 HTTP status；帶有效 Key 的 `GET /v1/models` 以它回覆（在 `models-delay` 之後） |
| `props-delay` | 內容是秒數，或 `held`（等到行為檔移除）；帶有效 Key 的 `GET /props` 延遲回覆 |
| `props-status` | 內容是 HTTP status；帶有效 Key 的 `GET /props` 以它回覆（在 `props-delay` 之後） |
| `props-text` | 帶有效 Key 的 `GET /props` 以 200 回覆這段文字（`props-status` 優先） |
| `loading` | 內容是 `503`：每個路徑的 GET 與 POST 都在檢查 Key 之前回 503，像載入模型中的 llama.cpp。內容是 `silent`：接受連線但不回應，直到行為檔移除 |
| `accept-any-key` | 任何請求（不論帶不帶 Key）都當成帶了有效 Key |
| `reply-status` | 內容是 HTTP status；帶有效 Key 的對話請求記下 `chat` 後以它回覆 |
| `refuse-reasoning-field` | 帶有效 Key、帶著 `reasoning_effort` 欄位的對話請求記下 `chat` 後回 400；不帶該欄位的照常回覆 |
| `reply-text` | 帶有效 Key 的對話請求以 200 回覆這段文字（在 `reply-delay` 之後） |
| `worker` | 引擎啟動時多開一個不理會 SIGTERM、環境是空的子程序，程序名稱是 `engine-worker`。引擎啟動前設定 |
| `log-text` | 記下 `started` 後把這段文字寫到 stderr（也就是記錄檔），以 1 結束；`llama-server` 與 `vllm` 寫完過 1 秒才結束。換行照原樣（含 CRLF）。引擎啟動前設定 |

事件紀錄在 `/opt/risu-test/log/<替身>.jsonl`，事件有 `started`、`listening`、`ending`（`linger` 生效時收到 SIGTERM）、`chat`（`stream` 表示是否串流，`max_tokens` 是請求要的 token 數，`reasoning_field` 是請求裡 `reasoning_effort` 的值，沒有帶是 null）、`models`（`models-delay` 生效時）、`health`（載入中回 503 或不回應的也記；`authorization` 表示請求有沒有帶 `Authorization`），不記 Key。時間是容器的 monotonic clock，量間隔時用 `probes.clock()` 取同一個時鐘，不要用系統時間。

```python
set_behaviour(container, "reply-delay", "60")
since = clock(container)
...
asked = [e["time"] for e in events(container, "basalt") if e["event"] == "chat" and e["time"] > since]
clear_behaviour(container, "reply-delay")
```

停不下來的程序用 `pids_named()`、`send_signal(..., "STOP")`、`watching_sigterm()`、`wait_until_gone()`。`watching_sigterm()` 的觀察者就緒後才啟動指令；指令放在 `try`，`finally` 裡呼叫 `run.kill()` 並送 `CONT`，斷言失敗才不會留下卡住的指令。

### 增加一種失敗模式

1. 在 `stand_ins/standin.py` 要出錯的位置讀 `behaviour("名稱")`；沒有這個檔時行為不變。
2. 測試要從那個時間點起算時，同時用 `record()` 記一個事件。
3. 在測試用 `set_behaviour(container, "名稱", 值)` 開啟，並更新上面的表格。

```python
if behaviour("health-error") is not None and self.path == "/health":
    return self.reply(503, {})
```

## Key 與訊息的輔助函式

- `probes.replace_gateway(container, caddyfile, family="classic")`：結束這個家族的 Gateway，以同一支 Caddy、這個 Caddyfile 與家族標記啟動一個，等它監聽後回傳 PID。Caddyfile 可能含 Key，由 stdin 傳入，檔案權限 600。
- `probes.shows_no_key(output, *keys)`：`output` 裡沒有任何一把 Key 的連續 12 個字元（開頭的 `sk-risu-` 或 `sk-` 不算）；較短的 Key 看整把。
- `probes.gateway_status()` 與 `probes.engine_status()`：帶或不帶 Key 向 Gateway 或引擎的 port 送 GET，回傳 HTTP status；Key 由 stdin 傳給容器裡的 `curl`。
- `risu_cli.command_words()`：`risu` 訊息裡應該給出的指令，拆成字詞；`command_text()` 是它在訊息裡的寫法（引號規則）。
- `probes.workspace_state()`：`/workspace` 底下每個檔案的雜湊，加上檔案與資料夾的權限；`logs` 與 RISU 自己的資料夾、鎖檔不算。被拒絕的指令前後各取一次來比對。
- `probes.refused_unchanged()`：指令被拒絕，而且 `workspace_state()` 與 `probes.service_pids()`（三種引擎與 Gateway 的 PID）都沒有改變；回傳說明原因的那幾行。
- 含 Key 的文字與檔案一律由 stdin 傳進容器，不放在指令參數。

## 模型下載站替身

`stand_ins/hub.py` 在容器的 `127.0.0.1:8099`，`HF_ENDPOINT` 指向它。`risu-test/llama`、`risu-test/vllm`、`risu-test/basalt` 各有兩個版本（`models.OLDER`、`models.NEWER`），`main` 預設指向新版。

```python
point_main(machine.container, models.OLDER)
```

查詢帶 `blobs` 時附每個檔案的大小，模型檔（`.gguf`、`.basalt`、`.safetensors`、`.bin`）另附 `lfs` 的 SHA-256。模型檔的 GET 和真的下載站一樣回 302，由第二個 port（8098，網址帶假的簽章）送內容；HEAD 與其他檔案仍由 8099 直接回應。兩邊都支援 `Range: bytes=N-`（206，起點超過檔案回 416）。

私人倉庫、拒絕與中斷的傳輸由行為檔開啟，和引擎替身的行為檔放在同一個資料夾：

| 名稱 | 效果 |
|---|---|
| `private` | 內容是必須帶的 token 的 SHA-256；沒帶或不符的請求回 401（JSON 的 `error` 與 `X-Error-Message` 標頭） |
| `repeat-token` | 拒絕時的錯誤訊息帶上收到的 token；接受的回應附上帶著它的警告標頭 `X-HF-Warning: token; Received token: …`，`huggingface_hub` 會把它印出來 |
| `download-delay` | 內容是秒數；取檔案內容（GET）的請求記下事件後才延遲回覆。要小於 `huggingface_hub` 的 10 秒逾時 |
| `refuse-look-up` | 內容是 HTTP status；查詢與列檔以它回覆 |
| `refuse-files` | 內容是 HTTP status；第二個 port 以它回覆（只有模型檔的 GET） |
| `stated-size` | 內容是數字：查詢宣稱模型檔是這麼大（檔案本身不變）；`none`：查詢不給模型檔的大小與 `lfs`。行為檔名 `stated-size-<檔名>` 只套用在那個檔 |
| `stated-commit` | 內容是文字：查詢宣稱的 commit 是它 |
| `extra-file` | 內容是檔名：查詢的檔案清單多列這一個（沒有大小與 `lfs`） |
| `hold-transfer` | 內容是 byte 數；第二個 port 要送的內容比它長時，送出這麼多後記下 `held`（較短的照常送完），行為檔移除後送完。停得比下載端的逾時久時，用 `HF_HUB_DOWNLOAD_TIMEOUT` 加長它 |
| `reset-transfer` | 內容是 byte 數；第二個 port 送出這麼多後以 RST 斷線。只做一次，替身會移除行為檔 |

行為檔只放 token 的雜湊，不放 token。事件紀錄 `/opt/risu-test/log/hub.jsonl` 的事件有 `look-up`（`api/models`）、`list`（`tree`）與 `file`（`resolve`），附 `method`，`file` 另附檔名與 `start`（Range 的起點，沒有帶是 null）；第二個 port 的 `content` 附檔名、`start` 與 `authorization`（有沒有帶 `Authorization`），另有 `held`。都不記 token。第一個請求之前沒有這個檔。目前的 RISU 三個引擎都先 `look-up` 再取 `file`，v0.1.0 fixture 的 Basalt 直接取 `file`；模型檔的 GET 之後都有 `content`。

## exec 紀錄與快照

看容器裡的程序拿到哪些參數與環境變數。

```python
machine = new_host("--cap-add", "SYS_PTRACE")
with recording_execs(machine, client_key) as recording:
    risu("deploy", ...)
    running = snapshot(machine.container)   # 現在所有的程序
    execs = recording.finish()              # sshd 之後每一次 exec
```

`Exec` 有 `pid`、`args`、`environment` 與 `time`（容器的 monotonic clock，和事件紀錄同一個時鐘；快照裡的是 `None`）。

限制：

- 要用 `--cap-add SYS_PTRACE` 開容器。
- 只跟著 sshd 的子孫；`docker exec` 啟動的程序不在紀錄裡（快照看得到）。
- 只跟得到開始紀錄之後的程序；容器的 PID 1 要是 sshd。
- 只記 exec：fork 之後沒有 exec 的程序不在紀錄裡，它的參數與環境變數和父程序相同。
- ptrace 會影響時間與程序結束的方式：量時間、判斷程序怎麼結束，或看 port 屬於誰的測試不要用。
- 參數裡的空字串不保留。

`probes.files_holding(container, [秘密])` 找出內容含任一秘密的檔案，回傳路徑對應的 `(權限, uid)`；略過 `/proc` 與 `/sys`，秘密經 stdin 傳入。

## v010_deployment：既有的 v0.1.0 Deployment

```python
machine = new_host()
v010_deployment(machine, "vllm")   # "llama.cpp"、"vllm" 或 "basalt"
v010_deployment(other, "llama.cpp", {"MODEL_SOURCE": "local", "LOCAL_MODEL_PATH": "/models/local.gguf"})
```

第三個參數是另外加上或取代的環境變數。部署期間 `main` 指向舊版，結束後移到新版。第一次部署沒有成功時會再執行一次：第二次成功會發出附第一次輸出的 warning，兩次都失敗才丟出錯誤。`tests/v0_1_0/` 是凍結的檔案，永遠不修改。

## 讓操作停在途中

要測「另一個操作進行中」時，設定 `never-listen`，之後啟動的引擎不監聽，啟動它的操作就停在原處。`tests/test_one_operation.py` 的 `_hold_next_engine()` 做這個設定並回傳時間，`_wait_for_engine()` 等到替身記下 `started` 而且 PID 紀錄寫好；`_start_held()` 把兩者包起來，開始一個停住的 `risu` 指令，用完呼叫 `run.kill()`（只結束 Operator 端的程序，遠端的操作仍停在原處）。

v0.1.0 的部署用 `tests/v010.py`：`v010.held_deploy(container, engine, settings)` 是 context manager，在容器裡開始一次凍結版本的首次部署、不等它結束，離開時結束它與它啟動的引擎；要先設定 `never-listen`。`v010.refused_deploy(machine, client_key, engine, settings)` 經 SSH 執行一次，回傳 exit status 與輸出；它成功或 60 秒沒有結束時測試失敗。

## 時間限制

值是 1 到 999999 的整數秒；其他值（含空字串）一律用預設值。

| 名稱 | 用途 | classic | Basalt |
|---|---|---|---|
| `RISU_LOAD_LIMIT_SECONDS` | 等引擎載入模型 | 900 | 1800 |
| `RISU_REPLY_LIMIT_SECONDS` | 驗證時等回覆 | 300 | 300 |
| `RISU_ANSWER_LIMIT_SECONDS` | 模型檢查與 Key 檢查的請求等回應；`verify` 的串流回覆整個的上限 | 30 | 30 |
| `RISU_ENGINE_GRACE_SECONDS` | 停止引擎的寬限 | 45 | 60 |
| `RISU_GATEWAY_GRACE_SECONDS` | 停止 Gateway 的寬限 | 45 | 45 |

classic 是 `deploy_student_llama.sh`（llama.cpp 與 vLLM）。兩個停止寬限的預設值定義在 `processes.sh`；其他限制 classic 定義在 `limits.py`，Basalt 定義在 `deploy_basalt.sh`。vLLM 監管程序給子程序的時間等於引擎的停止寬限，在服務啟動時固定，要在 `deploy` 或 `restart` 之前設定。

測試用 `new_host(environment={...})` 縮短限制。兩支腳本都有 `limits` 動作，印出依環境變數與預設值算出的秒數；它只讀環境變數，不需要 Deployment，也不寫任何檔案，CLI 不提供：

兩支腳本都要和共用的部分組在一起才能執行，用 `runnable_script()`（Basalt 換成 `deploy_basalt.sh`）：

```bash
uv run python -c "import sys; from risu.deploy import runnable_script; sys.stdout.buffer.write(runnable_script('deploy_student_llama.sh').encode())" \
  | docker exec -i -e RISU_LOAD_LIMIT_SECONDS=4 <容器> bash -s limits
```

界線：這些限制與 `HF_ENDPOINT` 不是 Deployment 的選項。RISU 不比較、不儲存它們，也不會出現在印出的指令裡。

## 修改第三方腳本

`src/risu/remote/SOURCES.md` 裡來源是網址的腳本，修改後要更新「隨套件發行」欄的 SHA-256；「取得時」欄不改。`uv run pytest tests/test_cli.py -k third_party` 會檢查。

```bash
uv run python -c "import hashlib,pathlib; print(hashlib.sha256(pathlib.Path('src/risu/remote/deploy_student_llama.sh').read_bytes()).hexdigest())"
```

## 增加下載項目

`tests/downloads.txt` 每行是 SHA-256 與網址，下載一次後放在 pytest 的 cache，每次使用都比對雜湊。wheel 會放進容器的 `/opt/risu-test/packages`，容器裡的 `pip` 與 `uv` 只從那裡安裝；要選 Ubuntu 24.04 x86_64、CPython 3.12 能用的檔案。

```text
<64 個十六進位字元>  https://files.pythonhosted.org/packages/.../example-1.0-py3-none-any.whl
```

`prepare` 安裝的大型套件用當場做的小 wheel 代替：`deploy_host.small_wheel()` 做一個，`deploy_host.vllm_wheels()` 是 `prepare --engine vllm` 要的三個。

## 已知限制

- 引擎替身是 Python 程式：`/proc/PID/exe` 是 `/opt/risu-test/engines/<名稱>`，不是啟動時用的腳本路徑。
- 替身預設沒有真正引擎那樣的工作程序；需要時用 `worker` 行為。
- 測試只涵蓋 x86_64。
- coverage 不計被 kill 的程序。
