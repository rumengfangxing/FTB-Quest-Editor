# -*- coding: utf-8 -*-
"""
addon_data.py 的回归测试
========================

不依赖任何真实整合包：用临时目录构造「原生 FTB 字段 + 附属塞进来的自定义键 +
附属数据子目录」三种情况，验证发现逻辑与只读约定。

用法:
    python test_addon_data.py
"""

import os
import sys
import shutil
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import addon_data as ad

_checks = 0
_failures = []


def check(cond, label, detail=""):
    global _checks
    _checks += 1
    if not cond:
        _failures.append(f"{label}" + (f" :: {detail}" if detail else ""))


def test_prefix_grouping():
    fields = {
        "quest_enhance_decorative_lines": [],
        "quest_enhance_chapter_background": "a:b",
        "quest_clusters_foo": 1,
        "bare_field": True,
    }
    g = ad.group_fields_by_prefix(fields)
    # 两个 quest_enhance_* 共享前缀 → 成组
    check("quest_enhance" in g, "前缀归并: quest_enhance")
    check(len(g["quest_enhance"]) == 2, "前缀归并: quest_enhance 聚合 2 个字段")
    # 只有 1 个字段的前缀不猜归属，落进 _other（宁可不分组，也不把不同模组混在一起）
    check("quest_clusters" not in g, "前缀归并: 孤立前缀不单独成组")
    check("quest_clusters_foo" in g["_other"], "前缀归并: 孤立字段归入 _other")
    check("bare_field" in g["_other"], "前缀归并: 无下划线字段归入 _other")


def test_prefix_grouping_same_mod_with_underscore():
    """modid 自带下划线时（quest_enhance / quest_clusters）不应被首段切断"""
    fields = {
        "quest_enhance_chapter_background": "a:b",
        "quest_enhance_decorative_lines": [],
        "quest_enhance_hidden_dependency_lines": [],
    }
    g = ad.group_fields_by_prefix(fields)
    check("quest_enhance" in g, "带下划线 modid: 仍归到完整前缀 quest_enhance", str(list(g)))
    check(len(g["quest_enhance"]) == 3, "带下划线 modid: 3 个字段同组")
    check("quest" not in g, "带下划线 modid: 不会被截断成 quest")


def test_field_discovery():
    ch = {
        "id": "AAA", "title": "章节", "quests": [], "images": [],
        "quest_enhance_chapter_background": "x:y",     # 应被发现
        "_filename": "AAA", "_internal": 1,             # 工具内部字段，应忽略
    }
    extra = ad.find_extra_fields(ch, ad.FTB_CHAPTER_KEYS)
    check("quest_enhance_chapter_background" in extra, "字段发现: 捕获附属字段")
    check("id" not in extra, "字段发现: 不误报原生字段")
    check("_filename" not in extra, "字段发现: 忽略下划线内部字段")

    # 核心价值：**未知**新附属字段也能被发现（无需修改代码）
    ch["some_newaddon_custom_thing"] = 42
    extra2 = ad.find_extra_fields(ch, ad.FTB_CHAPTER_KEYS)
    check("some_newaddon_custom_thing" in extra2, "字段发现: 未知新附属字段零改动可发现")


def test_scan_chapters():
    chapters = {
        "C1": {"id": "C1", "quests": [], "quest_enhance_decorative_lines": []},
        "C2": {"id": "C2", "quests": []},
    }
    res = ad.scan_chapter_fields(chapters)
    check(res["total_hits"] == 1, "章节扫描: 只统计有附属字段的章节")
    check("C1" in res["chapters"], "章节扫描: 记录命中章节")
    check("C2" not in res["chapters"], "章节扫描: 跳过干净章节")
    # 单字段前缀不单独成组，落进 _other（见 group_fields_by_prefix 的设计说明）
    check(res["prefixes"], "章节扫描: 生成前缀汇总非空")
    check("quest_enhance_decorative_lines" in res["prefixes"].get("_other", {}),
          "章节扫描: 单字段落入 _other", str(res["prefixes"]))


