from __future__ import annotations

import asyncio
import io
import os
import socket
import tempfile
import threading
from pathlib import Path
from typing import Any


def _which(name: str) -> str | None:
    from shutil import which

    return which(name)


def _paramiko_client(
    *,
    host: str,
    port: int,
    username: str,
    auth_type: str,
    secret: str,
    timeout_sec: float = 12.0,
):
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs: dict[str, Any] = {
        "hostname": host,
        "port": int(port or 22),
        "username": username,
        "timeout": timeout_sec,
        "allow_agent": False,
        "look_for_keys": False,
    }
    if auth_type == "password":
        kwargs["password"] = secret
    else:
        # PEM / OpenSSH private key
        try:
            pkey = paramiko.RSAKey.from_private_key(io.StringIO(secret))
        except Exception:
            try:
                pkey = paramiko.Ed25519Key.from_private_key(io.StringIO(secret))
            except Exception:
                try:
                    pkey = paramiko.ECDSAKey.from_private_key(io.StringIO(secret))
                except Exception as exc:
                    raise ValueError(f"无法解析私钥：{exc}") from exc
        kwargs["pkey"] = pkey
    client.connect(**kwargs)
    return client


def _run_ssh_paramiko_sync(
    *,
    host: str,
    port: int,
    username: str,
    auth_type: str,
    secret: str,
    command: str,
    timeout_sec: float,
) -> tuple[bool, str]:
    client = None
    try:
        client = _paramiko_client(
            host=host,
            port=port,
            username=username,
            auth_type=auth_type,
            secret=secret,
            timeout_sec=min(timeout_sec, 20.0),
        )
        _stdin, stdout, stderr = client.exec_command(command, timeout=timeout_sec)
        out = stdout.read().decode("utf-8", errors="replace").strip()
        err = stderr.read().decode("utf-8", errors="replace").strip()
        code = stdout.channel.recv_exit_status()
        if code != 0:
            return False, (err or out or f"exit {code}")[:4000]
        return True, (out or "(无输出)")[:8000]
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"[:4000]
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass


async def run_ssh_command(
    *,
    host: str,
    port: int,
    username: str,
    auth_type: str,
    secret: str,
    command: str,
    timeout_sec: float = 25.0,
) -> tuple[bool, str]:
    """Run a remote command. Password auth uses Paramiko (Windows-friendly)."""
    if not host or not username:
        return False, "缺少 host 或 username"
    if not command.strip():
        return False, "命令为空"
    if not (secret or "").strip():
        return False, "缺少密码或私钥"

    auth = (auth_type or "key").strip().lower()
    if auth == "password":
        return await asyncio.to_thread(
            _run_ssh_paramiko_sync,
            host=host,
            port=port,
            username=username,
            auth_type="password",
            secret=secret,
            command=command,
            timeout_sec=timeout_sec,
        )

    # Key: prefer system OpenSSH; fall back to Paramiko
    key_path: str | None = None
    try:
        fd, key_path = tempfile.mkstemp(prefix="aw-ssh-", suffix=".pem")
        os.close(fd)
        Path(key_path).write_text(secret if secret.endswith("\n") else secret + "\n", encoding="utf-8")
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass

        args = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ConnectTimeout=12",
            "-o",
            "PreferredAuthentications=publickey",
            "-i",
            key_path,
            "-p",
            str(port or 22),
            f"{username}@{host}",
            command,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            return await asyncio.to_thread(
                _run_ssh_paramiko_sync,
                host=host,
                port=port,
                username=username,
                auth_type="key",
                secret=secret,
                command=command,
                timeout_sec=timeout_sec,
            )

        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return False, f"SSH 超时（{timeout_sec}s）"

        out = (stdout_b or b"").decode("utf-8", errors="replace").strip()
        err = (stderr_b or b"").decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            # Fall back to Paramiko if OpenSSH key format fails
            fallback = await asyncio.to_thread(
                _run_ssh_paramiko_sync,
                host=host,
                port=port,
                username=username,
                auth_type="key",
                secret=secret,
                command=command,
                timeout_sec=timeout_sec,
            )
            if fallback[0]:
                return fallback
            detail = err or out or f"exit {proc.returncode}"
            return False, detail[:4000]
        return True, (out or "(无输出)")[:8000]
    finally:
        if key_path:
            try:
                Path(key_path).unlink(missing_ok=True)
            except OSError:
                pass


class _ParamikoTunnel:
    """Keep a Paramiko forward tunnel alive until closed."""

    def __init__(self, client, transport, server: socket.socket, thread: threading.Thread):
        self.client = client
        self.transport = transport
        self.server = server
        self.thread = thread
        self._stop = threading.Event()

    def close(self) -> None:
        self._stop.set()
        try:
            self.server.close()
        except OSError:
            pass
        try:
            self.client.close()
        except Exception:  # noqa: BLE001
            pass


