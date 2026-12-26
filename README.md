# Forma

Forma 是一个本地优先的 Windows 文件处理工作台：把图片、PDF 或办公文档拖进窗口，选好想要的结果，点保存。原件保留，重名自动编号，文件全程在本机处理。

当前版本：**1.1**（Windows x64，Python 3.13）

![Forma 首页](docs/images/main.png)

## 能做什么

| 模块 | 能力 |
|---|---|
| 文件转换 | 图片压缩与格式转换（PNG / JPG / WebP / AVIF / BMP / TIFF / GIF / ICO / HEIC / HEIF）、拼长图、合成 GIF、合并 PDF、文档转 PDF；支持批量拖入，选中哪几行就只处理那几行 |
| 编辑图片 | 图层编辑、画笔 / 橡皮 / 文字 / 形状、裁剪与缩放、调色与滤镜、纯色背景去除、撤销重做、按住看原图对比 |
| 整理 PDF | 缩略图拖动排序、旋转 / 删除 / 提取页面、裁剪、文字与图片水印、批注、查找高亮、手写签名、密码添加与移除、压缩、页面渲染为图片 |
| 转换文档 | Word / Excel / PowerPoint 及其开放格式互转，导出 PDF；PDF 转可编辑 DOCX / TXT / Markdown / CSV，扫描页自动中英文 OCR，提取表格与内嵌图片 |
| 处理记录 | 查看进度、取消或重试任务；多选已完成任务一起打包；清空记录可撤销，不删除成品 |

界面采用深色 / 浅色主题，支持 `Ctrl + O` 选择文件、`Ctrl + 1` 至 `6` 切换页面、`Ctrl + Z / Y` 撤销重做、`Ctrl + S` 保存。

| 文件转换 | 编辑图片 |
|---|---|
| ![文件转换](docs/images/convert.png) | ![编辑图片](docs/images/editor.png) |

![整理 PDF](docs/images/pdf.png)

## 快速开始

### 使用发行包

发行包由构建脚本在本地生成，不随源码仓库提交。解压后打开 **Forma/Forma.exe** 即可，无需注册或安装服务。

- **完整版**（`Forma-Windows-x64.zip`）：内置 LibreOffice，可直接转换 Word、Excel、PowerPoint 等办公文档。
- **精简版**（`Forma-no-Office-x64.zip`）：不内置 LibreOffice，首次转换时自动寻找本机已安装的 LibreOffice；找不到时仅保留部分基础文档转换。

请保留整个 Forma 文件夹，不要只移动 exe，建议解压到较短的本地路径。默认保存到系统「文档」下的 Forma 文件夹，可在设置中更改。

### 从源码运行

需要 Windows x64 与 Python 3.13。在项目根目录执行：

```powershell
python -m venv .env
.\.env\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.env\Scripts\python.exe main.py
```

`requirements.txt` 是直接依赖，`requirements-dev.txt` 补充测试与打包工具，`requirements-lock.txt` 锁定本次验证的完整版本。运行源码时，HEIF 工具使用同一个解释器单独执行：

```powershell
.\.env\Scripts\python.exe heif_tool.py input.png output.heic --quality 88
```

### 数据边界

- 没有文件上传、远程识别、广告或模型下载接口；OCR 语言包与依赖在构建阶段准备。
- 任务在 Windows Job Object 中运行，内存上限 3 GiB、默认 300 秒；输入单件 512 MiB，单次成品总量 2 GiB。
- 外部转换引擎、字体解析器和旧版二进制文档仍有风险，不建议打开来历不明的文件；高敏材料建议在断网设备上处理并保存到本机非同步目录。

## 文档

