# 部署与在线体验指南

本文回答两个问题：

1. **能不能用 GitHub 自带的云资源上线一个网站，让别人测试这个项目？**
2. **如果想 7×24 小时对公网提供演示，应该怎么做？**

---

## 1. 先说结论

| 方案 | 成本 | 能运行报告中心 | 能真实发起检测 | 适合场景 |
|---|---|---|---|---|
| **GitHub Pages** | 免费 | ❌（只能静态 HTML） | ❌ | 项目介绍页、文档站 |
| **GitHub Codespaces** | 免费额度（个人约 120 core-hours/月） | ✅ | ✅（仅 ccfingerprint / relaycheck） | 在线体验界面 + 两个轻量项目真实检测 |
| **GitHub Actions** | 免费额度 | ❌（不能常驻） | ❌ | CI 检查、自动部署 |
| **云服务器（轻量应用服务器）** | 约几十元/月 | ✅ | ⚠️ 技术可行但不建议公开 | 长期在线演示（只读模式） |

**GitHub 本身不提供云服务器**。GitHub 是代码托管平台，附带 Pages（静态托管）、Codespaces（开发容器）、Actions（CI）三类计算能力，但没有可长期运行任意后端服务的"云服务器"产品。

---

## 2. GitHub Codespaces（推荐：零成本让用户体验）

本仓库已内置 `.devcontainer/devcontainer.json`：

### 使用步骤

1. 打开 GitHub 仓库页面（或直接打开 <https://codespaces.new/lianghua1/ai-relay-detection-station>）；
2. 会先看到 **Create a new codespace** 创建页——这是正常步骤，不是最终页面；
3. 保持默认配置，点击 **Create codespace**，等待容器创建（首次约 1-2 分钟，会自动拉取 ccfingerprint / relaycheck 并安装依赖）；
4. 容器启动后，报告中心会自动运行；没有自动弹出预览时，在 **Ports** 面板点开 8790。

### 配置说明

```json
{
  "features": {
    "ghcr.io/devcontainers/features/node:1": { "version": "22" }
  },
  "postCreateCommand": "bash scripts/codespaces-setup.sh",
  "postStartCommand": "cd \"${containerWorkspaceFolder}\" && python 报告中心/server.py --no-browser",
  "forwardPorts": [8790],
  "portsAttributes": {
    "8790": {
      "label": "检测站报告中心",
      "onAutoForward": "openPreview",
      "visibility": "private"
    }
  },
  "remoteEnv": {
    "REPORT_CENTER_ALLOWED_HOSTS": "127.0.0.1,localhost,::1,*.app.github.dev"
  }
}
```

- **visibility: private**：默认只有创建者本人能访问端口。若要分享给别人临时体验，可在 Codespaces 的「Ports」面板把 8790 改为 **Public**，或直接让别人 fork 仓库后创建自己的 Codespace。
- **在线可检测**：`scripts/codespaces-setup.sh` 会自动克隆 ccfingerprint、relaycheck 并安装 ccfingerprint 的运行依赖，因此在线版可以真实发起这两项检测（需要填写自己的 API Key，Key 只在当前 Codespaces 容器内使用，不落盘）。
- **其余项目**：llmprobe、dubias、veridrop 等依赖较重（torch / Go / Bun / 编译产物），不适合在免费的 Codespaces 里全量安装；需要完整 13 项请在本地按 README 快速开始安装，或使用云服务器部署。
- **Host 白名单**：Codespaces 端口转发域名形如 `xxx-8790.app.github.dev`，因此 devcontainer 里用 `REPORT_CENTER_ALLOWED_HOSTS=*.app.github.dev` 放行；本机运行时仍只允许 `127.0.0.1/localhost`。

### 免费额度注意事项

- 个人 GitHub 账户每月通常有 120 core-hours 的 Codespaces 免费额度（以 GitHub 当前政策为准）；
- 用完额度后实例会自动停止；不使用时记得手动 Stop，避免占用额度；
- **注意计费归属**：创建页若提示 `Codespace usage for this repository is paid for by <仓库所有者>`，说明费用算在仓库所有者头上。作为纯分享项目，建议在仓库 **Settings → Codespaces** 里确认访问与计费策略，避免陌生访客消耗你的额度；访客也可以 fork 仓库后在自己的账号下创建 Codespace。

---

## 3. GitHub Pages（项目介绍页）

`docs/index.html` 是纯静态的项目介绍页，不依赖任何后端。仓库已配置 `.github/workflows/pages.yml`，推送到 `main` 后自动部署。

### 首次启用

1. 打开仓库 **Settings** → **Pages**；
2. **Source** 选择 **GitHub Actions**；
3. 等待 `Deploy Pages` 工作流执行完成；
4. 访问 `https://<你的用户名>.github.io/ai-relay-detection-station/`。

> GitHub Pages 只能托管静态文件，**不能运行 `server.py`**。如果需要一个"能点开报告中心"的在线地址，请使用 Codespaces 或云服务器方案。

---

## 4. 云服务器部署（长期在线演示）

### 4.1 推荐配置

- 轻量应用服务器：2 核 CPU / 4GB 内存 / 40GB 磁盘起步；
- 系统：Ubuntu 22.04 / 24.04 LTS；
- 安全组：只开放 22（SSH）和 80/443（HTTP/HTTPS），**不要直接暴露 8790**。

