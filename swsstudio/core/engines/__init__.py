"""内置内核注册（import 本包即完成注册）。"""
from .base import Engine, MeasureRequest, error_measurement  # noqa: F401
from .registry import (all_engines, all_ids, discover_external, engine_info,  # noqa: F401
                       get_engine, register)
from .ev_fast import FastEVEngine
from .mfast import MFASTEngine

register(FastEVEngine)
register(MFASTEngine)
