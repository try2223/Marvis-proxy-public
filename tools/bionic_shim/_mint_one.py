# -*- coding: utf-8 -*-
"""子进程出票：stdin 收 bus_info，stdout 输出票据（干净进程，避免与主进程符号冲突）。"""
import os, sys, importlib.util
_here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("_mk", os.path.join(_here, "mint_uk.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
bus = sys.stdin.read().strip()
oid = sys.argv[1] if len(sys.argv) > 1 else ""
guid = sys.argv[2] if len(sys.argv) > 2 else ""
sys.stdout.write(m.mint(bus, oid, guid) or "")
