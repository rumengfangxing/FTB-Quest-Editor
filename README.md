# FTB Quests 任务书高保真可视化编辑器 (FTB Quest Visualizer & Editor)

[![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Minecraft: 1.16 - 1.20+](https://img.shields.io/badge/Minecraft-1.16--1.20%2B-orange.svg)](https://www.curseforge.com/minecraft/mc-mods/ftb-quests-forge)
[![FTB Quests Universal](https://img.shields.io/badge/FTB%20Quests-Universal%20Adapter-brightgreen.svg)]()

> **专为 Minecraft 整合包作者与模组魔改者打造的跨平台任务书编辑与可视化工具**  
> **无需启动游戏客户端**，直接从整合包客户端 Jar、`mods/*.jar`、`kubejs/assets/` 及资源包中全自动扫描并反解材质与 3D 等轴测模型，实现高保真浏览器端交互、精准依赖关系连线、告别“脑溢血”的**一键对齐与网格吸附套件**、**全包奖励表奖池管理**，以及**内嵌全量游戏材质的单文件离线 HTML 导出**。

---

## 🌟 核心特性 (Features)

### 1. 🌐 通用自适应引擎 (Universal & Adaptive)
- **通吃任何陌生整合包**：无需硬编码任何模组列表或别名。无论是 Forge、Fabric 还是 NeoForge，无论是 1.16、1.18、1.19 还是 1.20+（如实测包含 47 章节、1287 个任务的超大型整合包《愚者》），只需指定整合包根目录，即可在 0.1 秒内精准识别。
- **多途径极速唤醒**：
  - 支持直接将整合包文件夹**拖拽**至 `启动任务书编辑器.bat` 启动。
  - 支持命令行参数 `--pack "D:\.minecraft\versions\MyPack"`。
  - 网页界面右上角提供「📂 切换整合包」弹窗，支持在浏览器中随时热切换不同整合包，且自动记忆最后一次打开的包路径。

### 2. 🎨 真机材质与 3D 模型光栅化引擎（无需启动游戏）
- **零客户端启动依赖**：全自动扫描客户端 Jar、`mods/*.jar`、`resourcepacks/` 与 `kubejs/assets/`。
- **原版 3D 等轴测方块立方体光栅化 (3D Isometric Cube Rendering)**：精确复刻 Minecraft 原版 GUI 30度等轴投影几何，支持自动识别方块模型（Parent 为 `block/cube`、`orientable`、`cube_all`、`cube_column`、`cube_bottom_top`、`block/block` 或带 `elements`），提取顶（Top 100% 光照）、前（Front 80% 光照）、侧（Side 60% 光照）三面纹理并向量光栅化为真实 3D 立方体！原生支持熔炉、高炉、工作台、木桶、箱子、机械动力齿轮箱、溜槽等！
- **FTB 原版形状边框与底图**：直接提取 FTB Quests 原版材质，呈现 `circle`、`square`、`hexagon`、`diamond`、`rsquare`、`gear` 等形状的真实金属/雕花质感与角标。
- **链式模型与成就反解**：支持各类复杂模组（Create 机械动力、Spore 模组、Goety、Botania 植物魔法、Applied Energistics 2 应用能源等）的 2D/3D 方块与物品模型纹理树追溯，以及根据 Advancement 成就反解 display 物品图标。
- **多帧竖版动图精准切片提取与平滑播放**：自动识别 Minecraft 垂直条带动图（Sprite Sheet），截取标准首帧并支持 CSS 动态帧平滑循环播放，杜绝拉伸变形。
- **全景生物图鉴与章节立绘大图**：完美重现章节中配置的 `images: [...]` 装饰大图（支持坐标、缩放与旋转角度）。
- **按包 Hash 隔离的高速磁盘缓存**：在 `.cache/textures/` 自动缓存，首度提取后瞬时微秒级加载，且多整合包之间互不污染。

### 3. 🎯 告别“脑溢血”的专业排版对齐套件 (Alignment Suite)
- **多选与框选**：鼠标左键框选区域节点，或按住 `Shift` / `Ctrl` 点选多个任务。
- **一键六向对齐**：左对齐、右对齐、顶对齐、底对齐、水平居中对齐、垂直居中对齐。
- **均匀分布**：一键水平等距排开、垂直等距排开。
- **智能网格磁吸**：自由切换 `0.5d`（FTB 原版规范默认）、`1.0d`（粗网格）、`0.25d`（精细网格）与自由无吸附。

### 4. 🎁 奖励表与全包奖池管理器 (Reward Tables Full Replication)
- **双向 ID 秒级互查**：支持 FTB Quests 任务引用的 `table_id: 1739313601983776999L`（有符号 64 位十进制）与文件十六进制名（`18234881773f88e7.snbt`）自动双向索引。
- **独立管理控制面板**：直观查看各奖励表总权重、抽取次数、掉落物列表，并自动计算各物品精准掉落概率百分比（%）。
- **奖池联动与编辑**：任务详情弹窗中遇到 `choice`、`random`、`loot` 类型的奖励时，自动识别对应奖励表，提供「🔍 查看奖池」直达按钮，支持实时修改权重与增删物品。

### 5. 📦 独立离线单文件 HTML & 超清 PNG 导出
- **单文件离线 HTML**：将全量任务数据与提取的真实游戏贴图、3D 模型直接内嵌为 Base64 单文件 HTML（保存至 `exports/quest_preview.html`）。无需安装 Python 或任何环境，双击即可在任何电脑浏览器中离线打开交互浏览与分享给测试人员。
- **超清 PNG 章节图片导出**：使用内置渲染器以原生像素重绘整个章节树，导出带有高质感背景与贝塞尔连线的大图。

### 6. 🔒 严格确定性脚本，零胡乱打标 (Zero Heuristics)
- **忠于原生配置**：直接读取整合包原生的 `chapter_groups.snbt` 分组配置，绝不使用 AI 进行盲目猜测或乱打标签，确保 100% 还原整合包作者的设计初衷。
- **双向无损保留**：基于 FTB 原生 SNBT 解析引擎，严格保留 `0.0d`、`1739313601983776999L`、`1b` 等类型后缀。写回保存时自动创建时间戳 `.bak` 备份文件，确保配置万无一失。

---

## 🚀 快速上手 (Quick Start)

### 环境要求
- **Python 3.8+**（推荐 Python 3.10 / 3.11 / 3.12）
- **核心依赖**：基础 Web 交互仅需 Python 标准库（**零额外 pip 依赖**）；若需导出超清 PNG 章节图，只需可选安装 `Pillow`：
  ```bash
  pip install Pillow
  ```

---

### 运行方式

#### 方式一：Windows 拖拽一键运行（最推荐）
直接将你的**整合包文件夹**（如 `.minecraft/versions/整合包名称` 或整合包根目录）直接拖拽到 **`启动任务书编辑器.bat`** 图标上！  
脚本会自动识别并启动浏览器编辑器。

#### 方式二：命令行指定整合包启动
```bash
# 启动 Web 编辑器并自动打开浏览器 (默认端口 8520)
python server.py --pack "D:\Minecraft\.minecraft\versions\MyModpack"

# 指定自定义端口启动
python server.py --pack "D:\Minecraft\.minecraft\versions\MyModpack" --port 8888
```

#### 方式三：直接导出离线单文件 HTML 预览
```bash
# 一键提取全包材质并生成离线单文件 HTML (保存至 exports/quest_preview.html)
python server.py --pack "D:\Minecraft\.minecraft\versions\MyModpack" --export
```

---

## 🛠️ CLI 命令行工具 (FTB Quests CLI)

项目提供 `ftb_quest_tool.py`，供开发者与 CI/CD 自动化调用：

```bash
# 1. 查看全包章节结构与原生分组列表
python ftb_quest_tool.py --pack <路径> list

# 2. 全包任务完整性诊断（秒级排查断链依赖与坐标重叠）
python ftb_quest_tool.py --pack <路径> check

# 3. 奖励表查询（支持 16进制文件名 或 64位有符号十进制 ID）
python ftb_quest_tool.py --pack <路径> rewards
python ftb_quest_tool.py --pack <路径> rewards 0c7353528f3d553a
python ftb_quest_tool.py --pack <路径> rewards 1739313601983776999

# 4. 测试特定物品材质解析与 3D 方块反解
python ftb_quest_tool.py --pack <路径> textures minecraft:furnace
python ftb_quest_tool.py --pack <路径> textures create:gearbox

# 5. 导出指定章节的高清渲染图片 (PNG 格式)
python ftb_quest_tool.py --pack <路径> export-image <章节ID> --open
python ftb_quest_tool.py --pack <路径> export-image all  # 一键批量导出全包所有章节高清图

# 6. 程序化对齐任务坐标（支持 left, right, top, bottom, center_x, center_y, snap_grid 等）
python ftb_quest_tool.py --pack <路径> align <章节ID> left --quests 178E3EB62F91B671 27F2997C6E527D66
```

---

## 📂 仓库结构说明 (Project Structure)

```text
FTB-Quest-Editor/
├── snbt.py               # FTB 原生 SNBT 读写解析与序列化引擎 (保留 0.0d, L, b 类型标记)
├── quest_manager.py      # 任务数据聚合管理、对齐运算、完整性诊断引擎
├── addon_data.py         # 附属模组数据通用发现层 (字段级 + 目录级，不认识任何具体模组)
├── test_addon_data.py    # addon_data 回归测试 (31 项断言，纯临时目录，不碰真实整合包)
├── texture_extractor.py  # 整合包真实贴图与 3D 等轴测方块模型提取引擎 (多源扫描与按包隔离缓存)
├── chapter_renderer.py   # 章节离线高清渲染与 PNG 导出引擎 (Pillow 重绘、多帧动图首帧提取)
├── server.py             # 本地 HTTP 服务、动态热切换整合包 API、离线 HTML 打包器
├── ftb_quest_tool.py     # 开发者与 CI 专用命令行工具
├── 启动任务书编辑器.bat    # Windows 极速双击与拖拽启动脚本
├── .gitignore            # Git 忽略配置 (保持仓库整洁，自动忽略缓存与导出文件)
├── LICENSE               # MIT 开源许可证
├── exports/              # 专属导出文件目录 (自动存放 HTML 预览文件与导出的高清图)
├── .cache/               # 整合包贴图与索引高速磁盘缓存目录 (按整合包 Hash 隔离)
└── web/
    └── index.html        # 高保真可视化前端 (Canvas 画布、FTB 原版真实边框、对齐工具条、切换整合包弹窗)
```

---

## 📄 开源许可证 (License)

本项目基于 [MIT License](LICENSE) 开源，欢迎自由用于各类整合包制作、魔改发布与二次开发！

---

## 🧩 附属模组数据（通用，不认识任何具体附属）

FTB Quests 生态里附属模组众多（Quest Enhance、Quest Clusters、Various Titles…），
它们的任务书数据形态**只有两种**。`addon_data.py` 对两种都做**结构发现**：

| 形态 | 例子 | 发现方式 |
|---|---|---|
| 往章节 / `data.snbt` 塞自定义顶层字段 | `quest_enhance_decorative_lines` | 用「FTB Quests 原生字段白名单」做**差集** |
| 在 `config/ftbquests/quests/` 下开自己子目录 | `quest_clusters/editor/book.snbt` | 认**非标准子目录** |

关键点：**代码里没有"我认识哪些模组"的名单**。新附属出现时零改动即可被发现。

### 三条设计约束

1. **只读**。附属数据格式归各附属所有，本工具**不写回、不生成 .bak**。
   回归测试里有一条断言专门守着它：附属文件必须**逐字节未改动**。
2. **不猜前缀归属**。字段名里没有可靠分隔符界定 modid（`quest_enhance` 自带下划线，
   按首段切会变成 `quest`；按末段切会把同模组字段拆散）。所以只认证据：
   **≥2 个字段共享某前缀才成组**，孤立的归入 `_other`。宁可少分组，也不混淆。
3. **坏文件不炸**。宽容解析器会把畸形文件"解析"成无意义结构，
   所以有 `_looks_like_snbt()` 做结构前置校验（首字符 + 括号配平），不合格记入 `errors`。

### 接口

```
GET /api/addons
```
返回 `{fields:{prefixes,chapters,total_hits}, data_fields, dirs, summary}`。

自检：
```bash
python test_addon_data.py      # 31 项断言，纯临时目录
```

> ⚠️ 顺带修复的解析器死循环（P0）：`parse_compound` / `parse_collection` 的循环
> 可能**不推进 pos**（`read_word()` 遇非法字符返回空串且不移动），遇到畸形输入会
> **无限循环**。现已加"本轮必须前进"的守卫。主回归 208 项断言仍全通过。

---

## 🧩 Quest Clusters（任务集）完整适配 & 实机高保真离线 HTML

本项目已对照 [`FTBTeam/FTB-Quests (1.20.1/main)`](https://github.com/FTBTeam/FTB-Quests) 与 [`rianfalltwilight-lab/quest-clusters`](https://github.com/rianfalltwilight-lab/quest-clusters) 源码完成完整适配：

- **Quest Clusters 全量读写与渲染 (`quest_clusters.py`)**：
  - 支持 `quest_clusters/<chapter>.snbt` 折叠任务集（`x/y/width/height` 中心坐标映射、ARGB 配色、自定义 `style`、成员隐藏与展开外框）。
  - 支持折叠态依赖连线自动重定向与合并（`ClusterEdges` 逻辑），以及 `editor/<chapter>.snbt`（章节自定义背景 `background`、章节前置 `prerequisites`、装饰线条 `decorative_lines`、隐藏连线 `hidden_lines`）、`editor/book.snbt`（`sidebar_background`、`line_presets`）。
  - 支持 `scoring.snbt`（任务计分、里程碑文案、结算页与动态评级预览）与 `limits.snbt`（个人独立进度、重复次数上限、批量提交上限）。
  - 支持 `quest_clusters:cluster` 任务集目标类型、`quest_enhance:text_v3/v2/text` 画布文字与 `{quest_enhance_table:...}` 描述表格解码。
- **严格符合游戏实情的离线 HTML 导出 (`web/quest_engine.js`)**：
  - 内置 **「🎮 实机模拟模式」** 与 **「🛠️ 作者全览模式」** 一键切换（离线导出的单文件 HTML 默认开启实机模拟）。
  - 严格复刻 `Quest.isVisible`、`DependencyRequirement`（`all_completed` / `one_completed` / `all_started` / `one_started` / `min_required_dependencies`）、`ProgressionMode`（`linear` / `flexible`）、`hide_until_deps_complete`、`hide_until_deps_visible`、`invisible`、`hide_text_until_complete`、`quest_links`、`images`（`order`/`corner`/`dev`/`dependency`）及 `ChapterPrerequisites`。
  - 完整状态机解析 `&`/`§` 颜色与 `&#RRGGBB` 十六进制色、`{@pagebreak}`、`{image:...}`、`[文本](change_page:ID)` 跨章跳转链接。

---

## 🤖 MCP Server（开放给 AI Agent 直接编辑任务书）

新增零外部依赖的标准 **Model Context Protocol (MCP)** stdio 服务端 `mcp_server.py`，可直接接入 **Claude Desktop、Cursor、Antigravity、Windsurf、Cline** 等客户端。

### 客户端配置示例 (`mcpServers`)

```json
{
  "mcpServers": {
    "ftb-quest-editor": {
      "command": "python",
      "args": [
        "D:/path/to/FTB-Quest-Editor/mcp_server.py",
        "--pack",
        "D:/Minecraft/.minecraft/versions/MyModpack"
      ]
    }
  }
}
```

### 已开放核心 MCP 工具（共 23 个）
- **整合包与检索**：`switch_pack`、`get_pack_info`、`list_chapters`、`get_chapter`、`search_quests`、`get_quest`、`list_reward_tables`、`validate_pack`
- **任务与章节 CRUD**：`create_quest`、`update_quest`、`delete_quest`、`move_quests`、`align_quests`、`manage_dependencies`、`create_chapter`、`update_chapter`
- **Quest Clusters 任务集编辑**：`get_quest_clusters_overview`、`upsert_cluster`、`delete_cluster`、`set_cluster_members`、`update_editor_extras`、`update_scoring`、`update_limits`
- **离线导出**：`export_offline_html`

### 全部自检测试

```bash
python test_snbt_regression.py   # 81 项 SNBT 类型保真断言
python test_addon_data.py        # 31 项通用附属发现断言
python test_quest_clusters.py    # 25 项 Quest Clusters 读写/解码/校验断言
python test_mcp_server.py        # 41 项 MCP 协议与端到端编辑/导出断言
```
