# RISU - Remote Inference Serving Utility

> **⚠️ Early release（早期版本）**
>
> 0.1.1 只修正 Ubuntu 22.04 主機的安裝問題，其他和 0.1.0 相同。完整的改進在開發中的 0.2.0，建議等 0.2.0 再用於正式課程。
>
> This is an early release. 0.1.1 only fixes installation on Ubuntu 22.04 hosts. Please wait for 0.2.0 before using RISU in a real course.

在自己的電腦上，經 SSH 把一台有 NVIDIA GPU 的 Linux 主機變成需要 API Key 的模型 API。支援 llama.cpp、vLLM 與 Basalt，前面由 Caddy 驗證 API Key；遠端主機上不留常駐的管理程式。

指令是 `risu`（`risu-llm` 是同一個指令的另一個名稱）：

```bash
uv tool install risu-llm
risu preflight <host>    # 檢查主機是否符合條件，不會改動主機
risu prepare <host>      # 主機還沒有 llama-server 時，先安裝 llama.cpp
risu deploy <host> --repo owner/repo --file model.gguf --name my-model
risu tunnel <host>       # 在自己的電腦使用這個 API
```

需要 Python 3.14 以上；遠端主機需要 Linux x86_64、NVIDIA GPU 與 root 權限。

完整說明：<https://github.com/CXPhoenix/risu-llm>（隨開發中的 0.2.0 更新，部分內容可能和這一版不同）

RISU sets up and operates an API-key-protected LLM inference service on a remote NVIDIA GPU host over SSH. Early release; messages are in Traditional Chinese.
