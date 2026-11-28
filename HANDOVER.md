# 交接说明：DOI Finder（给接手的 AI）

> 写于 2026-11-28，交接时 `main` = `5821d4e`（PR #38 已合并）。
> 上一位开发者是云端容器里的 Claude Code，**它没有 Windows 机器，也没有用户的登录会话**，所以第 5 节列的东西只有你能在这台电脑上验证。请在验证后按第 8 节的格式写反馈，用户会转交回去。

---

## 1. 这是什么

本地运行的文献工具：标题 → DOI、DOI → PDF、按主题 / 作者 / 期刊 / 课题组网页 / ResearchGate / ChemASAP 取文献清单、整刊回溯、找 ChemRxiv 预印本、把 PDF 按规则归档进「工作区」。

- 后端：Python 标准库 HTTP 服务（`server.py`），只监听 `127.0.0.1`，默认端口 8765。
- 前端：`web/` 下的原生 HTML/CSS/JS，**没有构建步骤**。
- 桌面外壳：`desktop.py` 用 pywebview 把同一个界面放进原生窗口（Windows 上是 WebView2）。没有 pywebview 时回退到 Chrome/Edge 的 `--app` 窗口或默认浏览器。
- 用户界面是中文为主、可切英文；用户本人用中文交流。

## 2. 怎么跑、怎么测

```bash
pip install -r requirements-dev.txt      # 含 pywebview、pytest、ruff、pyinstaller
python desktop.py                        # 桌面窗口（Windows 上 run_server.cmd 等价）
python server.py --open                  # 不要原生窗口，用浏览器
DOIFINDER_NO_BROWSER=1 python desktop.py # 只起服务
```

CI（`.github/workflows/ci.yml`，Windows + Ubuntu × Python 3.11 / 3.13）跑的就是下面这些，提交前在本机全跑一遍：

```bash
python -m compileall -q .
ruff check --select E9,F63,F7,F82 .
pytest -q                                # 161 个单元测试
python tests/e2e_journal.py
python tests/web_retry_check.py          # 以下 4 个用无头 Chrome 跑真实前端
python tests/web_i18n_check.py
python tests/web_history_check.py
python tests/web_shell_check.py
python tests/i18n_audit.py               # 前端每一句中文都必须有英文
```

**浏览器检查的坑（已解决，别改回去）**——都在 `tests/chrome_path.py`：
- Windows 上 Chrome 不在 PATH，要去 Program Files / LocalAppData 找（以前所有浏览器检查在 Windows 上都是 `SKIP`）。
- 不要给 Chrome 传新的 `--user-data-dir`：全新配置目录会做首次运行的网络任务，`--dump-dom` 卡死。
- 输出按 UTF-8 读（Windows 默认 cp1252 解不了中文）。
- Windows 上 Chrome 打印完 DOM 不退出：`run_chrome()` 读到 `</html>` 就自己结束它。
- 本地用 `pytest`（不是 `python -m pytest`）再确认一次：CI 用的是前者，测试文件要自己把仓库加进 `sys.path`。

## 3. 代码地图（只列常改的）

| 文件 | 作用 |
|---|---|
| `server.py` | HTTP 路由、任务调度（`JOBS`）、设置、`/api/attach`（手动归档）、桌面外壳钩子 `SHELL` / `APP_HOOKS` / `running_jobs()` |
| `desktop.py` | 原生窗口、原生文件对话框（`platform_util.set_picker`）、另存为（`window.pywebview.api.save_file`）、关窗确认、单实例（`POST /api/app/focus`）、窗口位置记忆、拖入 PDF 的真实路径 |
| `doi_engine.py` | 标题 → DOI 匹配与打分；`side_record()` 识别封面 / 插图页 / 勘误等「附属记录」并降分 |
| `downloader.py` / `routing.py` / `sources.py` / `scihub.py` / `browser.py` | 下载通道（按出版社和年份排顺序）、开放获取源、Sci-Hub、机构浏览器与 ResearchGate |
| `filing.py` | 统一的归档规则：`工作区 / 文件夹 / 分层 / 文件.pdf`；工作区根目录一个 `.doi-index.json` |
| `web/index.html` | 外壳：侧栏、顶栏（页面标题、工作区、历史记录、命令面板）、状态栏、设置页 |
| `web/app.js` | 全部前端逻辑。重点：`showTab`、`makeDlPanel`（每页的下载面板，和 ② 同一套工具）、`makeHistory`、末尾的 app shell 段（主题、命令面板、快捷键、任务监视、拖放） |
| `web/i18n.js` / `web/i18n.en.js` | 中文原文就是词表的键；英文只写在 `i18n.en.js`（`DF_EN` 词条 + `DF_EN_RULES` 句式） |
| `web/style.css` | 全部颜色走 `:root` 的变量，深色主题在 `:root[data-theme="dark"]` |

