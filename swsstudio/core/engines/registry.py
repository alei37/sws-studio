"""内核注册表：内置 + 外部插件（drop-in module）。

外部插件约定
------------
把 ``*.py`` 放到以下任一目录（不存在则忽略），模块内定义 ``ENGINES = [MyEngine, ...]``：

* ``$SWSSTUDIO_ENGINES_DIR``
* ``~/.config/swsstudio/engines/``
* 工作区下的 ``engines/``（便于随项目分发自定义内核）

启动时 ``discover_external()`` 会 import 这些目录里的模块并注册。
"""
from __future__ import annotations

import importlib.util
import logging
import os
import sys
from pathlib import Path

from .base import Engine

LOG = logging.getLogger(__name__)
_BUILTINS: dict[str, type[Engine]] = {}
_EXTERNAL: dict[str, type[Engine]] = {}


def register(cls: type[Engine]) -> type[Engine]:
    if not getattr(cls, "id", ""):
        raise ValueError(f"Engine 缺少 id: {cls}")
    _BUILTINS[cls.id] = cls
    return cls


def register_external(cls: type[Engine], source: str = "") -> None:
    if not getattr(cls, "id", ""):
        raise ValueError(f"外部 Engine 缺少 id: {cls}")
    _EXTERNAL[cls.id] = cls


def get_engine(engine_id: str, config: dict | None = None) -> Engine:
    cls = _BUILTINS.get(engine_id) or _EXTERNAL.get(engine_id)
    if cls is None:
        LOG.warning("未知内核: %s（可用: %s）", engine_id, sorted(all_ids()))
        return None
    return cls(config=config)


def all_ids() -> list[str]:
    return sorted({*_BUILTINS, *_EXTERNAL})


def engine_info(engine_id: str) -> dict:
    cls = _BUILTINS.get(engine_id) or _EXTERNAL.get(engine_id)
    if cls is None:
        return {}
    ok, why = cls.available()
    return dict(
        id=cls.id, name=cls.name, version=cls.version, kind=cls.kind,
        description=cls.description, capabilities=tuple(cls.capabilities),
        available=bool(ok), unavailable_reason=str(why),
        external=engine_id in _EXTERNAL,
    )


def all_engines() -> list[dict]:
    return [engine_info(i) for i in all_ids()]


def external_dirs() -> list[Path]:
    dirs: list[Path] = []
    env = os.environ.get("SWSSTUDIO_ENGINES_DIR")
    if env:
        dirs.extend(Path(p) for p in env.split(os.pathsep) if p)
    cfg = os.environ.get("SWSSTUDIO_CONFIG_DIR") or os.path.expanduser("~/.config/swsstudio")
    dirs.append(Path(cfg) / "engines")
    return dirs


def discover_external(extra_dirs: list[Path] | tuple[Path, ...] = ()) -> list[str]:
    """import 外部插件目录，返回已注册的 id 列表。"""
    loaded: list[str] = []
    for d in [*external_dirs(), *[Path(x) for x in extra_dirs]]:
        if not d.is_dir():
            continue
        for mod_path in sorted(d.glob("*.py")):
            if mod_path.name.startswith("_"):
                continue
            name = f"swsstudio_ext_{mod_path.stem}_{abs(hash(str(mod_path))) % 10000}"
            try:
                spec = importlib.util.spec_from_file_location(name, mod_path)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                assert spec.loader is not None
                spec.loader.exec_module(mod)
            except Exception:                    # noqa: BLE001  单个插件失败不影响主程序
                import logging

                logging.getLogger(__name__).exception("外部内核加载失败: %s", mod_path)
                continue
            for cls in getattr(mod, "ENGINES", []):
                try:
                    register_external(cls, str(mod_path))
                    loaded.append(cls.id)
                except Exception:                # noqa: BLE001
                    import logging

                    logging.getLogger(__name__).exception("外部内核注册失败: %s", cls)
    return loaded
