"""命令行：gate init / add / ls / rm / dev / serve / audit / check。"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__
from .audit import AuditStore
from .config import DEFAULT_HOST, DEFAULT_PORT, GateConfig, PolicyRule
from .db import connect, migrate
from .devices import DeviceStore
from .errors import BadRequest, GateError


def default_home() -> Path:
    return Path(os.environ.get("NEKOGATE_HOME", Path.home() / ".nekogate"))


def open_home(home: Path):
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    config = GateConfig.load(home)
    conn = connect(home / "gate.db")
    migrate(conn)
    devices = DeviceStore(conn)
    audit = AuditStore(conn)
    return config, devices, audit, conn


def human_size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return ("%d %s" % (value, unit)) if unit == "B" else ("%.1f %s" % (value, unit))
        value /= 1024
    return "%d B" % n


def _check_upstream(url: str, timeout: float = 3.0) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    started = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except OSError as exc:
        return "失败（%s）" % exc
    return "可达（%d ms）" % int((time.monotonic() - started) * 1000)


# ---- 命令 -----------------------------------------------------------


def cmd_init(args) -> int:
    home = Path(args.home).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    config = GateConfig.load(home)
    config.host = args.host
    config.port = args.port
    token = config.ensure_admin_token()
    config.save()
    conn = connect(home / "gate.db")
    migrate(conn)
    conn.close()
    print("Neko Gate 初始化好了喵 (=ↀω=)✧")
    print("数据目录：%s" % home)
    print("admin token：%s" % token)
    print("下一步：gate add <名字> --upstream <地址>，然后 gate serve")
    return 0


def cmd_add(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        if args.via == "agent" and not args.agent_device:
            raise BadRequest("via=agent 需要 --agent-device")
        service = config.add_service(
            args.name,
            args.upstream,
            prefix=args.prefix or "",
            auth=args.auth,
            strip_prefix=not args.keep_prefix,
            via=args.via,
            agent_device=args.agent_device,
            backups=args.backup,
        )
    finally:
        conn.close()
    print("已登记服务 %s：" % service.name)
    print("  前缀   %s" % service.prefix)
    print("  上游   %s" % service.upstream)
    print("  鉴权   %s" % service.auth)
    print("  通道   %s" % ("隧道（设备 %s）" % service.agent_device if service.via == "agent" else "直连"))
    if service.backups:
        print("  备用   %s" % ", ".join(service.backups))
    return 0


def cmd_ls(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        if not config.services:
            print("还没有服务喵。先 gate add <名字> --upstream <地址>")
            return 0
        print("%-16s %-18s %-32s %-8s %s" % ("名字", "前缀", "上游", "鉴权", "状态"))
        for service in config.services:
            print(
                "%-16s %-18s %-32s %-8s %s"
                % (
                    service.name,
                    service.prefix,
                    service.upstream,
                    service.auth,
                    "启用" if service.enabled else "停用",
                )
            )
    finally:
        conn.close()
    return 0


def cmd_rm(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        config.remove_service(args.name)
    finally:
        conn.close()
    print("已移除服务：%s" % args.name)
    return 0


def cmd_dev_add(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        result = devices.add(args.name)
    finally:
        conn.close()
    print("设备 %s 登记好了喵，token 只显示这一次：" % result["name"])
    print(result["token"])
    return 0


def cmd_dev_ls(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        rows = devices.list()
        if not rows:
            print("还没有设备喵")
            return 0
        print("%-18s %-22s %-22s %s" % ("名字", "创建", "最近访问", "状态"))
        for row in rows:
            print(
                "%-18s %-22s %-22s %s"
                % (
                    row["name"],
                    row["created_at"],
                    row["last_seen"] or "–",
                    "已吊销" if row["revoked"] else "有效",
                )
            )
    finally:
        conn.close()
    return 0


def cmd_dev_rm(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        devices.revoke(args.name)
    finally:
        conn.close()
    print("已吊销设备：%s" % args.name)
    return 0


def cmd_serve(args) -> int:
    from .server import Gateway, make_server

    home = Path(args.home).expanduser()
    config, devices, audit, conn = open_home(home)
    try:
        if args.host:
            config.host = args.host
        if args.port:
            config.port = args.port
        if not config.admin_token:
            config.ensure_admin_token()
        if args.health_interval is not None:
            config.health_interval = max(0, int(args.health_interval))
        if args.host or args.port or args.health_interval is not None:
            config.save()
        gateway = Gateway(config, devices, audit)
        server = make_server(gateway, config.host, config.port)
        from .health import HealthChecker

        checker = None
        if config.health_interval > 0:
            checker = HealthChecker(gateway, config.health_interval)
            checker.start()
        port = server.server_address[1]
        url = "http://%s:%d" % (config.host if config.host not in ("0.0.0.0", "::") else "127.0.0.1", port)
        print("Neko Gate 起来了喵 ฅ(・ω・ฅ)")
        print("地址：%s" % url)
        print("控制台：%s/（admin token 在 %s/gate.json）" % (url, home))
        print("Ctrl-C 收摊～")
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n收摊了喵 ( ˘ω˘ )")
        finally:
            if checker is not None:
                checker.stop()
            server.server_close()
            conn.close()
        return 0
    except GateError:
        conn.close()
        raise


def cmd_audit(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        entries = audit.recent(
            limit=args.limit,
            service=args.service or None,
            device=args.device or None,
        )
    finally:
        conn.close()
    if args.json:
        print(json.dumps(entries, ensure_ascii=False, indent=2))
        return 0
    if not entries:
        print("还没有审计记录喵")
        return 0
    print("%-20s %-14s %-12s %-7s %-7s %s" % ("时间", "设备", "服务", "状态", "耗时", "路径"))
    for entry in entries:
        print(
            "%-20s %-14s %-12s %-7d %-7s %s"
            % (
                entry["ts"],
                entry["device"],
                entry["service"],
                entry["status"],
                "%d ms" % entry["duration_ms"],
                entry["method"] + " " + entry["path"],
            )
        )
    return 0


def cmd_check(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        services = config.services
    finally:
        conn.close()
    if not services:
        print("还没有服务喵")
        return 0
    failed = 0
    for service in services:
        result = _check_upstream(service.upstream)
        if result.startswith("失败"):
            failed += 1
        print("%-16s %-32s %s" % (service.name, service.upstream, result))
    return 1 if failed else 0


def cmd_policy_ls(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    conn.close()
    print("默认策略：%s" % config.policy_default)
    if config.rate_limit_requests:
        print("限流：每 %d 秒最多 %d 次（按设备 × 服务）" % (config.rate_limit_window, config.rate_limit_requests))
    else:
        print("限流：未开启")
    if not config.policy_rules:
        print("还没有策略规则喵（全部按默认策略走）")
        return 0
    print("%-4s %-14s %-12s %-24s %-10s %-6s %s" % ("#", "设备", "服务", "路径", "方法", "动作", "备注"))
    for index, rule in enumerate(config.policy_rules):
        print(
            "%-4d %-14s %-12s %-24s %-10s %-6s %s"
            % (
                index,
                rule.device,
                rule.service,
                rule.path,
                ",".join(rule.methods) or "*",
                rule.action,
                rule.note,
            )
        )
    return 0


def cmd_policy_add(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        rule = PolicyRule(
            device=args.device,
            service=args.service,
            path=args.path,
            methods=args.method or [],
            action=args.action,
            note=args.note,
        )
        config.add_rule(rule)
    finally:
        conn.close()
    print("已加策略 #%d：%s %s %s %s → %s" % (
        len(GateConfig.load(Path(args.home)).policy_rules) - 1,
        rule.device, rule.service, rule.path,
        ",".join(rule.methods) or "*", rule.action,
    ))
    return 0


def cmd_policy_rm(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        rule = config.remove_rule(args.index)
    finally:
        conn.close()
    print("已移除策略 #%d：%s %s %s → %s" % (args.index, rule.device, rule.service, rule.path, rule.action))
    return 0


def cmd_policy_default(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        config.set_policy_default(args.action)
    finally:
        conn.close()
    print("默认策略改为：%s" % args.action)
    return 0


def cmd_policy_limit(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    try:
        config.set_rate_limit(args.requests, args.window)
    finally:
        conn.close()
    if args.requests == 0:
        print("已关闭限流喵")
    else:
        print("限流：每 %d 秒最多 %d 次（按设备 × 服务）" % (args.window, args.requests))
    return 0


def cmd_agent(args) -> int:
    if not args.service:
        raise BadRequest("至少给一个 --service 名字=本地地址，比如 cloud=http://127.0.0.1:8787")
    services = {}
    for pair in args.service:
        if "=" not in pair:
            raise BadRequest("--service 的格式是 名字=地址")
        name, url = pair.split("=", 1)
        services[name.strip()] = url.strip()
    from .agent import run_agent

    print("隧道 agent 起来了喵：连 %s" % args.connect)
    print("  服务   %s" % ", ".join("%s → %s" % item for item in sorted(services.items())))
    run_agent(args.connect, args.token, services)
    return 0


def cmd_token(args) -> int:
    config, devices, audit, conn = open_home(Path(args.home))
    conn.close()
    print(config.ensure_admin_token())
    return 0


# ---- 解析 -----------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gate",
        description="Neko Gate：把本机服务收进一个带设备身份、审计和隧道的入口。",
    )
    parser.add_argument("--version", action="version", version="nekogate " + __version__)
    parser.add_argument("--home", default=str(default_home()), help="数据目录，默认 ~/.nekogate")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("init", help="初始化数据目录与 admin token")
    p.add_argument("--host", default=DEFAULT_HOST)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("add", help="登记一个服务")
    p.add_argument("name")
    p.add_argument("--upstream", required=True, help="上游地址，如 http://127.0.0.1:8787")
    p.add_argument("--prefix", default="", help="路径前缀，默认 /<名字>")
    p.add_argument("--auth", default="device", choices=("device", "none", "admin"))
    p.add_argument("--keep-prefix", action="store_true", help="转发时保留前缀")
    p.add_argument("--via", default="direct", choices=("direct", "agent"),
                   help="通道：直连上游 / 经隧道设备（默认 direct）")
    p.add_argument("--agent-device", default="", help="via=agent 时，把请求交给哪台设备执行")
    p.add_argument("--backup", action="append", default=[], help="备用上游，可重复；主上游连不上时按顺序切换")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("ls", help="列出服务")
    p.set_defaults(func=cmd_ls)

    p = sub.add_parser("rm", help="移除服务")
    p.add_argument("name")
    p.set_defaults(func=cmd_rm)

    dev = sub.add_parser("dev", help="设备管理")
    dev_sub = dev.add_subparsers(dest="dev_command")
    p = dev_sub.add_parser("add", help="登记设备并生成 token")
    p.add_argument("name")
    p.set_defaults(func=cmd_dev_add)
    p = dev_sub.add_parser("ls", help="列出设备")
    p.set_defaults(func=cmd_dev_ls)
    p = dev_sub.add_parser("rm", help="吊销设备")
    p.add_argument("name")
    p.set_defaults(func=cmd_dev_rm)

    p = sub.add_parser("serve", help="启动网关")
    p.add_argument("--health-interval", type=int, default=None,
                   help="后台健康检查间隔（秒，0 关闭，默认 30）")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--open", action="store_true", help="启动后打开浏览器")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("audit", help="查看审计日志")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--service", default=None)
    p.add_argument("--device", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("check", help="检查各服务上游是否可达")
    p.set_defaults(func=cmd_check)

    pol = sub.add_parser("policy", help="访问策略")
    pol_sub = pol.add_subparsers(dest="policy_command")

    p = pol_sub.add_parser("ls", help="列出策略")
    p.set_defaults(func=cmd_policy_ls)

    p = pol_sub.add_parser("add", help="加一条策略（先命中先返回）")
    p.add_argument("--device", default="*")
    p.add_argument("--service", default="*")
    p.add_argument("--path", default="*")
    p.add_argument("--method", action="append", default=None, help="可重复，比如 --method GET")
    p.add_argument("--action", default="allow", choices=("allow", "deny"))
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_policy_add)

    p = pol_sub.add_parser("rm", help="按序号移除策略")
    p.add_argument("index", type=int)
    p.set_defaults(func=cmd_policy_rm)

    p = pol_sub.add_parser("default", help="设置默认策略")
    p.add_argument("action", choices=("allow", "deny"))
    p.set_defaults(func=cmd_policy_default)

    p = pol_sub.add_parser("limit", help="设置限流")
    p.add_argument("--requests", type=int, required=True, help="窗口内最大请求数，0 表示关闭")
    p.add_argument("--window", type=int, default=60, help="窗口秒数")
    p.set_defaults(func=cmd_policy_limit)

    p = sub.add_parser("agent", help="以隧道 agent 身份连入口，把本地服务暴露出去")
    p.add_argument("--connect", required=True, help="入口地址，比如 http://127.0.0.1:9090")
    p.add_argument("--token", required=True, help="设备 token（gate dev add 生成）")
    p.add_argument("--service", action="append", default=[],
                   help="名字=本地地址，可重复；名字要和入口上 via=agent 的服务名一致")
    p.set_defaults(func=cmd_agent)

    p = sub.add_parser("token", help="打印 admin token")
    p.set_defaults(func=cmd_token)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    if args.command == "dev" and not args.dev_command:
        parser.parse_args(["dev", "-h"])
        return 0
    if args.command == "policy" and not args.policy_command:
        parser.parse_args(["policy", "-h"])
        return 0
    try:
        return args.func(args)
    except GateError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
