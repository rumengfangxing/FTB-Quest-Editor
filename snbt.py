# -*- coding: utf-8 -*-
"""
FTB Quests 专用 SNBT (Stringified NBT) 解析与序列化引擎
参考 FTB Library (dev.ftb.mods.ftblibrary.snbt) 规范实现。
完全保留数据类型（如 0.0d 浮点数、1739313601983776999L 长整型、1b 字节型、布尔值等）。
"""

import math
import re
from typing import Any, Union, Dict, List


# ==============================================================================
# SNBT 数值类型标记类
# ------------------------------------------------------------------------------
# 这些类只承担「类型标签」职责：数值语义完全等同 int / float，仅用于在写回时
# 补上 SNBT 的类型后缀（d / f / L / b / s）。
#
# ⚠️ 硬约束（2026-10-20 测试报告 P0-1 的教训）：
#   绝不能让 __repr__ / __str__ 污染 f-string 输出。一旦 __repr__ 返回
#   "SNBTLong(123)" 这种调试文本，serialize() 里的 f"{val}L" 就会写出
#   `SNBTLong(123)L` 这种非法 token，导致整章任务文件损坏、游戏无法加载。
#   双保险：①__str__ 返回干净数值文本；②serialize() 一律显式 int()/float()
#   取值，永不依赖标记类的 __format__。
# ==============================================================================

class SNBTDouble(float):
    __slots__ = ()

    def __str__(self):
        return float.__repr__(self)

    def __repr__(self):
        return f"SNBTDouble({float.__repr__(self)})"


class SNBTFloat(float):
    """Java float 字面量 (1.5f) 标记类"""
    __slots__ = ()

    def __str__(self):
        return float.__repr__(self)

    def __repr__(self):
        return f"SNBTFloat({float.__repr__(self)})"


class SNBTLong(int):
    __slots__ = ()

    def __str__(self):
        return int.__repr__(self)

    def __repr__(self):
        return f"SNBTLong({int.__repr__(self)})"


class SNBTByte(int):
    __slots__ = ()

    def __str__(self):
        return int.__repr__(self)

    def __repr__(self):
        return f"SNBTByte({int.__repr__(self)})"


class SNBTShort(int):
    """Java short 字面量 (32767s) 标记类"""
    __slots__ = ()

    def __str__(self):
        return int.__repr__(self)

    def __repr__(self):
        return f"SNBTShort({int.__repr__(self)})"


class SNBTParser:
    def __init__(self, text: str):
        lines = []
        for line in text.splitlines():
            s = line.strip()
            # 过滤掉注释行
            if not s.startswith("//") and not s.startswith("#"):
                lines.append(line)
        self.buf = "\n".join(lines)
        self.pos = 0
        self.n = len(self.buf)

    def skip_ws_and_commas(self):
        while self.pos < self.n:
            c = self.buf[self.pos]
            if c in ' \t\r\n,':
                self.pos += 1
            else:
                break

    def skip_ws(self):
        while self.pos < self.n:
            c = self.buf[self.pos]
            if c in ' \t\r\n':
                self.pos += 1
            else:
                break

    def peek(self):
        self.skip_ws_and_commas()
        if self.pos >= self.n:
            return None
        return self.buf[self.pos]

    def read_quoted(self, quote_char: str) -> str:
        self.pos += 1  # 跳过左引号
        res = []
        while self.pos < self.n:
            c = self.buf[self.pos]
            if c == '\\':
                self.pos += 1
                if self.pos < self.n:
                    nc = self.buf[self.pos]
                    if nc == 'n': res.append('\n')
                    elif nc == 'r': res.append('\r')
                    elif nc == 't': res.append('\t')
                    elif nc == '"': res.append('"')
                    elif nc == '\'': res.append('\'')
                    elif nc == '\\': res.append('\\')
                    elif nc == 'u':
                        # Java 风格 Unicode 转义 \uXXXX（2026-10-20 报告 P1-1）
                        # 不处理会把 "\u00e9" 解析成字面量 "u00e9"，保存后不可恢复
                        if self.pos + 4 < self.n:
                            hex4 = self.buf[self.pos + 1:self.pos + 5]
                            try:
                                res.append(chr(int(hex4, 16)))
                                self.pos += 4
                            except ValueError:
                                res.append(nc)
                        else:
                            res.append(nc)
                    else: res.append(nc)
            elif c == quote_char:
                self.pos += 1  # 跳过右引号
                return "".join(res)
            else:
                res.append(c)
            self.pos += 1
        return "".join(res)

    def read_word(self) -> str:
        start = self.pos
        while self.pos < self.n:
            c = self.buf[self.pos]
            if c in ' \t\r\n,:{}[]="\'':
                break
            self.pos += 1
        return self.buf[start:self.pos]

    def parse_literal(self, s: str):
        if s == "true": return True
        if s == "false": return False
        if s in ("null", "end", "END"): return None

        # 检查带后缀的数字
        if len(s) > 1:
            last = s[-1].lower()
            num_part = s[:-1]
            if last == 'd':
                try: return SNBTDouble(num_part)
                except ValueError: pass
            elif last == 'f':
                try: return SNBTFloat(num_part)
                except ValueError: pass
            elif last == 'l':
                try: return SNBTLong(num_part)
                except ValueError: pass
            elif last == 'b':
                try: return SNBTByte(num_part)
                except ValueError: pass
            elif last == 's':
                try: return SNBTShort(num_part)
                except ValueError: pass

        # 普通整型或浮点数
        try:
            val = int(s)
            if val > 2147483647 or val < -2147483648:
                return SNBTLong(val)
            return val
        except ValueError:
            try:
                return float(s)
            except ValueError:
                return s

    def parse_value(self) -> Any:
        c = self.peek()
        if c is None:
            return None
        if c == '{':
            return self.parse_compound()
        if c == '[':
            return self.parse_collection()
        if c in ('"', "'"):
            return self.read_quoted(c)

        word = self.read_word()
        return self.parse_literal(word)

    def parse_compound(self) -> Dict[str, Any]:
        self.pos += 1  # 跳过 '{'
        res = {}
        while True:
            self.skip_ws_and_commas()
            if self.pos >= self.n:
                break
            if self.buf[self.pos] == '}':
                self.pos += 1
                break

            # ⚠️ 死循环防护（P0）：本轮必须推进 pos。
            #    否则遇到畸形输入（如 "{ this is not snbt ]]"）会永久卡住 ——
            #    场景：read_word() 遇到非法字符直接返回空串且不移动 pos。
            _guard = self.pos

            # 读取键
            c = self.buf[self.pos]
            if c in ('"', "'"):
                key = self.read_quoted(c)
            else:
                key = self.read_word()

            self.skip_ws()
            if self.pos < self.n and self.buf[self.pos] in (':', '='):
                self.pos += 1  # 跳过分隔符 ':' 或 '='

            val = self.parse_value()
            res[key] = val

            if self.pos == _guard:
                # 无法前进：当前字符不是合法 SNBT，跳过它继续，避免死循环
                self.pos += 1
        return res

    def parse_collection(self) -> List[Any]:
        self.pos += 1  # 跳过 '['
        self.skip_ws_and_commas()
        # 跳过类型数组前缀，如 [I; ...], [B; ...]
        if self.pos + 1 < self.n and self.buf[self.pos+1] == ';':
            self.pos += 2

        res = []
        while True:
            self.skip_ws_and_commas()
            if self.pos >= self.n:
                break
            if self.buf[self.pos] == ']':
                self.pos += 1
                break

            # ⚠️ 死循环防护（P0）：同上，本轮必须推进 pos
            _guard = self.pos
            val = self.parse_value()
            res.append(val)
            if self.pos == _guard:
                self.pos += 1
        return res


