# Meridian — Server Operations

Meridian 是一个轻量、依赖极少的自托管服务器观测面板。它把 **Tailscale 自动发现**的节点和**手动添加**的服务器放到同一张世界地图与节点卡片里：位置、可达性、延迟、Tailnet I/O，以及通过只读 SSH 读取的 CPU / 内存 / 根分区 / 网卡吞吐。

当前版本：**v0.2.0**

- 后端只有 Python 3.9 标准库（`http.server`、`sqlite3`、`subprocess`）；没有 Node 构建链，没有前端依赖。
- 前端完全自托管：世界地图来自 Natural Earth，字体随仓库分发，不依赖 CDN。
- 不采集或上传到第三方平台；只读主机指标通过 SSH 从 `/proc` 与 `statvfs` 读取。
- v0.2 新增：**管理员登录、手动节点增删改、SSH 连接测试、主机指纹确认、采样间隔与历史保留设置**。

![Meridian 总览](docs/meridian-overview.png)

![节点卡片与主机指标](docs/meridian-nodes.png)

![管理员面板与手动节点](docs/meridian-manage.png)

截图使用合成本地演示数据（loopback 地址、虚构主机名与指标），不代表真实部署。

## 快速开始

### 直接运行（Python 3.9+）

```bash
export MERIDIAN_ADMIN_PASSWORD='选一个足够长的管理员口令'
python3 app.py --host 127.0.0.1 --port 8799
# 浏览器打开 http://127.0.0.1:8799/
```

没有 `config/sites.json` 时会自动回退到 `config/sites.example.json`，所以不依赖 Tailscale 也能直接启动，再进入页面右上角「管理」手动添加服务器。要在地图上画出观测点到节点的连线，复制并编辑示例中的观测点经纬度：

```bash
cp config/sites.example.json config/sites.json
```

系统依赖只有：

- Python 3.9+
- OpenSSH 客户端：`ssh`、`ssh-keyscan`（采集主机指标、添加手动节点时使用）
- 可选：`tailscale` CLI（只用于自动发现 `tag:vps` 对等节点）；没有它时手动节点仍可用

### Docker Compose

```bash
cp .env.example .env
# 编辑 .env，至少换掉 MERIDIAN_ADMIN_PASSWORD
mkdir -p data ssh
docker compose up -d --build
```

默认只发布到 `127.0.0.1:8799`。容器内默认没有 `tailscale` CLI，所以 Docker 快捷启动主要面向**手动添加节点**；Tailscale 自动发现请使用宿主机原生方式，或自行给容器提供 tailscale CLI 和所需 socket。

镜像自带 `openssh-client`。需要用 SSH 采集主机指标时，把私钥放在宿主机 `./ssh/` 并只读挂载到容器 `/app/ssh`，然后在手动节点表单里填写 `/app/ssh/id_ed25519`，或配置 `host_metrics.json` 的 `identity_file`。

### systemd 安装

```bash
# 以有 sudo 权限的普通用户运行；安装器会使用 SUDO_USER 作为服务用户
sudo bash deploy/install.sh

# 需要绑定 Tailscale IP 或其他地址时
sudo env MERIDIAN_HOST=100.64.0.10 MERIDIAN_PORT=8799 bash deploy/install.sh
```

安装器把代码放到 `/opt/meridian`，保留已有的 `config/sites.json`、`config/host_metrics.json`、`data/` 与 `/etc/meridian.env`。它只复制示例配置，不会覆盖真实配置。

管理员口令单独放在 `/etc/meridian.env`（`0600`、root 所有）：

```bash
sudo install -m 600 /dev/null /etc/meridian.env
sudo sh -c 'printf "MERIDIAN_ADMIN_PASSWORD=%s\n" "你的管理员口令" > /etc/meridian.env'
sudo systemctl restart meridian.service
```

不设置口令时面板仍可查看，但管理接口关闭。服务单元在 `deploy/meridian.service.in`，安装器按路径与用户渲染；包含 `NoNewPrivileges`、`ProtectSystem=strict`、`ReadWritePaths=/opt/meridian/data` 等约束。

