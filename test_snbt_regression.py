# -*- coding: utf-8 -*-
"""
FTB-Quest-Editor SNBT 回归测试
======================================================================
针对 2026-10-20 测试报告中的 P0 / P1 / P2 问题建立断言，防止回归。

用法：
    python test_snbt_regression.py                        # 仅内存用例（秒级）
    python test_snbt_regression.py --pack "<整合包根目录>"    # 追加全包往返 + 真实保存链路校验

安全性：
    --pack 模式会把 config/ftbquests/quests 整目录**复制到系统临时目录**后再执行保存，
    绝不触碰整合包真实任务文件，退出时自动清理。
"""

import argparse
import collections
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from snbt import (  # noqa: E402
    parse, serialize,
    SNBTDouble, SNBTFloat, SNBTLong, SNBTByte, SNBTShort,
)

MARKER_RE = re.compile(r"\bSNBT(?:Double|Float|Long|Byte|Short)\(")
NUM_TOKEN_RE = re.compile(
    r"(?<![\w.])[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?[dDfFlLbBsS]?"
)

_failures = []
_checks = 0


def check(cond, name, detail=""):
    global _checks
    _checks += 1
    if cond:
        return True
    _failures.append(f"{name}{(' | ' + detail) if detail else ''}")
    return False


def eq(actual, expected, name):
    return check(actual == expected, name, f"期望 {expected!r}，实际 {actual!r}")


# ------------------------------------------------------------------------------
# 语义类型：把标记类归并到 SNBT 的真实语义类型，用于类型保真比对
# ------------------------------------------------------------------------------
def sem_type(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, SNBTByte):
        return "byte"
    if isinstance(v, SNBTShort):
        return "short"
    if isinstance(v, SNBTLong):
        return "long"
    if isinstance(v, SNBTFloat):
        return "float"
    if isinstance(v, (SNBTDouble, float)):
        return "double"
    if isinstance(v, int):
        return "int"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        return "list"
    if isinstance(v, dict):
        return "dict"
    if v is None:
        return "null"
    return type(v).__name__


def deep_eq_typed(a, b, path="$"):
    """按语义类型 + 值做深度比对，返回 (ok, 差异描述)"""
    ta, tb = sem_type(a), sem_type(b)
    if ta != tb:
        return False, f"{path}: 类型 {ta} -> {tb}（{a!r} -> {b!r}）"
    if ta == "dict":
        if list(a.keys()) != list(b.keys()):
            return False, f"{path}: 键集合/顺序不一致 {list(a.keys())} vs {list(b.keys())}"
        for k in a:
            ok, msg = deep_eq_typed(a[k], b[k], f"{path}.{k}")
            if not ok:
                return False, msg
        return True, ""
    if ta == "list":
        if len(a) != len(b):
            return False, f"{path}: 列表长度 {len(a)} -> {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            ok, msg = deep_eq_typed(x, y, f"{path}[{i}]")
            if not ok:
                return False, msg
        return True, ""
    if ta in ("double",):
        return (float(a) == float(b), "" if float(a) == float(b) else f"{path}: {a!r} -> {b!r}")
    if a != b:
        return False, f"{path}: {a!r} -> {b!r}"
    return True, ""


# ------------------------------------------------------------------------------
# 文本级数值普查（先把引号内文本剔除，避免任务标题里的数字造成误判）
# ------------------------------------------------------------------------------
def strip_quoted(text: str) -> str:
    out = []
    i, n = 0, len(text)
    quote = None
    while i < n:
        c = text[i]
        if quote:
            if c == '\\':
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in ('"', "'"):
            quote = c
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def numeric_census(text: str):
    """返回 (语义类型, 值) 的多重集合，用于证明类型后缀与数值零漂移"""
    from snbt import SNBTParser
    counter = collections.Counter()
    for m in NUM_TOKEN_RE.finditer(strip_quoted(text)):
        tok = m.group(0)
        val = SNBTParser("").parse_literal(tok)
        if isinstance(val, str):
            continue
        counter[(sem_type(val), val)] += 1
    return counter