| 文档 | 内容 |
|---|---|
| [使用说明](docs/使用说明.md) | 各模块常见操作、预览与保存、隐私边界 |
| [格式矩阵](docs/格式矩阵.md) | 各输入类型的可输出格式、引擎与限制 |
| [设计与调研](docs/设计与调研.md) | 目标用户、竞品分析、技术选型与路线 |
| [构建](docs/构建.md) | 环境准备、本地引擎装配、测试与便携打包 |
| [1.1 体验与验证](docs/1.1体验与验证.md) | 1.1 改动、验证范围与已知限制 |
| [依赖与许可](docs/依赖与许可.md) | 第三方组件版本、上游链接、许可证与再分发注意事项 |
| [1.0 测试报告](docs/archive/测试报告.md) | 初版实测范围与限制（归档） |

## 项目结构

```text
.
├── main.py                 # 程序入口（桌面工作台 / 任务工作进程）
├── forma/                  # 核心模块
│   ├── core.py             # 格式方向注册、文件签名与资源限制
│   ├── jobs.py             # 任务队列、临时目录、进程组、超时与防重名保存
│   ├── engine.py           # 工作进程入口，串行执行转换任务
│   ├── images.py           # 图片解码、编辑与编码
│   ├── pdf.py              # PDF 合并、渲染、文字与页面处理
│   ├── office.py           # 文档转换与 LibreOffice 调用
│   ├── editor.py           # 图层编辑与历史记录
│   ├── pdfview.py          # PDF 工作台与页面映射
│   ├── ui.py               # 六个页面与队列管理
│   └── widgets.py          # 主题与通用控件
├── heif_tool.py            # 可独立使用的 PNG <-> HEIF 命令行工具
├── build_app.py            # 用 PyInstaller 打包主程序
├── build_heif.py           # 打包独立 HEIF 工具
├── unpack_office.py        # 从官方 MSI 安全解包 LibreOffice
├── assemble.py             # 装配引擎、许可清单、源码包与发行压缩包
├── assets/                 # 自制图标与 OCR 语言数据
├── tests/                  # 引擎测试、界面测试与便携包检查
├── licenses/               # 第三方许可证文本
└── docs/                   # 使用、格式、构建与验证文档
```

## 开发与测试

```powershell
$env:PYTHONUTF8 = '1'
.\.env\Scripts\python.exe -m pytest -q -s
.\.env\Scripts\python.exe -m ruff check --select F,E9 forma tests
```

打包流程（需要先按[构建文档](docs/构建.md)准备 LibreOffice 与 HEIF 引擎）：

```powershell
.\.env\Scripts\python.exe build_heif.py build/addons
.\.env\Scripts\python.exe build_app.py dist-1.1
.\.env\Scripts\python.exe assemble.py engines dist-1.1
.\.env\Scripts\python.exe tests/check_bundle.py dist-1.1/Forma/Forma.exe
.\.env\Scripts\python.exe assemble.py archive dist-1.1
```

`assemble.py archive` 会在输出目录生成 `Forma-Windows-x64.zip`、`Forma-no-Office-x64.zip`、`Forma-source.zip` 与 `SHA256SUMS.txt`。`build/`、`dist*/`、`LibreOffice/`、虚拟环境与日志均为本地构建产物，已在 `.gitignore` 中排除。

## 已知限制

- PDF 转 Word 会重新排版，公式、表格、手写和复杂版式需人工复核；裁剪后的 PDF 可能仍保留隐藏内容。
- 仅适配 Windows x64 的便携包经过验证；程序未签名，无安装器，不提供英文界面。
- RAW 只验证了合成 DNG 样本，真实机型支持取决于 LibRaw；不支持完整 Layer / 智能对象还原。
- 预览只用于核对当前页的可见改动，最终效果以成品为准；保存图片会合并可见图层并移除编辑历史。
- 详细说明见[格式矩阵](docs/格式矩阵.md)与[使用说明](docs/使用说明.md)。

## 许可

本项目自有代码采用 [MIT License](LICENSE)。

第三方组件遵循各自许可：PyMuPDF / MuPDF 为 AGPLv3（商业双许可），pillow-heif 的二进制轮子按 GPLv2 提供，LibreOffice 为 MPL 2.0 等，Qt / PySide6 采用 LGPLv3 / GPLv3。对外分发前请先核对[依赖与许可](docs/依赖与许可.md)中的源码提供、署名与可替换库义务。