### 4.2 Docker 部署（只读示例报告）

仓库自带 `Dockerfile` 与 `docker-compose.yml`：

```bash
git clone https://github.com/lianghua1/ai-relay-detection-station.git
cd ai-relay-detection-station

# 构建并启动
docker compose up -d --build

# 检查状态
docker compose ps
curl http://127.0.0.1:8790/api/health
```

`docker-compose.yml` 默认只映射到宿主机回环地址（`127.0.0.1:8790:8790`），不会直接暴露到公网。容器内的 `REPORT_CENTER_HOST=0.0.0.0` 仅用于 Docker 端口转发，`REPORT_CENTER_ALLOWED_HOSTS` 默认只允许 `127.0.0.1,localhost`。

如需修改端口或挂载报告目录，编辑 `docker-compose.yml` 后执行 `docker compose up -d`。非 Windows 平台（含容器）出于安全考虑默认**拒绝保存 Key 存档**（没有 DPAPI，避免 base64 伪加密）。

### 4.3 Nginx 反向代理 + HTTPS（强烈建议）

```nginx
server {
    listen 80;
    server_name demo.example.com;

    # 建议加一层基础认证，防止被随意访问
    auth_basic "Detection Station Demo";
    auth_basic_user_file /etc/nginx/.htpasswd;

    location / {
        proxy_pass http://127.0.0.1:8790;
        # 报告中心校验 Host 头：这里固定成 127.0.0.1 即可通过默认白名单；
        # 若要保留域名，需在 docker-compose.yml 设置
        # REPORT_CENTER_ALLOWED_HOSTS: "demo.example.com"
        proxy_set_header Host 127.0.0.1:8790;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

用 `certbot --nginx` 申请 Let's Encrypt 免费证书。

### 4.4 安全清单（务必逐项确认）

- [ ] **只部署只读示例报告模式**：不要把真实报告、真实 Base URL、Key 指纹放进公开实例；
- [ ] **不要向公网开放检测功能**：检测接口需要用户提供 API Key，多用户环境无法隔离；服务器会请求任意 Base URL，存在 SSRF 风险；
- [ ] **不要直连容器端口**：保持 `127.0.0.1:8790:8790` 的回环映射，公网入口只走 Nginx；
- [ ] **不要关闭 Host 校验**：只有明确知道风险时才设 `REPORT_CENTER_ALLOWED_HOSTS=*`；
- [ ] **加认证**：至少 Nginx Basic Auth，最好接 OAuth2 Proxy；
- [ ] **限制访问频率**：Nginx `limit_req`；
- [ ] **容器非 root 运行**（Dockerfile 可进一步加固：创建 `app` 用户）；
- [ ] **只挂载示例报告目录**，不要把本机报告库整个挂进去；
- [ ] **定期更新**：`docker compose pull && docker compose up -d`。

### 4.5 为什么不建议公开"发起检测"

报告中心的设计前提是**本机单用户**：

1. **Key 安全**：检测必须使用真实 API Key；多人共用一台服务器时，Key 在服务端内存中，管理员可读；
2. **SSRF**：`/api/models` 与检测执行器会请求用户提交的 URL，公网环境下可被用来探测内网；
3. **成本滥用**：一次全选检测可能消耗数十万 token，公开服务容易被刷；
4. **无认证/无租户隔离**：`server.py` 没有账号体系。

如果确实需要多用户检测服务，需要在此基础上增加：用户认证、Key 加密托管（每用户独立密钥）、请求白名单、配额与审计、任务隔离（容器化），这已经超出本项目的范围。

---

## 5. 其它平台

### GitHub Actions 能否当服务器？

不能。Actions 是按事件触发的临时任务，执行完即销毁，没有常驻监听能力。可以用它：

- 跑 `python -m py_compile` 语法检查；
- 自动部署 GitHub Pages；
- 定时检查上游项目是否有新版本。

### 其它免费/低成本选项

- **Cloudflare Pages / Netlify**：只能托管静态介绍页；
- **Render / Railway / Fly.io**：可以跑 Python 服务，但免费额度有限，且同样面临上述安全与成本问题；如使用，请只部署只读示例模式并加认证；
- **GitHub Student Developer Pack**：学生认证后可获得部分云服务商的 credits（如 DigitalOcean），可用于购买云服务器。

---

## 6. 常见问题

**Q：Codespaces 里点「发起检测」为什么报错？**

A：在线版只自动安装了 ccfingerprint、relaycheck 两个轻量项目，其余项目因依赖体积大没有安装。要跑其余项目，请在本机按 README 的快速开始安装，或使用云服务器完整部署。

**Q：Cloudflare Tunnel 可以吗？**

A：可以。它能把本机 8790 端口临时映射到公网，适合自己远程访问；但需要本机一直开机，也不建议把检测接口暴露给不信任的人。

**Q：能不能把报告中心做成 SaaS 卖给别人？**

A：技术上需要大量改造（认证、隔离、计费、限流）；法律上要注意上游项目许可证：meow 禁止商业使用，AGPL 项目有传染性要求。请先咨询法律意见。