# BaGaChaHistory

《碧蓝档案》日服抽卡记录提取与统计工具，支持服务器凭据直查与进程内存提取两种模式。

## 介绍

游戏内的「募集記録」只保留近期有限数量的抽卡历史，卡池结束或超过保留上限后即无法回溯。本工具支持将日服募集记录按账号长期累积保存在本地，并提供离线可用的统计图表与多格式导入导出。

- **服务器凭据直查**：读取本机 PC 客户端或 Root 模拟器缓存的日服账号凭据，经官方登录认证后按账号保存加密会话；日常点击「更新数据」直接向服务器查询记录，无需开启游戏或代理抓包。
- **游戏会话初始化与进程提取**：内置从运行中游戏初始化会话的备用入口，并保留 Windows 客户端与 Root Android 模拟器的进程内存提取模式，两端记录共用同一套去重与归档逻辑。
- **独立桌面应用与自动更新**：提供 Electron 打包的 Windows 单文件便携版，解压或双击即可运行，支持应用内检查更新、校验安装与代理配置。
- **多账号隔离与数据管理**：按游戏唯一数字账号 ID 分档存储历史记录、加密会话与凭据，支持多账号一键切换、单账号删除、JSON 备份恢复、CSV 表格导出与 PNG 比例图导出。
- **离线统计与中文译名同步**：本地服务仅监听 `127.0.0.1`，内置 ECharts 图表库支持离线查看；自动从 SchaleDB 同步角色中文译名，并可选开启社区译名补齐。

## 注意事项

- 凭据提取的方式需要保持游戏离线，否则会踢掉当前在线设备
- 进程提取需要保持游戏在线，但其获取数据的方式涉及 `PSS_CAPTURE_VA_CLONE` 提取快照，有触发反作弊的风险
- 本工具不保证游戏账号一定安全

## 原理

工具围绕「拿到合法募集数据 → 精确去重归档 → 本地统计渲染」设计，提供三类获取路径，均汇总到同一套本地历史仓库。

### 凭据登录与服务器直查

在默认的「凭据提取」模式下，工具通过本机已保存的 Yostar 账号缓存发起一次完整的日服客户端登录流程：依次向官方网关与游戏服请求登录票据、通过本机 PC 客户端自带的官方安全组件完成校验、执行账号认证与 ProofToken 确认计算，并换取最终会话令牌。验证募集历史接口返回正常后，工具将最终会话、加密参数与路由 Cookie 通过 Windows DPAPI 绑定到当前系统用户并按数字账号 ID 加密落盘。

完成一次登录后，日常点击「更新数据」只需解密选中账号的会话文件，向日服募集历史接口发送单条查询请求即可拉取最新记录并刷新计数与 Cookie。整个更新过程直接与官方服务器通信，游戏客户端和模拟器均可保持关闭。当会话过期或被异地登录顶掉时，界面提示用户在设置中手动重新登录。

### 从游戏初始化会话

作为凭据登录之外的备用入口，用户可正常登录游戏进入主界面，再在设置中触发「从游戏初始化登录态」。工具以只读方式从运行中的 Windows 客户端或 Root 模拟器内存中提取当前已生效的账号令牌、AES 密钥及服务端包装参数，立即向募集历史接口发起一次真实查询进行验证；验证通过后同样交由 DPAPI 加密保存，后续即可脱离游戏直接查询。

### 进程内存提取

当玩家在游戏内打开「募集記録」并加载出明细后，客户端会将当前可读取的完整募集列表缓存在托管内存中。切换至「进程提取」模式后，Windows 端通过系统进程快照机制创建只读内存镜像，Android 模拟器端通过内置 ADB 定位真实游戏 PID 并在 Root 权限下只读扫描进程内存；两端均先核对游戏自带的 IL2CPP 元数据与字段结构，再读取完整列表，无需在游戏界面手动翻页。

### 精确去重与本地统计

