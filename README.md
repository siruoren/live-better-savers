# live-better-savers · 好好生活屏保

一款跨平台（macOS / Windows）屏幕保护程序：以 Bing 每日壁纸（UHD 原图）为背景，
轮播「高性价比人生指南」（[HowToLiveBetter](https://github.com/eternity4719/HowToLiveBetter)）
与「中国法律条文」（[risshun/Chinese_Laws](https://github.com/risshun/Chinese_Laws)），
支持条目树勾选、停留时长、切换效果、顺序/随机、模糊强度、代理等个性化设置。

## 功能特性

- **双数据源**：人生指南（35 节 785 条）+ 中国法律（10 部现行法律，按编/章分节
  共 72 节 2268 条），条目树界面可按书/部/节勾选启用，支持全选
- **每日壁纸**：Bing 每日壁纸自动下载 **3840×2160 UHD 原图**（失败回退
  1920×1080）→ 高斯模糊 + 渐变压暗作背景；无壁纸时兜底深色渐变
- **完整显示**：条文内容不做截断，文字量大时字号自动缩小，保证在固定显示区域内
  完整呈现；标题恢复原版大字号排版
- **切换效果**：cover（覆盖升起）/ fade（淡化）/ none 三种，文字淡入淡出；
  顺序轮播或随机切换（随机时避免连续重复）
- **页脚信息**：左下角当前时间时钟，右下角当天日期与星期（如「2026年12月9日 星期三」）
- **时长灵活**：每条停留时长最小 10 秒（下拉 10/20/30…秒），远超旧版分钟粒度
- **离线可用**：打包时内置种子数据（条目 + 当日壁纸），安装后即离线可用，
  运行中后台异步更新并热替换
- **清单驱动增量更新**：先下载书本清单 `savers_books.list`，与本地缓存对比，
  **有更新的文件才逐个下载**（单部法律更新不重下其他书）；多镜像回退
  （jsDelivr ×2 → raw.githubusercontent），指数退避重试，支持自定义代理
- **进程管理**：helper 单实例互斥（新实例自动终止旧实例）、设置窗口关闭即退出、
  宿主崩溃后孤儿自检退出 —— 屏保覆盖安装或删除后不留残留进程
- **健壮性**：任何下载 / 解析 / 磁盘失败都不影响屏保放映，绝不黑屏

## 仓库结构

```
screensaver/
├── core/                  # 双平台共享核心（纯 Python，无 UI 依赖）
│   ├── book.py            #   清单下载/条目解析/缓存（entries.json + laws.json）
│   │                      #   人生指南与法律下载统一走 savers_books.list 清单增量
│   ├── laws.py            #   法律 markdown 解析（parse_law）与缓存读取
│   ├── bing.py            #   Bing 每日壁纸下载（UHD 原图优先，按日期缓存）
│   ├── render.py          #   Windows 端视觉合成：模糊背景 + 条目版面（Pillow）
│   ├── textfonts.py       #   跨平台字体定位
│   ├── config.py          #   配置读写（JSON，双平台共用同一份字段）
│   └── prepare.py         #   构建前生成离线种子 data/（entries/laws/wallpaper）
├── mac/                   # macOS 专属
│   ├── native_saver.m     #   .saver 薄壳（纯 Objective-C：预览/放映/设置全部原生渲染）
│   ├── helper.py          #   隔离 helper 进程：--update / --settings / --test
│   ├── slides_view.py     #   幻灯片视图（AppKit 绘制，helper 自检/预览用）
│   ├── configure.py       #   原生设置窗口（条目树）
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
└── update-books.yml       # gitflow：每天北京时间凌晨 1 点（仅 main 分支）更新 books/
books/                     # 数据镜像（book/better-life.json + law/*.json + savers_books.list）
scripts/
└── update_books.py        # 手动/定时数据更新脚本（抓上游 → 写 books/）
```

## macOS 架构说明

`.saver` 采用「纯 ObjC 薄壳 + 隔离 helper」设计，宿主进程（沙箱内的
legacyScreenSaver）零 Python，避免崩溃/黑屏：

```
LiveBetter.saver/Contents/
├── MacOS/LiveBetter                    # clang 编译的纯 ObjC 薄壳
│   ├── 预览窗格 + 全屏放映：薄壳原生渲染（CIFilter 模糊、原生文字与切换动画）
│   └── 「屏幕保护程序选项…」：原生设置窗口（条目树）
└── Resources/
    ├── LiveBetterHelper.app            # py2app 打包，自带 Python 运行时
    │   ├── --update     下载最新数据并缓存后退出（薄壳「更新数据」按钮拉起）
    │   ├── --settings   独立设置窗口
    │   └── --test WxH out.png   自检：渲染一帧后截图退出（构建验证用）
    └── data/                           # 离线种子
```

helper 进程生命周期（屏保更新或删除后不残留）：

- **单实例互斥**：锁文件 `helper.lock` 记录当前 pid（flock，随进程退出自动释放）；
  新实例启动时若旧实例仍在（如覆盖安装后引用旧 bundle 的残留进程），自动
  终止旧实例并接管锁
- **窗口关闭即退出**：设置窗口关闭 → 进程立即结束
- **孤儿自检**：每 10 秒检查宿主是否存活，宿主崩溃或屏保被删成为孤儿后自动退出

## 本地构建

### macOS（要求 Python 3.9+、Xcode Command Line Tools）

```bash
cd screensaver
./build_mac.sh               # 构建并安装到 ~/Library/Screen Savers
./build_mac.sh --no-install  # 只构建，产物在 dist/LiveBetter.saver
```

脚本流程：建 venv → 装依赖 → `core/prepare.py` 生成离线种子 →
`setup.py py2app` 打 helper → clang 编译薄壳 → 组装 .saver → ad-hoc 签名并严格校验。

安装后到「系统设置 → 屏幕保护程序」选择 **LiveBetter**。覆盖安装后若画面未变，
重启系统设置或结束 `legacyScreenSaver` 进程即可加载新包。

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
| 人生指南 | [eternity4719/HowToLiveBetter](https://github.com/eternity4719/HowToLiveBetter) | 35 节 785 条「性价比人生指南」（一本书 = 一个整包 JSON） |
| 法律 | [risshun/Chinese_Laws](https://github.com/risshun/Chinese_Laws) | 现行中国法律全文（一部法律 = 一个 JSON，按编/章分节） |

### 仓库内镜像 books/

- `books/book/better-life.json`：高性价比人生指南整包
  （`sections` + `updated` + `gitflow_updated`）
- `books/law/部名.json`：每部法律一个 JSON（按编/章分节，与设置界面条目一致）
- `books/savers_books.list`：书本清单——头部 `# updated:` 为整体更新时间，
  每行 `文件名|更新时间`
- 每天北京时间凌晨 1 点，[update-books.yml](.github/workflows/update-books.yml)
  定时任务（仅 main 分支运行）从上述上游仓库抓取最新数据并自动提交到 `books/`
  （也可手动触发）；数据有变化才会产生提交
- 手动更新：`python scripts/update_books.py`

### 屏保端下载与更新判断

- 屏保端**只从本仓库镜像下载**（jsdelivr ×2 / raw 多源容灾）；上游仓库的地址
  仅在 `scripts/update_books.py` 中维护，gitflow 任务用它抓取上游，
  屏保不直接访问上游
- 人生指南与法律的下载逻辑统一在 `core/book.py`：先下载 `savers_books.list`
  清单，与本地缓存记录的各文件更新时间对比，**有更新的文件才逐个下载**
  （单部法律更新不重下其他书）；部分文件下载失败时保留对应旧节数据
- 各缓存文件的 `updated` = 清单头部的整体更新时间，即配置界面显示的
  「数据更新时间」（Windows 端经共享 core 自动同步）

## 数据源与解析口径

- 人生指南：上游仓库 `book/*.md`（地址见 [scripts/update_books.py](scripts/update_books.py)）；
  解析口径与上游 `build.py` 的 `parse()/parse_tags()/COST_W/ratio_of` 保持一致，
  上游改动时需同步（解析函数也在该脚本中）
- 法律：`risshun/Chinese_Laws` master 分支（宪法/基本法律/非基本法律），
  `**第N条**` 为条目，编/章为大类；解析在 [core/laws.py](screensaver/core/laws.py)
  的 `parse_law`，目录枚举/兜底清单在 `scripts/update_books.py`；
  条文完整保存不截断
- 壁纸：Bing 官方 `HPImageArchive` 接口（cn.bing.com / www.bing.com），
  优先下载 `_UHD.jpg` 3840×2160 原图
