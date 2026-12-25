"""從 Hugging Face 下載模型檔：中斷後再執行一次，從已經收到的位置接續。"""

import errno
import hashlib
import os
import re
import shutil
import stat
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path, PurePosixPath

# 磁碟滿或超過配額：再試也寫不進去。
_FULL = (errno.ENOSPC, errno.EDQUOT)


def fetch(root, repo, revision, token, say, file=None, recheck=False):
    """下載 repo 在 revision 的 file 到 root 底下，回傳 (commit, 路徑)；失敗時丟出例外。

    recheck 時，大小相符的檔案也比對內容（沒有 SHA-256 的重新下載），新檔比對通過之後才取代它。
    """
    # manager.py 也用沒裝這個套件的系統 python 執行，所以只在這裡匯入。
    from huggingface_hub import HfApi, hf_hub_download, hf_hub_url
    from huggingface_hub.file_download import http_get
    from huggingface_hub.utils import build_hf_headers, disable_progress_bars

    disable_progress_bars()
    info = HfApi(token=token).model_info(repo, revision=revision, files_metadata=True)
    commit = info.sha
    # commit 會寫進路徑、訊息與保存的設定，檔名會接在路徑後面：都不照單全收。
    if not re.fullmatch('[0-9a-f]{40}', str(commit)):
        raise ValueError('下載站回報的 commit 不是 40 個十六進位字。')
    if PurePosixPath(file).is_absolute() or '..' in PurePosixPath(file).parts:
        raise ValueError('模型檔名必須是倉庫內的相對路徑。')
    sibling = next((item for item in info.siblings if item.rfilename == file), None)
    if sibling is None:
        raise ValueError(f'下載站的 {repo} @ {commit} 沒有 {file}。')
    directory = Path(root) / repo.replace('/', '--') / hashlib.sha256(commit.encode()).hexdigest()[:12]
    target = directory / file
    # 最終檔名只在內容比對過（或函式庫下載完）之後出現，大小相符就是完整的；載入後可能被改過時由 recheck 再比對。
    if target.is_file() and target.stat().st_size == sibling.size:
        if not recheck or sibling.lfs and _sha256(target, say) == sibling.lfs.sha256:
            return commit, target
    target.parent.mkdir(parents=True, exist_ok=True)
    # 下載站沒有給 SHA-256 或大小的檔案，交給函式庫下載，不能接續，也不拿別的版本的檔案來用。
    resumable = sibling.lfs and sibling.size is not None
    if resumable and not target.exists():
        repo_folder = directory.parent  # v0.1.0 的 Basalt 把模型直接放在這裡
        for folder in (repo_folder, *repo_folder.iterdir()):
            with suppress(OSError):  # 讀不到或連結不了就照常下載
                found = (folder / file).lstat()
                if (stat.S_ISREG(found.st_mode) and found.st_size == sibling.size
                        and _sha256(folder / file, say) == sibling.lfs.sha256):
                    os.link(folder / file, target)
                    return commit, target
    part = target.with_name(target.name + '.part')
    if sibling.size is not None:
        need = sibling.size - (part.stat().st_size if part.exists() else 0)
        free = shutil.disk_usage(target.parent).free
        if need > free:
            advice = '不要刪除使用中的模型，risu status 會列出它的路徑。'
            if recheck and target.is_file():
                advice = f'{target} 和下載站的內容不同；確定不需要它時，可以停止服務後刪除它。'
            raise ValueError(
                f'磁碟空間不足，沒有開始下載：{file} 還需要 {need / 1e9:.2f} GB，'
                f'模型資料夾 {root} 的磁碟只剩 {free / 1e9:.2f} GB。'
                f'請空出空間後再執行相同的指令；{advice}')
    try:
        if not resumable:
            hf_hub_download(repo_id=repo, filename=file, revision=commit, local_dir=directory, token=token,
                            force_download=recheck)
            return commit, target
        url = hf_hub_url(repo, file, revision=commit)
        # 壓縮過的回應沒辦法從檔案的位置接續。
        headers = {**build_hf_headers(token=token), 'Accept-Encoding': 'identity'}
        for _ in range(2):  # 內容不符時刪掉，從頭再下載一次
            _resume(http_get, url, headers, part, sibling.size, say)
            if _sha256(part, say) == sibling.lfs.sha256:
                os.replace(part, target)
                return commit, target
            part.unlink()
            say(f'{file} 的內容和下載站記錄的 SHA-256 不同，已刪除下載的內容。')
        raise ValueError('重新下載之後，內容仍和下載站記錄的 SHA-256 不同。')
    except Exception as exc:
        if resumable and getattr(exc, 'errno', None) in _FULL:
            raise RuntimeError(
                f'下載 {file} 時磁碟滿了：已下載的部分留著，空出 {root} 的磁碟空間後執行相同的指令會接續；'
                '不要刪除使用中的模型，risu status 會列出它的路徑。') from None
        # 轉址後的網址在 query 帶簽章：訊息裡不帶出。
        detail = re.sub(r'(https?://[^\s?]+)\?\S*', r'\1', str(exc))
        raise RuntimeError(f'下載 {file} 失敗：{detail}') from None


def _resume(http_get, url, headers, part, size, say):
    """把 part 接續到 size bytes；已經是這個大小時不送請求。"""
    have = part.stat().st_size if part.exists() else 0
    if have > size:  # 不會是這個檔案的前段
        part.unlink()
        have = 0
    if have < size:
        say(f'還要下載 {(size - have) / 1e9:.2f} GB，可能要很久；中斷後再執行相同的指令會接續。')
    with _progress(part, size, say), part.open('ab') as handle:
        stalled = 0
        while handle.tell() < size:
            have = handle.tell()
            try:
                http_get(url, handle, resume_size=have, headers=headers)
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

    def report():
        while not done.wait(60):
            with suppress(OSError):
                say(f'下載中：已收到 {part.stat().st_size / 1e9:.2f} / {size / 1e9:.2f} GB。')

    threading.Thread(target=report, daemon=True).start()
    try:
        yield
    finally:
        done.set()
