# 引路学长（mini-code）

运行在 Windows 桌面与终端中的编码与校园智能体。在图形界面或命令行中交办任务，它可自行阅读代码、编辑文件、执行命令、检索本地知识库与馆藏书目、调度子代理协作完成工作，并在动手前说明思路、关键改动请求确认。

- **当前版本**：`v0.9.189`
- **运行平台**：Windows 10 / 11（桌面 GUI、CLI 终端、只读网页版）
- **仓库地址**：<https://github.com/MOKO-TB/yinlu-xuezhang>

---

## 核心特性

### 1. 桌面端与交互体验
- **三栏双面板工作台**：纸面极简主题（深浅色一键切换），支持自由拖拽宽高、全局快捷键唤起（默认 `Ctrl+Alt+Y`）、命令面板（`Ctrl+Shift+P`）与快捷键速查（`Ctrl+/`）。
- **流畅流式对话**：支持 Markdown、代码高亮、离线 KaTeX 数学公式、Mermaid 流程图、流式过程中插话与撤回；思考过程与工具调用折叠展示，提供耗时与实测 token/s 指标。
- **多会话与侧边栏页面**：多会话后台并发运行不中断，支持按工作区分组、搜索、重命名、归档与分叉（Fork）；右侧底座内置任务监控、Git、文件浏览、子代理与侧聊（SideChat），底部配备独立 PowerShell 终端坞（`Ctrl+`` ）。
- **交互式产物预览与批注**：对话内直接安全预览 `.html` / `.svg`（可沙箱运行）及 `.docx` / `.pptx` / `.xlsx`（块级批注、对比与采纳备份），内置原生图表、表格与清单卡片并支持全屏放大。
- **系统集成与在线更新**：托盘常驻、WinRT 桌面提醒与点击直达、开机自启；自动检查 GitHub Release 并支持差异化增量更新（仅更新应用或文件级补丁）及 SHA-256 校验。

### 2. 编码与多智能体协同
- **81 个内置工具**：覆盖文件读写与原子统一补丁（`apply_patch`）、Shell / 后台标准输入交互（`bash_input`）、跨语言符号检索/引用/重命名/调用链/大纲、自动诊断与测试自愈（`diagnostics` / `test_runner`）、PDF 页级处理、网页与图片抓取、图表与 OCR 等。
- **计划与依赖调度**：任务计划自动落盘（`plans/plan.md`），支持 `depends_on` 依赖图、执行状态流转、验证快照闭环与流内核对单。
- **并行子代理**：支持通过 `task` 工具并发派发（并行上限 6 个），按场景分工并可配置分档模型：
  - **通用角色档**：`explore`（侦察）、`implement`（实现）、`review`（审查）、`audit`（对账）、`testaudit`（测试自检）
  - **领域路由档（`auto` 自动路由）**：`code`（代码）、`writing`（写作）、`data`（数据）、`english`（英语）、`campus`（校园办事）、`material`（文档材料）、`career`（就业求职）、`study`（备考复习）
- **MCP 生态双向互通**：支持 `stdio` / Streamable HTTP / HTTP+SSE 三种传输、OAuth 动态授权、预设模板及 `elicitation` 交互式表单；亦可通过 `--mcp-serve` 将校园只读工具暴露给外部客户端。
- **扩展与长期记忆**：兼容 `SKILL.md` 技能与第三方侧边栏扩展；支持工作区级与用户级两层长期记忆（含自动去重整理 Dream）及 `shadow-git` 整树快照回滚。

### 3. 校园本地能力
- **离线图书馆馆藏查询**：内置百万级 OPAC 书目 SQLite 全文检索（归一化书名与逐字索引，毫秒级响应）及楼层导览。
- **本地知识库与混合检索**：内置校园主题语料库（带来源网址与可信度分级），支持关键词 + 可选本地 ONNX/API 向量混合检索。
- **校园生活与辅助工具**：教务课表/成绩三步向导导入与绩点计算、空闲时段与走堂换楼预警、校历自动抓取与 `.ics` 日历导出、手绘校园地图与情绪日记。

### 4. 安全边界与沙箱
- **四档权限控制**：变更前确认（`confirm`）、自动编辑（`accept_edits`）、自动放行（`accept_all`）、完全访问（`full`）。
- **四层纵深防护**：工作区围栏与敏感目录（如 `.ssh`、`.git/hooks`、凭证目录）硬拒绝、灾难命令拦截、子进程环境变量密钥脱敏及可选 Windows AppContainer / Job Object 隔离、`net_policy` 出站网址策略。
- **密钥不进仓库**：API 密钥独立存储于本机 `~/.yinluxs/credentials.json` 或受控环境变量中，导出迁移包时自动清洗密钥。

---

## 快速开始

### 方式一：直接下载安装包 / 便携版（推荐）

前往 [GitHub Releases](https://github.com/MOKO-TB/yinlu-xuezhang/releases) 下载对应产物：

| 文件名 | 适用场景 |
|---|---|
| `引路学长-<版本>-setup.exe` | **Windows 安装包（推荐）**，免管理员权限安装，带桌面快捷方式与卸载器 |
| `引路学长-<版本>-appupdate.exe` | **仅应用更新包**，本机已安装过完整版（含馆藏库与浏览器内核）时使用，体积约 133 MB |
| `引路学长-<版本>-win64.zip` | **绿色便携版**，解压即用 |
| `引路学长-<版本>-single-file.exe` | **单文件版**，双击即运行（不含内置浏览器内核） |

### 方式二：源码运行

> 环境要求：Windows 10/11 + Python 3.12（推荐）

```bash
git clone https://github.com/MOKO-TB/yinlu-xuezhang.git
cd yinlu-xuezhang

