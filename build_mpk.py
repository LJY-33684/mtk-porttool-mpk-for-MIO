# -*- coding: utf-8 -*-
"""把 MTK 移植工具 plugin/ 打包成 MIO-KITCHEN 可安装的 MPK。

MPK 结构：
    info       INI 元数据（[module] 段）
    icon       插件图标（PNG）
    main.zip   资源包，解压到 MIO 的 bin/module/<identifier>/

用法：
    python build_mpk.py                  # 输出 out/MTK移植工具-v<版本>.mpk
    python build_mpk.py --out foo.mpk
    python build_mpk.py --check          # 只校验 out/ 下最新的 mpk
"""
from __future__ import annotations

import configparser
import json
import os
import re
import struct
import sys
import zipfile
from io import BytesIO, StringIO

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(ROOT, "out")
PLUGIN_DIR = os.path.join(ROOT, "plugin")
INFO_PATH = os.path.join(ROOT, "info")
ICON_PATH = os.path.join(ROOT, "icon")

REQUIRED_KEYS = ("identifier", "name", "version", "author", "describe", "resource")
SKIP_DIRS = {"__pycache__", ".git", "tmp", "base", "out"}
SKIP_SUFFIX = (".pyc", ".pyo", ".bak")


def load_info():
    cfg = configparser.ConfigParser(interpolation=None)
    with open(INFO_PATH, "r", encoding="utf-8") as f:
        cfg.read_file(f)
    if not cfg.has_section("module"):
        raise SystemExit("info 缺少 [module] 段")
    data = {k: v.strip() for k, v in cfg.items("module")}
    missing = [k for k in REQUIRED_KEYS if not data.get(k)]
    if missing:
        raise SystemExit("info 缺少字段：%s" % ", ".join(missing))
    if not data["resource"].lower().endswith(".zip"):
        raise SystemExit("resource 必须是一个 zip 文件名")
    return cfg, data


def check_plugin_layout():
    problems = []
    if not os.path.isfile(os.path.join(PLUGIN_DIR, "main.py")):
        problems.append("plugin/main.py 不存在")
    if not os.path.isfile(os.path.join(PLUGIN_DIR, "qt_ui.py")):
        problems.append("plugin/qt_ui.py 不存在")
    if not os.path.isfile(os.path.join(PLUGIN_DIR, "glass_glow.py")):
        problems.append("plugin/glass_glow.py 不存在")
    if not os.path.isfile(os.path.join(PLUGIN_DIR, "configs.json")):
        problems.append("plugin/configs.json 不存在")
    if not os.path.isdir(os.path.join(PLUGIN_DIR, "porttool")):
        problems.append("plugin/porttool/ 不存在")
    if not os.path.isfile(os.path.join(PLUGIN_DIR, "runtime", "runner.py")):
        problems.append("plugin/runtime/runner.py 不存在")
    if not os.path.isfile(os.path.join(PLUGIN_DIR, "runtime", "python", "python.exe")):
        problems.append("plugin/runtime/python/python.exe 不存在")
    # 移植核心依赖的 bin 环境必须随插件一起打包；只校验 magiskboot 不够，
    # 缺 make_ext4fs / simg2img / img2simg 时插件能打开但一开始移植就失败。
    for platform_dir, ext in (
        (("win", "x86_64"), ".exe"),
        (("linux", "x86_64"), ""),
        (("linux", "aarch64"), ""),
    ):
        for tool in ("magiskboot", "make_ext4fs", "simg2img", "img2simg"):
            rel = ("bin", *platform_dir, tool + ext)
            if not os.path.isfile(os.path.join(PLUGIN_DIR, *rel)):
                problems.append("缺少 %s" % "/".join(rel))
    for forbidden in ("LKPatch.py", "oppo_decrypt.py"):
        if os.path.exists(os.path.join(PLUGIN_DIR, "porttool", forbidden)):
            problems.append("不应包含 %s" % forbidden)
    # 版本号解耦：info 的 version 与 porttool/utils.py 的 tool_version 必须一致
    data = load_info()[1]
    try:
        utils_src = open(os.path.join(PLUGIN_DIR, "porttool", "utils.py"),
                         "r", encoding="utf-8").read()
        m = re.search(r"tool_version\s*=\s*['\"]([^'\"]+)['\"]", utils_src)
        if not m:
            problems.append("porttool/utils.py 未找到 tool_version")
        elif m.group(1) != data["version"]:
            problems.append("版本号不一致：info=%s，porttool/utils.py tool_version=%s"
                            % (data["version"], m.group(1)))
    except OSError as exc:
        problems.append("无法读取 porttool/utils.py：%s" % exc)
    cfg_path = os.path.join(PLUGIN_DIR, "configs.json")
    if os.path.isfile(cfg_path):
        data = json.loads(open(cfg_path, encoding="utf-8-sig").read())
        names = [k for k in data if k != "global_flags"]
        bad = [k for k in names if ("LK去警告" in k or "OPPO固件解密" in k)]
        if bad:
            problems.append("configs.json 仍含排除方案：%s" % ", ".join(bad))
        if len(names) != 9:
            problems.append("configs.json 方案数应为 9，实际 %d" % len(names))
    if problems:
        raise SystemExit("插件目录校验失败：\n - " + "\n - ".join(problems))


