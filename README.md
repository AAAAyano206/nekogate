<p align="center">
  <a href="https://github.com/AAAAyano206/nekogate/actions/workflows/test.yml"><img alt="test" src="https://github.com/AAAAyano206/nekogate/actions/workflows/test.yml/badge.svg"></a>
  <a href="https://github.com/AAAAyano206/nekogate/releases"><img alt="release" src="https://img.shields.io/github/v/release/AAAAyano206/nekogate"></a>
  <img alt="python" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-black">
</p>

# Neko Gate 🚪

<p align="center"><img src="docs/screenshot.png" alt="Neko Gate 控制台" width="880"></p>

把本机上的服务收进一个门厅：**设备身份、访问策略、审计日志、隧道中继**，一条命令起网关，一个地址访问全部。

`nekocloud` 负责「存东西」，`Neko Gate` 负责「谁能从哪里进来」。这台机器上跑着好几个自用小服务（云盘、相册、推理网关、账本……），每个都有自己的端口和 token；出门在外想访问其中任何一个，都得记一堆地址、在防火墙上开一堆口子。Neko Gate 把它们收编成：

```
https://gate.你的设备/nekocloud/...   →  http://127.0.0.1:8787/...
https://gate.你的设备/shelf/...        →  http://127.0.0.1:8790/...
```

请求进来先过设备身份、再按服务鉴权、最后原样转发；每一条都落进审计日志。零运行时依赖，纯标准库。

## 为什么

- **一条入口，少开端口**：只有网关的端口对外，其余服务继续只监听 `127.0.0.1`。
- **设备而不是密码**：每台设备一个 token，只存哈希，随时吊销；设备名会注入给上游，服务端能知道「谁来了」。
- **看得见**：每次请求都有记录——时间、设备、服务、路径、状态、耗时、字节数。
- **不挡路**：上游自己的 `Authorization` 原样透传，网关 token 走 `X-Neko-Gate-Token`，两套凭据互不打架。

## 安装

```bash
pipx install "git+https://github.com/AAAAyano206/nekogate"
# 或者用 uv
uv tool install "git+https://github.com/AAAAyano206/nekogate"
```

要求 Python 3.9+，没有第三方运行时依赖。

## 快速开始

```bash
# 1. 初始化：生成数据目录、admin token 和 SQLite
gate init

# 2. 登记一个服务（比如已经跑在 8787 的 nekocloud）
gate add cloud --upstream http://127.0.0.1:8787

# 3. 给这台笔记本登记一个设备身份
gate dev add laptop
# 打印一次性的 gate_xxx，配置到客户端

# 4. 起网关
gate serve
```

现在：

```bash
# 通过网关访问 nekocloud 的统计接口
curl -H "X-Neko-Gate-Token: gate_xxx" \
     -H "Authorization: Bearer neko_xxx" \
     http://127.0.0.1:9090/cloud/api/v1/stats

# 看审计
gate audit --limit 20

# 检查各服务上游可达性
gate check
```

浏览器打开 `http://127.0.0.1:9090/` 就是控制台：服务列表、设备、审计、统计都在一页。回环访问会自动带入 admin token，其他机器需要手动填。

## 用法示例

```bash
# 只读服务公开访问（局域网内看相册）
gate add shelf --upstream http://127.0.0.1:8790 --auth none

# 管理接口只认 admin token
gate add vault-admin --upstream http://127.0.0.1:8791 --auth admin

# 转发时保留完整前缀给上游（上游自己按 /cloud 路由）
gate add cloud --upstream http://127.0.0.1:8787 --keep-prefix
```

## 命令

| 命令 | 说明 |
| --- | --- |
| `gate init` | 初始化数据目录、admin token、SQLite |
| `gate add <名字> --upstream <地址>` | 登记服务，前缀默认 `/<名字>` |
| `gate ls` | 列出服务 |
| `gate rm <名字>` | 移除服务 |
| `gate dev add <名字>` | 登记设备并打印一次性 token |
| `gate dev ls` / `gate dev rm <名字>` | 列出 / 吊销设备 |
| `gate serve` | 起网关（默认 `127.0.0.1:9090`，`--health-interval` 调健康检查间隔） |
| `gate audit` | 查看审计日志（`--json` 可机读） |
| `gate check` | 检查上游可达性 |
| `gate token` | 打印 admin token |
| `gate policy ...` | 访问策略与限流（见下文） |
| `gate agent` | 隧道 agent：主动连入口，把本地服务暴露出去 |

全局参数：`--home /path/to/dir`，默认 `~/.nekogate`（也可以用环境变量 `NEKOGATE_HOME`）。

## 管理 API

