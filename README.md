# BPA700 血压计自动校准工具

> 当前版本 **v1.6.0** · Windows 10/11 · Python + PySide6 + BPA700 SDK

面向血压计产线的上位机工具：通过 BPA700 压力控制器提供标准气压源，配合串口协议完成血压计压力传感器的**自动化校准、静态压测试、慢气阀测试**，并输出可追溯的 PDF / Excel 报告。所有功能集成在一个单窗口界面内，通过左侧导航切换。

![自动化校准](docs/自动化校准.png)

## 功能一览

| 导航项 | 功能说明 | 报告 |
| --- | --- | --- |
| 自动化校准 | 勾选压力点后全自动加压、下发校准指令、回读比对与判定 | PDF |
| 半自动校准 | 逐点人工确认，适合调试与异常复现 | PDF |
| 多产品校准 | 最多 4 台血压计并发校准，BPA 单次加压、各设备独立标定 | 单台 PDF + 合并 PDF |
| 慢气阀测试 | 放气速率测试 / 定时压降测试，实时压力曲线 | PDF |
| 静态压测试 | 升压法逐档稳压读数，统计重复性并按新旧标准判定 | PDF + Excel |
| 固件包升级 | 通过串口完成血压计固件升级 | — |
| 串口烧录台 | 频率芯片串口烧录 + 串口助手（收发分色显示） | — |
| 产测调试台 | 产测命令调试、原始帧与日志查看 | — |

## 界面预览

### 自动化校准

勾选压力点（默认覆盖常见校准档位），自动完成「读 MAC → 逐点加压 → 防错校验 → 下发标定 → 回读比对 → 泄压 → 退出产测」全流程，表格实时显示每点 BPA 实际压力、样机读数与偏差，末列给出 PASS/FAIL。

![自动化校准](docs/自动化校准.png)

核心防错机制（防止把错误气压写进血压计）：

- 采集极差（最大 − 最小）> 2.0 mmHg：判定气压震荡，直接泄压重试
- 采集均值偏离目标 > 1.5 mmHg：判定未咬合，直接泄压重试
- 单点比对 `|BPA 实际压力 − 样机回读| > 容差`（默认 0.9 mmHg）时自动重试（默认 2 次）

### 静态压测试

升压法逐档独立执行：每个压力档稳压后读取样机 3 次压力值，读数完成立即泄压回 0，再进入下一档；整轮循环结束后统计重复性。

![静态压测试](docs/静态压测试.png)

- 开测前自动执行 BPA700 常压（0 点）校准，校准不通过则不开测
- 稳压时间默认 5 s，循环次数、压力档位、泄气阈值（默认 1.0 mmHg）、停摆自动重连均可配置
- 统计口径：每档 3 次读数求均值与「均值偏差」；按读数位跨循环统计最大偏差、极差、旧标准 `S = R / d₂(n)` 与新标准样本标准差
- 报告含数据统计表、明细数据表、每个循环的压力曲线（时间-压力 + 传感器读数标记点）与「报告解读」（公式与判定规则说明）
- 采样停摆保护：连续 2 s 无新压力数据即判定 BPA 采样停摆，可按配置自动「断开 → 重连 → 重启采样 → 归零确认 → 重新下发当前档」，重连超时（默认 20 s）或归零失败则终止并提示手动处理

### 慢气阀测试

支持「放气速率测试」与「定时压降测试」两种模式，实时绘制压力-时间曲线，测试完成后生成 PDF 报告。

![慢气阀测试](docs/慢气阀测试.png)

### 固件包升级

通过串口对血压计进行固件升级，带进度与日志输出。相关逻辑在项目内副本中独立维护，不修改原始 USB 烧录工具目录。

![固件包升级](docs/固件包升级.png)

### 串口烧录台

频率芯片串口烧录工具与串口助手二合一：支持端口扫描、烧录、CRC 校验，以及串口收发调试（接收与发送内容分色显示，便于区分数据流向）。

![串口烧录台](docs/串口烧录台.png)

### 产测调试台

用于产测协议调试：自定义命令收发、原始帧查看、响应解析与日志留存。

![产测调试台](docs/产测调试台.png)

## 报告输出

所有报告统一输出到「文档」目录下，按 **功能 → 日期** 分层，同一功能同一天的报告归入同一个日期目录：

```text
文档\BPA700测试报告\
├─ 自动化校准\2026-12-25\血压计_0C5A7AAA88E1_20261225_101500.pdf
├─ 半自动校准\2026-12-25\...
├─ 多产品批量校准\2026-12-25\血压计批量校准_20261225_101500.pdf
├─ 静态压测试\2026-12-25\静态压测试报告_BP-2024-001_0C5A7AAA88E1_20261225_101500.pdf / .xlsx
└─ 慢气阀测试\2026-12-25\...
```

- 文档目录不可写时自动回退到 `%LOCALAPPDATA%\BPA_AutoCalibration\BPA700测试报告\...`
- 文件名包含 MAC 与时间戳，避免同名覆盖；界面「打开报告目录」按钮直接打开当天日期目录
- 静态压测试报告同时生成 PDF 与 Excel：PDF 含曲线与报告解读，Excel 与 PDF 数据口径一致（不含曲线）

## 目录结构

