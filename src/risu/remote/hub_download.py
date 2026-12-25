"""從 Hugging Face 下載模型檔。

下載站給了 SHA-256 與大小的檔案：中斷後再執行一次，從已經收到的位置接續，下載完比對內容。
沒有 SHA-256 的檔案不能接續，只核對大小；連大小都沒給時兩者都沒有。
"""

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
# 磁碟滿而停下時讓出的空間：restart 會重新解壓 Caddy（約 51 MB），還要寫操作紀錄。
_SPARE = 64 * 1024 * 1024
# 下載整個倉庫時不要的檔案：vLLM 只用 Transformers 格式。
_IGNORED = ['*.gguf', '*.bin', '*.pt', '*.pth', '*.onnx', '*.h5', '*.msgpack']


def fetch(root, repo, revision, token, say, file=None, recheck=False):
    """下載 repo 在 revision 的 file 到 root 底下，回傳 (commit, 路徑)；失敗時丟出例外。

    file 是 None 時下載整個倉庫（_IGNORED 除外），路徑是放它的資料夾。
    recheck 只在保存的模型不完好而且要求同一個倉庫時給：大小相符的檔案也比對內容（沒有 SHA-256 的重新下載）。
    沒給時，主機上已有的檔案（包括切到另一個下載過的版本）只看大小。原本就有的檔，等這次要的檔案都下載完才取代。
    """
    # manager.py 也用沒裝這個套件的系統 python 執行，所以只在這裡匯入。
    from huggingface_hub import HfApi, hf_hub_url
    from huggingface_hub.file_download import http_get
    from huggingface_hub.utils import build_hf_headers, disable_progress_bars, filter_repo_objects

    disable_progress_bars()
    try:
        info = HfApi(token=token).model_info(repo, revision=revision, files_metadata=True, timeout=60)
    except Exception as exc:
        raise RuntimeError(f'查詢下載站失敗：{_no_query(exc)}') from None
    commit = info.sha
    # commit 會寫進路徑、訊息與保存的設定，檔名會接在路徑後面：都不照單全收。
    if not re.fullmatch('[0-9a-f]{40}', str(commit)):
        raise ValueError('下載站回報的 commit 不是 40 個十六進位字元。')
    if file is None:
        wanted = list(filter_repo_objects(info.siblings, ignore_patterns=_IGNORED, key=lambda item: item.rfilename))
    else:
        wanted = [item for item in info.siblings if item.rfilename == file]
    for item in wanted:
        path = PurePosixPath(item.rfilename)
        if path.is_absolute() or '..' in path.parts:
            raise ValueError('模型檔名必須是倉庫內的相對路徑。')
    if file and not wanted:
        raise ValueError(f'下載站的 {repo} @ {commit} 沒有 {file}。')
    repo_folder = Path(root) / repo.replace('/', '--')
    sub = '' if file else 'transformers'
    home = repo_folder / hashlib.sha256(commit.encode()).hexdigest()[:12] / sub
    started = home.is_dir()
    home.mkdir(parents=True, exist_ok=True)

    # 同一個 commit 上次沒下載完：上一次執行已經為它找過別版本的檔案，直接接續，不再花時間比對。
    reuse = not (started and any(_resumable(item) and _part(item, home, repo_folder).exists() for item in wanted))
    # 先查完全部的檔案，空間夠放所有還沒下載的部分才開始取檔。
    missing = []
    for item in wanted:
        target = home / item.rfilename
        if _present(target, item, repo_folder, Path(sub, item.rfilename), recheck, reuse, say):
            continue
        part = _part(item, home, repo_folder)
        if part in [other for _, _, other in missing]:
            part = target.with_name(target.name + '.part')  # 檔名與內容都相同的另一個檔：不共用一個 .part
        if not _resumable(item):
            part.unlink(missing_ok=True)  # 沒辦法比對內容，上次留下的部分不能接著用
        missing.append((item, target, part))
    where = f'{repo} @ {commit}'
    if missing and all(item.size is not None for item, _, _ in missing):
        need = sum(max(item.size - (part.stat().st_size if part.exists() else 0), 0) for item, _, part in missing)
        free = shutil.disk_usage(home).free
        if need > free:
            advice = '不要刪除使用中的模型，risu status 會列出它的路徑。'
            # 重新比對時，已經在那裡而確定和下載站不同的舊檔。
            stale = [str(target) for item, target, _ in missing
                     if target.is_file() and (item.lfs or target.stat().st_size != item.size)]
            if recheck and stale:
                advice = f'{"、".join(stale)} 和下載站的內容不同；確定不需要它時，可以停止服務後刪除它。'
            raise ValueError(
                f'磁碟空間不足，沒有開始下載：{file or repo} 還需要 {need / 1e9:.2f} GB，'
                f'模型資料夾 {root} 的磁碟只剩 {free / 1e9:.2f} GB。'
                f'請空出空間後再執行相同的指令；{advice}')
        if need:
            again = '；中斷後再執行相同的指令會接續' if any(_resumable(item) for item, _, _ in missing) else ''
            say(f'還要下載 {need / 1e9:.2f} GB（{where}），可能要很久{again}。')
    elif missing:
        say(f'開始下載 {where}：下載站沒有提供部分檔案的大小，沒辦法先算總量，可能要很久。')
    headers = {**build_hf_headers(token=token), 'Accept-Encoding': 'identity'}  # 壓縮過的回應沒辦法從檔案的位置接續
    # 原本就有的檔可能正在使用：新內容先留在 .part，全部都成功才一起換上。
    replacing = []
    for item, target, part in missing:
        url = hf_hub_url(repo, item.rfilename, revision=commit)
        _download(http_get, url, headers, part, item, root, say)
        if target.exists():
            replacing.append((part, target))
        else:
            os.replace(part, target)
    for part, target in replacing:
        os.replace(part, target)
    return commit, home / (file or '')


