# 遠端腳本的來源

依 [ADR-0007](../../../docs/adr/0007-bundled-remote-scripts.md)，在 Remote Host 上執行的腳本隨 RISU 套件發行。

| 檔案 | 來源 | 取得日期 | SHA-256 取得時（LF 行尾） | SHA-256 隨套件發行（LF 行尾） |
|---|---|---|---|---|
| `deploy_student_llama.sh` | <https://llm-classroom-lab.cxphoenix.chatgpt.site/downloads/deploy_student_llama.sh> | 2026-12-22 | `49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd` | `4f0ec228266a85792343378a97f5cc7c2f178f038f575e1b2d329d499049c4d6` |
| `manager.py` | 內嵌在 `deploy_student_llama.sh` 的 Python：<https://llm-classroom-lab.cxphoenix.chatgpt.site/downloads/deploy_student_llama.sh> | 2026-12-22 | `49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd` | `0546fa6c92de81e281b1cd702344c08b99cdb9208d6861748f879143191a3fec` |
| `limits.py` | RISU 自行撰寫；載入、回覆與檢查請求的時間限制：名稱與預設值 | — | — | — |
| `nginx_audit.py` | 內嵌在 `deploy_student_llama.sh` 的 Python：<https://llm-classroom-lab.cxphoenix.chatgpt.site/downloads/deploy_student_llama.sh> | 2026-12-22 | `49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd` | `b2b33fbfdb9732b361d1c9e82d700e8cc3bae413ac4aca60fa69c90256a7fa8a` |
| `supervise_vllm.py` | 內嵌在 `deploy_student_llama.sh` 的 Python：<https://llm-classroom-lab.cxphoenix.chatgpt.site/downloads/deploy_student_llama.sh> | 2026-12-22 | `49ca519a9c352864a355ecce8a0a9c9db39f2d5848f0090d2f3b1a0d383684fd` | `afb98b59c019f1e1fdaee8a232cc5f217c52b466386cb01b67226706a7eab69c` |
| `prepare_linux_server.sh` | <https://llm-classroom-lab.cxphoenix.chatgpt.site/downloads/prepare_linux_server.sh> | 2026-12-22 | `6fb8820e382949316f2b0fde9d549d8c7f5244ea56c49a5c170ed6809a6c98b8` | `2480c566f9bbf5c0716e9d89119d3dd9fed71c324ed90d1eabc90c27748e1cd7` |
| `prepare_llama_prebuilt.sh` | RISU 自行撰寫；llama.cpp、Ubuntu 24.04 套件與 patchelf 的版本與 SHA-256 釘在腳本開頭 | — | — | — |
| `prepare_vllm.sh` | RISU 自行撰寫；vLLM 與 transformers 的版本釘在腳本開頭 | — | — | — |
| `preflight.sh` | RISU 自行撰寫 | — | — | — |
| `operation.sh` | RISU 自行撰寫；一台 Remote Host 一次只執行一個操作的鎖與操作紀錄，並判斷一種部署有沒有狀態 | — | — | — |
| `session.sh` | RISU 自行撰寫；SSH session 結束時結束進行中的步驟 | — | — | — |
| `processes.sh` | RISU 自行撰寫；辨認 RISU 啟動、仍在執行的服務程序與 port 由誰監聽，回報各服務的狀態，列出並結束服務程序；停止服務的寬限 | — | — | — |
| `settings.sh` | RISU 自行撰寫；決定指令操作哪一個家族的部署，不能進行時回報原因 | — | — | — |
| `deploy_basalt.sh` | RISU 自行撰寫；Caddyfile 的內容取自 `deploy_student_llama.sh`；Basalt 與 Caddy 的版本與 SHA-256 釘在腳本開頭 | — | — | — |

`manager.py`、`nginx_audit.py` 與 `supervise_vllm.py` 原本內嵌在 `deploy_student_llama.sh`，「取得時」記的是那支腳本的雜湊。RISU 送出前把 `operation.sh`、`processes.sh`、`settings.sh`、四個 `.py` 檔和腳本組成一段文字；要在 checkout 寫出可以用 `bash deploy.sh <動作>` 單獨執行的檔案：

```bash
uv run python -c "import pathlib; from risu.deploy import runnable_script; pathlib.Path('deploy.sh').write_bytes(runnable_script('deploy_student_llama.sh').encode())"
```

