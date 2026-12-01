#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rvasm.py — 최소 기능 RV32IM(+Zicsr) 어셈블러

  입력 : 어셈블리 소스 prog.s (파일 하나, 링커 없음)
  출력 : prog.bin  — text ‖ (16바이트 정렬 패딩) ‖ data 를 이어 붙인 raw 이미지
                    0x00010000 에 로드되어 실행된다고 가정
         prog.lst  — 주소 · 기계어 · 확장된 명령 · 원본 소스 + 심볼 테이블
         prog.elf  — (선택, --elf) prog.bin 과 같은 바이트를 0x00010000 에 싣는 ELF.
                    CPUlator 에서 File > Load ELF 로 불러오면 PC = 0x00010000 과 라벨이
                    자동으로 잡혀 편하다. (raw .bin 은 Memory 창 > Load/Save Memory 로 로드)

  구조 : Pass 0  줄 단위 구문 분석 (라벨 / 명령 / 피연산자), .equ 수집
         Pass 1  각 문장의 크기와 위치(영역, 오프셋) 결정 → 라벨 주소 확정
         배치    text = 0x00010000, data = text 끝을 16바이트로 올림, bss = data 끝을 16바이트로 올림
         Pass 2  명령 인코딩 · 데이터 기록 · 오류 검사
         오류가 하나라도 있으면 .bin 을 만들지 않는다.

  사용법: python3 rvasm.py prog.s [-o prog.bin] [--lst FILE | --no-lst] [--elf]
"""
from __future__ import annotations

import argparse
import os
import re
import struct
import sys
from dataclasses import dataclass, field

# ===========================================================================
# 상수
# ===========================================================================
TEXT_START = 0x0001_0000          # 이미지 로드 주소 = .text 시작 = 진입점
STACK_TOP = 0x0004_0000           # _stack_top
SECTION_ALIGN = 16                # 각 영역의 시작 정렬
SECTIONS = ("text", "data", "bss")

# ---- 정수 레지스터 -----------------------------------------------------------
REGS: dict[str, int] = {f"x{i}": i for i in range(32)}
REGS.update({"zero": 0, "ra": 1, "sp": 2, "gp": 3, "tp": 4,
             "t0": 5, "t1": 6, "t2": 7, "s0": 8, "fp": 8, "s1": 9})
REGS.update({f"a{i}": 10 + i for i in range(8)})
REGS.update({f"s{i}": 16 + i for i in range(2, 12)})
REGS.update({f"t{i}": 25 + i for i in range(3, 7)})
ABI_NAME = (["zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2", "s0", "s1"]
            + [f"a{i}" for i in range(8)]
            + [f"s{i}" for i in range(2, 12)]
            + [f"t{i}" for i in range(3, 7)])

# ---- CSR 이름 (그 외에는 0x... 숫자로 받는다) -----------------------------------
CSRS = {"mstatus": 0x300, "mie": 0x304, "mtvec": 0x305, "mscratch": 0x340,
        "mepc": 0x341, "mcause": 0x342, "mtval": 0x343, "mip": 0x344,
        "mhartid": 0xF14}
CSR_NAME = {v: k for k, v in CSRS.items()}

# ---- CPU 명령 56 개 ----------------------------------------------------------
OP_R = {  # 이름: (funct7, funct3)      opcode 0110011
    "add": (0x00, 0), "sub": (0x20, 0), "sll": (0x00, 1), "slt": (0x00, 2),
    "sltu": (0x00, 3), "xor": (0x00, 4), "srl": (0x00, 5), "sra": (0x20, 5),
    "or": (0x00, 6), "and": (0x00, 7),
    "mul": (0x01, 0), "mulh": (0x01, 1), "mulhsu": (0x01, 2), "mulhu": (0x01, 3),
    "div": (0x01, 4), "divu": (0x01, 5), "rem": (0x01, 6), "remu": (0x01, 7),
}
OP_IARITH = {"addi": 0, "slti": 2, "sltiu": 3, "xori": 4, "ori": 6, "andi": 7}   # 0010011
OP_SHIFT = {"slli": (0x00, 1), "srli": (0x00, 5), "srai": (0x20, 5)}             # 0010011
OP_LOAD = {"lb": 0, "lh": 1, "lw": 2, "lbu": 4, "lhu": 5}                         # 0000011
OP_STORE = {"sb": 0, "sh": 1, "sw": 2}                                            # 0100011
OP_BRANCH = {"beq": 0, "bne": 1, "blt": 4, "bge": 5, "bltu": 6, "bgeu": 7}         # 1100011
OP_CSR = {"csrrw": 1, "csrrs": 2, "csrrc": 3, "csrrwi": 5, "csrrsi": 6, "csrrci": 7}  # 1110011
OP_FIXED = {"ecall": 0x00000073, "ebreak": 0x00100073, "fence": 0x0FF0000F,
            "mret": 0x30200073, "wfi": 0x10500073}
OP_OTHER = {"lui", "auipc", "jal", "jalr"}

REAL_INSTRS = (set(OP_R) | set(OP_IARITH) | set(OP_SHIFT) | set(OP_LOAD) | set(OP_STORE)
               | set(OP_BRANCH) | set(OP_CSR) | set(OP_FIXED) | OP_OTHER)

# ---- 가상 명령 ---------------------------------------------------------------
PSEUDO_BRANCH_Z = {  # 이름: (실제 명령, rs 가 앞인가)   rs 와 x0 비교
    "beqz": ("beq", True), "bnez": ("bne", True),
    "bltz": ("blt", True), "bgez": ("bge", True),
    "blez": ("bge", False), "bgtz": ("blt", False),
}
PSEUDO_BRANCH_SWAP = {"bgt": "blt", "ble": "bge", "bgtu": "bltu", "bleu": "bgeu"}
PSEUDO_CSR = {  # 이름: (실제 명령, 즉시값형인가)
    "csrw": ("csrrw", False), "csrs": ("csrrs", False), "csrc": ("csrrc", False),
    "csrwi": ("csrrwi", True), "csrsi": ("csrrsi", True), "csrci": ("csrrci", True),
}
PSEUDOS = ({"li", "la", "mv", "nop", "not", "neg", "seqz", "snez", "sltz", "sgtz",
            "j", "jr", "call", "tail", "ret", "csrr"}
           | set(PSEUDO_BRANCH_Z) | set(PSEUDO_BRANCH_SWAP) | set(PSEUDO_CSR))
ALL_INSTRS = REAL_INSTRS | PSEUDOS

DIRECTIVES = {".text", ".data", ".bss", ".globl", ".global", ".equ", ".set",
              ".byte", ".half", ".word", ".ascii", ".asciz", ".space", ".align"}
DATA_DIRECTIVES = {".byte", ".half", ".word", ".ascii", ".asciz"}

# 미리 정의된 심볼 5개 (모두 '주소' 로 취급)
PREDEF_CONST = {"TEXT_START": TEXT_START, "_stack_top": STACK_TOP}
PREDEF_LAYOUT = ("_data_start", "_bss_start", "_bss_end")
PREDEFINED = set(PREDEF_CONST) | set(PREDEF_LAYOUT)

IDENT_RE = re.compile(r"[A-Za-z_.$][A-Za-z0-9_.$]*\Z")
LABEL_RE = re.compile(r"\s*([A-Za-z_.$][A-Za-z0-9_.$]*)\s*:")
MEM_RE = re.compile(r"^(.*)\(\s*([A-Za-z0-9]+)\s*\)\s*$", re.S)


class AsmError(Exception):
    """사용자에게 보고할 어셈블 오류"""


class Unresolved(Exception):
    """Pass 1 에서 아직 주소가 정해지지 않은 심볼을 만났다 (전방 참조 등)"""


# ===========================================================================
# 작은 도우미
# ===========================================================================
def align_up(x: int, a: int) -> int:
    return (x + a - 1) // a * a


def to_s32(v: int) -> int:
    """정수를 32비트 2의 보수 부호 있는 값으로"""
    v &= 0xFFFF_FFFF
    return v - (1 << 32) if v & 0x8000_0000 else v


def check_range(v: int, lo: int, hi: int, what: str) -> int:
    if not lo <= v <= hi:
        raise AsmError(f"{what} {v} ({hex_s(v)}) 이(가) 범위({lo} ~ {hi})를 벗어남")
    return v


def hex_s(v: int) -> str:
    return f"-0x{-v:x}" if v < 0 else f"0x{v:x}"


ESCAPES = {"n": 10, "t": 9, "r": 13, "0": 0, "\\": 92, '"': 34, "'": 39,
           "b": 8, "f": 12, "v": 11, "a": 7, "e": 27}


def decode_escapes(body: str) -> bytes:
    """문자열 / 문자 상수 안의 \\n \\t \\0 \\\\ \\" \\xHH \\NNN 등을 바이트로"""
    out = bytearray()
    i = 0
    while i < len(body):
        c = body[i]
        if c != "\\":
            out += c.encode("utf-8")
            i += 1
            continue
        i += 1
        if i >= len(body):
            raise AsmError("문자열이 '\\' 로 끝남")
        c = body[i]
        if c in "xX":                                   # \xHH
            m = re.match(r"[0-9a-fA-F]{1,2}", body[i + 1:])
            if not m:
                raise AsmError("잘못된 \\x 이스케이프")
            out.append(int(m.group(0), 16))
            i += 1 + len(m.group(0))
        elif c in "01234567":                           # \N, \NN, \NNN (8진수)
            m = re.match(r"[0-7]{1,3}", body[i:])
            out.append(int(m.group(0), 8) & 0xFF)
            i += len(m.group(0))
        elif c in ESCAPES:
            out.append(ESCAPES[c])
            i += 1
        else:                                           # 모르는 이스케이프는 그 글자 그대로
            out += c.encode("utf-8")
            i += 1
    return bytes(out)


