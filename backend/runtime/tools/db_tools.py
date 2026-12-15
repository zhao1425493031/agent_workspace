from __future__ import annotations

import json
import re
import socket
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from urllib.parse import quote, unquote, urlparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from backend.core.crypto import decrypt_secret, encrypt_secret
from backend.db.session import session_scope
from backend.models.connectors import DataSource, HostTarget
from backend.runtime.metrics import incr
from backend.runtime.ssh_runner import close_tunnel, open_local_tunnel

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|replace|"
    r"attach|detach|pragma|copy|call|exec|execute|merge|into)\b",
    re.I,
)

_DEFAULT_DB_PORTS = {"postgresql": 5432, "mysql": 3306}


def _validate_select(sql: str) -> str:
    cleaned = (sql or "").strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("SQL 为空")
    if ";" in cleaned:
        raise ValueError("仅允许单条语句")
    if _FORBIDDEN.search(cleaned):
        raise ValueError("仅允许只读 SELECT/WITH 查询")
    head = cleaned.lstrip().lower()
    if not (head.startswith("select") or head.startswith("with")):
        raise ValueError("仅允许 SELECT / WITH 查询")
    return cleaned


def _tables_mentioned(sql: str) -> set[str]:
    found: set[str] = set()
    for m in re.finditer(r"\b(?:from|join)\s+([`\"\[]?)([a-zA-Z_][\w.]*)\1", sql, re.I):
        name = m.group(2).split(".")[-1].lower()
        found.add(name)
    return found


def default_db_port(kind: str) -> int:
    return int(_DEFAULT_DB_PORTS.get(kind, 5432))


def build_dsn(
    kind: str,
    *,
    path: str = "",
    host: str = "",
    port: int | None = None,
    username: str = "",
    password: str = "",
    database: str = "",
) -> str:
    """Build stored DSN from discrete connection fields (UI-friendly)."""
    kind = (kind or "").strip().lower()
    if kind == "sqlite":
        p = (path or "").strip()
        if not p:
            raise ValueError("请填写 SQLite 文件路径")
        return p
    if kind not in ("postgresql", "mysql"):
        raise ValueError(f"不支持的数据源类型：{kind}")
    h = (host or "").strip()
    if not h:
        raise ValueError("请填写数据库主机")
    db = (database or "").strip().lstrip("/")
    if not db:
        raise ValueError("请填写数据库名")
    user = (username or "").strip() or "root"
    pwd = password or ""
    p = int(port or default_db_port(kind))
    scheme = "postgresql" if kind == "postgresql" else "mysql"
    auth = quote(user, safe="")
    if pwd != "":
        auth = f"{auth}:{quote(pwd, safe='')}"
    return f"{scheme}://{auth}@{h}:{p}/{db}"


def parse_dsn(kind: str, dsn: str) -> dict[str, Any]:
    """Parse stored DSN into UI fields. Never required for runtime; used for edit form."""
    raw = (dsn or "").strip()
    kind = (kind or "").strip().lower()
    out: dict[str, Any] = {
        "path": "",
        "host": "",
        "port": default_db_port(kind) if kind in _DEFAULT_DB_PORTS else 5432,
        "username": "",
        "password": "",
        "database": "",
    }
    if not raw:
        return out
    if kind == "sqlite" or (kind != "postgresql" and kind != "mysql" and "://" not in raw):
        path = raw
        if path.startswith("sqlite+aiosqlite:///"):
            path = path[len("sqlite+aiosqlite:///") :]
        elif path.startswith("sqlite:///"):
            path = path[len("sqlite:///") :]
        out["path"] = path
        return out
    try:
        # Normalize driver prefixes for urlparse
        norm = raw
        for prefix, repl in (
            ("postgresql+asyncpg://", "postgresql://"),
            ("mysql+asyncmy://", "mysql://"),
            ("mysql+pymysql://", "mysql://"),
        ):
            if norm.startswith(prefix):
                norm = repl + norm[len(prefix) :]
                break
        u = urlparse(norm)
        out["host"] = u.hostname or ""
        out["port"] = int(u.port or default_db_port(kind))
        out["username"] = unquote(u.username or "")
        out["password"] = unquote(u.password or "")
        out["database"] = (u.path or "").lstrip("/")
    except Exception:  # noqa: BLE001
        pass
    return out


