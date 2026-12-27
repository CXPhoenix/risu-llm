# RISU - Remote Inference Serving Utility

在自己的電腦上，經 SSH 把一台有 NVIDIA GPU 的 Linux 主機變成需要 API Key 的模型 API。支援 llama.cpp、vLLM 與 Basalt，前面由 Caddy 驗證 API Key；遠端主機上不留常駐的管理程式。

> **這是早期版本。** 0.2.0 正在開發中，正式使用請等 0.2.0。

指令是 `risu`（`risu-llm` 是同一個指令的另一個名稱）：

```bash
risu preflight <host>    # 檢查主機是否符合條件，不會改動主機
risu deploy <host> --repo owner/repo --file model.gguf --name my-model
risu tunnel <host>       # 在自己的電腦使用這個 API
```

需要 Python 3.14 以上；遠端主機需要 Linux x86_64、NVIDIA GPU 與 root 權限。

完整說明：<https://github.com/CXPhoenix/risu-llm>

RISU sets up and operates an API-key-protected LLM inference service on a remote NVIDIA GPU host over SSH. Early release; messages are in Traditional Chinese.
