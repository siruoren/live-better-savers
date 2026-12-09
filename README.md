# live-better-savers · 好好生活屏保

一款跨平台（macOS / Windows）屏幕保护程序：以 Bing 每日壁纸为背景，轮播
「高性价比人生指南」（[HowToLiveBetter](https://github.com/eternity4719/HowToLiveBetter)）
与「中国法律条文」（[Chinese_Laws](https://github.com/risshun/Chinese_Laws)）条目，
支持勾选章节、停留时长、模糊强度、代理等个性化设置。

## 功能特性

- **双数据源**：人生指南（31 节）+ 中国法律（编/章分组，条为条目），可分别勾选启用
- **每日壁纸**：Bing 每日壁纸 → 高斯模糊 + 渐变压暗作背景；无壁纸时兜底深色渐变
- **离线可用**：打包时内置精简种子数据（条目 + 当日壁纸），安装后即离线可用，
  运行中后台异步更新并热替换
- **多镜像回退**：jsDelivr CDN → raw.githubusercontent → GitHub Pages，指数退避重试，
  支持自定义代理
- **健壮性**：任何下载 / 解析 / 磁盘失败都不影响屏保放映，绝不黑屏

## 仓库结构

```
screensaver/
├── core/                  # 双平台共享核心（纯 Python，无 UI 依赖）
│   ├── book.py            #   人生指南下载/解析/缓存（entries.json）
│   ├── laws.py            #   法律 markdown 解析/缓存读取（下载统一走 book.py）
│   ├── bing.py            #   Bing 每日壁纸下载（按日期缓存）
│   ├── render.py          #   视觉合成：模糊背景 + 压暗渐变（Pillow）
│   ├── textfonts.py       #   跨平台字体定位
│   ├── config.py          #   配置读写（JSON，双平台共用同一份字段）
│   └── prepare.py         #   构建前生成离线种子 data/（entries/laws/wallpaper）
├── mac/                   # macOS 专属
│   ├── native_saver.m     #   .saver 薄壳（纯 Objective-C，宿主零 Python）
│   ├── helper.py          #   隔离 helper 进程：--update / --settings / --test
│   ├── slides_view.py     #   幻灯片视图（AppKit 原生绘制）
│   ├── configure.py       #   原生设置窗口
│   └── preview.py         #   预览辅助
├── win/                   # Windows 专属
│   ├── saver.py           #   屏保入口（/s 放映、/c 设置、/p 预览，tkinter）
│   └── settings.py        #   设置窗口
├── data/                  # 构建时生成的离线种子（entries.json / laws.json / wallpaper.jpg）
├── build_mac.sh           # macOS 构建脚本（py2app + clang 薄壳 + 签名）
├── build_win.bat          # Windows 构建脚本（PyInstaller onefile → .scr）
├── setup.py               # py2app 配置（LiveBetterHelper.app）
└── requirements.txt
.github/workflows/
├── build-screensaver.yml  # CI：双平台自动构建 + Artifact / 自动 Release
└── update-books.yml       # gitflow：每天凌晨 1 点更新 books/ 数据 JSON
books/                     # 数据镜像（book/better-life.json / law/*.json + savers_books.list 清单）
scripts/
└── update_books.py        # 手动/定时数据更新脚本（抓上游 → 写 books/）
```

## macOS 架构说明

`.saver` 采用「薄壳 + 隔离 helper」设计，避免屏保宿主进程（沙箱内的
legacyScreenSaver）运行 Python 导致的崩溃/黑屏：

```
LiveBetter.saver/Contents/
├── MacOS/LiveBetter                    # clang 编译的纯 ObjC 薄壳
│   ├── 预览窗格：本类直接原生渲染
│   ├── 全屏放映：拉起 helper 进程（放映结束终止）
│   └── 「屏幕保护程序选项…」：原生设置窗口
└── Resources/
    ├── LiveBetterHelper.app            # py2app 打包，自带 Python 运行时
    │   ├── --update     下载最新数据并缓存后退出
    │   ├── --settings   独立设置窗口
    │   └── --test WxH out.png   自检：渲染一帧后截图退出
    └── data/                           # 离线种子
```

## 本地构建

### macOS（要求 Python 3.9+、Xcode Command Line Tools）

```bash
cd screensaver
./build_mac.sh               # 构建并安装到 ~/Library/Screen Savers
./build_mac.sh --no-install  # 只构建，产物在 dist/LiveBetter.saver
```

脚本流程：建 venv → 装依赖 → `core/prepare.py` 生成离线种子 →
`setup.py py2app` 打 helper → clang 编译薄壳 → 组装 .saver → ad-hoc 签名并严格校验。

安装后到「系统设置 → 屏幕保护程序」选择 **LiveBetter**。

### Windows（要求 Python 3.9+）

```bat
cd screensaver
build_win.bat
```

流程：建 venv → 装依赖 → `core\prepare.py` 生成种子 → PyInstaller onefile 打包
→ 复制为 `dist\LiveBetter.scr`。安装：
- 仅桌面屏保：右键 `.scr` → 安装；或双击预览
- 锁屏（安全桌面）也生效：右键 `install_win_admin.bat` → 以管理员身份运行
  （把 `.scr` 装进 `System32` 并启用；锁屏后屏保由 SYSTEM 账户执行，只有
  System32 里的包才能启动。用户配置会自动镜像到 `%PROGRAMDATA%\LiveBetter`，
  供 SYSTEM 会话读取）

## CI / 自动发布

[build-screensaver.yml](.github/workflows/build-screensaver.yml) 在每次 push / PR
时于 `macos-latest` + `windows-latest`（Python 3.12）双平台构建：

- 产物一律上传为 Artifact（`LiveBetter-macOS-saver` / `LiveBetter-Windows-scr`）
- 推送 `v*` tag、每周定时构建（UTC 周一 03:00）、或手动触发勾选 Release 时，
  用内置 `GITHUB_TOKEN` 自动创建 GitHub Release 并附上两个安装文件

## 配置说明

配置存放于（mac：`~/Library/Application Support/LiveBetter/config.json`，
Windows：`%APPDATA%\LiveBetter\config.json`）：

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `sources` | book 启用 / laws 关闭 | 条目级开关与章节勾选：book 为 `{enabled, sections}`；laws 增加按部归组 `groups: {法律短名: {enabled, sections}}`（空 sections = 该条目全部显示），旧版扁平配置自动兼容 |
| `duration_minutes` | 10（兼容旧字段） | 每条停留时长（分钟） |
| `duration_seconds` | 600 | 每条停留时长（秒），最小 10 秒，优先于 `duration_minutes` |
| `blur_radius` | 12（约 20%） | 背景高斯模糊强度（上限 60px） |
| `dim` | 0.45 | 背景压暗程度 0~1 |
| `shuffle` | true | 条目显示顺序：true=随机，false=按顺序轮播 |
| `transition` | cover | 切换效果：cover=覆盖（从底部升起，文字淡入）fade=淡化 none=直接切换 |
| `data_updated_at` | 0 | 最近一次数据更新成功的时间戳；未更新过时界面显示打包种子数据的时间 |
| `proxy` | 空 | 代理地址（如 `http://127.0.0.1:7890`）；空 = 沿用环境变量 |
| `retries` | 3 | 下载失败重试轮数 |

数据缓存同目录：`entries.json` / `laws.json` / `wallpaper_YYYYMMDD.jpg`，
距上次检查超过 24h 会后台惰性刷新。

## 数据来源与每日更新（gitflow）

条目数据抓取自以下上游 GitHub 仓库：

| 数据 | 上游仓库 | 说明 |
|---|---|---|
| 人生指南 | [eternity4719/HowToLiveBetter](https://github.com/eternity4719/HowToLiveBetter) | 31 节 729 条「性价比人生指南」 |
| 法律 | [risshun/Chinese_Laws](https://github.com/risshun/Chinese_Laws) | 现行中国法律全文 |

### 仓库内镜像 books/

- `books/book/better-life.json`：高性价比人生指南（一本书 = 一个整包 JSON，
  `sections` + `updated` + `gitflow_updated`）
- `books/law/部名.json`：每部法律一个 JSON（按编/章分节，与设置界面条目一致）
- `books/savers_books.list`：书本清单——头部 `# updated:` 为整体更新时间，
  每行 `文件名|更新时间`
- 每天北京时间凌晨 1 点，[update-books.yml](.github/workflows/update-books.yml)
  定时任务从上述上游仓库抓取最新数据并自动提交到 `books/`（也可手动触发）
- 手动更新：`python scripts/update_books.py`

### 屏保端下载与更新判断

- 屏保端**只从本仓库镜像下载**（raw.githubusercontent.com / jsdelivr 多源容灾）；
  上游仓库的地址仅在 `scripts/update_books.py` 中维护，gitflow 任务用它抓取
  上游，屏保不直接访问上游
- 人生指南与法律的下载解析逻辑统一在 `core/book.py`：先下载
  `savers_books.list` 清单，与本地缓存记录的各文件更新时间对比，
  **有更新的文件才逐个下载**（单部法律更新不重下其他书）
- 各缓存文件的 `updated` = 清单头部的整体更新时间，即配置界面显示的
  「数据更新时间」

## 数据源与解析口径

- 人生指南：上游仓库 `book/*.md`（地址见 [scripts/update_books.py](scripts/update_books.py)）；
  解析口径与上游 `build.py` 的 `parse()/parse_tags()/COST_W/ratio_of` 保持一致，
  上游改动时需同步（解析函数也在该脚本中）
- 法律：`risshun/Chinese_Laws` master 分支（宪法/基本法律/非基本法律），
  `**第N条**` 为条目，编/章为大类；解析在 [core/laws.py](screensaver/core/laws.py)
  的 `parse_law`，目录枚举/兜底清单在 `scripts/update_books.py`
- 壁纸：Bing 官方 `HPImageArchive` 接口（cn.bing.com / www.bing.com）