def test_dir_discovery_and_readonly():
    tmp = tempfile.mkdtemp(prefix="addon_test_")
    try:
        quests = os.path.join(tmp, "config", "ftbquests", "quests")
        os.makedirs(os.path.join(quests, "chapters"))
        os.makedirs(os.path.join(quests, "reward_tables"))
        os.makedirs(os.path.join(quests, "some_addon", "sub"))
        os.makedirs(os.path.join(quests, ".hidden"))

        with open(os.path.join(quests, "some_addon", "book.snbt"), "w", encoding="utf-8") as f:
            f.write('{\n\tversion: 1\n\tsidebar_background: "a:b"\n}\n')
        with open(os.path.join(quests, "some_addon", "sub", "x.snbt"), "w", encoding="utf-8") as f:
            f.write('{\n\tn: 1\n}\n')

        dirs = ad.discover_data_dirs(quests)
        check(dirs == ["some_addon"], "目录发现: 只认非标准子目录", str(dirs))

        scan = ad.scan_data_dir(os.path.join(quests, "some_addon"))
        check(scan["file_count"] == 2, "目录扫描: 递归读到 2 个文件", str(scan["file_count"]))
        check(not scan["errors"], "目录扫描: 无解析错误", str(scan["errors"]))
        check("book.snbt" in scan["files"], "目录扫描: 保持相对路径")
        check(scan["files"]["book.snbt"]["sidebar_background"] == "a:b", "目录扫描: 内容正确")

        # 只读约定
        check(ad.is_addon_path(os.path.join(quests, "some_addon", "book.snbt"), quests),
              "路径判定: 附属文件")
        check(not ad.is_addon_path(os.path.join(quests, "chapters", "a.snbt"), quests),
              "路径判定: 章节文件不算附属")
        check(not ad.is_addon_path(os.path.join(quests, "data.snbt"), quests),
              "路径判定: 根级文件不算附属")

        # 扫描不得改动任何文件
        def _snapshot(root_dir):
            snap = {}
            for root, _d, files in os.walk(root_dir):
                for fn in files:
                    p = os.path.join(root, fn)
                    with open(p, "rb") as fh:
                        snap[p] = fh.read()
            return snap

        before = _snapshot(os.path.join(quests, "some_addon"))
        ad.scan_all_addon_dirs(quests)
        after = _snapshot(os.path.join(quests, "some_addon"))
        check(before == after, "只读: 扫描后文件逐字节未变")

        # 坏文件不应炸掉整体
        with open(os.path.join(quests, "some_addon", "broken.snbt"), "w", encoding="utf-8") as f:
            f.write("{ this is not snbt ]]")
        scan2 = ad.scan_data_dir(os.path.join(quests, "some_addon"))
        check(len(scan2["errors"]) == 1, "健壮性: 坏文件计入 errors 不抛异常", str(scan2["errors"]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_collect_summary():
    tmp = tempfile.mkdtemp(prefix="addon_sum_")
    try:
        quests = os.path.join(tmp, "config", "ftbquests", "quests")
        os.makedirs(quests)
        chapters = {"C1": {"id": "C1", "quests": [], "quest_enhance_x": []}}
        res = ad.collect_addon_data(quests, chapters, {"version": 13})
        check("summary" in res and res["summary"], "汇总: 生成 summary 文案")
        check(res["fields"]["total_hits"] == 1, "汇总: 字段命中计数")
        check(res["data_fields"] == {}, "汇总: data.snbt 无附属字段时不误报")

        res2 = ad.collect_addon_data(quests, {}, {"version": 13, "weird_addon_key": 1})
        check("weird_addon_key" in res2["data_fields"], "汇总: 捕获 data.snbt 附属字段")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("=" * 70)
    print("addon_data 附属数据层 回归测试")
    print("=" * 70)
    test_prefix_grouping()
    test_prefix_grouping_same_mod_with_underscore()
    test_field_discovery()
    test_scan_chapters()
    test_dir_discovery_and_readonly()
    test_collect_summary()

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
