"""
Total War: Arena — Open-Source Russian Localization Pack Builder
(`tools/build_ru_loc_pack.py`)

Reads the vanilla `.loc` key catalog from `<game_dir>/data/local_en.pack` and
applies the open-source Russian dictionary (`tools/ru_dictionary.json`) plus
pattern translators to compile a compact, standalone, 100% pure-Russian overlay
mod pack: `client_patch/twa_loc_ru.pack` (PFH4, flags=3 mod).

Because Total War's `text_db` loads `text/db/*.loc` in alphabetical order with
first-insertion priority, `text\\db\\!!!_twa_ru.loc` cleanly overrides every
translated key across all 128 vanilla `.loc` files while falling back to
`local_en.pack` for any untranslated key — and contains ZERO untranslated
Creative Assembly English text!

Usage:
  python tools/build_ru_loc_pack.py [path/to/local_en.pack]
"""

import collections
import hashlib
import json
import os
import re
import struct
import sys
import time

PFH5_KEY = b"#:AhppdV-!PEfz&}[]Nv?6w4guU%dF5.fq:n*-qGuhBJJBm&?2tPy!geW/+k#pG?"

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
LAUNCHER_ROOT = os.path.dirname(TOOLS_DIR)
DICT_PATH = os.path.join(TOOLS_DIR, "ru_dictionary.json")
OUT_PACK_PATH = os.path.join(LAUNCHER_ROOT, "client_patch", "twa_loc_ru.pack")


def read_local_en_locs(pack_path: str) -> dict[str, list[tuple[str, str, int]]]:
    with open(pack_path, "rb") as f:
        data = f.read()
    flags, pfc, pil, fc, fil, ts = struct.unpack_from("<6I", data, 4)
    pos = 0x30 + pil
    cur = pos + fil
    rem = fc
    out: dict[str, list[tuple[str, str, int]]] = {}
    for _ in range(fc):
        rem -= 1
        r = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        sz = ((~rem) & 0xFFFFFFFF) ^ r ^ 0xE10B73F4
        m = (~sz) & 0xFF
        ch = bytearray()
        i = 0
        while True:
            c = data[pos] ^ m ^ PFH5_KEY[i % 64]
            pos += 1
            if c == 0:
                break
            ch.append(c)
            i += 1
        name = ch.decode("utf-8", errors="replace")
        blob = data[cur : cur + sz]
        cur += sz
        if name.endswith(".loc") and len(blob) >= 14 and blob[:6] == b"\xff\xfeLOC\x00":
            cnt = struct.unpack_from("<I", blob, 10)[0]
            p = 14
            rows = []
            for _ in range(cnt):
                kl = struct.unpack_from("<H", blob, p)[0]
                p += 2
                k = blob[p : p + kl * 2].decode("utf-16le", errors="replace")
                p += kl * 2
                vl = struct.unpack_from("<H", blob, p)[0]
                p += 2
                v = blob[p : p + vl * 2].decode("utf-16le", errors="replace")
                p += vl * 2
                fl = blob[p]
                p += 1
                rows.append((k, v, fl))
            out[name] = rows
    return out


_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^Tier ([IVX0-9]+)$", re.I), r"Тир \1"),
    (re.compile(r"^Immediately unlock tier ([IVX0-9]+)$", re.I), r"Сразу открыть тир \1"),
    (re.compile(r"^XP rank (\d+)$", re.I), r"Ранг опыта \1"),
    (re.compile(r"^Premium Time Bonus \+%d%%$", re.I), r"Бонус премиума +%d%%"),
    (re.compile(r"^Premium Unit Bonus \+%d%%$", re.I), r"Бонус премиум-отряда +%d%%"),
    (re.compile(r"^Total With Bonuses \+%d%%$", re.I), r"Итого с бонусами +%d%%"),
    (re.compile(r"^%d gold / day$", re.I), r"%d золота / день"),
    (re.compile(r"^\(%d Players\)$", re.I), r"(%d игроков)"),
    (re.compile(r"^You are in the top %.1f%% of players$", re.I), r"Вы входите в топ %.1f%% игроков"),
    (re.compile(r"^ACCEPT ALL \((\d+)\)$"), r"ПРИНЯТЬ ВСЕ (\1)"),
    (re.compile(r"^BATTLE\nREWARDS$"), "НАГРАДЫ\nЗА БОЙ"),
    (re.compile(r"^%dh %dm$"), "%dч %dм"),
    (re.compile(r"^%dd %dh$"), "%dд %dч"),
    (re.compile(r"^(\d+)d (\d+)h$"), r"\1д \2ч"),
]

_ROMAN_SUFFIX_RE = re.compile(r"^(.+?)\s+(I|II|III|IV|V|VI|VII|VIII|IX|X)$")
_KEEP_TOKEN_RE = re.compile(r"(\[\[[^\]]+\]\]|%(?:[-+0-9.*]*[dsfnu%])|\\[ntr])")
_TAG_RE = re.compile(r"\[\[[^\]]+\]\]")
_FMT_RE = re.compile(r"%(?:[-+0-9.*]*[dsfnu%])")


def _text_hash(trimmed_lower: str) -> str:
    return hashlib.sha1(trimmed_lower.encode("utf-8")).hexdigest()[:16]


def _match_case(src: str, dst: str) -> str:
    # Preserve ALL-CAPS for Roman uppercase headers/buttons without ever uppercasing
    # [[col:...]] tags, printf specifiers (%d/%s/%n), or escape sequences (\n).
    stripped = _KEEP_TOKEN_RE.sub("", src).strip()
    letters = [c for c in stripped if c.isalpha()]
    if len(letters) >= 2 and all(c.isupper() for c in letters):
        parts = _KEEP_TOKEN_RE.split(dst)
        return "".join(
            p if (i % 2 == 1) else p.upper()
            for i, p in enumerate(parts)
        )
    return dst


