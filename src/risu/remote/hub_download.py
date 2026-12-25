"""從 Hugging Face 下載模型檔：中斷後再執行一次，從已經收到的位置接續。"""

import errno
import hashlib
import os
import re
import shutil
import stat
import sys
import threading
import time
from contextlib import contextmanager, redirect_stdout, suppress
from pathlib import Path, PurePosixPath

# 磁碟滿或超過配額：再試也寫不進去。
_FULL = (errno.ENOSPC, errno.EDQUOT)
# 下載整個倉庫時不要的檔案：vLLM 只用 Transformers 格式。
_IGNORED = ['*.gguf', '*.bin', '*.pt', '*.pth', '*.onnx', '*.h5', '*.msgpack']


def fetch(root, repo, revision, token, say, file=None, recheck=False):
    """下載 repo 在 revision 的 file 到 root 底下，回傳 (commit, 路徑)；失敗時丟出例外。

    file 是 None 時下載整個倉庫（_IGNORED 除外），路徑是放它的資料夾。
    recheck 時，大小相符的檔案也比對內容（沒有 SHA-256 的重新下載），新檔比對通過之後才取代它。
    """
    # manager.py 也用沒裝這個套件的系統 python 執行，所以只在這裡匯入。
    from huggingface_hub import HfApi, hf_hub_url
    from huggingface_hub.file_download import http_get
    from huggingface_hub.utils import build_hf_headers, disable_progress_bars, filter_repo_objects

    disable_progress_bars()
    info = HfApi(token=token).model_info(repo, revision=revision, files_metadata=True)
    commit = info.sha
    # commit 會寫進路徑、訊息與保存的設定，檔名會接在路徑後面：都不照單全收。
    if not re.fullmatch('[0-9a-f]{40}', str(commit)):
        raise ValueError('下載站回報的 commit 不是 40 個十六進位字。')
    if file is None:
        wanted = list(filter_repo_objects(info.siblings, ignore_patterns=_IGNORED, key=lambda item: item.rfilename))
    else:
        wanted = [item for item in info.siblings if item.rfilename == file]
    for name in [file] if file else [item.rfilename for item in wanted]:
        if PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts:
            raise ValueError('模型檔名必須是倉庫內的相對路徑。')
    if file and not wanted:
        raise ValueError(f'下載站的 {repo} @ {commit} 沒有 {file}。')
    repo_folder = Path(root) / repo.replace('/', '--')
    sub = '' if file else 'transformers'
    home = repo_folder / hashlib.sha256(commit.encode()).hexdigest()[:12] / sub
    home.mkdir(parents=True, exist_ok=True)

    # 先查完全部的檔案，空間夠放所有還沒下載的部分才開始取檔。
    missing = []
    for item in wanted:
        target = home / item.rfilename
        if _present(target, item, repo_folder, Path(sub, item.rfilename), recheck, say):
            continue
        part = target.with_name(target.name + '.part')
        if not _resumable(item):
            part.unlink(missing_ok=True)  # 沒辦法比對內容，上次留下的部分不能接著用
        missing.append((item, target, part))
    if missing and all(item.size is not None for item, _, _ in missing):
        need = sum(max(item.size - (part.stat().st_size if part.exists() else 0), 0) for item, _, part in missing)
        free = shutil.disk_usage(home).free
        if need > free:
            advice = '不要刪除使用中的模型，risu status 會列出它的路徑。'
            # 重新比對時，已經在那裡而要重新下載的舊檔；整個倉庫只列確定和下載站不同的。
            stale = [str(target) for item, target, _ in missing
                     if target.is_file() and (file or item.lfs or target.stat().st_size != item.size)]
            if recheck and stale:
                advice = f'{"、".join(stale)} 和下載站的內容不同；確定不需要它時，可以停止服務後刪除它。'
            raise ValueError(
                f'磁碟空間不足，沒有開始下載：{file or repo} 還需要 {need / 1e9:.2f} GB，'
                f'模型資料夾 {root} 的磁碟只剩 {free / 1e9:.2f} GB。'
                f'請空出空間後再執行相同的指令；{advice}')
    headers = {**build_hf_headers(token=token), 'Accept-Encoding': 'identity'}  # 壓縮過的回應沒辦法從檔案的位置接續
    for item, target, part in missing:
        url = hf_hub_url(repo, item.rfilename, revision=commit)
        _download(http_get, url, headers, target, part, item, root, say)
    return commit, home / (file or '')


def _resumable(item):
    """下載站給了 SHA-256 與大小：可以跨次接續、比對，也可以拿別的版本的同一個檔來用。"""
    return bool(item.lfs) and item.size is not None