def _no_query(exc):
    """例外的文字，去掉網址的 query：轉址後的網址在那裡帶簽章。"""
    return re.sub(r'\?\S*', '', str(exc))


def _resumable(item):
    """下載站給了 SHA-256 與大小：可以跨次接續、比對，也可以拿別的版本的同一個檔來用。"""
    return bool(item.lfs) and item.size is not None


def _part(item, home, repo_folder):
    """item 下載中的部分放在哪裡。"""
    target = home / item.rfilename
    if not _resumable(item):
        return target.with_name(target.name + '.part')
    # 放在倉庫資料夾並以內容命名：換了 commit 而內容相同時接續，內容不同時不混用。
    digest = re.sub('[^0-9a-f]', '', str(item.lfs.sha256))[:12]  # 下載站的字串：只留能當檔名的字
    return repo_folder / f'{target.name}.{digest}.part'


def _present(target, item, repo_folder, relative, recheck, reuse, say):
    """target 已經是要的檔案（或從別的版本連結過來）時回傳 True。"""
    # 最終檔名只在下載完之後出現（有 SHA-256 的比對過內容，只有大小的核對過大小），大小相符就當作完整；
    # 保存的模型不完好時由 recheck 再比對。
    if target.is_file():
        same = target.stat().st_size == item.size
        if same and (not recheck or item.lfs and _sha256(target, say) == item.lfs.sha256):
            return True
        # 大小或 SHA-256 對得上才知道內容不同；下載站什麼都沒給時不下結論。
        if recheck and item.size is not None and (not same or item.lfs):
            say(f'{item.rfilename} 和下載站的內容不同，重新下載。')
    target.parent.mkdir(parents=True, exist_ok=True)
    if reuse and _resumable(item) and not target.exists():
        for folder in (repo_folder, *repo_folder.iterdir()):  # repo_folder：v0.1.0 的 Basalt 把模型直接放在這裡
            candidate = folder / relative
            with suppress(OSError):  # 讀不到或連結不了就照常下載
                found = candidate.lstat()
                if (stat.S_ISREG(found.st_mode) and found.st_size == item.size
                        and _sha256(candidate, say) == item.lfs.sha256):
                    os.link(candidate, target)
                    return True
    return False


def _download(http_get, url, headers, part, item, root, say):
    """把一個檔案下載到 part 並核對。"""
    name, resumable = item.rfilename, _resumable(item)
    try:
        if not resumable:
            _resume(http_get, url, headers, part, item, say)
            if item.size is not None and part.stat().st_size != item.size:
                raise ValueError('下載到的大小和下載站記錄的不同。')
            return
        for _ in range(2):  # 內容不符時刪掉，從頭再下載一次
            _resume(http_get, url, headers, part, item, say)
            if _sha256(part, say) == item.lfs.sha256:
                return
            part.unlink()
            say(f'{name} 的內容和下載站記錄的 SHA-256 不同，已刪除下載的內容。')
        raise ValueError('重新下載之後，內容仍和下載站記錄的 SHA-256 不同。')
    except Exception as exc:
        full = getattr(exc, 'errno', None) in _FULL
        if full:
            # 讓出空間：清出磁碟之前也能 restart。
            with suppress(OSError):
                if resumable:
                    os.truncate(part, max(part.stat().st_size - _SPARE, 0))
                else:
                    part.unlink()
        # 「會接續」只在 .part 真的留著時說。
        kept = resumable and part.exists() and part.stat().st_size > 0
        if full:
            again = '已下載的部分留著，空出 {} 的磁碟空間後執行相同的指令會接續' if kept else '空出 {} 的磁碟空間後再執行相同的指令'
            raise RuntimeError(
                f'下載 {name} 時磁碟滿了：{again.format(root)}；不要刪除使用中的模型，risu status 會列出它的路徑。') from None
        detail = _no_query(exc)
        status = getattr(getattr(exc, 'response', None), 'status_code', 0)
        if kept and not 400 <= status < 500:  # 4xx（含 429）是下載站拒絕這次請求，不提示接續
            detail = detail.rstrip('。') + '。已下載的部分留著，再執行相同的指令會接續。'
        raise RuntimeError(f'下載 {name} 失敗：{detail}') from None


def _resume(http_get, url, headers, part, item, say):
    """把 part 接續到 item.size bytes；已經是這個大小時不送請求。大小是 None 時下載到回應結束。"""
    size = item.size
    have = part.stat().st_size if part.exists() else 0
    if size is not None and have > size:  # 不會是這個檔案的前段
        part.unlink()
        have = 0
    with _progress(part, item, say), part.open('ab') as handle:
        stalled = 0
        while size is None or handle.tell() < size:
            have = handle.tell()
            try:
                http_get(url, handle, resume_size=have, headers=headers)
                # huggingface_hub 0.34 在連線提早結束時也正常返回：檔案不足就和中斷一樣處理。
                if size is not None and handle.tell() < size:
                    raise ConnectionError('連線提早結束，檔案還不完整。')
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
def _progress(part, item, say):
    """下載進行中每 60 秒說一次進度。"""
    done = threading.Event()
    total = '' if item.size is None else f' / {item.size / 1e9:.2f}'

    def report():
        while not done.wait(60):
            with suppress(OSError):
                say(f'下載中：{item.rfilename} 已收到 {part.stat().st_size / 1e9:.2f}{total} GB。')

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
