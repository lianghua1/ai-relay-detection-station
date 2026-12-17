# 检测站 · 报告中心

把 `D:\检测站` 下所有检测项目产出的报告集中到一个网页里浏览、筛选、对比，并可以直接从网页发起新一轮检测。

零第三方依赖：后端只用 Python 标准库，前端是单个 `index.html`（无 CDN、无构建步骤，断网可用）。

## 组成

| 路径 | 作用 |
|---|---|
| `server.py` | 本地 HTTP 服务（默认 `127.0.0.1:8795`），扫描 / 解析 / 判定 / 发起检测 / 上游版本检查 |
| `index.html` | 单文件前端，界面与所有交互逻辑 |
| `desktop/` | 可选的 Tauri 桌面壳：侧栏窗口 + 打包成安装包的 sidecar |
| `tests/test_server.py` | 标准库 unittest 冒烟测试，临时目录造数据，不碰真实报告 |
| `profiles.json` | 常用 Key 存档，API Key 用 Windows DPAPI 加密（绑定当前用户） |
| `report-meta.json` | 报告备注 / 标记，按报告相对路径存，不写进报告原文 |

数据侧：扫描根目录默认取 `server.py` 的上一级（即 `D:\检测站`），报告从 `报告库/` 与各项目输出目录里按文件名/目录名规则识别；`node_modules`、`_env`、`.trash` 等一律跳过。

## 按型号默认勾选

发起检测时不再默认全选。前端把当前模型发给 `GET /api/detect/support?model=...`，后端读本地参考库后给每个项目分四级：

| 级别 | 含义 | 默认勾选 |
|---|---|---|
| `exact` | 本地库里有这个型号的参考样本 | 是 |
| `generic` | 不依赖型号库的协议 / 审计 / 计费 / 适配项目 | 是 |
| `family` | 只有同族参考（如只有 GPT / GPT-6.1），没有该型号样本 | 否 |
| `none` | 本地库没有该型号，也没有同族参考 | 否 |

`dubias` / `ModelTrace` 读 `data/unified_bank.json`；`meow` 读 `benchmarks/index.json`；`ccfingerprint` 读 `src/dataset.json` 的身份规则。模型 ID 会先归一（去 `openai/` 前缀、`:free` 后缀、日期后缀）。用户手动点过项目后不再自动改选；换模型会重新按新模型默认勾选。旁边的「只选有样本」可一键缩到仅 `exact` 项目。

## 跑起来

```bat
启动.bat                 :: 优先用 ..\_env\Scripts\python.exe，起服务并打开页面
```

或直接：

```bat
python server.py --no-browser --station-root D:\检测站
```

已装桌面版时，双击桌面快捷方式即可（客户端会自动拉起 sidecar，关窗口时一并结束）。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 报告中心页面 |
| GET | `/api/reports?force=1` | 全部报告摘要（`force=1` 跳过 8 秒缓存） |
| GET | `/api/reports/detail?id=` | 单份报告原文 |
| POST | `/api/reports/batch` | 批量取原文 `{"ids": [...]}`，上限 80 份 / 32MB |
| POST | `/api/reports/meta` | 保存备注 / 标记 `{"id","note","flag"}` |
| POST | `/api/reports/delete` | 移入 `报告库/.trash/`（不是物理删除） |
| POST | `/api/open` | 在资源管理器中定位报告文件 |
| GET | `/api/detect/projects` | 可发起的检测项目清单 |
| GET | `/api/detect/support?model=...` | 按型号返回各项目的参考样本支持级别与默认勾选建议 |
| GET | `/api/detect/status` | 最近检测会话与实时状态 |
| POST | `/api/detect/start` / `cancel` | 发起 / 停止检测 |
| GET/POST | `/api/profiles`、`save`、`delete`、`touch` | Key 存档 |
| POST | `/api/models` | 拉取站点模型列表 |
| GET | `/api/upstreams?remote=1` | 上游项目本地/远端版本 |
| POST | `/api/upstreams/update` | 对已安装上游执行 `git pull --ff-only` |
| POST | `/api/open-url` | 用系统浏览器打开外链（只允许 http/https） |
| GET | `/api/health` | 端口、根目录、缓存与鉴权状态 |

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `REPORT_CENTER_PORT` | `8795` | 监听端口 |
| `REPORT_CENTER_HOST` | `127.0.0.1` | 监听地址；改成 `0.0.0.0` 前先读下一节 |
| `REPORT_CENTER_STATION_ROOT` | `server.py` 上一级 | 扫描根目录 |
| `REPORT_CENTER_DATA_DIR` | 源码模式取脚本目录 | `profiles.json` / `report-meta.json` 放哪 |
| `REPORT_CENTER_ALLOWED_HOSTS` | `127.0.0.1,localhost,::1` | 允许的 Host / Origin，支持 `*.example.com` 通配，供反代使用 |
| `REPORT_CENTER_TOKEN` | 空 | 访问令牌；配了之后所有 `/api/*` 都要带 `X-Report-Token` 或 `?token=` |

## 安全边界

- 只接受本机 Host / Origin 的请求（含 `Sec-Fetch-Site` 校验），挡住 DNS rebinding 与跨站盲发。
- 报告中转的 id 是 base64 的相对路径，解码后再用 `realpath` 兜一次，绝对路径、`..`、非报告扩展名一律拒绝。
- 报告正文插入页面前统一经 `esc()` / `mdInline()` 转义；响应头带 CSP，禁止一切外部来源。
- 删除是**移动**到 `报告库/.trash/<时间戳>/`，保留库内相对路径，可手工恢复；只允许删报告库内的文件。
- API Key 用 DPAPI 加密；DPAPI 不可用时退化为 base64（仅混淆），`enc` 字段会标成 `b64`。
- **对外暴露前必读**：`REPORT_CENTER_HOST=0.0.0.0` 或反代出去后，`/api/models` 等于开放任意出网请求、
  `/api/detect/start` 等于开放跑检测、`/api/upstreams/update` 等于开放 `git pull`、
  `/api/reports/delete` 等于开放删文件、`/api/reports/meta` 等于开放改备注、`/api/open` 等于开放调资源管理器。
  没设 `REPORT_CENTER_TOKEN` 时这六个端点会自动拒绝外部调用（只读接口保持开放）；
  要完整可用就设上令牌，然后用 `http://<域名>/?token=<令牌>` 打开一次页面，前端会记到 localStorage。

## 测试

```bat
python -m unittest discover -s tests -v
```

覆盖：id 编解码与路径穿越、结论归一（含否定句 / 维度名 / 冲突子句）、JSON/Markdown 报告解析、解析缓存复用、
结论统计口径、删除进回收站、型号支持分级、令牌保护端点、HTTP 层（CSP 头 / Host 校验 / 令牌）。

## 打包桌面版

```powershell
# 1) 打 sidecar（PyInstaller onefile，index.html 会被内嵌）
powershell -File desktop\scripts\build-sidecar.ps1

# 2) 打客户端与安装包（Tauri，需 Rust 与 NSIS）
cd desktop
npm install
npx tauri build
```

产物在 `desktop/src-tauri/target/release/bundle/`；`desktop/build` 与 `src-tauri/target` 是中间产物，可以随时删。
