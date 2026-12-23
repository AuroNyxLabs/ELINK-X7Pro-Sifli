#!/usr/bin/env python3
"""ELINK X7 Pro <-> atlas-core Box LAN Sync Bridge (zero-root, read-only against Vault).

Runs in ordinary user space on atlas-core (default 0.0.0.0:8790) WITHOUT modifying
production elink-kernel.service (127.0.0.1:8788) or Obsidian Gilgamesh.

Security:
  - /v1/health is unauthenticated (status & counts only; no secrets or personal text).
  - All /v1/x7/* endpoints require Authorization: Bearer <token> checked via
    hmac.compare_digest against ~/.config/elink/x7_bridge_token (chmod 600).
  - Vault & production SQLite DBs are opened strictly READ-ONLY.
  - Incoming X7 Pro ops are deduplicated idempotently by (device_id, op_id) in
    ~/.local/state/elink/x7_inbox.sqlite3 (no unverified writes to production DBs).

Usage:
  python3 x7_box_bridge.py --init-token
  python3 x7_box_bridge.py --export-dir /tmp/x7_export --vault /Users/atlas/Obsidian/Gilgamesh
  python3 x7_box_bridge.py --self-test --vault /Users/atlas/Obsidian/Gilgamesh
  python3 x7_box_bridge.py --bind 0.0.0.0 --port 8790
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DEFAULT_VAULT = Path("/var/lib/elink/obsidian/Gilgamesh")
DEFAULT_STATE = Path("/var/lib/elink/kernel/state")
DEFAULT_KERNEL_URL = "http://127.0.0.1:8788/v1/health"
DEFAULT_TOKEN_FILE = Path.home() / ".config/elink/x7_bridge_token"
DEFAULT_INBOX_DB = Path.home() / ".local/state/elink/x7_inbox.sqlite3"


def load_or_create_token(path: Path, create: bool = False) -> str:
    if path.is_file():
        tok = path.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    if not create:
        raise FileNotFoundError(f"Missing token file: {path} (run with --init-token)")
    path.parent.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_urlsafe(32)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fp:
        fp.write(tok + "\n")
    return tok


def init_inbox(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as con:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS x7_ops (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                op_id TEXT NOT NULL,
                op_type TEXT NOT NULL,
                object_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                received_at REAL NOT NULL,
                UNIQUE(device_id, op_id)
            )
            """
        )


def inbox_cursor(db_path: Path) -> int:
    if not db_path.is_file():
        return 0
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as con:
        row = con.execute("SELECT COALESCE(MAX(seq), 0) FROM x7_ops").fetchone()
        return int(row[0] if row else 0)


