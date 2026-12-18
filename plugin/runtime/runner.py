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
CHUNK_PREFIX = "@@MTK_CHUNK@@"


class _ChunkLog:
    """把每次 write 的原始文本按块转发给宿主（每块一行 JSON）。

    宿主（qt_ui.py）据此复现主线 045 的日志语义：块开头的类别标记对整块所有行生效
    （多行输出如 traceback 整块归类）；print 的行结束符单独成块，可被丢弃，
    避免「全部」视图每条日志后多出空行。按行转发会丢掉这两点。
    """

    encoding = "utf-8"
    errors = "replace"

    def __init__(self, out):
        self._out = out

    def write(self, s):
        text = "" if s is None else str(s)
        # 空块也要成帧：print('') 的正文写是空串，主线靠它和行结束符区分「故意打印的空行」
        self._out.write(CHUNK_PREFIX + json.dumps(text, ensure_ascii=True) + "\n")
        return len(text)

    def flush(self):
        try:
            self._out.flush()
        except Exception:
            pass

    def isatty(self):
        return False

    def fileno(self):
        raise OSError("chunk log has no fileno")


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
            _ChunkLog(sys.stdout),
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
