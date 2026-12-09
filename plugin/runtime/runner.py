# -*- coding: utf-8 -*-
"""MIO 插件外置移植后端。

由 qt_ui.py 用插件自带的 embeddable Python 启动，独立于 MIO 主进程运行，
避免 MIO 主线程的 Qt 重绘/GIL 争用拖慢 ext4 解包与打包。
"""
from __future__ import annotations

import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
PLUGIN_ROOT = os.path.dirname(HERE) if os.path.basename(HERE) == "runtime" else HERE
if PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, PLUGIN_ROOT)

RESULT_PREFIX = "@@MTK_RESULT@@"


def main():
    if len(sys.argv) < 2:
        print("missing config", file=sys.stderr)
        return 2
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        cfg = json.load(f)

    workdir = cfg.get("workdir") or PLUGIN_ROOT
    os.chdir(workdir)

    from porttool.utils import portutils

    pu = None
    try:
        port_source = cfg.get("port_source", ("", ""))
        if isinstance(port_source, list):
            port_source = tuple(port_source)
        pu = portutils(
            cfg["items"],
            cfg.get("base_boot", ""),
            cfg.get("base_sys", ""),
            port_source,
            cfg.get("source_type", "zip"),
            bool(cfg.get("genimg", False)),
            sys.stdout,
            out_root=cfg.get("out_root") or None,
        )
        ok = bool(pu.start())
        result = {"ok": ok, "outdir": str(getattr(pu, "outdir", ""))}
    except BaseException as exc:
        traceback.print_exc()
        result = {
            "ok": False,
            "outdir": str(getattr(pu, "outdir", "")) if pu is not None else "",
            "error": "%s: %s" % (type(exc).__name__, exc),
        }

    sys.stdout.flush()
    print(RESULT_PREFIX + json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
