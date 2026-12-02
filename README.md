# BaGaChaHistory

《碧蓝档案》本地募集记录提取与统计工具，支持 Windows 客户端与 Root Android 模拟器。

## 介绍

游戏内的「募集記録」仅保留有限数量的近期抽卡记录，过期或超出显示上限后将无法查看。BaGaChaHistory 可以在不抓包、不修改游戏的前提下，将客户端中的完整募集记录提取到本地长期累积保存，并提供简洁的本地统计界面。

- **双端支持与记录互通**：支持 Windows PC 客户端和 Root Android 模拟器，同一账号在两端的抽卡记录自动合并接续。
- **只读无侵入**：不写入游戏内存、不注入代码、不安装驱动、不修改系统代理，也不代发游戏请求。
- **突破分页与上限**：直接读取客户端完整缓存，无需手动翻页，历史数据本地持续累积。
- **离线可用**：通过本地浏览器窗口运行，仅监听 `127.0.0.1`，关闭窗口后自动退出；图表组件内置，支持离线查看。
- **多账号与导入导出**：按游戏数字账号 ID 隔离存档，支持 JSON 备份恢复、CSV 表格导出与 PNG 比例图导出。
- **中文译名自动同步**：支持从 SchaleDB 同步角色中文名，并可按需开启社区译名补齐。

## 原理

当玩家在游戏内打开「募集記録」并加载出明细后，客户端会将当前可获取的完整募集列表缓存在进程内存中。本工具不通过抓包拦截网络请求，而是以只读方式定位并读取这份内存缓存，再按账号落盘保存。

### Windows 客户端读取

工具在获得管理员权限后，调用 Windows 进程快照机制为游戏进程创建一份只读的内存镜像，随后在镜像中完成读取并立即释放快照。解析过程结合游戏自带的 IL2CPP 元数据定位募集缓存和账号对象，并在读取前严格校验数据结构与字段布局；若游戏大版本更新导致结构变化，工具会主动中止以避免误读。整个过程不会向游戏进程写入任何数据，也不涉及代码注入或驱动加载。

### Android 模拟器读取

工具通过内置 ADB 自动发现本地运行的模拟器，并从系统服务获取游戏进程的真实 PID，能够兼容游戏修改进程名的情况。识别设备架构后，工具会将轻量级原生读取器推送至模拟器临时目录，在 Root 权限下只读解析游戏进程内存与元数据，同样经过结构与一致性校验后返回完整列表。设备发现逻辑仅针对本地模拟器，不会访问通过 USB 连接的实体手机。

### 去重与本地保存

每条募集记录使用原始募集时间、卡池 ID 与批次内序号共同作为唯一标识，既能在重复更新时自动去重，也能完整保留同一次十连抽出的同名角色。工具以游戏内唯一数字账号 ID 分档存储，每次更新只增量合并新记录，不会覆盖已保存的历史。

## 支持范围

### 运行环境

- **操作系统**：Windows 10 / 11 64 位
- **独立打包版**：无需安装 Python，解压即用
- **源码版**：需要 64 位 Python 3.10 及以上版本
- **界面环境**：优先使用 Microsoft Edge 应用窗口打开，未安装 Edge 时使用系统默认浏览器

### 游戏与模拟器

| 平台 | 已实测环境 | 说明 |
| --- | --- | --- |
| Windows PC 客户端 | 日服 1.75.479435，IL2CPP metadata v39 | 兼容 metadata v38 / v39，提取时需确认管理员权限，不支持游戏多开 |
| Android 模拟器 | MuMu 模拟器，Android 15，`x86_64`，日服 `com.YostarJP.BlueArchive` | 支持 64 位 `x86_64` 与 `arm64-v8a`，兼容 metadata v29–v39，需开启 Root 与 ADB |

### 注意事项

- 工具内置匹配常见区服的 Android 包名，但目前 PC 端与模拟器端均仅在日服完成实测验证。
- 提取前必须先在游戏内打开「募集記録」并等待明细加载完成，无需翻页。
- 仅支持本地模拟器，不支持直接读取 USB 连接的实体手机。
- 若游戏实装新角色但字典尚未收录，原始记录仍会完整保存，待字典或在线译名更新后即可正常显示与统计。

## 下载 & 使用

### 下载

- **从最新 Release 下载**：前往本仓库的 **Releases** 页面下载最新打包压缩包，解压到任意目录即可使用，无需安装 Python。
- **下载源码**：克隆仓库或下载源码压缩包，搭配 64 位 Python 3.10 及以上版本直接运行。

### 使用方法

1. **启动工具**
   - 独立版：双击目录中的可执行程序。
   - 源码版：在项目根目录运行 `py -3 app.py`。