def record_op(db_path: Path, doc: dict[str, Any]) -> tuple[bool, int]:
    init_inbox(db_path)
    device_id = str(doc.get("device_id") or "x7pro")[:48]
    op_id = str(doc.get("op_id") or "").strip()[:64]
    if not op_id:
        canon = json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8")
        op_id = "op-" + hashlib.sha256(canon).hexdigest()[:16]
    op_type = str(doc.get("type") or doc.get("op_type") or "update")[:24]
    object_id = str(doc.get("object_id") or doc.get("id") or doc.get("word") or "")[:64]
    payload_val = doc.get("payload")
    if payload_val is None:
        payload_val = {k: v for k, v in doc.items() if k not in ("device_id", "op_id", "type", "op_type", "object_id")}
    payload_json = json.dumps(payload_val, ensure_ascii=False)[:1024]
    with sqlite3.connect(str(db_path)) as con:
        cur = con.execute(
            """
            INSERT OR IGNORE INTO x7_ops (device_id, op_id, op_type, object_id, payload_json, received_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (device_id, op_id, op_type, object_id, payload_json, time.time()),
        )
        inserted = cur.rowcount > 0
        seq_row = con.execute("SELECT COALESCE(MAX(seq), 0) FROM x7_ops").fetchone()
        return inserted, int(seq_row[0] if seq_row else 0)


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1]
    return s


def parse_frontmatter(text: str) -> dict[str, Any]:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}
    block = text[4:end]
    out: dict[str, Any] = {}
    cur_key: str | None = None
    for raw in block.splitlines():
        if not raw.strip():
            continue
        if raw.startswith("  - ") and cur_key:
            val = _strip_quotes(raw[4:])
            if isinstance(out.get(cur_key), list):
                out[cur_key].append(val)
            else:
                out[cur_key] = [val]
            continue
        m = re.match(r"^([A-Za-z0-9_]+):\s*(.*)$", raw)
        if m:
            k, v = m.group(1), m.group(2).strip()
            if v == "" or v == "[]":
                out[k] = []
                cur_key = k
            else:
                out[k] = _strip_quotes(v)
                cur_key = None
    return out


def collect_vocab_tsv(vault: Path) -> tuple[str, int]:
    """Read-only export of Gilgamesh/04 Vocabulary/words/*.md -> TSV for X7 Pro FSRS-5."""
    words_dir = vault / "04 Vocabulary" / "words"
    if not words_dir.is_dir():
        return "", 0
    lines: list[str] = []
    for p in sorted(words_dir.glob("*.md")):
        try:
            fm = parse_frontmatter(p.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
        word = str(fm.get("word") or p.stem).strip()
        if not word:
            continue
        phonetic = str(fm.get("phonetic") or "").strip() if not isinstance(fm.get("phonetic"), list) else ""
        pos_list = fm.get("pos") if isinstance(fm.get("pos"), list) else []
        zh_list = fm.get("meaning_zh") if isinstance(fm.get("meaning_zh"), list) else ([fm["meaning_zh"]] if fm.get("meaning_zh") else [])
        en_list = fm.get("meaning_en") if isinstance(fm.get("meaning_en"), list) else []
        zh = "；".join(str(x).strip() for x in zh_list if str(x).strip())
        if not zh and en_list:
            zh = str(en_list[0]).strip()
        if not zh:
            continue
        prefix_parts = [x for x in (phonetic, " ".join(str(x) for x in pos_list).strip()) if x]
        back = (f"{' '.join(prefix_parts)} · {zh}" if prefix_parts else zh)
        # Keep within X7 Pro field sizes (front<=63 B, back<=95 B UTF-8 safe)
        front_clean = word.replace("\t", " ").replace("\n", " ")[:48]
        back_clean = back.replace("\t", " ").replace("\n", " ")
        # Truncate cleanly on UTF-8 boundary <= 90 bytes
        enc = back_clean.encode("utf-8")
        if len(enc) > 90:
            back_clean = enc[:87].decode("utf-8", "ignore") + "…"
        lines.append(f"{front_clean}\t{back_clean}")
    return ("\n".join(lines) + ("\n" if lines else "")), len(lines)


def collect_courses_text(vault: Path) -> tuple[str, int]:
    """Read-only compact course list from Gilgamesh/03 Sea/大学本科课程/ (<= 480 B for X7 Pro)."""
    cdir = vault / "03 Sea" / "大学本科课程"
    if not cdir.is_dir():
        return "", 0
    names: list[str] = []
    seen: set[str] = set()
    for p in sorted(cdir.iterdir()):
        if p.name.startswith("."):
            continue
        name = p.stem if p.is_file() else p.name
        if "课件原文" in name:
            continue
        if name not in seen:
            seen.add(name)
            names.append(name)
    if not names:
        return "", 0
    body = "· " + "\n· ".join(names)
    enc = body.encode("utf-8")
    if len(enc) > 480:
        body = enc[:477].decode("utf-8", "ignore") + "…"
    return body + "\n", len(names)


def collect_today_json(state_dir: Path) -> tuple[str, int]:
    """Read-only export of open reminders/tasks from kernel.sqlite3 into x7_task_list_t JSON."""
    items: list[dict[str, Any]] = []
    kdb = state_dir / "kernel.sqlite3"
    if kdb.is_file():
        try:
            con = sqlite3.connect(f"file:{kdb}?mode=ro", uri=True, timeout=0.5)  # never stall a X7 sync for 5 s on a writer lock
            con.row_factory = sqlite3.Row
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "tasks" in tables:
                cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
                id_col = "id" if "id" in cols else ("task_id" if "task_id" in cols else None)
                title_col = "title" if "title" in cols else ("text" if "text" in cols else None)
                st_col = "status" if "status" in cols else None
                if id_col and title_col:
                    for row in con.execute(f"SELECT * FROM tasks LIMIT 20"):
                        status = str(row[st_col]) if st_col and row[st_col] is not None else "open"
                        if status in ("cancelled", "deleted"):
                            continue
                        items.append(
                            {
                                "id": str(row[id_col])[:22],
                                "title": str(row[title_col])[:60],
                                "status": "done" if status in ("done", "completed") else "open",
                                "revision": 1,
                                "deleted": False,
                            }
                        )
            elif "reminders" in tables:
                cols = {r[1] for r in con.execute("PRAGMA table_info(reminders)")}
                id_col = "reminder_id" if "reminder_id" in cols else ("id" if "id" in cols else None)
                title_col = "title" if "title" in cols else ("text" if "text" in cols else None)
                st_col = "status" if "status" in cols else ("state" if "state" in cols else None)
                req_col = "request_id" if "request_id" in cols else None
                start_col = "starts_at" if "starts_at" in cols else ("next_run_at" if "next_run_at" in cols else None)
                if id_col and title_col:
                    for row in con.execute("SELECT * FROM reminders ORDER BY starts_at ASC, rowid DESC LIMIT 40"):
                        status = str(row[st_col]).lower() if st_col and row[st_col] is not None else "scheduled"
                        # Only export active/pending user reminders; never leak fired/accepted/cancelled or harness tests!
                        if status not in ("scheduled", "pending", "open", "due"):
                            continue
                        req_id = str(row[req_col] or "").lower() if req_col else ""
                        if req_id.startswith(("phase0", "selftest", "smoke", "test-", "harness")):
                            continue
                        title = str(row[title_col] or "").strip()
                        if not title:
                            continue
                        due_disp = ""
                        if start_col and row[start_col]:
                            try:
                                from datetime import datetime, timezone, timedelta
                                dt = datetime.fromisoformat(str(row[start_col]).replace("Z", "+00:00"))
                                cst = dt.astimezone(timezone(timedelta(hours=8)))
                                due_disp = cst.strftime("%m月%d日 %H:%M")
                            except Exception:
                                due_disp = str(row[start_col])[:16]
                        items.append(
                            {
                                "id": str(row[id_col])[:22],
                                "title": title[:60],
                                "due": due_disp,
                                "status": "open",
                                "done": False,
                                "revision": 1,
                                "deleted": False,
                            }
                        )
            con.close()
        except sqlite3.Error:
            pass
    doc = {"schema_v": 2, "items": items}
    return json.dumps(doc, ensure_ascii=False), len(items)


def probe_kernel(kernel_url: str) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(kernel_url, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            ver = data.get("version") or {}
            commit = str(ver.get("commit") or "")[:7]
            return {"kernel_up": resp.status == 200, "kernel_commit": commit}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return {"kernel_up": False, "kernel_commit": ""}


class BridgeServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address, handler_cls, *, vault: Path, state_dir: Path,
                 inbox_db: Path, token: str, kernel_url: str):
        super().__init__(server_address, handler_cls)
        self.vault = vault
        self.state_dir = state_dir
        self.inbox_db = inbox_db
        self.token = token
        self.kernel_url = kernel_url


class BridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        # Never log Authorization headers or tokens.
        sys.stderr.write(f"[x7-bridge] {self.client_address[0]} {fmt % args}\n")

    def _send_bytes(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, obj: dict[str, Any]) -> None:
        self._send_bytes(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _auth_ok(self) -> bool:
        hdr = self.headers.get("Authorization", "")
        if not hdr.startswith("Bearer "):
            return False
        got = hdr[7:].strip()
        return hmac.compare_digest(got, self.server.token)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/v1/health":
            _, vc = collect_vocab_tsv(self.server.vault)
            _, cc = collect_courses_text(self.server.vault)
            _, tc = collect_today_json(self.server.state_dir)
            kinfo = probe_kernel(self.server.kernel_url)
            self._send_json(
                200,
                {
                    "status": "ok",
                    "role": "x7-box-bridge",
                    "commit": kinfo["kernel_commit"] or "bridge",
                    "kernel_up": kinfo["kernel_up"],
                    "server_epoch": int(time.time()),
                    "vocab": vc,
                    "courses": cc,
                    "todos": tc,
                    "cursor": inbox_cursor(self.server.inbox_db),
                },
            )
            return

        if not self._auth_ok():
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return

        if path == "/v1/x7/study.tsv":
            tsv, _ = collect_vocab_tsv(self.server.vault)
            self._send_bytes(200, tsv.encode("utf-8"), "text/tab-separated-values; charset=utf-8")
            return
        if path == "/v1/x7/courses.json":
            txt, _ = collect_courses_text(self.server.vault)
            self._send_bytes(200, txt.encode("utf-8"), "text/plain; charset=utf-8")
            return
        if path == "/v1/x7/today.json":
            js, _ = collect_today_json(self.server.state_dir)
            self._send_bytes(200, js.encode("utf-8"), "application/json; charset=utf-8")
            return

        self._send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/v1/x7/study":
            if not self._auth_ok():
                self._send_json(401, {"ok":False})
                return
            try:
                size = int(self.headers.get("Content-Length",0))
                if not 0 < size <= 600*1024:
                    raise ValueError("size")
                self.connection.settimeout(8)
                raw = self.rfile.read(size)
                if len(raw)!=size:
                    raise ValueError("short input")
                result = self.server.study.sync(raw,record_op,lambda:collect_today_json(self.server.state_dir)[0])
            except (ValueError,TypeError,OverflowError):
                self._send_json(400, {"ok":False,"error":"study_input"})
                return
            self._send_bytes(200,result,"application/octet-stream")
            return
        if path != "/v1/x7/ops":
            self._send_json(404, {"ok": False, "error": "not_found"})
            return
        if not self._auth_ok():
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0 or length > 65536:
                raise ValueError("bad content-length")
            raw = self.rfile.read(length).decode("utf-8").strip()
            docs: list[dict[str, Any]] = []
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    docs = [parsed]
                elif isinstance(parsed, list):
                    docs = [x for x in parsed if isinstance(x, dict)]
                else:
                    raise ValueError("body must be JSON object/array or JSONL")
            except json.JSONDecodeError:
                # Multi-line JSONL from X7 Pro ops_outbox.jsonl
                for ln in raw.splitlines():
                    ln = ln.strip()
                    if not ln:
                        continue
                    item = json.loads(ln)
                    if not isinstance(item, dict):
                        raise ValueError("JSONL line must be JSON object")
                    docs.append(item)
            if not docs:
                raise ValueError("empty ops batch")
            inserted_any = False
            inserted_count = 0
            cursor = inbox_cursor(self.server.inbox_db)
            last_op_id = ""
            for doc in docs:
                ins, cursor = record_op(self.server.inbox_db, doc)
                if ins:
                    inserted_any = True
                    inserted_count += 1
                last_op_id = str(doc.get("op_id") or "")
            self._send_json(
                200,
                {
                    "ok": True,
                    "inserted": inserted_any,
                    "inserted_count": inserted_count,
                    "total": len(docs),
                    "op_id": last_op_id,
                    "cursor": cursor,
                },
            )
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})


def export_bundle(out_dir: Path, vault: Path, state_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    tsv, vc = collect_vocab_tsv(vault)
    courses, cc = collect_courses_text(vault)
    today_js, tc = collect_today_json(state_dir)
    (out_dir / "study.tsv").write_text(tsv, encoding="utf-8")
    (out_dir / "courses.json").write_text(courses, encoding="utf-8")
    (out_dir / "today.json").write_text(today_js, encoding="utf-8")
    print(f"EXPORTED -> {out_dir} | vocab={vc} courses={cc} todos={tc}")


def run_self_test(vault: Path, state_dir: Path) -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        tok = secrets.token_urlsafe(16)
        db = tmp / "inbox.sqlite3"
        srv = BridgeServer(("127.0.0.1", 0), BridgeHandler, vault=vault, state_dir=state_dir,
                           inbox_db=db, token=tok, kernel_url="http://127.0.0.1:1/none")
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            # 1. /v1/health unauthenticated
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=2) as r:
                h = json.loads(r.read().decode("utf-8"))
                assert r.status == 200 and h["status"] == "ok", h
                print(f"[OK] /v1/health: vocab={h['vocab']} courses={h['courses']} todos={h['todos']}")

            # 2. Unauthorized rejected
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/x7/study.tsv", timeout=2)
                raise AssertionError("expected 401")
            except urllib.error.HTTPError as e:
                assert e.code == 401
                print("[OK] /v1/x7/study.tsv without Bearer -> 401")

            # 3. Authorized pull
            hdr = {"Authorization": f"Bearer {tok}"}
            for ep in ("study.tsv", "courses.json", "today.json"):
                req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/x7/{ep}", headers=hdr)
                with urllib.request.urlopen(req, timeout=2) as r:
                    body = r.read().decode("utf-8")
                    assert r.status == 200
                    print(f"[OK] /v1/x7/{ep}: {len(body)} chars")

            # 4. Idempotent op push
            payload = json.dumps({"device_id": "x7pro", "op_id": "op-selftest-1", "type": "complete", "object_id": "td-1", "payload": {"done": True}}).encode("utf-8")
            for expect_ins in (True, False):
                req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/x7/ops", data=payload,
                                             headers={**hdr, "Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=2) as r:
                    res = json.loads(r.read().decode("utf-8"))
                    assert res["ok"] and res["inserted"] is expect_ins, res
            print("[OK] /v1/x7/ops idempotency verified (1st inserted=True, 2nd inserted=False)")
        finally:
            srv.shutdown()
            srv.server_close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    ap.add_argument("--kernel-url", default=DEFAULT_KERNEL_URL)
    ap.add_argument("--token-file", type=Path, default=DEFAULT_TOKEN_FILE)
    ap.add_argument("--inbox-db", type=Path, default=DEFAULT_INBOX_DB)
    ap.add_argument("--init-token", action="store_true")
    ap.add_argument("--export-dir", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.init_token:
        load_or_create_token(args.token_file, create=True)
        print(f"TOKEN_READY: {args.token_file} (chmod 600, not printed)")
        return 0
    if args.export_dir:
        export_bundle(args.export_dir, args.vault, args.state_dir)
        return 0
    if args.self_test:
        return run_self_test(args.vault, args.state_dir)

    tok = load_or_create_token(args.token_file, create=True)
    init_inbox(args.inbox_db)
    srv = BridgeServer((args.bind, args.port), BridgeHandler, vault=args.vault,
                       state_dir=args.state_dir, inbox_db=args.inbox_db,
                       token=tok, kernel_url=args.kernel_url)
    from study import Study
    srv.study = Study(args.inbox_db)
    print(f"[x7-bridge] Listening on {args.bind}:{args.port} | vault={args.vault} | auth=Bearer")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
