"""最小插件示例：ZeroEngine。

把本文件放到下列任一目录，SWS Studio 启动时自动发现：

    ~/.config/swsstudio/engines/zero_engine.py
    $SWSSTUDIO_ENGINES_DIR/zero_engine.py      # 目录可用冒号分隔多个

约定（详见 docs/PLUGIN.md）：
- 模块级必须暴露 ``ENGINES = [YourEngine, ...]``（类列表，未实例化）；
- 每个类继承 ``swsstudio.core.engines.base.Engine``，实现 ``measure(req)``；
- ``measure`` 返回 ``list[Measurement]``，失败也要返回 status="error" 的 Measurement，
  **绝不抛异常**（GUI 线程兜底但会记日志）；
- 不要在 ``measure`` 首次调用时才 import scipy/obspy（Qt 线程 + importlib 锁会崩），
  需要的话在模块顶层 import；
- 不要写原始数据路径；需要临时文件时用 ``req.options.get("workdir")`` 或自建 tempdir。
"""

from __future__ import annotations

import time

from swsstudio.core.engines.base import Engine, MeasureRequest
from swsstudio.core.models import Measurement


class ZeroEngine(Engine):
    """永远返回 φ=0°、δt=0 的占位内核。用于验证插件发现与 UI 渲染链路。"""

    id = "zero"
    name = "Zero（插件示例）"
    version = "0.1"
    kind = "测量内核"
    description = "示例插件：不读波形，返回固定 φ=0°、δt=0"
    capabilities = ("auto", "manual_window")

    def measure(self, req: MeasureRequest) -> list[Measurement]:
        t0 = time.time()
        req.report(0.5, "Zero 内核占位")
        return [
            Measurement(
                engine=self.id,
                variant="const",
                mode="auto",
                status="ok",
                phi_deg=0.0,
                dt_s=0.0,
                window=(float(req.window[0]), float(req.window[1])),
                band=(float(req.band[0]), float(req.band[1])),
                grade="Z",
                note="示例插件：不是真实测量",
                runtime_s=time.time() - t0,
            )
        ]


ENGINES = [ZeroEngine]