def _open_paramiko_tunnel_sync(
    *,
    host: str,
    port: int,
    username: str,
    auth_type: str,
    secret: str,
    remote_host: str,
    remote_port: int,
    local_port: int,
) -> tuple[Any, str]:
    import paramiko
    from paramiko import ChannelException

    client = _paramiko_client(
        host=host,
        port=port,
        username=username,
        auth_type=auth_type,
        secret=secret,
    )
    transport = client.get_transport()
    if transport is None:
        client.close()
        return None, "SSH transport 不可用"

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", local_port))
    server.listen(32)
    server.settimeout(1.0)

    stop = threading.Event()

    def _accept_loop() -> None:
        while not stop.is_set():
            try:
                local_sock, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                channel = transport.open_channel(
                    "direct-tcpip",
                    (remote_host, int(remote_port)),
                    local_sock.getpeername(),
                )
            except (ChannelException, Exception):
                local_sock.close()
                continue

            def _pipe(src, dst) -> None:
                try:
                    while True:
                        data = src.recv(32768)
                        if not data:
                            break
                        dst.sendall(data)
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    try:
                        src.close()
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        dst.close()
                    except Exception:  # noqa: BLE001
                        pass

            threading.Thread(target=_pipe, args=(local_sock, channel), daemon=True).start()
            threading.Thread(target=_pipe, args=(channel, local_sock), daemon=True).start()

    thread = threading.Thread(target=_accept_loop, daemon=True)
    tunnel = _ParamikoTunnel(client, transport, server, thread)
    tunnel._stop = stop  # type: ignore[attr-defined]
    thread.start()
    return tunnel, ""


async def open_local_tunnel(
    *,
    host: str,
    port: int,
    username: str,
    auth_type: str,
    secret: str,
    remote_host: str,
    remote_port: int,
    local_port: int,
) -> tuple[Any, str | None, str]:
    """Start local forward tunnel. Returns (handle, key_path, error).

    Password auth always uses Paramiko. Key auth prefers OpenSSH `-L`, falls back to Paramiko.
    """
    auth = (auth_type or "key").strip().lower()
    if auth == "password" or not _which("ssh"):
        handle, err = await asyncio.to_thread(
            _open_paramiko_tunnel_sync,
            host=host,
            port=port,
            username=username,
            auth_type=auth,
            secret=secret,
            remote_host=remote_host,
            remote_port=remote_port,
            local_port=local_port,
        )
        return handle, None, err

    key_path: str | None = None
    env = os.environ.copy()
    args = [
        "ssh",
        "-N",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ConnectTimeout=12",
        "-L",
        f"{local_port}:{remote_host}:{remote_port}",
        "-p",
        str(port or 22),
    ]
    fd, key_path = tempfile.mkstemp(prefix="aw-ssh-tun-", suffix=".pem")
    os.close(fd)
    Path(key_path).write_text(secret if secret.endswith("\n") else secret + "\n", encoding="utf-8")
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    args.extend(["-i", key_path, f"{username}@{host}"])

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except FileNotFoundError:
        handle, err = await asyncio.to_thread(
            _open_paramiko_tunnel_sync,
            host=host,
            port=port,
            username=username,
            auth_type="key",
            secret=secret,
            remote_host=remote_host,
            remote_port=remote_port,
            local_port=local_port,
        )
        return handle, key_path, err

    await asyncio.sleep(0.6)
    if proc.returncode is not None:
        err = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""
        # Paramiko fallback
        handle, err2 = await asyncio.to_thread(
            _open_paramiko_tunnel_sync,
            host=host,
            port=port,
            username=username,
            auth_type="key",
            secret=secret,
            remote_host=remote_host,
            remote_port=remote_port,
            local_port=local_port,
        )
        if handle is not None:
            return handle, key_path, ""
        return None, key_path, err or err2 or f"隧道退出 code={proc.returncode}"
    return proc, key_path, ""


async def close_tunnel(proc: Any, key_path: str | None) -> None:
    if proc is None:
        pass
    elif isinstance(proc, _ParamikoTunnel):
        await asyncio.to_thread(proc.close)
    elif hasattr(proc, "returncode") and proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except asyncio.TimeoutError:
            proc.kill()
    if key_path:
        try:
            Path(key_path).unlink(missing_ok=True)
        except OSError:
            pass


def host_dict(row: Any, *, include_secret_set: bool = True) -> dict[str, Any]:
    import json
    from datetime import datetime

    def _parse(raw: str, default):
        try:
            if not raw:
                return default
            return json.loads(raw)
        except json.JSONDecodeError:
            return default

    return {
        "id": row.id,
        "name": row.name,
        "host": row.host,
        "port": row.port,
        "username": row.username,
        "auth_type": row.auth_type,
        "has_secret": bool(row.secret_encrypted) if include_secret_set else False,
        "check_allowlist": _parse(row.check_allowlist_json, ["uptime", "disk", "memory", "load"]),
        "tags": _parse(row.tags_json, []),
        "last_status": _parse(row.last_status_json, {}),
        "last_checked_at": row.last_checked_at.isoformat()
        if isinstance(row.last_checked_at, datetime)
        else None,
        "description": row.description or "",
        "enabled": bool(row.enabled),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
