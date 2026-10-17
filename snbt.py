# -*- coding: utf-8 -*-
"""
FTB Quests 专用 SNBT (Stringified NBT) 解析与序列化引擎
参考 FTB Library (dev.ftb.mods.ftblibrary.snbt) 规范实现。
完全保留数据类型（如 0.0d 浮点数、1739313601983776999L 长整型、1b 字节型、布尔值等）。
"""

import re
from typing import Any, Union, Dict, List

# 浮点数标记类，确保写回 SNBT 时带有 'd' 后缀
class SNBTDouble(float):
    def __repr__(self):
        return f"SNBTDouble({super().__repr__()})"

# 长整型标记类，确保写回 SNBT 时带有 'L' 后缀
class SNBTLong(int):
    def __repr__(self):
        return f"SNBTLong({super().__repr__()})"

class SNBTByte(int):
    def __repr__(self):
        return f"SNBTByte({super().__repr__()})"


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
                try: return float(num_part)
                except ValueError: pass
            elif last == 'l':
                try: return SNBTLong(num_part)
                except ValueError: pass
            elif last == 'b':
                try: return SNBTByte(num_part)
                except ValueError: pass
            elif last == 's':
                try: return int(num_part)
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

            val = self.parse_value()
            res.append(val)
        return res


def parse(text: str) -> Any:
    return SNBTParser(text).parse_value()


def is_simple_key(k: str) -> bool:
    return bool(re.match(r'^[a-zA-Z0-9_.\-+]+$', k))


def escape_str(s: str) -> str:
    s = s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
    return f'"{s}"'


def serialize(val: Any, indent: int = 0, inline: bool = False) -> str:
    tab = "\t" * indent
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, SNBTLong):
        return f"{val}L"
    if isinstance(val, SNBTByte):
        return f"{val}b"
    if isinstance(val, SNBTDouble):
        s = f"{val:.4f}".rstrip('0').rstrip('.')
        if '.' not in s:
            s += ".0"
        return f"{s}d"
    if isinstance(val, float):
        s = f"{val:.4f}".rstrip('0').rstrip('.')
        if '.' not in s:
            s += ".0"
        return f"{s}d"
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
