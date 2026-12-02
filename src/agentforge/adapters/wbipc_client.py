"""WorkBuddy Local RPC (wbipc) client — protocol 1 over Windows named pipe.

Reads endpoint+ticket from ~/.workbuddy/wbipc/endpoint.json at runtime.
Never logs the ticket value.

I/O is sequential Win32 ReadFile/WriteFile on one handle. Concurrent sync
read+write on the same named-pipe handle fails (ERROR_NO_DATA / EINVAL).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class WbipcError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def default_endpoint_path() -> Path:
    return Path.home() / ".workbuddy" / "wbipc" / "endpoint.json"


def load_endpoint(path: Path | None = None) -> tuple[str, str]:
    target = path or default_endpoint_path()
    if not target.is_file():
        raise WbipcError("endpoint_missing", f"wbipc endpoint file not found: {target}")
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WbipcError("endpoint_invalid", f"cannot parse wbipc endpoint: {exc}") from exc
    endpoint = str(raw.get("endpoint") or "")
    ticket = str(raw.get("ticket") or "")
    if not endpoint or not ticket:
        raise WbipcError("endpoint_invalid", "wbipc endpoint/ticket missing")
    return endpoint, ticket


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def ticket_id_hex(ticket: str) -> str:
    # Protocol uses hex of first 8 bytes of SHA-256(ticket), not full digest.
    return hashlib.sha256(ticket.encode()).digest()[:8].hex()


def _proof_payload(
    role: str, protocol: int, endpoint: str, client_nonce: str, server_nonce: str
) -> bytes:
    parts = [
        (b"wbipc-s" if role == "server" else b"wbipc-c"),
        str(protocol).encode(),
        endpoint.encode(),
        client_nonce.encode(),
        server_nonce.encode(),
    ]
    out = bytearray()
    for part in parts:
        out += len(part).to_bytes(4, "big")
        out += part
    return bytes(out)


def make_proof(
    ticket: str,
    *,
    role: str,
    protocol: int,
    endpoint: str,
    client_nonce: str,
    server_nonce: str,
) -> str:
    digest = hmac.new(
        ticket.encode(),
        _proof_payload(role, protocol, endpoint, client_nonce, server_nonce),
        hashlib.sha256,
    ).digest()
    return _b64url(digest)


class _PipeHandle:
    """Duplex named-pipe I/O via CreateFileW + sequential ReadFile/WriteFile."""

    def __init__(self, endpoint: str) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._k32 = ctypes.windll.kernel32
        self._k32.WaitNamedPipeW(ctypes.c_wchar_p(endpoint), 5000)

        generic_read = 0x80000000
        generic_write = 0x40000000
        open_existing = 3
        file_attribute_normal = 0x80
        invalid = ctypes.c_void_p(-1).value

        create_file = self._k32.CreateFileW
        create_file.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create_file.restype = wintypes.HANDLE
        handle = create_file(
            endpoint,
            generic_read | generic_write,
            0,
            None,
            open_existing,
            file_attribute_normal,
            None,
        )
        if int(handle) in {0, -1} or handle == invalid:
            err = int(self._k32.GetLastError())
            raise OSError(f"CreateFileW failed for wbipc pipe (err={err})")
        self._handle = handle

        self._write_file = self._k32.WriteFile
        self._write_file.argtypes = [
            wintypes.HANDLE,
            wintypes.LPCVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        self._write_file.restype = wintypes.BOOL

        self._read_file = self._k32.ReadFile
        self._read_file.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        self._read_file.restype = wintypes.BOOL

    def write(self, data: bytes) -> int:
        written = self._wintypes.DWORD(0)
        ok = self._write_file(self._handle, data, len(data), self._ctypes.byref(written), None)
        if not ok:
            err = int(self._k32.GetLastError())
            raise OSError(f"WriteFile failed (err={err})")
        return int(written.value)

    def read(self, n: int = 65536) -> bytes:
        buf = (self._ctypes.c_char * n)()
        nread = self._wintypes.DWORD(0)
        ok = self._read_file(self._handle, buf, n, self._ctypes.byref(nread), None)
        if not ok:
            err = int(self._k32.GetLastError())
            if err in {109, 232, 233}:  # broken / no data / not connected
                return b""
            raise OSError(f"ReadFile failed (err={err})")
        n_ok = int(nread.value)
        return memoryview(buf).tobytes()[:n_ok]

    def close(self) -> None:
        try:
            self._k32.CloseHandle(self._handle)
        except Exception:  # noqa: BLE001
            pass


def _open_pipe(endpoint: str) -> _PipeHandle:
    return _PipeHandle(endpoint)


@dataclass
class WbipcSession:
    endpoint: str
    protocol: int
    connection_epoch: str
    methods: list[str] = field(default_factory=list)
    pipes: list[str] = field(default_factory=list)  # legacy alias of methods
    max_inflight: int = 1
    client_kind: str = "agentforge"


class WbipcClient:
    """Newline-delimited JSON Local RPC over the WorkBuddy named pipe."""

    def __init__(
        self,
        *,
        endpoint: str,
        ticket: str,
        client_kind: str = "agentforge",
        client_id: str = "agentforge",
    ) -> None:
        self.endpoint = endpoint
        self._ticket = ticket
        self.client_kind = client_kind
        self.client_id = client_id
        self._pipe: _PipeHandle | None = None
        self._buf = b""
        self.session: WbipcSession | None = None

    def connect(self, *, handshake_timeout: float = 5.0) -> WbipcSession:
        try:
            self._pipe = _open_pipe(self.endpoint)
        except OSError as exc:
            raise WbipcError("pipe_open_failed", f"cannot open wbipc pipe: {exc}") from exc
        self._buf = b""
        client_nonce = _b64url(secrets.token_bytes(16))
        self.send(
            {
                "type": "session_hello",
                "protocol_min": 1,
                "protocol_max": 2,
                "client_nonce": client_nonce,
                "ticket_id": ticket_id_hex(self._ticket),
                "client": {"kind": self.client_kind, "id": self.client_id},
            }
        )
        challenge = self.recv(timeout=handshake_timeout)
        if challenge.get("type") == "session_hello_error":
            raise WbipcError(
                str(challenge.get("code") or "hello_error"),
                f"wbipc hello rejected: {challenge.get('code')}",
            )
        if challenge.get("type") != "session_challenge":
            raise WbipcError("protocol_mismatch", f"unexpected frame: {challenge.get('type')}")
        protocol = int(challenge["protocol"])
        server_nonce = str(challenge["server_nonce"])
        server_proof = str(challenge["server_proof"])
        expected = make_proof(
            self._ticket,
            role="server",
            protocol=protocol,
            endpoint=self.endpoint,
            client_nonce=client_nonce,
            server_nonce=server_nonce,
        )
        if not hmac.compare_digest(expected, server_proof):
            raise WbipcError("endpoint_untrusted", "wbipc server proof mismatch")
        self.send(
            {
                "type": "session_prove",
                "client_proof": make_proof(
                    self._ticket,
                    role="client",
                    protocol=protocol,
                    endpoint=self.endpoint,
                    client_nonce=client_nonce,
                    server_nonce=server_nonce,
                ),
            }
        )
        ack = self.recv(timeout=handshake_timeout)
        if ack.get("type") != "session_hello_ack":
            raise WbipcError(
                str(ack.get("code") or "prove_failed"),
                f"wbipc prove rejected: {ack.get('type')} code={ack.get('code')}",
            )
        methods = [str(x) for x in (ack.get("methods") or ack.get("pipes") or [])]
        self.session = WbipcSession(
            endpoint=self.endpoint,
            protocol=protocol,
            connection_epoch=str(ack.get("connection_epoch") or ""),
            methods=methods,
            pipes=methods,
            max_inflight=int(ack.get("max_inflight") or 1),
            client_kind=self.client_kind,
        )
        return self.session

    def send(self, obj: dict[str, Any]) -> None:
        if self._pipe is None:
            raise WbipcError("not_connected", "wbipc client is not connected")
        try:
            self._pipe.write((json.dumps(obj, separators=(",", ":")) + "\n").encode())
        except OSError as exc:
            raise WbipcError("pipe_write_failed", f"wbipc write failed: {exc}") from exc

    def recv(self, timeout: float = 5.0) -> dict[str, Any]:
        if self._pipe is None:
            raise WbipcError("not_connected", "wbipc client is not connected")
        deadline = time.time() + timeout
        while time.time() < deadline:
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line.decode())
                except json.JSONDecodeError as exc:
                    raise WbipcError("pipe_read_failed", f"wbipc bad json: {exc}") from exc
                if not isinstance(payload, dict):
                    raise WbipcError("pipe_read_failed", "wbipc json root must be an object")
                return payload
            remaining = max(0.0, deadline - time.time())
            if remaining <= 0:
                break
            try:
                chunk = self._pipe.read(65536)
            except OSError as exc:
                raise WbipcError("pipe_read_failed", f"wbipc read failed: {exc}") from exc
            if not chunk:
                # Blocking ReadFile returned empty — treat as disconnect/timeout path.
                time.sleep(0.01)
                continue
            self._buf += chunk
        raise WbipcError("timeout", "wbipc recv timed out")

    def invoke(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 10.0,
        mode: str | None = None,
    ) -> dict[str, Any]:
        req_id = f"af-{secrets.token_hex(8)}"
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        # Channel methods (c:pipe/method) require mode 'call' | 'stream'.
        if mode is not None:
            payload["mode"] = mode
        elif method.startswith("c:"):
            payload["mode"] = "call"
        self.send(payload)
        deadline = time.time() + timeout
        while time.time() < deadline:
            frame = self.recv(timeout=max(0.1, deadline - time.time()))
            if frame.get("id") == req_id:
                return frame
            # Skip unsolicited notifications (no matching id).
            if frame.get("jsonrpc") == "2.0" and frame.get("id") is None:
                continue
        raise WbipcError("timeout", f"wbipc invoke timed out: {method}")

    def list_pipes(self, *, timeout: float = 5.0) -> list[str]:
        frame = self.invoke("broker/ListPipes", {}, timeout=timeout)
        if frame.get("error"):
            err = frame["error"]
            raise WbipcError(
                str(err.get("code") if isinstance(err, dict) else "list_pipes_failed"),
                str(err.get("message") if isinstance(err, dict) else err),
            )
        result = frame.get("result") or {}
        return [str(x) for x in (result.get("pipes") or [])]

    def get_pipe(self, pipe: str, *, timeout: float = 5.0) -> dict[str, Any]:
        frame = self.invoke("broker/GetPipe", {"pipe": pipe}, timeout=timeout)
        if frame.get("error"):
            err = frame["error"]
            raise WbipcError(
                str(err.get("code") if isinstance(err, dict) else "get_pipe_failed"),
                str(err.get("message") if isinstance(err, dict) else err),
            )
        result = frame.get("result")
        if not isinstance(result, dict):
            raise WbipcError("get_pipe_failed", "broker/GetPipe returned no result")
        return result

    def close(self) -> None:
        if self._pipe is not None:
            try:
                self._pipe.close()
            except Exception:  # noqa: BLE001
                pass
            self._pipe = None
        self.session = None


def connect_default(
    *,
    client_kind: str = "agentforge",
    client_id: str = "agentforge",
    endpoint_path: Path | None = None,
) -> WbipcClient:
    endpoint, ticket = load_endpoint(endpoint_path)
    client = WbipcClient(
        endpoint=endpoint,
        ticket=ticket,
        client_kind=client_kind,
        client_id=client_id,
    )
    client.connect()
    return client


def probe_wbipc_available(endpoint_path: Path | None = None) -> dict[str, Any]:
    """Presence probe only — does not keep a session open."""
    try:
        endpoint, ticket = load_endpoint(endpoint_path)
    except WbipcError as exc:
        return {
            "available": False,
            "detail": exc.message,
            "code": exc.code,
            "ticketPresent": False,
        }
    return {
        "available": True,
        "detail": "wbipc endpoint present",
        "endpointKind": "named_pipe" if "pipe" in endpoint.lower() else "other",
        "ticketPresent": bool(ticket),
        # Never include ticket or full endpoint path with ticket material.
        "endpointStem": endpoint.rsplit("\\", 1)[-1][:32],
    }