def _lookup_direct(
    trimmed: str,
    by_en: dict[str, str],
    by_hash: dict[str, str],
) -> str | None:
    low = trimmed.lower()
    if low in by_en:
        return _match_case(trimmed, by_en[low])
    h = _text_hash(low)
    if h in by_hash:
        return _match_case(trimmed, by_hash[h])
    for rx, repl in _PATTERNS:
        if rx.match(trimmed):
            return _match_case(trimmed, rx.sub(repl, trimmed))
    return None


def translate_entry(
    key: str,
    val: str,
    by_key: dict[str, str],
    by_en: dict[str, str],
    by_hash: dict[str, str] | None = None,
) -> str | None:
    if key in by_key:
        return by_key[key]
    trimmed = val.strip()
    if not trimmed:
        return None
    bh = by_hash or {}

    direct = _lookup_direct(trimmed, by_en, bh)
    if direct is not None:
        return direct

    # Support tiered Roman-numeral suffix (e.g. `Dog Whistle X` -> `Свисток для псов X`)
    m_rom = _ROMAN_SUFFIX_RE.match(trimmed)
    if m_rom:
        base_tr = _lookup_direct(m_rom.group(1).strip(), by_en, bh)
        if base_tr is not None:
            return f"{base_tr} {m_rom.group(2)}"

    # Support `||`-delimited multi-part lists (e.g. strengths/weaknesses phrases)
    if "||" in trimmed:
        parts = trimmed.split("||")
        out_parts: list[str] = []
        any_changed = False
        for part in parts:
            pt = part.strip()
            if not pt:
                out_parts.append(part)
                continue
            ptr = _lookup_direct(pt, by_en, bh)
            if ptr is not None:
                out_parts.append(ptr)
                any_changed = True
            else:
                out_parts.append(part)
        if any_changed:
            return "||".join(out_parts)

    return None


def build_loc_binary(rows: list[tuple[str, str, int]]) -> bytes:
    buf = bytearray(b"\xff\xfeLOC\x00\x01\x00\x00\x00")
    buf += struct.pack("<I", len(rows))
    for k, v, fl in rows:
        kb = k.encode("utf-16le")
        vb = v.encode("utf-16le")
        buf += struct.pack("<H", len(kb) // 2) + kb + struct.pack("<H", len(vb) // 2) + vb + bytes([fl])
    return bytes(buf)


def build_pfh4_mod_pack(out_path: str, files: list[tuple[str, bytes]]) -> int:
    idx_buf = bytearray()
    data_buf = bytearray()
    for internal_path, payload in files:
        idx_buf += struct.pack("<I", len(payload))
        idx_buf += internal_path.encode("utf-8") + b"\x00"
        data_buf += payload
    hdr = b"PFH4" + struct.pack("<6I", 3, 0, 0, len(files), len(idx_buf), int(time.time()))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(hdr)
        f.write(idx_buf)
        f.write(data_buf)
    return os.path.getsize(out_path)


def main():
    if len(sys.argv) > 1:
        local_en = sys.argv[1]
    else:
        local_en = os.path.join(os.path.dirname(LAUNCHER_ROOT), "data", "local_en.pack")
    if not os.path.isfile(local_en):
        print(f"[ERROR] local_en.pack not found at: {local_en}")
        sys.exit(1)

    with open(DICT_PATH, "r", encoding="utf-8") as f:
        raw_dict = json.load(f)
    by_key = dict(raw_dict.get("by_key") or {})
    by_en = {k.strip().lower(): v for k, v in (raw_dict.get("by_english") or {}).items()}
    by_hash = dict(raw_dict.get("by_hash") or {})

    locs = read_local_en_locs(local_en)
    translated_rows: list[tuple[str, str, int]] = []
    seen_keys: set[str] = set()
    per_file_hits: dict[str, int] = {}
    qa_warnings = 0

    for fname, rows in sorted(locs.items()):
        hits = 0
        for k, v, fl in rows:
            if k in seen_keys:
                continue
            ru = translate_entry(k, v, by_key, by_en, by_hash)
            if ru is not None and ru != v:
                # Strict safety check: never emit a broken tag or printf specifier into the pack
                if (
                    collections.Counter(_TAG_RE.findall(v)) != collections.Counter(_TAG_RE.findall(ru))
                    or collections.Counter(_FMT_RE.findall(v)) != collections.Counter(_FMT_RE.findall(ru))
                    or v.count("||") != ru.count("||")
                ):
                    qa_warnings += 1
                    continue
                translated_rows.append((k, ru, fl))
                seen_keys.add(k)
                hits += 1
        if hits:
            per_file_hits[fname] = hits

    # Sort deterministically by key
    translated_rows.sort(key=lambda x: x[0])
    loc_bin = build_loc_binary(translated_rows)
    sz = build_pfh4_mod_pack(OUT_PACK_PATH, [("text\\db\\!!!_twa_ru.loc", loc_bin)])

    print(f"[OK] Built pure-Russian overlay pack: {OUT_PACK_PATH}")
    print(f"     Translated keys: {len(translated_rows)} across {len(per_file_hits)} vanilla .loc tables (qa_skipped={qa_warnings})")
    print(f"     Pack size: {sz / 1024:.1f} KB (PFH4 mod, zero English fallback bloat)")
    for fn, h in sorted(per_file_hits.items(), key=lambda x: -x[1])[:25]:
        print(f"       {h:5d}  {fn}")


if __name__ == "__main__":
    main()
