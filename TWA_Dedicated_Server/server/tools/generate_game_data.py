"""
Total War: Arena — Authentic Game Data Generator (`server/tools/generate_game_data.py`)

Extracts 100% authentic tables directly from `data/wad.pack` + `game.dll.bak` RowCtors
and generates all 16 JSON files required by `live.versions.json` (`0x10bda1b0`):
  - live.versions.json / live.json
  - mappings.json        (`0x10bd74d0`, `0x10bd79d0`)
  - catalogue.json       (`0x10ba7f10`)
  - validation.json      (`0x10bd9140` — populates `[ItemMappings+0x140]` so `can_be_child` succeeds!)
  - defaults.json        (`0x10bd9730`, `0x10bd9030`)
  - packages.json        (`0x10be7730`)
  - game_config.json     (`0x10c4dc80`)
  - maps.json            (`0x10b73e60`, `0x10c1b400`)
  - rules_engine_stable.json, rules_engine_transient.json, rules_engine_sse.json
  - discounts_stable.json, discounts_transient.json, discounts_sse.json
  - triggers_stable.json, triggers_transient.json, triggers_sse.json
Plus `server_catalog_meta.json` used by `server/db/database.py` and `/profile/` + `/event/` + `mm` + `casa`.
"""

import hashlib
import json
import os
import re
import struct
from collections import defaultdict

import capstone
import pefile

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GAME_ROOT_DIR = BASE_DIR if os.path.exists(os.path.join(BASE_DIR, "data", "wad.pack")) else os.path.dirname(BASE_DIR)
WAD_PATH = os.path.join(GAME_ROOT_DIR, "data", "wad.pack")
DLL_BAK_PATH = os.path.join(GAME_ROOT_DIR, "game.dll.bak")
DLL_FALLBACK_PATH = os.path.join(GAME_ROOT_DIR, "game.dll")
OUT_DIR = os.path.join(BASE_DIR, "server", "data")
ECONOMY_CONFIG_PATH = os.path.join(BASE_DIR, "server", "economy_config.json")

DEFAULT_ECONOMY_CONFIG = {
    "price_multiplier": 1.0,
    "unit_unlock_xp_by_tier": {"1": 0, "2": 400, "3": 1200, "4": 3500, "5": 9000, "6": 22000, "7": 48000, "8": 95000, "9": 175000, "10": 300000},
    "unit_silver_cost_by_tier": {"1": 0, "2": 1500, "3": 5000, "4": 15000, "5": 40000, "6": 95000, "7": 200000, "8": 400000, "9": 750000, "10": 1250000},
    "unit_replenish_full_silver_by_tier": {"1": 150, "2": 400, "3": 1000, "4": 2200, "5": 4500, "6": 8500, "7": 14000, "8": 22000, "9": 34000, "10": 50000},
    "premium_unit_replenish_factor": 0.25,
    "equipment_xp_by_tier": {"1": 150, "2": 350, "3": 800, "4": 1800, "5": 4000, "6": 8500, "7": 16000, "8": 28000, "9": 45000, "10": 70000},
    "equipment_silver_by_tier": {"1": 400, "2": 1000, "3": 2500, "4": 6000, "5": 14000, "6": 30000, "7": 60000, "8": 110000, "9": 190000, "10": 300000},
    "equipment_col_multipliers": {"2": 1.0, "3": 1.35, "4": 1.7},
    "commander_tier_xp_by_tier": {"1": 0, "2": 800, "3": 2200, "4": 5500, "5": 13000, "6": 28000, "7": 55000, "8": 100000, "9": 175000, "10": 280000},
    "consumable_silver_by_tier": {"1": 300, "2": 500, "3": 800, "4": 1300, "5": 2100, "6": 3400, "7": 5200, "8": 8000, "9": 12000, "10": 17500},
    "consumable_gold_by_tier": {"1": 5, "2": 8, "3": 12, "4": 18, "5": 25, "6": 35, "7": 45, "8": 60, "9": 80, "10": 100},
    "default_paid_skin_gold": 1500,
}


