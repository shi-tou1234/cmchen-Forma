# Forma

Forma 是一个本地优先的 Windows 文件处理工作台：把图片、PDF 或办公文档拖进窗口，选好想要的结果，点保存。原件保留，重名自动编号，文件全程在本机处理。

Windows x64 · Python 3.13 · [查看当前版本](forma/__init__.py)

![Forma 首页](docs/images/main.png)

## 能做什么

| 模块 | 能力 |
|---|---|
| 文件转换 | 图片压缩与格式转换（PNG / JPG / WebP / AVIF / BMP / TIFF / GIF / ICO / HEIC / HEIF）、拼长图、合成 GIF、图片与 PDF 混合合并、文档转 PDF。支持批量拖入，选中哪几行就只处理那几行 |
| 编辑图片 | 图层编辑、画笔 / 橡皮 / 文字 / 形状、裁剪与缩放、调色与滤镜、纯色背景去除、撤销重做、按住看原图对比、[保存图层工程后继续编辑](docs/使用说明.md#保存图层工程) |
| 整理 PDF | 双面扫描排序、分组拆分、按新页码保留书签、生成可搜索 PDF、缩略图拖动排序、旋转 / 删除 / 提取页面、裁剪、文字与图片水印、批注、查找高亮、手写签名、密码添加与移除、压缩、页面渲染为图片 |
| 转换文档 | Word / Excel / PowerPoint 及其开放格式互转，导出 PDF；PDF 转可编辑 DOCX / TXT / Markdown / CSV，扫描页自动中英文 OCR，提取表格与内嵌图片 |
| 处理记录 | 查看进度、取消或重试任务、[重读单张图片或连续核对多种格式的图片](docs/使用说明.md#核对一组图片)、查看拆分后的 PDF、翻页查找 PDF 文字、多选已完成任务一起打包。清空记录可撤销，不删除成品 |

界面采用深色 / 浅色主题，支持 `Ctrl + O` 选择文件、`Ctrl + 1` 至 `6` 切换页面、`Ctrl + Z / Y` 撤销重做、`Ctrl + S` 保存。

窗口较窄时，导航移到底部。可在「设置 → 更多设置与快捷键」中勾选「减少动态效果」。

[导入 CSV](docs/使用说明.md#把-csv-导入为-xlsx) 时，点「查看分列」核对列和编号。转成 XLSX 默认按文本保留前导零和日期原文。需要用金额做计算时，可选用 Calc 识别数字和日期。

把 XLSX 另存为 CSV 时，可[选择工作表](docs/使用说明.md#从-xlsx-选择工作表)或将全部可见工作表分别保存。点「查看数据」核对单个工作簿。保存后，在「处理记录」里[连续核对 CSV 成品](docs/使用说明.md#核对-csv-成品)，可在表格和原文间切换，无需启动办公套件。

从 PPTX [按页提取文字或 Markdown](docs/使用说明.md#从-pptx-提取文字)时，可在文件卡片里逐页核对文本框、组合形状和表格。演讲者备注和隐藏页默认跳过，需要时可分别勾选。

扫描仪生成的多页 TIFF 可以整份转成 PDF，也能按页导出带编号的 PNG。需要挑页、重排或把正反面交错配对时，点「整理 PDF 页面」。详见[多页 TIFF 扫描件](docs/使用说明.md#多页-tiff-扫描件)。

从文档提取文字后，在「处理记录」双击成品，按 `Ctrl + F` [查找全文](docs/使用说明.md#在文本中查找)。长文件可以分段查看，Markdown 和 HTML 显示原文。

批量操作前，可以在「格式与保存」预览重命名后的全部文件名，或试压第一张图片并拖动分隔线比较画质。整理 PDF 时支持输入 `1-5,8`，也可在缩略图上方的「更多」里选择奇数页、偶数页或同一来源的页面。

部分文件未能打开时，可以继续处理其余文件。点底部的「查看原因」[逐个核对未读入的文件](docs/使用说明.md#有文件未能打开时)。保存时遇到磁盘已满等问题，解决后可在「处理记录」重试。

把照片和 PDF 一起拖入「整理 PDF」，就能把照片插到两页之间。双面材料分两次扫描时，从「更多 → 双面扫描排序」核对配对。每张纸需要单独归档时，选「拆分 PDF」并设为每份 2 页。勾选「让扫描页可搜索（OCR）」可为没有文字的页面添加中英文文字层。详见[使用说明](docs/使用说明.md#pdf)。

处理带目录的手册时，可以在「整理 PDF」里[按一级书签拆分](docs/使用说明.md#按一级书签拆分)。勾选「保留 PDF 书签」可让书签跟随选页、重排和分份结果。保存后在[成品预览](docs/使用说明.md#核对-pdf)里按 `Ctrl + B` 选书签跳转。

| 文件转换 | 编辑图片 |
|---|---|
| ![文件转换](docs/images/convert.png) | ![编辑图片](docs/images/editor.png) |

![整理 PDF](docs/images/pdf.png)

<details>
<summary>查看窄窗口布局</summary>

![窄窗口布局](docs/images/compact.png)

</details>

## 快速开始

### 使用发行包

发行包由构建脚本在本地生成，不随源码仓库提交。GitHub Releases 同时提供安装程序和便携包。

- **安装版**（`Forma-Setup-<版本>-x64.exe`）：为当前用户安装完整版到 `%LOCALAPPDATA%\Programs\Forma`，创建桌面和开始菜单快捷方式，可在 Windows 设置中卸载。已有 Forma 时需先退出并卸载旧版。
- **完整便携版**（`Forma-Windows-x64.zip`）：内置 LibreOffice，可直接转换 Word、Excel、PowerPoint 等办公文档。解压后打开 **Forma/Forma.exe** 即可，无需注册或安装服务。
- **精简便携版**（`Forma-no-Office-x64.zip`）不内置 LibreOffice。可使用本机 Microsoft Office 或 WPS 的对应组件预览 DOCX、XLSX、PPTX 和导出 PDF。没有办公套件时仍能进行基础文字转换、XLSX 与 CSV 互转、PPTX 提取文字。详见[格式矩阵](docs/格式矩阵.md)。

使用便携包时请保留整个 Forma 文件夹，不要只移动 exe，建议解压到较短的本地路径。默认保存到系统「文档」下的 Forma 文件夹，可在设置中更改。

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
| [设计与调研](docs/设计与调研.md) | 目标用户、竞品分析、技术选型、性能对照与路线 |
| [协作开发](docs/协作开发.md) | 直接提交与自检、用户体验与动效规范、历史审查、兼容性回归和变更记录 |
| [构建](docs/构建.md) | 环境准备、本地引擎装配、测试、便携打包与安装程序 |
| [1.1 体验与验证](docs/archive/1.1/体验与验证.md) | 1.1 初版改动与验证记录（归档） |
| [依赖与许可](docs/依赖与许可.md) | 第三方组件版本、上游链接、许可证与再分发注意事项 |
| [1.0 验证记录](docs/archive/1.0/验证记录.md) | 初版实测范围与限制（归档） |

## 项目结构

```text
.
├── main.py                 # 程序入口（桌面工作台 / 任务工作进程）
├── forma/                  # 核心模块
│   ├── core.py             # 格式方向注册、文件签名与资源限制
│   ├── errors.py           # 文件和任务错误的中文提示
│   ├── sources.py          # 导入、预览与保存时核对文件是否变更
│   ├── imports.py          # 识别已变更和重复的文件，原位更新列表
│   ├── jobs.py             # 任务队列、临时目录、进程组、超时与防重名保存
│   ├── engine.py           # 工作进程入口，串行执行转换任务
│   ├── images.py           # 图片解码、编辑与编码
│   ├── pdf.py              # PDF 合并、渲染、文字与页面处理
│   ├── pdfbookmarks.py     # 按导出页码重建书签，提供成品预览目录
│   ├── office.py           # 文档转换与 LibreOffice 调用
│   ├── slides.py           # PPTX 正文、组合对象、表格和备注
│   ├── slideoptions.py     # 演讲者备注和隐藏页的提取范围
│   ├── slidepreview.py     # 按原稿页码核对即将提取的文字
│   ├── sheets.py           # 可见工作表、CSV 读写与取样
│   ├── sheetoptions.py     # 选择工作表和计算文件份数
│   ├── sheetpreview.py     # 文件卡片和 CSV 成品共用的只读表格
│   ├── csvpreview.py       # 多份 CSV 结果、原文与分隔符切换
│   ├── csvoptions.py       # CSV 导入分隔符和数字识别选项
│   ├── editor.py           # 图层编辑与历史记录
│   ├── project.py          # 图层工程格式、快照与像素校验
│   ├── projectoptions.py   # 工程保存面板与已保存状态
│   ├── pdfview.py          # PDF 工作台与页面映射
│   ├── duplex.py           # 双面扫描排序与配对预览
│   ├── pdfoptions.py       # 拆分份数预览与 OCR 选项
│   ├── pdfpreview.py       # 连续预览拆分成品、跨页查找与文字对照
│   ├── imagepreview.py     # 成品图片缩放、按序号与文件名切换
│   ├── textreader.py       # 文本分段与跨段查找
│   ├── textpreview.py      # 原文预览、段号跳转与行号提示
│   ├── resultpreview.py    # 成品按需读取、取消、文件变更检查、重读提示与底栏
│   ├── batch.py            # 批量重命名预览与压缩画质对比
│   ├── ui.py               # 六个页面与队列管理
│   ├── notice.py           # 页脚错误列表与阅读状态
│   ├── motion.py           # 页面切换与控件动效
│   └── widgets.py          # 主题、通用控件与预览读取调度
├── heif_tool.py            # 可独立使用的 PNG <-> HEIF 命令行工具
├── tools/                  # 构建与发行脚本
│   ├── build_app.py        # 生成多尺寸图标并打包主程序
│   ├── bundle_files.py     # 筛选源码、文档、应用资源和许可文件
│   ├── build_heif.py       # 打包独立 HEIF 工具
│   ├── build_setup.py      # 生成按当前用户安装的 NSIS 安装程序
│   ├── unpack_office.py    # 从官方 MSI 解包 LibreOffice
│   └── assemble.py         # 装配引擎、许可清单、源码包与发行压缩包
├── assets/                 # 自制图标与 OCR 语言数据
├── tests/                  # 引擎测试、界面测试与便携包检查
├── licenses/               # 第三方许可证文本
└── docs/                   # 使用、格式、构建文档；archive/<版本>/ 存放各版本归档
```

## 开发与测试

日常改动按[影响范围](docs/构建.md#日常自检)选用例，串行运行。下面以成品预览的文件替换与重读为例。

```powershell
$env:PYTHONUTF8 = '1'
git diff --check
.\.env\Scripts\python.exe -m ruff check --select F,E9 forma tests tools
.\.env\Scripts\python.exe -m pytest --offscreen -q tests/test_source_changes.py -k explicit_reload
```

在项目根目录按[构建文档](docs/构建.md)准备 LibreOffice 与 HEIF 引擎，再用新的输出目录打包。

```powershell
$out = "dist-$(Get-Date -Format yyyyMMdd-HHmmss)"
.\.env\Scripts\python.exe tools/build_app.py $out
.\.env\Scripts\python.exe tools/assemble.py engines $out
.\.env\Scripts\python.exe tests/check_bundle.py "$out/Forma/Forma.exe" --variant full
.\.env\Scripts\python.exe tools/assemble.py archive $out
.\.env\Scripts\python.exe tools/build_setup.py $out
```

前四条在输出目录生成 `Forma-Windows-x64.zip`、`Forma-no-Office-x64.zip`、`Forma-source.zip` 与 `SHA256SUMS.txt`。安装程序由 NSIS 3 的 `makensis` 编译，生成 `Forma-Setup-<版本>-x64.exe` 并把校验值补进 `SHA256SUMS.txt`；`makensis` 按 PATH、`MAKENSIS` 环境变量或 `--makensis` 参数的顺序查找。`build/`、`dist*/`、`LibreOffice/`、虚拟环境与日志均为本地构建产物，已在 `.gitignore` 中排除。

在 Git 工作区构建时，打包脚本从当前提交取得项目文件名，再读取工作区内容。归档前请核对工作区和[文件范围](docs/构建.md#打包输入)。

## 已知限制

- PDF 转 Word 会重新排版，公式、表格、手写和复杂版式需人工复核；裁剪后的 PDF 可能仍保留隐藏内容。
- 仅适配 Windows x64；程序与安装包未签名，不提供英文界面。安装程序只为当前用户安装，不改变文件关联。
- 原文件被替换后可再次拖入，点[更新列表](docs/使用说明.md#源文件有变动时)保留原位置。程序通过文件属性检查变动，未逐字节比较内容。
- RAW 只验证了合成 DNG 样本，真实机型支持取决于 LibRaw；不支持完整 Layer / 智能对象还原。
- 预览用于核对当前页的可见改动，最终效果以成品为准。编辑图片时，`Ctrl + S` 合并可见图层保存图片，`Ctrl + Shift + S` 另存可继续编辑的 `.forma` 工程。工程保留隐藏层和透明像素，分享前请检查每个图层。
- 详细说明见[格式矩阵](docs/格式矩阵.md)与[使用说明](docs/使用说明.md)。

## 许可

本项目自有代码采用 [MIT License](LICENSE)。

第三方组件遵循各自许可：PyMuPDF / MuPDF 为 AGPLv3（商业双许可），pillow-heif 的二进制轮子按 GPLv2 提供，LibreOffice 为 MPL 2.0 等，Qt / PySide6 采用 LGPLv3 / GPLv3。对外分发前请先核对[依赖与许可](docs/依赖与许可.md)中的源码提供、署名与可替换库义务。
