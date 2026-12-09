#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""guarded_io.py — 受检写盘（Q3 关卡覆盖统一入口）。

所有任务文件/产物写盘统一经 guarded_write：先过关卡3 写盘检查器
（gates.gate_write_file：路径越界硬拒+kind 校验器），通过后 tmp+os.replace
原子落盘。拒绝时不落盘（物理上无法继续——「物理关卡>自觉纪律」）。
"""
import json
import os
import tempfile

import gates


def guarded_write(path, content, kind="generic", atomic=True):
    """受检写盘：关卡检查→原子落盘。返回关卡判定结果（ok=False 时未写盘）。"""
    result = gates.gate_write_file(path, content, kind)
    if not result.get("ok"):
        return dict(result, written=False)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if atomic:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp, path)  # 原子替换：读侧永远见不到半截文件
    else:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
    return dict(result, written=True)


def guarded_write_json(path, data, kind="generic"):
    return guarded_write(path, json.dumps(data, ensure_ascii=False, indent=1), kind)
