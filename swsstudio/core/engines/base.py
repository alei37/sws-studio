"""测量内核抽象层：任何"程序/方法"只需实现 Engine.measure()。"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..models import Measurement, Waveform


@dataclass
class MeasureRequest:
    waveform: Waveform
    window: tuple[float, float]
    band: tuple[float, float] = (1.0, 8.0)
    tlag_max: float = 0.5
    options: dict = field(default_factory=dict)
    progress: Optional[Callable[[float, str], None]] = None
    cancelled: Optional[Callable[[], bool]] = None

    def report(self, frac: float, msg: str = "") -> None:
        if self.progress:
            self.progress(max(0.0, min(1.0, float(frac))), msg)

    def is_cancelled(self) -> bool:
        return bool(self.cancelled and self.cancelled())


def cancelled_measurement(engine_id: str, req: Optional[MeasureRequest],
                          variant: str = "") -> "Measurement":
    """用户取消时的占位结果（不是错误，也不计入 ok）。"""
    from ..models import Measurement, iso_now

    return Measurement(
        engine=engine_id, variant=variant, mode="manual", status="no_measure",
        window=req.window if req else (0.0, 0.0),
        band=req.band if req else (0.0, 0.0),
        note="用户取消", created_at=iso_now(),
    )


class Engine(abc.ABC):
    """一个测量内核。

    子类只需声明元数据并实现 ``measure``；UI 与注册表按 ``id`` 取用。
    约定：``measure`` 返回 **list[Measurement]**（一个内核可能给出多行，如 MFAST 的
    多滤波器结果），且绝不抛异常——失败要返回 status="error" 的 Measurement。
    """

    id: str = ""
    name: str = ""
    version: str = ""
    kind: str = "测量内核"
    description: str = ""
    capabilities: tuple[str, ...] = ()   # manual_window / auto / surface / multi_row

    @classmethod
    def available(cls) -> tuple[bool, str]:
        """返回 (是否可用, 说明)。默认可用；子进程类内核应检查可执行文件。"""
        return True, ""

    def __init__(self, config: Optional[dict] = None) -> None:
        # 允许传 dict（脚本/测试）或 dataclass（AppConfig / EngineConfig，UI 传整个配置）
        if config is None:
            self.config = {}
        elif isinstance(config, dict):
            self.config = dict(config)
        else:
            import dataclasses
            self.config = dataclasses.asdict(config) if dataclasses.is_dataclass(config) else dict(vars(config))

    @abc.abstractmethod
    def measure(self, req: MeasureRequest) -> list[Measurement]:
        raise NotImplementedError


def error_measurement(engine_id: str, req: Optional[MeasureRequest], exc: BaseException,
                      variant: str = "") -> Measurement:
    from ..models import iso_now

    return Measurement(
        engine=engine_id, variant=variant, mode="manual", status="error",
        window=req.window if req else (0.0, 0.0),
        band=req.band if req else (0.0, 0.0),
        note=f"{type(exc).__name__}: {exc}", created_at=iso_now(),
    )
