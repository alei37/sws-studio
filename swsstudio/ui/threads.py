"""后台线程的「非阻塞停止」工具（P0-4）。

切记录/重扫时不再在 GUI 线程 ``wait()``：只请求中断，把还在跑的线程挂到
``owner._orphan_threads``，结束时自动从列表移除（线程自身负责 deleteLater）。
只有关窗时 ``_stop_threads`` 才同步等待。
"""
from __future__ import annotations


def orphan_thread(owner, th, *, request: bool = True) -> bool:
    """把仍在运行的线程挂到孤儿表；返回是否真的挂上。

    ``th.finished`` 触发时自动从 ``owner._orphan_threads`` 移除。
    线程的 deleteLater 由创建处负责（本函数不重复连接）。
    """
    if th is None:
        return False
    try:
        if request:
            th.requestInterruption()
    except RuntimeError:
        return False
    orphans = getattr(owner, "_orphan_threads", None)
    if orphans is None:
        orphans = owner._orphan_threads = []
    if th not in orphans:
        orphans.append(th)

    def _done(t=th):
        try:
            orphans.remove(t)
        except ValueError:
            pass

    try:
        th.finished.connect(_done)
    except RuntimeError:
        _done()
        return False
    try:
        if not th.isRunning():          # 已经结束 ⇒ finished 不会再发
            _done()
            return False
    except RuntimeError:
        _done()
        return False
    return True


def running_orphans(owner, cls=None) -> list:
    """当前仍活着的孤儿线程（可按类过滤）。"""
    out = []
    for th in list(getattr(owner, "_orphan_threads", []) or []):
        try:
            if not th.isRunning():
                continue
        except RuntimeError:
            continue
        if cls is None or isinstance(th, cls):
            out.append(th)
    return out
