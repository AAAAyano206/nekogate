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
from .config import DEFAULT_HOST, DEFAULT_PORT, GateConfig
from .db import connect, migrate
from .devices import DeviceStore
from .errors import GateError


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
        service = config.add_service(
            args.name,
            args.upstream,
            prefix=args.prefix or "",
            auth=args.auth,
            strip_prefix=not args.keep_prefix,
        )
    finally:
        conn.close()
    print("已登记服务 %s：" % service.name)
    print("  前缀   %s" % service.prefix)
    print("  上游   %s" % service.upstream)
    print("  鉴权   %s" % service.auth)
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
        if args.host or args.port:
            config.save()
        gateway = Gateway(config, devices, audit)
        server = make_server(gateway, config.host, config.port)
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
    try:
        return args.func(args)
    except GateError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
