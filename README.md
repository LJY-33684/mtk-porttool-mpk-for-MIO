# MTK 移植工具 · MIO-KITCHEN 插件

把 MTK 低端机移植工具做成 MIO-KITCHEN 的 MPK 插件，只保留**移植**功能，不包含 LK 去警告和 OPPO 固件解密。支持 9 种移植方案，移植条目按主线中文显示，成品输出到 `tool.exe` 同级的 `out` 目录。

![插件界面](docs/screenshot.png)

## 功能

- 9 种 MTK 低端平台移植方案，方案条目与主线一致采用中文
- 支持底包 `BOOTIMG` / `ANDROID` / `RECOVERY`，移植源支持 `BEANSTALK` 等格式
- Qt 界面（MIO 5.x），卡片带主线 2.0 的液态玻璃鼠标跟随光感
- 标题栏「检查更新」：查插件仓库最新 Release，有新版本时跳转浏览器下载
- 插件自带 Windows / Linux `bin` 环境，不依赖系统里的 `magiskboot`、`make_ext4fs` 等工具
- Windows 下移植核心在插件自带的 embeddable Python 子进程中运行，避免 MIO 主线程 GIL / 重绘拖慢解包
- 日志批量刷新，完整移植过程可查看，完成后显示输出目录
- 成品统一输出到 `<MIO-KITCHEN>/out/<时间戳>/`，不写进插件安装目录

## 安装

1. 打开 MIO-KITCHEN，先打开或新建一个工程（未开工程时插件会提示 *Please set a project*）
2. 进入「插件管理」→「本地安装」，选择 `out/MTK移植工具-v<版本>.mpk`
3. 在插件列表找到「MTK 移植工具」，点「运行」

> MIO 插件管理器没有自动更新功能；可在插件标题栏点「检查更新」跳转浏览器下载新 MPK，再经 MIO「本地安装」重新安装。

## 使用

1. 选择底包 `BOOTIMG`、底包 `ANDROID`（或 `RECOVERY`）
2. 选择移植包，确认识别出的芯片/方案
3. 按需勾选移植条目，点「开始移植」
4. 完成后成品位于 `MIO-KITCHEN/out/<时间戳>/`，通常是 `boot.img`、`system.img`

## 构建

只需要 Python 3.10+ 标准库，不需要额外安装 PySide6：

```bash
python build_mpk.py            # 输出 out/MTK移植工具-v<版本>.mpk
python build_mpk.py --check    # 校验 out/ 里最新的 MPK
```

MPK 本质是一个 zip：

```
info        INI 元数据（[module] 段）
icon        256×256 PNG 图标
main.zip    插件资源包，安装时解压到 bin/module/mtk.porttool/
```

### 目录结构

```
info                  MPK 元数据
icon                  插件图标
build_mpk.py          打包 / 校验脚本
docs/screenshot.png   界面截图
plugin/
  main.py             插件入口（MIO 调用 main()）
  qt_ui.py            Qt 界面与移植工作线程
  glass_glow.py       液态玻璃鼠标跟随光感（移植自主线 2.0）
  configs.json        方案与条目配置
  porttool/           移植核心（与主线同步）
  runtime/            外置 Python 运行时与 runner
  bin/                Windows / Linux 工具链
```

`plugin/porttool/` 来自主仓库 [`mtk-garbage-porttool-master`](https://github.com/LJY-33684/mtk-garbage-porttool-master)，改核心逻辑时两边要保持同步。

## 说明

- 本仓库只做 MIO 插件封装与打包，版本号独立编号（在支线自己的号上递增，当前 2.0.0.001，不随主线版本号变动）；移植核心同步自主线 2.0.0.002
- 只包含移植功能；LK 去警告、OPPO 固件解密不在本插件范围内
- Windows 已在 MIO-KITCHEN 5.0.3 上验证；Linux 使用插件自带的 Linux `bin`

## 作者

- **LJY-33684**：MIO 插件封装、Qt 界面、打包与维护
- **ColdWindScholar**：MIO-KITCHEN 插件框架与上游工作
- **affggh**：MTK 移植核心与上游工作

## 致谢

- 插件框架：[MIO-KITCHEN-SOURCE](https://github.com/ColdWindScholar/MIO-KITCHEN-SOURCE)
- 移植核心：[mtk-garbage-porttool-master](https://github.com/LJY-33684/mtk-garbage-porttool-master)

## 许可

GPL-3.0，见 [LICENSE](LICENSE)。

刷写与移植有变砖风险，操作前请备份，并确认自己了解对应机型的救砖方式。