def resolve_dsn(
    kind: str,
    *,
    dsn: str = "",
    connection: dict[str, Any] | None = None,
    existing_dsn: str = "",
    keep_password_if_blank: bool = False,
) -> str:
    """Prefer discrete connection fields; fall back to raw dsn / existing."""
    if connection is not None:
        parsed_existing = parse_dsn(kind, existing_dsn) if existing_dsn else {}
        path = str(connection.get("path") or "")
        host = str(connection.get("host") or "")
        username = str(connection.get("username") or "")
        database = str(connection.get("database") or "")
        port_raw = connection.get("port")
        port = int(port_raw) if port_raw not in (None, "") else default_db_port(kind)
        password = connection.get("password")
        if password is None:
            password = ""
        else:
            password = str(password)
        if keep_password_if_blank and password == "" and existing_dsn:
            password = str(parsed_existing.get("password") or "")
        # Empty connection for sqlite edit with only path blank → keep existing
        if kind == "sqlite" and not path.strip():
            if existing_dsn:
                return existing_dsn
            raise ValueError("请填写 SQLite 文件路径")
        if kind != "sqlite" and not host.strip() and not database.strip() and existing_dsn:
            return existing_dsn
        return build_dsn(
            kind,
            path=path,
            host=host,
            port=port,
            username=username,
            password=password,
            database=database,
        )
    text_dsn = (dsn or "").strip()
    if text_dsn:
        return text_dsn
    if existing_dsn:
        return existing_dsn
    return ""


def _async_url(kind: str, dsn: str) -> str:
    dsn = (dsn or "").strip()
    if kind == "sqlite":
        path = dsn.replace("\\", "/")
        if "://" in path:
            return path.replace("sqlite:///", "sqlite+aiosqlite:///")
        return f"sqlite+aiosqlite:///{path}"
    if kind == "postgresql":
        if dsn.startswith("postgresql+"):
            return dsn
        if dsn.startswith("postgresql://"):
            return dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
        raise ValueError("PostgreSQL 连接信息不完整")
    if kind == "mysql":
        if dsn.startswith("mysql+"):
            return dsn
        if dsn.startswith("mysql://"):
            return dsn.replace("mysql://", "mysql+asyncmy://", 1)
        raise ValueError("MySQL 连接信息不完整")
    raise ValueError(f"不支持的数据源类型：{kind}")


def _rewrite_url_host(url: str, host: str, port: int) -> str:
    if url.startswith("sqlite"):
        return url
    return re.sub(r"@[^/]+", f"@{host}:{port}", url, count=1)


async def _load_source(source_id: str | None, source_name: str | None) -> DataSource:
    from sqlalchemy import select

    async with session_scope() as session:
        row = None
        if source_id:
            row = await session.get(DataSource, source_id)
        elif source_name:
            row = (
                await session.execute(select(DataSource).where(DataSource.name == source_name))
            ).scalar_one_or_none()
        if row is None:
            raise ValueError("数据源不存在")
        if not row.enabled:
            raise ValueError("数据源已禁用")
        session.expunge(row)
        return row