## 管理功能（v0.2）

### 手动添加节点

1. 确认 `MERIDIAN_ADMIN_PASSWORD` 已设置并重启了服务。
2. 打开页面右上角「管理」，输入管理员口令。
3. 点「+ 添加节点」，填显示名称、主机地址、SSH 用户名/端口、可选私钥路径与地理坐标。
4. 点「测试 SSH 连接」。后端会：
   - 用 `ssh-keyscan` 读取服务器的 SSH 主机公钥，计算并显示 **SHA256 指纹**；
   - 用给定用户名和私钥执行一条只读的 SSH 测试命令，只读取 `/proc` 等指标。
5. 在服务器控制台核对指纹（例如 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`），勾选确认信任，再保存。

只有确认后的主机密钥才会写入 `data/ssh/nodes/<node-id>.known_hosts`，之后手动节点的 SSH 使用 `StrictHostKeyChecking=yes` 和该文件。修改地址或端口需要重新测试并确认指纹；只改名称、城市等不会失效。

- 私钥内容不经过浏览器，也不写入 `data/nodes.json`：表单里填的是 **Meridian 主机上的私钥文件路径**。留空则使用 `host_metrics.json` 的全局 `identity_file`。
- 同一 SSH 用户只需能读 `/proc/stat`、`/proc/meminfo`、`/proc/net/dev`，并运行 `statvfs`/`python3`。采集不使用 `sudo`，也不执行安装、部署或重启。
- 手动节点会与 Tailscale 节点一起出现在地图、筛选、搜索、历史与主机指标卡里。没有填写经纬度的节点仍会出现在节点列表，但不会画到地图上（不会把它错误地放在 0,0）。
- 手动节点只探测配置的 SSH 端口；不存在 Tailscale ping/PeerAPI。状态为可达时，`path` 是 `ssh-tcp`。

### 采样与保留设置

管理面板中可修改：

- **采样间隔**：5–3600 秒；保存后运行中的采集循环会被唤醒并使用新间隔。
- **历史保留**：1–365 天；下次清理时删除更早的 SQLite 采样。

设置保存在 `data/settings.json`，不会因为重启丢失。初始默认值可由 `--interval` / `MERIDIAN_INTERVAL` 提供，但一旦在界面中保存，设置文件优先。

### 登录与权限

- 只有一个管理员口令（`MERIDIAN_ADMIN_PASSWORD`，或仅 root 能读的文件路径 `MERIDIAN_ADMIN_PASSWORD_FILE`）。没有多用户、角色或租户。
- 登录成功得到一个 HttpOnly、SameSite=Strict 的会话 Cookie 和 CSRF token；12 小时后过期；写接口要求 `X-Meridian-CSRF` 头。
- 同一来源 5 分钟内最多 8 次错误口令尝试。会话只保存在内存中，重启服务后需重新登录。
- 通过 HTTPS 反代访问时设 `MERIDIAN_COOKIE_SECURE=1`。
- 读取接口（`/api/state`、`/api/health`）和页面内容没有登录保护：**不要直接把它放到不可信公网**。把它放在 Tailscale 后面，或放在需要认证的 HTTPS 反向代理后面。

## 它现在能做什么

- 自动发现 `tag:vps` 的 Tailscale 对等节点；或从管理面板手动添加任意 SSH 可达的 Linux 服务器。
- 从 Tailscale 公网端点反查节点位置，在太平洋居中的世界地图上标注；同城节点叠放。
- 每轮主动探测 `tailscale ping`、PeerAPI TCP、SSH TCP；把「控制面在线」与「数据面可达」分开。
- 主机指标：CPU 使用率 / 线程数 / load、内存、根分区磁盘、全部非 loopback 网卡吞吐。
- 延迟、可达率、Tailnet I/O、SSH 端口状态；24 小时状态条；本地 SQLite 历史与最近 20 次成功率。
- 状态筛选、搜索、手动刷新、移动端布局、无障碍焦点与 `prefers-reduced-motion`。
- 管理面板：账户登录/退出，节点新增/编辑/删除/停用，连接测试及主机指纹确认，采样设置。

**不在范围：** 从网页登录远程 shell、执行任意命令、部署应用、重启服务器。它们是 Web 控制面需要单独设计审计/授权的高风险功能，v0.2 有意不包含。

## 数据口径

| 字段 | 来源 | 说明 |
|---|---|---|
| Tailnet 在线 | `tailscale status --json` | Tailscale 控制面认为该对等节点在线 |
| 可达 / 受限 / 离线 | 主动探测 + 控制面 | Tailnet：ping、PeerAPI TCP、SSH TCP 任一成功为「可达」；控制面在线但全失败为「受限」；控制面离线为「离线」。手动节点：配置的 SSH 端口可达为「可达」，否则「离线」 |
| 延迟 / 路径 | `tailscale ping` / TCP | 直连、DERP 区域或 Tailnet TCP；手动节点走 `ssh-tcp` |
| Tailnet I/O | `tailscale status` 的 `RxBytes` / `TxBytes` 差值 | **只是观测主机与该节点之间**的 WireGuard 流量，不是主机总流量；手动节点不显示此值 |
| CPU | 每台节点 `/proc/stat` | 对比相邻两次采样；服务刚启动第一轮为 `null`；线程数是逻辑 CPU 数 |
| 内存 | `/proc/meminfo` | `MemTotal - MemAvailable` |
| 磁盘 | `statvfs("/")` | 只表示根分区 `/`，不是所有挂载点 |
| 网卡吞吐 | `/proc/net/dev` | 所有非 loopback 网卡合计，速率来自相邻两次采样差值 |
| 探测历史 | SQLite | 30 分钟一桶，24 小时 48 格，取桶内最差状态；保留期可设 |
| 位置 | Tailscale 端点 + ipinfo.io | 首次识别后缓存；手动节点使用管理员填写的坐标 |

SSH 超时、节点离线或还没有第二轮样本时显示「等待 / 暂不可用」；前端不会把空值伪装成 0。主机指标最近成功快照在 5 分钟内时保留上次值并标明「本轮重试中」。

## 配置

主要环境变量：

| 变量 | 默认 | 用途 |
|---|---|---|
| `MERIDIAN_HOST` | `127.0.0.1` | 监听地址（`app.py --host` 也可） |
| `MERIDIAN_PORT` | `8799` | 监听端口 |
| `MERIDIAN_INTERVAL` | `20` | 首次启动的默认采样间隔（秒）；保存过设置后以设置文件为准 |
| `MERIDIAN_DATA_DIR` | `<repo>/data` | 可写数据目录：SQLite、节点、设置、已知主机密钥 |
| `MERIDIAN_ADMIN_PASSWORD` | 未设置 | 管理员口令；未设置＝管理接口关闭 |
| `MERIDIAN_ADMIN_PASSWORD_FILE` | 未设置 | 从 root-readable 文件读取口令的路径（与上者二选一） |
| `MERIDIAN_COOKIE_SECURE` | `0` | 设为 `1` 时会话 Cookie 带 `Secure`（HTTPS 反代后用） |
| `MERIDIAN_SITES_CONFIG` | `config/sites.json` | 观测点位置与 Tailscale 节点地点种子 |
| `MERIDIAN_HOST_METRICS_CONFIG` | `config/host_metrics.json` | Tailscale 节点的文件式 SSH 采集配置 |
| `MERIDIAN_TAILSCALE_BIN` | `tailscale` | `tailscale` CLI 路径；找不到时手动节点仍正常 |
| `MERIDIAN_LOG_LEVEL` | `INFO` | 日志级别 |

配置文件位于 `config/`：

- `sites.json` — 观测点位置和 Tailscale 节点的地点/显示名称覆盖。详见 [config/README.md](config/README.md)。
- `host_metrics.json` — 自动发现节点的 SSH 用户名/端口/地址、全局身份文件和 known_hosts 路径。
- `sites.example.json` / `host_metrics.example.json` — 可提交的示例。真实的两个文件被 `.gitignore` 忽略。
- `data/nodes.json` — 管理界面保存的手动节点（含已确认主机指纹；**不含私钥**）。
- `data/settings.json` — 采样间隔与历史保留天数。
- `data/ssh/nodes/*.known_hosts` — 每个手动节点单独的主机密钥固定文件。
- `data/meridian.db` — 探测历史。

## HTTP API

| 方法 | 路径 | 认证 | 用途 |
|---|---|---|---|
| GET | `/api/health` | 否 | 就绪/最近错误与时间戳 |
| GET | `/api/state` | 否 | 完整快照：summary / collector / nodes / links / warnings |
| POST | `/api/refresh` | 否 | 触发一轮即时采样（并发时 409） |
| GET | `/api/auth` | 否 | `{configured, authenticated, csrf, version}` |
| POST | `/api/auth/login` | 口令 | `{password}` → 设置会话 Cookie，返回 CSRF token |
| POST | `/api/auth/logout` | 会话+CSRF | 注销当前会话 |
| GET | `/api/admin` | 会话 | 管理数据：手动节点、设置、限制与 SSH 路径摘要 |
| POST | `/api/nodes/test` | 会话+CSRF | 扫描主机密钥并做只读 SSH 认证测试 |
| POST | `/api/nodes` | 会话+CSRF | 新建手动节点（必须带确认过的指纹） |
| PATCH | `/api/nodes/<id>` | 会话+CSRF | 编辑；改地址/端口时要求新指纹 |
| DELETE | `/api/nodes/<id>` | 会话+CSRF | 删除手动节点及其 known_hosts 文件（不动远程服务器） |
| POST | `/api/settings` | 会话+CSRF | 更新 `interval_seconds` / `history_retention_days` |

写接口的请求是 `Content-Type: application/json`。curl 例子：

```bash
# 登录（保存 cookie 与返回的 csrf）
curl -c /tmp/meridian.cookies -H 'Content-Type: application/json' \
  -d '{"password":"你的管理员口令"}' http://127.0.0.1:8799/api/auth/login
# 之后带 Cookie 与 X-Meridian-CSRF 头访问 /api/admin、/api/nodes、/api/settings
```

## 开发与测试

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
python3 -m compileall -q app.py collector.py host_metrics.py registry.py auth.py
```

测试不依赖网络：包含解析、历史、主动探测、主机指标、Registry、Auth、ssh-keyscan 解析、手动节点合并，以及用临时 HTTP server 测登录/CSRF/设置更新。CI 见 `.github/workflows/tests.yml`。

实现结构：

```
app.py            HTTP server、API、Cookie 会话、节点管理与 CSRF
auth.py           单管理员内存会话、口令常量时间比较、尝试限流
collector.py      Tailscale + 手动节点采集、主动探测、历史、汇总
host_metrics.py   只读 SSH /proc 采集与 ssh-keyscan 指纹
registry.py       data/nodes.json、data/settings.json 的原子持久化与校验
static/           原生 HTML/CSS/JS（app.js + manage.js）
deploy/           systemd 模板与安装脚本
tests/            unittest
tools/            Natural Earth TopoJSON → 压缩地图生成脚本
config/           示例配置（真实配置被 .gitignore 忽略）
data/             运行期数据（忽略）
```

## Roadmap

- **v0.3（计划）**：自定义操作任务（受控的 systemd / Docker 状态查询和启停，带允许列表、确认与审计）、告警/通知、更多系统指标与主机服务状态。
- 交互式 Web SSH、部署编排、批量凭据/多用户 RBAC 是独立的大阶段，不在 v0.2 中，也不应该未经审计地混入监控面板。
- 目前只有一个管理员；如需团队使用，先接入外部认证反代或等待 RBAC 设计。

## License

MIT，见 [LICENSE](LICENSE)。第三方素材与许可信息见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