## 4. 约定（违反了测试会红）

1. **不要改元素 id 和 `data-tab`。** `app.js` 和浏览器测试都靠它们。下载面板的 id = 页面前缀 + 后缀（如 `rgRetry`），新增后缀前确认不会和页面已有 id 撞（`web_shell_check` 会检查全页 id 唯一）。
2. **界面上新增的每一句中文都要在 `web/i18n.en.js` 加英文**，带变量的句子加 `DF_EN_RULES` 规则，放在更宽泛的规则前面。跑 `tests/i18n_audit.py` 确认 0 缺失。
3. **会包住图标的按钮不要整段替换文字**：`i18n.js` 已跳过含 `<svg>` 的元素，文字放在内层 `<span>`。
4. 颜色只用 CSS 变量，不写死；新组件两种主题都看一眼。
5. 每个功能 / 修复配测试；修 bug 时先让测试在旧代码上失败，再改。
6. 改了行为就更新 `CHANGES.md`（Unreleased 段），涉及用法的同步改 `README.md` 和 `README.en.md`（两份都要改）。
7. 工作方式：在分支上提交 → 推送 → 开 PR → CI 四个任务全绿 → 用户自己合并。用户合并得很快，**有时在 CI 跑完之前**，所以合并后要回头确认 CI。

## 5. 只能在这台电脑上验证的事（请优先做）

| # | 要验证的 | 怎么做 | 关注点 |
|---|---|---|---|
| A | Windows 打包版 | `pyinstaller "DOI Finder.spec"`，运行 `dist/DOI Finder/DOI Finder.exe` | 是否出现原生窗口（不是浏览器）；任务栏图标；关窗后进程是否退出 |
| B | 原生对话框 | 顶栏「选择…」、归档页「选择文件…」、任一导出（Excel / CSV） | 对话框是否在窗口前面、能否拿到焦点；导出是否弹「另存为」并真的写出文件 |
| C | 关窗确认 | 开一个下载任务，运行中点窗口的 × | 是否弹确认；选「否」窗口应留下 |
| D | 单实例 | 程序开着时再启动一次 | 应把已有窗口调到前面，不应起第二个 |
| E | 拖入 PDF | 把 PDF 从资源管理器拖进窗口 | 应跳到归档页并直接归档（依赖 pywebview 的 DOM drop 事件和 `pywebviewFullPath`） |
| F | 系统通知 | 设置页勾选通知，任务运行时切到别的窗口 | WebView2 里 `Notification` 可能不支持；不支持时至少应有应用内提示 |
| G | ResearchGate 实测 | 在弹出的浏览器里登录 RG → 抓一个化学方向作者的主页 → 解析 DOI 并下载 | 封面 / 插图页条目是否被标出并默认不勾选；下下来的是否是论文正文而不是一页封面；「把握不足」的是否被送到 ① |
| H | 每页下载面板的工具 | 任一页下载后，在失败行点「浏览器打开 / 机构登录 / 归档 / 删除」，以及「更多」菜单 | 「归档」选的 PDF 是否落到该页的文件夹（含年份等分层），之后再下载同一 DOI 是否识别为已有 |
| I | 窗口和界面尺寸 | 在常用分辨率和 125% / 150% 缩放下看各页 | 有无横向滚动条、文字截断、对话框过大 |

