"""SWS Studio Web 后端（FastAPI）。

铁律与桌面版一致：本包只做 HTTP/JSON 与线程调度，**算法全部在 ``swsstudio.core``**；
不允许在这里重写物理/口径逻辑（唯一例外是把 core 的输出转 JSON）。
"""
