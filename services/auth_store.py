import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


_LOCK = threading.Lock()
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt_hex = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
    return f"pbkdf2_sha256${salt_hex}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt_hex, expected_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


class AuthStore:
    def __init__(self, data_dir: Path):
        self.users_file = data_dir / "users.json"
        self.secret_file = data_dir / ".session_secret"
        self.session_secret = self._load_or_create_secret()
        self._ensure_admin_exists()

    def _load_or_create_secret(self) -> bytes:
        env_sec = os.environ.get("SESSION_SECRET", "").strip()
        if env_sec:
            return env_sec.encode("utf-8")
        if self.secret_file.exists():
            try:
                val = self.secret_file.read_text(encoding="utf-8").strip()
                if val:
                    return val.encode("utf-8")
            except Exception:
                pass
        new_sec = secrets.token_hex(32)
        try:
            self.secret_file.write_text(new_sec, encoding="utf-8")
        except Exception:
            pass
        return new_sec.encode("utf-8")

    def _read_users_unlocked(self) -> Dict[str, Dict[str, Any]]:
        if self.users_file.exists():
            try:
                data = json.loads(self.users_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def _write_users_unlocked(self, users: Dict[str, Dict[str, Any]]) -> None:
        self.users_file.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")

    def _ensure_admin_exists(self) -> None:
        admin_user = (os.environ.get("ADMIN_USERNAME") or "admin").strip().lower()
        admin_pass = (os.environ.get("ADMIN_PASSWORD") or "Hai@2026").strip()
        with _LOCK:
            users = self._read_users_unlocked()
            # Optional pre-seeded users JSON from Render env var (survives free-tier restarts)
            seed_json = os.environ.get("SEED_USERS_JSON", "").strip()
            if seed_json and not users:
                try:
                    seeded = json.loads(seed_json)
                    if isinstance(seeded, dict):
                        users.update(seeded)
                except Exception:
                    pass

            if admin_user not in users:
                users[admin_user] = {
                    "username": admin_user,
                    "full_name": "Admin (Chủ hệ thống)",
                    "contact": "Quản trị viên",
                    "role": "admin",
                    "status": "approved",
                    "password_hash": hash_password(admin_pass),
                    "created_at": datetime.now().isoformat(),
                    "last_login": "",
                }
                self._write_users_unlocked(users)
            elif os.environ.get("ADMIN_PASSWORD"):
                # Keep env-configured admin password synced if explicitly set
                users[admin_user]["role"] = "admin"
                users[admin_user]["status"] = "approved"
                if not verify_password(admin_pass, users[admin_user].get("password_hash", "")):
                    users[admin_user]["password_hash"] = hash_password(admin_pass)
                self._write_users_unlocked(users)

    def sign_session(self, username: str) -> str:
        ts = str(int(datetime.now().timestamp()))
        payload = f"{username.lower()}|{ts}"
        sig = hmac.new(self.session_secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}|{sig}"

    def verify_session(self, cookie_val: str) -> Optional[Dict[str, Any]]:
        if not cookie_val or cookie_val.count("|") != 2:
            return None
        username, ts, sig = cookie_val.split("|", 2)
        payload = f"{username}|{ts}"
        expected = hmac.new(self.session_secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        with _LOCK:
            users = self._read_users_unlocked()
            user = users.get(username.lower())
            if not user or user.get("status") != "approved":
                return None
            return self._public_user(user)

    @staticmethod
    def _public_user(u: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "username": u.get("username", ""),
            "full_name": u.get("full_name", ""),
            "contact": u.get("contact", ""),
            "role": u.get("role", "user"),
            "status": u.get("status", "pending"),
            "created_at": u.get("created_at", ""),
            "last_login": u.get("last_login", ""),
        }

    def authenticate(self, username: str, password: str) -> Tuple[Optional[Dict[str, Any]], str]:
        uname = (username or "").strip().lower()
        if not uname or not password:
            return None, "Vui lòng nhập đầy đủ tên đăng nhập và mật khẩu."
        with _LOCK:
            users = self._read_users_unlocked()
            user = users.get(uname)
            if not user or not verify_password(password, user.get("password_hash", "")):
                return None, "Sai tên đăng nhập hoặc mật khẩu."
            status = user.get("status", "pending")
            if status == "pending":
                return None, "⏳ Tài khoản của bạn đang chờ Admin duyệt. Vui lòng liên hệ Admin để được kích hoạt!"
            if status == "blocked":
                return None, "🚫 Tài khoản này đang bị tạm khóa bởi Admin."
            user["last_login"] = datetime.now().isoformat()
            self._write_users_unlocked(users)
            return self._public_user(user), ""

    def register_user(
        self,
        username: str,
        password: str,
        full_name: str,
        contact: str = "",
        auto_approve: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        uname = (username or "").strip().lower()
        if not _USERNAME_RE.match(uname):
            return None, "Tên đăng nhập từ 3–32 ký tự, chỉ dùng chữ không dấu, số, dấu chấm (.), gạch dưới (_), gạch ngang (-)."
        if len(password or "") < 6:
            return None, "Mật khẩu phải có ít nhất 6 ký tự."
        fname = (full_name or "").strip() or uname
        with _LOCK:
            users = self._read_users_unlocked()
            if uname in users:
                return None, f"Tên đăng nhập '{uname}' đã tồn tại. Vui lòng chọn tên khác."
            users[uname] = {
                "username": uname,
                "full_name": fname[:80],
                "contact": (contact or "").strip()[:120],
                "role": "user",
                "status": "approved" if auto_approve else "pending",
                "password_hash": hash_password(password),
                "created_at": datetime.now().isoformat(),
                "last_login": "",
            }
            self._write_users_unlocked(users)
            return self._public_user(users[uname]), ""

    def list_users(self) -> List[Dict[str, Any]]:
        with _LOCK:
            users = self._read_users_unlocked()
            order = {"pending": 0, "approved": 1, "blocked": 2}
            items = [self._public_user(u) for u in users.values()]
            items.sort(key=lambda x: (0 if x["role"] == "admin" else 1, order.get(x["status"], 9), x.get("created_at", "")))
            # Put pending users right at the very top for immediate Admin attention!
            pending = [x for x in items if x["status"] == "pending"]
            rest = [x for x in items if x["status"] != "pending"]
            return pending + rest

    def pending_count(self) -> int:
        with _LOCK:
            users = self._read_users_unlocked()
            return sum(1 for u in users.values() if u.get("status") == "pending")

    def set_status(self, username: str, status: str) -> Tuple[bool, str]:
        uname = (username or "").strip().lower()
        if status not in {"approved", "pending", "blocked"}:
            return False, "Trạng thái không hợp lệ."
        with _LOCK:
            users = self._read_users_unlocked()
            if uname not in users:
                return False, "Không tìm thấy tài khoản."
            if users[uname].get("role") == "admin":
                return False, "Không thể khóa tài khoản Admin chính."
            users[uname]["status"] = status
            self._write_users_unlocked(users)
            return True, ""

    def delete_user(self, username: str) -> Tuple[bool, str]:
        uname = (username or "").strip().lower()
        with _LOCK:
            users = self._read_users_unlocked()
            if uname not in users:
                return False, "Không tìm thấy tài khoản."
            if users[uname].get("role") == "admin":
                return False, "Không thể xóa tài khoản Admin chính."
            users.pop(uname, None)
            self._write_users_unlocked(users)
            return True, ""

    def change_password(self, username: str, new_password: str) -> Tuple[bool, str]:
        uname = (username or "").strip().lower()
        if len(new_password or "") < 6:
            return False, "Mật khẩu mới phải từ 6 ký tự trở lên."
        with _LOCK:
            users = self._read_users_unlocked()
            if uname not in users:
                return False, "Không tìm thấy tài khoản."
            users[uname]["password_hash"] = hash_password(new_password)
            self._write_users_unlocked(users)
            return True, ""

    def export_raw(self) -> Dict[str, Any]:
        with _LOCK:
            return self._read_users_unlocked()

    def import_raw(self, incoming: Dict[str, Any]) -> Tuple[int, str]:
        if not isinstance(incoming, dict):
            return 0, "Dữ liệu sao lưu không đúng định dạng JSON."
        restored = 0
        with _LOCK:
            users = self._read_users_unlocked()
            for uname_raw, rec in incoming.items():
                if not isinstance(rec, dict):
                    continue
                uname = str(rec.get("username") or uname_raw).strip().lower()
                pw_hash = str(rec.get("password_hash") or "")
                if not uname or not pw_hash.startswith("pbkdf2_sha256$"):
                    continue
                role = "admin" if rec.get("role") == "admin" else "user"
                status = rec.get("status") if rec.get("status") in {"approved", "pending", "blocked"} else "pending"
                if role == "admin":
                    status = "approved"
                users[uname] = {
                    "username": uname,
                    "full_name": str(rec.get("full_name") or uname)[:80],
                    "contact": str(rec.get("contact") or "")[:120],
                    "role": role,
                    "status": status,
                    "password_hash": pw_hash,
                    "created_at": str(rec.get("created_at") or datetime.now().isoformat()),
                    "last_login": str(rec.get("last_login") or ""),
                }
                restored += 1
            if restored == 0:
                return 0, "Không tìm thấy tài khoản hợp lệ nào trong file sao lưu."
            self._write_users_unlocked(users)
        return restored, ""