# ------------------------------------------------------------------------------
# 用例组
# ------------------------------------------------------------------------------
def test_type_suffix():
    print("[1] 类型后缀保真 (P0-1 / P2-1)")
    cases = [
        (SNBTLong(1739313601983776999), "1739313601983776999L"),
        (SNBTByte(127), "127b"),
        (SNBTByte(-128), "-128b"),
        (SNBTShort(32767), "32767s"),
        (SNBTShort(-32768), "-32768s"),
        (SNBTFloat(1.5), "1.5f"),
        (SNBTDouble(2.0), "2.0d"),
        (SNBTDouble(2.0357142857142705), "2.0357142857142705d"),
    ]
    for val, expected in cases:
        eq(serialize(val), expected, f"serialize({type(val).__name__}({float(val) if isinstance(val, float) else int(val)}))")

    # 标记类的 str()/f-string 不得被调试文本污染（P0-1 根因）
    eq(f"{SNBTLong(123)}L", "123L", "f-string 取 SNBTLong")
    eq(f"{SNBTByte(5)}b", "5b", "f-string 取 SNBTByte")
    eq(f"{SNBTShort(7)}s", "7s", "f-string 取 SNBTShort")
    eq(f"{SNBTDouble(1.5)}d", "1.5d", "f-string 取 SNBTDouble")
    eq(f"{SNBTFloat(1.5)}f", "1.5f", "f-string 取 SNBTFloat")
    eq(str(SNBTLong(99)), "99", "str(SNBTLong)")

    # 调试用 repr 仍保留标记，便于排查
    check("SNBTLong(99)" == repr(SNBTLong(99)), "repr 保留调试标记", repr(SNBTLong(99)))

    # 任何序列化产物都不得含标记类泄漏
    blob = serialize({
        "long": SNBTLong(1739313601983776999),
        "byte": SNBTByte(1),
        "short": SNBTShort(2),
        "float": SNBTFloat(1.5),
        "double": SNBTDouble(2.5),
    })
    check(not MARKER_RE.search(blob), "序列化产物无 SNBT(...) 泄漏", blob[:120])
    check("1739313601983776999L" in blob, "长整型后缀写入正确")


def test_precision():
    print("[2] double 精度无损 (P0-2 / P1-2)")
    values = [
        2.0357142857142705, 11.123456789, 0.123456, -0.000123456789,
        4.9e-324, 1e-10, 0.1235, 0.0, -0.0, 1.5, 100.0,
        1.7976931348623157e308, -2.2250738585072014e-308,
    ]
    for v in values:
        txt = serialize(SNBTDouble(v))
        back = float(txt.rstrip("dD"))
        check(back == v, f"精度往返 {v!r}", f"{txt} -> {back!r}")
        check(not MARKER_RE.search(txt), "精度用例无标记泄漏", txt)

    # 原实现会把这几个值毁掉，这里锁死行为
    eq(serialize(SNBTDouble(2.0357142857142705)), "2.0357142857142705d", "不截断到 4 位小数")
    check(float(serialize(SNBTDouble(1e-10)).rstrip("d")) == 1e-10, "极小值不归零")
    check(len(serialize(SNBTDouble(1.7976931348623157e308))) < 40, "极大值不展开成 308 位整数")

    # 非有限值必须拒绝写盘，而不是写出非法 token 让游戏加载崩掉
    for bad in (float("inf"), float("-inf"), float("nan")):
        try:
            serialize(SNBTDouble(bad))
            check(False, f"非有限值应拒绝写盘: {bad}")
        except ValueError:
            check(True, "非有限值被拒绝")


