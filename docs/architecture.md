# 架构与设计说明

本文说明检测站报告中心的内部结构、关键设计决策与扩展方式。目标读者是想二次开发或排查问题的使用者。

---

## 1. 总体结构

```
┌─────────────────────────────────────────────────────────────┐
│                      表现层（浏览器 / Tauri）                  │
│  index.html：单页应用，无构建步骤，内联样式与脚本               │
└───────────────────────────┬─────────────────────────────────┘
                            │ fetch /api/*
┌───────────────────────────▼─────────────────────────────────┐
│                   服务层（报告中心 server.py）                 │
│                                                             │
│  ┌──────────────┐   ┌──────────────┐   ┌─────────────────┐  │
│  │ ReportScanner │   │  HTTP Router │   │ DetectionEngine │  │
│  │ 扫描 + 解析    │   │ 查询/管理 API │   │ 任务调度/子进程  │  │
│  └──────┬───────┘   └──────────────┘   └────────┬────────┘  │
│         │ 8s 缓存                                 │            │
│  ┌──────▼───────┐                        ┌───────▼────────┐  │
│  │  报告库/       │                        │ 上游项目 CLI    │  │
│  │  JSON/MD/TXT  │                        │ / 本地服务       │  │
│  └──────────────┘                        └────────────────┘  │
└─────────────────────────────────────────────────────────────┘
```

**单进程、多线程**：`ThreadingHTTPServer` 处理并发请求；检测任务在独立线程中调度，子进程通过 `subprocess` 启动。没有任何第三方框架，便于分发与运行。

---

## 2. 报告扫描器

### 扫描范围

从 `STATION_ROOT`（默认是仓库根目录）递归向下，最大深度 7 层，跳过：

- 依赖与工具目录：`node_modules`、`_env`、`_tools`、`.git`、`dist`、`build`、`.cache`
- 源码子目录：`web`、`docs`、`data`、`holdout`、`sdk`、`cli`、`shared`、`worker`、`api`、`assets`
- 报告中心自身：`报告中心`
- 缓存与虚拟环境：`__pycache__`、`.venv`、`venv`、`site-packages`、`coverage`、`.next`

### 文件识别

- 扩展名：`.json` / `.jsonl` / `.md` / `.markdown` / `.txt` / `.html` / `.htm`
- 文件名或所在目录命中 `report|检测报告|检测结果|结论|reports|results|报告库` 等关键词
- 排除文档类：`technical`、`readme`、`changelog`、`contributing`、`license`、`notice`、`seed`、`fixture.example`
- 单文件上限 4MB；读取失败会在前端显示「N 处报告读取异常」

### 缓存

扫描结果缓存 8 秒（`_CACHE_TTL`）。用户点击「重新扫描」会强制刷新。缓存避免每次请求都遍历整个报告库（报告多时 I/O 开销明显）。

### 统一摘要模型

每份报告被解析成统一结构：

```json
{
  "id": "相对路径",
  "file": "文件名",
  "project": "所属项目",
  "category": "分类",
  "title": "标题",
  "target": "端点 + 模型",
  "model": "模型",
  "verdict": "pass / fail / unknown",
  "score": 94,
  "mtime": "2026-12-09T00:00:00",
  "format": "json / markdown / text / html",
  "adapter": "适配项标记（可选）"
}
```

解析器会对常见报告格式做字段猜测（`verdict` / `score` / `model` / `endpoint` 等），并递归处理嵌套 JSON（`data.result` 之类的包装层）。

---

## 3. 检测执行器

### 项目定义

`DETECT_PROJECTS` 列表定义每个项目的：

- `id` / `group` / `cost` / `about`：前端展示用；
- `cwd`：相对 `STATION_ROOT` 的工作目录；
- `build` 或 `runner`：执行策略；
- `timeout`：单项超时（秒）；
- `ext`：产出报告扩展名；
- `adapter`：适配项说明（可选）。

### 两种执行策略

1. **build 型**：构造命令行，启动上游 CLI，采集 stdout/stderr，把输出写成报告文件；
2. **runner 型**：自定义 Python 函数（如 meow 需要先启动本地 HTTP 服务、轮询结果；julius / model-provenance-kit / llm-relay-assessment 是纯适配逻辑）。

### 并发与取消

- 每个检测会话（session）维护独立的项目状态字典；
- 不同项目间并发执行；同一会话内点击「停止」会把 `_DETECT_CANCEL[session]` 置位，执行器在每个可中断点检查；
- 多个会话可以同时运行（例如先跑 A 站的快速检测，再开 B 站的全量检测）；
- 子进程句柄记录在 `_DETECT_PROCS`，取消时终止。

### 超时策略

不同项目耗时差异巨大，统一超时会必然误杀：

| 项目 | 超时 |
|---|---|
| LLMprobe-engine | 3600 秒（实测单次 36~46 分钟） |
| api-relay-audit | 1800 秒（14 步审计，历史 8~18 分钟） |
| ModelTrace / veridrop | 1200 秒 |
| 其余 | 900 秒或更短 |

