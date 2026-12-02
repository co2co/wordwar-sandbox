"""本机 WorkBuddy 登录态只读复用、上游目录发现与多账号池调度。

严格遵循《本机客户端登录态复用与多账号 LLM 池化接入：设计规范与项目接入逻辑》：
- 桌面端 auth 文件只读，绝不修改或回写；
- 静态加密字段（$wbEncrypted）运行时通过本机已安装 App 现取密钥并仅在进程内存缓存，绝不落盘或打印日志；
- 国内版（cn）与国际版（global）严格分栈隔离；
- 五级全序账号排序（可用优先 → 临期积分先花 → 总积分高 → 凭据晚过期 → ID 全序）与按类故障转移；
- 真实 Token 绝不进入 llm_config.json、前端响应或日志。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# ── 协议与常量 ─────────────────────────────────────────────────────────────

CN_CHAT_BASE = "https://copilot.tencent.com"
CN_BILLING_BASE = "https://www.codebuddy.cn"
GLOBAL_DEFAULT_BASE = "https://www.workbuddy.ai"
GLOBAL_CODEBUDDY_BASE = "https://www.codebuddy.ai"

CLIENT_UA = "CLI/2.63.2 CodeBuddy/2.63.2"
PRODUCT_UA = "WorkBuddy/5.8.3 WorkBuddy/5.8.3 CLI/2.161.0"
APP_VERSION = "5.8.3"

FALLBACK_SYSTEM_PROMPT = "You are a helpful assistant."
WORKBUDDY_SCHEME_PREFIX = "workbuddy://"
VALID_REGIONS = ("cn", "global")

AAD_DOMAIN = b"WB-AAD\x00"
FIELD_FORMAT_ID = "WBEV1"
SYMMETRIC_SCHEME = "sym-v1"
FRAMING_FIELD = 2

LIVE_AUTH_FILENAMES = (
    "workbuddy-desktop.info",
    "workbuddy-desktop-ai.info",
    ".workbuddy-auth.json",
)
WINDOWS_APP_NAMES = ("WorkBuddy.exe", "WorkBuddyAI.exe")
WINDOWS_APP_SUBDIRS = (
    ("Programs", "WorkBuddy"),
    ("WorkBuddy",),
    ("Programs", "WorkBuddyAI"),
    ("WorkBuddyAI",),
)

KEY_FETCH_TIMEOUT_S = 10.0
KEY_FAILURE_TTL_S = 45.0
SCAN_SHARE_WINDOW_S = 1.0
DEFAULT_COOLDOWN_S = 30 * 60
SERVER_COOLDOWN_S = 5 * 60
EXPIRING_WINDOW_MS = 3 * 24 * 3600 * 1000
CREDITS_FRESH_TTL_S = 10 * 60

HARD_CREDIT_MARKERS = (
    "insufficient credit",
    "no credit",
    "credit exhausted",
    "credits exhausted",
    "out of credit",
    "quota exceeded",
    "quota exhaust",
    "payment required",
    "credit not enough",
    "not enough credit",
    "积分不足",
    "额度不足",
    "余额不足",
)
SESSION_DEAD_MARKERS = (
    "authentication required",
    "invalid token",
    "token expired",
    "unauthorized",
    "登录已过期",
    "凭据失效",
)
ROUTER_MODEL_IDS = frozenset({"auto", "router", "default"})

# 不自动换号的请求级错误
NON_ROTATABLE_KINDS = frozenset({"client", "channel_reject", "policy_reject", "model_queue"})
# 允许自动换号的账号级/服务级错误
ROTATABLE_KINDS = frozenset({"soft_rate", "hard_credit", "session_dead", "account_restricted", "server"})


# ── 数据模型 ───────────────────────────────────────────────────────────────

@dataclass
class WorkBuddyCredential:
    account_id: str
    region: str
    access_token: str
    refresh_token: str = ""
    uid: str = ""
    domain: str = ""
    enterprise_id: str = ""
    nickname: str = ""
    expires_at_ms: int = 0
    source_path: str = ""


@dataclass
class AccountHealth:
    status: str = "available"  # available / rate_limited / credit_exhausted / session_dead / restricted / error
    cooldown_until_ms: int = 0
    manual_only: bool = False
    last_error: str = ""
    updated_at_ms: int = 0
    credits_total: float | None = None
    expiring_credits: float = 0.0
    expiring_at_ms: int = 0
    credits_fetched_at_ms: int = 0


@dataclass
class WorkBuddyModelInfo:
    id: str
    name: str
    context_window: int
    max_tokens: int
    credit_multiplier: float | None = None
    description_zh: str = ""
    supports_images: bool | None = None
    promo_badge: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "context_window": self.context_window,
            "max_tokens": self.max_tokens,
            "credit_multiplier": self.credit_multiplier,
            "description_zh": self.description_zh,
            "supports_images": self.supports_images,
            "promo_badge": self.promo_badge,
        }


# ── 区域与基础辅助 ─────────────────────────────────────────────────────────

def parse_workbuddy_region(base_url: str) -> str | None:
    """若 base_url 为 workbuddy://<region>，返回规范化区域名；否则返回 None。"""
    text = str(base_url or "").strip().lower()
    if not text.startswith(WORKBUDDY_SCHEME_PREFIX):
        return None
    region = text[len(WORKBUDDY_SCHEME_PREFIX):].strip("/")
    return region if region in VALID_REGIONS else None