@asynccontextmanager
async def _engine_for(row: DataSource) -> AsyncIterator[AsyncEngine]:
    dsn = decrypt_secret(row.dsn_encrypted) if row.dsn_encrypted else ""
    if not dsn:
        raise ValueError("数据源未配置连接信息")

    tunnel_proc = None
    key_path = None
    try:
        if row.ssh_host_id:
            async with session_scope() as session:
                host = await session.get(HostTarget, row.ssh_host_id)
                if host is None or not host.enabled:
                    raise ValueError("关联的 SSH 主机不存在或已禁用")
                secret = decrypt_secret(host.secret_encrypted) if host.secret_encrypted else ""
                sock = socket.socket()
                sock.bind(("127.0.0.1", 0))
                local_port = sock.getsockname()[1]
                sock.close()
                tunnel_proc, key_path, err = await open_local_tunnel(
                    host=host.host,
                    port=host.port,
                    username=host.username,
                    auth_type=host.auth_type,
                    secret=secret,
                    remote_host=row.remote_host or "127.0.0.1",
                    remote_port=int(row.remote_port or 5432),
                    local_port=local_port,
                )
                if err or tunnel_proc is None:
                    raise ValueError(f"SSH 隧道失败：{err or 'unknown'}")
                url = _rewrite_url_host(_async_url(row.kind, dsn), "127.0.0.1", local_port)
        else:
            url = _async_url(row.kind, dsn)

        engine = create_async_engine(url, pool_pre_ping=True)
        try:
            yield engine
        finally:
            await engine.dispose()
    finally:
        await close_tunnel(tunnel_proc, key_path)


def _allowlist(row: DataSource) -> list[str]:
    try:
        raw = json.loads(row.table_allowlist_json or "[]")
    except json.JSONDecodeError:
        raw = []
    return [str(x).lower() for x in raw if str(x).strip()]


