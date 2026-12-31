# Forma

[![Release](https://img.shields.io/github/v/release/shi-tou1234/cmchen-Forma?label=release)](https://github.com/shi-tou1234/cmchen-Forma/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Windows%20x64-blue)](https://github.com/shi-tou1234/cmchen-Forma/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

本地优先的 Windows 文件处理工作台。把图片、PDF 或办公文档拖进窗口，选好想要的结果，点保存即可：原件保留，重名自动编号，文件全程在本机处理，不上传、不联网识别。

Windows x64 · Python 3.13 · [查看当前版本](forma/__init__.py)

**[下载最新版](https://github.com/shi-tou1234/cmchen-Forma/releases/latest)** · [使用说明](docs/使用说明.md) · [格式矩阵](docs/格式矩阵.md)

## 目录

- [功能](#功能)
- [截图](#截图)
- [安装](#安装)
- [从源码运行](#从源码运行)
- [文档](#文档)
- [开发与测试](#开发与测试)
- [数据边界](#数据边界)
- [已知限制](#已知限制)
- [贡献](#贡献)
- [许可](#许可)

## 功能

| 模块 | 主要能力 |
|---|---|
| 文件转换 | 图片压缩与格式转换（PNG / JPG / WebP / AVIF / BMP / TIFF / GIF / ICO / HEIC / HEIF）、拼长图、合成 GIF、图片与 PDF 混合合并、文档转 PDF；支持批量拖入与按行选择 |
| 编辑图片 | 图层编辑、画笔 / 橡皮 / 文字 / 形状、裁剪与缩放、调色与滤镜、纯色背景去除、撤销重做、按住看原图对比、可继续编辑的 `.forma` 图层工程 |
| 整理 PDF | 双面扫描排序、按页 / 分组 / 书签拆分、保留书签、生成可搜索 PDF、缩略图拖动排序、旋转 / 删除 / 提取 / 裁剪页面、文字与图片水印、批注、查找高亮、手写签名、密码添加与移除、压缩、页面渲染为图片 |
| 转换文档 | Word / Excel / PowerPoint 及开放格式互转并导出 PDF；PDF 转可编辑 DOCX / TXT / Markdown / CSV，扫描页自动中英文 OCR，提取表格与内嵌图片 |
| 处理记录 | 查看进度、取消或重试任务、核对图片 / PDF / CSV / 文本成品、多选已完成任务一起打包；清空记录可撤销，不删除成品 |

格式按文件签名与容器识别，不只看扩展名；输出目录与重名策略统一，保存不会覆盖原件或已有成品。

## 截图

![Forma 首页](docs/images/main.png)

| 文件转换 | 编辑图片 |
|---|---|
| ![文件转换](docs/images/convert.png) | ![编辑图片](docs/images/editor.png) |

![整理 PDF](docs/images/pdf.png)

<details>
<summary>窄窗口布局</summary>

![窄窗口布局](docs/images/compact.png)

</details>

## 安装

从 [GitHub Releases](https://github.com/shi-tou1234/cmchen-Forma/releases/latest) 下载发行包，可对照 `SHA256SUMS.txt` 校验文件：

| 文件 | 说明 |
|---|---|
| `Forma-Setup-<版本>-x64.exe` | **推荐**。为当前用户安装完整版，创建桌面与开始菜单快捷方式，可在 Windows 设置中卸载；升级前需先退出并卸载旧版 |
| `Forma-Windows-x64.zip` | 免安装完整版，内置 LibreOffice。解压后运行 `Forma\Forma.exe`，请保留整个 Forma 文件夹 |
| `Forma-no-Office-x64.zip` | 精简便携版，不内置 LibreOffice；办公文档转换可使用本机 Microsoft Office 或 WPS，详见[格式矩阵](docs/格式矩阵.md) |

默认保存到系统「文档」下的 `Forma` 文件夹，可在设置中更改。程序与安装包未做数字签名，便携版建议解压到较短的本地路径。

## 从源码运行

需要 Windows x64 与 Python 3.13，在项目根目录执行：

```powershell
python -m venv .env
.\.env\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.env\Scripts\python.exe main.py
```

`requirements.txt` 为直接依赖，`requirements-dev.txt` 补充测试与打包工具，`requirements-lock.txt` 锁定已验证版本。HEIF 工具使用同一个解释器单独执行：

```powershell
.\.env\Scripts\python.exe heif_tool.py input.png output.heic --quality 88
```

## 文档

| 文档 | 内容 |
|---|---|
| [使用说明](docs/使用说明.md) | 各模块常见操作、预览与保存、隐私边界 |
| [格式矩阵](docs/格式矩阵.md) | 各输入类型的可输出格式、引擎与限制 |
| [设计与调研](docs/设计与调研.md) | 目标用户、竞品分析、技术选型、性能对照与路线 |
| [协作开发](docs/协作开发.md) | 开发规范、用户体验与动效准则、历史审查、兼容性回归和变更记录 |
| [构建](docs/构建.md) | 环境准备、本地引擎装配、测试、便携打包与安装程序 |
| [依赖与许可](docs/依赖与许可.md) | 第三方组件版本、上游链接、许可证与再分发注意事项 |

## 开发与测试

日常改动按影响范围选用例串行自检，例如：

```powershell
$env:PYTHONUTF8 = '1'
git diff --check
.\.env\Scripts\python.exe -m ruff check --select F,E9 forma tests tools
.\.env\Scripts\python.exe -m pytest --offscreen -q tests/test_source_changes.py -k explicit_reload
```

引擎装配、完整测试与打包流程见[构建](docs/构建.md)。`build/`、`dist*/`、`LibreOffice/`、虚拟环境与日志均为本地构建产物，已在 `.gitignore` 中排除。

## 数据边界

- 没有文件上传、远程识别、广告或模型下载接口；OCR 语言包与依赖在构建阶段准备。
- 任务在 Windows Job Object 中运行，内存上限 3 GiB、默认 300 秒；输入单件 512 MiB，单次成品总量 2 GiB。

## 已知限制

- 仅适配 Windows x64；程序与安装包未签名，目前不提供英文界面。安装程序只为当前用户安装，不改变文件关联。
- PDF 转 Word 会重新排版，公式、表格、手写和复杂版式需人工复核；裁剪后的 PDF 可能仍保留隐藏内容。
- RAW 只验证了合成 DNG 样本，真实机型支持取决于 LibRaw；不支持完整 Layer / 智能对象还原。
- 外部转换引擎、字体解析器和旧版二进制文档仍有风险，不建议打开来历不明的文件；高敏材料建议在断网设备上处理并保存到本机非同步目录。
- 预览用于核对当前页的可见改动，最终效果以成品为准。详细说明见[格式矩阵](docs/格式矩阵.md)与[使用说明](docs/使用说明.md)。

## 贡献

欢迎通过 [Issues](https://github.com/shi-tou1234/cmchen-Forma/issues) 反馈问题或提出建议；参与开发前请阅读[协作开发](docs/协作开发.md)中的自检、兼容性与文档同步要求。

## 许可

本项目自有代码采用 [MIT License](LICENSE)。

第三方组件遵循各自许可：PyMuPDF / MuPDF 为 AGPLv3（商业双许可），pillow-heif 的二进制轮子按 GPLv2 提供，LibreOffice 为 MPL 2.0，Qt / PySide6 采用 LGPLv3 / GPLv3。对外分发前请先核对[依赖与许可](docs/依赖与许可.md)中的源码提供、署名与可替换库义务。