def region_of_domain(domain: str) -> str:
    lowered = str(domain or "").strip().lower()
    if lowered == "workbuddy.ai" or lowered.endswith(".workbuddy.ai"):
        return "global"
    if lowered == "codebuddy.ai" or lowered.endswith(".codebuddy.ai"):
        return "global"
    return "cn"


def _global_base(domain: str) -> str:
    lowered = str(domain or "").strip().lower()
    if lowered == "codebuddy.ai" or lowered.endswith(".codebuddy.ai"):
        return GLOBAL_CODEBUDDY_BASE
    return GLOBAL_DEFAULT_BASE


def chat_base(cred: WorkBuddyCredential) -> str:
    return _global_base(cred.domain) if cred.region == "global" else CN_CHAT_BASE


def billing_base(cred: WorkBuddyCredential) -> str:
    return _global_base(cred.domain) if cred.region == "global" else CN_BILLING_BASE


def _origin_referer(cred: WorkBuddyCredential) -> str:
    return _global_base(cred.domain) if cred.region == "global" else CN_BILLING_BASE


def _expiry_to_ms(value: Any) -> int:
    try:
        num = int(float(value))
    except (TypeError, ValueError):
        return 0
    if num <= 0:
        return 0
    return num if num > 10**12 else num * 1000


def _stable_account_id(uid: str, domain: str, fallback: str) -> str:
    raw = f"{uid}|{domain}" if uid else fallback
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _mask_label(cred: WorkBuddyCredential) -> str:
    if cred.nickname:
        return cred.nickname
    if cred.uid:
        if len(cred.uid) <= 4:
            return cred.uid
        return f"{cred.uid[:2]}***{cred.uid[-2:]}"
    return cred.account_id[:8]


# ── AES-256-GCM 静态加密解包 ──────────────────────────────────────────────

def _encode_u32(val: int) -> bytes:
    return struct.pack(">I", val)


def _encode_len_prefixed(text: str) -> bytes:
    raw = text.encode("utf-8")
    return _encode_u32(len(raw)) + raw


def build_field_aad(key_id: str, suite: int, scheme: str = SYMMETRIC_SCHEME) -> bytes:
    if not re.fullmatch(r"[0-9a-f]{16}", key_id):
        raise ValueError("workbuddy: envelope keyId is malformed")
    return b"".join([
        AAD_DOMAIN,
        b"\x01",
        _encode_len_prefixed(FIELD_FORMAT_ID),
        _encode_len_prefixed(scheme),
        _encode_u32(suite),
        _encode_len_prefixed(key_id),
        bytes([FRAMING_FIELD]),
        b"\x00",
        b"\x00",
    ])


def is_encrypted_wrapper(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value.keys()) == {"$wbEncrypted", "envelope"}
        and value.get("$wbEncrypted") == 1
        and isinstance(value.get("envelope"), str)
    )


def derive_at_rest_key(payload_json: str) -> bytes:
    payload = json.loads(payload_json)
    if not isinstance(payload, dict):
        raise ValueError("workbuddy: at-rest key payload is not an object")
    secret = payload.get("atRestSecretKey")
    if not isinstance(secret, str) or not secret:
        raise ValueError("workbuddy: at-rest key payload carries no atRestSecretKey")
    # 必须哈希 base64 字符串本身（UTF-8 字节），而非 base64 解码后的字节
    return hashlib.sha256(secret.encode("utf-8")).digest()


def derive_at_rest_key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:16]


def open_encrypted_field(wrapper: dict[str, Any], key: bytes) -> str:
    envelope = json.loads(base64.b64decode(wrapper["envelope"]).decode("utf-8"))
    if not isinstance(envelope, dict):
        raise ValueError("workbuddy: encrypted field envelope is not an object")
    suite = envelope.get("suite")
    key_id = envelope.get("keyId")
    nonce_b64 = envelope.get("nonce")
    tag_b64 = envelope.get("authTag")
    ct_b64 = envelope.get("ciphertext")
    if not isinstance(suite, int) or not isinstance(key_id, str):
        raise ValueError("workbuddy: envelope missing suite or keyId")
    if not all(isinstance(x, str) for x in (nonce_b64, tag_b64, ct_b64)):
        raise ValueError("workbuddy: envelope missing nonce, authTag or ciphertext")
    expected_key_id = derive_at_rest_key_id(key)
    if key_id != expected_key_id:
        raise ValueError(f"workbuddy: keyId mismatch ({key_id} != {expected_key_id})")
    nonce = base64.b64decode(nonce_b64)
    tag = base64.b64decode(tag_b64)
    ciphertext = base64.b64decode(ct_b64)
    aad = build_field_aad(key_id, suite)
    plaintext = AESGCM(key).decrypt(nonce, ciphertext + tag, aad)
    return plaintext.decode("utf-8")