第三方腳本（來源是網址的那幾列）記兩個雜湊：「取得時」是下載當下的內容，之後不改；「隨套件發行」是套件裡現在的檔案。兩者都以 LF 行尾計算。目前 `prepare_linux_server.sh` 與來源的差別：最後的提示改為在自己的電腦執行 `risu deploy`，不再要求 `source` 環境檔；主機檢查、套件下載與建置在 SSH session 結束時跟著結束；系統套件先下載，再不連網安裝，安裝會做完，期間其他指令被拒絕並說明原因；第一次取原始碼時放在 `linux-server-build/tmp`，取完才移到正式的位置；RISU 的工具環境沒有指定版本的可用 CMake 時重新建立；讀不到原始碼的狀態時停下；腳本只能和 `operation.sh`、`session.sh` 組在一起執行；環境檔先寫暫存檔再改名；行尾統一為 LF；`deploy_student_llama.sh` 修改了時間限制：載入、回覆與停止寬限的秒數可由環境變數指定，並新增 `limits` 動作，印出依環境變數與預設值算出的秒數。引擎與 Gateway 的停止寬限只看 `RISU_ENGINE_GRACE_SECONDS` 與 `RISU_GATEWAY_GRACE_SECONDS`，預設值在 `processes.sh`，不隨 `SHUTDOWN_GRACE_SECONDS` 調整。`stop` 與啟動服務之前的停止由 `processes.sh` 列出並結束程序（不論有沒有紀錄），寬限到了強制結束；`stop` 不經 `manager.py`，不需要 Python，也不要求保存的設定：有殘留的服務程序就停得掉。vLLM 監管程序給子程序的時間等於引擎的停止寬限。另外修改了 API Key 的處理（教師版的班級金鑰輸出不變）：單一 Key 的部署完成與錯誤訊息不顯示 Key，含外部值的訊息併成一行並遮蔽 Key；Key 檔接受前後有空白的任何英數、`-`、`_` 組合，llama.cpp 改讀去掉空白的副本，Key 改過時設定相同的 `deploy` 也重啟引擎；新增 `check-key` 動作，不能用或讀不到的 Key 檔在下載與更動服務之前就停下；`verify` 送出的錯誤 Key 是固定文字，只有 Gateway 另外收到由現行 Key 改成的一把。Hugging Face token 只交給下載模型的程序，名稱一律是 `HF_TOKEN`，安裝步驟與服務程序拿不到；訊息與下載函式庫的警告都遮蔽它。token 先移除 CR、LF 與頭尾空白，中間還有空白或控制字元就拒絕。vLLM 的內部金鑰檔在讀取時，權限寬於只有 root 能讀寫才收回。腳本與它的 Python 不寫到 Remote Host；唯一的例外是 vLLM 監管程序的內容，它是啟動參數的一部分，記在 `run/vllm.json`。原本 `service.sh` 的步驟併入部署腳本，不再寫出 `service.sh`。`deploy_student_llama.sh` 不再自己取 `setup.lock`，`manager.py` 不再自己取 `manager.lock`，兩個鎖改由 `operation.sh` 取得；最後一步不再以 `exec` 換成 manager.py，一次執行結束在同一個 Bash，由 `operation.sh` 寫下操作紀錄。服務是否仍在執行由 `processes.sh` 判斷，每個引擎與 Gateway 啟動時帶 `RISU_SERVICE` 標記，vLLM 另帶 `SPT_NOENV`；紀錄的 PID 屬於別的程序時視為沒有在執行。`check` 動作同樣由 `processes.sh` 回答，port 被別的程式占用時在任何變更之前停下；`stop` 不看 port。每一個送往這兩個 port 的請求之前確認由這個部署的服務監聽（送往 Gateway 的兩個都查；只有等 Gateway 就緒的請求多容許引擎的 port 沒有人監聽），啟動引擎與 Gateway 之前確認它的 port 沒有監聽者；port 的檢查改由 `processes.sh` 做。送往這兩個 port 的請求不跟隨轉址，以第一個回應判斷（下載 Caddy 仍跟隨）。`manager.py` 結束前回收自己已經結束的子程序；JSON 檔的暫存檔名帶 PID。指令的答案寫到 stdout，進度、警告與錯誤寫到 stderr（含 `venv` 與 `pip` 的輸出）。保存的設定 `config.json` 新增 `model_files`（啟動引擎前取得的模型檔大小與修改時間）；建立資料夾與設定權限移到寫下操作紀錄之後；沒有保存設定的 `deploy` 先停止還在執行的引擎，不沿用。沒有保存的設定就拒絕指令的檢查移到 `settings.sh`；`verify` 只在 `logs/` 不見時建立它，不改資料夾與 API Key 檔的權限；Key 檔的權限改由 `deploy`、`switch`、`restart` 收回。首次 `deploy` 沒有指定模型時，在建立任何東西之前回報後停下，`manager.py` 不再向終端機發問。有保存設定的 `deploy` 先以新增的 `compare` 動作比對引擎、模型、名稱、context 與 parallel，不同就回報後停下，不寫任何檔案；相同而要啟動引擎（引擎沒在執行，或 Key 改過）時，寫下操作紀錄後以 `check-saved` 動作確認保存的模型檔與執行檔，不能用就回報後停下。其餘相同的 `deploy` 沿用保存的模型、路徑、執行檔與參數，不查下載站，要啟動引擎時在停止任何服務之前確認模型檔與執行檔可用。之後的步驟失敗而保存的檔案不能用時，恢復步驟不停止這次沒有重新啟動的引擎。`switch` 沒給的名稱沿用保存的；同一個倉庫與檔案時，沒給的 revision 也沿用保存的。`config.json` 的 `model_files` 加上所屬的模型路徑。`status` 不再印出各服務紀錄的狀態，改為詢問執行中的服務並回報事實：保存的設定、引擎與 Gateway 的狀態、程序檢查、模型檢查（引擎自己的 port 回報的名稱與路徑，以及啟動參數的 context 與 parallel）、Key 檢查，以及保存的模型與執行檔的狀態，結論與下一步由 CLI 決定；它不寫任何檔案，vLLM 的內部金鑰只讀不建立、不改權限，一個請求等回應的秒數是 `RISU_ANSWER_LIMIT_SECONDS`。沒有保存的設定而服務程序還在時，`status` 回報殘留服務並以 0 結束。之後兩邊各自演進，修改腳本時更新「隨套件發行」欄。
