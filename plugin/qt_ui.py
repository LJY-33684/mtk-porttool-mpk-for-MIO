# -*- coding: utf-8 -*-
"""MTK 移植工具 —— MIO-KITCHEN Qt 界面

只做移植：方案选择、文件选择、flag 勾选、日志/进度。
不包含 LK 去警告、OPPO 固件解密。

界面基类沿用 MIO 内置插件的 MessageBoxBase，保证主题、遮罩和底部按钮区
与 MIO 5.x 的 Qt 版一致。卡片带主线 2.0 的液态玻璃鼠标跟随光感（glass_glow.py）。
"""
from __future__ import annotations

import atexit
import contextlib
import copy
import html
import json
import os
import platform
import queue
import re
import subprocess
import sys
import tempfile
import threading
import traceback
import urllib.request
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from qfluentwidgets import (
    BodyLabel,
    CheckBox,
    ComboBox,
    FluentIcon,
    IndeterminateProgressBar,
    LineEdit,
    MessageBoxBase,
    ProgressBar,
    PushButton,
    RadioButton,
    SubtitleLabel,
    TextBrowser,
    isDarkTheme,
)

from glass_glow import GlassCursorHalo
from porttool.configs import global_flags, support_chipset, support_chipset_portstep
from porttool.logtag import split_tag, strip_tags, tagline
from porttool.utils import portutils, tool_version

_IGNORED_FLAGS = {
    "recovery_only_mode",
    "kernel_only_mode",
    "lk_patch_mode",
    "oppo_decrypt_mode",
    "legacy345_mode",
}

# 移植条目 key -> 中文显示名，与主线工具保持一致；未收录的 key 回退显示原 key。
ITEM_LABEL = {
    "patch_binder_kernel": "内核 Binder 补丁（3.4.5 必开，Android7 epoll 等待项防崩）",
    "patch_module_order": "模块加载顺序重写（ccci→STP→WiFi/蓝牙/FM）",
    "selinux_disabled_cmdline": "cmdline SELinux 关闭（底包内核无 selinuxfs 时必开）",
    "replace_modules": "内核模块 lib/modules（底包，3.4.5 通常需开）",
    "legacy345_mode": "3.4.5 跨版本标志（GPU 强制底包+勿单关）",
    "replace_kernel": "替换内核 kernel",
    "replace_audiodriver": "音频驱动（底层引擎/功放）",
    "replace_audiohal": "音频HAL primary（设备外放/录音无声可优先尝试此条目）",
    "replace_audioconf": "音频配置/参数",
    "replace_bluetooth": "蓝牙 vendor 库",
    "replace_camera": "相机 HAL/库",
    "replace_camera_ext": "相机 HAL/库·扩展（lib64/vendor）",
    "replace_cameracustom": "相机校准库 libcameracustom.so（仅此一个库，偏绿/偏色可单独试）",
    "replace_firmware": "硬件固件 firmware",
    "replace_firmware_ext": "硬件固件 firmware·扩展（vendor 分区）",
    "replace_fstab": "fstab 挂载表",
    "align_fstab": "fstab 名称对齐（按 init.rc 挂载引用对齐挂载表文件名）",
    "replace_gps": "GPS HAL",
    "replace_gralloc": "显示合成 HAL（gralloc）",
    "replace_gralloc_ext": "显示合成 HAL（gralloc）·扩展（lib64/vendor/extra）",
    "replace_hwcomposer": "显示合成 HAL（hwcomposer）",
    "replace_hwcomposer_ext": "显示合成 HAL（hwcomposer）·扩展（lib64/vendor）",
    "replace_init": "init 启动脚本",
    "replace_libshowlogo": "开机画面 logo",
    "replace_libshowlogo_ext": "开机画面 logo·扩展（lib64/vendor）",
    "replace_malidriver": "GPU Mali 驱动",
    "replace_malidriver_ext": "GPU Mali 驱动·扩展（egl/vulkan/gpu_aux）",
    "replace_mddb": "mddb 传感器坐标",
    "replace_mddb_ext": "mddb 传感器坐标·扩展（vendor 分区）",
    "replace_mtk-kpd": "按键布局 mtk-kpd",
    "fix_volume_key": "音量键修复（Generic.kl key2/key4）",
    "replace_power": "电源 HAL",
    "replace_ril": "基带 RIL",
    "replace_ril_ext": "基带 RIL·扩展（vendor 部分）",
    "replace_sensors": "传感器 HAL",
    "replace_thermal": "温控配置 .tp（底包热表，防开机温控崩溃）",
    "replace_vibrator": "震动 HAL",
    "replace_wifi": "WiFi",
    "selinux_permissive": "SELinux 宽容模式",
    "enable_adb": "开启 ADB 调试",
    "auto_replace": "自动识别同平台硬件",
    "change_locale": "同步语言区域",
    "set_cn_servers": "国内网络/时间服务器",
    "change_model": "同步设备型号",
    "change_platform": "同步平台/芯片信息",
    "change_timezone": "同步时区",
    "fit_density": "同步屏幕 DPI / 旋转方向",
    "fix_storage": "存储修复·boot侧（收敛外置存储）",
    "fix_storage_system": "存储修复·system侧（仅当boot侧修复失效时可尝试）",
    "generate_script": "生成刷机脚本",
    "single_simcard": "单卡配置",
    "dual_simcard": "双卡配置",
    "use_custom_update-binary": "自定义 update-binary",
}

_PLUGIN_ROOT = Path(__file__).resolve().parent
_BACKEND_PYTHON = _PLUGIN_ROOT / "runtime" / "python" / "python.exe"
_BACKEND_RUNNER = _PLUGIN_ROOT / "runtime" / "runner.py"
_BACKEND_RESULT_PREFIX = "@@MTK_RESULT@@"
_BACKEND_CHUNK_PREFIX = "@@MTK_CHUNK@@"
_ACTIVE_BACKENDS = set()


