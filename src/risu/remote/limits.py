import os
import re

DEFAULTS = {
    "RISU_LOAD_LIMIT_SECONDS": 900,
    "RISU_REPLY_LIMIT_SECONDS": 300,
    "RISU_ENGINE_GRACE_SECONDS": 45,
    "RISU_GATEWAY_GRACE_SECONDS": 45,
    "RISU_VLLM_WORKER_GRACE_SECONDS": 20,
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