py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# 首次如需自定义配置，可复制模板（校内内置模型如已注入则开箱可用）
copy config.example.json config.json

python gui_main.py    # 启动桌面图形界面
python main.py        # 启动终端 REPL
```

源码层如需接入其他 OpenAI 兼容模型（如 DeepSeek、智谱 GLM、Kimi、Qwen），可在图形界面「模型管理」中配置，或参考 `config.example.json`。

---

## 常用入口与命令

### 启动方式

```bash
python gui_main.py                               # 桌面 GUI
python main.py                                   # 终端交互式 REPL
python main.py "修复 pytest 报错"                # 单次任务执行
python main.py --workspace "D:\project"          # 指定工作区启动
python main.py --json "任务"                     # 无头模式（JSON 输出）
python main.py --output-format stream-json "任务" # 无头模式（NDJSON 事件流）
python main.py --mcp-serve                       # 作为 stdio MCP 服务端启动
python web_main.py                               # 只读网页版校园助手（默认 0.0.0.0:8480）
```

### 常用斜杠命令

CLI 命令（`Ctrl+C` 中断当前回合）：`/help` `/clear` `/model` `/history` `/resume` `/find` `/rename` `/archive` `/unarchive` `/fork` `/undo` `/compact` `/sandbox` `/permission` `/think` `/instructions` `/rewind` `/snapshots` `/restore` `/workspace` `/memory` `/remember` `/dream` `/skills` `/kb` `/plan` `/library` `/style` `/usage` `/browser` `/review` `/exit`。

---

## 项目结构

```text
mini-code/
├── gui_main.py          # 桌面 GUI 启动入口（pywebview）
├── main.py              # 终端 CLI 与无头模式入口
├── web_main.py          # 只读网页版入口
├── minicode/            # 核心引擎（Agent 循环、工具集、沙箱、会话、MCP、GUI 桥等）
│   └── tools/           # 81 个内置工具目录与并发策略
├── frontend/            # 免构建单页前端（HTML + 离线 KaTeX / Mermaid / marked / 地图）
├── skills/              # 内置 SKILL.md 技能目录
├── kb/                  # 本地知识库与校历数据
├── packaging/           # PyInstaller 与 Inno Setup 打包配置
├── scripts/             # 打包、文档/语法对账门禁、Release 发布与 E2E 测试脚本
├── tests/               # 自动化单元测试与契约回归套件
└── docs/                # 里程碑归档与各版本 Release Notes
```

---

## 开发、测试与打包

```bash
pip install -r requirements-dev.txt

# 日常快车道测试与静态检查
python -m ruff check .
python scripts/check_docs.py --collect
python scripts/check_frontend_js.py
python -m pytest -m "not slow" -q

# 全量测试（含慢速测试）
python -m pytest -q

# 打包 Windows 分发产物与补丁（输出至 dist/）
python scripts/build_exe.py
python scripts/check_frozen_version.py
```

---

## 相关文档

- [`CHANGELOG.md`](CHANGELOG.md) —— 由 `scripts/gen_changelog.py` 基于 Git 提交自动生成的版本索引
- [`SECURITY.md`](SECURITY.md) —— 权限档位、沙箱边界、本机数据外发清单与在线更新信任说明
- [`CONTRIBUTING.md`](CONTRIBUTING.md) —— 贡献流程、单一真相约定与提交前门禁指南
- [`HANDOFF.md`](HANDOFF.md) —— 开发交接文档、关键架构决策与踩坑记录（历史归档见 `docs/handoff/milestones.md`）

## License

[MIT](LICENSE)