def build_resource_zip():
    check_plugin_layout()
    buf = BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for base, dirs, files in os.walk(PLUGIN_DIR):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                if name.endswith(SKIP_SUFFIX):
                    continue
                full = os.path.join(base, name)
                arc = os.path.relpath(full, PLUGIN_DIR).replace(os.sep, "/")
                z.write(full, arc)
                count += 1
    return buf.getvalue(), count


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def build(out_path=None):
    cfg, data = load_info()
    resource_name = data["resource"]
    resource_bytes, file_count = build_resource_zip()

    if not out_path:
        os.makedirs(OUT_DIR, exist_ok=True)
        out_path = os.path.join(OUT_DIR, "MTK移植工具-v%s.mpk" % data["version"])
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    info_buf = StringIO()
    cfg.write(info_buf)
    info_text = info_buf.getvalue()

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as mpk:
        mpk.writestr("info", info_text.encode("utf-8"))
        if os.path.isfile(ICON_PATH):
            mpk.write(ICON_PATH, "icon")
        else:
            print("警告：缺少 icon，MIO 会使用默认图标")
        mpk.writestr(resource_name, resource_bytes)

    size = os.path.getsize(out_path)
    print("MPK     : %s" % out_path)
    print("大小    : %.1f MB" % (size / 1024.0 / 1024.0))
    print("插件 ID : %s" % data["identifier"])
    print("版本    : %s" % data["version"])
    print("资源    : %s（%d 个文件，%.1f MB）"
          % (resource_name, file_count, len(resource_bytes) / 1024.0 / 1024.0))
    if os.path.isfile(ICON_PATH):
        wh = png_size(ICON_PATH)
        print("图标    : %s" % ("%dx%d PNG" % wh if wh else "不是有效的 PNG"))
    print("安装    : MIO-KITCHEN → 插件管理 → 本地安装，选择这个 mpk")
    return out_path


def check(mpk_path):
    if not os.path.isfile(mpk_path):
        raise SystemExit("找不到文件：%s" % mpk_path)
    problems = []
    with zipfile.ZipFile(mpk_path) as z:
        names = z.namelist()
        if "info" not in names:
            problems.append("缺少 info")
        else:
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.read_string(z.read("info").decode("utf-8"))
            ident = cfg.get("module", "identifier", fallback="")
            if not ident:
                problems.append("info 缺少 identifier")
            resource = cfg.get("module", "resource", fallback="")
            if resource not in names:
                problems.append("resource %r 不在包里" % resource)
            else:
                with zipfile.ZipFile(BytesIO(z.read(resource))) as inner:
                    inner_names = inner.namelist()
                    required = ["main.py", "qt_ui.py", "glass_glow.py", "configs.json",
                                "runtime/runner.py", "runtime/python/python.exe"]
                    for platform_dir, ext in ((("win", "x86_64"), ".exe"),
                                              (("linux", "x86_64"), ""),
                                              (("linux", "aarch64"), "")):
                        for tool in ("magiskboot", "make_ext4fs", "simg2img", "img2simg"):
                            required.append("bin/%s/%s/%s%s" % (*platform_dir, tool, ext))
                    for required_name in required:
                        if required_name not in inner_names:
                            problems.append("资源包缺少 %s" % required_name)
                    for forbidden in ("porttool/LKPatch.py", "porttool/oppo_decrypt.py"):
                        if forbidden in inner_names:
                            problems.append("资源包不应包含 %s" % forbidden)
                    print("资源包内：%d 个文件" % len(inner_names))
            print("插件 ID ：%s" % ident)
            print("名称    ：%s" % cfg.get("module", "name", fallback=""))
            print("版本    ：%s" % cfg.get("module", "version", fallback=""))
        if "icon" not in names:
            print("提示    ：没有 icon，安装后使用默认图标")
    if problems:
        print("校验失败：" + "；".join(problems))
        return 1
    print("校验通过：%s" % mpk_path)
    return 0


def main(argv):
    if "--check" in argv:
        target = argv[argv.index("--check") + 1] if argv.index("--check") + 1 < len(argv) else None
        if not target:
            candidates = []
            for folder in (OUT_DIR, ROOT):
                if os.path.isdir(folder):
                    candidates += [os.path.join(folder, f) for f in os.listdir(folder)
                                   if f.endswith(".mpk")]
            if not candidates:
                raise SystemExit("out/ 和源码目录里都没有 mpk 可校验")
            target = max(candidates, key=os.path.getmtime)
        return check(target)
    out = None
    if "--out" in argv:
        out = argv[argv.index("--out") + 1]
    build(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
