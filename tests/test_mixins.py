"""v0.13 结构拆分（Phase A）的结构断言：main_window 由 6 个 mixin 组成。

只断言**结构**（拆分后仍是同一套方法、同样的行为入口），不测业务逻辑
（业务逻辑由 tests/test_gui.py、test_v07.py、test_annotate_gui.py 等覆盖）。
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from swsstudio.ui.main_window import MainWindow

ROOT = Path(__file__).resolve().parents[1]
MIXIN_DIR = ROOT / "swsstudio" / "ui" / "mixins"

MIXINS = {
    "records": "RecordsMixin",
    "measure": "MeasureMixin",
    "annotate": "AnnotateMixin",
    "queue": "QueueMixin",
    "settings": "SettingsMixin",
    "keys": "KeysMixin",
    "qc": "QcMixin",
}


def _class_methods(path: Path, cls: str) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            return [m.name for m in node.body if isinstance(m, ast.FunctionDef)]
    raise AssertionError(f"{path} 里没有类 {cls}")


def test_main_window_inherits_every_mixin():
    """MainWindow 必须同时继承 6 个 mixin（MRO 里都要在 QMainWindow 之前）。"""
    bases = {b.__name__ for b in MainWindow.__bases__}
    for cls in MIXINS.values():
        assert cls in bases, f"MainWindow 没有继承 {cls}"
    mro_names = [c.__name__ for c in MainWindow.__mro__]
    # 顺序不能变：records → measure → annotate → queue → settings → keys → qc
    order = [n for n in mro_names if n in set(MIXINS.values())]
    assert order == list(MIXINS.values())
    # QMainWindow 必须在所有 mixin 之后（MRO 里 mixin 优先）
    assert mro_names.index("QMainWindow") > mro_names.index("KeysMixin")


def test_every_mixin_method_is_reachable_on_main_window():
    """mixin 里的每个方法在 MainWindow 上都能取到（拼写/缩进错位会立刻暴露）。"""
    total = 0
    for mod, cls in MIXINS.items():
        names = _class_methods(MIXIN_DIR / f"{mod}.py", cls)
        assert names, f"{mod}.py 没有任何方法"
        for name in names:
            assert hasattr(MainWindow, name), f"MainWindow 缺 {cls}.{name}"
        total += len(names)
    assert total >= 90, f"mixin 方法总数异常少：{total}"


def test_mixin_modules_do_not_import_each_other():
    """mixin 之间不许互相 import（records↔measure↔annotate 循环风险）。"""
    for mod in MIXINS:
        src = (MIXIN_DIR / f"{mod}.py").read_text(encoding="utf-8")
        for other in MIXINS:
            assert f"from .{other} import" not in src, f"{mod}.py 里 import 了 {other}"
            assert f"from ..mixins.{other} import" not in src, f"{mod}.py 里 import 了 {other}"
        # 模块层也不许 import main_window（只有函数体内可以延迟 import）
        tree = ast.parse(src)
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("main_window"):
                raise AssertionError(f"{mod}.py 模块层 import 了 main_window（会循环）")


def test_importing_mixins_does_not_pull_main_window():
    """单独 import 各 mixin 不应把 main_window 拉进来（无循环依赖）。"""
    code = (
        "import sys\n"
        + "".join(f"import swsstudio.ui.mixins.{m}\n" for m in MIXINS)
        + "assert 'swsstudio.ui.main_window' not in sys.modules, sorted(sys.modules)\n"
        + "print('ok')\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT))
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout


@pytest.mark.parametrize("path,limit", [
    (ROOT / "swsstudio" / "ui" / "main_window.py", 900),
    *[(MIXIN_DIR / f"{m}.py", 700) for m in MIXINS],
])
def test_module_size_limits(path: Path, limit: int):
    """main_window ≤ 900 行、每个 mixin ≤ 700 行（lead 定的结构约束）。"""
    n = len(path.read_text(encoding="utf-8").splitlines())
    assert n <= limit, f"{path.name} 有 {n} 行，超过 {limit}"


def test_shared_constants_still_importable_from_main_window():
    """旧代码/测试从 swsstudio.ui.main_window 取 MODE_* 等常量 ⇒ 必须还在。"""
    import swsstudio.ui.main_window as mw

    assert mw.MODE_MEASURE == "measure"
    assert mw.MODE_ANNOTATE == "annotate"
    assert isinstance(mw.SHIFT_MOD, int) and isinstance(mw.CTRL_MOD, int)
    assert "nudge" in mw._ANNO_COALESCE_TAGS