def test_parse_literal():
    print("[3] 解析：后缀类型与 Unicode 转义 (P1-1 / P2-1)")
    eq(sem_type(parse("32767s")), "short", "解析 32767s")
    eq(sem_type(parse("1.5f")), "float", "解析 1.5f")
    eq(sem_type(parse("1739313601983776999L")), "long", "解析长整型")
    eq(sem_type(parse("1b")), "byte", "解析字节型")
    eq(sem_type(parse("2.0d")), "double", "解析 double")

    # short 解析后必须仍能写回 s（原实现丢成裸 int）
    eq(serialize(parse("32767s")), "32767s", "short 后缀往返")
    eq(serialize(parse("1.5f")), "1.5f", "float 后缀往返")
    eq(serialize(parse("0.5f")), "0.5f", "float 后缀往返(0.5)")

    # \uXXXX 转义
    eq(parse(r'{title: "\u00e9"}')["title"], "é", "\\u 转义小写 hex")
    eq(parse(r'{title: "\u00E9"}')["title"], "é", "\\u 转义大写 hex")
    eq(parse(r'{t: "\u4e2d\u6587"}')["t"], "中文", "\\u 转义中文")
    eq(parse(r'{t: "a\u0041b"}')["t"], "aAb", "\\u 转义混排")
    # 非法/残缺转义不得抛异常，按字面量保留
    try:
        got = parse(r'{t: "\u12"}')["t"]
        check(isinstance(got, str), "残缺 \\u 转义不崩溃", repr(got))
        got2 = parse(r'{t: "\uZZZZ"}')["t"]
        check(isinstance(got2, str), "非法 \\u 转义不崩溃", repr(got2))
    except Exception as e:  # noqa: BLE001
        check(False, "残缺/非法 \\u 转义不应抛异常", repr(e))

    # 其余转义仍正常
    eq(parse(r'{t: "a\nb"}')["t"], "a\nb", "\\n 转义")
    eq(parse(r'{t: "a\"b"}')["t"], 'a"b', "\\\" 转义")
    eq(parse(r'{t: "a\\b"}')["t"], "a\\b", "\\\\ 转义")


def test_memory_roundtrip():
    print("[4] 内存往返一致性 + 幂等")
    samples = [
        '{version: 1, title: "测试"}',
        'quests: [\n\t{x: 2.0357142857142705d, y: 0.5d}\n\t{z: 1.5f, n: 32767s}\n]',
        '{id: 1739313601983776999L, flag: 1b, ok: true, none: null}',
        '{list: [ ], small: [ 1, 2, 3 ], s: "带\\"引号\\"和\\n换行"}',
        'nested: {a: {b: {c: 0.0d}}}',
    ]
    for raw in samples:
        ast1 = parse(raw)
        out1 = serialize(ast1)
        check(not MARKER_RE.search(out1), "往返无标记泄漏", out1[:100])
        ast2 = parse(out1)
        ok, msg = deep_eq_typed(ast1, ast2)
        check(ok, f"AST 类型+值往返一致: {raw[:40]}", msg)
        out2 = serialize(ast2)
        eq(out2, out1, f"序列化幂等: {raw[:40]}")