2. **加载游戏记录**
   - 进入游戏并打开「募集記録」，等待记录明细显示出来，不需要手动翻页。
3. **更新数据**
   - 回到工具界面点击「更新数据」。
   - Windows 客户端模式下，在弹出的 UAC 权限确认窗口中点击「是」。
   - Android 模拟器模式下，工具默认自动识别运行中的模拟器；也可在右上角「选项」中将数据来源设为「ADB 模拟器」并指定设备与包名。MuMu 模拟器端口会自动发现，其他模拟器需提前开启 Root 并建立 ADB 连接。
4. **查看与导入导出**
   - 右上角下拉框可按账号 ID 切换多个账号，在「选项」中可切换中文译名来源。
   - 点击「导入/导出」可导入历史 JSON 合并数据，或导出当前账号的 JSON、CSV 与 PNG 比例图。

### 数据目录与备份

所有历史记录与配置默认保存在 `data/` 目录下，各账号存档位于 `data/accounts/<账号ID>.json`。备份或迁移时保留整个 `data/` 目录即可；如需自定义数据目录，可设置环境变量 `BA_GACHA_HOME`。

### 命令行用法

源码版支持通过命令行执行 Windows 客户端提取或离线重新导出统计与图表：

```powershell
# 在线提取 PC 客户端记录
py -3 ba_gacha.py --elevate

# 从已保存的 JSON 离线重新生成 CSV、摘要与比例图
py -3 ba_gacha.py --offline data\accounts\<账号ID>.json --output out
```

## 从源码编译

### 运行源码

主体功能仅依赖 Python 标准库，安装 64 位 Python 3.10 及以上版本后即可直接运行：

```powershell
py -3 app.py
```

如需在命令行模式下额外输出 PNG 比例图，可按需安装 `pillow`：

```powershell
py -3 -m pip install pillow
```

### 编译 Android 原生读取器

仓库已附带预编译的 `android/ba-reader-x86_64` 与 `android/ba-reader-arm64`，基于 Android NDK r28c 与 API 26 构建。如需自行修改或重新编译 `android/reader.cpp`，请先安装 Android NDK 并设置环境变量 `ANDROID_NDK_HOME`，随后在项目根目录执行：

```powershell
$TOOLCHAIN = "$env:ANDROID_NDK_HOME\toolchains\llvm\prebuilt\windows-x86_64\bin"

# x86_64
& "$TOOLCHAIN\x86_64-linux-android26-clang++.cmd" `
  -std=c++17 -O2 -Wall -Wextra -static-libstdc++ `
  android\reader.cpp -o android\ba-reader-x86_64

# arm64-v8a
& "$TOOLCHAIN\aarch64-linux-android26-clang++.cmd" `
  -std=c++17 -O2 -Wall -Wextra -static-libstdc++ `
  android\reader.cpp -o android\ba-reader-arm64
```

### 打包 Windows 独立程序

使用 64 位 Python 安装 PyInstaller 后，以 `backend_entry.py` 为入口进行打包：

```powershell
py -3 -m pip install pyinstaller

py -3 -m PyInstaller --noconfirm --clean --windowed `
  --name BaGaChaHistory `
  --icon ui\app.ico `
  --add-data "ui;ui" `
  --add-data "adb;adb" `
  --add-data "android\ba-reader-x86_64;android" `
  --add-data "android\ba-reader-arm64;android" `
  --add-data "characters.json;." `
  --add-data "name-map.base.json;." `
  backend_entry.py
```

默认输出为目录版，产物位于 `dist\BaGaChaHistory\`；如需单文件版可添加 `--onefile`。`adb/` 目录内的文件来自 Android SDK Platform-Tools，如需升级可直接替换。

## 源码解析

### 目录结构

```text
.
├── app.py                  # 本地 HTTP 服务、前端托管、鉴权与进程生命周期管理
├── ba_gacha.py             # Windows PSS 只读快照提取器与离线导出 CLI
├── adb_capture.py          # ADB 模拟器发现、Root 提权与原生读取器调度
├── history_store.py        # 账号存档管理、记录合并去重、配色生成与统计视图
├── name_mapper.py          # SchaleDB 与社区译名表拉取、合并与离线缓存
├── runtime_paths.py        # 源码模式与 PyInstaller 打包模式的路径隔离
├── backend_entry.py        # PyInstaller 统一入口与异常日志记录
├── characters.json         # 基础角色 ID、日文名、星级与已核对卡池字典
├── name-map.base.json      # 预置离线角色译名基线
├── android/
│   ├── reader.cpp          # Android 原生只读内存读取器源码
│   ├── ba-reader-x86_64    # 预编译 x86_64 二进制
│   └── ba-reader-arm64     # 预编译 arm64-v8a 二进制
├── adb/                    # 内置 Windows 版 Android SDK Platform-Tools
└── ui/                     # 前端页面、样式脚本与内置 Apache ECharts 5.4.3
```

### 整体架构

```mermaid
flowchart LR
    GamePC["Windows 客户端 / BlueArchive.exe"] -->|"UAC + Windows PSS 只读快照"| PCReader["ba_gacha.py"]
    GameADB["Android 模拟器 / 游戏进程"] -->|"内置 ADB + Root pread64 只读"| ADBReader["adb_capture.py + reader.cpp"]
    PCReader --> Store["history_store.py / 合并去重与统计"]
    ADBReader --> Store
    Mapper["name_mapper.py / 角色字典与译名映射"] --> Store
    Store --> Server["app.py / 127.0.0.1 本地服务"]
    Server --> UI["ui/ 本地 Web 界面 / ECharts"]