# ── 本机 App 探测与密钥内存缓存 ────────────────────────────────────────────

_key_lock = threading.RLock()
_cached_key: bytes | None = None
_key_failed_at: float = 0.0
_cached_app_exe: str | None = None


def clear_at_rest_key_cache() -> None:
    global _cached_key, _key_failed_at, _cached_app_exe
    with _key_lock:
        _cached_key = None
        _key_failed_at = 0.0
        _cached_app_exe = None


def _non_empty_env(env: dict[str, str], name: str) -> str | None:
    val = env.get(name)
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def find_workbuddy_app_executable(env: dict[str, str] | None = None) -> str | None:
    env_map = env if env is not None else dict(os.environ)
    override = _non_empty_env(env_map, "WORKBUDDY_APP_EXECUTABLE")
    if override and Path(override).is_file():
        return override

    if sys.platform == "win32":
        home = Path.home()
        bases = [
            Path(_non_empty_env(env_map, "LOCALAPPDATA") or (home / "AppData" / "Local")),
            Path(_non_empty_env(env_map, "ProgramFiles") or r"C:\Program Files"),
            Path(_non_empty_env(env_map, "ProgramFiles(x86)") or r"C:\Program Files (x86)"),
        ]
        for base in bases:
            for sub in WINDOWS_APP_SUBDIRS:
                for exe in WINDOWS_APP_NAMES:
                    candidate = base.joinpath(*sub, exe)
                    if candidate.is_file():
                        return str(candidate)
        return _find_app_via_windows_registry()
    return None