def _present(target, item, repo_folder, relative, recheck, say):
    """target 已經是要的檔案（或從別的版本連結過來）時回傳 True。"""
    # 最終檔名只在內容比對過（或大小核對過）之後出現，大小相符就是完整的；載入後可能被改過時由 recheck 再比對。
    if target.is_file() and target.stat().st_size == item.size:
        if not recheck or item.lfs and _sha256(target, say) == item.lfs.sha256:
            return True
    target.parent.mkdir(parents=True, exist_ok=True)
    if _resumable(item) and not target.exists():
        for folder in (repo_folder, *repo_folder.iterdir()):  # repo_folder：v0.1.0 的 Basalt 把模型直接放在這裡
            candidate = folder / relative
            with suppress(OSError):  # 讀不到或連結不了就照常下載
                found = candidate.lstat()
                if (stat.S_ISREG(found.st_mode) and found.st_size == item.size
                        and _sha256(candidate, say) == item.lfs.sha256):
                    os.link(candidate, target)
                    return True
    return False


def _download(http_get, url, headers, target, part, item, root, say):
    """把一個檔案下載到 part，核對之後改名為 target。"""
    name, resumable = item.rfilename, _resumable(item)
    try:
        if not resumable:
            _resume(http_get, url, headers, part, item.size, say, resumable)
            if item.size is not None and part.stat().st_size != item.size:
                raise ValueError('下載到的大小和下載站記錄的不同。')
            os.replace(part, target)
            return
        for _ in range(2):  # 內容不符時刪掉，從頭再下載一次
            _resume(http_get, url, headers, part, item.size, say, resumable)
            if _sha256(part, say) == item.lfs.sha256:
                os.replace(part, target)
                return
            part.unlink()
            say(f'{name} 的內容和下載站記錄的 SHA-256 不同，已刪除下載的內容。')
        raise ValueError('重新下載之後，內容仍和下載站記錄的 SHA-256 不同。')
    except Exception as exc:
        if resumable and getattr(exc, 'errno', None) in _FULL:
            raise RuntimeError(
                f'下載 {name} 時磁碟滿了：已下載的部分留著，空出 {root} 的磁碟空間後執行相同的指令會接續；'
                '不要刪除使用中的模型，risu status 會列出它的路徑。') from None
        # 轉址後的網址在 query 帶簽章：訊息裡不帶出。
        detail = re.sub(r'(https?://[^\s?]+)\?\S*', r'\1', str(exc))
        raise RuntimeError(f'下載 {name} 失敗：{detail}') from None


def _resume(http_get, url, headers, part, size, say, resumable):
    """把 part 接續到 size bytes；已經是這個大小時不送請求。size 是 None 時下載到回應結束。"""
    have = part.stat().st_size if part.exists() else 0
    if size is not None and have > size:  # 不會是這個檔案的前段
        part.unlink()
        have = 0
    if resumable and have < size:
        say(f'還要下載 {(size - have) / 1e9:.2f} GB，可能要很久；中斷後再執行相同的指令會接續。')
    with _progress(part, size, say), part.open('ab') as handle:
        stalled = 0
        while size is None or handle.tell() < size:
            have = handle.tell()
            try:
                http_get(url, handle, resume_size=have, headers=headers)
                # huggingface_hub 0.34 在連線提早結束時也正常返回：檔案不足就和中斷一樣處理。
                if size is not None and handle.tell() < size:
                    kept = '已收到的部分留著，再執行相同的指令會接續。' if resumable else ''
                    raise ConnectionError(f'連線提早結束，檔案還不完整。{kept}')
                break
            except Exception as exc:
                status = getattr(getattr(exc, 'response', None), 'status_code', 0)
                stalled = 0 if handle.tell() > have else stalled + 1
                # 下載站拒絕（4xx）不再試；連線中斷而檔案有變大就再接續，連續 3 次沒有進展才放棄。
                if getattr(exc, 'errno', None) in _FULL or 400 <= status < 500 or stalled == 3:
                    raise
                time.sleep(1)


def _sha256(path, say):
    say(f'正在比對 {path.name} 的 SHA-256，檔案大時要一會兒。')
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


@contextmanager
def _progress(part, size, say):
    """下載進行中每 60 秒說一次進度。"""
    done = threading.Event()
    total = '' if size is None else f' / {size / 1e9:.2f}'

    def report():
        while not done.wait(60):
            with suppress(OSError):
                say(f'下載中：已收到 {part.stat().st_size / 1e9:.2f}{total} GB。')

    threading.Thread(target=report, daemon=True).start()
    try:
        yield
    finally:
        done.set()


def _main():
    """deploy_basalt.sh 的進入點：stdin 是以 NUL 分隔的模型資料夾、倉庫、檔名、revision、token、recheck。

    stdout 只有一行「commit<TAB>路徑」。
    """
    def say(message):
        print(message, file=sys.stderr, flush=True)

    try:
        root, repo, file, revision, token, recheck, _ = map(os.fsdecode, sys.stdin.buffer.read().split(b'\0'))
        # 函式庫若印到 stdout，會混進答案，也繞過呼叫端的遮蔽。
        with redirect_stdout(sys.stderr):
            commit, path = fetch(root, repo, revision, token or None, say, file, bool(recheck))
    except Exception as exc:
        say(' '.join(str(exc).split()))
        sys.exit(1)
    print(f'{commit}\t{path}')


if __name__ == '__main__':
    _main()