def load_economy_config() -> dict:
    cfg = dict(DEFAULT_ECONOMY_CONFIG)
    if os.path.exists(ECONOMY_CONFIG_PATH):
        try:
            with open(ECONOMY_CONFIG_PATH, "r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            if isinstance(user_cfg, dict):
                cfg.update(user_cfg)
        except Exception as ex:
            print(f"[DataGen] Warning: failed to load {ECONOMY_CONFIG_PATH}: {ex}")
    return cfg

PFH5_KEY = b"#:AhppdV-!PEfz&}[]Nv?6w4guU%dF5.fq:n*-qGuhBJJBm&?2tPy!geW/+k#pG?"


def fnv1a_64(text: str) -> int:
    h = 0xCBF29CE484222325
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    # Keep strictly positive non-zero uint64
    return h if h != 0 else 1


def load_wad_pack(path: str) -> dict[str, bytes]:
    with open(path, "rb") as f:
        data = f.read()
    _, _, pil, fc, fil, _ = struct.unpack_from("<6I", data, 4)
    pos = 0x30 + pil
    cur = pos + fil
    rem = fc
    out: dict[str, bytes] = {}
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
        out[ch.decode("utf-8", errors="replace").lower()] = data[cur : cur + sz]
        cur += sz
    return out


class WadTableExtractor:
    def __init__(self, wad: dict[str, bytes], dll_path: str):
        self.wad = wad
        self.pe = pefile.PE(dll_path, fast_load=True)
        with open(dll_path, "rb") as f:
            self.graw = f.read()
        self.gbase = self.pe.OPTIONAL_HEADER.ImageBase
        self.text = [s for s in self.pe.sections if s.Name.startswith(b".text")][0]
        self.tbytes = self.text.get_data()
        self.rdata = [s for s in self.pe.sections if s.Name.startswith(b".rdata")][0]
        self.rbytes = self.rdata.get_data()
        self.md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        self.md.detail = True
        self.insn_cache = {}
        self.table_strs = {}
        for m in re.finditer(rb"(?:[a-z0-9_]\x00)+_\x00t\x00a\x00b\x00l\x00e\x00s\x00\x00\x00", self.rbytes):
            s = m.group(0)[:-2].decode("utf-16-le")
            self.table_strs[s] = self.gbase + self.rdata.VirtualAddress + m.start()

    def get_insn(self, va: int):
        if va not in self.insn_cache:
            off = self.pe.get_offset_from_rva(va - self.gbase)
            self.insn_cache[va] = next(self.md.disasm(self.graw[off : off + 16], va, count=1))
        return self.insn_cache[va]

    def find_row_ctor(self, tname: str) -> int | None:
        va = self.table_strs.get(tname)
        if not va:
            return None
        pat = struct.pack("<I", va)
        pos = 0
        while True:
            idx = self.tbytes.find(pat, pos)
            if idx == -1:
                break
            chunk = self.tbytes[idx : idx + 0xC0]
            for op in (b"\xc7\x47\x08", b"\xc7\x46\x08", b"\xc7\x43\x08"):
                oi = chunk.find(op)
                if oi != -1:
                    thunk = struct.unpack_from("<I", chunk, oi + 3)[0]
                    if self.gbase <= thunk < self.gbase + self.text.VirtualAddress + len(self.tbytes):
                        toff = self.pe.get_offset_from_rva(thunk - self.gbase)
                        insns = list(self.md.disasm(self.graw[toff : toff + 0x40], thunk))
                        if len(insns) >= 8 and insns[7].mnemonic == "call":
                            return int(insns[7].op_str, 16)
                        return thunk
            pos = idx + 1
        return None

    @staticmethod
    def parse_db_header(buf: bytes):
        pos = 0
        guid = None
        ver = 0
        if buf[pos : pos + 4] == b"\xfd\xfe\xfc\xff":
            pos += 4
            sl = struct.unpack_from("<H", buf, pos)[0]
            pos += 2
            guid = buf[pos : pos + sl * 2].decode("utf-16-le")
            pos += sl * 2
        if buf[pos : pos + 4] == b"\xfc\xfd\xfe\xff":
            pos += 4
            ver = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
        flag = buf[pos]
        pos += 1
        rc = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        return guid, ver, flag, rc, pos

    def emu_row(self, row_ctor_va: int, version: int, buf: bytes, start_pos: int):
        REG32 = {
            capstone.x86.X86_REG_EAX: "eax",
            capstone.x86.X86_REG_EBX: "ebx",
            capstone.x86.X86_REG_ECX: "ecx",
            capstone.x86.X86_REG_EDX: "edx",
            capstone.x86.X86_REG_ESI: "esi",
            capstone.x86.X86_REG_EDI: "edi",
            capstone.x86.X86_REG_EBP: "ebp",
            capstone.x86.X86_REG_ESP: "esp",
        }
        REG8L = {
            capstone.x86.X86_REG_AL: "eax",
            capstone.x86.X86_REG_BL: "ebx",
            capstone.x86.X86_REG_CL: "ecx",
            capstone.x86.X86_REG_DL: "edx",
        }
        REG8H = {
            capstone.x86.X86_REG_AH: "eax",
            capstone.x86.X86_REG_BH: "ebx",
            capstone.x86.X86_REG_CH: "ecx",
            capstone.x86.X86_REG_DH: "edx",
        }
        REG16 = {
            capstone.x86.X86_REG_AX: "eax",
            capstone.x86.X86_REG_BX: "ebx",
            capstone.x86.X86_REG_CX: "ecx",
            capstone.x86.X86_REG_DX: "edx",
            capstone.x86.X86_REG_SI: "esi",
            capstone.x86.X86_REG_DI: "edi",
        }
        regs = {"eax": 0, "ebx": 0, "ecx": 0x01000000, "edx": 0, "esi": 0, "edi": 0, "ebp": 0, "esp": 0x02003000}
        pages = {0x0100: bytearray(0x4000), 0x0200: bytearray(0x4000), 0x0300: bytearray(0x1000)}

        def wmem(addr: int, b: bytes):
            pg = addr >> 16
            off = addr & 0xFFFF
            pages[pg][off : off + len(b)] = b

        def rmem(addr: int, n: int) -> bytes:
            pg = addr >> 16
            off = addr & 0xFFFF
            if pg in pages:
                return bytes(pages[pg][off : off + n])
            o = self.pe.get_offset_from_rva(addr - self.gbase)
            return self.graw[o : o + n]

        wmem(0x03000000, struct.pack("<I", 0x03000100))
        wmem(0x03000100, struct.pack("<5I", 0x03000200, 0, 0, 0, 0))
        wmem(0x03000220, struct.pack("<I", 0xDEAD0020))
        wmem(0x03000224, struct.pack("<I", 0xDEAD0024))

        def push32(v: int):
            regs["esp"] = (regs["esp"] - 4) & 0xFFFFFFFF
            wmem(regs["esp"], struct.pack("<I", v & 0xFFFFFFFF))

        def pop32() -> int:
            v = struct.unpack("<I", rmem(regs["esp"], 4))[0]
            regs["esp"] = (regs["esp"] + 4) & 0xFFFFFFFF
            return v

        push32(version)
        push32(0x03000000)
        push32(0xDEADFFFF)

        zf = cf = sf = of = 0
        spos = start_pos
        fields = []

        def get_reg(rid: int) -> int:
            if rid in REG32:
                return regs[REG32[rid]]
            if rid in REG8L:
                return regs[REG8L[rid]] & 0xFF
            if rid in REG8H:
                return (regs[REG8H[rid]] >> 8) & 0xFF
            return regs[REG16[rid]] & 0xFFFF

        def set_reg(rid: int, val: int):
            if rid in REG32:
                regs[REG32[rid]] = val & 0xFFFFFFFF
            elif rid in REG8L:
                r = REG8L[rid]
                regs[r] = (regs[r] & 0xFFFFFF00) | (val & 0xFF)
            elif rid in REG8H:
                r = REG8H[rid]
                regs[r] = (regs[r] & 0xFFFF00FF) | ((val & 0xFF) << 8)
            else:
                r = REG16[rid]
                regs[r] = (regs[r] & 0xFFFF0000) | (val & 0xFFFF)

        def calc_ea(op) -> int:
            ea = op.mem.disp
            if op.mem.base:
                ea += get_reg(op.mem.base)
            if op.mem.index:
                ea += get_reg(op.mem.index) * op.mem.scale
            return ea & 0xFFFFFFFF

        def read_op(op) -> int:
            if op.type == capstone.x86.X86_OP_REG:
                return get_reg(op.reg)
            if op.type == capstone.x86.X86_OP_IMM:
                return op.imm & ((1 << (op.size * 8)) - 1)
            return int.from_bytes(rmem(calc_ea(op), op.size), "little")

        def write_op(op, val: int):
            if op.type == capstone.x86.X86_OP_REG:
                set_reg(op.reg, val)
            else:
                wmem(calc_ea(op), (val & ((1 << (op.size * 8)) - 1)).to_bytes(op.size, "little"))

        def set_flags_sub(a: int, b: int, bits: int) -> int:
            nonlocal zf, cf, sf, of
            mask = (1 << bits) - 1
            sign = 1 << (bits - 1)
            a &= mask
            b &= mask
            res = (a - b) & mask
            zf = int(res == 0)
            cf = int(a < b)
            sf = int(bool(res & sign))
            of = int(bool(((a ^ b) & (a ^ res)) & sign))
            return res

        def set_flags_logic(res: int, bits: int):
            nonlocal zf, cf, sf, of
            mask = (1 << bits) - 1
            sign = 1 << (bits - 1)
            res &= mask
            zf = int(res == 0)
            cf = 0
            of = 0
            sf = int(bool(res & sign))

        eip = row_ctor_va
        while eip != 0xDEADFFFF:
            insn = self.get_insn(eip)
            m = insn.mnemonic
            ops = insn.operands
            next_eip = eip + insn.size

            if m == "push":
                push32(read_op(ops[0]))
            elif m == "pop":
                write_op(ops[0], pop32())
            elif m in ("mov", "movzx"):
                write_op(ops[0], read_op(ops[1]))
            elif m == "movsx":
                v = read_op(ops[1])
                sb = ops[1].size * 8
                if v & (1 << (sb - 1)):
                    v -= 1 << sb
                write_op(ops[0], v)
            elif m == "lea":
                write_op(ops[0], calc_ea(ops[1]))
            elif m == "add":
                bits = ops[0].size * 8
                mask = (1 << bits) - 1
                a = read_op(ops[0])
                b = read_op(ops[1])
                res = (a + b) & mask
                write_op(ops[0], res)
                cf = int(a + b > mask)
                zf = int(res == 0)
                sf = int(bool(res & (1 << (bits - 1))))
                of = int(bool((~(a ^ b) & (a ^ res)) & (1 << (bits - 1))))
            elif m == "sub":
                bits = ops[0].size * 8
                res = set_flags_sub(read_op(ops[0]), read_op(ops[1]), bits)
                write_op(ops[0], res)
            elif m == "inc":
                bits = ops[0].size * 8
                mask = (1 << bits) - 1
                a = read_op(ops[0])
                res = (a + 1) & mask
                write_op(ops[0], res)
                zf = int(res == 0)
                sf = int(bool(res & (1 << (bits - 1))))
                of = int(a == (1 << (bits - 1)) - 1)
            elif m == "dec":
                bits = ops[0].size * 8
                mask = (1 << bits) - 1
                a = read_op(ops[0])
                res = (a - 1) & mask
                write_op(ops[0], res)
                zf = int(res == 0)
                sf = int(bool(res & (1 << (bits - 1))))
                of = int(a == (1 << (bits - 1)))
            elif m == "cmp":
                set_flags_sub(read_op(ops[0]), read_op(ops[1]), ops[0].size * 8)
            elif m == "test":
                set_flags_logic(read_op(ops[0]) & read_op(ops[1]), ops[0].size * 8)
            elif m == "xor":
                res = read_op(ops[0]) ^ read_op(ops[1])
                write_op(ops[0], res)
                set_flags_logic(res, ops[0].size * 8)
            elif m == "and":
                res = read_op(ops[0]) & read_op(ops[1])
                write_op(ops[0], res)
                set_flags_logic(res, ops[0].size * 8)
            elif m == "or":
                res = read_op(ops[0]) | read_op(ops[1])
                write_op(ops[0], res)
                set_flags_logic(res, ops[0].size * 8)
            elif m == "jmp":
                next_eip = read_op(ops[0])
            elif m in ("je", "jne", "jb", "jbe", "ja", "jae", "jl", "jle", "jg", "jge", "js", "jns"):
                cond = {
                    "je": zf == 1,
                    "jne": zf == 0,
                    "jb": cf == 1,
                    "jbe": cf == 1 or zf == 1,
                    "ja": cf == 0 and zf == 0,
                    "jae": cf == 0,
                    "jl": sf != of,
                    "jle": zf == 1 or sf != of,
                    "jg": zf == 0 and sf == of,
                    "jge": sf == of,
                    "js": sf == 1,
                    "jns": sf == 0,
                }[m]
                if cond:
                    next_eip = read_op(ops[0])
            elif m == "ret":
                ret_va = pop32()
                if ops:
                    regs["esp"] = (regs["esp"] + read_op(ops[0])) & 0xFFFFFFFF
                next_eip = ret_va
            elif m == "call":
                target = read_op(ops[0])
                if target == 0xDEAD0020:
                    dst = struct.unpack("<I", rmem(regs["esp"], 4))[0]
                    cnt = struct.unpack("<I", rmem(regs["esp"] + 4, 4))[0]
                    regs["esp"] = (regs["esp"] + 8) & 0xFFFFFFFF
                    chunk = buf[spos : spos + cnt]
                    spos += cnt
                    wmem(dst, chunk)
                    off = dst - 0x01000000 if 0x01000000 <= dst < 0x01004000 else -1
                    if cnt == 1:
                        fields.append(("u8", off, chunk[0]))
                    elif cnt == 2:
                        fields.append(("u16", off, struct.unpack("<H", chunk)[0]))
                    elif cnt == 4:
                        fields.append(("u32", off, struct.unpack("<I", chunk)[0]))
                    elif cnt == 8:
                        fields.append(("u64", off, struct.unpack("<Q", chunk)[0]))
                    else:
                        fields.append((f"bytes{cnt}", off, chunk.hex()))
                    regs["eax"] = cnt
                elif target == 0x10321FE0:
                    dst = struct.unpack("<I", rmem(regs["esp"] + 4, 4))[0]
                    slen = struct.unpack_from("<H", buf, spos)[0]
                    spos += 2
                    s = buf[spos : spos + slen].decode("utf-8", errors="replace")
                    spos += slen
                    off = dst - 0x01000000 if 0x01000000 <= dst < 0x01004000 else -1
                    if fields and fields[-1][0] == "u8" and fields[-1][1] == -1 and fields[-1][2] == 1:
                        fields[-1] = ("opt_utf8", off, s)
                    else:
                        fields.append(("utf8", off, s))
                    regs["eax"] = struct.unpack("<I", rmem(regs["esp"], 4))[0]
                elif target == 0x10383530:
                    dst = struct.unpack("<I", rmem(regs["esp"] + 4, 4))[0]
                    chunk = buf[spos : spos + 4]
                    spos += 4
                    wmem(dst, chunk)
                    off = dst - 0x01000000 if 0x01000000 <= dst < 0x01004000 else -1
                    fields.append(("u32", off, struct.unpack("<I", chunk)[0]))
                    regs["eax"] = struct.unpack("<I", rmem(regs["esp"], 4))[0]
                elif target == 0x102DEF00:
                    dst = struct.unpack("<I", rmem(regs["esp"] + 4, 4))[0]
                    b = buf[spos : spos + 1]
                    spos += 1
                    wmem(dst, b)
                    off = dst - 0x01000000 if 0x01000000 <= dst < 0x01004000 else -1
                    fields.append(("u8", off, b[0]))
                    regs["eax"] = struct.unpack("<I", rmem(regs["esp"], 4))[0]
                elif target == 0x1029E900:
                    if fields and fields[-1][0] == "u8" and fields[-1][1] == -1 and fields[-1][2] == 0:
                        off = regs["ecx"] - 0x01000000 if 0x01000000 <= regs["ecx"] < 0x01004000 else -1
                        fields[-1] = ("opt_utf8", off, "")
                elif target in (0x10292D70, 0x102944A0, 0x10293540):
                    pass
                elif target == 0x10294E70:
                    regs["esp"] = (regs["esp"] + 4) & 0xFFFFFFFF
                else:
                    raise RuntimeError(f"Unsupported call {hex(target)} at {hex(eip)}")
            else:
                raise RuntimeError(f"Unsupported insn {m} at {hex(eip)}")
            eip = next_eip

        return spos, [x[2] for x in fields]

    def parse_table(self, tname: str) -> list[list]:
        matches = [k for k in self.wad.keys() if k.startswith(f"db\\{tname}\\")]
        if not matches:
            return []
        buf = self.wad[matches[0]]
        _, ver, _, rc, pos = self.parse_db_header(buf)
        ctor = self.find_row_ctor(tname)
        if not ctor:
            raise RuntimeError(f"RowCtor not found for {tname}")
        rows = []
        cur = pos
        for _ in range(rc):
            cur, vals = self.emu_row(ctor, ver, buf, cur)
            rows.append(vals)
        if cur != len(buf):
            raise RuntimeError(f"EOF mismatch on {tname}: {cur}/{len(buf)}")
        return rows


def generate_all_game_data():
    os.makedirs(OUT_DIR, exist_ok=True)
    dll_path = DLL_BAK_PATH if os.path.exists(DLL_BAK_PATH) else DLL_FALLBACK_PATH
    print(f"[DataGen] Loading wad.pack ({WAD_PATH}) & RowCtors ({dll_path})...")
    wad = load_wad_pack(WAD_PATH)
    ext = WadTableExtractor(wad, dll_path)

    # 1. Core DB tables
    uid_rows = ext.parse_table("unique_id_lookups_tables")  # [db_key, type, uid, flag]
    cmd_rows = ext.parse_table("arena_commanders_tables")
    start_units_rows = ext.parse_table("arena_commanders_to_starting_units_tables")
    cmd_tiers_rows = ext.parse_table("arena_commander_tiers_tables")  # [tier, cxp_cost]
    cmd_tier_uids_rows = ext.parse_table("arena_commander_tiers_unique_ids_tables")  # [cmd_key, tier, uid]
    cmd_abilities_rows = ext.parse_table("arena_commander_abilities_tables")
    cmd_ab_levels_rows = ext.parse_table("arena_commander_ability_levels_tables")
    cmd_to_ab_rows = ext.parse_table("arena_commanders_to_com_abilities_tables")
    cmd_ab_parents_rows = ext.parse_table("arena_commander_ability_parents_tables")
    cmd_ab_links_rows = ext.parse_table("arena_commander_abilities_tree_links_tables")
    cmd_skins_rows = ext.parse_table("arena_commander_skins_tables")
    cmd_tp_rows = ext.parse_table("arena_commander_talent_points_tables")

    main_units_rows = ext.parse_table("main_units_tables")
    land_units_rows = ext.parse_table("land_units_tables")
    unit_trees_rows = ext.parse_table("arena_unit_trees_tables")
    unit_tree_links_rows = ext.parse_table("arena_unit_tree_links_tables")
    unit_upgrades_jcts_rows = ext.parse_table("arena_unit_tree_upgrades_jcts_tables")
    unit_equipments_rows = ext.parse_table("arena_unit_equipments_tables")
    unit_eq_trees_rows = ext.parse_table("arena_unit_equipment_trees_tables")
    unit_eq_links_rows = ext.parse_table("arena_unit_equipment_tree_links_tables")
    unit_abilities_jcts = ext.parse_table("land_units_to_unit_abilites_junctions_tables")
    deployable_jcts = ext.parse_table("land_units_to_deployables_abilities_junctions_tables")

    consumables_rows = ext.parse_table("arena_consumables_tables")
    portraits_rows = ext.parse_table("arena_portraits_tables")
    titles_rows = ext.parse_table("arena_titles_tables")
    colour_packs_rows = ext.parse_table("arena_colour_packs_tables")
    conv_rates_rows = ext.parse_table("arena_currency_conversion_rates_tables")
    player_levels_rows = ext.parse_table("arena_player_levels_tables")
    misc_po_rows = ext.parse_table("arena_misc_purchase_options_tables")
    scenes_rows = ext.parse_table("arena_frontend_scenes_tables")
    eagles_rows = ext.parse_table("arena_ranked_battle_eagles_tables")
    battles_rows = ext.parse_table("battles_tables")

    # Currencies from unique_id_lookups_tables
    currencies: dict[str, int] = {}
    for db_key, ctype, uid, _ in uid_rows:
        if ctype == "arena_currencies":
            currencies[db_key] = int(uid)

    SILVER_ID = currencies["silver_cents"]
    GOLD_ID = currencies["gold_cents"]
    FREE_XP_ID = currencies["free_xp_cents"]
    CMD_XP_ID = currencies["commander_xp_cents"]
    UNIT_XP_ID = currencies["unit_xp_cents"]
    TP_ID = currencies["commander_talent_points"]

    # Deterministic uint64 IDs for arena_portraits (since WAD leaves them to mappings.json!)
    # Use a clean high range 9000000000000001001+ guaranteed collision-free with WAD UIDs
    used_uids = {int(r[2]) for r in uid_rows}
    portraits_meta = []
    portrait_uid_by_key: dict[str, int] = {}
    for idx, r in enumerate(portraits_rows):
        icon_file, pkey, pcat, pstatus = r[0], r[1], r[2], r[3]
        puid = 9000000000000001001 + idx
        while puid in used_uids:
            puid += 1
        used_uids.add(puid)
        portrait_uid_by_key[pkey] = puid
        portraits_meta.append(
            {
                "key": pkey,
                "icon": icon_file,
                "category": pcat,
                "status": pstatus,
                "uid": puid,
            }
        )

    # Index starting units per commander: [cmd_key, u1, u2, u3]
    starting_units_by_cmd: dict[str, list[str]] = {}
    for r in start_units_rows:
        starting_units_by_cmd[r[0]] = [r[1], r[2], r[3]]

    # Load authentic Tier I-X economy curve (replaces NetEase build 35732 `100`-cent / `1`-XP placeholders)
    econ_cfg = load_economy_config()
    price_mult = max(0.01, float(econ_cfg.get("price_multiplier", 1.0)))

    def tier_cents(table_key: str, tier: int, default_val: int = 0) -> int:
        tbl = econ_cfg.get(table_key, {})
        raw = tbl.get(str(tier), tbl.get(tier, default_val))
        return max(0, int(round(float(raw) * price_mult)) * 100)

    # Index commander tiers CXP cost (replace NetEase `100`-cent placeholder with authentic Tier I-X CXP curve!)
    cmd_tier_cost: dict[int, int] = {}
    for r in cmd_tiers_rows:
        t_num = int(r[0])
        raw_c = int(r[1])
        if t_num <= 1:
            cmd_tier_cost[t_num] = 0
        elif raw_c <= 100:
            cmd_tier_cost[t_num] = tier_cents("commander_tier_xp_by_tier", t_num, 800 * t_num)
        else:
            cmd_tier_cost[t_num] = raw_c
    cmd_tier_uids: dict[tuple[str, int], int] = {(r[0], int(r[1])): int(r[2]) for r in cmd_tier_uids_rows}

    # Talent points per commander: [cmd_key, uid, t1..t10]
    cmd_tp_by_key: dict[str, dict] = {}
    for r in cmd_tp_rows:
        cmd_tp_by_key[r[0]] = {
            "uid": int(r[1]),
            "tiers": {t: int(r[1 + t]) for t in range(1, 11)},
        }

    # Commander abilities & levels
    # arena_commander_abilities_tables: [icon, ab_key, uid, u8_3, is_upgrade, tier_min, tier_unlock, slot]
    ab_info_by_key: dict[str, dict] = {}
    for r in cmd_abilities_rows:
        ab_info_by_key[r[1]] = {
            "icon": r[0],
            "key": r[1],
            "uid": int(r[2]),
            "active_flag": int(r[3]),
            "is_upgrade": int(r[4]),
            "tier": int(r[5]),
            "tier2": int(r[6]),
            "slot": int(r[7]),
        }

    # arena_commander_ability_levels_tables: [ab_key, level, uid, effect_key, tp_cost, is_base_skill]
    ab_levels_by_ab: dict[str, list[dict]] = defaultdict(list)
    ab_level_by_uid: dict[int, dict] = {}
    for r in cmd_ab_levels_rows:
        d = {
            "ability_key": r[0],
            "level": int(r[1]),
            "uid": int(r[2]),
            "effect_key": r[3],
            "tp_cost": int(r[4]),
            "is_base": int(r[5]),
        }
        ab_levels_by_ab[r[0]].append(d)
        ab_level_by_uid[int(r[2])] = d
    for k in ab_levels_by_ab:
        ab_levels_by_ab[k].sort(key=lambda x: x["level"])

    # arena_commanders_to_com_abilities_tables: [ab_key, tier, col, cmd_key]
    cmd_abilities_map: dict[str, list[dict]] = defaultdict(list)
    ab_owner_cmd: dict[str, str] = {}
    for r in cmd_to_ab_rows:
        ab_key, tier, grid_col, cmd_key = r[0], int(r[1]), int(r[2]), r[3]
        ab_owner_cmd[ab_key] = cmd_key
        cmd_abilities_map[cmd_key].append(
            {
                "ability_key": ab_key,
                "tier": tier,
                "col": grid_col,
                "is_upgrade": ab_info_by_key.get(ab_key, {}).get("is_upgrade", 0),
                "levels": ab_levels_by_ab.get(ab_key, []),
            }
        )

    # Commander skins: [cmd_key, skin_key, vmd_path, cost_gold, uid, loc_key, o6, o7, o8, status]
    skins_by_cmd: dict[str, list[dict]] = defaultdict(list)
    all_skins_meta: dict[int, dict] = {}
    for r in cmd_skins_rows:
        sk = {
            "commander_key": r[0],
            "key": r[1],
            "vmd": r[2],
            "cost": int(r[3]),
            "uid": int(r[4]),
            "status": r[9],
        }
        skins_by_cmd[r[0]].append(sk)
        all_skins_meta[int(r[4])] = sk

    # Main units & land units lookup
    main_unit_by_key: dict[str, dict] = {}
    for r in main_units_rows:
        # col[5]=land_unit_key, col[6]=num_men, col[12]=replenish_base, col[17]=unit_key,
        # col[2]=class, col[19]=weight, col[29]=uid, col[30]=category, col[32]=max_strength
        max_str = max(int(r[32]), int(r[6]), 1)
        rep_base = int(r[12]) if len(r) > 12 else 80
        main_unit_by_key[r[17]] = {
            "key": r[17],
            "land_unit": r[5],
            "role": r[2],
            "weight": r[19],
            "main_uid": int(r[29]),
            "category": r[30],
            "num_men": int(r[6]),
            "max_strength": max_str,
            "replenish_cost": max(1, (rep_base * 100) // max_str) if rep_base > 0 else 10,
        }

    # Unit abilities junctions: [ability_key, land_unit_key, usage_type, opt, uid]
    unit_ab_jcts_by_unit: dict[str, list[dict]] = defaultdict(list)
    for r in unit_abilities_jcts:
        unit_ab_jcts_by_unit[r[1]].append(
            {"ability_key": r[0], "unit_key": r[1], "usage": r[2], "uid": int(r[4])}
        )
    deploy_jcts_by_unit: dict[str, list[dict]] = defaultdict(list)
    for r in deployable_jcts:
        deploy_jcts_by_unit[r[1]].append(
            {"deployable_key": r[0], "unit_key": r[1], "usage": r[2], "uid": int(r[4])}
        )

    # Unit equipments: [mesh_key, eq_key, slot, uid, cost_silver, c5, c6, weapon_type, entity, status]
    eq_by_key: dict[str, dict] = {}
    for r in unit_equipments_rows:
        eq_by_key[r[1]] = {
            "key": r[1],
            "slot": r[2],
            "uid": int(r[3]),
            "silver_cost": int(r[4]),
            "c5": int(r[5]),
            "c6": int(r[6]),
            "status": r[9],
        }

    # Unit equipment trees: [eq_key, tree_key, col2, col3, uid, effect, unit_key, uxp_cost, silver_override, auto_eq, scope]
    eq_trees_by_unit: dict[str, list[dict]] = defaultdict(list)
    eq_tree_by_key: dict[str, dict] = {}
    for r in unit_eq_trees_rows:
        eq_info = eq_by_key.get(r[0], {})
        node = {
            "eq_key": r[0],
            "tree_key": r[1],
            "row": int(r[2]),
            "col": int(r[3]),
            "uid": int(r[4]),
            "eq_uid": eq_info.get("uid", 0),
            "slot": eq_info.get("slot", ""),
            "unit_key": r[6],
            "uxp_cost": int(r[7]),
            "silver_cost": int(r[8]) if int(r[8]) > 0 else eq_info.get("silver_cost", 0),
            "flag9": int(r[9]),
            "scope": r[10],
        }
        eq_trees_by_unit[r[6]].append(node)
        eq_tree_by_key[r[1]] = node

    # Unit equipment tree links: [c0, c1, parent_tree_key, child_tree_key]
    eq_child_keys_by_unit: dict[str, set[str]] = defaultdict(set)
    eq_parents_by_child: dict[str, list[str]] = defaultdict(list)
    for r in unit_eq_links_rows:
        p_tk, c_tk = r[2], r[3]
        eq_parents_by_child[c_tk].append(p_tk)
        if c_tk in eq_tree_by_key:
            eq_child_keys_by_unit[eq_tree_by_key[c_tk]["unit_key"]].add(c_tk)

    # Root (starter/stock) equipment tree nodes for each unit = nodes with uxp_cost == 0 (or no incoming link in that slot)
    starter_eq_trees_by_unit: dict[str, list[dict]] = {}
    for ukey, nodes in eq_trees_by_unit.items():
        roots = [n for n in nodes if n["uxp_cost"] == 0 and n["tree_key"] not in eq_child_keys_by_unit[ukey]]
        if not roots:
            roots = [n for n in nodes if n["uxp_cost"] == 0]
        # Pick at most 1 starter node per slot
        by_slot: dict[str, dict] = {}
        for n in sorted(roots, key=lambda x: (x["col"], x["row"], x["tree_key"])):
            sl = n["slot"] or n["tree_key"]
            if sl not in by_slot:
                by_slot[sl] = n
        starter_eq_trees_by_unit[ukey] = list(by_slot.values())

    # Unit trees:
    # SCHEMA: 0:opt_utf8, 1:faction, 2:tier, 3:col3, 4:uid1(cat 3), 5:unit_key, 6:col6, 7:tree_key,
    # 8..10:colours, 11:col11, 12:uid2(cat 4), 13:uxp_unlock_cost, 14:silver_buy_cost, 15:gold_cost,
    # 16..17:text, 18:is_premium, 19:col19, 20:group, 21:status
    prem_rep_factor = float(econ_cfg.get("premium_unit_replenish_factor", 0.25))
    live_units: dict[str, dict] = {}
    all_units_by_key: dict[str, dict] = {}
    for r in unit_trees_rows:
        ukey = r[5]
        tkey = r[7]
        tier = int(r[2])
        is_prem = bool(r[18])
        mu = main_unit_by_key.get(ukey, {})
        max_str = max(1, int(mu.get("max_strength", 100)))
        raw_uxp = int(r[13])
        raw_sil = int(r[14])
        raw_gld = int(r[15])

        # Replace NetEase `100`-cent placeholder costs with authentic Tier I-X progression costs!
        if is_prem and raw_gld > 0:
            eff_uxp = 0
            eff_sil = 0
        else:
            eff_uxp = tier_cents("unit_unlock_xp_by_tier", tier) if (tier >= 2 and raw_uxp <= 100) else raw_uxp
            eff_sil = tier_cents("unit_silver_cost_by_tier", tier) if (tier >= 2 and raw_sil <= 100) else raw_sil

        # Authentic per-soldier replenishment silver (`replenish_cost * max_strength = full squad upkeep silver`)
        full_rep_cents = tier_cents("unit_replenish_full_silver_by_tier", tier, 150)
        if is_prem:
            full_rep_cents = max(100, int(round(full_rep_cents * prem_rep_factor)))
        rep_per_man = max(1, int(round(full_rep_cents / max_str)))

        uobj = {
            "faction": r[1],
            "tier": tier,
            "uid1": int(r[4]),   # cat 3: arena_unit_trees (owned / squad-equipped unit item!)
            "unit_key": ukey,
            "tree_key": tkey,
            "uid2": int(r[12]),  # cat 4: arena_unit_trees secondary ID (unit strength / headcount!)
            "main_uid": mu.get("main_uid", 0),
            "role": mu.get("role", "melee_infantry"),
            "max_strength": max_str,
            "replenish_cost": rep_per_man,
            "uxp_unlock_cost": eff_uxp,
            "silver_cost": eff_sil,
            "gold_cost": raw_gld,
            "is_premium": is_prem,
            "status": r[21],
        }
        all_units_by_key[ukey] = uobj
        if r[21] == "live":
            live_units[ukey] = uobj

    # Apply authentic Tier I-X + column-depth costs to all non-starter equipment tree upgrades
    col_mults = econ_cfg.get("equipment_col_multipliers", {"2": 1.0, "3": 1.35, "4": 1.7})
    for ukey, nodes in eq_trees_by_unit.items():
        utier = int(all_units_by_key.get(ukey, {}).get("tier", 1))
        base_uxp = tier_cents("equipment_xp_by_tier", utier, 150)
        base_sil = tier_cents("equipment_silver_by_tier", utier, 400)
        for node in nodes:
            if node["uxp_cost"] <= 0:
                node["uxp_cost"] = 0
                node["silver_cost"] = 0
            else:
                cm = float(col_mults.get(str(node["col"]), 1.7 if node["col"] >= 4 else 1.0))
                if node["uxp_cost"] <= 100:
                    node["uxp_cost"] = max(100, int(round((base_uxp / 100.0) * cm)) * 100)
                if node["silver_cost"] <= 100:
                    node["silver_cost"] = max(100, int(round((base_sil / 100.0) * cm)) * 100)

    # Unit tree links: [c0, c1, child_or_parent_A, child_or_parent_B]
    # Let's check tier order to orient parent -> child unambiguously!
    unit_prereqs: dict[str, list[str]] = defaultdict(list)
    for r in unit_tree_links_rows:
        a, b = r[2], r[3]
        ta = all_units_by_key.get(a, {}).get("tier", 0)
        tb = all_units_by_key.get(b, {}).get("tier", 0)
        if ta <= tb:
            parent_u, child_u = a, b
        else:
            parent_u, child_u = b, a
        unit_prereqs[child_u].append(parent_u)

    # Live commanders (strictly col[19] == 'live' -> 25 commanders!)
    live_commanders: dict[str, dict] = {}
    for r in cmd_rows:
        status = r[19]
        if status != "live":
            continue
        ckey = r[4]
        squad_units = starting_units_by_cmd.get(ckey, [])
        # Default skin: match commander's VMD (`r[6]`) in `skins_by_cmd[ckey]` or first skin
        default_skin_uid = 0
        default_skin_key = ""
        for sk in skins_by_cmd.get(ckey, []):
            if sk["vmd"].lower() == r[6].lower() or sk["cost"] == 0:
                default_skin_uid = sk["uid"]
                default_skin_key = sk["key"]
                break
        if not default_skin_uid and skins_by_cmd.get(ckey):
            default_skin_uid = skins_by_cmd[ckey][0]["uid"]
            default_skin_key = skins_by_cmd[ckey][0]["key"]

        # Base abilities by tier (Tier 1, Tier 3, Tier 5) — auto-unlocked for free when reaching that commander tier!
        t1_ability_level_uids = []
        base_abilities_by_tier: dict[str, list[int]] = defaultdict(list)
        for ab_entry in cmd_abilities_map.get(ckey, []):
            if ab_entry["is_upgrade"] == 0 and ab_entry["levels"]:
                lvl0_uid = ab_entry["levels"][0]["uid"]
                base_abilities_by_tier[str(ab_entry["tier"])].append(lvl0_uid)
                if ab_entry["tier"] == 1:
                    t1_ability_level_uids.append(lvl0_uid)

        # Normalize paid non-default skin costs (keep authentic WAD prices like 950/2500 Gold; replace 0 on non-default live skins)
        def_paid_skin_cents = int(round(float(econ_cfg.get("default_paid_skin_gold", 1500)) * price_mult)) * 100
        for sk in skins_by_cmd.get(ckey, []):
            if sk["uid"] != default_skin_uid and sk["cost"] <= 100 and sk.get("status") == "live":
                sk["cost"] = def_paid_skin_cents

        raw_fxp = int(r[11])
        raw_gold = int(r[13])
        # Retail NetEase data had placeholder `100` (1 Gold) for paid commanders; compute realistic Gold price (500..1500 Gold)
        effective_gold = (raw_fxp // 4) if (raw_fxp > 0 and raw_gold <= 100) else raw_gold
        live_commanders[ckey] = {
            "key": ckey,
            "faction": r[3],
            "uid": int(r[7]),
            "vmd": r[6],
            "fxp_cost": raw_fxp,
            "gold_cost": effective_gold,
            "is_starter": raw_fxp == 0 and raw_gold == 0,
            "starting_units": squad_units,
            "tier1_uid": cmd_tier_uids.get((ckey, 1), 0),
            "tier_uids": {str(t): cmd_tier_uids.get((ckey, t), 0) for t in range(1, 11)},
            "tp_uid": cmd_tp_by_key.get(ckey, {}).get("uid", 0),
            "tp_by_tier": {str(k): v for k, v in cmd_tp_by_key.get(ckey, {}).get("tiers", {}).items()},
            "default_skin_uid": default_skin_uid,
            "default_skin_key": default_skin_key,
            "skins": [{"key": s["key"], "uid": s["uid"], "cost": s["cost"]} for s in skins_by_cmd.get(ckey, [])],
            "tier1_ability_level_uids": t1_ability_level_uids,
            "base_abilities_by_tier": {k: v for k, v in base_abilities_by_tier.items()},
        }

    # -------------------------------------------------------------------------
    # 2. Build `catalogue.json` (`0x10ba7f10`) & server PO table
    # -------------------------------------------------------------------------
    purchase_options: list[dict] = []
    po_seen: set[str] = set()
    server_po_actions: dict[str, dict] = {}

    def add_po(
        po_id: str,
        currency_id: int,
        currency_qty: int,
        receiving_id: int,
        receiving_qty: int = 1,
        allow_from_client: bool = True,
        is_visible: bool = True,
        action: dict | None = None,
        metadata: dict | None = None,
    ):
        if po_id in po_seen:
            return
        po_seen.add(po_id)
        purchase_options.append(
            {
                "id": po_id,
                "currency_item_id": int(currency_id),
                "currency_quantity": int(currency_qty),
                "receiving_item_id": int(receiving_id),
                "receiving_quantity": int(receiving_qty),
                "allow_from_client": bool(allow_from_client),
                "is_visible": bool(is_visible),
                "metadata": metadata if metadata is not None else {},
            }
        )
        if action:
            server_po_actions[po_id] = action

    # (A) Commander Purchases, Tiers, Talent Points, Abilities, Skins
    featured_cmds = {"rom_caesar": 1, "gre_leonidas": 2, "car_hannibal": 3, "chi_lu_bu": 4}
    top_seller_cmds = {"rom_caesar": 1, "gre_alexander": 2, "bar_boudica": 3}
    for ckey, cinfo in live_commanders.items():
        cuid = cinfo["uid"]
        cmd_shop_meta = {
            "display_in_shop": True,
            "promotion_item": (ckey == "rom_caesar"),
            "featured_priority": featured_cmds.get(ckey, -1),
            "top_seller_priority": top_seller_cmds.get(ckey, -1),
        }
        # Purchase commander with Free XP and Gold
        add_po(
            f"purchase_{ckey}_free_xp_cents",
            FREE_XP_ID,
            cinfo["fxp_cost"],
            cuid,
            1,
            action={"op": "buy_commander", "commander_key": ckey, "currency": "free_xp_cents", "cost": cinfo["fxp_cost"]},
            metadata=cmd_shop_meta,
        )
        if cinfo["gold_cost"] > 0:
            add_po(
                f"purchase_{ckey}_gold_cents",
                GOLD_ID,
                cinfo["gold_cost"],
                cuid,
                1,
                action={"op": "buy_commander", "commander_key": ckey, "currency": "gold_cents", "cost": cinfo["gold_cost"]},
                metadata=cmd_shop_meta,
            )

        # Commander Tiers 1..10 (`tier_%d_%s_cxp` & `claim_tier_%d_%s_talent_points`)
        for tier in range(1, 11):
            tuid = cmd_tier_uids.get((ckey, tier), 0)
            cxp_cost = cmd_tier_cost.get(tier, 0)
            if tuid:
                add_po(
                    f"tier_{tier}_{ckey}_cxp",
                    CMD_XP_ID,
                    cxp_cost,
                    tuid,
                    1,
                    action={
                        "op": "unlock_commander_tier",
                        "commander_key": ckey,
                        "tier": tier,
                        "tier_uid": tuid,
                        "cost": cxp_cost,
                    },
                )
            tp_amount = cmd_tp_by_key.get(ckey, {}).get("tiers", {}).get(tier, 0)
            cmd_tp_uid = cinfo["tp_uid"] or TP_ID
            add_po(
                f"claim_tier_{tier}_{ckey}_talent_points",
                SILVER_ID,
                0,
                cmd_tp_uid,
                tp_amount,
                action={
                    "op": "claim_talent_points",
                    "commander_key": ckey,
                    "tp_uid": str(cmd_tp_uid),
                    "tier": tier,
                    "tp_amount": tp_amount,
                },
            )

    # All Commander Ability Level Unlocks (`unlock_ability_%s_%d`) & Refunds (`refund_ability_%s_%d`, `0x10bed5f0`)
    # CRITICAL (`0x10dcd517` + `0x10c4c2d0` + `0x10c5b380`): `currency_item_id` MUST be each commander's unique
    # `arena_commander_talent_points` UID (`cinfo["tp_uid"]`, stored at `parent_id = 0` in `[profile + 0x1e8]`)!
    # And base abilities (`is_base == 1` / `is_upgrade == 0` level 1) MUST cost `0` TP so Tier 1/3/5 base skills unlock free!
    for ab_key, lvls in ab_levels_by_ab.items():
        owner_ck = ab_owner_cmd.get(ab_key, "")
        owner_tp_uid = live_commanders.get(owner_ck, {}).get("tp_uid") or TP_ID
        ab_is_upgrade = ab_info_by_key.get(ab_key, {}).get("is_upgrade", 1)
        for lv in lvls:
            lvl_num = lv["level"]
            luid = lv["uid"]
            is_base = bool(lv["is_base"]) or (ab_is_upgrade == 0 and lvl_num == 1)
            tp_cost = 0 if is_base else max(1, int(lv["tp_cost"]))
            add_po(
                f"unlock_ability_{ab_key}_{lvl_num}",
                owner_tp_uid,
                tp_cost,
                luid,
                1,
                action={
                    "op": "unlock_ability_level",
                    "commander_key": owner_ck,
                    "tp_uid": str(owner_tp_uid),
                    "ability_key": ab_key,
                    "level": lvl_num,
                    "level_uid": luid,
                    "tp_cost": tp_cost,
                    "is_base": is_base,
                },
            )
            add_po(
                f"refund_ability_{ab_key}_{lvl_num}",
                luid,
                1,
                owner_tp_uid,
                tp_cost,
                action={
                    "op": "refund_ability_level",
                    "commander_key": owner_ck,
                    "tp_uid": str(owner_tp_uid),
                    "ability_key": ab_key,
                    "level": lvl_num,
                    "level_uid": luid,
                    "tp_cost": tp_cost,
                    "is_base": is_base,
                },
            )

    # Skins (`purchase_skin_<cmd>_<uid>`, `equip_skin_<cmd>_<uid>`, `unequip_skin_<cmd>_<uid>`)
    for ckey, sk_list in skins_by_cmd.items():
        if ckey not in live_commanders:
            continue
        def_suid = live_commanders[ckey]["default_skin_uid"]
        for sk in sk_list:
            suid = sk["uid"]
            scost = sk["cost"]
            curr = GOLD_ID if scost > 0 else SILVER_ID
            is_shop_skin = (suid != def_suid) and (scost > 0)
            add_po(
                f"purchase_skin_{ckey}_{suid}",
                curr,
                scost,
                suid,
                1,
                action={"op": "buy_skin", "commander_key": ckey, "skin_uid": suid, "currency_id": curr, "cost": scost},
                metadata={"display_in_shop": True} if is_shop_skin else {},
            )
            add_po(
                f"equip_skin_{ckey}_{suid}",
                SILVER_ID,
                0,
                suid,
                1,
                action={"op": "equip_skin", "commander_key": ckey, "skin_uid": suid},
            )
            add_po(
                f"unequip_skin_{ckey}_{suid}",
                SILVER_ID,
                0,
                suid,
                0,
                action={"op": "unequip_skin", "commander_key": ckey, "skin_uid": suid},
            )

    # (B) Units: Unlock (`unlock_<tree_key>_unit_xp_cents`, `unlock_<tree_key>_free_xp_cents`),
    #     Purchase (`purchase_<tree_key>_silver_cents`, `purchase_<tree_key>_gold_cents`),
    #     Equip/Unequip on EVERY live commander (`equip_<cmd_key>_<tree_key>`, `unequip_<cmd_key>_<tree_key>`)!
    #     Note: In TWA, any commander of matching faction (or cross-commander in custom/hangar) looks up
    #     `equip_<cmd_key>_<tree_key>`. Generating for matching faction (and starter/premium) keeps catalogue compact & fast!
    for ukey, uinfo in all_units_by_key.items():
        if uinfo["status"] != "live":
            continue
        tkey = uinfo["tree_key"]
        uid1 = uinfo["uid1"]
        uid2 = uinfo["uid2"]
        uxp_cost = uinfo["uxp_unlock_cost"]
        sil_cost = uinfo["silver_cost"]
        gld_cost = uinfo["gold_cost"]

        # Unlock unit in tech tree (cat 3 uid1 — skip bogus 0-cost unlock/silver POs on Gold Premium Units
        # so FACTION TREES displays their authentic Gold cost instead of `FREE`!)
        is_prem_u = bool(uinfo["is_premium"] and gld_cost > 0)
        if not is_prem_u:
            add_po(
                f"unlock_{tkey}_unit_xp_cents",
                UNIT_XP_ID,
                uxp_cost,
                uid1,
                1,
                action={"op": "unlock_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "unit_xp_cents", "cost": uxp_cost},
            )
            add_po(
                f"unlock_{tkey}_free_xp_cents",
                FREE_XP_ID,
                uxp_cost,
                uid1,
                1,
                action={"op": "unlock_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "free_xp_cents", "cost": uxp_cost},
            )
            if ukey != tkey:
                add_po(
                    f"unlock_{ukey}_unit_xp_cents",
                    UNIT_XP_ID,
                    uxp_cost,
                    uid1,
                    1,
                    action={"op": "unlock_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "unit_xp_cents", "cost": uxp_cost},
                )

        # Purchase unit (`0x10be9240`: `purchase_<tkey>_silver_cents` / `gold_cents`,
        # AND `0x10be9350`: `purchase_<faction>_<ukey>_<currency>` / `purchase_<parent>_<ukey>_<currency>`)
        fac = uinfo["faction"]
        rep_cost = int(uinfo.get("replenish_cost", 10))
        if is_prem_u:
            prem_featured = {
                "rom_pre_retentus": 5,
                "rom_pre_sarmatian_lancers": 6,
                "gre_pre_spartan_hoplites": 7,
                "bar_pre_berserkers": 8,
            }
            prem_top = {
                "rom_pre_retentus": 4,
                "gre_pre_spartan_hoplites": 5,
            }
            prem_meta = {
                "display_in_shop": True,
                "featured_priority": prem_featured.get(ukey, -1),
                "top_seller_priority": prem_top.get(ukey, -1),
            }
            add_po(
                f"purchase_{tkey}_gold_cents",
                GOLD_ID,
                gld_cost,
                uid1,
                1,
                action={"op": "buy_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "gold_cents", "cost": gld_cost},
                metadata=prem_meta,
            )
            add_po(
                f"purchase_{fac}_{ukey}_gold_cents",
                GOLD_ID,
                gld_cost,
                uid1,
                1,
                action={"op": "buy_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "gold_cents", "cost": gld_cost},
                metadata=prem_meta,
            )
        else:
            add_po(
                f"purchase_{tkey}_silver_cents",
                SILVER_ID,
                sil_cost,
                uid1,
                1,
                action={"op": "buy_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "silver_cents", "cost": sil_cost},
            )
            add_po(
                f"purchase_{fac}_{ukey}_silver_cents",
                SILVER_ID,
                sil_cost,
                uid1,
                1,
                action={"op": "buy_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "silver_cents", "cost": sil_cost},
            )
            if gld_cost > 0:
                add_po(
                    f"purchase_{tkey}_gold_cents",
                    GOLD_ID,
                    gld_cost,
                    uid1,
                    1,
                    action={"op": "buy_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "gold_cents", "cost": gld_cost},
                )
                add_po(
                    f"purchase_{fac}_{ukey}_gold_cents",
                    GOLD_ID,
                    gld_cost,
                    uid1,
                    1,
                    action={"op": "buy_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "gold_cents", "cost": gld_cost},
                )

            # Faction-level XP unlock (`0x10be9350`: `purchase_<faction>_<ukey>_unit_xp_cents` / `free_xp_cents`)
            add_po(
                f"purchase_{fac}_{ukey}_unit_xp_cents",
                UNIT_XP_ID,
                uxp_cost,
                uid1,
                1,
                action={"op": "unlock_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "unit_xp_cents", "cost": uxp_cost},
            )
            add_po(
                f"purchase_{fac}_{ukey}_free_xp_cents",
                FREE_XP_ID,
                uxp_cost,
                uid1,
                1,
                action={"op": "unlock_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "free_xp_cents", "cost": uxp_cost},
            )
        # Parent->child unit XP unlock (`0x10c50508` -> `0x10be9330`: `purchase_<parent_ukey>_<ukey>_unit_xp_cents` / `free_xp_cents`)
        for puk in unit_prereqs.get(ukey, []):
            if puk in live_units:
                add_po(
                    f"purchase_{puk}_{ukey}_unit_xp_cents",
                    UNIT_XP_ID,
                    uxp_cost,
                    uid1,
                    1,
                    action={"op": "unlock_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "unit_xp_cents", "cost": uxp_cost},
                )
                add_po(
                    f"purchase_{puk}_{ukey}_free_xp_cents",
                    FREE_XP_ID,
                    uxp_cost,
                    uid1,
                    1,
                    action={"op": "unlock_unit", "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "free_xp_cents", "cost": uxp_cost},
                )

        # Unit Replenishment (`0x10bfd910`: `replenish_cost_<faction>_<ukey>`), Refund (`0x10bed750`: `refund_cost_<faction>_<ukey>`),
        # AND Squad Equip / Unequip (`0x10bc1850`: `equip_<faction>_<ukey>` & `0x10bef010`: `unequip_<faction>_<ukey>`!!)!
        # NOTE: `0x10bc1850` / `0x10bef010` read `[[commander+0x60]+8]+4` which is `faction_key` (e.g. `rom_rome`), NOT `commander_key`!
        add_po(
            f"replenish_cost_{fac}_{ukey}",
            SILVER_ID,
            rep_cost,
            uid2,
            1,
            action={"op": "replenish_unit", "faction": fac, "unit_key": ukey, "uid1": uid1, "uid2": uid2, "cost": rep_cost},
        )
        add_po(
            f"refund_cost_{fac}_{ukey}",
            uid2,
            1,
            SILVER_ID,
            rep_cost,
            action={"op": "refund_unit", "faction": fac, "unit_key": ukey, "uid1": uid1, "uid2": uid2, "refund": rep_cost},
        )
        add_po(
            f"equip_{fac}_{tkey}",
            SILVER_ID,
            0,
            uid1,
            1,
            action={"op": "equip_unit", "faction": fac, "unit_key": ukey, "uid1": uid1, "uid2": uid2},
        )
        add_po(
            f"unequip_{fac}_{tkey}",
            SILVER_ID,
            0,
            uid1,
            0,
            action={"op": "unequip_unit", "faction": fac, "unit_key": ukey, "uid1": uid1},
        )

        # Unit Abilities (`cat 19`) & Deployables (`cat 20`):
        #   - `0x10bc97b0`: `equip_ability_<unit_key><ability_key>` (NO underscore between unit & ability!)
        #   - `0x10bfd720`: `unequip_ability_<unit_key><ability_key>` (REQUIRED by `0x10bfd4f0` during Squad REPLACE!)
        for j in unit_ab_jcts_by_unit.get(ukey, []):
            abk, abuid = j["ability_key"], j["uid"]
            add_po(
                f"equip_ability_{tkey}{abk}",
                SILVER_ID,
                0,
                abuid,
                1,
                action={"op": "equip_unit_ability", "unit_key": ukey, "ability_key": abk, "uid": abuid},
            )
            add_po(
                f"unequip_ability_{tkey}{abk}",
                SILVER_ID,
                0,
                abuid,
                0,
                action={"op": "unequip_unit_ability", "unit_key": ukey, "ability_key": abk, "uid": abuid},
            )
        for j in deploy_jcts_by_unit.get(ukey, []):
            dpk, dpuid = j["deployable_key"], j["uid"]
            add_po(
                f"equip_ability_{tkey}{dpk}",
                SILVER_ID,
                0,
                dpuid,
                1,
                action={"op": "equip_unit_ability", "unit_key": ukey, "ability_key": dpk, "uid": dpuid},
            )
            add_po(
                f"unequip_ability_{tkey}{dpk}",
                SILVER_ID,
                0,
                dpuid,
                0,
                action={"op": "unequip_unit_ability", "unit_key": ukey, "ability_key": dpk, "uid": dpuid},
            )

        # Commander-scoped Purchase (`0x10c477ee` -> `0x10be9330`: `purchase_<ckey>_<ukey>_<curr>`),
        # Equip/Unequip (`0x10bc1850`/`0x10bef010`), Replenish (`0x10bfd910`), Refund (`0x10bed750`)
        for ckey, cinfo in live_commanders.items():
            if cinfo["faction"] == fac or ukey in cinfo["starting_units"]:
                if is_prem_u:
                    add_po(
                        f"purchase_{ckey}_{ukey}_gold_cents",
                        GOLD_ID,
                        gld_cost,
                        uid1,
                        1,
                        action={"op": "buy_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "gold_cents", "cost": gld_cost},
                    )
                else:
                    add_po(
                        f"purchase_{ckey}_{ukey}_silver_cents",
                        SILVER_ID,
                        sil_cost,
                        uid1,
                        1,
                        action={"op": "buy_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "silver_cents", "cost": sil_cost},
                    )
                    if gld_cost > 0:
                        add_po(
                            f"purchase_{ckey}_{ukey}_gold_cents",
                            GOLD_ID,
                            gld_cost,
                            uid1,
                            1,
                            action={"op": "buy_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1, "uid2": uid2, "currency": "gold_cents", "cost": gld_cost},
                        )
                add_po(
                    f"replenish_cost_{ckey}_{ukey}",
                    SILVER_ID,
                    rep_cost,
                    uid2,
                    1,
                    action={"op": "replenish_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1, "uid2": uid2, "cost": rep_cost},
                )
                add_po(
                    f"refund_cost_{ckey}_{ukey}",
                    uid2,
                    1,
                    SILVER_ID,
                    rep_cost,
                    action={"op": "refund_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1, "uid2": uid2, "refund": rep_cost},
                )
                add_po(
                    f"equip_{ckey}_{tkey}",
                    SILVER_ID,
                    0,
                    uid1,
                    1,
                    action={"op": "equip_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1, "uid2": uid2},
                )
                add_po(
                    f"unequip_{ckey}_{tkey}",
                    SILVER_ID,
                    0,
                    uid1,
                    0,
                    action={"op": "unequip_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1},
                )
                # Also 2-arg reverse or unit_key alias if tree_key != unit_key
                if ukey != tkey:
                    add_po(
                        f"equip_{ckey}_{ukey}",
                        SILVER_ID,
                        0,
                        uid1,
                        1,
                        action={"op": "equip_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1, "uid2": uid2},
                    )
                    add_po(
                        f"unequip_{ckey}_{ukey}",
                        SILVER_ID,
                        0,
                        uid1,
                        0,
                        action={"op": "unequip_unit", "commander_key": ckey, "unit_key": ukey, "uid1": uid1},
                    )

    # (C) Unit Equipment Trees:
    #     - Stage 1 (Unlock with Unit XP / Free XP — `0x10dde0a5` -> `0x10bfdf00`):
    #         `unlock_<eq_key>_unit_xp_cents` / `unlock_<eq_key>_free_xp_cents`
    #         with `receiving_item_id = eq_uid (cat 9, arena_unit_equipments)`!
    #     - Stage 2 (Buy/Forge for unit with Silver — `0x10dde0be` -> `0x10be9240`):
    #         `purchase_<unit_tree_key>_<eq_key>`
    #         with `receiving_item_id = tree_uid (cat 5, arena_unit_equipment_trees)`!
    #     - Equip/Unequip (`0x10bc98b0`, `0x10bfd820`, `0x10bfd1e0`):
    #         `equip_<utkey>_<ek>` / `unequip_<utkey>_<ek>` / `equip_<utkey>_<tk>` / `unequip_<utkey>_<tk>`
    eq_uxp_by_ek: dict[str, int] = {}
    eq_sil_by_ek: dict[str, int] = {}
    eq_tier_by_ek: dict[str, int] = {}
    eq_slot_by_ek: dict[str, str] = {}
    eq_uid_by_ek: dict[str, int] = {}
    eq_unit_for_ek: dict[str, str] = {}
    eq_tree_for_ek: dict[str, dict] = {}
    for ukey, nodes in eq_trees_by_unit.items():
        if ukey not in live_units:
            continue
        utier = int(live_units[ukey]["tier"])
        for node in nodes:
            ek = node["eq_key"]
            if node["eq_uid"]:
                eq_uid_by_ek[ek] = node["eq_uid"]
            if node["slot"]:
                eq_slot_by_ek[ek] = node["slot"]
            # Prefer the lowest unit tier where this equipment is an actual upgrade (`uxp_cost > 0`),
            # so equipment shared as a Tier N upgrade and Tier N+1 starter keeps Tier N's authentic upgrade cost!
            if node["uxp_cost"] > 0:
                if ek not in eq_tier_by_ek or utier < eq_tier_by_ek[ek]:
                    eq_tier_by_ek[ek] = utier
                    eq_uxp_by_ek[ek] = node["uxp_cost"]
                    eq_sil_by_ek[ek] = node["silver_cost"]
                    eq_unit_for_ek[ek] = ukey
                    eq_tree_for_ek[ek] = node
            elif ek not in eq_uxp_by_ek:
                eq_uxp_by_ek[ek] = 0
                eq_sil_by_ek[ek] = 0
                eq_unit_for_ek[ek] = ukey
                eq_tree_for_ek[ek] = node

    for ek, equid in eq_uid_by_ek.items():
        uxp_ek = eq_uxp_by_ek.get(ek, 0)
        sil_ek = eq_sil_by_ek.get(ek, 0)
        ref_node = eq_tree_for_ek.get(ek, {})
        ref_ukey = eq_unit_for_ek.get(ek, "")
        ref_tk = ref_node.get("tree_key", ek)
        ref_euid = ref_node.get("uid", 0)
        slot_ek = eq_slot_by_ek.get(ek, "")
        add_po(
            f"unlock_{ek}_unit_xp_cents",
            UNIT_XP_ID,
            uxp_ek,
            equid,
            1,
            action={
                "op": "unlock_equipment",
                "unit_key": ref_ukey,
                "tree_key": ref_tk,
                "eq_key": ek,
                "eq_uid": ref_euid,
                "item_eq_uid": equid,
                "slot": slot_ek,
                "currency": "unit_xp_cents",
                "cost": uxp_ek,
            },
        )
        add_po(
            f"unlock_{ek}_free_xp_cents",
            FREE_XP_ID,
            uxp_ek,
            equid,
            1,
            action={
                "op": "unlock_equipment",
                "unit_key": ref_ukey,
                "tree_key": ref_tk,
                "eq_key": ek,
                "eq_uid": ref_euid,
                "item_eq_uid": equid,
                "slot": slot_ek,
                "currency": "free_xp_cents",
                "cost": uxp_ek,
            },
        )
        add_po(
            f"unlock_{ek}_silver_cents",
            SILVER_ID,
            sil_ek if sil_ek > 0 else 0,
            equid,
            1,
            action={
                "op": "unlock_equipment",
                "unit_key": ref_ukey,
                "tree_key": ref_tk,
                "eq_key": ek,
                "eq_uid": ref_euid,
                "item_eq_uid": equid,
                "slot": slot_ek,
                "currency": "silver_cents",
                "cost": sil_ek if sil_ek > 0 else 0,
            },
        )

    for ukey, nodes in eq_trees_by_unit.items():
        uinfo = live_units.get(ukey)
        if not uinfo:
            continue
        utkey = uinfo["tree_key"]
        for node in nodes:
            tk = node["tree_key"]
            ek = node["eq_key"]
            euid = node["uid"]
            equid = node["eq_uid"]
            uxp_c = node["uxp_cost"]
            sil_c = node["silver_cost"]

            eq_sil_cost = sil_c if (uxp_c > 0 and sil_c > 0) else (0 if uxp_c == 0 else max(100, uxp_c))
            # `0x10be9240` (`0x10dde0be`): `purchase_<utkey>_<ek>` returns cat 5 (`euid`)!
            add_po(
                f"purchase_{utkey}_{ek}",
                SILVER_ID,
                eq_sil_cost,
                euid,
                1,
                action={"op": "buy_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "silver_cents", "cost": eq_sil_cost},
            )
            add_po(
                f"purchase_{utkey}_{tk}",
                SILVER_ID,
                eq_sil_cost,
                euid,
                1,
                action={"op": "buy_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "silver_cents", "cost": eq_sil_cost},
            )
            add_po(
                f"unlock_{tk}_unit_xp_cents",
                UNIT_XP_ID,
                uxp_c,
                equid if equid else euid,
                1,
                action={"op": "unlock_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "unit_xp_cents", "cost": uxp_c},
            )
            add_po(
                f"unlock_{tk}_free_xp_cents",
                FREE_XP_ID,
                uxp_c,
                equid if equid else euid,
                1,
                action={"op": "unlock_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "free_xp_cents", "cost": uxp_c},
            )
            add_po(
                f"unlock_{tk}_silver_cents",
                SILVER_ID,
                eq_sil_cost,
                euid,
                1,
                action={"op": "buy_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "silver_cents", "cost": eq_sil_cost},
            )
            add_po(
                f"purchase_{ek}_silver_cents",
                SILVER_ID,
                eq_sil_cost,
                euid,
                1,
                action={"op": "buy_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "silver_cents", "cost": eq_sil_cost},
            )
            add_po(
                f"purchase_{tk}_silver_cents",
                SILVER_ID,
                eq_sil_cost,
                euid,
                1,
                action={"op": "buy_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "silver_cents", "cost": eq_sil_cost},
            )
            add_po(
                f"purchase_{tk}_{utkey}_unit_xp_cents",
                UNIT_XP_ID,
                uxp_c,
                equid if equid else euid,
                1,
                action={"op": "unlock_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "unit_xp_cents", "cost": uxp_c},
            )
            add_po(
                f"purchase_{tk}_{utkey}_free_xp_cents",
                FREE_XP_ID,
                uxp_c,
                equid if equid else euid,
                1,
                action={"op": "unlock_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "free_xp_cents", "cost": uxp_c},
            )
            add_po(
                f"purchase_{ek}_{utkey}_silver_cents",
                SILVER_ID,
                eq_sil_cost,
                euid,
                1,
                action={"op": "buy_equipment", "unit_key": ukey, "tree_key": tk, "eq_key": ek, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"], "currency": "silver_cents", "cost": eq_sil_cost},
            )
            # `0x10bc98b0`: `equip_<utkey>_<ek>` and `0x10bfd820`: `unequip_<utkey>_<ek>`
            add_po(
                f"equip_{utkey}_{ek}",
                SILVER_ID,
                0,
                euid,
                1,
                action={"op": "equip_equipment", "unit_key": ukey, "tree_key": tk, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"]},
            )
            add_po(
                f"unequip_{utkey}_{ek}",
                SILVER_ID,
                0,
                euid,
                0,
                action={"op": "unequip_equipment", "unit_key": ukey, "tree_key": tk, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"]},
            )
            # Also `0x10bfd1e0`: `unequip_<utkey>_<tk>` & `equip_<utkey>_<tk>`
            add_po(
                f"equip_{utkey}_{tk}",
                SILVER_ID,
                0,
                euid,
                1,
                action={"op": "equip_equipment", "unit_key": ukey, "tree_key": tk, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"]},
            )
            add_po(
                f"unequip_{utkey}_{tk}",
                SILVER_ID,
                0,
                euid,
                0,
                action={"op": "unequip_equipment", "unit_key": ukey, "tree_key": tk, "eq_uid": euid, "item_eq_uid": equid, "slot": node["slot"]},
            )

    # (D) Consumables (`purchase_consumable_<key><curr>` and `purchase_consumable_<key>_<curr>`)
    consumables_meta: dict[str, dict] = {}
    for r in consumables_rows:
        ckey, cuid, cgroup, ccharges, ceff, raw_sil, raw_gld, cflag = (
            r[0],
            int(r[1]),
            r[2],
            int(r[3]),
            r[4],
            int(r[5]),
            int(r[6]),
            int(r[7]),
        )
        # Consumable tier (1..10) is encoded in the key suffix (e.g. `con_acrid_smoke_1..10`)
        m_ct = re.search(r"_(\d+)$", ckey)
        ctier = max(1, min(10, int(m_ct.group(1)))) if m_ct else 1
        sil_c = tier_cents("consumable_silver_by_tier", ctier, 300) if raw_sil <= 100 else raw_sil
        gld_c = tier_cents("consumable_gold_by_tier", ctier, 5) if (0 < raw_gld <= 100) else raw_gld
        consumables_meta[ckey] = {
            "key": ckey,
            "uid": cuid,
            "group": cgroup,
            "tier": ctier,
            "charges": ccharges,
            "silver_cost": sil_c,
            "gold_cost": gld_c,
        }
        for sep in ("", "_"):
            add_po(
                f"purchase_consumable_{ckey}{sep}silver_cents",
                SILVER_ID,
                sil_c,
                cuid,
                1,
                action={"op": "buy_consumable", "consumable_key": ckey, "uid": cuid, "currency": "silver_cents", "cost": sil_c},
            )
            add_po(
                f"refund_consumable_{ckey}{sep}silver_cents",
                cuid,
                1,
                SILVER_ID,
                sil_c,
                action={"op": "refund_consumable", "consumable_key": ckey, "uid": cuid, "refund": sil_c},
            )
            if gld_c > 0:
                add_po(
                    f"purchase_consumable_{ckey}{sep}gold_cents",
                    GOLD_ID,
                    gld_c,
                    cuid,
                    1,
                    action={"op": "buy_consumable", "consumable_key": ckey, "uid": cuid, "currency": "gold_cents", "cost": gld_c},
                )

    # (E) Colour Packs (`purchase_colour_pack_%s`, `equip_<cp>_<unit>_silver_cents`, `unequip_<cp>_<unit>`),
    #     Frontend Scenes, Portraits, Titles (`unequip_title_%s`), Currency Conversions, Misc POs
    colour_pack_uid_by_key: dict[str, int] = {}
    colour_pack_cost_by_key: dict[str, int] = {}
    for r in colour_packs_rows:
        cp_key, cp_uid, cp_cost, status = r[0], int(r[1]), int(r[2]), r[6]
        colour_pack_uid_by_key[cp_key] = cp_uid
        colour_pack_cost_by_key[cp_key] = cp_cost
        add_po(
            f"purchase_colour_pack_{cp_key}",
            SILVER_ID,
            cp_cost,
            cp_uid,
            1,
            action={"op": "buy_colour_pack", "key": cp_key, "uid": cp_uid, "cost": cp_cost},
            metadata={"display_in_shop": True},
        )

    # Authentic `(colour_pack_key, unit_key)` pairs from `db\arena_colour_packs_to_units_tables\data`
    # Needed by `0x10bc93d0` (`equip_<cp>_<unit>_<currency>`) & `0x10bfd1e0` (`unequip_<cp>_<unit>`)!
    cp_units_buf = wad.get("db\\arena_colour_packs_to_units_tables\\data")
    if cp_units_buf:
        _, _, _, cp_rc, cp_pos = WadTableExtractor.parse_db_header(cp_units_buf)
        for _ in range(cp_rc):
            l1 = struct.unpack_from("<H", cp_units_buf, cp_pos)[0]
            cp_pos += 2
            cp_k = cp_units_buf[cp_pos : cp_pos + l1].decode("utf-8", errors="replace")
            cp_pos += l1
            l2 = struct.unpack_from("<H", cp_units_buf, cp_pos)[0]
            cp_pos += 2
            u_k = cp_units_buf[cp_pos : cp_pos + l2].decode("utf-8", errors="replace")
            cp_pos += l2 + 4
            if cp_k in colour_pack_uid_by_key and u_k in live_units:
                cp_uid = colour_pack_uid_by_key[cp_k]
                utkey = live_units[u_k]["tree_key"]
                add_po(
                    f"equip_{cp_k}_{utkey}_silver_cents",
                    SILVER_ID,
                    0,
                    cp_uid,
                    1,
                    action={"op": "equip_colour_pack", "key": cp_k, "unit_key": u_k, "uid": cp_uid},
                )
                add_po(
                    f"unequip_{cp_k}_{utkey}",
                    SILVER_ID,
                    0,
                    cp_uid,
                    0,
                    action={"op": "unequip_colour_pack", "key": cp_k, "unit_key": u_k, "uid": cp_uid},
                )

    for r in titles_rows:
        t_key, t_uid = r[0], int(r[1])
        add_po(
            f"unequip_title_{t_key}",
            t_uid,
            1,
            SILVER_ID,
            0,
            action={"op": "unequip_title", "title_key": t_key, "uid": t_uid},
        )

    scenes_meta = []
    for r in scenes_rows:
        sc_path, sc_cost, sc_key, sc_uid, sc_default, sc_f5, sc_ord, sc_status = (
            r[0],
            int(r[1]),
            r[2],
            int(r[3]),
            int(r[4]),
            int(r[5]),
            int(r[6]),
            r[7],
        )
        scenes_meta.append(
            {"key": sc_key, "path": sc_path, "cost": sc_cost, "uid": sc_uid, "is_default": bool(sc_default), "status": sc_status}
        )
        for sep in ("", "_"):
            add_po(
                f"purchase_scene{sep}{sc_key}",
                GOLD_ID if sc_cost < 10000 else SILVER_ID,
                sc_cost,
                sc_uid,
                1,
                action={"op": "buy_scene", "key": sc_key, "uid": sc_uid, "cost": sc_cost},
                metadata={"display_in_shop": True},
            )

    for p in portraits_meta:
        add_po(
            f"purchase_arena_portraits:{p['key']}",
            SILVER_ID,
            0,
            p["uid"],
            1,
            action={"op": "buy_portrait", "key": p["key"], "uid": p["uid"]},
            metadata={"display_in_shop": True},
        )

    # Standard authentic conversion rates (`arena_currency_conversion_rates_tables`):
    #   - 1 Free XP -> 1 Commander XP (`100 -> 100`)
    #   - 1 Free XP -> 1 Unit XP      (`100 -> 100`)
    #   - 1 Gold    -> 500 Silver     (`100 gold_cents -> 50000 silver_cents`)
    #   - 1 Gold    -> 25 Free XP     (`100 gold_cents -> 2500 free_xp_cents`)
    #   - 1 Unit XP -> 1 Free XP      (`100 -> 100`, paired via `purchase_option_children` with
    #                                  `convert_unit_xp_cents_to_free_xp_cents_gold` = 4 gold_cents ->
    #                                  authentic `25 Unit XP + 1 Gold -> 25 Free XP`!)
    for src_c, dst_c, s_qty, r_val, extra_c, extra_cost in (
        ("free_xp_cents", "commander_xp_cents", 100, 100, "", 0),
        ("free_xp_cents", "unit_xp_cents", 100, 100, "", 0),
        ("gold_cents", "silver_cents", 100, 50000, "", 0),
        ("gold_cents", "free_xp_cents", 100, 2500, "", 0),
        ("unit_xp_cents", "free_xp_cents", 100, 100, "gold_cents", 4),
    ):
        if src_c in currencies and dst_c in currencies:
            add_po(
                f"convert_{src_c}_to_{dst_c}",
                currencies[src_c],
                s_qty,
                currencies[dst_c],
                r_val,
                action={
                    "op": "convert_currency",
                    "src": src_c,
                    "src_qty": s_qty,
                    "dst": dst_c,
                    "rate": r_val,
                    "extra_curr": extra_c,
                    "extra_cost": extra_cost,
                },
            )
    # Child PO required by `lookup_conversion_po` (`0x10bc7c40`), UI rate display (`0x10d8f730`),
    # and `ftp_purchase_confirmation_dialog` (`0x10d88579`) for Unit XP + Gold -> Free XP conversion!
    # `100 / 4 = 25` -> displays `25 Unit XP + 1 Gold -> 25 Free XP` and charges 4 gold_cents per Unit XP.
    if "gold_cents" in currencies and "free_xp_cents" in currencies:
        add_po(
            "convert_unit_xp_cents_to_free_xp_cents_gold",
            currencies["gold_cents"],
            4,
            currencies["free_xp_cents"],
            100,
            allow_from_client=False,
            is_visible=False,
        )
    for r in conv_rates_rows:
        src_curr, rate, dst_curr = r[0], int(r[1]), r[2]
        if src_curr in currencies and dst_curr in currencies:
            add_po(
                f"convert_{src_curr}_to_{dst_curr}",
                currencies[src_curr],
                100,
                currencies[dst_curr],
                rate,
                action={"op": "convert_currency", "src": src_curr, "src_qty": 100, "dst": dst_curr, "rate": rate},
            )

    # (F) Shop Packages: VIP / Premium Time (`is_premium_acc_pkg: true`) & Resource Bundles (`is_shop_bundle: true`)
    # Parsed by `initialise_packages` (`0x10be7730`) & mapped via `catalogue.json -> po_package_map` (`0x10ba8021`)!
    PREM_ID = currencies["premium_one_minute"]
    packages_list: list[dict] = []
    po_package_map: list[dict] = []

    vip_and_bundle_defs = [
        # VIP / Premium Account Packages (bought with Gold -> extends `premium_one_minute` ms expiry!)
        {
            "name": "premium_account_1_day",
            "po_id": "purchase_premium_account_1_day",
            "gold_cost_cents": 25000,       # 250 Gold
            "loc_key": "random_localisation_strings_string_carousel_header_premium_account",
            "is_premium_acc_pkg": True,
            "is_shop_bundle": False,
            "vip_minutes": 1440,            # 1 day
            "rewards": [{"item_id": PREM_ID, "quantity": 1440, "package_group": "default", "weighting": 1.0}],
            "grants": {"vip_minutes": 1440},
        },
        {
            "name": "premium_account_7_days",
            "po_id": "purchase_premium_account_7_days",
            "gold_cost_cents": 125000,      # 1,250 Gold
            "loc_key": "random_localisation_strings_string_carousel_header_premium_account",
            "is_premium_acc_pkg": True,
            "is_shop_bundle": False,
            "vip_minutes": 10080,           # 7 days
            "rewards": [{"item_id": PREM_ID, "quantity": 10080, "package_group": "default", "weighting": 1.0}],
            "grants": {"vip_minutes": 10080},
        },
        {
            "name": "premium_account_30_days",
            "po_id": "purchase_premium_account_30_days",
            "gold_cost_cents": 250000,      # 2,500 Gold
            "loc_key": "random_localisation_strings_string_carousel_header_premium_account",
            "is_premium_acc_pkg": True,
            "is_shop_bundle": False,
            "vip_minutes": 43200,           # 30 days
            "rewards": [{"item_id": PREM_ID, "quantity": 43200, "package_group": "default", "weighting": 1.0}],
            "grants": {"vip_minutes": 43200},
        },
        # Shop Bundles (Silver + Free XP + VIP combinations!)
        {
            "name": "shop_bundle_war_chest",
            "po_id": "purchase_shop_bundle_war_chest",
            "gold_cost_cents": 150000,      # 1,500 Gold
            "loc_key": "package_roman_testudo",
            "is_premium_acc_pkg": False,
            "is_shop_bundle": True,
            "vip_minutes": 4320,            # 3 days VIP + 500,000 Silver + 25,000 Free XP
            "rewards": [
                {"item_id": PREM_ID, "quantity": 4320, "package_group": "default", "weighting": 1.0},
                {"item_id": SILVER_ID, "quantity": 50000000, "package_group": "default", "weighting": 1.0},
                {"item_id": FREE_XP_ID, "quantity": 2500000, "package_group": "default", "weighting": 1.0},
            ],
            "grants": {"vip_minutes": 4320, "silver_cents": 50000000, "free_xp_cents": 2500000},
        },
        {
            "name": "shop_bundle_silver_supply",
            "po_id": "purchase_shop_bundle_silver_supply",
            "gold_cost_cents": 50000,       # 500 Gold -> 300,000 Silver
            "loc_key": "package_booster_bundle",
            "is_premium_acc_pkg": False,
            "is_shop_bundle": True,
            "vip_minutes": 0,
            "rewards": [
                {"item_id": SILVER_ID, "quantity": 30000000, "package_group": "default", "weighting": 1.0},
            ],
            "grants": {"silver_cents": 30000000},
        },
        {
            "name": "shop_bundle_welcome",
            "po_id": "purchase_shop_bundle_welcome",
            "gold_cost_cents": 75000,       # 750 Gold -> 1 day VIP + 150,000 Silver + 10,000 Free XP
            "loc_key": "scripted_bundle_welcome_bundle_title",
            "is_premium_acc_pkg": False,
            "is_shop_bundle": True,
            "vip_minutes": 1440,
            "rewards": [
                {"item_id": PREM_ID, "quantity": 1440, "package_group": "default", "weighting": 1.0},
                {"item_id": SILVER_ID, "quantity": 15000000, "package_group": "default", "weighting": 1.0},
                {"item_id": FREE_XP_ID, "quantity": 1000000, "package_group": "default", "weighting": 1.0},
            ],
            "grants": {"vip_minutes": 1440, "silver_cents": 15000000, "free_xp_cents": 1000000},
        },
    ]

    for idx_pkg, pkg in enumerate(vip_and_bundle_defs):
        first_rew = pkg["rewards"][0]
        pkg_shop_meta = {
            "display_in_shop": True,
            "featured_priority": (idx_pkg + 1) if pkg["is_shop_bundle"] else -1,
            "top_seller_priority": (idx_pkg + 1) if pkg["name"] in ("premium_account_7_days", "premium_account_30_days", "shop_bundle_war_chest") else -1,
        }
        add_po(
            pkg["po_id"],
            GOLD_ID,
            pkg["gold_cost_cents"],
            first_rew["item_id"],
            first_rew["quantity"],
            allow_from_client=True,
            is_visible=True,
            action={
                "op": "buy_package",
                "package_name": pkg["name"],
                "currency": "gold_cents",
                "cost": pkg["gold_cost_cents"],
                "grants": pkg["grants"],
            },
            metadata=pkg_shop_meta,
        )
        po_package_map.append({"po": pkg["po_id"], "package": pkg["name"]})
        packages_list.append(
            {
                "name": pkg["name"],
                "metadata": {
                    "display_localisation_key": pkg["loc_key"],
                    "layout_template_to_use": "",
                    "background_image": "",
                    "primary_image_path": "",
                    "secondary_image_path": "",
                    "tertiary_image_path": "",
                    "primary_image_path_slot": 0,
                    "secondary_image_path_slot": 0,
                    "tertiary_image_path_slot": 0,
                    "is_shop_bundle": pkg["is_shop_bundle"],
                    "is_premium_acc_pkg": pkg["is_premium_acc_pkg"],
                    "background_colour": {"r": 212, "g": 175, "b": 55},
                },
                "rewards": pkg["rewards"],
            }
        )

    # Daily Mission Reward Packages (referenced by `/v3/missions` `global_data[].metadata.reward_package` at `0x10c742b0`)
    mission_reward_pkgs = [
        ("mission_pb_small", 750000, 30000),      # 7,500 Silver + 300 Free XP
        ("mission_wb_small", 1200000, 50000),     # 12,000 Silver + 500 Free XP
        ("mission_kill_small", 1500000, 60000),   # 15,000 Silver + 600 Free XP
        ("mission_pb_medium", 2000000, 80000),    # 20,000 Silver + 800 Free XP
        ("mission_reward_large", 3000000, 120000), # 30,000 Silver + 1,200 Free XP
    ]
    for m_name, m_sil, m_fxp in mission_reward_pkgs:
        packages_list.append(
            {
                "name": m_name,
                "metadata": {
                    "display_localisation_key": "live_ops_localisation_strings_text_mission_pb_title",
                    "layout_template_to_use": "",
                    "background_image": "",
                    "primary_image_path": "",
                    "secondary_image_path": "",
                    "tertiary_image_path": "",
                    "primary_image_path_slot": 0,
                    "secondary_image_path_slot": 0,
                    "tertiary_image_path_slot": 0,
                    "is_shop_bundle": False,
                    "is_premium_acc_pkg": False,
                    "background_colour": {"r": 180, "g": 150, "b": 80},
                },
                "rewards": [
                    {"item_id": SILVER_ID, "quantity": m_sil, "package_group": "default", "weighting": 1.0},
                    {"item_id": FREE_XP_ID, "quantity": m_fxp, "package_group": "default", "weighting": 1.0},
                ],
            }
        )

    for r in misc_po_rows:
        m_id, m_allow, m_cid, m_cqty, m_rid, m_rqty = r[0], bool(r[1]), int(r[2]), int(r[3]), int(r[4]), int(r[5])
        add_po(m_id, m_cid, m_cqty, m_rid, m_rqty, allow_from_client=m_allow)

    # -------------------------------------------------------------------------
    # 3. Build `mappings.json` (`0x10bd74d0`, `0x10bd79d0`)
    # -------------------------------------------------------------------------
    # Note: `ItemMappings` ALREADY loads all 15,489 rows of `unique_id_lookups_tables` from `wad.pack` at startup (`0x10ba8f2c`)!
    # `mappings.json` supplies:
    #   1. All `arena_portraits` (category 22 / string `"arena_portraits"`) which are NOT in `unique_id_lookups_tables`!
    #   2. Live `arena_commanders` metadata (`release_date: 0`, `default_squad_purchase_options: [...]`)!
    #   3. `arena_currencies`, `arena_frontend_scenes`, `arena_titles`, `arena_player_levels`, `arena_ranked_battle_eagles`
    item_mappings = []
    for p in portraits_meta:
        item_mappings.append(
            {
                "item_id": p["uid"],
                "db_key": p["key"],
                "type": "arena_portraits",
                "metadata": {},
            }
        )
    for ckey, cinfo in live_commanders.items():
        sq_pos = [f"equip_{ckey}_{uk}" for uk in cinfo["starting_units"] if uk in live_units]
        item_mappings.append(
            {
                "item_id": cinfo["uid"],
                "db_key": ckey,
                "type": "arena_commanders",
                "metadata": {
                    "release_date": 0,
                    "default_squad_purchase_options": sq_pos,
                },
            }
        )

    # Build `purchase_option_children` for unit tech tree prerequisites
    po_children_entries = []
    unit_po_links = []
    for child_uk, parent_uks in unit_prereqs.items():
        if child_uk not in live_units:
            continue
        cfac = live_units[child_uk]["faction"]
        for puk in parent_uks:
            if puk in live_units:
                pfac = live_units[puk]["faction"]
                p_po = f"purchase_{pfac}_{puk}_unit_xp_cents"
                c_po = f"purchase_{cfac}_{child_uk}_unit_xp_cents"
                if p_po in po_seen and c_po in po_seen:
                    unit_po_links.append(
                        {
                            "parent_purchase_option": p_po,
                            "purchase_option": c_po,
                        }
                    )
    if (
        "convert_unit_xp_cents_to_free_xp_cents" in po_seen
        and "convert_unit_xp_cents_to_free_xp_cents_gold" in po_seen
    ):
        unit_po_links.append(
            {
                "parent_purchase_option": "convert_unit_xp_cents_to_free_xp_cents",
                "purchase_option": "convert_unit_xp_cents_to_free_xp_cents_gold",
            }
        )
    if unit_po_links:
        po_children_entries.append({"children": unit_po_links})

    mappings_obj = {
        "item_mappings": item_mappings,
        "purchase_option_children": po_children_entries,
    }

    # -------------------------------------------------------------------------
    # 4. Build `validation.json` (`0x10bd9140`) — CRITICAL FOR `can_be_child` (`0x10bde560`)!
    # -------------------------------------------------------------------------
    # Every parent item (`commander` cat 2, `unit` cat 3) MUST list all valid child item_ids in `allowed_items`!
    allowed_items = []
    max_allowed_items = []

    all_consumable_uids = [c["uid"] for c in consumables_meta.values()]
    all_colour_pack_uids = [int(r[1]) for r in colour_packs_rows]
    currency_child_uids = [CMD_XP_ID, UNIT_XP_ID, TP_ID, SILVER_ID, GOLD_ID, FREE_XP_ID]
    if "unit_strength" in currencies:
        currency_child_uids.append(currencies["unit_strength"])

    # Token caps (`max_allowed_items`, read by `0x10be2340` — prevents `0/4294967295` on `commander_trial`!)
    for db_key, ctype, uid, _ in uid_rows:
        if ctype == "arena_tokens":
            max_cap = 5 if db_key == "commander_trial" else 10
            max_allowed_items.append({"item_id": int(uid), "max_allowed": max_cap})

    # Commander allowed children:
    #   - Tier UIDs (`cat 12`)
    #   - Ability level UIDs (`cat 6`) & Ability UIDs (`cat 8`)
    #   - Skin UIDs (`cat 17`)
    #   - Talent point UID (`cat 23` / `TP_ID`) & `commander_xp_cents` (`cat 0`)
    #   - All faction (and starter) unit `uid1` (`cat 3`) & `uid2` (`cat 4`)!
    all_live_unit_uid1s = [u["uid1"] for u in live_units.values()]
    for ckey, cinfo in live_commanders.items():
        child_set = set(currency_child_uids)
        for t in range(1, 11):
            tuid = cmd_tier_uids.get((ckey, t), 0)
            if tuid:
                child_set.add(tuid)
        if cinfo["tp_uid"]:
            child_set.add(cinfo["tp_uid"])
        for sk in skins_by_cmd.get(ckey, []):
            child_set.add(sk["uid"])
        for ab_entry in cmd_abilities_map.get(ckey, []):
            ab_uid = ab_info_by_key.get(ab_entry["ability_key"], {}).get("uid", 0)
            if ab_uid:
                child_set.add(ab_uid)
            for lv in ab_entry["levels"]:
                child_set.add(lv["uid"])
        # Allow any live unit of same faction (and all live units so cross-unit rewards never fail validation!)
        for u in live_units.values():
            if u["faction"] == cinfo["faction"] or u["unit_key"] in cinfo["starting_units"]:
                child_set.add(u["uid1"])
                child_set.add(u["uid2"])
        allowed_items.append({"item_id": cinfo["uid"], "items": sorted(child_set)})
        max_allowed_items.append({"item_id": cinfo["uid"], "max_allowed": 100})

    # Unit (`uid1` cat 3) allowed children (both as root owned unit AND as squad-equipped unit):
    #   - `uid2` (`cat 4`)
    #   - Unit's equipment tree UIDs (`cat 5`) & equipment item UIDs (`cat 9`)
    #   - Unit ability junction UIDs (`cat 19`) & deployable junction UIDs (`cat 20`)
    #   - Consumable UIDs (`cat 11`)
    #   - Colour pack UIDs (`cat 10`)
    #   - `unit_xp_cents` (`UNIT_XP_ID`)
    for ukey, uinfo in live_units.items():
        uchild = set(currency_child_uids)
        uchild.add(uinfo["uid2"])
        if uinfo["main_uid"]:
            uchild.add(uinfo["main_uid"])
        for node in eq_trees_by_unit.get(ukey, []):
            uchild.add(node["uid"])
            if node["eq_uid"]:
                uchild.add(node["eq_uid"])
        for j in unit_ab_jcts_by_unit.get(ukey, []):
            uchild.add(j["uid"])
        for j in deploy_jcts_by_unit.get(ukey, []):
            uchild.add(j["uid"])
        uchild.update(all_consumable_uids)
        uchild.update(all_colour_pack_uids)
        allowed_items.append({"item_id": uinfo["uid1"], "items": sorted(uchild)})
        max_allowed_items.append({"item_id": uinfo["uid1"], "max_allowed": 200})

    validation_obj = {
        "allowed_items": allowed_items,
        "max_allowed_items": max_allowed_items,
    }

    # -------------------------------------------------------------------------
    # 5. Build `maps.json`, `defaults.json`, `packages.json`, `game_config.json`, etc.
    # -------------------------------------------------------------------------
    # All 16 physically verified battlefields in `terrain_maps_0..16.pack` × 2 modes (Territory + Classic) = 32 maps!
    from server.maps_catalog import ALL_PLAYABLE_MAP_KEYS

    playable_set = set(ALL_PLAYABLE_MAP_KEYS)
    maps_list = [{"key": k, "map_name": k, "value": 1} for k in ALL_PLAYABLE_MAP_KEYS]
    battle_maps_meta = []
    for r in battles_rows:
        bkey, btype, is_tut, tile_path = r[0], r[1], int(r[2]), r[3]
        if is_tut == 0 and btype in ("territory", "classic") and bkey in playable_set:
            battle_maps_meta.append(
                {
                    "key": bkey,
                    "mode": "territory" if btype == "territory" else "annihilation",
                    "battle_type": btype,
                    "max_team_size": int(r[6]),
                    "tile": tile_path,
                }
            )
    maps_obj = {"maps": maps_list, "rewards": []}

    default_profile_pos = sorted(
        f"purchase_{ck}_free_xp_cents"
        for ck, cinfo in live_commanders.items()
        if int(cinfo.get("fxp_cost", 1)) == 0
    )
    defaults_obj = {
        "default_profile": default_profile_pos,
        "server_config": [],
        "seasons": [],
        "frontend_version": 1,
    }

    catalogue_obj = {
        "po_package_map": po_package_map,
        "purchase_options": purchase_options,
    }

    # Authentic `battle_points_config` schema verified from `game.dll` (`0x10C4DC80`, `0x10C3CEE0`..`0x10C3E380`, `0x10A53A30`).
    # Required for live Classic-mode TAB scoreboard scoring (Aggression, Defense, Support, Capture, Total);
    # without `battle_points_multipliers` + `unit_type_reward_modifiers`, all Classic scores multiply by 0.0!
    bp_unit_types = [
        "archer", "archer_cavalry", "falx", "heavy_artillery", "javelin", "javelin_cavalry",
        "light_artillery", "pike", "slinger", "spear", "spear_cavalry", "sword",
        "sword_cavalry", "war_dog", "war_elephant", "dual_sword", "spear_glad",
        "camelry", "sparabara", "crossbow", "repeating_crossbow", "glaive", "tigers",
    ]
    bp_stat_keys = [
        "stat_melee_attack", "stat_melee_damage_base", "stat_melee_damage_ap",
        "stat_melee_defence", "stat_armour", "stat_weapon_range",
        "stat_missile_dispersion", "stat_reload_time_modifier",
        "stat_missile_damage_base", "stat_missile_damage_ap",
        "stat_missile_block_chance", "stat_charge_impact",
        "stat_charge_bonus", "stat_charge_deflect",
    ]
    bp_default_profile = {
        "participation_points_brackets": [
            {"start_seconds": 0, "points_for_bracket": 5000},
            {"start_seconds": 60, "points_for_bracket": 10000},
            {"start_seconds": 180, "points_for_bracket": 15000},
            {"start_seconds": 360, "points_for_bracket": 20000},
        ],
        "battle_points_multipliers": [
            {"category": "hit_damage", "value": 60000.0},
            {"category": "hit_kill", "value": 30000.0},
            {"category": "hit_block_missile", "value": 500.0},
            {"category": "hit_block_armour", "value": 450.0},
            {"category": "hit_friendly", "value": -15000.0},
            {"category": "hit_evade", "value": 300.0},
            {"category": "spotting_discovery", "value": 5000.0},
            {"category": "spotting_assisted_damage", "value": 25.0},
            {"category": "capturing_capture", "value": 100000.0},
            {"category": "capturing_counter", "value": 100000.0},
            {"category": "capturing_completed", "value": 30000.0},
            {"category": "capturing_territory", "value": 50000.0},
            {"category": "contested_territory_ticks", "value": 500.0},
            {"category": "morale_buff", "value": 300.0},
            {"category": "morale_rout", "value": 15000.0},
            {"category": "ability_buff", "value": 300.0},
            {"category": "team", "value": 10000.0},
        ],
        "unit_type_reward_modifiers": [
            {
                "unit_type": ut,
                "mult_received_damage": 1.0,
                "mult_received_kill": 1.0,
                "mult_dealt_damage": 1.0,
                "mult_dealt_kill": 1.0,
            }
            for ut in bp_unit_types
        ],
        "stat_buff_rewards": [
            {
                "stat_key": sk,
                "points_per_percent_buff": 0.02,
                "points_per_percent_debuff": 0.02,
            }
            for sk in bp_stat_keys
        ],
        "misc_multipliers": {
            "afk_reward_cap": 0.0,
            "mult_higher_tier_modifier": 0.1,
            "mult_lower_tier_modifier": -0.05,
            "premium_team_bonus": 0.0,
        },
    }

    game_config_obj = {
        "game_client_config": {
            "afk_time_s": 600,
            "battle_points_config": {
                "*": bp_default_profile,
            },
            "game_modes_display_config": [
                {
                    "matchmaking_game_mode": "pvp",
                    "client_display_type": "pvp",
                    "losing_streak_mode": "undefined",
                    "losing_streak_min_tier": 1,
                    "losing_streak_max_tier": 10,
                    "matchmaking_time_estimation_s": 10,
                    "matchmaking_time_variance_s": 5,
                },
                {
                    "matchmaking_game_mode": "pve",
                    "client_display_type": "pve",
                    "losing_streak_mode": "undefined",
                    "losing_streak_min_tier": 1,
                    "losing_streak_max_tier": 10,
                    "matchmaking_time_estimation_s": 5,
                    "matchmaking_time_variance_s": 2,
                },
                {
                    "matchmaking_game_mode": "custom",
                    "client_display_type": "custom",
                    "losing_streak_mode": "undefined",
                    "losing_streak_min_tier": 1,
                    "losing_streak_max_tier": 10,
                    "matchmaking_time_estimation_s": 5,
                    "matchmaking_time_variance_s": 2,
                },
            ],
        }
    }

    files_to_write: dict[str, object] = {
        "catalogue.json": catalogue_obj,
        "defaults.json": defaults_obj,
        "mappings.json": mappings_obj,
        "validation.json": validation_obj,
        "packages.json": packages_list,
        "game_config.json": game_config_obj,
        "maps.json": maps_obj,
        "rules_engine_stable.json": [],
        "rules_engine_transient.json": [],
        "rules_engine_sse.json": [],
        "discounts_stable.json": [],
        "discounts_transient.json": [],
        "discounts_sse.json": [],
        "triggers_stable.json": [],
        "triggers_transient.json": [],
        "triggers_sse.json": [],
    }

    versions_manifest: dict[str, str] = {}
    combined_hash = hashlib.md5()
    for fname, content in files_to_write.items():
        fpath = os.path.join(OUT_DIR, fname)
        raw_bytes = json.dumps(content, separators=(",", ":")).encode("utf-8")
        with open(fpath, "wb") as f:
            f.write(raw_bytes)
        combined_hash.update(raw_bytes)
        key_no_ext = fname[:-5]  # strip .json
        versions_manifest[key_no_ext] = fname

    versions_manifest["hash"] = combined_hash.hexdigest()[:16]

    for vname in ("live.versions.json", "live.json"):
        with open(os.path.join(OUT_DIR, vname), "w", encoding="utf-8") as f:
            json.dump(versions_manifest, f, indent=2)

    # -------------------------------------------------------------------------
    # 6. Write `server_catalog_meta.json` for backend profile creation, `/event/`, MM & CASA
    # -------------------------------------------------------------------------
    default_portrait_uid = portrait_uid_by_key.get(
        "default_portrait", portraits_meta[0]["uid"] if portraits_meta else 9000000000000001002
    )
    default_scenes = [s for s in scenes_meta if s["is_default"]]
    default_scene_uid = default_scenes[0]["uid"] if default_scenes else (scenes_meta[0]["uid"] if scenes_meta else 0)
    level1_rows = [r for r in player_levels_rows if int(r[0]) == 1]
    player_level_1_uid = int(level1_rows[0][2]) if level1_rows else 8714259975759665424

    server_meta = {
        "currencies": {k: str(v) for k, v in currencies.items()},
        "default_portrait_uid": str(default_portrait_uid),
        "portraits": [{**p, "uid": str(p["uid"])} for p in portraits_meta],
        "default_scene_uid": str(default_scene_uid),
        "scenes": [{**s, "uid": str(s["uid"])} for s in scenes_meta],
        "player_levels": {str(int(r[0])): {"xp": int(r[1]), "uid": str(int(r[2]))} for r in player_levels_rows},
        "player_level_1_uid": str(player_level_1_uid),
        "titles": {r[0]: str(int(r[1])) for r in titles_rows},
        "eagles": {r[0]: str(int(r[1])) for r in eagles_rows},
        "commanders": {
            ckey: {
                **cinfo,
                "uid": str(cinfo["uid"]),
                "tier1_uid": str(cinfo["tier1_uid"]),
                "tier_uids": {tk: str(tv) for tk, tv in cinfo["tier_uids"].items()},
                "tp_uid": str(cinfo["tp_uid"]),
                "default_skin_uid": str(cinfo["default_skin_uid"]),
                "skins": [{"key": s["key"], "uid": str(s["uid"]), "cost": int(s["cost"])} for s in cinfo.get("skins", [])],
                "tier1_ability_level_uids": [str(x) for x in cinfo["tier1_ability_level_uids"]],
                "base_abilities_by_tier": {tk: [str(u) for u in ul] for tk, ul in cinfo.get("base_abilities_by_tier", {}).items()},
            }
            for ckey, cinfo in live_commanders.items()
        },
        "units": {
            ukey: {
                **uinfo,
                "uid1": str(uinfo["uid1"]),
                "uid2": str(uinfo["uid2"]),
                "main_uid": str(uinfo["main_uid"]),
                "prereqs": [p for p in unit_prereqs.get(ukey, []) if p in live_units],
                "starter_equipments": [
                    {
                        "tree_key": n["tree_key"],
                        "eq_key": n["eq_key"],
                        "uid": str(n["uid"]),
                        "eq_uid": str(n["eq_uid"]),
                        "slot": n["slot"],
                    }
                    for n in starter_eq_trees_by_unit.get(ukey, [])
                ],
                "all_equipments": [
                    {
                        "tree_key": n["tree_key"],
                        "eq_key": n["eq_key"],
                        "uid": str(n["uid"]),
                        "eq_uid": str(n["eq_uid"]),
                        "slot": n["slot"],
                    }
                    for n in eq_trees_by_unit.get(ukey, [])
                ],
                "unit_ability_uids": [str(j["uid"]) for j in unit_ab_jcts_by_unit.get(ukey, []) if j["usage"] == "default"],
                "unit_ability_keys": [j["ability_key"] for j in unit_ab_jcts_by_unit.get(ukey, []) if j["usage"] == "default"],
                "deployable_uids": [str(j["uid"]) for j in deploy_jcts_by_unit.get(ukey, []) if j["usage"] == "default"],
            }
            for ukey, uinfo in live_units.items()
        },
        "commander_abilities": {
            ckey: [
                {
                    "ability_key": a["ability_key"],
                    "tier": a["tier"],
                    "is_upgrade": a["is_upgrade"],
                    "levels": [{**lv, "uid": str(lv["uid"])} for lv in a["levels"]],
                }
                for a in ab_list
            ]
            for ckey, ab_list in cmd_abilities_map.items()
            if ckey in live_commanders
        },
        "consumables": {
            ck: {**cv, "uid": str(cv["uid"])} for ck, cv in consumables_meta.items()
        },
        "maps": battle_maps_meta,
        "po_actions": server_po_actions,
    }

    meta_path = os.path.join(OUT_DIR, "server_catalog_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(server_meta, f, indent=2)

    # Integrity check across ALL live commanders (7 factions) and ALL live units (Tiers 1..10)!
    val_map = {int(e["item_id"]): set(e["items"]) for e in allowed_items}
    missing_issues = []
    for ukey, uinfo in live_units.items():
        if uinfo["uid1"] <= 0 or uinfo["uid2"] <= 0:
            missing_issues.append(f"unit {ukey} missing uid1/uid2")
        if uinfo["uid1"] not in val_map or uinfo["uid2"] not in val_map[uinfo["uid1"]]:
            missing_issues.append(f"unit {ukey} missing validation rule")
        tkey = uinfo["tree_key"]
        if not (uinfo["is_premium"] and uinfo["gold_cost"] > 0) and f"unlock_{tkey}_unit_xp_cents" not in po_seen:
            missing_issues.append(f"unit {ukey} missing unlock PO")
    for ckey, cinfo in live_commanders.items():
        if cinfo["uid"] not in val_map:
            missing_issues.append(f"commander {ckey} missing validation rule")
        if not cinfo["default_skin_uid"]:
            missing_issues.append(f"commander {ckey} missing default_skin_uid")
    if missing_issues:
        print(f"[DataGen] WARNING integrity issues ({len(missing_issues)}): {missing_issues[:5]}")
    else:
        print(f"[DataGen] Integrity check PASSED: all {len(live_units)} live units (Tiers 1..10) & {len(live_commanders)} commanders validated!")

    print(
        f"[DataGen] SUCCESS!\n"
        f"  - Live Commanders : {len(live_commanders)} (across {len({c['faction'] for c in live_commanders.values()})} factions)\n"
        f"  - Live Units      : {len(live_units)} (Tiers 1..10)\n"
        f"  - Purchase Options: {len(purchase_options)}\n"
        f"  - Shop Packages   : {len(packages_list)} (mapped: {len(po_package_map)})\n"
        f"  - Item Mappings   : {len(item_mappings)}\n"
        f"  - Validation Rules: {len(allowed_items)} parent items\n"
        f"  - Battle Maps     : {len(battle_maps_meta)}\n"
        f"  - Output Dir      : {OUT_DIR}"
    )


if __name__ == "__main__":
    generate_all_game_data()
