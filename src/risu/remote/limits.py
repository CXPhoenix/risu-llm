import os
import re

# 停止服務的寬限（含 vLLM 監管程序給子程序的時間）定義在 processes.sh。
DEFAULTS = {
    "RISU_LOAD_LIMIT_SECONDS": 900,
    "RISU_REPLY_LIMIT_SECONDS": 300,
    "RISU_ANSWER_LIMIT_SECONDS": 30,  # 檢查用的請求等回應多久；verify 的串流回覆整個的上限
}


def given(name):
    """環境變數裡可用的值；只接受 1 到 999999，其他（含空字串）是 None。"""
    value = os.environ.get(name, "")
    return int(value) if re.fullmatch(r"[1-9][0-9]{0,5}", value) else None


def limit(name):
    # 不可用的值一律用預設值，不另外拒絕。
    return given(name) or DEFAULTS[name]


if __name__ == "__main__":
    for name in DEFAULTS:
        print(f"{name}={limit(name)}")