超时时会在摘要中附带子进程最后一段输出，便于诊断。

---

## 4. Key 与敏感数据

| 位置 | 内容 | 保护方式 |
|---|---|---|
| 内存 | 当前检测使用的 Key | 不落盘；检测结束随会话销毁 |
| `报告中心/profiles.json` | 用户主动保存的 Key 存档 | Windows DPAPI 加密，绑定当前账户；非 Windows 默认**拒绝保存**（避免 base64 伪加密）；显式设置 `REPORT_CENTER_ALLOW_INSECURE_PROFILES=1` 才会降级 |
| 报告文件 | Key 指纹 | 只写 `sk-…xxxx`，不写明文 |
| 进程命令行 | Key（LLMprobe / stealthprint / dubias / veridrop / casbin-gateway / julius） | 这些上游工具不支持环境变量；本机单用户场景可接受，多用户服务器请勿使用 |

**设计取舍**：DPAPI 不可用时不再默认退化为 base64，而是拒绝保存 Key 存档——宁可少一个便利功能，也不给用户"看起来加密了、实际只是混淆"的错觉。真正的安全边界是"只在本机使用"。

---

## 5. 单实例与端口

- 默认监听 `127.0.0.1:8790`；
- Windows 下使用命名互斥体 `Local\ReportCenter_8790`，保证只有一个进程；
- 启动时先探测端口，若已被占用则直接打开页面；
- 环境变量：
  - `REPORT_CENTER_PORT`：端口（默认 8790）
  - `REPORT_CENTER_HOST`：监听地址（默认 127.0.0.1；Docker 容器内用 0.0.0.0，但只映射到宿主回环）
  - `REPORT_CENTER_ALLOWED_HOSTS`：允许的 Host / Origin 列表（默认 `127.0.0.1,localhost,::1`，逗号分隔；反向代理场景显式加入域名）
  - `REPORT_CENTER_STATION_ROOT`：站点根目录（默认仓库根目录）
  - `REPORT_CENTER_DATA_DIR`：数据目录（profiles / 日志）

---

## 6. 前端设计

`index.html` 是单文件应用，无构建步骤：

- 纯原生 JavaScript，无框架依赖；
- 内联 CSS，深色主题；
- 路由通过 URL hash / 状态切换；
- 视图层：按目标 / 按报告 / 红黑榜 / 失败项排行；
- 详情渲染器按文件格式分派：JSON → 结构化清单；Markdown → 简易渲染器；其他 → 原文 `<pre>`；
- HTML 导出：把当前 DOM 的样式与内容序列化成一个独立 HTML 文件。

**为什么不用 React/Vue**：报告中心是本地工具，单文件、零构建能最大限度降低安装门槛；分发时只需复制 `server.py` + `index.html` 两个文件即可运行。

---

## 7. 适配项设计

三个适配项把"只适用于特定形态"的上游工具改造成统一接口：

### julius（基础设施指纹）

- 原工具：Go 编写的 HTTP 指纹识别器，扫描 60+ AI 服务特征；
- 适配：用同一 Base URL + Authorization 头探测，把结果写成 JSON；
- 报告标注 `adapter: http-fingerprint`，**不是模型真假判定**。

### model-provenance-kit（模型目录快照）

- 原工具：需要本地模型权重做溯源分析；
- 适配：用同一 Key 请求 `/v1/models`（或 `/models`），记录目录快照；
- 报告标注 `adapter: api-catalog-probe`，**不能判定掺假**。

### llm-relay-assessment（本轮汇总）

- 原仓库：一份 PDF 测评报告，无 CLI；
- 适配：在当前会话其他项目完成后生成一份汇总 JSON；
- 报告标注 `adapter: batch-summary`，**不是检测结果**。

---

## 8. 扩展新检测项目

1. 在 `DETECT_PROJECTS` 中添加项目定义（`id`、`cwd`、`timeout`、`ext`、`about`）；
2. 实现 `build` 函数（返回命令行参数数组）或 `runner` 函数
   （签名：`(ctx, out_path, node, py, timeout, should_cancel, register_proc)`）；
3. 如果项目需要安装依赖，在 README 与 setup 文档中补充；
4. 在 `upstreams.json` 添加对应的上游仓库；
5. 测试：`/api/detect/projects` 能看到新项目，`/api/detect/start` 能跑通并写出报告。

---

## 9. 已知限制

- **Windows 优先**：DPAPI、命名互斥体、`explorer /select` 均为 Windows 特有；Linux / Docker 下这些功能会退化或跳过；
- **单用户设计**：没有认证、没有多租户隔离，不应直接暴露到公网；
- **检测依赖上游项目**：未执行 `setup-upstreams.ps1` 时，报告中心只能浏览示例报告；
- **报告解析是启发式的**：上游报告格式变化可能导致字段识别失败，此时会回落显示原文。