def _mio_root():
    """MIO 安装根目录（tool.exe 所在目录）。

    插件标准安装路径是 <MIO>/bin/module/<identifier>/，向上三级即根目录；
    独立运行/开发时退回 sys.executable 或当前目录。
    """
    if _PLUGIN_ROOT.parent.name == "module" and _PLUGIN_ROOT.parent.parent.name == "bin":
        return _PLUGIN_ROOT.parent.parent.parent
    exe = Path(sys.executable).resolve()
    for name in ("tool.exe", "tool"):
        if (exe.parent / name).is_file():
            return exe.parent
    return Path(os.getcwd())


def _plugin_bin_dir():
    """返回当前平台对应的插件 bin 目录。"""
    if os.name == "nt":
        plat, arch, ext = "win", "x86_64", ".exe"
    else:
        plat = "linux"
        machine = platform.machine().lower()
        arch = "aarch64" if machine in ("aarch64", "arm64") else "x86_64"
        ext = ""
    return _PLUGIN_ROOT / "bin" / plat / arch, ext


def _missing_bin_tools():
    """检查移植核心依赖的 bin 工具，缺失时返回缺失项。"""
    bin_dir, ext = _plugin_bin_dir()
    missing = []
    for tool in ("magiskboot", "make_ext4fs", "simg2img", "img2simg"):
        if not (bin_dir / (tool + ext)).is_file():
            missing.append(tool + ext)
    return bin_dir, missing


def _terminate_backends():
    for proc in list(_ACTIVE_BACKENDS):
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass


atexit.register(_terminate_backends)


def _theme_colors():
    if isDarkTheme():
        return {
            "muted": "rgba(255,255,255,0.62)",
            "faint": "rgba(255,255,255,0.45)",
            "border": "rgba(255,255,255,0.12)",
            "log_bg": "rgba(255,255,255,0.06)",
            "log_bd": "rgba(255,255,255,0.10)",
            "log_fg": "#e6e6e6",
            "scroll_handle": "rgba(255,255,255,0.24)",
            "scroll_handle_hover": "rgba(255,255,255,0.38)",
        }
    return {
        "muted": "rgba(0,0,0,0.62)",
        "faint": "rgba(0,0,0,0.45)",
        "border": "rgba(0,0,0,0.12)",
        "log_bg": "rgba(0,0,0,0.03)",
        "log_bd": "rgba(0,0,0,0.10)",
        "log_fg": "#202020",
        "scroll_handle": "#c4d1e2",
        "scroll_handle_hover": "#a9bad0",
    }


# 插件自身的更新检测：只看本插件仓库（mtk-porttool-mpk-for-MIO）的 Release，不看主线仓库。
_UPDATE_SOURCES = (
    ("Gitee", "https://gitee.com/api/v5/repos/Q3368436451/mtk-porttool-mpk-for-MIO/releases/latest"),
    ("GitHub", "https://api.github.com/repos/LJY-33684/mtk-porttool-mpk-for-MIO/releases/latest"),
)


def _parse_version(value):
    """把 v2.0.0.001 这类版本串转成可比较的数字元组。"""
    return tuple(int(x) for x in re.findall(r"\d+", str(value or "")))


def _is_newer_version(remote, local):
    a, b = _parse_version(remote), _parse_version(local)
    if not a or not b:
        return False
    width = max(len(a), len(b))
    a = a + (0,) * (width - len(a))
    b = b + (0,) * (width - len(b))
    return a > b


def _pick_download_url(release):
    """从 Release 资产里挑出 .mpk 的下载地址（浏览器打开即开始下载）。"""
    assets = release.get("assets") or []
    for item in assets:
        name = str(item.get("name", "")).lower()
        url = item.get("browser_download_url") or ""
        if url and name.endswith(".mpk"):
            return url
    for item in assets:
        url = item.get("browser_download_url") or ""
        if url:
            return url
    return release.get("html_url") or ""


