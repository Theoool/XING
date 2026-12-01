"""密码哈希、令牌生成、密码强度。

## 为什么是 Argon2id

内存硬（每次验证要 64 MiB）让 GPU/ASIC 批量破解的性价比急剧下降；bcrypt 有
72 字节静默截断，passlib 已停止维护。``argon2-cffi`` 是参考实现，参数随 PHC
字符串一起存，所以以后调参不需要迁移数据 —— 登录成功时发现参数过旧就重算。

## 为什么 verify 是同步函数

argon2 是 CPU 密集的 C 扩展，调用时释放 GIL，但仍然是阻塞调用。路由层必须
用 ``anyio.to_thread.run_sync`` 包一层，否则一次登录会让整个事件循环停 80ms。
这里保持同步，是为了让「能不能跑在事件循环里」由调用方决定，而不是在库里偷偷
起线程（那会让测试里的时序问题更难复现）。

## 为什么有 DUMMY_HASH

邮箱不存在时如果直接返回「密码错误」，响应时间会比「哈希比对失败」短一个数量级，
攻击者据此可以枚举哪些邮箱注册过。用一个固定哈希把两条路径的耗时拉平。
"""

from __future__ import annotations

import hashlib
import secrets
import unicodedata
from contextlib import suppress

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from xing.core.errors import ApiError

#: OWASP 2024 推荐的 Argon2id 最小配置之上取一档：
#: 64 MiB / 3 轮 / 4 并行，单次验证约 60~100ms。
_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=64 * 1024,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)

#: 模块加载时算一次，之后只用来消耗与真实校验等量的时间。
_DUMMY_HASH = _hasher.hash("xing-timing-equalizer-not-a-real-password")

#: 最短 10 位是 NIST SP 800-63B 的下限。低于这个长度的密码在离线爆破面前
#: 没有任何意义，而更复杂的规则（大小写/符号）已被证明只会催生 ``Passw0rd!``。
MIN_PASSWORD_LENGTH = 10
#: 上限防 DoS：Argon2 对超长输入的处理时间随长度增长，1 MB 的「密码」
#: 能把一次登录变成几秒的 CPU 占用。
MAX_PASSWORD_LENGTH = 128

#: 只挡最离谱的一批。真实项目应换成 HIBP Top-10k 或 zxcvbn，但那会引入
#: 几百 KB 的词表；在拿到真实用户之前，这批足够挡住「12345678910」。
_COMMON_PASSWORDS = frozenset(
    {
        "12345678910",
        "qwertyuiop",
        "password123",
        "password1234",
        "iloveyou123",
        "admin12345",
        "welcome12345",
        "abc123456789",
        "111111111111",
        "000000000000",
        "1qaz2wsx3edc",
        "qwerty123456",
        "letmein12345",
        "p@ssw0rd2024",
        "xingxingxing",
    }
)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """比对密码。

    ``password_hash`` 为 None（GitHub 注册的账号）时仍然跑一次 dummy 校验，
    让「这个账号没有密码」与「密码错了」在耗时上不可区分。
    """
    if not password_hash:
        # 无论比对结果如何都返回 False —— 这里的目的只是消耗等量时间。
        with suppress(VerificationError, InvalidHashError):
            _hasher.verify(_DUMMY_HASH, password)
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str | None) -> bool:
    """参数升级后透明重算。降级不算 —— 更弱的旧哈希也需要重算。"""
    if not password_hash:
        return False
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def generate_token() -> str:
    """43 字符 URL-safe，256 bit 熵。够长到不需要「过期前刷新」的补偿。"""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """库里只存这个。用它做等值查找，能命中 ``token_hash`` 的唯一索引。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_email(email: str) -> str:
    """去空白 + 小写。

    只做这两件事：Case folding 的完整规则（Unicode）会让 ``Straße`` 与
    ``STRASSE`` 变成同一账号，那是本地化问题，不是认证问题。邮箱的实际
    identity 由 ``lower(email)`` 唯一索引和本地部分的大小写惯例共同决定。
    """
    return email.strip().lower()


def validate_password(password: str, *, email: str = "") -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ApiError(
            422,
            "WEAK_PASSWORD",
            f"密码至少 {MIN_PASSWORD_LENGTH} 位",
            details={"reason": "TOO_SHORT", "min_length": MIN_PASSWORD_LENGTH},
        )
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ApiError(
            422,
            "WEAK_PASSWORD",
            f"密码最长 {MAX_PASSWORD_LENGTH} 位",
            details={"reason": "TOO_LONG", "max_length": MAX_PASSWORD_LENGTH},
        )

    # NFKC 之后比较：全角的「１２３」与半角「123」在视觉上是同一回事，
    # 只按字节比较会放过一批看起来是纯数字的密码。
    normalized = unicodedata.normalize("NFKC", password)
    if normalized.isdigit():
        raise ApiError(
            422,
            "WEAK_PASSWORD",
            "密码不能全是数字",
            details={"reason": "ALL_DIGITS"},
        )
    if normalized.lower() in _COMMON_PASSWORDS:
        raise ApiError(
            422,
            "WEAK_PASSWORD",
            "这个密码太常见了，换一个",
            details={"reason": "TOO_COMMON"},
        )
    local_part = email.split("@", 1)[0].strip().lower()
    if local_part and len(local_part) >= 3 and local_part in normalized.lower():
        raise ApiError(
            422,
            "WEAK_PASSWORD",
            "密码不能包含邮箱地址",
            details={"reason": "CONTAINS_EMAIL"},
        )