def _find_app_via_windows_registry() -> str | None:
    if sys.platform != "win32":
        return None
    roots = (
        r"HKCU\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    )
    for root in roots:
        try:
            proc = subprocess.run(
                ["reg", "query", root, "/s", "/f", "WorkBuddy", "/t", "REG_SZ"],
                capture_output=True,
                text=True,
                timeout=4.0,
                creationflags=_creation_flags(),
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode != 0:
            continue
        for line in proc.stdout.splitlines():
            match = re.search(r"DisplayIcon\s+REG_SZ\s+(.+)$", line, re.IGNORECASE)
            if match:
                raw = match.group(1).strip().strip('"').split(",")[0].strip().strip('"')
                if Path(raw).name in WINDOWS_APP_NAMES and Path(raw).is_file():
                    return raw
            match_dir = re.search(r"InstallLocation\s+REG_SZ\s+(.+)$", line, re.IGNORECASE)
            if match_dir:
                inst = Path(match_dir.group(1).strip().strip('"'))
                for exe in WINDOWS_APP_NAMES:
                    cand = inst / exe
                    if cand.is_file():
                        return str(cand)
    return None


def fetch_at_rest_key_payload(executable: str) -> str:
    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"
    script = (
        "try{process.stdout.write("
        "process._linkedBinding('electron_browser_workbuddy_storage').loggerGet()"
        ")}catch(e){process.exitCode=3;process.stderr.write(String(e&&e.message||e))}"
    )
    proc = subprocess.run(
        [executable, "-e", script],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env,
        timeout=KEY_FETCH_TIMEOUT_S,
        creationflags=_creation_flags(),
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"workbuddy at-rest key fetch failed: {proc.stderr.strip()[:120]}")
    return proc.stdout.strip()


def get_at_rest_key() -> bytes | None:
    """进程内缓存静态字段密钥；失败同样带 TTL 缓存，防止逐文件扫描子进程风暴。"""
    global _cached_key, _key_failed_at, _cached_app_exe
    with _key_lock:
        if _cached_key is not None:
            return _cached_key
        now = time.monotonic()
        if _key_failed_at > 0 and (now - _key_failed_at) < KEY_FAILURE_TTL_S:
            return None
        exe = find_workbuddy_app_executable()
        _cached_app_exe = exe
        if not exe:
            _key_failed_at = now
            return None
        try:
            payload = fetch_at_rest_key_payload(exe)
            _cached_key = derive_at_rest_key(payload)
            _key_failed_at = 0.0
            return _cached_key
        except Exception:
            _key_failed_at = now
            return None


# ── 只读凭据扫描 ───────────────────────────────────────────────────────────

def default_desktop_auth_dirs(
    platform: str | None = None,
    home: Path | None = None,
    env: dict[str, str] | None = None,
) -> list[Path]:
    plat = platform or sys.platform
    home_dir = home or Path.home()
    env_map = env if env is not None else dict(os.environ)
    if plat == "win32":
        local = Path(_non_empty_env(env_map, "LOCALAPPDATA") or (home_dir / "AppData" / "Local"))
        roaming = Path(_non_empty_env(env_map, "APPDATA") or (home_dir / "AppData" / "Roaming"))
        return [
            local / "CodeBuddyExtension" / "Data" / "Public" / "auth",
            roaming / "CodeBuddyExtension" / "Data" / "Public" / "auth",
        ]
    if plat == "darwin":
        return [home_dir / "Library" / "Application Support" / "CodeBuddyExtension" / "Data" / "Public" / "auth"]
    if plat.startswith("linux"):
        cfg = Path(_non_empty_env(env_map, "XDG_CONFIG_HOME") or (home_dir / ".config"))
        return [cfg / "CodeBuddyExtension" / "Data" / "Public" / "auth"]
    return []


def _resolve_field(value: Any, key: bytes | None, required: bool = False) -> str:
    if isinstance(value, str):
        return value
    if is_encrypted_wrapper(value):
        if key is None:
            if required:
                raise ValueError("encrypted field requires at-rest key")
            return ""
        try:
            return open_encrypted_field(value, key)
        except Exception:
            if required:
                raise
            return ""
    return ""


def parse_auth_document(text: str, source_path: str, at_rest_key: bytes | None = None) -> WorkBuddyCredential | None:
    try:
        doc = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(doc, dict):
        return None
    if isinstance(doc.get("auth"), dict):
        auth = doc["auth"]
        account = doc.get("account") if isinstance(doc.get("account"), dict) else {}
    else:
        auth = doc
        account = doc

    raw_token = auth.get("accessToken") or auth.get("access_token")
    if raw_token is None:
        return None
    try:
        access_token = _resolve_field(raw_token, at_rest_key, required=True).strip()
    except Exception:
        return None
    if not access_token:
        return None

    refresh_token = _resolve_field(auth.get("refreshToken") or auth.get("refresh_token"), at_rest_key, required=False).strip()
    domain = str(auth.get("domain") or account.get("domain") or doc.get("domain") or "").strip()
    uid = str(account.get("uid") or account.get("uin") or auth.get("uid") or auth.get("uin") or "").strip()
    enterprise_id = str(account.get("enterpriseId") or auth.get("enterpriseId") or "").strip()
    # 故意不读取 phoneNumber，遵守隐私最小化原则
    nickname = _resolve_field(account.get("nickname") or auth.get("nickname"), at_rest_key, required=False).strip()
    expires_at_ms = _expiry_to_ms(
        auth.get("expiresAt") or auth.get("expireAt") or auth.get("tokenExpiresAt") or doc.get("expiresAt")
    )
    region = region_of_domain(domain)
    account_id = _stable_account_id(uid, domain, source_path)
    return WorkBuddyCredential(
        account_id=account_id,
        region=region,
        access_token=access_token,
        refresh_token=refresh_token,
        uid=uid,
        domain=domain or ("www.workbuddy.cn" if region == "cn" else "www.workbuddy.ai"),
        enterprise_id=enterprise_id,
        nickname=nickname,
        expires_at_ms=expires_at_ms,
        source_path=source_path,
    )


def _needs_at_rest_key(text: str) -> bool:
    return '"$wbEncrypted"' in text


# ── 上游错误分类与重置时间解析 ─────────────────────────────────────────────

def _parse_reset_time_ms(body: str) -> int:
    # 匹配形如 "2026-09-30 02:30:30 UTC+8" 或 ISO8601
    m = re.search(
        r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\s*UTC([+-]\d{1,2}))?",
        body,
    )
    if not m:
        return 0
    date_part, time_part, offset_str = m.groups()
    try:
        dt = datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H:%M:%S")
        offset_h = int(offset_str) if offset_str else 8
        tz = timezone(timedelta(hours=offset_h))
        return int(dt.replace(tzinfo=tz).timestamp() * 1000)
    except ValueError:
        return 0


def _extract_business_code(body: str) -> int | None:
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    for candidate in (
        parsed.get("code"),
        (parsed.get("error") or {}).get("code") if isinstance(parsed.get("error"), dict) else None,
        ((parsed.get("error") or {}).get("data") or {}).get("code")
        if isinstance(parsed.get("error"), dict) and isinstance((parsed.get("error") or {}).get("data"), dict)
        else None,
    ):
        if isinstance(candidate, int):
            return candidate
    return None


def classify_upstream_error(status: int, body: str) -> str:
    if status == 402:
        return "hard_credit"
    lower = body.lower()
    if any(marker in lower or marker in body for marker in HARD_CREDIT_MARKERS):
        return "hard_credit"
    code = _extract_business_code(body)
    if code == 14018:
        return "hard_credit"
    if status == 401 or any(marker in lower or marker in body for marker in SESSION_DEAD_MARKERS):
        return "session_dead"
    if code == 11140 or "异常行为" in body or "限制使用" in body:
        return "account_restricted"
    if code in (6020, 6021, 6022):
        return "model_queue"
    if code == 11128 or "unapproved channel" in lower or "渠道校验" in body:
        return "channel_reject"
    if "content policy" in lower or "安全策略" in body:
        return "policy_reject"
    if status == 429 or code == 6004:
        return "soft_rate"
    if status == 404:
        return "client"
    if status >= 500 or status == 0:
        return "server"
    return "client"


# ── 上游协议头与请求体构造 ─────────────────────────────────────────────────

def build_chat_headers(cred: WorkBuddyCredential) -> dict[str, str]:
    origin = _origin_referer(cred)
    headers: dict[str, str] = {
        "Authorization": f"Bearer {cred.access_token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": origin,
        "Referer": f"{origin}/",
        "User-Agent": CLIENT_UA,
        "X-Product": "SaaS",
        "X-Conversation-ID": str(uuid.uuid4()),
        "X-Conversation-Request-ID": str(uuid.uuid4()),
        "X-Conversation-Message-ID": str(uuid.uuid4()),
    }
    if cred.uid:
        headers["X-User-Id"] = cred.uid
    else:
        headers["X-No-User-Id"] = "1"
    if cred.enterprise_id:
        headers["X-Enterprise-Id"] = cred.enterprise_id
    else:
        headers["X-No-Enterprise-Id"] = "1"
    if cred.domain:
        headers["X-Domain"] = cred.domain
    else:
        headers["X-No-Department-Info"] = "1"
    return headers


def ensure_system_head(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """确保首条消息为 system，满足 WorkBuddy 网关门禁（防 11128）。"""
    copied = [dict(m) for m in messages]
    if not copied or str(copied[0].get("role", "")).lower() != "system":
        copied.insert(0, {"role": "system", "content": FALLBACK_SYSTEM_PROMPT})
    return copied


# ── 目录解析 ───────────────────────────────────────────────────────────────

def _parse_credit_multiplier(credits_field: Any) -> float | None:
    if isinstance(credits_field, str):
        m = re.search(r"x\s*([0-9]*\.?[0-9]+)", credits_field, re.IGNORECASE)
        if m:
            try:
                val = float(m.group(1))
                return val if val >= 0 else None
            except ValueError:
                return None
    if isinstance(credits_field, (int, float)) and not isinstance(credits_field, bool):
        return float(credits_field)
    if isinstance(credits_field, dict):
        for key in ("multiplier", "creditMultiplier", "rate", "cost", "value"):
            val = credits_field.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
    return None


def _extract_promo_badges(data: dict[str, Any]) -> dict[str, str]:
    """从 /v3/config 的 modelPromotions / modelTiers 提取只读活动标签。"""
    badges: dict[str, str] = {}

    def _pick_label(item: dict[str, Any]) -> str:
        for key in ("shortLabel", "label", "badge", "title", "name"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, dict):
                zh = val.get("zh") or val.get("zh-CN") or val.get("en")
                if isinstance(zh, str) and zh.strip():
                    return zh.strip()
        return ""

    # 优先读取限时促销，再用等级标记补缺
    for field_name in ("modelPromotions", "modelTiers"):
        entries = data.get(field_name)
        if not isinstance(entries, list):
            continue
        for item in entries:
            if not isinstance(item, dict):
                continue
            if item.get("enabled") is False or item.get("active") is False:
                continue
            label = _pick_label(item)
            if not label:
                continue
            mids = item.get("models") or item.get("modelIds") or []
            if isinstance(item.get("modelId"), str):
                mids = [item["modelId"]]
            if not isinstance(mids, list):
                continue
            for mid in mids:
                if isinstance(mid, str) and mid and mid not in badges:
                    badges[mid] = label
    return badges


def parse_catalog_document(data: dict[str, Any]) -> list[WorkBuddyModelInfo]:
    raw_models = data.get("models") if isinstance(data.get("models"), list) else []
    promo_badges = _extract_promo_badges(data)
    by_id: dict[str, WorkBuddyModelInfo] = {}
    for entry in raw_models:
        if not isinstance(entry, dict) or entry.get("disabled") is True:
            continue
        mid = str(entry.get("id") or "").strip()
        if not mid or mid.lower() in ROUTER_MODEL_IDS:
            continue
        max_in = entry.get("maxInputTokens")
        max_out = entry.get("maxOutputTokens")
        if not isinstance(max_in, (int, float)) or not isinstance(max_out, (int, float)):
            continue
        if max_in <= 0 or max_out <= 0:
            continue
        name = str(entry.get("name") or mid).strip() or mid
        mult = _parse_credit_multiplier(entry.get("credits"))
        desc_zh = str(entry.get("descriptionZh") or "").strip()
        sup_img = False if entry.get("disabledMultimodal") is True else (
            entry.get("supportsImages") if isinstance(entry.get("supportsImages"), bool) else None
        )
        by_id[mid] = WorkBuddyModelInfo(
            id=mid,
            name=name,
            context_window=int(max_in),
            max_tokens=int(max_out),
            credit_multiplier=mult,
            description_zh=desc_zh,
            supports_images=sup_img,
            promo_badge=promo_badges.get(mid, ""),
        )

    agents = data.get("agents") if isinstance(data.get("agents"), list) else []
    cli_ids: list[str] | None = None
    for agent in agents:
        if isinstance(agent, dict) and agent.get("name") == "cli" and isinstance(agent.get("models"), list):
            cli_ids = [str(x) for x in agent["models"] if isinstance(x, str)]
            break

    ordered_ids = cli_ids if cli_ids else list(by_id.keys())
    result = [by_id[mid] for mid in ordered_ids if mid in by_id]
    return result or list(by_id.values())


# ── SSE / JSON 统一响应解析 ────────────────────────────────────────────────

def parse_chat_response(content_type: str, raw_text: str) -> tuple[str, str, str | None]:
    """兼容标准 OpenAI JSON 与 WorkBuddy SSE 流，返回 (content, reasoning, finish_reason)。"""
    stripped = raw_text.lstrip()
    is_sse = "event-stream" in content_type.lower() or stripped.startswith("data:")
    if not is_sse:
        payload = json.loads(raw_text)
        choice = (payload.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        content = str(message.get("content") or "")
        reasoning = str(message.get("reasoning_content") or message.get("reasoning") or "")
        return content, reasoning, choice.get("finish_reason")

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    finish_reason: str | None = None
    for line in raw_text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        chunk_str = line[5:].strip()
        if not chunk_str or chunk_str == "[DONE]":
            continue
        try:
            chunk = json.loads(chunk_str)
        except ValueError:
            continue
        choices = chunk.get("choices") or []
        if not choices:
            continue
        choice = choices[0]
        if choice.get("finish_reason"):
            finish_reason = str(choice["finish_reason"])
        delta = choice.get("delta") or choice.get("message") or {}
        if delta.get("content"):
            content_parts.append(str(delta["content"]))
        r_piece = delta.get("reasoning_content") or delta.get("reasoning")
        if r_piece:
            reasoning_parts.append(str(r_piece))
    return "".join(content_parts), "".join(reasoning_parts), finish_reason


# ── 多账号池调度器 ─────────────────────────────────────────────────────────

class WorkBuddyPool:
    """进程内 WorkBuddy 只读凭据池与多账号故障转移调度器。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._scan_cache: dict[str, list[WorkBuddyCredential]] = {"cn": [], "global": []}
        self._last_scan_mono: float = 0.0
        self._health: dict[str, AccountHealth] = {}
        self._catalog_cache: dict[str, list[WorkBuddyModelInfo]] = {"cn": [], "global": []}

    def invalidate_scan_cache(self) -> None:
        with self._lock:
            self._last_scan_mono = 0.0

    def discover_credentials(self, region: str | None = None, *, force: bool = False) -> list[WorkBuddyCredential]:
        now = time.monotonic()
        with self._lock:
            if not force and self._last_scan_mono > 0 and (now - self._last_scan_mono) < SCAN_SHARE_WINDOW_S:
                return list(self._scan_cache[region]) if region else (
                    list(self._scan_cache["cn"]) + list(self._scan_cache["global"])
                )

        files: list[Path] = []
        override = _non_empty_env(dict(os.environ), "WORKBUDDY_AUTH_FILE")
        if override:
            p = Path(override)
            if p.is_file():
                files.append(p)
                for sibling in p.parent.glob("*.info*"):
                    if sibling.is_file() and sibling not in files:
                        files.append(sibling)
        else:
            for d in default_desktop_auth_dirs():
                if not d.is_dir():
                    continue
                for name in LIVE_AUTH_FILENAMES:
                    cand = d / name
                    if cand.is_file() and cand not in files:
                        files.append(cand)
                for extra in sorted(d.glob("workbuddy-desktop*.info*")):
                    if extra.is_file() and extra not in files:
                        files.append(extra)

        raw_docs: list[tuple[Path, str]] = []
        needs_key = False
        for path in files:
            try:
                content = path.read_text(encoding="utf-8")
            except OSError:
                continue
            raw_docs.append((path, content))
            if _needs_at_rest_key(content):
                needs_key = True

        at_rest_key = get_at_rest_key() if needs_key else None
        by_region: dict[str, dict[str, WorkBuddyCredential]] = {"cn": {}, "global": {}}
        for path, content in raw_docs:
            cred = parse_auth_document(content, str(path), at_rest_key=at_rest_key)
            if cred is None:
                continue
            existing = by_region[cred.region].get(cred.account_id)
            if existing is None or cred.expires_at_ms > existing.expires_at_ms:
                by_region[cred.region][cred.account_id] = cred

        with self._lock:
            self._scan_cache = {
                "cn": list(by_region["cn"].values()),
                "global": list(by_region["global"].values()),
            }
            self._last_scan_mono = time.monotonic()
            return list(self._scan_cache[region]) if region else (
                list(self._scan_cache["cn"]) + list(self._scan_cache["global"])
            )

    def _get_health(self, account_id: str) -> AccountHealth:
        with self._lock:
            return self._health.setdefault(account_id, AccountHealth())

    def is_account_available(self, account_id: str, now_ms: int | None = None) -> bool:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        h = self._get_health(account_id)
        if h.status == "available":
            return True
        if h.manual_only:
            return False
        if h.cooldown_until_ms > 0 and now >= h.cooldown_until_ms:
            h.status = "available"
            h.cooldown_until_ms = 0
            return True
        return False

    def rank_credentials(
        self, credentials: list[WorkBuddyCredential], now_ms: int | None = None
    ) -> list[WorkBuddyCredential]:
        """五级全序排序：可用优先 → 临期积分先花 → 总积分高 → 凭据晚过期 → ID 全序。"""
        now = now_ms if now_ms is not None else int(time.time() * 1000)

        def sort_key(cred: WorkBuddyCredential) -> tuple[Any, ...]:
            avail = self.is_account_available(cred.account_id, now)
            h = self._get_health(cred.account_id)
            fresh = h.credits_fetched_at_ms > 0 and (now - h.credits_fetched_at_ms) <= CREDITS_FRESH_TTL_S * 1000
            has_expiring = (
                fresh
                and h.expiring_credits > 0
                and h.expiring_at_ms > now
                and (h.expiring_at_ms - now) <= EXPIRING_WINDOW_MS
            )
            expiring_at = h.expiring_at_ms if has_expiring else 10**18
            expiring_amt = -h.expiring_credits if has_expiring else 0.0
            total_credits = -(h.credits_total if (fresh and h.credits_total is not None) else -1.0)
            return (
                0 if avail else 1,
                0 if has_expiring else 1,
                expiring_at,
                expiring_amt,
                total_credits,
                -cred.expires_at_ms,
                cred.account_id,
            )

        return sorted(credentials, key=sort_key)

    def record_success(self, account_id: str) -> None:
        now = int(time.time() * 1000)
        with self._lock:
            h = self._health.setdefault(account_id, AccountHealth())
            h.status = "available"
            h.cooldown_until_ms = 0
            h.manual_only = False
            h.last_error = ""
            h.updated_at_ms = now

    def record_failure(self, account_id: str, kind: str, body: str) -> None:
        if kind in NON_ROTATABLE_KINDS:
            # 请求级错误绝不记为账号故障
            return
        now = int(time.time() * 1000)
        with self._lock:
            h = self._health.setdefault(account_id, AccountHealth())
            h.updated_at_ms = now
            h.last_error = f"{kind}: {body[:160]}"
            if kind == "soft_rate":
                h.status = "rate_limited"
                h.manual_only = False
                reset_ms = _parse_reset_time_ms(body)
                h.cooldown_until_ms = reset_ms if reset_ms > now else (now + DEFAULT_COOLDOWN_S * 1000)
            elif kind == "hard_credit":
                h.status = "credit_exhausted"
                h.manual_only = True
                h.cooldown_until_ms = 0
            elif kind == "session_dead":
                h.status = "session_dead"
                h.manual_only = True
                h.cooldown_until_ms = 0
            elif kind == "account_restricted":
                h.status = "restricted"
                h.manual_only = True
                h.cooldown_until_ms = 0
            elif kind == "server":
                h.status = "error"
                h.manual_only = False
                h.cooldown_until_ms = now + SERVER_COOLDOWN_S * 1000

    def fetch_models(self, region: str = "cn", timeout: float = 20.0) -> list[WorkBuddyModelInfo]:
        creds = self.rank_credentials(self.discover_credentials(region))
        if not creds:
            raise RuntimeError(f"本机未检测到 WorkBuddy ({region}) 登录凭据")
        cred = creds[0]
        if region == "global":
            url = f"{chat_base(cred)}/v3/config"
            headers = {
                "Authorization": f"Bearer {cred.access_token}",
                "Accept": "application/json",
                "X-Product": "SaaS",
                "X-Requested-With": "XMLHttpRequest",
                "User-Agent": PRODUCT_UA,
            }
            if cred.uid:
                headers["X-User-Id"] = cred.uid
            if cred.domain:
                headers["X-Domain"] = cred.domain
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(url, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"拉取目录失败 HTTP {resp.status_code}: {resp.text[:180]}")
            env = resp.json()
            if env.get("code") != 0:
                raise RuntimeError(f"拉取目录失败 code={env.get('code')}")
            models = parse_catalog_document(env.get("data") or {})
        else:
            headers = {
                "Authorization": f"Bearer {cred.access_token}",
                "Accept": "application/json",
                "Origin": _origin_referer(cred),
                "Referer": f"{_origin_referer(cred)}/",
                "User-Agent": PRODUCT_UA,
            }
            models = []
            last_err = ""
            for path in ("/v3/config", "/v2/enterprises/personal/models"):
                try:
                    with httpx.Client(timeout=timeout) as client:
                        resp = client.get(f"{chat_base(cred)}{path}", headers=headers)
                    if resp.status_code >= 400:
                        last_err = f"HTTP {resp.status_code}"
                        continue
                    env = resp.json()
                    if env.get("code") != 0:
                        last_err = f"code={env.get('code')}"
                        continue
                    parsed = parse_catalog_document(env.get("data") or {})
                    if parsed:
                        models = parsed
                        break
                except Exception as exc:
                    last_err = str(exc)
            if not models:
                raise RuntimeError(f"拉取 WorkBuddy ({region}) 目录失败：{last_err or '空目录'}")

        with self._lock:
            self._catalog_cache[region] = models
        return models

    def chat_completion(
        self,
        region: str,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.8,
        max_tokens: int = 1024,
        timeout: float = 90.0,
    ) -> dict[str, Any]:
        """带多账号池排序与自动换号的对话调用，返回统一字典 {ok, content, reasoning, finish_reason, account_label, tried, error, retryable}。"""
        creds = self.rank_credentials(self.discover_credentials(region))
        if not creds:
            return {
                "ok": False,
                "content": "",
                "reasoning": "",
                "finish_reason": None,
                "account_label": "",
                "tried": 0,
                "error": f"本机未检测到 WorkBuddy ({region}) 登录凭据",
                "retryable": True,
            }

        available = [c for c in creds if self.is_account_available(c.account_id)]
        candidates = available if available else creds[:1]

        payload: dict[str, Any] = {
            "model": model,
            "messages": ensure_system_head(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }

        last_err = ""
        last_retryable = False
        for idx, cred in enumerate(candidates, start=1):
            url = f"{chat_base(cred)}/v2/chat/completions"
            headers = build_chat_headers(cred)
            try:
                with httpx.Client(timeout=timeout) as client:
                    resp = client.post(url, headers=headers, json=payload)
            except httpx.HTTPError as exc:
                last_err = f"网络异常：{exc}"
                last_retryable = True
                self.record_failure(cred.account_id, "server", last_err)
                continue

            if resp.status_code >= 400:
                body = resp.text[:600]
                kind = classify_upstream_error(resp.status_code, body)
                self.record_failure(cred.account_id, kind, body)
                last_err = f"HTTP {resp.status_code} ({kind}): {body[:180]}"
                if kind in ROTATABLE_KINDS:
                    last_retryable = True
                    continue
                return {
                    "ok": False,
                    "content": "",
                    "reasoning": "",
                    "finish_reason": None,
                    "account_label": _mask_label(cred),
                    "tried": idx,
                    "error": last_err,
                    "retryable": False,
                }

            try:
                content, reasoning, finish_reason = parse_chat_response(
                    resp.headers.get("content-type", ""), resp.text
                )
            except Exception as exc:
                last_err = f"响应解析失败：{exc}"
                return {
                    "ok": False,
                    "content": "",
                    "reasoning": "",
                    "finish_reason": None,
                    "account_label": _mask_label(cred),
                    "tried": idx,
                    "error": last_err,
                    "retryable": False,
                }

            self.record_success(cred.account_id)
            return {
                "ok": True,
                "content": content,
                "reasoning": reasoning,
                "finish_reason": finish_reason,
                "account_label": _mask_label(cred),
                "tried": idx,
                "error": None,
                "retryable": False,
            }

        return {
            "ok": False,
            "content": "",
            "reasoning": "",
            "finish_reason": None,
            "account_label": "",
            "tried": len(candidates),
            "error": f"尝试 {len(candidates)} 个账号均失败：{last_err}",
            "retryable": last_retryable,
        }

    def status_summary(self, *, force_scan: bool = False) -> dict[str, Any]:
        self.discover_credentials(force=force_scan)
        regions_out: dict[str, Any] = {}
        with self._lock:
            for reg in VALID_REGIONS:
                creds = self.rank_credentials(self._scan_cache.get(reg, []))
                accounts = []
                for c in creds:
                    h = self._health.get(c.account_id, AccountHealth())
                    accounts.append({
                        "id": c.account_id[:8],
                        "label": _mask_label(c),
                        "domain": c.domain,
                        "available": self.is_account_available(c.account_id),
                        "status": h.status,
                        "cooldown_until_ms": h.cooldown_until_ms,
                        "expires_at_ms": c.expires_at_ms,
                    })
                cached_models = self._catalog_cache.get(reg, [])
                regions_out[reg] = {
                    "signed_in": len(creds) > 0,
                    "account_count": len(creds),
                    "accounts": accounts,
                    "cached_model_count": len(cached_models),
                    "models": [m.to_public_dict() for m in cached_models],
                }
        return {
            "at_rest_decryption_available": _cached_key is not None or find_workbuddy_app_executable() is not None,
            "regions": regions_out,
        }


def pick_free_or_cheapest_model(models: list[WorkBuddyModelInfo]) -> str | None:
    """挑选免费（x0）或最低倍率模型，供裁判/摘要等轻量实体默认覆写。"""
    if not models:
        return None
    priced = [m for m in models if m.credit_multiplier is not None]
    free = [m for m in priced if m.credit_multiplier == 0]
    if free:
        return free[0].id
    if priced:
        return min(priced, key=lambda m: (m.credit_multiplier, -m.context_window)).id
    return models[0].id


def recommend_pool_profiles(
    models: list[WorkBuddyModelInfo],
    region: str = "cn",
    *,
    fallback_profiles: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """按「单区域单接入点」原则生成唯一主接入点档案，各实体通过 model 覆写直接切换该接入点下的全部模型。"""
    if not models:
        return {}
    base_url = f"workbuddy://{region}"
    priced = [m for m in models if m.credit_multiplier is not None]
    free = [m for m in priced if m.credit_multiplier == 0]
    moderate = [m for m in priced if 0 < (m.credit_multiplier or 0) <= 0.85]
    default_model = (moderate[0] if moderate else (free[0] if free else models[0]))

    return {
        f"workbuddy-{region}": {
            "base_url": base_url,
            "api_key": "workbuddy-local-session",
            "model": default_model.id,
            "temperature": 0.85,
            "max_tokens": min(2048, default_model.max_tokens),
            "think": "auto",
            "timeout": 90.0,
            "retries": 1,
            "fallback_profiles": list(fallback_profiles) if fallback_profiles else [],
        }
    }


pool = WorkBuddyPool()
