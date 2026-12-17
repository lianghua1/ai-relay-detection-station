# 检测站

AI API 中转站模型掺假 / 降级检测工具集。按检测原理分五类，全部拉取到本机 D 盘，双击 `启动菜单.bat` 选编号，或进任意项目目录双击 `启动.bat`。

> ⭐ 如果检测站帮到你，欢迎去 [GitHub 点个 Star](https://github.com/lianghua1/ai-relay-detection-station)。

整理日期：2026-12-06（报告中心 2026-12-09 加入上游自动更新）

## 项目一览

| 目录 | 项目 | Star | 怎么判断掺假 | 启动方式 |
|---|---|---|---|---|
| 01-fingerprint/dubias | Ikaleio/dubias | 3.5k | 整数分布指纹 + tokenizer 探测 | `启动.bat` → 本地 Web 5173 / CLI |
| 01-fingerprint/ModelTrace | xqy2006/ModelTrace | 2.3k | 三条长整数挑战，多视角归因 | `启动.bat` → 本地网页 7860 |
| 01-fingerprint/meow | chen-006/meow-llm-detector | 1.5k | 短问题回答分布 vs 维护者基准 | `启动.bat` → 本地网页 8765 |
| 02-hybrid/LLMprobe-engine | BazaarLinkorg/LLMprobe-engine | 161 | 四层探针 96 项，含同族降级识别 | `启动.bat` → CLI |
| 02-hybrid/ccfingerprint | HoneyMeta/ccfingerprint | 81 | 能力探针 + 本地确定性评分 + drift 监控 | `启动.bat` → CLI |
| 03-protocol/veridrop | canarybyte/veridrop | 811 | 字段 / SSE / 思维签名对账官方基线 | `启动.bat`（CLI）· `启动Web.bat`（8000） |
| 03-protocol/casbin-gateway | apache/casbin-gateway | 654 | 主动探测 A–F 真实性评级 + 计费一致性 | `启动.bat` → gateway-probe.exe |
| 04-audit/api-relay-audit | toby-bridges/api-relay-audit | 939 | 13 步审计：注入 / 截断 / 工具改写 | `启动.bat` → CLI |
| 04-audit/julius | praetorian-inc/julius | 257 | HTTP 指纹识别 60+ AI 服务，查上游底座 | `启动.bat` → julius.exe |
| 05-others/stealthprint | majiayu000/stealthprint | 33 | tokenizer 差异 / 上下文 / 错误信封 | `启动.bat` → CLI |
| 05-others/relaycheck | YanYunCY/relaycheck | 3 | 行为指纹 + 协议 + 计费 + 上下文 | `启动.bat` → CLI |
| 05-others/model-provenance-kit | cisco-ai-defense/model-provenance-kit | 112 | 权重级溯源（不是 API 黑盒） | `启动.bat` → provenancekit.exe |
| 05-others/llm-relay-assessment | AITrustTools/llm-relay-assessment | 12 | 100 站测评报告，非工具 | 直接看 PDF |

**已按要求移除**：`hanlinwenyuan/hlwy-ai-checker` —— 它必须先填官方 API Key 做基线标定，没有官方 Key 用不了。

**未纳入**：FlashProve（停更、不接受贡献）、LLMmap（2025-07 后停更），以及一批 1–2 star 的零散项目。

## 本机环境：全部装好

- 系统：Python 3.13.14 · Node 22.23.4 · npm 10.9.9 · git 2.55
- 共享 Python 环境：`_env\`（Flask / click / numpy / scipy / httpx / keyring / veridrop[web] / **torch 2.15.0+cpu** / transformers / pandas / pyarrow / cisco-ai-provenance-kit）
- 工具链全在 `_tools\`，**不污染系统 PATH**：
  - `_tools\bun\bun.exe` — Bun 1.4.5，dubias 依赖与本地 Web
  - `_tools\go\bin\go.exe` — Go 1.27.4
  - `_tools\gopath\`、`_tools\gocache\` — Go 模块与编译缓存
- 已编译二进制：
  - `03-protocol\casbin-gateway\gateway-probe.exe`
  - `04-audit\julius\julius.exe`
- Node 依赖已本地安装：LLMprobe-engine、ccfingerprint、relaycheck
- dubias 数据已同步（195 批参考、3529 样本），本地 Web 实测 `http://127.0.0.1:5173` 返回 200

**Windows 换行符坑已处理**：dubias 仓库的 `.gitattributes` 会把 `data/unified_reference.jsonl` 转成 CRLF，导致 SHA 校验失败。已在 `.git/info/attributes` 加 `data/** -text` 并从 git blob 恢复原始文件。后续 `git pull` 不会重犯。

**一个小遗留**：dubias 的 `docs` 子项目用别名 `fumadocs-ui`（`npm:@fumadocs/base-ui`），Bun 1.4.5 在 Windows 上链接该包失败。已从 npm 手动补包到 `node_modules`，但 **docs 文档站构建未验证**——不影响检测 CLI、本地 Web 和所有其他项目。

## 报告中心（独立服务，2026-12-09 更新）

**最简启动**：双击桌面 `检测站报告中心.bat`，服务起来后浏览器自动打开 `http://127.0.0.1:8790`。也可以在 `D:\检测站` 下双击 `启动菜单.bat` 选 **0**，或直接双击 `报告中心\启动.bat`。

**单实例**：三个入口共用 `报告中心\启动.bat` 的逻辑。已在运行就只开浏览器，不会起第二个进程（靠 Windows 命名互斥体 `Local\ReportCenter_8790` 保证，并发双击实测只留一个监听）。启动日志写在 `D:\检测站\data\report-center.log`，起不来先看它。

**为什么独立**：原版挂在 dubias 的 Vite dev server 上，要先跑 `sync-data`（19MB 派生库）再起 Vite，冷启动一分多钟，且和 dubias 版本绑定。现在是一个零第三方依赖的 Python 标准库服务，冷启动约 3 秒。

- **实现**：`报告中心\server.py`（扫描 + HTTP 接口 + 检测执行器）+ `报告中心\index.html`（单页前端，无构建步骤）。
- **发起检测（网页直跑）**：右上角「发起检测」→ 填 Base URL / API Key → 点「拉取模型」从该站实际提供的模型列表里选（也可手填）→ 选协议 / 强度 / 申报模型 → 勾选项目 → 开始。模型选定后先查各上游本地参考库：有该型号样本的、以及不依赖型号库的通用项目默认勾选；只有同族参考或没有样本的项目默认不选，可手动补选。**项目之间并发**，逐项显示状态、耗时和产出文件，可随时「停止」当前任务；运行中还可以再发起新检测，多任务并行。报告列表顶部会出现独立的「正在检测」任务卡片，跑完自动刷新列表。
  - 支持全部 13 个项目：`dubias` / `ModelTrace` / `meow` / `LLMprobe-engine` / `ccfingerprint` / `veridrop` / `casbin-gateway` / `api-relay-audit` / `julius` / `stealthprint` / `relaycheck` / `model-provenance-kit` / `llm-relay-assessment`。后三者是适配项（`julius` 探基础设施、`model-provenance-kit` 拉模型目录、`llm-relay-assessment` 生成本轮汇总），报告里标了 `adapter`，别当模型掺假判决看。
  - **协议**（自动 / OpenAI 兼容 / Anthropic Messages）：ccfingerprint、veridrop、casbin-gateway、dubias 用到。不认识的站选「自动」；Anthropic 原生中转要选 Anthropic，否则可能直接失败或误判。
  - **强度**（快速 / 标准 / 完整）：映射到 ccfingerprint `--quick`、api-relay-audit `--fast-context`、relaycheck `--samples 8/12/24`、meow 档位等。默认「标准」与历史报告参数一致，保证红黑榜的分数趋势可比；「快速」省一半左右请求，「完整」更准更贵。
  - **申报模型**（可选）：默认同请求模型。检测「宣称 A、实际 B」的降级时填这里，LLMprobe 和 meow 会用它做身份判定。
  - Key 不写进报告。点「＋ 保存当前」才会存进 `报告中心\profiles.json`，用 Windows DPAPI 加密（绑定当前 Windows 账户，文件拷到别的机器或别的用户读都解不开）；不点就只在内存里，进程退出即失。`ccfingerprint` / `api-relay-audit` / `relaycheck` 走环境变量；`LLMprobe-engine` / `stealthprint` 这两个工具不支持环境变量，key 会短暂出现在进程命令行里（本机单用户可接受）。
  - **会消耗你的 API 额度**，用的是你填的 key。LLMprobe 单轮约 50 万 token，默认全选时注意成本。
- **常用 Key 存档**：检测弹层最上面一行是存档芯片，点一下就把该存档的 Base URL / Key / 模型填进表单，不用每次重填。删存档要连点两次 `×`（第一次变红显示「删?」），避免误删。弹层打开时如果表单是空的，会自动填入最近用过的那个。
- **红黑榜视图**：按 `端点 + 模型` 聚合后排名，给出**中位分**（比平均分稳，一次异常不带偏）、跨工具结论芯片、以及分数趋势小图。趋势图的横轴是全部报告的真实先后，有分数的连成折线，没分数的是底部灰点——不会把 5 份报告缩成 2 个点。可切「最可疑」/「分数高」两种排序。纯示例目标默认隐藏。
- **失败项排行视图**：把所有 JSON 报告的逐项结果汇总，按「这一项在几份报告里挂过」排序——同一项在多份报告里反复挂，才是这家站真正的软肋。顶部按工具给出失败数（如 `LLMprobe-engine 94 项 ✗10 !1`）。**点任意失败项行会展开它出现在哪些报告里，再点具体报告直接打开详情**，从统计一路下钻到原始证据。只统计有逐项结果的 JSON 报告；Markdown 报告表头不统一，`✗` 有时表示「坦诚未知」而非失败，硬算会误导，所以不纳入。
- **按目标视图**：工具栏「按目标」把同一 `端点 + 模型` 的报告聚成一张卡，显示各工具结论和该目标的总体判定（取最严重）。一个中转站跑多个工具，一眼就能看出结论是否一致。真实目标排在前，纯示例目标和「未标注目标」排在后面。
- **结论筛选**：可按「仅看有问题 / 仅看无异常 / 仅看未判定」过滤，配合目标视图快速定位可疑站。
- **自动扫描**：遍历 `D:\检测站` 下所有项目产出的报告（JSON / JSONL / Markdown / TXT / HTML），统一成卡片列表，按时间倒序，支持项目筛选、真实/示例筛选、关键词搜索，点卡片看详情。
- **结构化详情**（默认视图）：不再把报告当纯文本贴出来，而是按内容分派渲染。
  - JSON：抽逐项检测结果成 `✓ / ! / ✗` 清单——LLMprobe 的 94 条探针、relaycheck 的 4 组 13 项、api-relay-audit 的 12 条 flags 都直接可读，点任意一行展开该条的原始 `evidence`（含模型实际回答）。顶部是分数环 + 关键指标条（首 TOKEN / 总耗时 / 吞吐 / 输入输出 tokens），数组里的耗时取中位并标注。
  - Markdown：真渲染标题、表格、列表、代码块、引用。ccfingerprint 的 5 张探针表不再是 `| ... |` 竖线。
  - 其余格式回落到原文。随时可切「原文」看未经处理的文件。
- **报告导出**：详情里点「导出 HTML」把当前报告（结构化或原文视图）存成一个独立 HTML 文件，样式内联、不依赖本机服务，可直接发群或给卖家对质；工具栏「导出当前列表」把当前筛选结果（最多 80 份）合成一个 HTML 合集，方便整批存档。
- **同目标报告对比**：详情里点「对比同目标」，自动找同一 `端点 + 模型` 下最近的一份报告（同项目优先），并排显示两份摘要、关键指标和**逐项状态差异**（变好 / 变差 / 无变化），用来判断某次异常是偶发波动还是持续问题。
- **报告管理**：详情顶部可给报告写备注、标记「已复核」或「误报」（存在 `report-meta.json`，不改报告原文）；卡片上会显示对应徽章，方便筛掉误报。详情右上角「删除」连点两次确认，删除只允许发生在报告库内。
- **检测记录与通知**：右上角「检测记录」列出最近 20 次网页发起的检测会话（含已完成的），展开可看每个项目的状态、耗时、摘要，报告生成后可直接点「查看」。检测在后台跑完且窗口不在前台时，会尝试发系统通知并闪动标题。
- **扫描错误提示**：报告文件读取失败时，统计区下方会显示「N 处报告读取异常」，点开可看到具体文件和原因，不再静默跳过。
- **归档目录**：`D:\检测站\报告库\<分类>\<项目>\`。网页检测产出的报告自动落在这里；手动丢文件进来点「重新扫描」也会出现。
- **示例数据**：报告库里预置了 11 份示例报告，卡片上标了「示例」徽章。**示例不是真实检测结果。**
- **实测（2026-12-09）**：扫描命中 65 份（11 示例 + 54 真实），0 读取错误；13 个项目可网页发起；检测参数（协议/强度/申报模型）、报告备注/标记、删除、单份与批量 HTML 导出、同目标对比、失败项下钻均通过浏览器交互验证；桌面客户端安装包已用 build-client.ps1 重新打包。
- **本地接口**：`/api/reports`、`/api/reports/detail?id=...`、`/api/reports/batch`（批量取原文，跨报告统计用）、`/api/reports/meta`（备注/标记）、`/api/reports/delete`（删除报告库内报告）、`/api/open`、`/api/models`（拉模型列表）、`/api/detect/projects`、`/api/detect/start`、`/api/detect/status`、`/api/detect/cancel`、`/api/profiles` + `/api/profiles/save|delete|touch`（常用 Key 存档）、`/api/health`。只监听 `127.0.0.1`，不出本机。
- 扫描时跳过 `node_modules`、`_env`、`_tools`、`docs`、`data`、`报告中心` 等目录，以及 README / TECHNICAL_REPORT 这类项目文档。
- **上游自动更新（2026-12-09 新增）**：报告中心启动后自动检查 13 个上游仓库（`git ls-remote`，每 6 小时最多一次），默认对已安装项目执行 `git pull --depth 1 --ff-only`，遇到浅克隆祖先链缺失会自动补深 / 解除 shallow，只快进、不产生合并提交。本地有未提交改动的项目会安全跳过并在界面提示（例如 npm 改过 package-lock.json）。检测任务运行中暂停更新，结束后自动继续。右上角「上游」可查看逐项本地/远端版本、手动检查、单项或全部更新，并可关闭自动检查 / 自动拉取。**只更新源码，不会自动重装依赖或重建二进制**：casbin-gateway / julius（Go exe）和 relaycheck（`dist/cli.js`）会提示「需重建」及命令，依赖清单变化会提示「依赖有变」，按项目 README 处理后才能让检测真正用上新版。
- **与旧版的关系**：dubias 的 `#/reports` 路由还在，但已不是主入口；它的「一键全检」只覆盖 dubias 自己的检测引擎，新版报告中心这 13 个项目是直接调各项目的 CLI / 本地服务适配器。

## 旧版报告中心（dubias 前端，保留）

入口 `http://127.0.0.1:5173/#/reports`，需先启动 dubias 本地 Web。

- **自动检测闭环**：报告中心点「发起自动检测」直达 dubias 的 API 模式（`/?mode=api`），填 Base URL / Key / 模型，自动发题、自动评分——**不用手动和 AI 对话再粘贴答案**。检测完成后在结果页右上角「⋯」菜单点「存入报告中心」，报告自动写入报告库。
- **一键全检**：报告中心点「一键全检」，填一组 Base URL / Key / 模型，勾选项目，串行调用全部 13 个项目，跑完的报告自动写进报告库。无需逐个打开项目、无需手动粘贴。Key 只经本地进程参数和环境变量传递，报告里只留 `sk-…xxxx` 指纹，绝不落明文。
  - 可选「快速 / 标准 / 完整」强度；可随时点「停止」，当前项目在本轮请求后终止。
  - **不是 13 个都在判模型掺假**，三个适配项目要看清：
    - `julius`：用同一 Key 带 Authorization 头探基础设施（上游框架、网关），判的是「底座是什么」。
    - `model-provenance-kit`：原版只吃本地权重，改成用同一 Key 拉 `/v1/models` 目录快照，仅作溯源参考。
    - `llm-relay-assessment`：原仓库只有 PDF 测评报告，改成等其它项目跑完后生成一份汇总报告。
  - 报告库里这三个项目的报告都标了 `adapter` 字段和说明，别当判决看。
- **本地接口**：`/api/reports`（扫描列表）、`/api/reports/detail?id=...`（单份原文）、`/api/reports/save`（检测结果入库）、`/api/batch/start` + `/api/batch/status` + `/api/batch/cancel`（一键全检），挂在 Vite dev/preview 中间件上，不转发、不出本机。保存接口拒绝路径穿越，只接受简单文件名。
- **已端到端验证（2026-12-06）**：用 relaycheck 自带的本地 mock 端点跑批量检测，`relaycheck` + 两个适配项目全部 `ok`，报告正常入库、网站接口可读；key 在报告里只留 `sk-…xxxx` 指纹，无明文残留；测试报告已清理。前端 `bun x tsc --noEmit` 零错误。

## 免部署的在线版

不想装环境可以直接用（注意 Key 会经过对方服务器，meow 在线版报告公开）：

- meow：https://meowllm.top
- dubias：https://lm.ikale.io
- veridrop：https://veridrop.app
- LLMprobe-engine：https://bazaarlink.ai/probe

## 使用提醒

1. **只用低额度、可撤销的测试 Key**。检测本身会烧 token：veridrop 完整检测约 $0.012，meow 建议 128 次请求，LLMprobe-engine 96 项探针，gateway-probe 约 20 次请求。
2. **别把 Key 提交进 git**，这些项目目录都是 git 仓库。
3. **指纹结果是证据不是身份证明**。固定模型 / 参数 / 题集，低峰高峰各跑一轮再下结论。
4. 所有项目均以 `git clone --depth 1` 拉取。更新优先用报告中心右上角「上游」（自动检查/拉取）；命令行可运行 `scripts\update-upstreams.ps1`，或双击 `启动菜单.bat` 选 `S`。浅克隆的新提交会被 git 误判为分叉，脚本/报告中心已用 `--deepen` / `--unshallow` 兜底。
