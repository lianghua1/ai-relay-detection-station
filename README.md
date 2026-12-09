# 检测站 · AI API 中转站检测工作台

> **把 13 个开源 AI API 中转站检测项目，整合成一个统一启动菜单 + 统一报告中心 + 统一网页发起检测的本地工作台。**

> **AI API Relay Detection Station** — a local-first workbench unifying 13 open-source AI API relay
> detection tools into one launcher, report center, and web-based detection console.

**这是一个个人兴趣项目：纯分享、非商业。** 欢迎学习、参考、fork、提 issue，不需要任何授权或付费。

> ⭐ **如果检测站对你有帮助，欢迎到 [GitHub 仓库](https://github.com/lianghua1/ai-relay-detection-station) 点个 Star。** 你的 Star 是这个个人项目持续跟进 13 个上游、维护整合层的动力。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue.svg)](#环境要求)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![GitHub stars](https://img.shields.io/github/stars/lianghua1/ai-relay-detection-station?style=social)](https://github.com/lianghua1/ai-relay-detection-station)

---

## 目录

- [这是什么](#这是什么)
- [为什么需要它（设计动机）](#为什么需要它设计动机)
- [核心特性](#核心特性)
- [检测项目一览（13 个）](#检测项目一览13-个)
- [工作原理与架构](#工作原理与架构)
- [快速开始](#快速开始)
- [报告中心使用指南](#报告中心使用指南)
- [目录结构](#目录结构)
- [桌面客户端](#桌面客户端)
- [在线体验与部署](#在线体验与部署)
- [本地 HTTP 接口](#本地-http-接口)
- [开发指南](#开发指南)
- [常见问题 FAQ](#常见问题-faq)
- [免责声明](#免责声明)
- [许可证与上游致谢](#许可证与上游致谢)

---

## 这是什么

**检测站**不是一个检测算法，而是一个**整合层（integration layer）**。

AI API 中转站（API relay）市场里存在大量"模型掺假 / 降级 / 截断 / 计费造假"的情况：你付费买的是 `claude-sonnet-4-5`，实际可能被路由到便宜的小模型；你请求 8K 上下文，实际服务端只给你 4K；SSE 流里的字段被偷偷改写；`usage` 里的 token 数是编的。社区里已经有非常多优秀的开源检测工具，每个都能从某个角度发现问题——但它们分散在不同仓库、不同技术栈（Python / Node / Go / Bun）、不同端口、不同输出格式，逐个安装启动、逐个看报告非常麻烦。

**检测站做的事情就是把这些工具整合到一起**：

- **统一入口**：一个 `启动菜单.bat`，选编号进入任意检测项目；
- **统一报告中心**：自动扫描所有项目的产出报告（JSON / JSONL / Markdown / TXT / HTML），用一个网页统一展示、结构化渲染、横向对比；
- **统一发起检测**：在报告中心网页里填 Base URL / API Key / 模型，勾选要跑的项目，就能直接调用各项目的 CLI，报告自动入库；
- **统一归档**：报告按 `分类/项目` 自动归档到报告库，支持备注、标记误报、删除、单份/批量导出。

> 本仓库只包含**整合层代码**（报告中心 + 启动菜单 + 文档 + 上游拉取脚本 + 示例报告）。
> 13 个检测项目的源码**不在本仓库内**，由 `scripts/setup-upstreams.ps1` 从各自官方仓库拉取——原因见[许可证与上游致谢](#许可证与上游致谢)。

---

## 为什么需要它（设计动机）

### 1. 中转站作弊是跨层面的，没有单一神器

一个中转站可能在多个层面做手脚，而不同工具只能覆盖其中一部分：

| 作弊层面 | 典型手法 | 对应检测思路 |
|---|---|---|
| **身份层** | 用便宜模型冒充贵模型、同族降级 | Tokenizer 指纹、整数分布指纹、能力探针、模型自述、回答分布比对 |
| **协议层** | 截断上下文、SSE 字段改写、思维签名缺失、`stop_reason` 造假 | 与官方 API 基线逐字段对账 |
| **计费层** | `usage` 虚报、输入输出 token 数量缩水 | 重复请求差值、本地 tokenizer 复算、计费一致性校验 |
| **链路层** | 注入系统提示、改写工具调用、错误信封泄漏上游信息 | 多步链路审计、故障注入、错误响应分析 |
| **基础设施层** | 网关、上游框架、代理层特征暴露 | HTTP 指纹识别、响应头分析 |

所以**必须把多个工具组合起来看**，单一工具的"通过"不能证明清白，多工具结论一致才更有说服力。检测站的价值就是让这种"组合检测"变得可执行。

### 2. 为什么坚持"本地优先"，而不是做成 SaaS

- **API Key 安全**：检测必须使用你的真实 API Key。任何中转 SaaS 都意味着 Key 要经过第三方服务器，风险不可控。检测站的所有服务只监听 `127.0.0.1`，Key 只在你的本机内存/本机加密文件中。
- **成本透明**：检测本身非常烧 token（例如 LLMprobe 单轮约 50 万 token）。本地执行，费用直接走你自己的 API 账户，没有中间商加价。
- **结果可信**：检测报告保存在你自己的报告库里，不被平台筛选或篡改。

### 3. 为什么报告中心是一个独立服务

早期报告中心挂在 dubias 的 Vite dev server 上，需要先跑 `sync-data`（约 19MB 派生库）再起前端，冷启动一分多钟，而且和 dubias 的版本强绑定。

现在的报告中心是**零第三方依赖的 Python 标准库服务**（`http.server`），冷启动约 3 秒，前端是单文件 `index.html`（无构建步骤）。它只做三件事：扫描报告库、提供查询接口、执行检测任务。这样即使某个上游项目升级或损坏，报告中心本身不受影响。

### 4. 为什么默认检测强度是「标准」

`quick / standard / full` 三档强度会改变各检测工具的请求数量与参数。默认选择 **standard（标准）**，是因为它与历史报告使用的参数一致——**红黑榜的分数趋势只有在参数相同的前提下才有可比性**。如果默认值改成快速或完整，新旧报告的分数就会混在一起，趋势图会失真。需要省钱时手动选「快速」，需要更精确时手动选「完整」。

### 5. 为什么报告要统一结构化，而不是直接贴原文

13 个工具的输出格式差异极大：LLMprobe 是 94 条探针的嵌套 JSON，relaycheck 是 4 组 13 项的结构化结果，api-relay-audit 是 12 条 flags，ccfingerprint 是 Markdown 表格……直接把原文贴出来，用户根本没法快速判断。

报告中心把报告解析成统一的 **`✓ / ! / ✗` 逐项清单 + 分数环 + 关键指标条**，点任意一行可以展开原始 `evidence`，同时保留「原文」切换。这样既能快速扫结论，也能随时核对证据。

---

## 核心特性

### 统一启动菜单

`启动菜单.bat` 提供 13 个项目的编号菜单，也支持直接进入任意项目目录双击 `启动.bat`。不需要记住每个项目的启动方式。

### 报告中心（核心）

- **自动扫描**：递归扫描站内所有项目的报告文件（JSON / JSONL / Markdown / TXT / HTML），统一成卡片列表；
- **四种视图**：
  - **按目标**：把同一 `端点 + 模型` 的报告聚成一张卡，显示各工具结论和总体判定（取最严重）；
  - **按报告**：按时间倒序的完整报告列表；
  - **红黑榜**：按 `端点 + 模型` 聚合排名，给出中位分、跨工具结论芯片、分数趋势小图；
  - **失败项排行**：汇总所有 JSON 报告的逐项结果，按「这一项在几份报告里挂过」排序，可一路下钻到原始证据；
- **结构化详情**：JSON 抽成逐项检测清单，Markdown 真渲染表格/标题/列表，其余格式回落原文；
- **报告消费**：单份导出 HTML、当前筛选列表批量导出 HTML 合集（上限 80 份）、同目标报告对比、备注/标记（已复核 / 误报）、删除；
- **检测记录**：最近 20 次网页发起的检测会话，含每个项目的状态、耗时、摘要；
- **完成通知**：检测在后台跑完且窗口不在前台时，尝试发系统通知并闪动标题。

### 网页发起检测

- 支持全部 13 个项目（其中 3 个是适配项，见下方说明）；
- **项目之间并发执行**，逐项显示状态、耗时和产出文件；
- **多任务并行**：一个检测在跑时，可以再发起新的检测；
- **随时停止**：只停止当前任务，不影响其他任务；
- **检测参数**：协议（auto / openai / anthropic）、强度（quick / standard / full）、申报模型（可选）；
- **模型列表拉取**：填 Base URL / Key 后可一键拉取该站实际提供的模型列表；
- **常用 Key 存档**：可选保存，使用 Windows DPAPI 加密，绑定当前 Windows 账户。

### 自动跟随上游更新

- 报告中心启动后会在后台检查 13 个上游仓库的默认分支（`git ls-remote`，每 6 小时最多一次），不阻塞报告浏览；
- **默认开启自动拉取**：发现新提交就对已安装项目执行 `git pull --depth 1 --ff-only`，遇到浅克隆祖先链缺失时自动 `--deepen` / `--unshallow` 兜底。只快进、不产生合并提交、不覆盖本地改动，失败会保留现有版本并在界面提示；
- **检测任务运行中会暂停更新**，等检测结束后自动继续，避免改到正在执行的代码；
- 页面右上角「上游」可查看每个项目的本地 / 远端提交、手动检查、单项或全部更新，并可在弹层里关闭自动检查 / 自动拉取；
- **只更新源码，不会自动重装依赖或重建二进制**：casbin-gateway / julius（Go exe）和 relaycheck（`dist/cli.js`）会在界面提示「需重建」及构建命令；依赖清单（package.json / requirements.txt / go.mod 等）变化时也会提示「依赖有变」。按对应项目 README 处理后再检测；
- 上游更新可能改变检测参数与结果口径，红黑榜历史分数的可比性需自行留意（默认「标准」强度就是为历史可比性保留的）。

### 桌面客户端（可选）

提供 Tauri 桌面客户端源码（`报告中心/desktop`），安装包约 12MB，复用系统 WebView2，双击即用，无需手动开浏览器。

---

## 检测项目一览（13 个）

按检测原理分为五类。**本仓库不包含以下项目源码**，运行 `scripts/setup-upstreams.ps1` 从官方仓库拉取。

### 01-fingerprint（身份指纹）

| 项目 | 来源仓库 | Star | 许可证 | 检测原理 | 启动方式 |
|---|---|---|---|---|---|
| **dubias** | [Ikaleio/dubias](https://github.com/Ikaleio/dubias) | 3.5k | MIT | 整数分布指纹 + tokenizer 探测 | `启动.bat` → 本地 Web 5173 / CLI |
| **ModelTrace** | [xqy2006/ModelTrace](https://github.com/xqy2006/ModelTrace) | 2.3k | MIT | 三条长整数挑战，多视角归因 | `启动.bat` → 本地网页 7860 |
| **meow** | [chen-006/meow-llm-detector](https://github.com/chen-006/meow-llm-detector) | 1.5k | ⚠️ PolyForm Noncommercial 1.0.0 | 短问题回答分布 vs 维护者基准 | `启动.bat` → 本地网页 8765 |

### 02-hybrid（混合探针）

| 项目 | 来源仓库 | Star | 许可证 | 检测原理 | 启动方式 |
|---|---|---|---|---|---|
| **LLMprobe-engine** | [BazaarLinkorg/LLMprobe-engine](https://github.com/BazaarLinkorg/LLMprobe-engine) | 161 | ⚠️ AGPL-3.0 | 四层探针 96 项，含同族降级识别 | `启动.bat` → CLI |
| **ccfingerprint** | [HoneyMeta/ccfingerprint](https://github.com/HoneyMeta/ccfingerprint) | 81 | MIT | 能力探针 + 本地确定性评分 + drift 监控 | `启动.bat` → CLI |

### 03-protocol（协议对账）

| 项目 | 来源仓库 | Star | 许可证 | 检测原理 | 启动方式 |
|---|---|---|---|---|---|
| **veridrop** | [canarybyte/veridrop](https://github.com/canarybyte/veridrop) | 811 | ⚠️ AGPL-3.0 | 字段 / SSE / 思维签名对账官方基线 | `启动.bat`（CLI）· `启动Web.bat`（8000） |
| **casbin-gateway** | [apache/casbin-gateway](https://github.com/apache/casbin-gateway) | 654 | Apache-2.0 | 主动探测 A–F 真实性评级 + 计费一致性 | `启动.bat` → gateway-probe.exe |

### 04-audit（链路审计）

| 项目 | 来源仓库 | Star | 许可证 | 检测原理 | 启动方式 |
|---|---|---|---|---|---|
| **api-relay-audit** | [toby-bridges/api-relay-audit](https://github.com/toby-bridges/api-relay-audit) | 939 | ⚠️ AGPL-3.0 | 13~14 步审计：注入 / 截断 / 工具改写 | `启动.bat` → CLI |
| **julius**（适配项） | [praetorian-inc/julius](https://github.com/praetorian-inc/julius) | 257 | Apache-2.0 | HTTP 指纹识别 60+ AI 服务，查上游底座 | `启动.bat` → julius.exe |

### 05-others（其它）

| 项目 | 来源仓库 | Star | 许可证 | 检测原理 | 启动方式 |
|---|---|---|---|---|---|
| **stealthprint** | [majiayu000/stealthprint](https://github.com/majiayu000/stealthprint) | 33 | MIT | tokenizer 差异 / 上下文 / 错误信封 | `启动.bat` → CLI |
| **relaycheck** | [YanYunCY/relaycheck](https://github.com/YanYunCY/relaycheck) | 3 | MIT | 行为指纹 + 协议 + 计费 + 上下文 | `启动.bat` → CLI |
| **model-provenance-kit**（适配项） | [cisco-ai-defense/model-provenance-kit](https://github.com/cisco-ai-defense/model-provenance-kit) | 112 | Apache-2.0 | 权重级溯源（原版）；本工作台改为拉模型目录快照 | `启动.bat` → provenancekit.exe |
| **llm-relay-assessment**（适配项） | [AITrustTools/llm-relay-assessment](https://github.com/AITrustTools/llm-relay-assessment) | 12 | 见原仓库 | 100 站测评报告（原版）；本工作台改为生成本轮汇总 | 直接看报告 |

> **关于三个适配项**：它们不是模型掺假判决工具。
> - `julius`：用同一 Key 带 Authorization 头探基础设施（上游框架、网关），判的是「底座是什么」；
> - `model-provenance-kit`：原版只吃本地权重，适配器改为用同一 Key 拉 `/v1/models` 目录快照，仅作溯源参考；
> - `llm-relay-assessment`：原仓库只有 PDF 测评报告，适配器改为在其它项目跑完后生成一份汇总报告。
> 这三类报告在报告库里都带 `adapter` 字段和说明，**请勿当作模型掺假判决**。

---

## 工作原理与架构

```
┌─────────────────────────────────────────────────────────────────┐
│                        浏览器 / 桌面客户端                        │
│                  http://127.0.0.1:8790（仅本机）                   │
└──────────────────────────────┬──────────────────────────────────┘
                               │ HTTP
┌──────────────────────────────▼──────────────────────────────────┐
│                    报告中心 server.py（零第三方依赖）               │
│  ┌─────────────┐  ┌──────────────┐  ┌─────────────────────────┐  │
│  │ 报告扫描器   │  │  HTTP API    │  │  检测执行器（子进程）      │  │
│  │ 扫描报告库   │  │ 查询/管理接口  │  │  并发调度 13 个项目        │  │
│  └──────┬──────┘  └──────────────┘  └───────────┬─────────────┘  │
└─────────┼────────────────────────────────────────┼───────────────┘
          │                                        │
┌─────────▼─────────┐                    ┌─────────▼──────────────────────────┐
│  报告库/<分类>/<项目>/ │                    │  01-fingerprint / 02-hybrid / ...   │
│  JSON / MD / TXT    │                    │  各上游项目的 CLI / 本地服务         │
└─────────────────────┘                    └────────────────────────────────────┘
```

**数据流**：

1. **浏览报告**：`server.py` 每 8 秒缓存扫描一次 `报告库/`，把每个文件解析成统一摘要（标题、项目、目标、模型、分数、结论、时间），前端按视图聚合展示。
2. **发起检测**：前端提交 `{baseUrl, apiKey, model, protocol, mode, claimedModel, projects}` → `server.py` 为每个项目构造独立子进程（调用上游 CLI 或本地 HTTP 服务）→ 报告写入 `报告库/<分类>/<项目>/` → 前端轮询状态。
3. **并发模型**：不同检测项目之间并行；同一检测会话内可取消；多个检测会话可同时存在（`_DETECTS` / `_DETECT_CANCEL` 独立管理）。
4. **Key 生命周期**：默认只在内存中；用户明确点「保存」后才写入 `报告中心/profiles.json`，Windows 下用 DPAPI 加密；检测报告只保留 `sk-…xxxx` 指纹，不写明文。

---

## 快速开始

### 环境要求

| 组件 | 版本 | 用途 |
|---|---|---|
| **Windows** | 10 / 11 | 主支持平台（DPAPI、命名互斥体、启动脚本） |
| **Python** | 3.10+ | 报告中心（零第三方依赖） |
| **Node.js** | 18+ | LLMprobe-engine、ccfingerprint、relaycheck 等 |
| **Go** | 1.21+ | casbin-gateway、julius 编译 |
| **Bun**（可选） | 1.1+ | dubias 前端 |
| **Git** | 2.30+ | 拉取上游项目 |

> 报告中心本身只需要 Python；其他工具链取决于你想启用哪些检测项目。

### 第一步：克隆本仓库

```bash
git clone https://github.com/lianghua1/ai-relay-detection-station.git
cd ai-relay-detection-station
```

> 建议把仓库放在一个**路径较短、无空格**的目录，例如 `D:\ai-relay-detection-station`。报告中心通过「仓库根目录」的相对路径定位报告库与上游项目。

### 第二步：拉取上游检测项目

```powershell
# PowerShell（推荐）
powershell -ExecutionPolicy Bypass -File scripts/setup-upstreams.ps1
```

或双击 `scripts/setup-upstreams.bat`。

脚本会按 `upstreams.json` 清单，把 13 个项目以 `--depth 1` 克隆到对应的分类目录：

```
01-fingerprint/dubias
01-fingerprint/ModelTrace
01-fingerprint/meow
02-hybrid/LLMprobe-engine
02-hybrid/ccfingerprint
03-protocol/veridrop
03-protocol/casbin-gateway
04-audit/api-relay-audit
04-audit/julius
05-others/stealthprint
05-others/relaycheck
05-others/model-provenance-kit
05-others/llm-relay-assessment
```

已存在的目录会跳过，不会覆盖你的修改。更新上游：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/update-upstreams.ps1
```

也可以直接打开报告中心，点右上角「上游」检查/更新；报告中心启动后默认会自动检查并拉取已安装项目的上游更新（只快进，可在弹层内关闭）。

### 第三步：安装各项目依赖

各上游项目的依赖差异较大，无法用一个脚本覆盖所有情况。请参考每个项目目录下的 `README.md` / `requirements.txt` / `package.json`。常用的初始化命令：

```bash
# Python 项目（建议使用共享虚拟环境）
python -m venv _env
_env\Scripts\pip install -r 02-hybrid/LLMprobe-engine/requirements.txt

# Node 项目
cd 02-hybrid/ccfingerprint && npm install
cd 05-others/relaycheck && npm install

# Go 项目（需要 Go 工具链）
cd 03-protocol/casbin-gateway && go build -o gateway-probe.exe ./...
cd 04-audit/julius && go build -o julius.exe ./...
```

> **提示**：只想先看看界面？直接跳到第四步即可——报告中心自带 11 份示例报告，无需安装任何上游项目也能启动和浏览。

### 第四步：启动

**方式 A：启动菜单（推荐）**

双击仓库根目录的 `启动菜单.bat`：

```
================= 检测站 =================
  0  报告中心网站 (一键全检 + 所有项目报告汇总)  <-- 主入口

 1  dubias Web + CLI    (3.5k, integer fingerprint)
 2  ModelTrace          (2.3k, 7860 web)
 3  meow                (1.5k, 8765 web)
 ...
```

选 `0` 进入报告中心；选其他数字进入对应项目。

**方式 B：直接启动报告中心**

双击 `报告中心/启动.bat`，或命令行：

```bash
python 报告中心/server.py
```

浏览器会自动打开 `http://127.0.0.1:8790`。关闭时直接关掉命令行窗口（服务进程会随窗口结束）。

**启动失败排查**：

- 日志：`data/report-center.log`
- 端口占用：默认 8790，可通过环境变量 `REPORT_CENTER_PORT` 修改；
- 单实例：Windows 下用命名互斥体保证只跑一个实例；已在运行时会直接打开已有页面。

---

## 报告中心使用指南

### 发起检测

1. 右上角点击「**发起检测**」；
2. 填写 **Base URL**（例如 `https://api.example.com/v1`）和 **API Key**；
3. 点「**拉取模型**」，从该站实际提供的模型列表中选择（也可手动输入）；
4. 选择 **协议**、**强度**、**申报模型**（均可选默认值）；
5. 勾选要运行的检测项目（默认全选）；
6. 点「**开始检测**」。

检测过程中可以：

- 查看每个项目的状态、耗时、产出文件；
- 点「**停止**」取消当前任务（只影响当前会话）；
- 在运行中继续发起新的检测（多任务并行）；
- 报告列表顶部会出现独立的「正在检测」任务卡片，完成后自动刷新。

### 检测参数说明（以及为什么这样设计）

| 参数 | 可选值 | 说明 | 设计原因 |
|---|---|---|---|
| **协议** | `auto` / `openai` / `anthropic` | 请求格式。ccfingerprint、veridrop、casbin-gateway、dubias 会用到 | 不认识的站选 `auto`；**Anthropic 原生中转必须显式选 `anthropic`**，否则请求格式不同会直接失败或产生误判 |
| **强度** | `quick` / `standard` / `full` | 请求数量与检测深度。映射：ccfingerprint `--quick`、api-relay-audit `--fast-context`、relaycheck `--samples 8/12/24`、meow 档位 | 默认 `standard` 是为了**与历史报告参数一致**，保证红黑榜分数趋势可比；`quick` 省一半左右请求，`full` 更准更贵 |
| **申报模型** | 文本（默认同请求模型） | 声明"这个站声称自己是什么模型" | 只有怀疑「宣称 A、实际 B」的降级时填写；LLMprobe 和 meow 会用它做身份判定 |

> ⚠️ **成本提醒**：检测会消耗你填写的 API Key 额度。LLMprobe-engine 单轮约 50 万 token；默认全选时请先确认余额。建议使用**低额度、可撤销**的测试 Key。

### 四种视图

| 视图 | 适合场景 |
|---|---|
| **按目标** | 同一个中转站跑过多个工具，想一眼看出各工具结论是否一致 |
| **按报告** | 按时间浏览全部报告，找最近一次检测结果 |
| **红黑榜** | 横向比较多个中转站/模型：中位分排名、趋势图、跨工具结论 |
| **失败项排行** | 找出某家站反复挂掉的检测项（同一项在多份报告里失败才是真正的软肋） |

### 结构化详情

- **JSON 报告**：顶部是分数环 + 关键指标条（首 TOKEN / 总耗时 / 吞吐 / 输入输出 tokens）；下方是 `✓ / ! / ✗` 逐项清单（LLMprobe 94 条探针、relaycheck 4 组 13 项、api-relay-audit 12 条 flags 等），点任意一行展开原始 `evidence`（含模型实际回答）。
- **Markdown 报告**：真渲染标题、表格、列表、代码块、引用。
- **其他格式**：回落到原文。随时可切「原文」查看未处理文件。

### 报告管理

- **导出**：详情内「导出 HTML」生成独立 HTML（样式内联、不依赖本机服务）；工具栏「导出当前列表」把当前筛选结果（最多 80 份）合成一个 HTML 合集。
- **同目标对比**：自动找同一 `端点 + 模型` 下最近的一份报告（同项目优先），并排显示摘要、关键指标和逐项状态差异（变好 / 变差 / 无变化）。
- **备注/标记**：详情顶部可写备注、标记「已复核」或「误报」；数据存在 `report-meta.json`，**不修改报告原文**。
- **删除**：仅允许删除报告库内的报告，同名配套文件一起删除，需连点两次确认。

### Key 安全设计

- **默认不落盘**：不点「保存当前」，Key 只存在内存中，进程退出即失；
- **保存时加密**：Windows 下用 **DPAPI（CryptProtectData）** 加密写入 `报告中心/profiles.json`，文件绑定当前 Windows 账户——拷贝到其他机器或其他用户都无法解密；
- **非 Windows 不保存**：Docker / Codespaces / Linux 下没有 DPAPI，出于安全考虑会**直接拒绝保存 Key 存档**（避免 base64 伪加密误导）；如确需开启，可设置 `REPORT_CENTER_ALLOW_INSECURE_PROFILES=1`（不推荐）；
- **报告不留明文**：检测报告只保留 `sk-…xxxx` 指纹；
- **环境变量优先**：ccfingerprint / api-relay-audit / relaycheck 通过环境变量传递 Key；LLMprobe-engine / stealthprint / dubias / veridrop / casbin-gateway / julius 不支持环境变量，Key 会短暂出现在进程命令行（本机单用户可接受，多用户服务器请勿使用）。

---

## 目录结构

```
ai-relay-detection-station/
├── README.md                     # 本文件
├── LICENSE                       # MIT（仅覆盖本仓库整合层代码）
├── 启动菜单.bat                   # 统一启动菜单（Windows）
├── upstreams.json                # 13 个上游项目的清单（目录/仓库/许可证）
│
├── 报告中心/                      # 核心：统一报告中心
│   ├── server.py                 # 零第三方依赖 Python 标准库服务
│   ├── index.html                # 单页前端（无构建步骤）
│   ├── 启动.bat                   # Windows 启动脚本
│   └── desktop/                  # Tauri 桌面客户端源码（可选）
│       ├── package.json
│       ├── scripts/              # 构建脚本
│       └── src-tauri/            # Rust 源码与图标
│
├── 报告库/                        # 报告归档（仅含示例报告）
│   ├── 01-fingerprint/
│   ├── 02-hybrid/
│   ├── 03-protocol/
│   ├── 04-audit/
│   └── 05-others/
│
├── scripts/
│   ├── setup-upstreams.ps1       # 拉取 13 个上游项目
│   ├── setup-upstreams.bat       # PowerShell 包装
│   └── update-upstreams.ps1      # 更新上游项目
│
├── docs/
│   ├── architecture.md           # 架构与关键设计决策
│   ├── deployment.md             # 在线体验 / 云服务器部署指南
│   └── index.html                # GitHub Pages 项目介绍页
│
├── .devcontainer/                # GitHub Codespaces 一键体验
├── Dockerfile                    # 云服务器 / 容器部署
├── docker-compose.yml
└── .github/workflows/            # CI 与 GitHub Pages
```

> 运行 `setup-upstreams.ps1` 后，13 个上游项目会出现在 `01-fingerprint/` ~ `05-others/` 对应目录下；本仓库自带 `报告库/` 示例报告可直接浏览。

---

## 桌面客户端

`报告中心/desktop` 是可选桌面客户端（Tauri 2 + Rust + WebView2）：

- 安装包约 **12MB**（复用系统 WebView2，无需额外运行时）；
- 启动时自动拉起内置 sidecar（`report-center.exe`，监听 `127.0.0.1:8790`），退出时自动结束；
- 无边框网页体验，双击图标即用。

构建（Windows）：

```powershell
cd 报告中心/desktop
npm install
powershell -ExecutionPolicy Bypass -File scripts/build-client.ps1
```

输出：`src-tauri/target/x86_64-pc-windows-gnu/release/bundle/nsis/检测站报告中心_1.0.0_x64-setup.exe`

> 构建脚本中的工具链路径（llvm-mingw）和代理设置是作者本机环境示例，请按自己的环境调整。
> **注意**：客户端内置的 sidecar 是**构建时快照**。修改 `server.py` 后必须重新执行 `build-client.ps1`，客户端才会生效。

---

## 在线体验与部署

详细的部署方案见 [docs/deployment.md](docs/deployment.md)，这里先回答最常被问到的：

### GitHub 能直接提供云服务器吗？

**不能**。GitHub 本身不卖云服务器，但提供了三个相关能力：

| 能力 | 能做什么 | 适合本项目的程度 |
|---|---|---|
| **GitHub Pages** | 纯静态网站托管（HTML/CSS/JS） | ⭐⭐ 只能放项目介绍页和截图，**无法运行 Python 报告中心** |
| **GitHub Codespaces** | 云端 Linux 开发容器，可在浏览器里运行完整项目，端口可转发 | ⭐⭐⭐⭐⭐ **最接近"GitHub 自带云服务器"**：一键启动报告中心；在线版自动安装 ccfingerprint / relaycheck 两个轻量项目，可真实检测 |
| **GitHub Actions** | 定时/事件触发的 CI 任务 | ⭐ 不能当常驻网站服务器 |

### 方案一：GitHub Codespaces（推荐，零成本体验）

本仓库内置 `.devcontainer` 配置，支持一键创建：

👉 **直接打开：<https://codespaces.new/lianghua1/ai-relay-detection-station>**

或手动操作：

1. 打开上面的链接后，会先看到 **Create a new codespace** 创建页（这是正常的，不是最终页面）；
2. 保持默认配置，点击 **Create codespace**，等待容器创建（首次约 1-2 分钟，会自动拉取 ccfingerprint / relaycheck 并安装依赖）；
3. 创建完成后，报告中心会自动在 8790 端口运行并弹出预览；没有自动弹出时，在 **Ports** 面板点开 8790 即可。

> 免费额度：GitHub 个人账户每月通常有 120 core-hours（以 GitHub 当前政策为准）。
> 在线体验版自动安装 **ccfingerprint / relaycheck** 两个轻量检测项目，可以直接填写自己的 API Key 真实发起这两项检测；其余 11 个项目依赖体积较大，请按[快速开始](#快速开始)在本机安装。

### 方案二：云服务器（长期在线网站）

如果需要 7×24 小时对公网提供演示，需要购买云服务器（阿里云 / 腾讯云 / 华为云轻量应用服务器，2 核 4G 起即可），使用本仓库的 `Dockerfile` / `docker-compose.yml` 部署。

`docker-compose.yml` 默认只把 8790 映射到宿主机 `127.0.0.1`（不是公网网卡），容器内监听 `0.0.0.0` 仅用于 Docker 端口转发；公网访问必须经过 Nginx 反向代理并加认证（见 [docs/deployment.md](docs/deployment.md)）。

> ⚠️ **强烈建议只部署「只读示例报告浏览」模式**，不要向公网开放检测功能：
> - 检测接口会携带用户填写的 API Key，公网多用户环境存在泄露风险；
> - 服务器会请求用户提交的任意 Base URL，存在 SSRF 风险；
> - 检测消耗大量 token，容易被滥用；
> - 本项目的设计前提是"本机单用户"，不是多租户 SaaS。
>
> 具体的安全加固与部署步骤见 [docs/deployment.md](docs/deployment.md)。

### 方案三：GitHub Pages（项目介绍页）

`docs/index.html` 是一个纯静态项目介绍页，仓库已配置 `.github/workflows/pages.yml`，推送后在仓库 **Settings → Pages** 中选择 **GitHub Actions** 即可自动发布：

```
https://lianghua1.github.io/ai-relay-detection-station/
```

---

## 本地 HTTP 接口

报告中心只监听 `127.0.0.1`，接口仅供本机前端与桌面客户端调用。所有接口都会校验 `Host` / `Origin` / `Sec-Fetch-Site` 与 `Content-Type`，只接受本机同源请求，防止恶意网页盲发删除/检测请求以及 DNS rebinding 读取 Key：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/reports` | 扫描并返回全部报告摘要 |
| GET | `/api/reports/detail?id=...` | 单份报告原文 |
| POST | `/api/reports/batch` | 批量取原文（跨报告统计用） |
| POST | `/api/reports/meta` | 保存备注 / 标记 |
| POST | `/api/reports/delete` | 删除报告库内报告 |
| POST | `/api/open` | 在资源管理器中定位报告文件（Windows） |
| GET | `/api/detect/projects` | 可网页发起的检测项目清单 |
| POST | `/api/detect/start` | 发起检测 |
| GET | `/api/detect/status` | 检测会话状态 |
| POST | `/api/detect/cancel` | 停止检测会话 |
| GET | `/api/profiles` | 常用 Key 存档列表 |
| POST | `/api/profiles/save\|delete\|touch` | 存档管理 |
| POST | `/api/models` | 拉取站点模型列表 |
| GET | `/api/health` | 健康检查 |

---

## 开发指南

### 报告中心（Python）

- 单文件 `报告中心/server.py`，**零第三方依赖**，只用 Python 标准库；
- 修改后直接重启进程即可（Windows 下注意单实例互斥体，先关旧进程）；
- 语法检查：`python -m py_compile 报告中心/server.py`；
- 快速自检：启动后访问 `http://127.0.0.1:8790/api/health`。

### 前端（HTML）

- 单文件 `报告中心/index.html`，无构建步骤，直接改直接刷新；
- 样式与脚本内联，便于分发。

### 桌面客户端（Tauri）

见[桌面客户端](#桌面客户端)章节。

### 提交前检查

```powershell
# 语法检查
python -m py_compile 报告中心/server.py

# 确认没有把真实报告或 Key 存档提交进去
git status
```

仓库的 `.gitignore` 已排除 `_env/`、`_tools/`、`data/`、`profiles.json`、`report-meta.json`、`node_modules/`、构建产物，以及**报告库中除「示例-*」以外的所有文件**。

---

## 常见问题 FAQ

**Q：为什么仓库里没有那 13 个检测项目的代码？**

A：因为它们的许可证各不相同（MIT / Apache-2.0 / AGPL-3.0 / PolyForm Noncommercial），直接再分发会有合规风险。本仓库通过 `scripts/setup-upstreams.ps1` 从官方仓库拉取，既尊重上游许可证，也方便跟随上游更新。详见[许可证与上游致谢](#许可证与上游致谢)。

**Q：报告中心需要安装什么依赖？**

A：只需要 Python 3.10+，零第三方依赖。只有当你需要真实发起检测时，才需要安装对应上游项目的依赖。

**Q：为什么报告中心默认只监听 127.0.0.1？**

A：因为报告里可能包含 API 端点信息，检测请求需要携带 API Key。默认只允许本机访问是最安全的选择。如需公网访问，请参考 [docs/deployment.md](docs/deployment.md) 并做好认证与隔离。

**Q：检测会花多少钱？**

A：取决于你勾选的项目和强度。LLMprobe-engine 单轮约 50 万 token；其他项目通常几十次到几百次请求。建议先用 `quick` 强度、只勾选 1-2 个项目试跑，用低额度 Key。

**Q：为什么默认全选 13 个项目？**

A：因为完整检测需要多工具交叉验证。但全选成本较高，你可以按需取消勾选。默认全选是为了让用户"先看到全貌"，再自己决定取舍。

**Q：Windows 换行符会不会破坏 dubias 的数据文件？**

A：会。dubias 的 `.gitattributes` 会把 `data/unified_reference.jsonl` 转成 CRLF，导致 SHA 校验失败。setup 脚本已处理该情况（在 `.git/info/attributes` 添加 `data/** -text` 并从 git blob 恢复原始文件）。

**Q：这是商业项目吗？可以商用吗？**

A：不是商业项目，这是作者的个人兴趣分享，免费、无任何商业目的。本仓库的整合层代码采用 MIT 协议，可自由使用、修改、分发；但集成的上游项目许可证各不相同（meow 使用 PolyForm Noncommercial 1.0.0，禁止商业使用；LLMprobe-engine / veridrop / api-relay-audit 是 AGPL-3.0），如果你要把整个工作台用于商业场景，请自行逐一核对上游许可证。

**Q：怎么判断一个 AI API 中转站是否掺假或降级？**

A：单一工具只能覆盖一个层面。建议组合检测：tokenizer / 整数分布指纹查身份，协议对账查 SSE 与思维签名，
计费校验查 usage 虚报；多工具结论一致才更可信。检测站可以一次发起组合检测并汇总到同一份报告里横向对比。

**Q：支持哪些中转站和模型？**

A：兼容 OpenAI 与 Anthropic 请求格式的站点都可以检测，模型以站点实际提供的 `/v1/models` 列表为准；
Anthropic 原生中转记得在发起检测时显式选择 `anthropic` 协议。

---

## 免责声明

- 本项目仅用于**合法授权的 API 质量检测与学术研究**，请勿用于攻击、破坏或任何违法用途；
- 所有检测结果**仅供参考**，指纹结果是证据不是身份证明。建议固定模型、参数、题集，在低峰/高峰各跑一轮再下结论；
- 检测会消耗你自身的 API 额度并产生费用，请使用低额度、可撤销的测试 Key；
- 本项目与所有上游项目作者无隶属关系；上游项目的版权与许可证归各自作者所有；
- 使用本项目造成的任何直接或间接损失，作者不承担责任。

---

## 许可证与上游致谢

### 本仓库许可证

本项目是一个**个人非商业分享项目**。本仓库的**整合层代码**（报告中心 `server.py` / `index.html`、启动菜单、脚本、文档）采用 [MIT License](LICENSE)。

**注意**：MIT 许可证仅覆盖本仓库内由本项目作者编写的代码。13 个上游检测项目不包含在本仓库中，其版权与许可证归各自作者所有。

### 上游项目许可证汇总

| 项目 | 许可证 | 说明 |
|---|---|---|
| dubias | MIT | 可自由使用、修改、分发 |
| ModelTrace | MIT | 同上 |
| **meow** | **PolyForm Noncommercial 1.0.0** | ⚠️ **禁止商业使用** |
| **LLMprobe-engine** | **AGPL-3.0** | ⚠️ 网络使用也可能触发开源义务 |
| ccfingerprint | MIT | |
| **veridrop** | **AGPL-3.0** | ⚠️ 同上 |
| casbin-gateway | Apache-2.0 | 需保留版权与许可声明 |
| **api-relay-audit** | **AGPL-3.0** | ⚠️ 同上 |
| julius | Apache-2.0 | |
| stealthprint | MIT | |
| relaycheck | MIT | |
| model-provenance-kit | Apache-2.0 | |
| llm-relay-assessment | 见原仓库 | 原仓库未附 LICENSE 文件，请遵循其 README 说明 |

### 特别致谢

感谢以上所有开源项目的作者与维护者。没有他们的工作，就没有这个整合项目。如果你觉得某个检测工具好用，请给原仓库点一个 Star。

---

## 关键词

AI API 中转站检测 · AI 中转站检测工具 · 模型掺假检测 · 模型同族降级检测 ·
上下文截断检测 · SSE 篡改检测 · token 计费检测 · usage 虚报检测 ·
OpenAI 中转站 · Claude 中转站 · Anthropic 中转站 · API 质量检测 ·
LLM API 安全 · model fingerprint · tokenizer fingerprint · API relay checker

---

<p align="center">
  <sub>检测站 · 让 AI API 中转站检测变得可组合、可对比、可追溯</sub>
</p>