## 6. 已知问题与没做完的

- **安装包脚本不在仓库里。** README 提到 `DOI-Finder-Setup-<版本>.exe`，但仓库只有 `DOI Finder.spec`（PyInstaller），入口已改为 `desktop.py`，并带上了 `assets/icon.png`。如果这台电脑上有 Inno Setup 之类的脚本，请确认它打包的是新的 `dist/DOI Finder/` 目录，最好把脚本也提交进仓库。
- **版本号** `server.py` 里还是 `VERSION = "2.1.1"`，`CHANGES.md` 的 Unreleased 段已经很长，可以考虑发版。
- **pywebview 在 Linux 需要 GUI 后端**（GTK 或 Qt），没有时自动回退浏览器；见 `README.linux.md`。
- **远端有 9 个旧分支**（`feat/tls-verify`、`tui-retry`、`ui-cc` 等），内容要么已在 `main`，要么是被有意删掉的终端客户端；**不要合并**，是否删除由用户决定。
- `server.py`（约 1800 行）和 `web/app.js`（约 3300 行）很大、职责混杂，是靠打补丁长起来的；重构要小步、每步跑全套测试。
- 服务端提示语和导出的文件名 / CSV 表头仍只有中文（英文界面下也是）。
- 手动归档（`/api/attach`）：② 页面按钮仍走旧的 `dir` 形式（直接放进工作区根目录）；各页下载面板走新的 `workspace / collection / structure` 形式。可以考虑让 ② 也用新形式，和它自己的下载落在同一个「未分类」文件夹。

## 7. 最近做了什么（便于理解现状）

- **PR #34**：桌面应用（`desktop.py`）、新界面（侧栏 / 顶栏 / 状态栏 / 设置页 / 深色模式 / 命令面板 Ctrl+K / 快捷键 / 任务监视与通知 / 拖放）、界面减负（历史记录收进顶栏弹层、下载设置收成一行、导出收进菜单）、浏览器检查第一次真正在 Windows 上跑。
- **PR #37**：下载表格第一列不再把 DOI 挤成五行；①② 侧栏说明折叠。
- **PR #38**：ResearchGate 下到的是封面的问题（匹配降权封面 / 勘误记录、列表标出并默认不勾选、作者提示、只下有把握的）；每页下载面板补齐 ② 的全部工具；`/api/attach` 支持按页面的文件夹归档；修了 `rgOpen` id 冲突。

## 8. 请写反馈（用户会转交）

验证完第 5 节后，按下面格式写一份 `FEEDBACK.md`（或直接贴给用户）。**写实际看到的，不要推测**；做不了的写明原因。

```markdown
# DOI Finder 本机验证反馈
- 日期 / 验证时 main 的提交：
- 系统：Windows 版本、屏幕分辨率与缩放、是否装了 WebView2 Runtime、Python 版本
- 用的是：打包版 exe / python desktop.py

## 逐项结果（第 5 节 A–I）
| # | 结果（通过 / 失败 / 没测） | 实际看到的现象 | 截图或日志位置 |
|---|---|---|---|
| A | | | |
...

## 失败项的细节
- 复现步骤：
- `doifinder.log`（数据目录下，Windows 为 %LOCALAPPDATA%\DOIFinder）里相关的几行：
- `crash.log`（如果有）：

## ResearchGate 实测（G）
- 作者主页：（可只写研究方向，不必写人名）
- 抓到 N 条；标为封面 / 勘误的 N 条（有没有标错的？）
- 下载成功 N 篇，其中仍是封面或别的文章的：（列出标题和 DOI）

## 你做了哪些改动
- 分支 / 提交 / PR 链接，以及为什么改

## 你认为接下来最该做的 3 件事
```

日志位置：从源码运行时数据目录就是仓库目录（`doifinder.log`、`settings.json`、`window.json`、`webview/`，都已在 `.gitignore`）；打包版在 `%LOCALAPPDATA%\DOIFinder`。
