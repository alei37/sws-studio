"""记录级 LRU 缓存（P0-2）：波形 / 滤波后波形 / 历史 .res 行。

有界（默认 40 条记录）+ 线程锁：后台预取线程写入、GUI 线程读取。
切数据集/重扫时 ``clear()``，避免拿到旧口径的波形/历史。
"""
from __future__ import annotations

from collections import OrderedDict
from threading import RLock
from typing import Any


class _Lru:
    def __init__(self, cap: int) -> None:
        self.cap = max(1, int(cap))
        self._d: OrderedDict[Any, Any] = OrderedDict()
        self._lock = RLock()

    def get(self, key):
        with self._lock:
            if key not in self._d:
                return None
            self._d.move_to_end(key)
            return self._d[key]

    def put(self, key, value) -> None:
        with self._lock:
            self._d[key] = value
            self._d.move_to_end(key)
            while len(self._d) > self.cap:
                self._d.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()

    def __len__(self) -> int:  # pragma: no cover - 调试用
        with self._lock:
            return len(self._d)


class RecordCache:
    """容量 40 条记录；滤波后/历史按需多存几份。"""

    def __init__(self, cap: int = 40) -> None:
        self.cap = max(4, int(cap))
        self.wf = _Lru(self.cap)
        self.filtered = _Lru(self.cap * 2)
        self.history = _Lru(self.cap * 4)

    # 波形 -------------------------------------------------------------
    def get_wf(self, record_id: str):
        return self.wf.get(record_id)

    def put_wf(self, record_id: str, wf) -> None:
        self.wf.put(record_id, wf)

    # 滤波后显示波形 ---------------------------------------------------
    def get_filtered(self, key):
        return self.filtered.get(key)

    def put_filtered(self, key, wf) -> None:
        self.filtered.put(key, wf)

    # 历史 .res 行 -----------------------------------------------------
    def get_history(self, key):
        return self.history.get(key)

    def put_history(self, key, rows) -> None:
        self.history.put(key, rows)

    def clear_history(self) -> None:
        self.history.clear()

    def clear(self) -> None:
        self.wf.clear()
        self.filtered.clear()
        self.history.clear()