def test_pack_roundtrip(pack_root):
    print(f"[5] 真实整合包往返与保存链路：{pack_root}")
    src_quests = os.path.join(pack_root, "config", "ftbquests", "quests")
    if not os.path.isdir(src_quests):
        check(False, "找不到任务书目录", src_quests)
        return

    tmp_root = tempfile.mkdtemp(prefix="ftbq_regress_")
    try:
        dst = os.path.join(tmp_root, "config", "ftbquests", "quests")
        shutil.copytree(src_quests, dst)

        # 保存前：原始文件的文本与 AST
        originals = {}
        for dirpath, _dirnames, filenames in os.walk(src_quests):
            for fn in filenames:
                if not fn.endswith(".snbt"):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, fn), src_quests)
                with open(os.path.join(dirpath, fn), "r", encoding="utf-8") as f:
                    originals[rel] = f.read()

        from quest_manager import QuestManager
        qm = QuestManager(tmp_root)
        # 先跑一次完整性校验：它会通过 get_all_quests_index() 往 quests[i] 注入 _chapter_key，
        # 于是本用例同时覆盖「rewards[] 的 _table_*」与「quests[] 的 _chapter_key」两类嵌套污染。
        qm.validate()
        saved = qm.save_all(create_backup=True)
        # save_all() 只覆盖 chapters，这里补上奖励表与两个根级文件，
        # 让下面所有断言都跑在"真实序列化产物"上，而不是原样拷贝的文件。
        saved_rewards = 0
        for key, rt in list(qm.reward_tables.items()):
            if qm.save_reward_table(key, rt, create_backup=True):
                saved_rewards += 1
        saved_roots = 0
        for root_fn in ("data.snbt", "chapter_groups.snbt"):
            fp = os.path.join(dst, root_fn)
            if os.path.exists(fp):
                # QuestManager 目前没有保存这两个根级文件的入口，这里手工模拟同样的安全流程：
                # 先备份，再写回，保证随后的 .bak 断言对它们同样成立。
                shutil.copy2(fp, fp + ".regress.bak")
                with open(fp, "r", encoding="utf-8") as f:
                    txt = f.read()
                with open(fp, "w", encoding="utf-8", newline="\n") as f:
                    f.write(serialize(parse(txt)))
                    f.write("\n")
                saved_roots += 1
        print(f"    - 保存章节 {saved} / 奖励表 {saved_rewards} / 根级文件 {saved_roots}")
        print(f"    - 章节 {len(qm.chapters)} 个，奖励表 {len(qm.reward_tables)} 个")

        # 附属数据目录（如 quest_clusters/）：本工具只读，绝不写回。
        # 单独统计，下面用「逐字节未改动」来断言，而不是要求 .bak。
        try:
            from addon_data import discover_data_dirs
            addon_dirs = discover_data_dirs(dst)
        except Exception:  # noqa: BLE001
            addon_dirs = []

        def _in_addon(rel_path: str) -> bool:
            first = rel_path.replace("\\", "/").split("/")[0]
            return first in addon_dirs

        for rel, raw_src in sorted(originals.items()):
            fp = os.path.join(dst, rel)
            if not os.path.exists(fp):
                check(False, f"保存后文件缺失: {rel}")
                continue
            with open(fp, "r", encoding="utf-8") as f:
                raw_dst = f.read()

            # ⓪ 附属数据文件：必须**原封不动**（本工具不拥有这些格式）
            if _in_addon(rel):
                check(raw_dst == raw_src, f"附属数据未被改动: {rel}")
                continue

            # ① 无类型标记泄漏（P0-1 的直接验收）
            m = MARKER_RE.search(raw_dst)
            detail = raw_dst[max(0, m.start() - 20):m.start() + 40] if m else ""
            check(not m, f"无 SNBT(...) 泄漏: {rel}", detail)

            # ② AST 类型 + 值一致（覆盖精度 P0-2 与后缀 P2-1）
            ok, msg = deep_eq_typed(parse(raw_src), parse(raw_dst), rel)
            check(ok, f"AST 往返一致: {rel}", msg)

            # ③ 文本级数值普查一致（防自洽性掩盖的误解析）
            c_src, c_dst = numeric_census(raw_src), numeric_census(raw_dst)
            if c_src != c_dst:
                diff = []
                for k in set(c_src) | set(c_dst):
                    if c_src[k] != c_dst[k]:
                        diff.append(f"{k}: {c_src[k]} -> {c_dst[k]}")
                check(False, f"数值普查一致: {rel}", "; ".join(diff[:5]))

            # ④ 幂等：再存一次文本必须完全相同
            eq(serialize(parse(raw_dst)), raw_dst.rstrip("\n"), f"二次序列化稳定: {rel}")

            # ⑤ 备份文件已生成（安全网仍在）
            baks = [x for x in os.listdir(os.path.dirname(fp)) if x.startswith(os.path.basename(fp) + ".")]
            check(bool(baks), f"生成了 .bak 备份: {rel}")

        # 统计确实存在过的 f/s 后缀是否被保住
        f_count = sum(1 for rel in originals for _ in NUM_TOKEN_RE.finditer(strip_quoted(originals[rel]))
                      if _.group(0)[-1] in "fF")
        s_count = sum(1 for rel in originals for _ in NUM_TOKEN_RE.finditer(strip_quoted(originals[rel]))
                      if _.group(0)[-1] in "sS")
        print(f"    - 原文 float 后缀 {f_count} 处 / short 后缀 {s_count} 处，已纳入普查比对")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description="FTB-Quest-Editor SNBT 回归测试")
    ap.add_argument("--pack", help="整合包根目录；给出后追加全包往返与真实保存链路校验（在临时副本上）")
    args = ap.parse_args()

    # Windows 控制台默认 GBK，会因 ✓ 等字符直接抛 UnicodeEncodeError
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    print("=" * 70)
    print("FTB-Quest-Editor SNBT 回归测试")
    print("=" * 70)

    test_type_suffix()
    test_precision()
    test_parse_literal()
    test_memory_roundtrip()
    if args.pack:
        test_pack_roundtrip(os.path.abspath(args.pack))

    print("-" * 70)
    if _failures:
        print(f"[FAIL] 失败 {len(_failures)} / 共 {_checks} 项断言")
        for f in _failures:
            print(f"   - {f}")
        return 1
    print(f"[PASS] 全部通过（共 {_checks} 项断言）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
