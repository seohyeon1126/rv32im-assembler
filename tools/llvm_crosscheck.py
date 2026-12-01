#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
llvm_crosscheck.py — rvasm 의 출력(.bin)을 LLVM 툴체인으로 만든 이미지와 바이트 단위로 비교한다.

  1. rvasm 으로 prog.s 를 어셈블해 prog.bin 을 얻는다.
  2. 같은 소스를 LLVM 이 '같은 규칙' 으로 확장하도록 조금 고친 ref.s 를 만든다.
       - li 가 2명령(lui+addi)인 줄 → lui rd, %hi(expr) / addi rd, rd, %lo(expr)
         (LLVM 은 하위 12비트가 0 이면 addi 를 생략하지만, 과제 규칙은 '항상 2명령')
       - call/tail label → jal ra/x0, label  (LLVM 은 auipc+jalr 8바이트로 확장)
     그 밖의 줄(명령 인코딩, 수식, 지시어, la, 분기 오프셋 …)은 손대지 않고 LLVM 이 직접 계산한다.
  3. llvm-mc 로 오브젝트를 만들고, ld.lld + 링커 스크립트로
     text = 0x00010000, data = ALIGN(16), bss = ALIGN(16) 배치로 링크 → llvm-objcopy -O binary.
  4. 두 이미지를 비교하고, 다르면 해당 주소와 양쪽 디스어셈블을 보여 준다.

  사용법: python3 tools/llvm_crosscheck.py prog.s [prog2.s ...]
  필요한 도구: llvm-mc, ld.lld, llvm-objcopy, llvm-objdump (LLVM 14 이상)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import rvasm  # noqa: E402

LINKER_SCRIPT = """
ENTRY(_start)
SECTIONS
{
  . = 0x00010000;
  .text : { *(.text) }
  . = ALIGN(16);
  _data_start = .;
  .data : { *(.data) }
  . = ALIGN(16);
  _bss_start = .;
  .bss : { *(.bss) }
  _bss_end = .;
  _stack_top = 0x00040000;
  TEXT_START = 0x00010000;
  /DISCARD/ : { *(.riscv.attributes) *(.comment) }
}
"""

TOOLS = ("llvm-mc", "ld.lld", "llvm-objcopy", "llvm-objdump")


def find_tool(name: str) -> str | None:
    for cand in (name, f"{name}-18", f"{name}-17", f"{name}-16", f"{name}-15", f"{name}-14"):
        p = shutil.which(cand)
        if p:
            return p
    return None


def make_reference_source(asm: rvasm.Assembler) -> str:
    out = []
    for st in asm.stmts:
        line = rvasm.strip_comment(st.text)
        if st.op == "li" and st.long_li and len(st.args) == 2:
            lab = "".join(f"{l}: " for l in st.labels)
            rd, expr = st.args
            out.append(f"{lab}lui {rd}, %hi({expr})")
            out.append(f"    addi {rd}, {rd}, %lo({expr})")
        elif st.op in ("call", "tail") and len(st.args) == 1:
            lab = "".join(f"{l}: " for l in st.labels)
            rd = "ra" if st.op == "call" else "zero"
            out.append(f"{lab}jal {rd}, {st.args[0]}")
        elif st.op in (".equ", ".set") and len(st.args) == 2 and st.args[0] in rvasm.PREDEFINED:
            out.append("")
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def run(cmd: list[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def disasm_word(word: int, pc: int, mc: str, tmp: str) -> str:
    """32비트 워드 하나를 llvm-mc --disassemble 로 디스어셈블 (분기 오프셋은 PC 상대 값)"""
    hexbytes = " ".join(f"0x{b:02x}" for b in word.to_bytes(4, "little"))
    r = subprocess.run([mc, "--disassemble", "-triple=riscv32", "-mattr=+m,+zicsr", "-M", "no-aliases"],
                       input=hexbytes, capture_output=True, text=True)
    lines = [l.strip() for l in r.stdout.splitlines() if l.strip() and not l.strip().startswith(".")]
    return " ".join(lines[0].split()) if lines else "?"


def check(path: str, verbose: bool = True) -> bool:
    tools = {t: find_tool(t) for t in TOOLS}
    missing = [t for t, p in tools.items() if not p]
    if missing:
        print(f"[SKIP] {path}: LLVM 도구 없음 ({', '.join(missing)})")
        return True

    with open(path, encoding="utf-8") as f:
        src = f.read()
    asm = rvasm.Assembler(src, path)
    if not asm.assemble():
        print(f"[FAIL] {path}: rvasm 오류\n{asm.format_diags()}")
        return False
    mine = asm.binary()

    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "ref.s"), "w", encoding="utf-8") as f:
            f.write(make_reference_source(asm))
        with open(os.path.join(tmp, "link.ld"), "w") as f:
            f.write(LINKER_SCRIPT)
        steps = [
            [tools["llvm-mc"], "-triple=riscv32", "-mattr=+m,+zicsr,-relax,-c",
             "-filetype=obj", "-o", "ref.o", "ref.s"],
            [tools["ld.lld"], "-T", "link.ld", "--no-relax", "-o", "ref.elf", "ref.o"],
            [tools["llvm-objcopy"], "-O", "binary", "ref.elf", "ref.bin"],
        ]
        for cmd in steps:
            r = run(cmd, tmp)
            if r.returncode != 0:
                print(f"[FAIL] {path}: {os.path.basename(cmd[0])} 실패\n{r.stderr}")
                return False
        with open(os.path.join(tmp, "ref.bin"), "rb") as f:
            ref = f.read()

        if mine == ref:
            n_ins = asm.size["text"] // 4
            if verbose:
                print(f"[ OK ] {path}: {len(mine)} 바이트 일치 (text {asm.size['text']} B ≈ {n_ins} 워드, "
                      f"data {asm.size['data']} B)")
            return True

        print(f"[DIFF] {path}: rvasm {len(mine)} 바이트, LLVM {len(ref)} 바이트")
        shown = 0
        for off in range(0, max(len(mine), len(ref)), 4):
            a, b = mine[off:off + 4], ref[off:off + 4]
            if a != b:
                pc = rvasm.TEXT_START + off
                wa = int.from_bytes(a.ljust(4, b"\0"), "little")
                wb = int.from_bytes(b.ljust(4, b"\0"), "little")
                print(f"   0x{pc:08X}: rvasm {wa:08X} ({disasm_word(wa, pc, tools['llvm-mc'], tmp)})"
                      f"   LLVM {wb:08X} ({disasm_word(wb, pc, tools['llvm-mc'], tmp)})")
                shown += 1
                if shown >= 20:
                    print("   ... (이하 생략)")
                    break
        return False


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    ok = all([check(p) for p in argv])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
