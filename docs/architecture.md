# Neko Gate 架构

## 一句话

Neko Gate 是本机服务的门厅：请求先过设备身份与审计，再按注册表转发到上游。

```
客户端 ──▶ Neko Gate ──▶ 上游服务（nekocloud / shelf / agent-vault ...）
            │
            ├─ 设备身份（X-Neko-Gate-Token）
            ├─ 服务鉴权（device / none / admin）
            ├─ 审计日志（SQLite）
            └─ 控制台 / 管理 API
```

## 组件

- **配置**（`gate.json`）：监听地址、admin token、服务注册表。文件是唯一事实来源，改配置后重启生效。
- **设备**（`gate.db` → `devices`）：`name`、`token_hash`、`created_at`、`last_seen`、`revoked`。
- **审计**（`gate.db` → `audit`）：每条请求一行，记 `device / service / method / path / status / bytes_out / duration_ms / remote`。
- **代理**（`proxy.py`）：用 `http.client` 转发，过滤 hop-by-hop 头，上游 `Authorization` 原样透传。
- **策略**（`policy.py`）：规则引擎（fnmatch 通配，先命中先返回）与按「设备 × 服务」的滑动窗口限流。
- **隧道**（`tunnel.py` / `agent.py`）：设备主动出站，入口用长轮询把请求排给设备执行，用于 NAT 后面的服务。
- **看护**（`health.py`）：后台定期 TCP 探测每个服务的所有上游，状态写进内存 registry，供控制台/API 展示。
- **服务器**（`server.py`）：标准库 `ThreadingHTTPServer`，路由顺序：`/` 控制台 → `/api/v1/*` 管理接口 → 服务前缀 → 404。

## 请求流程

1. 收到请求，解析路径；`/` 与控制台走静态页，`/api/v1/*` 走管理接口。
2. 其余路径按「最长前缀 + 边界」匹配服务（`/cloud` 匹配 `/cloud/a`，不匹配 `/cloudx`）。
3. 按服务鉴权模式校验：
   - `device`：`X-Neko-Gate-Token` 或 `Authorization: Bearer gate_...` 必须是有效设备 token；
   - `none`：放行，记为 `anonymous`；
   - `admin`：必须是 admin token。
4. 过策略引擎：规则按顺序匹配 `device / service / path / method`，先命中先返回；未命中走默认策略（`allow` / `deny`）。拒绝返回 403。
5. 过限流：按「设备 × 服务」计数，超限返回 429（`rate_limit.requests=0` 表示关闭）。
6. 读取请求体（`Content-Length`，上限 256 MiB），拼出上游路径（默认剥离前缀，查询串保留）。
   - 如果服务 `via=agent`：请求体上限 64 MiB，转成 JSON 交给 AgentHub，等设备执行完回传（超时 90 秒）；设备 90 秒没轮询视为离线，返回 502。
7. 转发：过滤 `connection` / `transfer-encoding` 等逐跳头，注入 `X-Neko-Gate-Device`、`X-Neko-Gate-Service`、`X-Forwarded-For`，上游 `Authorization` 不动；按 `主上游 → 备用` 顺序尝试，只有连接阶段失败才切下一个。
8. 回写：状态码与响应头照抄（跳过逐跳头），有长度用 `Content-Length`，否则 `Connection: close`；响应体分块流式写回。
9. 无论成败，最后写一条审计记录。

## 数据模型

```
devices(id, name UNIQUE, token_hash, created_at, last_seen, revoked)
audit(id, ts, device, service, method, path, status, bytes_out, duration_ms, remote)
```

`gate.json`：

```json
{
  "version": 1,
  "listen": {"host": "127.0.0.1", "port": 9090},
  "admin_token": "gate_...",
  "services": [
    {
      "name": "cloud",
      "upstream": "http://127.0.0.1:8787",
      "prefix": "/cloud",
      "strip_prefix": true,
      "auth": "device",
      "enabled": true
    }
  ],
  "policy": {
    "default": "allow",
    "rules": [
      {"device": "*", "service": "cloud", "path": "/api/*", "methods": ["GET"], "action": "allow", "note": ""}
    ],
    "rate_limit": {"requests": 120, "window_seconds": 60}
  }
}
```

## 安全模型

- **信任边界**：M1 只监听回环，信任本机进程；设备 token 用于区分设备而不是防网络攻击。
- **凭据分离**：网关 token 与上游 token 各走各的 header，互不覆盖；网关不持久化上游 token。
- **最小暴露**：上游服务不需要知道网关存在；设备名通过 header 注入，服务可自行决定是否信任。
- **明文**：M1 没有 TLS 与端到端加密；需要跨不可信网络时等 M3 隧道或自行加反向代理。

## 里程碑边界

- **M1（已完成）**：代理、设备身份、审计、控制台。
- **M2（已完成）**：策略引擎（设备 × 服务 × 路径 glob、方法白名单、每设备限流）。
- **M3（已完成）**：隧道中继（`gate agent` 反向连接入口，HTTP 长轮询传输，设备侧主动出站）。
- **M4（已完成）**：上游健康检查、故障转移。
