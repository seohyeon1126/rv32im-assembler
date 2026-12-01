#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_tests.py — rvasm 자동 검증

  python3 tests/run_tests.py          (저장소 루트에서)

  1. 알려진 인코딩    : 과제 PDF 에 나온 기계어 값과 비교
  2. PDF 리스팅 재현  : PDF '출력 형식' 페이지의 prog.lst 예시와 워드 단위로 비교
  3. 메모리 배치      : .data / .bss 16바이트 정렬, .bss 는 파일에 없음, 미리 정의 심볼 값
  4. 오류 검출        : tests/errors/*.s 의 '# expect:' 문구가 오류 메시지에 나오는지, .bin 을 안 만드는지
  5. 명령 망라        : all_instructions.s 가 CPU 명령 56개와 가상 명령을 모두 쓰는지
  6. LLVM 교차 검증   : examples/*.s, tests/*.s 를 llvm-mc + ld.lld 결과와 바이트 비교 (LLVM 없으면 건너뜀)
  7. ELF              : --elf 결과의 헤더와, 그 안에 실린 바이트가 .bin 과 같은지
"""
from __future__ import annotations

import glob
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import rvasm  # noqa: E402
import llvm_crosscheck  # noqa: E402


def assemble(src: str) -> rvasm.Assembler:
    a = rvasm.Assembler(src, "<test>")
    a.assemble()
    return a


def words(src: str) -> list[int]:
    a = assemble(src)
    if a.errors:
        raise AssertionError(a.format_diags())
    img = a.binary()
    return [int.from_bytes(img[i:i + 4], "little") for i in range(0, a.size["text"], 4)]


class KnownEncodings(unittest.TestCase):
    """과제 PDF 에 적힌 값"""

    def test_pdf_values(self):
        self.assertEqual(words("sw t0, 8(sp)"), [0x00512423])
        self.assertEqual(words("beq a0, a1, 8"), [0x00B50463])          # beq a0, a1, +8
        self.assertEqual(words("nop"), [0x00000013])
        self.assertEqual(words("ecall\nebreak\nfence\nmret\nwfi"),
                         [0x00000073, 0x00100073, 0x0FF0000F, 0x30200073, 0x10500073])

    def test_li_rules(self):
        # li t0, 0x12345FFF → hi = 0x12346, lo = -1 (PDF 예)
        self.assertEqual(words("li t0, 0x12345FFF"), [0x123462B7, 0xFFF28293])
        # 12비트 범위 → addi 1명령
        self.assertEqual(words("li a0, -2048\nli a0, 2047"), [0x80000513, 0x7FF00513])
        # lo == 0 이어도 addi 를 생략하지 않는다
        self.assertEqual(words("li t0, 0xFF200000"), [0xFF2002B7, 0x00028293])

    def test_la_rule(self):
        # PDF 예: PC=0x10008, symbol=0x10400 → auipc t0, 0 ; addi t0, t0, 0x3F8
        src = "nop\nnop\nla t0, sym\n.space 0x400 - 16\nsym: nop"
        w = words(src)
        self.assertEqual(w[2:4], [0x00000297, 0x3F828293])

    def test_branch_backward_and_jal(self):
        w = words("loop: nop\nbne a0, zero, loop\nj loop")
        self.assertEqual(w[1], 0xFE051EE3)       # bne a0, zero, -4
        self.assertEqual(w[2], 0xFF9FF06F)       # jal x0, -8


class PdfListing(unittest.TestCase):
    def test_listing_words(self):
        with open(os.path.join(ROOT, "tests", "pdf_listing.s"), encoding="utf-8") as f:
            a = assemble(f.read())
        self.assertFalse(a.errors, a.format_diags())
        img = a.binary()
        got = [int.from_bytes(img[i:i + 4], "little") for i in range(0, len(img), 4)]
        expect = [0x00040137, 0x00010113, 0xFF2002B7, 0x00028293, 0x00000317, 0x02030313,
                  0x00032383, 0x00138393, 0x00732023, 0x0072A023, 0xFF1FF06F,
                  0x00000000,                    # 패딩
                  0x00000000]                    # count: .word 0
        self.assertEqual([f"{x:08X}" for x in got], [f"{x:08X}" for x in expect])
        syms = {n: (v, k, g) for n, v, k, g in a.symbols()}
        self.assertEqual(syms["_start"], (0x10000, "T", True))
        self.assertEqual(syms["loop"], (0x10018, "T", False))
        self.assertEqual(syms["count"], (0x10030, "D", False))
        self.assertEqual(syms["LEDR"], (0xFF200000, "=", False))


class Layout(unittest.TestCase):
    SRC = """
        .text
_start: nop
        .data
d1:     .byte 1
        .text
text2:  nop                    # 두 번째 .text 는 첫 번째 뒤에 이어 붙는다
        .bss
b1:     .space 10
        .data
d2:     .byte 2
        .align 2
d3:     .word _data_start, _bss_start, _bss_end, _stack_top, TEXT_START
"""

    def test_sections(self):
        a = assemble(self.SRC)
        self.assertFalse(a.errors, a.format_diags())
        s = {n: v for n, v, k, g in a.symbols()}
        self.assertEqual(s["_start"], 0x10000)
        self.assertEqual(s["text2"], 0x10004)
        self.assertEqual(s["_data_start"], 0x10010)          # text 8바이트 → 16 정렬
        self.assertEqual(s["d1"], 0x10010)
        self.assertEqual(s["d2"], 0x10011)
        self.assertEqual(s["d3"], 0x10014)                   # .align 2
        self.assertEqual(s["_bss_start"], 0x10030)           # data 0x10014+20=0x10028 → 0x10030
        self.assertEqual(s["b1"], 0x10030)
        self.assertEqual(s["_bss_end"], 0x1003A)
        img = a.binary()
        self.assertEqual(len(img), 0x28)                     # .bss 는 파일에 없다
        self.assertEqual(img[8:16], bytes(8))                # 패딩은 0
        self.assertEqual(struct.unpack("<5I", img[0x14:0x28]),
                         (0x10010, 0x10030, 0x1003A, 0x40000, 0x10000))

    def test_strings_and_values(self):
        # text 가 비어 있으면 data 는 0x00010000 에서 바로 시작한다
        a = assemble('.data\n.ascii "a\\tb"\n.asciz "x\\n\\0\\\\\\""\n.half 0x1234\n.byte -1')
        self.assertFalse(a.errors, a.format_diags())
        self.assertEqual(a.binary(), b"a\tbx\n\0\\\"\0" + b"\x34\x12" + b"\xff")

    def test_comment_and_char_literals(self):
        # '#' 와 ',' 가 문자/문자열 상수 안에 있어도 주석·구분자로 보지 않는다
        self.assertEqual(words("li a0, '#'   # 주석\nli a1, ','"), [0x02300513, 0x02C00593])

    def test_gnu_precedence(self):
        # GNU as 우선순위: | 가 + 보다 먼저 묶인다 → 1 + (2 | 4) = 7
        self.assertEqual(words("li a0, 1 + 2 | 4"), [0x00700513])
        self.assertEqual(words("li a0, (1 + 2) | 4"), [0x00700513])
        self.assertEqual(words("li a0, 2 * 3 + 1"), [0x00700513])

    def test_no_directive_starts_text(self):
        a = assemble("x: nop")
        self.assertEqual(a.labels["x"][0], "text")


class Errors(unittest.TestCase):
    def test_error_cases(self):
        files = sorted(glob.glob(os.path.join(ROOT, "tests", "errors", "*.s")))
        self.assertGreater(len(files), 20)
        for path in files:
            with self.subTest(os.path.basename(path)):
                with open(path, encoding="utf-8") as f:
                    src = f.read()
                first = src.splitlines()[0]
                a = assemble(src)
                self.assertTrue(a.errors, f"{path}: 오류가 나야 하는데 성공함")
                text = a.format_diags()
                if first.startswith("# expect:"):
                    self.assertIn(first.split(":", 1)[1].strip(), text)
                elif first.startswith("# expect-count:"):
                    self.assertEqual(len(a.errors), int(first.split(":", 1)[1]), text)

    def test_cli_does_not_write_bin_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "x.bin")
            with open(out, "wb") as f:
                f.write(b"old")                               # 예전 결과물이 남아 있어도 지운다
            r = subprocess.run([sys.executable, os.path.join(ROOT, "rvasm.py"),
                                os.path.join(ROOT, "tests", "errors", "undefined_label.s"),
                                "-o", out, "--no-lst"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("미정의 심볼", r.stderr)
            self.assertFalse(os.path.exists(out))


class Coverage(unittest.TestCase):
    def test_all_instructions_used(self):
        with open(os.path.join(ROOT, "tests", "all_instructions.s"), encoding="utf-8") as f:
            a = assemble(f.read())
        self.assertFalse(a.errors, a.format_diags())
        used = {st.op for st in a.stmts if st.op}
        self.assertEqual(len(rvasm.REAL_INSTRS), 56)
        self.assertEqual(rvasm.REAL_INSTRS - used, set(), "안 쓴 CPU 명령")
        self.assertEqual(rvasm.PSEUDOS - used, set(), "안 쓴 가상 명령")
        self.assertEqual(rvasm.DIRECTIVES - used - {".set", ".global"}, set(), "안 쓴 지시어")


def llvm_available() -> bool:
    return all(llvm_crosscheck.find_tool(t) for t in llvm_crosscheck.TOOLS)


@unittest.skipUnless(llvm_available(), "LLVM 도구(llvm-mc, ld.lld …)가 없음")
class LlvmCrossCheck(unittest.TestCase):
    def test_sources(self):
        files = sorted(glob.glob(os.path.join(ROOT, "examples", "*.s"))
                       + glob.glob(os.path.join(ROOT, "tests", "*.s")))
        for path in files:
            with self.subTest(os.path.relpath(path, ROOT)):
                self.assertTrue(llvm_crosscheck.check(path, verbose=False), path)


class Elf(unittest.TestCase):
    def test_elf_wraps_bin(self):
        with open(os.path.join(ROOT, "examples", "ex1_stopwatch.s"), encoding="utf-8") as f:
            a = assemble(f.read())
        elf = rvasm.assembler_elf(a)
        img = a.binary()
        self.assertEqual(elf[:4], b"\x7fELF")
        e_type, e_machine, _, e_entry, e_phoff = struct.unpack("<HHIII", elf[16:32])
        self.assertEqual((e_type, e_machine, e_entry), (2, 243, 0x10000))
        p_type, p_off, p_vaddr, _, p_filesz, p_memsz = struct.unpack("<6I", elf[e_phoff:e_phoff + 24])
        self.assertEqual((p_type, p_vaddr, p_filesz), (1, 0x10000, len(img)))
        self.assertEqual(elf[p_off:p_off + p_filesz], img)
        objcopy = shutil.which("llvm-objcopy")
        if objcopy:
            with tempfile.TemporaryDirectory() as tmp:
                p = os.path.join(tmp, "a.elf")
                with open(p, "wb") as f:
                    f.write(elf)
                subprocess.run([objcopy, "-O", "binary", p, p + ".bin"], check=True)
                with open(p + ".bin", "rb") as f:
                    self.assertEqual(f.read(), img)


if __name__ == "__main__":
    unittest.main(verbosity=2)
