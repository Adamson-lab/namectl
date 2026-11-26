#!/usr/bin/env python3
"""Run every ```console block in README.md; fail if output or exit code differs.

A block is one '$ command' line, its expected output, and a final '[exit N]'.
Only run this on a README you trust: it executes shell commands.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
blocks = re.findall(r"^```console\n(.*?)^```$", (ROOT / "README.md").read_text(), re.S | re.M)
bad = 0
for block in blocks:
    lines = block.rstrip("\n").split("\n")
    cmd, expected, code = lines[0][2:], lines[1:-1], int(lines[-1][6:-1])
    run = subprocess.run(cmd, shell=True, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if run.returncode != code or run.stdout.rstrip("\n").split("\n") != (expected or [""]):
        bad += 1
        print(f"MISMATCH: {cmd}\n--- got (exit {run.returncode})\n{run.stdout}")
print(f"{len(blocks) - bad}/{len(blocks)} README commands match")
sys.exit(1 if bad or not blocks else 0)
