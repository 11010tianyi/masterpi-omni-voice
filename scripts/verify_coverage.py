#!/usr/bin/env python3
"""Compile-check src/ and verify all 99 unique WonderEcho command IDs are handled."""
import os
import py_compile
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")

py_compile.compile(os.path.join(SRC, "offline_commands.py"), doraise=True)
py_compile.compile(os.path.join(SRC, "assistant.py"), doraise=True)

sys.path.insert(0, SRC)
import offline_commands as oc  # noqa: E402

with open(os.path.join(SRC, "offline_commands.py"), "r", encoding="utf-8") as f:
    src_text = f.read()

exec_block = src_text.split("def _execute(self, code):")[1]
handled_in_exec = set(int(m, 16) for m in re.findall(r"code\s*==\s*(0x[0-9A-Fa-f]+)", exec_block))
routed = set(oc.ONLINE_AI_IDS) | {oc.EMERGENCY_STOP_ID}
total_handled = handled_in_exec | routed
expected = set(oc.COMMAND_NAMES.keys())

missing = sorted(expected - total_handled)
extra = sorted(total_handled - expected)

print(
    "VERIFY_OK: expected={} handled={} (offline_exec={} routed={})".format(
        len(expected), len(total_handled), len(handled_in_exec), len(routed)
    )
)
if missing or extra:
    print("MISSING:", [hex(x) for x in missing])
    print("EXTRA:", [hex(x) for x in extra])
    sys.exit(1)