def parse_string(arg: str) -> bytes:
    s = arg.strip()
    if len(s) < 2 or s[0] != '"' or s[-1] != '"':
        raise AsmError(f"문자열 상수가 와야 함: {arg.strip()}")
    return decode_escapes(s[1:-1])


# ===========================================================================
# 줄 분석: 주석 제거, 라벨, 피연산자 나누기 (따옴표 안의 # , 는 건드리지 않는다)
# ===========================================================================
def strip_comment(line: str) -> str:
    q = None
    i = 0
    while i < len(line):
        c = line[i]
        if q:
            if c == "\\":
                i += 2
                continue
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "#":
            return line[:i]
        i += 1
    return line


def split_operands(s: str) -> list[str]:
    s = s.strip()
    if not s:
        return []
    out, cur, q, depth, i = [], [], None, 0, 0
    while i < len(s):
        c = s[i]
        if q:
            cur.append(c)
            if c == "\\" and i + 1 < len(s):
                cur.append(s[i + 1])
                i += 2
                continue
            if c == q:
                q = None
        elif c in "\"'":
            q = c
            cur.append(c)
        elif c == "(":
            depth += 1
            cur.append(c)
        elif c == ")":
            depth -= 1
            cur.append(c)
        elif c == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur).strip())
    return out


# ===========================================================================
# 수식 계산기
#   숫자 : 10진수, 0x 16진수, 0b 2진수, 'A' 문자 상수 (이스케이프 포함)
#   이름 : .equ 상수, 라벨, 미리 정의된 심볼
#   연산 : 단항 - + ~,  * / % << >>,  | & ^,  + -   (GNU as 와 같은 우선순위)
#          높음: * / % << >>   중간: | & ^   낮음: + -     괄호 ( ) 사용 가능
# ===========================================================================
TOKEN_RE = re.compile(r"""\s*(?:
      (?P<num>0[xX][0-9a-fA-F]+|0[bB][01]+|[0-9]+)
    | (?P<chr>'(?:\\[xX][0-9a-fA-F]{1,2}|\\[0-7]{1,3}|\\.|[^\\'])')
    | (?P<id>[A-Za-z_.$][A-Za-z0-9_.$]*)
    | (?P<op><<|>>|[-+*/%&|^~()])
    )""", re.X)

BINOP_LEVELS = [("+", "-"), ("|", "&", "^"), ("*", "/", "%", "<<", ">>")]


def tokenize(text: str) -> list[tuple[str, object]]:
    toks, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        m = TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise AsmError(f"수식을 해석할 수 없음: '{text.strip()}' (위치 {pos + 1})")
        pos = m.end()
        if m.group("num"):
            t = m.group("num")
            if t[:2] in ("0x", "0X"):
                v = int(t, 16)
            elif t[:2] in ("0b", "0B"):
                v = int(t[2:], 2)
            else:
                v = int(t, 10)
            toks.append(("num", v))
        elif m.group("chr"):
            b = decode_escapes(m.group("chr")[1:-1])
            if len(b) != 1:
                raise AsmError(f"문자 상수는 한 글자여야 함: {m.group('chr')}")
            toks.append(("num", b[0]))
        elif m.group("id"):
            toks.append(("id", m.group("id")))
        else:
            toks.append(("op", m.group("op")))
    return toks