无论是服务器直查还是内存提取，每条募集记录都会归一化为统一结构，保留 100 纳秒精度的 `.NET DateTime ticks`、卡池 ID、募集类型、批次内序号与角色 ID，并以时间戳、卡池 ID 与批次内序号组成联合唯一键。该键可精确区分同一次十连内抽出的同名角色，也能让服务器查询、PC 快照与模拟器读取的结果无缝去重衔接。所有星级占比均以本地累计总抽数为分母计算，三星角色配色按角色 ID 持久化保存。

## 支持范围

### 运行环境

- **操作系统**：Windows 10 / 11 64 位
- **便携打包版**：开箱即用，内置全部运行环境，支持应用内自动更新
- **源码运行**：需要 64 位 Python 3.10 及以上版本，以及 `cryptography` 依赖库

### 游戏与采集模式

| 模式 | 支持环境 | 前置条件 |
| --- | --- | --- |
| 凭据提取：手动登录 | 日服 PC 客户端 `1.75.479435`、Root 日服 Android 模拟器凭据缓存 | 本机安装日服 PC 客户端以提供官方安全组件，可自动查找或手动指定目录；读取模拟器凭据缓存需开启 Root |
| 凭据提取：备用初始化 | 日服 Windows PC 客户端、64 位 Root Android 模拟器 `com.YostarJP.BlueArchive` | 游戏需登录至主界面；PC 端需确认 UAC 权限，模拟器端需开启 Root |
| 凭据提取：日常更新 | 已保存登录态的日服账号 | 仅需可用网络或代理，无需运行游戏或模拟器 |
| 进程提取 | 日服 Windows PC 客户端 `1.75.479435`、64 位 Root Android 模拟器 | 游戏内打开「募集記録」并加载出明细，无需翻页；Windows 端支持 metadata v38 / v39，Android 端支持 `x86_64` 与 `arm64-v8a`、metadata v29–v39 |

### 实测环境与说明

- Windows PC 端与日服直查链路已在日服客户端 `1.75.479435` 完成实机验证；Android 模拟器端已在 MuMu 模拟器 Android 15 `x86_64` 环境的 `com.YostarJP.BlueArchive` 完成会话初始化、凭据读取及完整列表提取验证。
- 模拟器发现机制按本地模拟器端口与序列号筛选，MuMu 模拟器端口自动识别，其他模拟器需提前开启 Root 并建立 ADB 连接。
- 手动重新登录同一账号可能使当前在线的游戏客户端掉线，建议在未游玩时执行登录操作。
- 若游戏新实装角色暂未收录于本地字典，原始记录仍会完整落盘，待角色表或在线译名同步后自动补全显示与统计。

## 下载 & 使用

### 下载

