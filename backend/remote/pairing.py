"""Device pairing store (SQLite `paired_devices`) and zero-dependency SVG QR generator (SPEC §9.1)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from .. import storage


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- Persistent Paired Devices ----------

def list_devices(include_revoked: bool = False) -> list[dict[str, Any]]:
    where = "" if include_revoked else "WHERE revoked_at IS NULL"
    with storage.get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT id, device_name, channel, telegram_user_id, allow_write, created_at, last_seen_at, revoked_at
            FROM paired_devices {where}
            ORDER BY created_at DESC
            """
        ).fetchall()
    return [
        {
            "id": r["id"],
            "device_name": r["device_name"],
            "channel": r["channel"],
            "telegram_user_id": r["telegram_user_id"] or "",
            "allow_write": bool(r["allow_write"]),
            "created_at": r["created_at"],
            "last_seen_at": r["last_seen_at"] or "",
            "revoked_at": r["revoked_at"] or "",
        }
        for r in rows
    ]


def active_session_hashes() -> list[tuple[str, str]]:
    with storage.get_conn() as conn:
        rows = conn.execute(
            "SELECT id, token_hash FROM paired_devices WHERE revoked_at IS NULL AND token_hash != ''"
        ).fetchall()
    return [(r["id"], r["token_hash"]) for r in rows]


def add_device(
    device_name: str,
    channel: str,
    token_hash: str = "",
    telegram_user_id: str | None = None,
    allow_write: bool = False,
) -> dict[str, Any]:
    now = _now()
    did = uuid.uuid4().hex[:12]
    with storage.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO paired_devices (id, device_name, channel, token_hash, telegram_user_id, allow_write, created_at, last_seen_at)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (did, device_name.strip() or "Устройство", channel, token_hash, telegram_user_id, int(bool(allow_write)), now, now),
        )
    return {
        "id": did,
        "device_name": device_name.strip() or "Устройство",
        "channel": channel,
        "telegram_user_id": telegram_user_id or "",
        "allow_write": bool(allow_write),
        "created_at": now,
        "last_seen_at": now,
        "revoked_at": "",
    }


def touch_device(device_id: str) -> None:
    with storage.get_conn() as conn:
        conn.execute("UPDATE paired_devices SET last_seen_at = ? WHERE id = ?", (_now(), device_id))