class ExprParser:
    """lookup(name) -> (값, 주소인가) 를 받아 (값, 주소가 섞였는가) 를 돌려준다"""

    def __init__(self, text: str, lookup):
        self.text = text.strip()
        if not self.text:
            raise AsmError("값이 비어 있음")
        self.toks = tokenize(text)
        self.i = 0
        self.lookup = lookup
        self.is_addr = False

    def parse(self) -> tuple[int, bool]:
        v = self.binary(0)
        if self.i != len(self.toks):
            raise AsmError(f"수식을 해석할 수 없음: '{self.text}'")
        return v, self.is_addr

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def binary(self, level: int) -> int:
        if level == len(BINOP_LEVELS):
            return self.unary()
        v = self.binary(level + 1)
        while True:
            kind, op = self.peek()
            if kind != "op" or op not in BINOP_LEVELS[level]:
                return v
            self.i += 1
            r = self.binary(level + 1)
            v = self.apply(op, v, r)

    def apply(self, op: str, a: int, b: int) -> int:
        if op == "+": return a + b
        if op == "-": return a - b
        if op == "*": return a * b
        if op in ("/", "%"):
            if b == 0:
                raise AsmError(f"0 으로 나눔: '{self.text}'")
            q = abs(a) // abs(b)
            if (a < 0) != (b < 0):
                q = -q                      # C 처럼 0 방향으로 자른다
            return q if op == "/" else a - q * b
        if op == "<<": return a << (b & 63)
        if op == ">>": return a >> (b & 63)
        if op == "|": return a | b
        if op == "&": return a & b
        if op == "^": return a ^ b
        raise AsmError(f"알 수 없는 연산자 {op}")

    def unary(self) -> int:
        kind, val = self.peek()
        if kind == "op" and val in ("-", "+", "~"):
            self.i += 1
            v = self.unary()
            return -v if val == "-" else (~v if val == "~" else v)
        if kind == "op" and val == "(":
            self.i += 1
            v = self.binary(0)
            if self.peek() != ("op", ")"):
                raise AsmError(f"괄호가 닫히지 않음: '{self.text}'")
            self.i += 1
            return v
        if kind == "num":
            self.i += 1
            return val
        if kind == "id":
            self.i += 1
            v, is_addr = self.lookup(val)
            self.is_addr |= is_addr
            return v
        raise AsmError(f"수식을 해석할 수 없음: '{self.text}'")


