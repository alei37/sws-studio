"""关窗时的线程收尾（从 main_window.py 拆出，控制主窗口行数）。"""
from __future__ import annotations


class LifecycleMixin:
    def _stop_threads(self, timeout_ms: int = 3000) -> None:
        """关窗前把后台线程停干净。

        QThread 还活着而窗口被析构 ⇒ `QThread: Destroyed while thread is still running`
        ⇒ 进程直接 abort（退出码 134）。所以必须先 requestInterruption + wait。
        """
        # 批量体检线程挂在对话框上；先关对话框（其 closeEvent 会中断并等待）
        if getattr(self, "_qc_dialog", None) is not None:
            try:
                self._qc_dialog.close()
            except Exception:  # noqa: BLE001
                pass
        self._stop_qc_thread()
        for th in list(getattr(self, "_orphan_threads", []) or []):
            try:
                th.requestInterruption()
                if th.isRunning():
                    th.wait(timeout_ms)
            except Exception:  # noqa: BLE001
                pass
        self._orphan_threads = []
        for name in ("_scan_thread", "_measure_thread", "_check_thread",
                     "_prefetch_thread", "_map_thread"):
            th = getattr(self, name, None)
            if th is None:
                continue
            try:
                th.requestInterruption()
            except Exception:  # noqa: BLE001
                pass
            try:
                if th.isRunning():
                    th.wait(timeout_ms)
            except Exception:  # noqa: BLE001
                pass
            setattr(self, name, None)