```

### PC 端进程快照与 IL2CPP 解析

PC 端提取逻辑位于 [`ba_gacha.py`](./ba_gacha.py)，主要分为四个阶段：

1. **进程快照创建**：通过 Toolhelp32 API 枚举定位唯一的 `BlueArchive.exe` 进程，经 UAC 提权后调用 `PssCaptureSnapshot` 与 `PssQuerySnapshot` 创建进程虚拟地址空间的只读克隆快照，再以 `VirtualQueryEx` 筛选已提交且可读的 `MEM_PRIVATE` 区域，按 8 MB 步长通过 `ReadProcessMemory` 扫描，结束后立即调用 `PssFreeSnapshot` 释放快照。
2. **元数据与模型校验**：读取游戏目录 `BlueArchive_Data/il2cpp_data/Metadata/global-metadata.dat`，校验魔数 `0xFAB11BAF`、metadata 版本 `38` 或 `39` 以及类型表项步长 `82` 字节，随后定位 `MX.GameLogic.DBModel.GachaHistoryDB` 并核对 5 个字段名依次为 `RecruitedAt`、`ShopRecruitId`、`RecruitCount`、`SeqInBatch`、`CharacterId` 的编译器后备字段。任意一项不符即直接中止。
3. **托管对象定位与缓存读取**：根据快照中映射的 `global-metadata.dat` 基址叠加类型名偏移，反查内存中 `GachaHistoryDB`、`GachaInfoObject`、`AccountInfo` 与 `SessionKey` 的 `Il2CppClass` 地址并核对命名空间字符串。命中 `GachaInfoObject` 实例后，沿偏移 `0x28` 读取客户端内部缓存 `_gachaHistoryCache` 指向的 `List<GachaHistoryDB>`，按真实 `Count` 遍历底层数组，逐条核验元素类指针、`.NET DateTime ticks` 合法范围、角色 ID `10000–29999`、募集类型 `1` 或 `10`、批次序号及卡池 ID。
4. **账号双向校验**：扫描 `AccountInfo` 偏移 `0x10` 的账号 ID 与偏移 `0x18` 的 `SessionKey` 引用，验证 `SessionKey` 类指针及内部账号 ID 一致，并结合 `AppData/LocalLow/YostarJP/BlueArchive/LastConnectSaveData` 中的 `UserId` 唯一确定当前账号。

### Android 模拟器发现与原生读取器

模拟器采集由 [`adb_capture.py`](./adb_capture.py) 与 [`android/reader.cpp`](./android/reader.cpp) 协作完成：

1. **ADB 稳定缓存与设备隔离**：`adb_capture.py` 对内置 `adb.exe` 计算 SHA-256 并将 ADB 及配套 DLL 复制到 `work/adb/<hash>/` 目录运行，避免常驻 `adb server` 在退出后锁住 PyInstaller 解压目录。发现设备时先扫描 MuMu 与 Nemu 进程路径下的 `vms/*/configs/vm_config.json` 自动探测并连接 ADB 端口；设备过滤仅接受 `emulator-*`、`127.0.0.1:<port>` 与 `localhost:<port>`，避免误操作 USB 实体手机。
2. **真实 PID 解析与提权**：通过 `dumpsys activity top` 提取 `ACTIVITY` 行中的包名与真实 PID，绕开游戏修改 `argv[0]` 带来的进程名混淆。Root 获取顺序为直接检测 `uid=0`、尝试 `adb root` 并等待重连、最后回退 `su` 命令行包装。随后读取 `ro.product.cpu.abi` 选择 `ba-reader-x86_64` 或 `ba-reader-arm64`，比对远端 SHA-256 后推送至 `/data/local/tmp/` 执行。
3. **原生只读内存解析**：`reader.cpp` 通过 `alarm(75)` 限制单次执行时长，读取 `/proc/<pid>/maps` 与 `/proc/<pid>/exe` ELF 头自动识别指针宽度，并以 `O_RDONLY | O_CLOEXEC` 打开 `/proc/<pid>/mem` 使用 `pread64` 只读扫描 `rw-p` 区域，主动跳过 `dalvik`、`jit-` 与 `/dev/` 映射。程序从映射路径加载 `global-metadata.dat`，兼容 metadata `v29–v39`，按相同模型校验逻辑遍历 `GachaInfoObject` 候选指针槽位，校验相邻脏标记字节为 `0`、逐条验证列表元素，并在读取结束后复核 `Count` 防止并发变动；账号核验则结合 `/sdcard/Android/data/<package>/files/LastConnectSaveData` 最终输出 JSON。

### 历史存储、去重与译名映射

- **增量合并与冲突保护**：[`history_store.py`](./history_store.py) 以 `(RecruitedAtTicks, ShopRecruitId, SeqInBatch)` 作为单条记录唯一键，结合 `AccountServerId` 生成 SHA-256 前 32 位作为确定性 `RecordId`。若同一唯一键出现角色 ID 或募集类型不一致，会直接报错拒绝覆盖历史数据。
- **三星角色可读配色**：配色按角色 ID 持久化到账号存档，保证同名角色跨次更新颜色稳定；超出预置色板后按黄金比例色相步进动态生成并迭代压暗，确保文字相对白色背景达到 WCAG 4.5:1 对比度。
- **译名同步与回退**：[`name_mapper.py`](./name_mapper.py) 优先拉取 SchaleDB 主站，失败时切换 GitHub Raw 镜像，离线或请求异常时回退至 `data/name-map.json` 或内置 `name-map.base.json`。合并更新时会保留既有中文译名，避免不完整的备用表覆盖有效译名；启用社区补齐时，对缺省译名角色额外查询 Bangumi API 的 `infobox` 提取简体中文名。

### 本地服务安全与打包适配

- **本地访问控制与生命周期**：[`app.py`](./app.py) 仅绑定 `127.0.0.1` 随机端口，借助 Windows 命名互斥量 `Local\BlueArchiveGacha-<hash>` 避免重复启动实例。服务在返回首页时注入 32 字节随机令牌 `X-Gacha-Token`，所有 `/api/*` 请求校验 `Host` 头与常量时间令牌比对，并启用严格的 `Content-Security-Policy`。前端每 30 秒通过 `/api/client` 保活并在关闭页面时触发 `/api/close`，当无活跃客户端且无进行中采集任务时后台自动退出。
- **跨权限目录与 PyInstaller 入口**：PC 端提权采集使用 `work/capture-<token>/` 目录继承应用目录 ACL，避免 Windows 默认 `0700` 临时目录导致管理员写入的结果文件无法被普通权限 UI 读取。[`runtime_paths.py`](./runtime_paths.py) 区分打包资源目录 `sys._MEIPASS` 与可写运行目录 `BA_GACHA_HOME`；[`backend_entry.py`](./backend_entry.py) 作为统一打包入口按 `--capture-only` 分流界面与采集任务，并在 frozen 模式下提权子进程前设置 `PYINSTALLER_RESET_ENVIRONMENT=1`。

## 数据来源

- **募集记录**：直接读取自本机运行中的游戏客户端内存缓存，保留游戏内原始时间基准与账号 ID，不经由任何第三方服务器。
- **基础角色与星级字典**：基于 [arisu-archive/bluearchive-data](https://github.com/arisu-archive/bluearchive-data/tree/b1617a749602dacaee7fbb6587794e74c1eb1b98) 日服数据构建，部分近期新角色与 PICKUP 卡池信息经实机核对补充。
- **角色中文译名**：默认从 [SchaleDB](https://schaledb.com/) 拉取简中与日文角色表并缓存至本地，以 [SchaleDB GitHub 仓库](https://github.com/SchaleDB/SchaleDB) 作为备用源，离线时回退至内置基线表；开启「夏莱＋社区补齐」后，对暂缺译名的新角色会额外从 [Bangumi API](https://api.bgm.tv/) 补充简体中文名。
- **第三方组件与致谢**：
  - 界面样式与按账号去重思路参考 `star-rail-warp-export` v0.3.2，MIT License。
  - 图表渲染使用 [Apache ECharts](https://echarts.apache.org/) 5.4.3，Apache License 2.0，见 [`ui/ECHARTS_LICENSE.txt`](./ui/ECHARTS_LICENSE.txt)。
  - 内置 ADB 来自 Android SDK Platform-Tools，Apache License 2.0，见 [`adb/NOTICE.txt`](./adb/NOTICE.txt)。