除 `health` 外都需要 `X-Neko-Gate-Token: <admin token>`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/health` | 健康检查（免鉴权） |
| GET | `/api/v1/services` | 服务列表 |
| GET | `/api/v1/devices` | 设备列表 |
| POST | `/api/v1/devices` | 登记设备，body `{"name": "laptop"}`，返回一次性 token |
| DELETE | `/api/v1/devices/<名字>` | 吊销设备 |
| GET | `/api/v1/audit?limit=&service=&device=` | 审计日志 |
| GET | `/api/v1/stats` | 请求总数 / 错误 / 今日 / 按服务聚合 |
| GET | `/api/v1/health/services` | 各服务上游的健康状态（后台探测结果） |

## 服务鉴权模式

每个服务登记时选一种：

- `device`（默认）：请求必须带有效设备 token；设备名通过 `X-Neko-Gate-Device` 注入给上游。
- `none`：公开访问，适合局域网内的只读服务。
- `admin`：需要 admin token，适合管理接口。

## 访问策略与限流

策略规则按顺序匹配，先命中先返回；`device` / `service` / `path` 都是 fnmatch 通配。

```bash
# 只允许 laptop 访问云的只读接口
gate policy add --device laptop --service cloud --path "/cloud/api/v1/*" --method GET --action allow

# 禁掉所有设备的私有目录（先命中，优先于上面的 allow）
gate policy add --path "/cloud/private/*" --action deny --note "别碰私钥"

# 默认拒绝，白名单放行
gate policy default deny

# 每设备每服务 60 秒最多 120 次
gate policy limit --requests 120 --window 60
```

| 命令 | 说明 |
| --- | --- |
| `gate policy ls` | 列出默认策略、限流和规则 |
| `gate policy add` | 加一条规则（`--device --service --path --method --action`） |
| `gate policy rm <序号>` | 移除规则 |
| `gate policy default allow\|deny` | 设置默认策略 |
| `gate policy limit --requests N --window S` | 设置限流 |

## 隧道中继（M3）

设备在 NAT 后面、没有公网 IP 时，让设备主动连入口：

```bash
# 入口侧：生成设备 token，登记隧道服务
gate dev add laptop
gate add cloud --upstream http://127.0.0.1:8787 --via agent --agent-device laptop

# 设备侧：主动连入口，把本地服务暴露出去
gate agent --connect http://入口地址:9090 --token gate_... --service cloud=http://127.0.0.1:8787
```

详见 [docs/tunnel.md](docs/tunnel.md)。限制：请求体 64 MiB、单设备串行、设备离线时 502。

## 健康检查与故障转移（M4）

```bash
# 备用上游：主上游连不上时按顺序切换
gate add cloud --upstream http://127.0.0.1:8787 --backup http://127.0.0.1:8788

# 后台健康检查，默认每 30 秒探一次（0 关闭）
gate serve --health-interval 30
```

- 探测是 TCP 连接（2 秒超时），状态通过 `/api/v1/health/services` 暴露，控制台显示绿点/红点。
- 代理时按 `主上游 → 备用 → ...` 顺序尝试，只有**连接阶段失败**才切换；上游已经回响应（哪怕是 4xx/5xx）就不再换，避免请求重复执行。
- 健康检查只做展示，不阻断请求：状态是上一次探测的结果，可能滞后一个周期。

## 安全边界（v1.0.0）

- **只监听回环**：默认 `127.0.0.1`，不自动对外开端口。要暴露到局域网/外网用 M3 隧道，或者自己配反向代理。
- **没有 TLS**：M1 是明文 HTTP，仅限本机/可信内网。
- **token 存哈希**：设备 token 一次性展示，库里只有 SHA-256。
- **审计是明文的**：路径和耗时都会记录，别把敏感内容塞进 URL。
- **策略是进程内的**：规则写在 `gate.json`，改完重启生效；限流计数在内存里，重启清零。
- **不考虑多用户**：这是个人网关，没有角色/租户概念。

## 路线图

- ✅ **M1 门厅**：反向代理、设备身份、审计、控制台
- ✅ **M2 守卫**：按设备 × 服务 × 路径的 allow/deny 规则、方法限制、限流
- ✅ **M3 隧道**：`gate agent` 反向连接入口，设备侧主动出站（HTTP 长轮询）
- ✅ **M4 看护**：上游健康检查、故障转移
- ✅ **v1.0.0**：路线图四个里程碑全部完成

## 开发

```bash
uv venv .venv && uv pip install -e ".[dev]"
.venv/bin/python -m pytest -q
```

## 发版

1. 改 `pyproject.toml` 和 `nekogate/__init__.py` 的版本号
2. 在 `CHANGELOG.md` 里加一段 `## vX.Y.Z — 日期`
3. 提交并推送 main，然后打 tag：

```bash
git tag -a v0.2.0 -m "v0.2.0" && git push origin v0.2.0
```

`release.yml` 会校验 tag 与版本号一致，跑测试、构建 wheel/sdist 并创建 Release。
注意别把 tag 打在 `[skip ci]` 的 bot 提交上——GitHub 会跳过那次 push 的所有工作流。

## License

MIT