def set_device_write(device_id: str, allow_write: bool) -> dict[str, Any] | None:
    with storage.get_conn() as conn:
        conn.execute(
            "UPDATE paired_devices SET allow_write = ? WHERE id = ? AND revoked_at IS NULL",
            (int(bool(allow_write)), device_id),
        )
        row = conn.execute(
            "SELECT id, device_name, channel, telegram_user_id, allow_write, created_at, last_seen_at, revoked_at FROM paired_devices WHERE id = ?",
            (device_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "device_name": row["device_name"],
        "channel": row["channel"],
        "telegram_user_id": row["telegram_user_id"] or "",
        "allow_write": bool(row["allow_write"]),
        "created_at": row["created_at"],
        "last_seen_at": row["last_seen_at"] or "",
        "revoked_at": row["revoked_at"] or "",
    }


def revoke_device(device_id: str) -> bool:
    with storage.get_conn() as conn:
        cur = conn.execute(
            "UPDATE paired_devices SET revoked_at = ?, token_hash = '' WHERE id = ? AND revoked_at IS NULL",
            (_now(), device_id),
        )
    return cur.rowcount > 0


def revoke_all_devices() -> int:
    with storage.get_conn() as conn:
        cur = conn.execute("UPDATE paired_devices SET revoked_at = ?, token_hash = '' WHERE revoked_at IS NULL", (_now(),))
    return cur.rowcount


def get_telegram_owner(telegram_user_id: str) -> dict[str, Any] | None:
    with storage.get_conn() as conn:
        row = conn.execute(
            """
            SELECT id, device_name, channel, telegram_user_id, allow_write, created_at, last_seen_at
            FROM paired_devices
            WHERE channel = 'telegram' AND telegram_user_id = ? AND revoked_at IS NULL
            ORDER BY created_at DESC LIMIT 1
            """,
            (str(telegram_user_id),),
        ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "device_name": row["device_name"],
        "channel": row["channel"],
        "telegram_user_id": row["telegram_user_id"],
        "allow_write": bool(row["allow_write"]),
        "created_at": row["created_at"],
        "last_seen_at": row["last_seen_at"] or "",
    }


def active_telegram_owners() -> list[dict[str, Any]]:
    with storage.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, device_name, telegram_user_id, allow_write
            FROM paired_devices
            WHERE channel = 'telegram' AND revoked_at IS NULL AND telegram_user_id IS NOT NULL
            """
        ).fetchall()
    return [
        {
            "id": r["id"],
            "device_name": r["device_name"],
            "telegram_user_id": str(r["telegram_user_id"]),
            "allow_write": bool(r["allow_write"]),
        }
        for r in rows
    ]


# ---------- Pure-Python QR Code (Byte mode, ECC Level L, Versions 1..10) ----------
# Generates real, scannable ISO/IEC 18004 QR codes as inline SVG with zero external packages.

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]

# (version): (total_codewords, ec_per_block, group1_blocks, group1_data, group2_blocks, group2_data, align_coords)
_QR_SPEC_L: dict[int, tuple[int, int, int, int, int, int, tuple[int, ...]]] = {
    1: (26, 7, 1, 19, 0, 0, ()),
    2: (44, 10, 1, 34, 0, 0, (6, 18)),
    3: (70, 15, 1, 55, 0, 0, (6, 22)),
    4: (100, 20, 1, 80, 0, 0, (6, 26)),
    5: (134, 26, 1, 108, 0, 0, (6, 30)),
    6: (172, 18, 2, 68, 0, 0, (6, 34)),
    7: (196, 20, 2, 78, 0, 0, (6, 22, 38)),
    8: (242, 24, 2, 97, 0, 0, (6, 24, 42)),
    9: (292, 30, 2, 116, 0, 0, (6, 26, 46)),
    10: (346, 18, 2, 68, 2, 69, (6, 28, 50)),
}


def _gf_mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, factor)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_gen_poly(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data) :]


def _format_bits(mask: int) -> int:
    # Level L = 01
    data = (0b01 << 3) | mask
    rem = data << 10
    for i in range(4, -1, -1):
        if rem & (1 << (i + 10)):
            rem ^= 0x537 << i
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(ver: int) -> int:
    rem = ver << 12
    for i in range(5, -1, -1):
        if rem & (1 << (i + 12)):
            rem ^= 0x1F25 << i
    return (ver << 12) | rem


def qr_matrix(text: str) -> list[list[bool]]:
    raw = text.encode("utf-8")
    version = 0
    for v, (_, _, g1b, g1d, g2b, g2d, _) in _QR_SPEC_L.items():
        cap_bytes = g1b * g1d + g2b * g2d
        header_bits = 4 + (8 if v <= 9 else 16)
        if header_bits + len(raw) * 8 <= cap_bytes * 8:
            version = v
            break
    if not version:
        raise ValueError("URL слишком длинный для QR-кода")

    _, ec_len, g1b, g1d, g2b, g2d, aligns = _QR_SPEC_L[version]
    cap_bytes = g1b * g1d + g2b * g2d

    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for i in range(width - 1, -1, -1):
            bits.append((val >> i) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(raw), 8 if version <= 9 else 16)
    for b in raw:
        push(b, 8)
    term = min(4, cap_bytes * 8 - len(bits))
    push(0, term)
    while len(bits) % 8:
        bits.append(0)
    codewords = [sum(bits[i + j] << (7 - j) for j in range(8)) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    idx = 0
    while len(codewords) < cap_bytes:
        codewords.append(pad[idx % 2])
        idx += 1

    blocks: list[list[int]] = []
    pos = 0
    for _ in range(g1b):
        blocks.append(codewords[pos : pos + g1d])
        pos += g1d
    for _ in range(g2b):
        blocks.append(codewords[pos : pos + g2d])
        pos += g2d
    ec_blocks = [_rs_encode(b, ec_len) for b in blocks]

    stream: list[int] = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for b in blocks:
            if i < len(b):
                stream.append(b[i])
    for i in range(ec_len):
        for e in ec_blocks:
            stream.append(e[i])

    size = version * 4 + 17
    grid: list[list[bool | None]] = [[None] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            reserved[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_func(r, c, in_outer and (on_border or in_core))

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)
    set_func(size - 8, 8, True)

    for r in aligns:
        for c in aligns:
            if reserved[r][c]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    set_func(r + dr, c + dc, val)

    # Reserve format & version areas
    for i in range(9):
        if i != 6:
            reserved[8][i] = reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = reserved[size - 1 - i][8] = True
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            r, c = i // 3, size - 11 + (i % 3)
            set_func(r, c, bit)
            set_func(c, r, bit)

    # Place data bits with mask 0 ((r + c) % 2 == 0)
    mask = 0
    bit_idx = 0
    total_bits = len(stream) * 8
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not reserved[r][c]:
                    bit = False
                    if bit_idx < total_bits:
                        bit = bool((stream[bit_idx >> 3] >> (7 - (bit_idx & 7))) & 1)
                        bit_idx += 1
                    if (r + c) % 2 == 0:
                        bit = not bit
                    grid[r][c] = bit
        up = not up
        col -= 2

    fbits = _format_bits(mask)
    for i in range(6):
        bit = bool((fbits >> i) & 1)
        grid[8][i] = bit
        grid[size - 1 - i][8] = bit
    grid[8][7] = bool((fbits >> 6) & 1)
    grid[size - 7][8] = bool((fbits >> 6) & 1)
    grid[8][8] = bool((fbits >> 7) & 1)
    grid[8][size - 8] = bool((fbits >> 7) & 1)
    grid[7][8] = bool((fbits >> 8) & 1)
    grid[8][size - 7] = bool((fbits >> 8) & 1)
    for i in range(9, 15):
        bit = bool((fbits >> i) & 1)
        grid[14 - i][8] = bit
        grid[8][size - 15 + i] = bit

    return [[bool(cell) for cell in row] for row in grid]


def qr_svg(text: str, module_px: int = 5, border: int = 3) -> str:
    matrix = qr_matrix(text)
    n = len(matrix)
    dim = (n + border * 2) * module_px
    rects: list[str] = []
    for r, row in enumerate(matrix):
        for c, on in enumerate(row):
            if on:
                x = (c + border) * module_px
                y = (r + border) * module_px
                rects.append(f'<rect x="{x}" y="{y}" width="{module_px}" height="{module_px}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#101215">{"".join(rects)}</g></svg>'
    )