- **从最新 Release 下载**：前往 [GitHub Releases](https://github.com/tianyisama/BaGaChaHistory/releases/latest) 下载 `BaGaChaHistory-<版本>-Windows-x64.exe` 单文件便携版或 `BaGaChaHistory-<版本>-Windows-x64.zip` 压缩包，解压或双击即可启动。
- **获取源码**：克隆仓库 [tianyisama/BaGaChaHistory](https://github.com/tianyisama/BaGaChaHistory) 并安装 Python 依赖后直接运行。

### 凭据提取模式使用步骤

1. **启动工具**
   - 便携版：双击 `BaGaChaHistory-<版本>-Windows-x64.exe` 或解压后的 `蔚蓝档案募集记录.exe`。
   - 源码版：在项目根目录执行 `py -3 app.py`。
2. **登录账号或初始化会话**
   - 点击右上角「设置」，确认「提取方法」为默认的「凭据提取」。
   - 点击「读取本机账号」，从列表中选择 PC 或模拟器缓存的日服账号，点击「登录」即可完成认证并自动拉取一次募集记录。如未自动识别 PC 安装目录，可在「PC 安装目录」中手动填写并保存。
   - 若希望直接复用已运行游戏的登录态，也可进入游戏主界面(非登录后的大厅状态)后点击「从游戏初始化登录态」。
3. **日常更新记录**
   - 返回主界面，在右上角下拉框中选择目标账号并点击「更新数据」。
   - 如遇会话失效提示，回到设置页手动重新登录即可。

### 进程提取模式使用步骤

1. 在右上角「设置」中将「提取方法」切换为「进程提取」，按需选择「数据来源」为自动识别、Windows 客户端或 ADB 模拟器。
2. 进入游戏打开「募集記録」并等待记录明细加载完成，无需翻页。
3. 回到工具点击「更新数据」；Windows 客户端模式下确认弹出的 UAC 权限窗口，模拟器模式下自动完成读取。

### 导入导出、数据管理与代理设置

- **导入与导出**：点击顶部「导入/导出」可导入本工具导出的 JSON 合并历史，或导出当前账号的 JSON、CSV 与高清 PNG 比例图。
- **数据管理**：在「设置 → 数据管理」中查看各账号本地抽数，删除账号时会同步清理该账号的本地历史、会话与凭据文件。
- **代理与自动更新**：在「设置」中可切换直连、系统代理或自定义 HTTP/HTTPS 代理，统一作用于服务器查询、译名同步与软件更新；便携版支持开启自动更新或在设置页一键检查、下载并重启更新。
- **本地数据备份**：历史记录保存在 `data/accounts/<账号ID>.json`，加密会话与凭据保存在 `data/private/`。备份抽卡历史保留 `data/accounts/` 即可；加密会话与当前 Windows 用户绑定。如需自定义数据目录，可设置环境变量 `BA_GACHA_HOME`。

### 命令行用法

源码版支持通过命令行执行服务器查询、Windows 进程提取或离线重新导出：

```powershell
# 使用已保存会话直接查询日服募集记录
py -3 server_query.py --output records.json

# 在线提取 Windows PC 客户端记录
py -3 ba_gacha.py --elevate

# 从已保存 JSON 离线重新生成 CSV、摘要与比例图
py -3 ba_gacha.py --offline data\accounts\<账号ID>.json --output out
```

## 从源码编译

### 环境要求

- **运行与测试**：64 位 Python 3.10 及以上版本，CI 环境使用 Python 3.14 x64
- **构建完整便携版**：额外需要 Node.js 22 及以上版本；如需重新编译 Android 读取器，需安装 Android NDK 并设置 `ANDROID_NDK_HOME` 或 `ANDROID_SDK_ROOT`

### 运行源码与执行测试

```powershell
py -3 -m pip install -r requirements-build.txt
py -3 -m unittest discover -s tests -v
py -3 app.py
```

仅运行源码界面时只需要 `cryptography` 依赖；若需在旧命令行模式 `ba_gacha.py` 中额外输出 `rarity.png`，可按需安装 `pillow`。

### 一键构建 Windows 便携版

项目提供完整的自动化构建脚本 `scripts/build_release.py`，依次完成运行资源准备、PyInstaller 单文件后端编译、Electron Builder 便携版打包以及发布包校验，最终在 `release/` 目录生成 `.exe`、`.zip` 与 `update.json`：

```powershell
py -3 scripts/build_release.py
```

构建前如缺少 `adb/` 文件或 `android/ba-reader-*` 二进制，`scripts/bootstrap_runtime.py` 会自动准备 Android SDK Platform-Tools 并调用 NDK 编译读取器，同时收集第三方许可证到 `licenses/`。

### 单独编译 Android 原生读取器

仓库内已附带预编译的 `android/ba-reader-x86_64` 与 `android/ba-reader-arm64`。如需自行修改并重新编译 `android/reader.cpp`，在设置 `ANDROID_NDK_HOME` 后执行：

```powershell
$CLANG = "$env:ANDROID_NDK_HOME\toolchains\llvm\prebuilt\windows-x86_64\bin\clang++.exe"

& $CLANG --target=x86_64-linux-android26 -std=c++17 -O3 -fPIE -pie -static-libstdc++ -s `
  android\reader.cpp -o android\ba-reader-x86_64

& $CLANG --target=aarch64-linux-android26 -std=c++17 -O3 -fPIE -pie -static-libstdc++ -s `
  android\reader.cpp -o android\ba-reader-arm64
```

## 源码解析

### 目录结构

```text
.
├── app.py                     # 本地 HTTP 服务、作业调度、鉴权与生命周期管理
├── backend_entry.py           # 打包后端统一入口，分派界面服务、采集、安全子进程与更新任务
├── runtime_paths.py           # 源码与打包环境的资源目录及数据目录隔离
├── preferences.py             # 配置项读写与校验
├── network.py                 # 统一代理连接器与 CookieJar 适配
├── version.py                 # 软件版本与仓库常量
├── client_login.py            # 日服完整登录链路与 ProofToken 挑战求解
├── server_credentials.py      # PC 与 Root 模拟器本地账号凭据发现与存储
├── server_query.py            # 日服募集历史直查与记录归一化
├── server_transport.py        # 协议白名单、二进制封包、AES/RSA 加解密与 Cookie 持久化
├── client_session.py          # 多账号加密会话编解码、迁移与状态管理
├── secret_store.py            # Windows DPAPI 加密文件读写封装
├── security_component.py      # 官方安全组件定位、缓存与子进程租约管理
├── security_worker.py         # 受限普通用户 Job Object 安全组件调用进程
├── session_capture.py         # Windows 客户端运行中登录态只读提取
├── ba_gacha.py                # Windows PSS 只读快照募集记录提取与离线导出 CLI
├── adb_capture.py             # ADB 稳定缓存、模拟器发现、Root 提权与读取器调度
├── history_store.py           # 账号历史归档、增量去重、冲突检测、配色与统计视图
├── name_mapper.py             # SchaleDB 与社区中文译名拉取、合并与本地缓存
├── software_update.py         # GitHub Releases 更新检查、SHA-256 校验与独立进程替换重启
├── characters.json            # 基础角色 ID、日文名、星级与已核对卡池字典
├── name-map.base.json         # 预置离线角色译名基线
├── auth/                      # 客户端版本配置、99 路协议编码表与 RSA 公钥
├── android/                   # Android C++ 只读内存读取器源码及预编译二进制
├── adb/                       # 内置 Windows 版 Android SDK Platform-Tools
├── desktop/                   # Electron 桌面壳、窗口自适应规则与打包配置
├── ui/                        # 前端页面、样式、交互脚本、ECharts 5.4.3 与图标
├── scripts/                   # 依赖引导、PyInstaller spec 与发布构建脚本
├── tests/                     # 登录、会话、查询、配置与更新自动化单元测试
└── licenses/                  # 第三方依赖与工具链许可文件
```

### 整体架构

```mermaid
flowchart LR
    Desktop["desktop/main.js / Electron 桌面壳"] --> UI["ui/ 本地 Web 界面"]
    UI --> API["app.py / 127.0.0.1 本地 HTTP 服务"]
    API -->|手动登录| Login["client_login.py + security_worker.py"]
    API -->|凭据更新| Query["server_query.py"]
    Login --> Transport["server_transport.py"]
    Query --> Transport
    Transport --> Server["日服游戏服务器"]
    Login --> Session["client_session.py + secret_store.py"]
    Query --> Session
    API -->|备用初始化 / 进程提取| Readers["ba_gacha.py / session_capture.py / adb_capture.py + reader.cpp"]
    Readers --> Store["history_store.py / 归一化与去重"]
    Query --> Store
    Login --> Store
    Mapper["name_mapper.py / 角色与译名映射"] --> Store
    Store --> API
```

### 桌面壳与后端入口

- **[`desktop/main.js`](./desktop/main.js) 与 [`desktop/window-size.js`](./desktop/window-size.js)**：Electron 启动时先获取单实例锁并将浏览器数据目录定向到 `work/browser`，随后拉起打包后的 `BlueArchiveBackend.exe` 并等待其写出 `127.0.0.1` 随机端口地址。渲染窗口启用 `contextIsolation` 与 `sandbox` 并禁用 `nodeIntegration`，外链仅放行本仓库、数据来源与协议页面；窗口初始尺寸由 `initialSize` 根据当前屏幕工作区自适应计算，软件更新触发时监听重启标记文件并协调退出。
- **[`backend_entry.py`](./backend_entry.py) 与 [`runtime_paths.py`](./runtime_paths.py)**：`backend_entry.py` 根据命令行参数分别进入本地界面服务、PC 募集采集 `--capture-only`、PC 会话提取 `--session-only`、官方安全组件子进程 `--security-cookie` 以及更新安装 `--apply-update`，未捕获异常写入 `work/backend-error.log`。`runtime_paths.py` 将打包只读资源根 `sys._MEIPASS` 与用户可写目录 `APP_ROOT` 彻底分离。

### 完整登录链路、协议传输与安全组件隔离

- **登录流程与 ProofToken 求解 — [`client_login.py`](./client_login.py)**：登录前读取 PC 客户端 `globalgamemanagers` 核对版本号，拉取官方 `Prod-Audit` 网关与业务服地址并校验域名与路径。随后按 `50002 → 50003 → 官方组件认证 → 1009 → 1002 → 37000 → 37001 → 10020` 依次推进，并在关键节点反复核对 `AccountServerId`。收到 `37000` 下发的 `Question` 与 `Hint` 后，`solve_proof` 在 `Hint & -Hint` 范围内枚举 `Hint | offset`，对十进制字符串的 UTF-16LE 字节计算 MD5 并比对无填充 Base32 摘要，将结果通过 `37001` 提交换取最终 `SessionKey`，完成一次 `10020` 募集历史查询后再将最终会话与凭据落盘。
- **协议白名单与二进制封包 — [`server_transport.py`](./server_transport.py)**：传输层通过 `QueryProtocol` 枚举与 `REQUEST_FIELDS` 白名单严格限定仅允许 6 个登录协议与 `Shop_GachaHistory = 10020`。每个请求先序列化为紧凑 JSON，经 AES-128-CBC 加 PKCS#7 加密并 Gzip 压缩，在压缩密文前拼接 4 字节未压缩密文长度前缀，整段逐字节异或 `0xD9` 后计算多项式 `0x04C11DB7`、初始值为 `0` 的非反射 CRC32。登录协议依据 `crc % 99` 查询 [`auth/protocol-table.json`](./auth/protocol-table.json) 映射协议号，募集历史保持 `10020`；首次与网关握手时使用 [`auth/public-key.pem`](./auth/public-key.pem) 以 RSA-OAEP-SHA1 加密临时 AES 密钥与 IV 随 `ek` 表单域发出，后续请求携带服务端返回的 32 字节包装密钥与 32 字节包装 IV。响应端支持自动识别 Gzip 与 Base64 AES 密文，并持久化维护 `CookieJar`。
- **安全组件进程隔离 — [`security_component.py`](./security_component.py) 与 [`security_worker.py`](./security_worker.py)**：`security_component.py` 从日服 PC 客户端 `BlueArchive_Data/StreamingAssets/Xigncode/` 复制 `.xem` 文件到 `work/security/<hash>/`，通过独立普通用户子进程启动 `security_worker.py`。工作进程主动校验当前非管理员权限，将自身加入限制进程数的 Windows Job Object，动态加载 `x3_x64.xem` 并按序解析导出函数完成初始化、用户信息回调绑定与服务端 Seed 挑战应答，提取前 80 字节返回主进程，并在 `37001` 完成后同步更新用户信息；租约结束时优雅关闭或以 `taskkill /T /F` 彻底回收 PyInstaller 引导父子进程。
- **本地凭据发现 — [`server_credentials.py`](./server_credentials.py)**：扫描已加密保存的凭据、PC 端 `AppData/LocalLow/YostarJP/BlueArchive/YoSDK_UserInfo_jp` 以及 Root 模拟器中的 `/data/user/0/com.YostarJP.BlueArchive/shared_prefs/airisdk_user_info_jp.xml`，读取模拟器的 `/proc/sys/kernel/random/boot_id` 去除同一模拟器的多个 ADB 别名，仅向界面暴露数字账号 ID、来源标签与本地选择标识。

### 多账号加密会话与查询归一化

- **[`client_session.py`](./client_session.py) 与 [`secret_store.py`](./secret_store.py)**：通过 `crypt32.dll` 的 `CryptProtectData` 与 `CryptUnprotectData` 以当前 Windows 用户范围加密读写 JSON，先写入随机临时文件再原子替换，并调用 `LocalFree` 释放系统缓冲区。每个账号独立存于 `data/private/sessions/<账号ID>.bin`，同时兼容读取旧版 `data/private/client-session.bin` 并在核对 `AccountServerId` 后自动迁移至对应账号路径。
- **[`server_query.py`](./server_query.py)**：`query` 加载选中账号的加密会话后向 `Shop_GachaHistory` 发送单条业务请求，无论成功与否都在 `finally` 中回写更新后的请求计数与 Cookie。`recruited_ticks` 通过纯整数运算把 ISO 时间字符串精确转换为 100 纳秒单位的 `.NET ticks`，避免浮点精度损失；`history_document` 为服务端省略的零值补齐 `SeqInBatch = 0`。

### 只读内存读取与 IL2CPP 校验

- **Windows 快照读取 — [`ba_gacha.py`](./ba_gacha.py) 与 [`session_capture.py`](./session_capture.py)**：均通过 Toolhelp32 定位唯一的 `BlueArchive.exe`，提权后调用 `PssCaptureSnapshot` 与 `PssQuerySnapshot` 克隆只读虚拟地址空间快照，通过 `VirtualQueryEx` 与 `ReadProcessMemory` 扫描私有内存区域，结束后调用 `PssFreeSnapshot` 释放。`ba_gacha.py` 校验 `global-metadata.dat` 魔数 `0xFAB11BAF`、版本 `38`/`39`、类型表步长 `82` 与 `GachaHistoryDB` 的 5 个字段名，再沿 `GachaInfoObject` 偏移 `0x28` 读取 `List<GachaHistoryDB>` 完整数组。`session_capture.py` 则定位 `GameSessionManager`、`AccountInfo` 与 `SessionKey`，从密钥持有对象偏移 `0x10`、`0x18`、`0x20` 读取 5、5、6 字节片段拼接为 16 字节 AES 密钥，并组合 IV 与两组 32 字节服务端包装参数，经 DPAPI 加密写回候选文件交由父进程联网验证。
- **Android 模拟器读取 — [`adb_capture.py`](./adb_capture.py) 与 [`android/reader.cpp`](./android/reader.cpp)**：`adb_capture.py` 将内置 ADB 复制到 `work/adb/<hash>/` 稳定运行，解析 MuMu / Nemu 进程对应 `vms/*/configs/vm_config.json` 自动探测端口，通过 `dumpsys activity top` 解析 `com.YostarJP.BlueArchive` 的真实 PID，依次尝试 `uid=0`、`adb root` 与 `su` 获取 Root 后按 ABI 推送 `ba-reader-x86_64` 或 `ba-reader-arm64`。`reader.cpp` 设置 75 秒 `alarm` 超时，解析 `/proc/<pid>/maps` 与 ELF 头，以 `O_RDONLY | O_CLOEXEC` 打开 `/proc/<pid>/mem` 使用 `pread64` 只读扫描，跳过 `dalvik`、`jit-` 与 `/dev/` 映射，兼容 metadata `v29–v39`，通过 `--session` 参数区分会话提取与募集列表提取，读取列表时校验相邻脏标记并在遍历后复核 `Count` 确保数据一致。

### 本地服务、历史仓库与自动更新

- **[`app.py`](./app.py)**：本地 `ThreadingHTTPServer` 仅监听 `127.0.0.1` 随机端口，首页注入 32 字节随机会话令牌 `X-Gacha-Token`，所有 `/api/*` 请求执行 `Host` 头与常量时间令牌校验并附加严格 CSP。单实例由 Windows 命名互斥量保障，前端每 30 秒上报 `/api/client` 心跳并在关闭页面时发送 `/api/close`，无活跃会话且无进行中任务后服务自动退出。提权采集目录 `work/capture-<token>/` 继承应用目录 ACL，确保普通权限界面可正常读取提权子进程写出的结果。
- **[`history_store.py`](./history_store.py) 与 [`name_mapper.py`](./name_mapper.py)**：`HistoryStore` 以 `(RecruitedAtTicks, ShopRecruitId, SeqInBatch)` 去重并计算 `AccountServerId` 绑定的 32 位十六进制 `RecordId`，遇到同键字段冲突直接报错拒绝合并；三星角色配色按角色 ID 持久化，动态生成颜色时通过迭代压暗确保相对白色背景达到 WCAG 4.5:1 对比度。`name_mapper.py` 优先同步 SchaleDB 主站，依次回退 GitHub 镜像、本地 `data/name-map.json` 与预置 `name-map.base.json`，合并时保留既有有效中文译名。
- **[`software_update.py`](./software_update.py)、[`preferences.py`](./preferences.py) 与 [`network.py`](./network.py)**：软件更新优先读取 GitHub Releases 的 `update.json` 以避开匿名 API 速率限制，回退官方 Releases API；下载便携版 exe 后校验 `MZ` 文件头、精确字节数与 SHA-256 摘要，随后复制自身作为独立更新进程，通过 `WaitForSingleObject` 等待主进程、Electron 窗口及便携启动器退出后原子替换目标 exe 并自动重启。所有外部 HTTP 请求均经过 `network.py` 按设置应用直连、系统代理或自定义代理。

## 数据来源

- **募集记录**：来自日服官方服务器募集历史接口或本机运行中的游戏客户端内存缓存，保留游戏内原始时间基准与数字账号 ID。
- **基础角色与卡池字典**：基于 [arisu-archive/bluearchive-data](https://github.com/arisu-archive/bluearchive-data/tree/b1617a749602dacaee7fbb6587794e74c1eb1b98) 日服数据构建，部分近期新角色与 PICKUP 卡池信息经实机核对补充至 [`characters.json`](./characters.json)。
- **角色中文译名**：默认从 [SchaleDB](https://schaledb.com/) 同步简中与日文角色表并以 [SchaleDB GitHub 仓库](https://github.com/SchaleDB/SchaleDB) 作为备用源，离线时使用内置 [`name-map.base.json`](./name-map.base.json)；开启「夏莱＋社区补齐」后，对暂缺译名的新角色额外从 [Bangumi API](https://api.bgm.tv/) 补充简体中文名。
- **开源协议与第三方组件**：
  - 本项目源代码遵循 [MIT License](./LICENSE)。
  - 界面排版与按账号去重思路参考 `star-rail-warp-export` v0.3.2，MIT License。
  - 图表渲染使用 [Apache ECharts](https://echarts.apache.org/) 5.4.3，Apache License 2.0，见 [`ui/ECHARTS_LICENSE.txt`](./ui/ECHARTS_LICENSE.txt)。
  - 内置 ADB 来自 Android SDK Platform-Tools，Apache License 2.0，见 [`adb/NOTICE.txt`](./adb/NOTICE.txt)。
  - Python、cryptography、Android NDK 与 LLVM libc++ 许可文件见 [`licenses/`](./licenses/)；发行压缩包同时附带 Electron 与 Chromium 许可文件。
