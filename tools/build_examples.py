#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_examples.py — examples/*.s 와 tests/pdf_*.s 를 어셈블해 build/ 에 .bin .lst .elf 를 만든다

  python3 tools/build_examples.py
"""
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import rvasm  # noqa: E402

out_dir = os.path.join(ROOT, "build")
os.makedirs(out_dir, exist_ok=True)
srcs = sorted(glob.glob(os.path.join(ROOT, "examples", "*.s"))) + \
       sorted(glob.glob(os.path.join(ROOT, "tests", "pdf_*.s")))
rc = 0
for src in srcs:
    name = os.path.splitext(os.path.basename(src))[0]
    rc |= rvasm.main([src, "-o", os.path.join(out_dir, name + ".bin"), "--elf"])
sys.exit(rc)