async def db_schema(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    del task_id
    try:
        row = await _load_source(args.get("source_id"), args.get("source_name"))
        allow = _allowlist(row)
        if not allow:
            return False, "该数据源未配置表白名单，请先在「知识与记忆 → 数据源」中设置可查询表"
        async with _engine_for(row) as engine:
            async with engine.connect() as conn:
                lines: list[str] = [f"数据源 {row.name} ({row.kind}) 可查询表："]
                for table in allow[:50]:
                    try:
                        if not re.fullmatch(r"[A-Za-z_][\w]*", table):
                            lines.append(f"- {table}: 非法表名")
                            continue
                        if row.kind == "sqlite":
                            result = await conn.execute(text(f"PRAGMA table_info({table})"))
                            cols = [f"{r[1]}:{r[2] or '?'}" for r in result.fetchall()]
                        elif row.kind == "postgresql":
                            result = await conn.execute(
                                text(
                                    "SELECT column_name, data_type FROM information_schema.columns "
                                    "WHERE table_name = :t ORDER BY ordinal_position"
                                ),
                                {"t": table},
                            )
                            cols = [f"{r[0]}:{r[1]}" for r in result.fetchall()]
                        else:
                            result = await conn.execute(
                                text(
                                    "SELECT COLUMN_NAME, DATA_TYPE FROM information_schema.COLUMNS "
                                    "WHERE TABLE_NAME = :t ORDER BY ORDINAL_POSITION"
                                ),
                                {"t": table},
                            )
                            cols = [f"{r[0]}:{r[1]}" for r in result.fetchall()]
                        lines.append(f"- {table}: {', '.join(cols) if cols else '(无列信息)'}")
                    except Exception as exc:  # noqa: BLE001
                        lines.append(f"- {table}: 读取失败 ({exc})")
        incr("tool.db_schema")
        return True, "\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        incr("tool.db_schema_fail")
        return False, str(exc)


async def sql_query(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    del task_id
    try:
        row = await _load_source(args.get("source_id"), args.get("source_name"))
        allow = set(_allowlist(row))
        if not allow:
            return False, "该数据源未配置表白名单"
        sql = _validate_select(str(args.get("sql") or ""))
        mentioned = _tables_mentioned(sql)
        if not mentioned:
            return False, "无法从 SQL 识别表名，请使用 FROM/JOIN 明确表"
        bad = mentioned - allow
        if bad:
            return False, f"表不在白名单：{', '.join(sorted(bad))}；允许：{', '.join(sorted(allow))}"
        limit = max(1, min(int(args.get("limit") or 50), 200))
        # wrap if no LIMIT present
        if not re.search(r"\blimit\b", sql, re.I):
            sql = f"SELECT * FROM ({sql}) AS _aw_q LIMIT {limit}"
        async with _engine_for(row) as engine:
            async with engine.connect() as conn:
                result = await conn.execute(text(sql))
                keys = list(result.keys())
                rows = result.fetchmany(limit)
        fmt = str(args.get("format") or "tsv").strip().lower()
        if fmt == "csv":
            import csv
            import io

            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(keys)
            for r in rows:
                writer.writerow(["" if v is None else str(v)[:500] for v in r])
            body = buf.getvalue()
            incr("tool.sql_query")
            incr("tool.sql_query_rows", float(len(rows)))
            return True, f"共 {len(rows)} 行（CSV，最多 {limit}）\n{body}"
        lines = ["\t".join(keys)]
        for r in rows:
            lines.append("\t".join("" if v is None else str(v)[:200] for v in r))
        incr("tool.sql_query")
        incr("tool.sql_query_rows", float(len(rows)))
        return True, f"共 {len(rows)} 行（最多 {limit}）\n" + "\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        incr("tool.sql_query_fail")
        return False, str(exc)


async def probe_datasource(
    *,
    kind: str,
    dsn: str,
    table_allowlist: list[str] | None = None,
    ssh_host_id: str | None = None,
    remote_host: str = "127.0.0.1",
    remote_port: int = 5432,
) -> tuple[bool, str]:
    """Ephemeral connectivity check without persisting a DataSource row."""
    from datetime import datetime, timezone
    import uuid

    row = DataSource(
        id=str(uuid.uuid4()),
        name="_probe",
        kind=kind,
        dsn_encrypted=encrypt_secret(dsn),
        table_allowlist_json=json.dumps(
            [t.strip() for t in (table_allowlist or []) if str(t).strip()],
            ensure_ascii=False,
        ),
        ssh_host_id=ssh_host_id or None,
        remote_host=remote_host or "127.0.0.1",
        remote_port=int(remote_port or 5432),
        description="",
        enabled=True,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    try:
        async with _engine_for(row) as engine:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
                allow = _allowlist(row)
                extra = ""
                if allow:
                    # peek first table if present
                    table = allow[0]
                    if re.fullmatch(r"[A-Za-z_][\w]*", table):
                        try:
                            if kind == "sqlite":
                                r = await conn.execute(text(f"PRAGMA table_info({table})"))
                                n = len(r.fetchall())
                            else:
                                r = await conn.execute(
                                    text(
                                        "SELECT COUNT(*) FROM information_schema.columns "
                                        "WHERE table_name = :t"
                                    ),
                                    {"t": table},
                                )
                                n = int(r.scalar() or 0)
                            extra = f"； 表白名单首表 {table} 列数 {n}"
                        except Exception as exc:  # noqa: BLE001
                            extra = f"； 表白名单首表 {table} 读取失败：{exc}"
                return True, f"连接成功（{kind}）{extra}"
    except Exception as exc:  # noqa: BLE001
        return False, f"连接失败：{exc}"


def datasource_dict(row: DataSource, *, include_secret_fields: bool = False) -> dict[str, Any]:
    try:
        tables = json.loads(row.table_allowlist_json or "[]")
    except json.JSONDecodeError:
        tables = []
    raw = decrypt_secret(row.dsn_encrypted) if row.dsn_encrypted else ""
    parsed = parse_dsn(row.kind, raw)
    connection = {
        "path": parsed.get("path") or "",
        "host": parsed.get("host") or "",
        "port": parsed.get("port") or default_db_port(row.kind),
        "username": parsed.get("username") or "",
        "database": parsed.get("database") or "",
        "has_password": bool(parsed.get("password")),
    }
    if include_secret_fields:
        connection["password"] = parsed.get("password") or ""
    return {
        "id": row.id,
        "name": row.name,
        "kind": row.kind,
        "has_dsn": bool(row.dsn_encrypted),
        "connection": connection,
        "table_allowlist": tables,
        "ssh_host_id": row.ssh_host_id,
        "remote_host": row.remote_host,
        "remote_port": row.remote_port,
        "description": row.description or "",
        "enabled": bool(row.enabled),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