# ===========================================================================
# 인코딩 (6 포맷)
# ===========================================================================
def enc_r(f7, rs2, rs1, f3, rd, op):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def enc_i(imm, rs1, f3, rd, op):
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def enc_s(imm, rs2, rs1, f3, op):
    imm &= 0xFFF
    return ((imm >> 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | ((imm & 0x1F) << 7) | op


def enc_b(off, rs2, rs1, f3, op):
    o = off & 0x1FFF
    return ((((o >> 12) & 1) << 31) | (((o >> 5) & 0x3F) << 25) | (rs2 << 20) | (rs1 << 15)
            | (f3 << 12) | (((o >> 1) & 0xF) << 8) | (((o >> 11) & 1) << 7) | op)


def enc_u(imm20, rd, op):
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | op


def enc_j(off, rd, op):
    o = off & 0x1FFFFF
    return ((((o >> 20) & 1) << 31) | (((o >> 1) & 0x3FF) << 21) | (((o >> 11) & 1) << 20)
            | (((o >> 12) & 0xFF) << 12) | (rd << 7) | op)


def hi_lo(v: int) -> tuple[int, int]:
    """32비트 값 v 를 lui/auipc 의 hi(20비트) 와 addi 의 lo(-2048..2047) 로 나눈다"""
    s = to_s32(v)
    hi = (s + 0x800) >> 12                 # 산술 시프트 (lo 가 음수가 되는 만큼 보정)
    lo = s - (hi << 12)
    return hi & 0xFFFFF, lo


# ===========================================================================
# 자료 구조
# ===========================================================================
@dataclass
class Stmt:
    lineno: int
    text: str                     # 원본 줄 (줄바꿈 제외)
    labels: list[str]
    op: str | None                # 소문자로 바꾼 명령 / 지시어 (없으면 None)
    args: list[str]
    section: str = "text"
    offset: int = 0
    size: int = 0
    long_li: bool = False         # li 가 2 명령(lui+addi) 인가
    bad: bool = False             # Pass 1 에서 이미 오류를 보고했는가
    rows: list = field(default_factory=list)   # 리스팅 줄들


@dataclass
class Diag:
    level: str                    # "오류" / "경고"
    lineno: int
    msg: str
    text: str


# ===========================================================================
# 어셈블러
# ===========================================================================
class Assembler:
    def __init__(self, source: str, filename: str = "<input>"):
        self.filename = filename
        self.src_lines = source.splitlines()
        self.diags: list[Diag] = []
        self.stmts: list[Stmt] = []
        self.equs: dict[str, tuple[str, int]] = {}         # 이름 -> (수식, 줄)
        self.equ_cache: dict[str, tuple[int, bool]] = {}
        self.equ_busy: set[str] = set()
        self.labels: dict[str, tuple[str, int, int]] = {}  # 이름 -> (영역, 오프셋, 줄)
        self.globls: dict[str, int] = {}
        self.size = {s: 0 for s in SECTIONS}
        self.max_align = {s: 1 for s in SECTIONS}
        self.base: dict[str, int] | None = None           # 배치가 끝나면 영역별 시작 주소
        self.pass1 = True
        self.image: dict[str, bytearray] = {}

    # ---------------------------------------------------------------- 진단
    def error(self, st: Stmt | None, msg: str):
        self.diags.append(Diag("오류", st.lineno if st else 0, msg, st.text if st else ""))

    def warn(self, st: Stmt | None, msg: str):
        self.diags.append(Diag("경고", st.lineno if st else 0, msg, st.text if st else ""))

    @property
    def errors(self) -> list[Diag]:
        return [d for d in self.diags if d.level == "오류"]

    def format_diags(self) -> str:
        out = []
        for d in sorted(self.diags, key=lambda d: d.lineno):
            out.append(f"{self.filename}:{d.lineno}: {d.level}: {d.msg}")
            if d.text.strip():
                out.append(f"    {d.text.strip()}")
        return "\n".join(out)

    # ---------------------------------------------------------------- 심볼
    def label_addr(self, name: str) -> int:
        sec, off, _ = self.labels[name]
        return self.base[sec] + off

    def lookup(self, name: str) -> tuple[int, bool]:
        if name in self.equs:
            return self.equ_value(name)
        if name in PREDEF_CONST:
            return PREDEF_CONST[name], True
        if name in PREDEF_LAYOUT:
            if self.base is None:
                raise Unresolved(name)
            return {"_data_start": self.base["data"], "_bss_start": self.base["bss"],
                    "_bss_end": self.base["bss"] + self.size["bss"]}[name], True
        if name in self.labels:
            if self.base is None:
                raise Unresolved(name)
            return self.label_addr(name), True
        if name.lower() in REGS:
            raise AsmError(f"레지스터 '{name}' 이(가) 올 수 없는 자리 (즉시값/라벨이 와야 함)")
        if self.pass1:
            raise Unresolved(name)           # 뒤에서 정의될 라벨일 수 있다
        raise AsmError(f"미정의 심볼: '{name}'")

    def equ_value(self, name: str) -> tuple[int, bool]:
        if name in self.equ_cache:
            return self.equ_cache[name]
        if name in self.equ_busy:
            raise AsmError(f".equ '{name}' 이(가) 자기 자신을 참조함 (순환 정의)")
        expr, _ = self.equs[name]
        self.equ_busy.add(name)
        try:
            v = ExprParser(expr, self.lookup).parse()
        finally:
            self.equ_busy.discard(name)
        self.equ_cache[name] = v
        return v

    def eval(self, expr: str) -> tuple[int, bool]:
        return ExprParser(expr, self.lookup).parse()

    def const(self, expr: str) -> int:
        return self.eval(expr)[0]

    # ---------------------------------------------------------------- 피연산자
    @staticmethod
    def reg(s: str) -> int:
        r = REGS.get(s.strip().lower())
        if r is None:
            raise AsmError(f"잘못된 레지스터: '{s.strip()}'")
        return r

    def mem(self, s: str) -> tuple[int, int]:
        """imm(rs1) → (imm, rs1).  imm 생략 시 0"""
        m = MEM_RE.match(s.strip())
        if not m or m.group(2).lower() not in REGS:
            raise AsmError(f"메모리 피연산자는 imm(rs1) 형식이어야 함: '{s.strip()}'")
        off = self.const(m.group(1)) if m.group(1).strip() else 0
        return off, self.reg(m.group(2))

    def csr(self, s: str) -> int:
        name = s.strip().lower()
        if name in CSRS:
            return CSRS[name]
        return check_range(self.const(s), 0, 0xFFF, "CSR 번호")

    @staticmethod
    def nargs(args: list[str], *counts: int):
        if len(args) not in counts:
            want = " 또는 ".join(str(c) for c in counts)
            raise AsmError(f"피연산자 개수가 틀림: {want}개가 필요한데 {len(args)}개")

    # ================================================================ Pass 0
    def parse_lines(self):
        for n, raw in enumerate(self.src_lines, 1):
            line = strip_comment(raw)
            labels = []
            while True:
                m = LABEL_RE.match(line)
                if not m:
                    break
                labels.append(m.group(1))
                line = line[m.end():]
            line = line.strip()
            op, args = None, []
            if line:
                parts = line.split(None, 1)
                op = parts[0].lower()
                args = split_operands(parts[1]) if len(parts) > 1 else []
            st = Stmt(n, raw.rstrip("\r\n"), labels, op, args)
            self.stmts.append(st)
            if op in (".equ", ".set"):
                self.collect_equ(st)
            elif op in (".globl", ".global"):
                for a in args:
                    if not IDENT_RE.match(a):
                        self.error(st, f".globl 뒤에 올바른 이름이 와야 함: '{a}'")
                    else:
                        self.globls.setdefault(a, n)

    def collect_equ(self, st: Stmt):
        if len(st.args) != 2:
            self.error(st, ".equ 형식: .equ NAME, value")
            st.bad = True
            return
        name, expr = st.args
        if not IDENT_RE.match(name):
            self.error(st, f".equ 이름이 올바르지 않음: '{name}'")
        elif name in PREDEFINED:
            self.error(st, f"'{name}' 은(는) 미리 정의된 심볼이라 다시 정의할 수 없음")
        elif name in self.equs:
            self.error(st, f".equ '{name}' 재정의 불가 (처음 정의: {self.equs[name][1]}번 줄)")
        elif name.lower() in REGS:
            self.error(st, f"레지스터 이름 '{name}' 은(는) .equ 이름으로 쓸 수 없음")
        else:
            self.equs[name] = (expr, st.lineno)
            return
        st.bad = True

    # ================================================================ Pass 1
    def pass_one(self):
        self.pass1 = True
        sec = "text"
        loc = {s: 0 for s in SECTIONS}
        for st in self.stmts:
            for lab in st.labels:
                self.define_label(st, lab, sec, loc[sec])
            st.section, st.offset = sec, loc[sec]
            if st.op is None or st.bad:
                continue
            try:
                if st.op in (".text", ".data", ".bss"):
                    if st.args:
                        raise AsmError(f"{st.op} 뒤에는 피연산자가 오지 않음")
                    sec = st.op[1:]
                    st.section, st.offset = sec, loc[sec]
                    continue
                st.size = self.size_of(st, sec, loc[sec])
            except AsmError as e:
                self.error(st, str(e))
                st.bad = True
                st.size = 0
            loc[sec] += st.size
        self.size = loc

    def define_label(self, st: Stmt, lab: str, sec: str, off: int):
        if lab in self.labels:
            self.error(st, f"중복 라벨: '{lab}' (처음 정의: {self.labels[lab][2]}번 줄)")
        elif lab in self.equs:
            self.error(st, f"'{lab}' 은(는) 이미 .equ 로 정의된 이름")
        elif lab in PREDEFINED:
            self.error(st, f"'{lab}' 은(는) 미리 정의된 심볼이라 라벨로 쓸 수 없음")
        elif lab.lower() in REGS:
            self.error(st, f"레지스터 이름 '{lab}' 은(는) 라벨로 쓸 수 없음")
        else:
            self.labels[lab] = (sec, off, st.lineno)

    def pass1_value(self, expr: str):
        """Pass 1 에서 값을 알 수 있으면 (값, 주소인가), 아직 모르면 None"""
        try:
            return self.eval(expr)
        except Unresolved:
            return None

    def size_of(self, st: Stmt, sec: str, loc: int) -> int:
        op, args = st.op, st.args
        if op.startswith("."):
            return self.directive_size(st, sec, loc)
        if op not in ALL_INSTRS:
            raise AsmError(f"알 수 없는(지원하지 않는) 명령: '{op}'")
        if sec == "bss":
            raise AsmError(".bss 영역에는 명령을 둘 수 없음")
        if loc % 4:
            self.warn(st, f"명령이 4바이트 경계에 있지 않음 (오프셋 {loc}) — .align 2 를 넣으세요")
        if op == "la":
            return 8
        if op == "li":
            # 값을 지금 알고, 주소가 아니고, 12비트에 들어가면 1명령. 그 밖에는 항상 2명령
            if len(args) == 2:
                try:
                    r = self.pass1_value(args[1])
                except AsmError:
                    r = None                     # 오류는 Pass 2 에서 보고
                if r is not None and not r[1] and -2048 <= to_s32(r[0]) <= 2047 \
                        and -(1 << 31) <= r[0] < (1 << 32):
                    return 4
            st.long_li = True
            return 8
        return 4

    def directive_size(self, st: Stmt, sec: str, loc: int) -> int:
        op, args = st.op, st.args
        if op not in DIRECTIVES:
            raise AsmError(f"알 수 없는(지원하지 않는) 지시어: '{op}'")
        if op in (".equ", ".set", ".globl", ".global"):
            return 0
        if op in DATA_DIRECTIVES and sec == "bss":
            raise AsmError(f".bss 영역에는 값을 넣는 지시어({op})를 쓸 수 없음 (.space 만 허용)")
        if op in (".byte", ".half", ".word"):
            if not args or any(a == "" for a in args):
                raise AsmError(f"{op} 뒤에 값이 필요함")
            unit = {".byte": 1, ".half": 2, ".word": 4}[op]
            if unit > 1 and loc % unit:
                self.warn(st, f"{op} 데이터가 {unit}의 배수 주소에 있지 않음 — .align 을 넣으세요")
            return unit * len(args)
        if op in (".ascii", ".asciz"):
            if not args:
                raise AsmError(f"{op} 뒤에 문자열이 필요함")
            n = sum(len(parse_string(a)) for a in args)
            return n + (len(args) if op == ".asciz" else 0)
        if op == ".space":
            self.nargs(args, 1)
            r = self.pass1_value(args[0])
            if r is None:
                raise AsmError(f".space 의 크기는 앞에서 정한 상수여야 함: '{args[0]}'")
            return check_range(r[0], 0, 1 << 24, ".space 크기")
        if op == ".align":
            self.nargs(args, 1)
            r = self.pass1_value(args[0])
            if r is None:
                raise AsmError(f".align 의 값은 상수여야 함: '{args[0]}'")
            k = check_range(r[0], 0, 12, ".align 값")
            a = 1 << k
            self.max_align[sec] = max(self.max_align[sec], a)
            return (a - loc % a) % a
        raise AsmError(f"처리하지 못한 지시어 {op}")

    # ================================================================ 배치
    def do_layout(self):
        t = TEXT_START
        d = align_up(t + self.size["text"], max(SECTION_ALIGN, self.max_align["data"]))
        b = align_up(d + self.size["data"], max(SECTION_ALIGN, self.max_align["bss"]))
        self.base = {"text": t, "data": d, "bss": b}

    # ================================================================ Pass 2
    def pass_two(self):
        self.pass1 = False
        self.equ_cache.clear()
        self.image = {s: bytearray(self.size[s]) for s in ("text", "data")}
        for name, ln in self.globls.items():
            if name not in self.labels and name not in self.equs and name not in PREDEFINED:
                self.warn(Stmt(ln, self.src_lines[ln - 1], [], None, []),
                          f".globl '{name}' 이(가) 정의되지 않음")
        for name, (expr, ln) in self.equs.items():      # .equ 값 자체의 오류 확인
            try:
                self.equ_value(name)
            except AsmError as e:
                self.error(Stmt(ln, self.src_lines[ln - 1], [], None, []), str(e))
        for st in self.stmts:
            if st.op is None or st.bad or st.op in (".text", ".data", ".bss", ".equ",
                                                     ".set", ".globl", ".global"):
                continue
            addr = self.base[st.section] + st.offset
            try:
                if st.op.startswith("."):
                    data, rows = self.emit_directive(st, addr)
                else:
                    data, rows = self.emit_instr(st, addr)
            except AsmError as e:
                self.error(st, str(e))
                continue
            if len(data) != st.size:              # Pass 1 과 Pass 2 의 크기가 같아야 한다
                self.error(st, f"내부 오류: 크기 불일치 (pass1 {st.size}, pass2 {len(data)})")
                continue
            st.rows = rows
            if st.section != "bss":
                self.image[st.section][st.offset:st.offset + len(data)] = data

    # ---------------------------------------------------------------- 지시어 기록
    def emit_directive(self, st: Stmt, addr: int):
        op, args = st.op, st.args
        if op in (".byte", ".half", ".word"):
            unit, fmt, lo, hi = {".byte": (1, "<B", -128, 255),
                                 ".half": (2, "<H", -32768, 65535),
                                 ".word": (4, "<I", -(1 << 31), (1 << 32) - 1)}[op]
            data = bytearray()
            for a in args:
                v = check_range(self.const(a), lo, hi, f"{op} 값")
                data += struct.pack(fmt, v & ((1 << (8 * unit)) - 1))
            return bytes(data), self.data_rows(addr, data, unit)
        if op in (".ascii", ".asciz"):
            data = b"".join(parse_string(a) + (b"\0" if op == ".asciz" else b"") for a in args)
            return data, self.data_rows(addr, data, 1)
        if op in (".space", ".align"):
            data = bytes(st.size)
            if st.size == 0:
                return data, []
            note = (f"(.bss {st.size} 바이트 예약)" if st.section == "bss"
                    else f"({st.size} 바이트 0 채움)")
            return data, [(addr, "", note)]
        raise AsmError(f"처리하지 못한 지시어 {op}")

    @staticmethod
    def data_rows(addr: int, data: bytes, unit: int):
        rows = []
        for i in range(0, len(data), 4):
            chunk = data[i:i + 4]
            rows.append((addr + i, " ".join(f"{b:02X}" for b in chunk), ""))
        return rows

    # ---------------------------------------------------------------- 명령 인코딩
    def emit_instr(self, st: Stmt, pc: int):
        words = self.expand(st, pc)
        data = b"".join(struct.pack("<I", w) for w, _ in words)
        rows = [(pc + 4 * i, f"{w:08X}", txt) for i, (w, txt) in enumerate(words)]
        return data, rows

    # 실제 명령 하나씩 만드는 함수들 → (32비트 워드, 리스팅용 텍스트)
    @staticmethod
    def R(n):
        return ABI_NAME[n]

    def i_r(self, op, rd, rs1, rs2):
        f7, f3 = OP_R[op]
        return enc_r(f7, rs2, rs1, f3, rd, 0b0110011), f"{op} {self.R(rd)}, {self.R(rs1)}, {self.R(rs2)}"

    def i_arith(self, op, rd, rs1, imm):
        check_range(imm, -2048, 2047, f"{op} 의 즉시값")
        return enc_i(imm, rs1, OP_IARITH[op], rd, 0b0010011), f"{op} {self.R(rd)}, {self.R(rs1)}, {imm}"

    def i_shift(self, op, rd, rs1, sh):
        check_range(sh, 0, 31, f"{op} 의 시프트 양")
        f7, f3 = OP_SHIFT[op]
        return enc_i((f7 << 5) | sh, rs1, f3, rd, 0b0010011), f"{op} {self.R(rd)}, {self.R(rs1)}, {sh}"

    def i_load(self, op, rd, off, rs1):
        check_range(off, -2048, 2047, f"{op} 의 오프셋")
        return enc_i(off, rs1, OP_LOAD[op], rd, 0b0000011), f"{op} {self.R(rd)}, {off}({self.R(rs1)})"

    def i_store(self, op, rs2, off, rs1):
        check_range(off, -2048, 2047, f"{op} 의 오프셋")
        return enc_s(off, rs2, rs1, OP_STORE[op], 0b0100011), f"{op} {self.R(rs2)}, {off}({self.R(rs1)})"

    def i_branch(self, op, rs1, rs2, off, pc):
        if off % 2:
            raise AsmError(f"분기 오프셋 {off} 이(가) 홀수임 (2의 배수여야 함)")
        check_range(off, -4096, 4094, f"{op} 분기 거리")
        return (enc_b(off, rs2, rs1, OP_BRANCH[op], 0b1100011),
                f"{op} {self.R(rs1)}, {self.R(rs2)}, 0x{(pc + off) & 0xFFFFFFFF:08x}")

    def i_jal(self, rd, off, pc):
        if off % 2:
            raise AsmError(f"jal 오프셋 {off} 이(가) 홀수임 (2의 배수여야 함)")
        check_range(off, -(1 << 20), (1 << 20) - 2, "jal 점프 거리")
        return enc_j(off, rd, 0b1101111), f"jal {self.R(rd)}, 0x{(pc + off) & 0xFFFFFFFF:08x}"

    def i_jalr(self, rd, rs1, off):
        check_range(off, -2048, 2047, "jalr 의 오프셋")
        return enc_i(off, rs1, 0, rd, 0b1100111), f"jalr {self.R(rd)}, {off}({self.R(rs1)})"

    def i_u(self, op, rd, imm20):
        check_range(imm20, -(1 << 19), (1 << 20) - 1, f"{op} 의 20비트 즉시값")
        opc = 0b0110111 if op == "lui" else 0b0010111
        return enc_u(imm20, rd, opc), f"{op} {self.R(rd)}, 0x{imm20 & 0xFFFFF:x}"

    def i_csr(self, op, rd, csr, src):
        f3 = OP_CSR[op]
        if op.endswith("i"):
            check_range(src, 0, 31, f"{op} 의 5비트 상수")
            s = str(src)
        else:
            s = self.R(src)
        name = CSR_NAME.get(csr, f"0x{csr:x}")
        return enc_i(csr, src, f3, rd, 0b1110011), f"{op} {self.R(rd)}, {name}, {s}"

    def target(self, expr: str, pc: int) -> int:
        """분기·점프 대상 → PC 상대 오프셋.
        라벨(주소)이 들어간 수식은 '대상 주소' 로, 숫자만 있는 수식은 '오프셋' 그대로 본다."""
        v, is_addr = self.eval(expr)
        return v - pc if is_addr else v

    def expand(self, st: Stmt, pc: int) -> list[tuple[int, str]]:
        op, A = st.op, st.args
        nargs, reg, const = self.nargs, self.reg, self.const

        # ---------------- 실제 명령 ----------------
        if op in OP_R:
            nargs(A, 3)
            return [self.i_r(op, reg(A[0]), reg(A[1]), reg(A[2]))]
        if op in OP_IARITH:
            nargs(A, 3)
            return [self.i_arith(op, reg(A[0]), reg(A[1]), const(A[2]))]
        if op in OP_SHIFT:
            nargs(A, 3)
            return [self.i_shift(op, reg(A[0]), reg(A[1]), const(A[2]))]
        if op in OP_LOAD:
            nargs(A, 2)
            off, rs1 = self.mem(A[1])
            return [self.i_load(op, reg(A[0]), off, rs1)]
        if op in OP_STORE:
            nargs(A, 2)
            off, rs1 = self.mem(A[1])
            return [self.i_store(op, reg(A[0]), off, rs1)]
        if op in OP_BRANCH:
            nargs(A, 3)
            return [self.i_branch(op, reg(A[0]), reg(A[1]), self.target(A[2], pc), pc)]
        if op in ("lui", "auipc"):
            nargs(A, 2)
            return [self.i_u(op, reg(A[0]), const(A[1]))]
        if op == "jal":
            nargs(A, 1, 2)
            if len(A) == 1:                                  # jal label  ≡ jal ra, label
                return [self.i_jal(1, self.target(A[0], pc), pc)]
            return [self.i_jal(reg(A[0]), self.target(A[1], pc), pc)]
        if op == "jalr":
            nargs(A, 1, 2, 3)
            if len(A) == 1:                                  # jalr rs  ≡ jalr ra, 0(rs)
                return [self.i_jalr(1, reg(A[0]), 0)]
            if len(A) == 3:                                  # jalr rd, rs1, imm
                return [self.i_jalr(reg(A[0]), reg(A[1]), const(A[2]))]
            if A[1].strip().lower() in REGS:                 # jalr rd, rs1
                return [self.i_jalr(reg(A[0]), reg(A[1]), 0)]
            off, rs1 = self.mem(A[1])                        # jalr rd, imm(rs1)
            return [self.i_jalr(reg(A[0]), rs1, off)]
        if op in OP_CSR:
            nargs(A, 3)
            src = const(A[2]) if op.endswith("i") else reg(A[2])
            return [self.i_csr(op, reg(A[0]), self.csr(A[1]), src)]
        if op in OP_FIXED:
            nargs(A, 0)
            return [(OP_FIXED[op], op)]

        # ---------------- 가상 명령 ----------------
        if op == "nop":
            nargs(A, 0)
            return [self.i_arith("addi", 0, 0, 0)]
        if op == "li":
            nargs(A, 2)
            rd = reg(A[0])
            v = check_range(const(A[1]), -(1 << 31), (1 << 32) - 1, "li 의 값")
            if not st.long_li:
                return [self.i_arith("addi", rd, 0, to_s32(v))]
            hi, lo = hi_lo(v)
            return [self.i_u("lui", rd, hi), self.i_arith("addi", rd, rd, lo)]
        if op == "la":
            nargs(A, 2)
            rd = reg(A[0])
            hi, lo = hi_lo(const(A[1]) - pc)               # auipc 의 PC 기준
            return [self.i_u("auipc", rd, hi), self.i_arith("addi", rd, rd, lo)]
        if op == "mv":
            nargs(A, 2)
            return [self.i_arith("addi", reg(A[0]), reg(A[1]), 0)]
        if op == "not":
            nargs(A, 2)
            return [self.i_arith("xori", reg(A[0]), reg(A[1]), -1)]
        if op == "neg":
            nargs(A, 2)
            return [self.i_r("sub", reg(A[0]), 0, reg(A[1]))]
        if op == "seqz":
            nargs(A, 2)
            return [self.i_arith("sltiu", reg(A[0]), reg(A[1]), 1)]
        if op == "snez":
            nargs(A, 2)
            return [self.i_r("sltu", reg(A[0]), 0, reg(A[1]))]
        if op == "sltz":
            nargs(A, 2)
            return [self.i_r("slt", reg(A[0]), reg(A[1]), 0)]
        if op == "sgtz":
            nargs(A, 2)
            return [self.i_r("slt", reg(A[0]), 0, reg(A[1]))]
        if op == "j":
            nargs(A, 1)
            return [self.i_jal(0, self.target(A[0], pc), pc)]
        if op == "jr":
            nargs(A, 1)
            return [self.i_jalr(0, reg(A[0]), 0)]
        if op == "call":
            nargs(A, 1)
            return [self.i_jal(1, self.target(A[0], pc), pc)]
        if op == "tail":
            nargs(A, 1)
            return [self.i_jal(0, self.target(A[0], pc), pc)]
        if op == "ret":
            nargs(A, 0)
            return [self.i_jalr(0, 1, 0)]
        if op in PSEUDO_BRANCH_Z:
            nargs(A, 2)
            real, rs_first = PSEUDO_BRANCH_Z[op]
            rs = reg(A[0])
            a, b = (rs, 0) if rs_first else (0, rs)
            return [self.i_branch(real, a, b, self.target(A[1], pc), pc)]
        if op in PSEUDO_BRANCH_SWAP:
            nargs(A, 3)
            return [self.i_branch(PSEUDO_BRANCH_SWAP[op], reg(A[1]), reg(A[0]),
                                  self.target(A[2], pc), pc)]
        if op == "csrr":
            nargs(A, 2)
            return [self.i_csr("csrrs", reg(A[0]), self.csr(A[1]), 0)]
        if op in PSEUDO_CSR:
            nargs(A, 2)
            real, is_imm = PSEUDO_CSR[op]
            src = const(A[1]) if is_imm else reg(A[1])
            return [self.i_csr(real, 0, self.csr(A[0]), src)]
        raise AsmError(f"알 수 없는(지원하지 않는) 명령: '{op}'")

    # ================================================================ 전체 실행
    def assemble(self) -> bool:
        self.parse_lines()
        self.pass_one()
        self.do_layout()
        self.pass_two()
        return not self.errors

    # ---------------------------------------------------------------- 결과물
    def binary(self) -> bytes:
        """text ‖ 0 패딩 ‖ data.  파일 끝 = data 끝 (.bss 는 포함하지 않음)"""
        text = bytes(self.image["text"])
        if self.size["data"] == 0:
            return text
        pad = self.base["data"] - (TEXT_START + len(text))
        return text + bytes(pad) + bytes(self.image["data"])

    def symbols(self) -> list[tuple[str, int, str, bool]]:
        """(이름, 값, 종류, 전역인가)   종류: T/D/B = 라벨의 영역, '=' = .equ, 'P' = 미리 정의"""
        out = []
        for name, (sec, off, _) in self.labels.items():
            out.append((name, self.base[sec] + off, sec[0].upper(), name in self.globls))
        for name in self.equs:
            try:
                v = self.equ_value(name)[0] & 0xFFFFFFFF
            except AsmError:
                continue
            out.append((name, v, "=", name in self.globls))
        for name in sorted(PREDEFINED):
            out.append((name, self.lookup(name)[0], "P", False))
        return out

    def listing(self) -> str:
        L = []
        L.append(f"; rvasm listing — {os.path.basename(self.filename)}")
        L.append(f"; .text  0x{self.base['text']:08X} - 0x{self.base['text'] + self.size['text']:08X}"
                 f"  ({self.size['text']} bytes)")
        L.append(f"; .data  0x{self.base['data']:08X} - 0x{self.base['data'] + self.size['data']:08X}"
                 f"  ({self.size['data']} bytes)")
        L.append(f"; .bss   0x{self.base['bss']:08X} - 0x{self.base['bss'] + self.size['bss']:08X}"
                 f"  ({self.size['bss']} bytes, 파일에 없음)")
        L.append(f"; 이미지 크기 {len(self.binary())} bytes, 0x{TEXT_START:08X} 에 로드")
        L.append("")
        L.append(f"{'ADDR':8}  {'CODE':11}  {'INSTRUCTION / DATA':32}  {'LINE':>5}  SOURCE")
        L.append("-" * 100)

        def put(addr, code, ins, st, first):
            a = f"{addr:08X}" if addr is not None else " " * 8
            ln = f"{st.lineno:5d}" if first else " " * 5
            src = st.text.expandtabs(8) if first else ""
            L.append(f"{a}  {code:11}  {ins:32}  {ln}  {src}".rstrip())

        for sec in SECTIONS:
            group = [st for st in self.stmts if st.section == sec]
            if not group or (sec != "text" and self.size[sec] == 0
                             and not any(st.labels or st.op for st in group)):
                continue
            if sec == "data" and self.size["data"]:
                pad = self.base["data"] - (TEXT_START + self.size["text"])
                if pad:
                    L.append(f"{TEXT_START + self.size['text']:08X}  {'':11}  "
                             f"{'(패딩 %d 바이트, 0)' % pad}")
            if sec == "bss" and self.size["bss"]:
                L.append(f"{'':8}  {'':11}  (여기부터 .bss — 파일에 기록하지 않음)")
            for st in group:
                if st.rows:
                    for i, (addr, code, ins) in enumerate(st.rows):
                        put(addr, code, ins, st, i == 0)
                else:
                    addr = self.base[st.section] + st.offset if (st.labels or st.op) else None
                    if st.op in (".equ", ".set", ".globl", ".global", ".text", ".data", ".bss"):
                        addr = None
                    put(addr, "", "", st, True)
        L.append("")
        L.append("SYMBOLS   (T/D/B = 라벨의 영역, = : .equ 상수, P : 미리 정의된 심볼, G : .globl)")
        L.append("-" * 60)
        for name, v, kind, g in sorted(self.symbols(), key=lambda s: (s[2] == "P", s[2] == "=", s[1], s[0])):
            L.append(f"{name:24} {v & 0xFFFFFFFF:08X}  {kind} {'G' if g else ''}".rstrip())
        return "\n".join(L) + "\n"


# ===========================================================================
# ELF 포장 (CPUlator 의 File > Load ELF 용. 진입점 PC 와 심볼이 함께 들어간다)
#   PT_LOAD 하나: 파일의 .bin 바이트를 그대로 0x00010000 에 싣고, bss 까지 0 으로 채운다
# ===========================================================================
def make_elf(image: bytes, entry: int = TEXT_START, load_addr: int = TEXT_START,
             mem_size: int | None = None, sections=None, symbols=None) -> bytes:
    """image: .bin 바이트.  sections: [(이름, 주소, 크기, 종류)] (종류: text/data/bss)
    symbols: [(이름, 값, 영역이름 또는 None, 전역인가)]"""
    EHDR, PHDR, SHDR = 52, 32, 40
    ALIGN = 0x10                  # 세그먼트 정렬 (p_offset ≡ p_vaddr mod ALIGN)
    mem_size = max(mem_size or len(image), len(image))
    sections = sections or [(".text", load_addr, len(image), "text")]
    symbols = symbols or []
    img_off = 0x60                # ELF 헤더(52) + 프로그램 헤더(32) 뒤, 16바이트 정렬

    # 섹션 문자열 테이블
    shstr = bytearray(b"\0")
    def add_str(tab, s):
        off = len(tab)
        tab += s.encode() + b"\0"
        return off

    sh_entries = [(0, 0, 0, 0, 0, 0, 0, 0, 0, 0)]             # SHN_UNDEF
    sec_index = {}
    for name, addr, size, kind in sections:
        nm = add_str(shstr, name)
        if kind == "bss":
            sh_entries.append((nm, 8, 3, addr, img_off + len(image), size, 0, 0, 16, 0))  # NOBITS, WA
        else:
            flags = 6 if kind == "text" else 3                  # AX / WA
            sh_entries.append((nm, 1, flags, addr, img_off + (addr - load_addr), size, 0, 0,
                               4 if kind == "text" else 16, 0))
        sec_index[kind] = len(sh_entries) - 1

    # 심볼 테이블 (지역 먼저, 전역 나중)
    strtab = bytearray(b"\0")
    syms = [struct.pack("<IIIBBH", 0, 0, 0, 0, 0, 0)]
    ordered = [s for s in symbols if not s[3]] + [s for s in symbols if s[3]]
    first_global = 1 + sum(1 for s in symbols if not s[3])
    for name, value, kind, glob in ordered:
        shndx = sec_index.get(kind, 0xFFF1)                     # 영역 없으면 SHN_ABS
        info = ((1 if glob else 0) << 4) | 0                    # STB_LOCAL/GLOBAL, STT_NOTYPE
        syms.append(struct.pack("<IIIBBH", add_str(strtab, name), value & 0xFFFFFFFF, 0, info, 0, shndx))
    symtab = b"".join(syms)

    body = bytearray(image)
    def append_aligned(blob, a=4):
        while (img_off + len(body)) % a:
            body.append(0)
        off = img_off + len(body)
        body.extend(blob)
        return off

    symtab_nm, strtab_nm, shstr_nm = add_str(shstr, ".symtab"), add_str(shstr, ".strtab"), add_str(shstr, ".shstrtab")
    symtab_off = append_aligned(symtab)
    strtab_idx = len(sh_entries) + 1
    sh_entries.append((symtab_nm, 2, 0, 0, symtab_off, len(symtab), strtab_idx, first_global, 4, 16))
    strtab_off = append_aligned(bytes(strtab), 1)
    sh_entries.append((strtab_nm, 3, 0, 0, strtab_off, len(strtab), 0, 0, 1, 0))
    shstr_off = append_aligned(bytes(shstr), 1)
    sh_entries.append((shstr_nm, 3, 0, 0, shstr_off, len(shstr), 0, 0, 1, 0))
    shoff = append_aligned(b"", 4)

    e_ident = b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8)       # ELF32, LE, v1, SYSV
    ehdr = e_ident + struct.pack("<HHIIIIIHHHHHH", 2, 243, 1, entry, EHDR, shoff, 0,
                                 EHDR, PHDR, 1, SHDR, len(sh_entries), len(sh_entries) - 1)
    phdr = struct.pack("<IIIIIIII", 1, img_off, load_addr, load_addr, len(image), mem_size, 7, ALIGN)
    head = ehdr + phdr
    out = bytearray(head + bytes(img_off - len(head))) + body
    for e in sh_entries:
        out += struct.pack("<IIIIIIIIII", *e)
    return bytes(out)


def assembler_elf(asm: Assembler) -> bytes:
    img = asm.binary()
    secs = [(".text", asm.base["text"], asm.size["text"], "text")]
    if asm.size["data"]:
        secs.append((".data", asm.base["data"], asm.size["data"], "data"))
    if asm.size["bss"]:
        secs.append((".bss", asm.base["bss"], asm.size["bss"], "bss"))
    mem = asm.base["bss"] + asm.size["bss"] - TEXT_START
    syms = [(n, v, {"T": "text", "D": "data", "B": "bss"}[k], g)
            for n, v, k, g in asm.symbols() if k in "TDB"]
    return make_elf(img, mem_size=mem, sections=secs, symbols=syms)


# ===========================================================================
# 명령줄
# ===========================================================================
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="최소 기능 RV32IM(+Zicsr) 어셈블러 → raw binary (0x00010000 로드)")
    ap.add_argument("source", help="어셈블리 소스 파일 (.s)")
    ap.add_argument("-o", "--output", help="출력 .bin 경로 (기본: 소스이름.bin)")
    ap.add_argument("--lst", help="리스팅 파일 경로 (기본: 소스이름.lst)")
    ap.add_argument("--no-lst", action="store_true", help="리스팅 파일을 만들지 않음")
    ap.add_argument("--elf", action="store_true", help="CPUlator 로드용 ELF (소스이름.elf) 도 만든다")
    ap.add_argument("-q", "--quiet", action="store_true", help="성공 메시지를 출력하지 않음")
    a = ap.parse_args(argv)

    try:
        with open(a.source, encoding="utf-8-sig") as f:      # BOM 있는 파일(Windows 메모장)도 허용
            src = f.read()
    except OSError as e:
        print(f"rvasm: 소스를 열 수 없음: {e}", file=sys.stderr)
        return 2

    asm = Assembler(src, a.source)
    ok = asm.assemble()
    if asm.diags:
        print(asm.format_diags(), file=sys.stderr)
    stem = os.path.splitext(a.output or a.source)[0]
    bin_path = a.output or stem + ".bin"
    if not ok:
        n = len(asm.errors)
        print(f"rvasm: 오류 {n}개 — {os.path.basename(bin_path)} 을(를) 만들지 않았습니다", file=sys.stderr)
        for p in (bin_path, stem + ".elf"):          # 예전 결과물이 남아 헷갈리지 않게
            if os.path.exists(p):
                os.remove(p)
        return 1

    img = asm.binary()
    with open(bin_path, "wb") as f:
        f.write(img)
    made = [bin_path]
    if not a.no_lst:
        lst_path = a.lst or stem + ".lst"
        with open(lst_path, "w", encoding="utf-8") as f:
            f.write(asm.listing())
        made.append(lst_path)
    if a.elf:
        with open(stem + ".elf", "wb") as f:
            f.write(assembler_elf(asm))
        made.append(stem + ".elf")
    if not a.quiet:
        print(f"rvasm: {a.source} → {', '.join(made)}")
        print(f"       text {asm.size['text']} B @0x{asm.base['text']:08X}, "
              f"data {asm.size['data']} B @0x{asm.base['data']:08X}, "
              f"bss {asm.size['bss']} B @0x{asm.base['bss']:08X}, 이미지 {len(img)} B")
    return 0


if __name__ == "__main__":
    sys.exit(main())