def parse(text: str) -> Any:
    return SNBTParser(text).parse_value()


def is_simple_key(k: str) -> bool:
    return bool(re.match(r'^[a-zA-Z0-9_.\-+]+$', k))


def escape_str(s: str) -> str:
    s = s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
    return f'"{s}"'


def _fmt_float(val: float) -> str:
    """
    float 的最短无损往返文本。

    Python 3 的 repr(float) 保证 float(repr(x)) == x，因此用它替代原先的
    f"{val:.4f}"（会把 2.0357142857142705 截成 2.0357、把 1e-10 直接归零）。
    见 2026-10-20 测试报告 P0-2 / P1-2。
    """
    f = float(val)
    if not math.isfinite(f):
        # SNBT/Java 无法表示 inf / nan。宁可让保存失败，也不写出非法 token 让游戏加载崩掉。
        raise ValueError(f"SNBT 无法序列化非有限浮点数: {val!r}")
    s = repr(f)
    if '.' not in s and 'e' not in s and 'E' not in s:
        s += ".0"
    return s


def serialize(val: Any, indent: int = 0, inline: bool = False) -> str:
    tab = "\t" * indent
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    # 数值分支一律显式取基类值（int() / float()），
    # 不复用标记类的 __format__，从根上杜绝 P0-1 的 `SNBTLong(123)L` 回归。
    if isinstance(val, SNBTLong):
        return f"{int(val)}L"
    if isinstance(val, SNBTByte):
        return f"{int(val)}b"
    if isinstance(val, SNBTShort):
        return f"{int(val)}s"
    if isinstance(val, SNBTFloat):
        return f"{_fmt_float(val)}f"
    if isinstance(val, SNBTDouble):
        return f"{_fmt_float(val)}d"
    if isinstance(val, float):
        return f"{_fmt_float(val)}d"
    if isinstance(val, int):
        if val > 2147483647 or val < -2147483648:
            return f"{val}L"
        return str(val)
    if isinstance(val, str):
        return escape_str(val)

    if isinstance(val, list):
        if not val:
            return "[ ]"
        is_all_simple = len(val) <= 6 and all(isinstance(x, (str, int, float, bool)) for x in val)
        if is_all_simple:
            items_str = ", ".join(serialize(x, inline=True) for x in val)
            return f"[ {items_str} ]"

        lines = ["["]
        for it in val:
            lines.append(f"{tab}\t{serialize(it, indent+1)}")
        lines.append(f"{tab}]")
        return "\n".join(lines)

    if isinstance(val, dict):
        if not val:
            return "{ }"
        is_small = len(val) <= 2 and all(isinstance(v, (str, int, float, bool)) for v in val.values()) and inline
        if is_small:
            items = []
            for k, v in val.items():
                k_str = k if is_simple_key(k) else escape_str(k)
                items.append(f"{k_str}: {serialize(v, inline=True)}")
            return "{" + ", ".join(items) + "}"

        lines = ["{"]
        for k, v in val.items():
            k_str = k if is_simple_key(k) else escape_str(k)
            lines.append(f"{tab}\t{k_str}: {serialize(v, indent+1)}")
        lines.append(f"{tab}}}")
        return "\n".join(lines)

    return str(val)