def _fetch_latest_release():
    """查询插件仓库最新 Release（Gitee 优先，失败回退 GitHub）。"""
    errors = []
    for source, url in _UPDATE_SOURCES:
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "MTK-PortTool-MIO", "Accept": "application/json"})
            with urllib.request.urlopen(request, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            if isinstance(data, dict) and data.get("tag_name"):
                return {
                    "source": source,
                    "tag": str(data.get("tag_name", "")),
                    "name": str(data.get("name", "") or ""),
                    "body": str(data.get("body", "") or ""),
                    "download_url": _pick_download_url(data),
                }
            errors.append("%s: 返回内容缺少 tag_name" % source)
        except Exception as exc:
            errors.append("%s: %s" % (source, exc))
    raise RuntimeError("；".join(errors) or "未获取到 Release 信息")


def _parse_backend_line(line):
    """解析外置后端的一行输出，返回 (类型, 载荷)。

    - ('result', dict)：后端结果行
    - ('chunk', str)：一次 write 的原始块（保留块边界，见 runner._ChunkLog）
    - ('line', str)：未成帧的普通输出（裸 print / traceback），按无标记处理
    """
    if line.startswith(_BACKEND_RESULT_PREFIX):
        try:
            return "result", json.loads(line[len(_BACKEND_RESULT_PREFIX):])
        except Exception:
            return "result", {"ok": False, "error": "后端结果解析失败"}
    if line.startswith(_BACKEND_CHUNK_PREFIX):
        payload = line[len(_BACKEND_CHUNK_PREFIX):]
        try:
            chunk = json.loads(payload)
        except Exception:
            chunk = payload
        return "chunk", chunk if isinstance(chunk, str) else str(chunk)
    return "line", line


class _LogStream:
    """工作线程只写队列，GUI 线程用 QTimer 取；避免任何跨线程 Qt 调用。

    队列里存的是**一次 write 的原始块**，不做按行切分：主线 045 的日志语义依赖块边界
    （块开头的类别标记对整块所有行生效；print 的行结束符单独成块，可被丢弃）。
    """

    encoding = "utf-8"
    errors = "replace"

    def __init__(self, log_queue):
        self._queue = log_queue
        self._lock = threading.Lock()

    def isatty(self):
        return False

    def fileno(self):
        raise OSError("LogStream has no fileno")

    def write(self, s):
        text = "" if s is None else str(s)
        with self._lock:
            self._queue.put(text)
        return len(text)

    def flush(self):
        pass


class _PortWorker(threading.Thread):
    """在守护线程里跑移植核心，完成事件走日志队列回 GUI。

    不用 QThread：MIO 退出/插件窗口被销毁时，运行中的 QThread 会在析构阶段
    触发 Qt 的 fatal（WER: Qt6Core.dll / 0xc0000409）。普通守护线程不持有
    Qt 对象，进程退出时由系统回收，不会再触发这类崩溃。
    """

    def __init__(self, items, base_boot, base_sys, port_source, source_type,
                 genimg, stream, log_queue, parent=None):
        super().__init__(name="MTKPortWorker", daemon=True)
        self.items = items
        self.base_boot = base_boot
        self.base_sys = base_sys
        self.port_source = port_source
        self.source_type = source_type
        self.genimg = genimg
        self.stream = stream
        self.log_queue = log_queue
        self.outdir = ""
        self._proc = None
        self._cancel = False

    def _backend_available(self):
        return (
            os.name == "nt"
            and _BACKEND_PYTHON.is_file()
            and _BACKEND_RUNNER.is_file()
        )

    def cancel(self):
        self._cancel = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    def _run_backend(self):
        cfg = {
            "workdir": os.getcwd(),
            "out_root": str(_mio_root() / "out"),
            "base_boot": self.base_boot,
            "base_sys": self.base_sys,
            "port_source": self.port_source,
            "source_type": self.source_type,
            "genimg": self.genimg,
            "items": self.items,
        }
        fd, cfg_path = tempfile.mkstemp(prefix="mtk_port_", suffix=".json")
        os.close(fd)
        proc = None
        try:
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False)
            env = os.environ.copy()
            for key in ("PYTHONHOME", "PYTHONPATH"):
                env.pop(key, None)
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            env["PYTHONUNBUFFERED"] = "1"
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = subprocess.Popen(
                [str(_BACKEND_PYTHON), "-u", str(_BACKEND_RUNNER), cfg_path],
                cwd=os.getcwd(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
                env=env,
            )
            self._proc = proc
            _ACTIVE_BACKENDS.add(proc)
            result = None
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                kind, payload = _parse_backend_line(line)
                if kind == "result":
                    result = payload
                    continue
                if kind == "chunk":
                    self.stream.write(payload)
                    continue
                if payload:
                    self.stream.write(payload + "\n")
            rc = proc.wait()
            if self._cancel:
                return False, "已取消"
            if result is None:
                return False, "外置后端未返回结果（退出码 %s）" % rc
            self.outdir = str(result.get("outdir", "") or "")
            return bool(result.get("ok")), str(result.get("error", "") or "")
        finally:
            if proc is not None:
                _ACTIVE_BACKENDS.discard(proc)
            self._proc = None
            try:
                os.unlink(cfg_path)
            except OSError:
                pass

    def _run_embedded(self):
        with contextlib.redirect_stdout(self.stream), contextlib.redirect_stderr(self.stream):
            pu = portutils(
                self.items,
                self.base_boot,
                self.base_sys,
                self.port_source,
                self.source_type,
                self.genimg,
                self.stream,
                out_root=str(_mio_root() / "out"),
            )
            self.outdir = str(pu.outdir)
            return bool(pu.start()), ""

    def run(self):
        ok = False
        err = ""
        try:
            # Windows 上优先用插件自带的 embeddable Python 跑外置后端。
            # MIO 主线程的 Qt 重绘会抢 GIL；核心留在主进程里时，ext4 解包会被拖到数分钟。
            if self._backend_available():
                try:
                    ok, err = self._run_backend()
                except OSError as exc:
                    self.stream.write("【提示】外置后端启动失败，回退内置模式：%s\n" % exc)
                    ok, err = self._run_embedded()
            else:
                ok, err = self._run_embedded()
        except Exception as exc:
            err = "%s: %s\n%s" % (type(exc).__name__, exc, traceback.format_exc())
        finally:
            try:
                self.stream.flush()
            except Exception:
                pass
            # 用队列里的完成事件通知 GUI，避免从工作线程发 Qt 信号/碰控件。
            self.log_queue.put(("done", ok, err))


class _FlagRow(QWidget):
    """移植条目行：复选框 + 可换行文字（长条目折行显示，不再被右侧裁断）。

    QLabel 对鼠标透明，点整行文字也能切换勾选。
    """

    def __init__(self, text: str, checked: bool = False, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.checkbox = CheckBox(self)
        self.checkbox.setChecked(bool(checked))
        self.checkbox.setFixedWidth(29)
        layout.addWidget(self.checkbox, 0, Qt.AlignmentFlag.AlignTop)
        self.label = BodyLabel(text, self)
        self.label.setWordWrap(True)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.label, 1)
        self.setToolTip(text)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.checkbox.isEnabled():
            self.checkbox.click()
        super().mouseReleaseEvent(event)


def _rounded_path(rect, radius):
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


class _GlassCard(QFrame):
    """圆角卡片：继承主线 2.0 的液态玻璃光感（鼠标跟随柔光 + 边框折射亮边）。"""

    def __init__(self, parent=None, intensity=0.95):
        super().__init__(parent)
        self._halo = GlassCursorHalo(self, intensity=intensity)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._halo.watch()

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        if rect.width() > 4 and rect.height() > 4:
            self._halo.paint(painter, _rounded_path(rect, 5.25))
        painter.end()


class PortToolDialog(MessageBoxBase):
    def __init__(self, parent=None):
        if parent is None:
            # MessageBoxBase 需要宿主窗口做遮罩定位；独立运行时自己造一个
            parent = QWidget()
            parent.resize(1100, 800)
            parent.show()
        super().__init__(parent)
        self._host = parent
        self._scheme = ""
        self._cfg = {}
        self._flag_boxes = {}
        self._flag_rows = {}
        self._worker = None
        self._stream = None
        self._log_queue = queue.Queue()
        self._log_timer = None
        self._last_outdir = ""
        # 日志历史与过滤（语义与主线 045 的 LogLabel 一致）
        self._log_records = []        # [(文本, 类别, 是否自带换行)]
        self._log_filter = None       # None=全部；'prop'/'warn'/'error'
        self._last_ended_nl = False   # 上一块是否已以换行结尾（用于丢弃 print 的行结束符）
        self._filter_boxes = {}
        self._filter_guard = False
        self._checking_update = False
        self._update_result = None
        self._update_timer = None

        self._colors = _theme_colors()
        self._build_ui()
        self._load_scheme(support_chipset[0])

        self.setWindowTitle("MTK 移植工具")
        self.widget.setMinimumSize(1000, 700)
        self.widget.resize(1080, 760)
        # MessageBoxBase 默认给 self.widget 挂 60px 的 QGraphicsDropShadowEffect。
        # 对话框一大（1080x760），宿主窗口（MIO 的 FluentWindow/Mica 背景）每次合成
        # 都会把整个 widget 先渲染成贴图再做 60px 高斯模糊，方案下拉展开动画会被
        # 拖到 15~30fps。MIO 自带的小对话框不受影响，是因为它们面积小。
        # 这里去掉这层阴影：对话框本来就压在遮罩上，视觉差异可以忽略。
        self.widget.setGraphicsEffect(None)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.viewLayout.setContentsMargins(20, 16, 20, 12)
        self.viewLayout.setSpacing(10)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.titleLabel = SubtitleLabel("MTK 低端机移植工具", self)
        title_row.addWidget(self.titleLabel)
        self.versionLabel = BodyLabel(f"{tool_version} MIO特供版", self)
        self.versionLabel.setStyleSheet("color: %s; font-size: 12px;" % self._colors["muted"])
        title_row.addWidget(self.versionLabel)
        title_row.addStretch(1)
        self.check_update_btn = PushButton(FluentIcon.SYNC, "检测新版", self)
        self.check_update_btn.clicked.connect(self._on_check_update)
        title_row.addWidget(self.check_update_btn)
        self.viewLayout.addLayout(title_row)
        self.hintLabel = BodyLabel(
            "仅移植功能 · 不包含 LK 去警告 / OPPO 固件解密 · 支持 Windows / Linux", self)
        self.hintLabel.setWordWrap(True)
        self.hintLabel.setStyleSheet("color: %s; font-size: 13px;" % self._colors["muted"])
        self.viewLayout.addWidget(self.hintLabel)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(BodyLabel("移植方案：", self))
        self.scheme_combo = ComboBox(self)
        self.scheme_combo.addItems(support_chipset)
        self.scheme_combo.currentTextChanged.connect(self._load_scheme)
        top.addWidget(self.scheme_combo, 1)

        top.addSpacing(12)
        top.addWidget(BodyLabel("输出：", self))
        self.radio_zip = RadioButton("zip 卡刷包", self)
        self.radio_img = RadioButton("img 镜像", self)
        self.radio_zip.setChecked(True)
        self.out_group = QButtonGroup(self)
        self.out_group.addButton(self.radio_zip)
        self.out_group.addButton(self.radio_img)
        top.addWidget(self.radio_zip)
        top.addWidget(self.radio_img)
        self.viewLayout.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(12)

        left_card, left_layout = self._card("文件选择")
        left_card.setFixedWidth(500)
        left_layout.setSpacing(6)

        self.base_boot_label = BodyLabel("底包 boot 镜像：", left_card)
        self.base_boot_edit = LineEdit(left_card)
        self.base_boot_edit.setPlaceholderText("选择底包的 boot.img")
        self.base_boot_btn = self._file_button(left_card)
        self.base_boot_btn.clicked.connect(
            lambda: self._browse(self.base_boot_edit, "选择底包 boot.img",
                                 "Image (*.img);;All Files (*)"))
        self.base_boot_row = self._file_row(left_card, self.base_boot_label,
                                            self.base_boot_edit, self.base_boot_btn)
        left_layout.addWidget(self.base_boot_row)

        self.base_system_label = BodyLabel("底包 system 镜像：", left_card)
        self.base_system_edit = LineEdit(left_card)
        self.base_system_edit.setPlaceholderText("选择底包的 system.img")
        self.base_system_btn = self._file_button(left_card)
        self.base_system_btn.clicked.connect(
            lambda: self._browse(self.base_system_edit, "选择底包 system.img",
                                 "Image (*.img);;All Files (*)"))
        self.base_system_row = self._file_row(left_card, self.base_system_label,
                                              self.base_system_edit, self.base_system_btn)
        left_layout.addWidget(self.base_system_row)

        self.source_type_label = BodyLabel("移植源类型：", left_card)
        self.source_type_combo = ComboBox(left_card)
        self.source_type_combo.addItems(["zip 卡刷包", "单独 img"])
        self.source_type_combo.currentTextChanged.connect(self._update_source_rows)
        self.source_type_row = QWidget(left_card)
        st_row = QHBoxLayout(self.source_type_row)
        st_row.setContentsMargins(0, 0, 0, 0)
        st_row.addWidget(self.source_type_label)
        st_row.addWidget(self.source_type_combo, 1)
        left_layout.addWidget(self.source_type_row)

        self.source_zip_label = BodyLabel("移植包：", left_card)
        self.source_zip_edit = LineEdit(left_card)
        self.source_zip_edit.setPlaceholderText("选择移植源 zip 卡刷包")
        self.source_zip_btn = self._file_button(left_card)
        self.source_zip_btn.clicked.connect(
            lambda: self._browse(self.source_zip_edit, "选择移植源 zip",
                                 "Zip (*.zip);;All Files (*)"))
        self.source_zip_row = self._file_row(left_card, self.source_zip_label,
                                             self.source_zip_edit, self.source_zip_btn)
        left_layout.addWidget(self.source_zip_row)

        self.source_boot_label = BodyLabel("移植源 boot 镜像：", left_card)
        self.source_boot_edit = LineEdit(left_card)
        self.source_boot_edit.setPlaceholderText("选择移植源的 boot.img")
        self.source_boot_btn = self._file_button(left_card)
        self.source_boot_btn.clicked.connect(
            lambda: self._browse(self.source_boot_edit, "选择移植源 boot.img",
                                 "Image (*.img);;All Files (*)"))
        self.source_boot_row = self._file_row(left_card, self.source_boot_label,
                                              self.source_boot_edit, self.source_boot_btn)
        left_layout.addWidget(self.source_boot_row)

        self.source_system_label = BodyLabel("移植源 system 镜像：", left_card)
        self.source_system_edit = LineEdit(left_card)
        self.source_system_edit.setPlaceholderText("选择移植源的 system.img")
        self.source_system_btn = self._file_button(left_card)
        self.source_system_btn.clicked.connect(
            lambda: self._browse(self.source_system_edit, "选择移植源 system.img",
                                 "Image (*.img);;All Files (*)"))
        self.source_system_row = self._file_row(left_card, self.source_system_label,
                                                self.source_system_edit, self.source_system_btn)
        left_layout.addWidget(self.source_system_row)

        self.magisk_check = CheckBox("修补 Magisk", left_card)
        left_layout.addWidget(self.magisk_check)
        self.magisk_panel = QWidget(left_card)
        mag = QGridLayout(self.magisk_panel)
        mag.setContentsMargins(20, 0, 0, 0)
        mag.setHorizontalSpacing(8)
        mag.addWidget(BodyLabel("目标架构：", self.magisk_panel), 0, 0)
        self.magisk_arch = ComboBox(self.magisk_panel)
        self.magisk_arch.addItems(["arm64", "arm", "x86", "x86_64"])
        mag.addWidget(self.magisk_arch, 0, 1)
        mag.addWidget(BodyLabel("Magisk APK：", self.magisk_panel), 1, 0)
        self.magisk_apk = LineEdit(self.magisk_panel)
        self.magisk_apk.setText("magisk.apk")
        mag.addWidget(self.magisk_apk, 1, 1)
        self.magisk_btn = self._file_button(self.magisk_panel)
        self.magisk_btn.clicked.connect(
            lambda: self._browse(self.magisk_apk, "选择 Magisk APK",
                                 "Android Package (*.apk);;All Files (*)"))
        mag.addWidget(self.magisk_btn, 1, 2)
        self.magisk_panel.setVisible(False)
        self.magisk_check.stateChanged.connect(
            lambda state: self.magisk_panel.setVisible(state == Qt.Checked.value))
        left_layout.addWidget(self.magisk_panel)
        left_layout.addStretch(1)
        body.addWidget(left_card, 0)

        right_card, right_layout = self._card("移植条目")
        self.flags_scroll = QScrollArea(right_card)
        self.flags_scroll.setWidgetResizable(True)
        self.flags_scroll.setFrameShape(QFrame.NoFrame)
        # QScrollArea 的 viewport 默认会带浅色 palette，深色主题下会变成白底白字；
        # 这里把 viewport 和内容 widget 都设为透明，让外层卡片背景透上来。
        # 滚动条换成细圆角滑块（默认样式带点阵纹理 + 上下箭头 + 右下角方块）。
        self.flags_scroll.setStyleSheet(
            "QScrollArea { border: none; background: transparent; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { background: transparent; width: 9px; margin: 2px 0 2px 0; }"
            "QScrollBar::handle:vertical { background: %s; border-radius: 4px; min-height: 28px; }"
            "QScrollBar::handle:vertical:hover { background: %s; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
            "QScrollBar:horizontal { background: transparent; height: 9px; margin: 0 2px; }"
            "QScrollBar::handle:horizontal { background: %s; border-radius: 4px; min-width: 28px; }"
            "QScrollBar::handle:horizontal:hover { background: %s; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }"
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }"
            % (self._colors["scroll_handle"], self._colors["scroll_handle_hover"],
               self._colors["scroll_handle"], self._colors["scroll_handle_hover"]))
        self.flags_scroll.viewport().setAutoFillBackground(False)
        self.flags_scroll.viewport().setStyleSheet("background: transparent;")
        self.flags_widget = QWidget()
        self.flags_widget.setAutoFillBackground(False)
        self.flags_widget.setStyleSheet("background: transparent;")
        self.flags_layout = QVBoxLayout(self.flags_widget)
        self.flags_layout.setContentsMargins(2, 2, 2, 8)
        self.flags_layout.setSpacing(4)
        self.flags_layout.addStretch(1)
        self.flags_scroll.setWidget(self.flags_widget)
        right_layout.addWidget(self.flags_scroll, 1)

        self.flags_separator = QFrame(right_card)
        self.flags_separator.setFrameShape(QFrame.HLine)
        self.flags_separator.setFixedHeight(1)
        self.flags_separator.setStyleSheet(
            "QFrame { background-color: %s; border: none; }" % self._colors["border"])
        right_layout.addWidget(self.flags_separator)

        global_label = BodyLabel("全局选项", right_card)
        global_label.setStyleSheet("font-weight: 600; color: %s;" % self._colors["muted"])
        right_layout.addWidget(global_label)
        self.fit_base_size = CheckBox("按底包镜像大小打包", right_card)
        self.fit_base_size.setChecked(bool(global_flags.get("fit_base_size", True)))
        self.ignore_size = CheckBox("忽略底包镜像大小限制", right_card)
        self.ignore_size.setChecked(bool(global_flags.get("ignore_sysimg_size_limit", False)))
        self.clean_base = CheckBox("完成后清理 base 缓存目录", right_card)
        right_layout.addWidget(self.fit_base_size)
        right_layout.addWidget(self.ignore_size)
        right_layout.addWidget(self.clean_base)
        body.addWidget(right_card, 1)

        self.viewLayout.addLayout(body, 4)

        log_wrap = QWidget(self)
        log_layout = QVBoxLayout(log_wrap)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.setSpacing(6)

        log_head = QHBoxLayout()
        log_title = BodyLabel("运行日志", log_wrap)
        log_title.setStyleSheet("color: %s; font-size: 12px;" % self._colors["muted"])
        log_head.addWidget(log_title)
        # 日志过滤（主线 045）：三个复选框互斥，全不勾=显示全部
        filter_label = BodyLabel("只看：", log_wrap)
        filter_label.setStyleSheet("color: %s; font-size: 12px;" % self._colors["muted"])
        log_head.addWidget(filter_label)
        for kind, name in (("prop", "设备属性"), ("warn", "警告"), ("error", "错误")):
            box = CheckBox(name, log_wrap)
            box.toggled.connect(lambda checked, k=kind: self._on_filter_toggled(k, checked))
            log_head.addWidget(box)
            self._filter_boxes[kind] = box
        log_head.addStretch(1)
        self.clear_log_btn = PushButton(FluentIcon.BROOM, "清空日志", log_wrap)
        self.clear_log_btn.clicked.connect(lambda: self._clear_log())
        log_head.addWidget(self.clear_log_btn)
        self.open_dir_btn = PushButton(FluentIcon.FOLDER, "打开输出目录", log_wrap)
        self.open_dir_btn.setEnabled(False)
        self.open_dir_btn.clicked.connect(self._open_output_dir)
        log_head.addWidget(self.open_dir_btn)
        log_layout.addLayout(log_head)

        self.log_view = TextBrowser(log_wrap)
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(120)
        self.log_view.document().setMaximumBlockCount(4000)
        self.log_view.setStyleSheet(
            "TextBrowser { background-color: %s; border: 1px solid %s; "
            "border-radius: 6px; padding: 6px; color: %s; }"
            % (self._colors["log_bg"], self._colors["log_bd"], self._colors["log_fg"]))
        log_layout.addWidget(self.log_view, 1)

        self.progress = ProgressBar(log_wrap)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        log_layout.addWidget(self.progress)
        self.busy = IndeterminateProgressBar(log_wrap, start=False)
        self.busy.setVisible(False)
        log_layout.addWidget(self.busy)
        self.run_state = BodyLabel("移植进行中，后台进程运行中…", log_wrap)
        self.run_state.setStyleSheet("color: %s; font-size: 13px;" % self._colors["muted"])
        self.run_state.setVisible(False)
        log_layout.addWidget(self.run_state)
        self.viewLayout.addWidget(log_wrap, 1)

        # 底部按钮区：沿用 MessageBoxBase 原生按钮，和 MIO 内置插件一致
        self.yesButton.setText("开始移植")
        self.yesButton.setIcon(FluentIcon.SEND)
        self.cancelButton.setText("关闭")
        try:
            self.yesButton.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.yesButton.clicked.connect(self._start)
        self.yesButton.setFixedWidth(130)
        self.cancelButton.setFixedWidth(96)

    def _card(self, title: str):
        card = _GlassCard(self)
        card.setObjectName("card")
        card.setStyleSheet(
            "#card { border: 1px solid %s; border-radius: 6px; background: transparent; }"
            % self._colors["border"])
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        head = BodyLabel(title, card)
        head.setStyleSheet("font-weight: 600; color: %s;" % self._colors["muted"])
        layout.addWidget(head)
        return card, layout

    def _file_button(self, parent) -> PushButton:
        return PushButton(FluentIcon.DOCUMENT, "选择", parent)

    @staticmethod
    def _file_row(parent, label: QLabel, edit: LineEdit, button: PushButton) -> QWidget:
        row = QWidget(parent)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        label.setFixedWidth(150)
        lay.addWidget(label)
        lay.addWidget(edit, 1)
        lay.addWidget(button)
        return row

    # -------------------------------------------------------------- scheme
    def _load_scheme(self, name: str):
        if name not in support_chipset_portstep:
            return
        self._scheme = name
        self._cfg = copy.deepcopy(support_chipset_portstep[name])
        flags = self._cfg.get("flags", {})
        recovery = bool(flags.get("recovery_only_mode"))
        kernel = bool(flags.get("kernel_only_mode"))

        self.base_system_row.setVisible(not recovery and not kernel)
        self.source_type_row.setVisible(not recovery)
        if recovery:
            self.base_boot_label.setText("底包 Recovery 镜像：")
            self.source_boot_label.setText("移植 Recovery 镜像：")
            self.source_type_combo.setCurrentText("单独 img")
            self.radio_img.setChecked(True)
            self.radio_zip.setEnabled(False)
        else:
            self.base_boot_label.setText("底包 boot 镜像：")
            self.source_boot_label.setText("移植源 boot 镜像：")
            self.radio_zip.setEnabled(True)
        if kernel:
            self.radio_img.setChecked(True)
            self.radio_zip.setEnabled(False)
        self._update_source_rows()

        self._flag_boxes.clear()
        self._flag_rows.clear()
        while self.flags_layout.count() > 1:
            item = self.flags_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        insert_at = 0
        for flag, default in flags.items():
            if flag in _IGNORED_FLAGS:
                continue
            row = _FlagRow(ITEM_LABEL.get(flag, flag), bool(default), self.flags_widget)
            self.flags_layout.insertWidget(insert_at, row)
            self._flag_boxes[flag] = row.checkbox
            self._flag_rows[flag] = row
            insert_at += 1

    def _update_source_rows(self, *_args):
        mode = self.source_type_combo.currentText()
        is_zip = mode.startswith("zip")
        flags = self._cfg.get("flags", {})
        recovery = bool(flags.get("recovery_only_mode"))
        kernel = bool(flags.get("kernel_only_mode"))
        self.source_zip_row.setVisible(is_zip and not recovery)
        self.source_boot_row.setVisible(not is_zip or recovery)
        self.source_system_row.setVisible((not is_zip) and (not recovery) and (not kernel))

    # -------------------------------------------------------------- files
    def _browse(self, edit: LineEdit, caption: str, file_filter: str):
        start = str(Path(edit.text()).parent) if edit.text() else os.getcwd()
        path, _ = QFileDialog.getOpenFileName(self, caption, start, file_filter)
        if path:
            edit.setText(path)

    def _validate(self):
        flags = self._cfg.get("flags", {})
        recovery = bool(flags.get("recovery_only_mode"))
        kernel = bool(flags.get("kernel_only_mode"))
        base_boot = self.base_boot_edit.text().strip()
        base_sys = self.base_system_edit.text().strip()
        is_zip = self.source_type_combo.currentText().startswith("zip")

        if not base_boot or not Path(base_boot).is_file():
            return None, "底包镜像未选择或不存在"
        if not recovery and not kernel:
            if not base_sys or not Path(base_sys).is_file():
                return None, "底包 system 镜像未选择或不存在"

        if recovery:
            port_source = self.source_boot_edit.text().strip()
            if not port_source or not Path(port_source).is_file():
                return None, "移植 Recovery 镜像未选择或不存在"
            source_type = "img"
        elif is_zip:
            port_source = self.source_zip_edit.text().strip()
            if not port_source or not Path(port_source).is_file():
                return None, "移植源 zip 未选择或不存在"
            source_type = "zip"
        else:
            port_boot = self.source_boot_edit.text().strip()
            if not port_boot or not Path(port_boot).is_file():
                return None, "移植源 boot.img 未选择或不存在"
            if kernel:
                port_source = (port_boot, "")
            else:
                port_sys = self.source_system_edit.text().strip()
                if not port_sys or not Path(port_sys).is_file():
                    return None, "移植源 system.img 未选择或不存在"
                port_source = (port_boot, port_sys)
            source_type = "img"

        if not recovery and not kernel and not is_zip and self.radio_zip.isChecked():
            return None, "输出 zip 卡刷包时只能使用 zip 格式的移植源"
        return (base_boot, "" if recovery else base_sys, port_source, source_type), ""

    # -------------------------------------------------------------- start
    def _start(self):
        if self._worker and self._worker.is_alive():
            return
        files, err = self._validate()
        if err:
            QMessageBox.warning(self, "参数不完整", err)
            return
        base_boot, base_sys, port_source, source_type = files

        bin_dir, missing = _missing_bin_tools()
        if missing:
            QMessageBox.warning(
                self,
                "缺少 bin 环境",
                "插件目录中缺少移植所需的 bin 工具：\n%s\n\n"
                "请确认 MPK 已完整解压到 MIO 的 bin/module 目录，"
                "或重新安装包含 bin 环境的版本。\n\n目录：%s"
                % ("\n".join(missing), bin_dir),
            )
            return

        items = copy.deepcopy(self._cfg)
        for flag, box in self._flag_boxes.items():
            items[flag] = box.isChecked()
        items["fit_base_size"] = self.fit_base_size.isChecked()
        items["ignore_sysimg_size_limit"] = self.ignore_size.isChecked()
        items["patch_magisk"] = self.magisk_check.isChecked()
        items["magisk_apk"] = self.magisk_apk.text().strip()
        items["target_arch"] = self.magisk_arch.currentText()
        items["clean_base_after"] = self.clean_base.isChecked()

        genimg = self.radio_img.isChecked()
        self._clear_log()
        self._append_log("【提示】开始执行移植流程...")
        self.yesButton.setEnabled(False)
        self.cancelButton.setEnabled(False)
        self.progress.setVisible(False)
        # 不在 MIO 可见窗口里跑 busy 动画：IndeterminateProgressBar 会持续触发
        # 整个 Acrylic 窗口重绘，主线程抢 GIL，外置后端也救不了 UI 卡顿。
        self.busy.stop()
        self.busy.setVisible(False)
        self.run_state.setVisible(True)

        self._stream = _LogStream(self._log_queue)
        self._log_timer = QTimer(self)
        self._log_timer.setInterval(50)
        self._log_timer.timeout.connect(self._drain_logs)
        self._log_timer.start()
        self._worker = _PortWorker(items, base_boot, base_sys, port_source,
                                   source_type, genimg, self._stream, self._log_queue)
        self._worker.start()

    def _drain_logs(self):
        # 每次只取一批，合并成一次 QTextBrowser.append。
        # 逐行 append 会让 2000+ 行日志触发 2000+ 次富文本布局，
        # 在 MIO 可见窗口下会明显拖慢移植线程。
        batch = []
        done = None
        for _ in range(500):
            try:
                item = self._log_queue.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, tuple) and len(item) == 3 and item[0] == "done":
                done = (bool(item[1]), str(item[2]))
                break
            batch.append(item)
        if batch:
            self._feed_chunks(batch)
        if done is not None:
            self._on_done(*done)

    @staticmethod
    def _split_records(chunk):
        """把一次 write 的文本拆成 [(文本, 类别, 是否自带换行)]，与主线 LogLabel 一致。

        chunk 开头的类别标记对整块所有行生效（多行输出如 traceback 整体归类）；
        标记在入库前剥离，用户永远看不到。空行不归类。
        """
        kind, clean = split_tag(chunk)
        out = []
        parts = clean.split("\n")
        for i, part in enumerate(parts):
            nl = i < len(parts) - 1
            if not part and not nl:
                continue  # chunk 以 \n 结尾时切出的末尾空片段
            out.append((part, kind if part.strip() else None, nl))
        return out

    def _feed_chunks(self, chunks):
        """按块入库并显示（主线 045 语义）。

        print() 会分两次 write（正文一次、行结束符一次）；正文自带换行时不再补换行，
        上一块已以换行结尾时丢弃单独的行结束符，避免「全部」视图每条日志后多出空行。
        """
        shown = []
        for raw in chunks:
            text = str(raw).replace("\x00", "")
            if text == "\n" and self._last_ended_nl:
                continue
            chunk = text if text.endswith("\n") else text + "\n"
            self._last_ended_nl = chunk.endswith("\n")
            for rec in self._split_records(chunk):
                self._log_records.append(rec)
                if self._log_filter is None or rec[1] == self._log_filter:
                    shown.append(rec)
        if len(self._log_records) > 20000:
            del self._log_records[:len(self._log_records) - 20000]
        if shown:
            self._render_records(shown)

    def _render_records(self, records):
        if not records:
            return
        parts = []
        for text, _kind, nl in records:
            text = strip_tags(text)
            # 防止子进程/异常输出里的孤立代理项进入 Qt 字符串（Qt 内部转 UTF-16 可能崩溃）。
            try:
                text.encode("utf-8")
            except UnicodeEncodeError:
                text = text.encode("utf-8", "replace").decode("utf-8")
            if len(text) > 20000:
                text = text[:20000] + " ...[已截断]"
            parts.append(html.escape(text) + ("<br>" if nl else ""))
        body = "".join(parts)
        if len(body) > 500000:
            body = body[-500000:]
        self.log_view.append(
            '<div style="color:%s;white-space:pre-wrap;">%s</div>'
            % (self._colors["log_fg"], body))
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _append_log(self, line: str):
        self._feed_chunks([line])

    def _clear_log(self):
        """清空日志显示与历史（队列里未处理的块不动，避免丢掉正在跑的输出）。"""
        self.log_view.clear()
        self._log_records.clear()
        self._last_ended_nl = False

    def _rerender_log(self):
        """按当前过滤条件重绘全部历史日志。"""
        self.log_view.clear()
        recs = [r for r in self._log_records
                if self._log_filter is None or r[1] == self._log_filter]
        if recs:
            self._render_records(recs)

    def _on_filter_toggled(self, kind, checked):
        """三个复选框互斥：勾任一项自动取消其余；全不勾=显示全部。"""
        if self._filter_guard:
            return
        self._filter_guard = True
        try:
            if checked:
                for k, box in self._filter_boxes.items():
                    if k != kind and box.isChecked():
                        box.setChecked(False)
                self._log_filter = kind
            else:
                if any(box.isChecked() for box in self._filter_boxes.values()):
                    return
                self._log_filter = None
            self._rerender_log()
        finally:
            self._filter_guard = False

    def _on_done(self, ok: bool, err: str):
        if self._log_timer:
            self._log_timer.stop()
            self._log_timer = None
        if self._stream:
            self._stream.flush()
        while not self._log_queue.empty():
            self._drain_logs()
        self.busy.stop()
        self.busy.setVisible(False)
        self.run_state.setVisible(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 1)
        self.progress.setValue(1 if ok else 0)
        self.yesButton.setEnabled(True)
        self.cancelButton.setEnabled(True)
        if err:
            self._append_log(tagline("error", "【异常】" + err))
        self._last_outdir = getattr(self._worker, "outdir", "") or ""
        self._worker = None
        if self._last_outdir:
            self.open_dir_btn.setEnabled(True)
            self._append_log("【输出目录】" + self._last_outdir)
        if ok:
            QMessageBox.information(self, "移植完成",
                                    "移植流程执行完毕。\n\n输出目录：\n"
                                    + (self._last_outdir or "见日志"))
        else:
            QMessageBox.warning(self, "移植失败",
                                "移植流程未完成，请查看日志。\n\n" + (err or ""))

    def _open_output_dir(self):
        if not self._last_outdir:
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._last_outdir))

    # ---------------------------------------------------------- 检测新版
    def _on_check_update(self):
        if self._checking_update:
            return
        self._checking_update = True
        self._update_result = None
        self.check_update_btn.setEnabled(False)
        self.check_update_btn.setText("检测中…")
        threading.Thread(target=self._check_update_worker, daemon=True).start()
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(100)
        self._update_timer.timeout.connect(self._poll_update_result)
        self._update_timer.start()

    def _check_update_worker(self):
        try:
            self._update_result = ("ok", _fetch_latest_release())
        except Exception as exc:
            self._update_result = ("err", str(exc))

    def _poll_update_result(self):
        result = self._update_result
        if result is None:
            return
        self._update_result = None
        if self._update_timer is not None:
            self._update_timer.stop()
            self._update_timer.deleteLater()
            self._update_timer = None
        self._checking_update = False
        self.check_update_btn.setEnabled(True)
        self.check_update_btn.setText("检测新版")
        kind, payload = result
        if kind != "ok":
            QMessageBox.warning(self, "检测新版", "检测失败，请检查网络后重试。\n\n%s" % payload)
            return
        tag = payload.get("tag", "")
        if not _is_newer_version(tag, tool_version):
            QMessageBox.information(self, "检测新版", "当前已是最新版本（%s）。" % tool_version)
            return
        notes = (payload.get("body") or "").strip()
        if len(notes) > 1500:
            notes = notes[:1500] + "\n…"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("发现新版本")
        box.setText("发现新版本 %s（当前 %s）" % (tag, tool_version))
        if notes:
            box.setInformativeText(notes)
        download_url = payload.get("download_url") or ""
        go_btn = box.addButton("前往浏览器下载", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("暂不更新", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is go_btn and download_url:
            QDesktopServices.openUrl(QUrl(download_url))

    def closeEvent(self, event):
        if self._worker and self._worker.is_alive():
            QMessageBox.information(self, "正在移植", "移植仍在进行，请等待完成后再关闭窗口。")
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self):
        # MessageBoxBase 的“关闭”按钮直接调用 reject()，不一定经过 closeEvent。
        if self._worker and self._worker.is_alive():
            QMessageBox.information(self, "正在移植", "移植仍在进行，请等待完成后再关闭窗口。")
            return
        super().reject()