```text
bpa_auto_calib/
├─ main.py                  # 程序入口（单实例、异常兜底、强制退出）
├─ version.py               # 版本号唯一来源（界面 / 打包 / 安装包共用）
├─ ui_qt/                   # 界面层：主窗口、各功能页、统一控件与样式
├─ engine/                  # 业务引擎：校准、多产品、静态压、慢气阀、台阶加压
├─ device/                  # 设备层：BPA700 SDK 封装、血压计串口服务、端口黑名单
├─ report/                  # 报告层：PDF/Excel 生成、报告路径统一管理
├─ sdk/                     # BPA700 SDK 依赖（DLL）
├─ vendor/                  # 第三方工具与驱动
├─ config/                  # 运行配置（端口黑名单等）
├─ docs/                    # 界面截图（本文档引用）
├─ tests/                   # 单元测试
├─ tools/                   # 辅助脚本（图标生成、帧/CRC 校验、提交说明生成）
├─ build.py / build.bat     # 打包脚本（单文件 / 目录版 / 安装包）
├─ app.iss                  # Inno Setup 安装包脚本
├─ push.bat                 # 一键提交并推送脚本
└─ requirements.txt
```

## 环境要求

- Windows 10 / 11（64 位）
- Python 3.10 及以上（开发验证 3.12）
- BPA700 压力控制器及配套 SDK（`sdk/`）
- 血压计产测串口设备（USB 转串口）

## 快速开始

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

打包前请确认 `BloodPressureSensorAutoCalibration.spec` 存在（已被 `.gitignore` 例外规则放行）。

## 打包发布

```bat
build.bat single   :: 仅构建单文件 EXE（体积最小，推荐）
build.bat dir      :: 构建目录版 + 安装包
build.bat all      :: 单文件 + 目录版 + 安装包（默认）
```

- 版本号自动读取 `version.py`，无需多处修改
- 产物：`dist_single\`（单文件）、`dist\`（目录版）、`BloodPressureSensorAutoCalibration_Setup_v<版本>.exe`（安装包）
- 安装包在安装前会自动清理残留进程，避免「无法自动关闭应用程序」

## 一键提交并推送（push.bat）

脚本会同时推送到两个仓库：

- GitHub：`https://github.com/lxxvah/bpa_auto_calib.git`（remote 名 `origin`）
- Gitee ：`https://gitee.com/lxxvah/bpa_auto_calib.git`（remote 名 `gitee`）

首次运行会自动 `git remote add origin` / `git remote add gitee`；两个仓库都会先做连通性预检，任一失败不影响另一个，最终汇总结果。

```bat
push.bat                         :: 自动识别改动、生成更新点、提交并推送两个仓库
push.bat "fix: 修复泄压逻辑"      :: 使用自定义标题
push.bat --dry                   :: 只预览生成的更新点，不提交、不推送
push.bat -url ^<地址^>            :: 临时更换 GitHub 仓库地址
push.bat -url2 ^<地址^>           :: 临时更换 Gitee 仓库地址
push.bat -proxy ^<代理地址^>      :: 本次走代理，例如 http://127.0.0.1:7890
```

脚本流程：**双仓库预检 → 暂存 → 生成更新点并提交（无改动则跳过，直接推送已有提交）→ 依次推送 GitHub、Gitee**。

自动生成的提交说明示例：

```text
chore: 自动更新 2026-12-25 11:08

更新点：
- 共 46 个文件：新增 27 / 修改 19 / 删除 0
- 界面交互：about_dialog.py、chip_burn_page.py、deflation_page.py 等 12 个
- 校准引擎：calibrator.py、static_pressure_engine.py、staircase_pressure.py
- 报告生成：html_pdf.py、report_manager.py、report_paths.py
```

推送失败时的排查指引（脚本会自动区分并给出提示）：

| 报错 | 原因 | 处理 |
| --- | --- | --- |
| `Repository not found` | 公开仓库该提示多为**用户名/仓库名与实际不一致**；私有仓库未登录也会返回同一提示 | 到 GitHub 仓库页复制 HTTPS 地址，用 `push.bat -url <地址>` 推送；私有仓库需先配置 PAT 或 Git Credential Manager |
| `Could not connect to github.com:443` / `timed out` | 网络无法直连 GitHub | 用 `push.bat -proxy http://127.0.0.1:7890`，或一次性配置 `git config --global http.proxy http://127.0.0.1:7890` |
| `invalid path 'nul'` | 目录里存在名为 `nul` 的非法文件 | 执行 `del "\\?\<项目路径>\nul"` 后重试 |
| Gitee 提示 `Incorrect username or password (access token)` | Gitee 凭据过期或密码登录已不可用 | 在「Windows 凭据管理器」删除 `gitee.com` 条目，重新运行并输入账号 + 私人令牌（Gitee 设置 → 私人令牌） |

说明：

- 改动按模块归纳（界面交互 / 校准引擎 / 设备通信 / 报告生成 / 配置 / 测试 / 工具 / 文档截图等）
- 远程有新提交导致推送被拒时，会自动 `git pull --rebase` 后重试；冲突需手动解决
- 首次推送需要 GitHub 登录凭据（推荐安装 Git Credential Manager，或使用 Personal Access Token）

## 版本管理

版本号统一维护在 `version.py` 的 `APP_VERSION`，界面标题、关于窗口、打包脚本与安装包均自动读取，请勿在其他位置硬编码版本号。

## 常见问题

| 现象 | 处理方式 |
| --- | --- |
| 日志提示「BPA 采样停摆」 | 启用自动重连时会自动断开重连并归零，无需干预；连续失败请检查 USB 连接或断电重启 BPA700 |
| 扫描不到血压计端口 | 检查 USB 转串口驱动；被拉黑的端口记录在 `config/port_blacklist.json`，可手动删除对应项 |
| 找不到报告文件 | 见「报告输出」章节路径，按功能与日期分层存放 |
| 打包报错缺少 spec 文件 | 确认 `BloodPressureSensorAutoCalibration.spec` 存在且未被 `.gitignore` 忽略 |
| 安装时提示无法关闭程序 | 使用最新安装包（已内置残留进程清理），或手动结束残留进程后重试 |
