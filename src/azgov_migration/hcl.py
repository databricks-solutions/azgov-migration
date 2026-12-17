"""A small reader for the HCL that the Databricks Terraform provider exporter writes.

The exporter writes Terraform code that `terraform fmt` formatted. This reader understands that output: top-level
blocks, nested blocks, attributes, maps, values on more than one line (lists, and function calls such as
`jsonencode({ ... })`), and heredocs. It is not a full HCL parser. Python standard library only.
"""

from __future__ import annotations

import json
import re


def read_text(path) -> str:
    data = open(path, "rb").read()
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16")  # For example, output that Windows PowerShell 5.1 redirected to a file.
    return data.decode("utf-8-sig")


class Block:
    def __init__(self, kind, labels, file, line, parent=None):
        self.kind, self.labels, self.file, self.line, self.parent = kind, labels, file, line, parent
        self.end = line        # the line of the closing brace
        self.attrs = {}        # name -> (raw value, line)
        self.children = []
        self.is_map = False    # True for a map value, for example tags = { ... }

    # The top-level block (resource, data, variable, ...) that contains this block.
    def top(self):
        b = self
        while b.parent is not None and b.parent.parent is not None:
            b = b.parent
        return b

    def address(self):
        t = self.top()
        if t.kind in ("resource", "data") and len(t.labels) == 2:
            return ("data." if t.kind == "data" else "") + f"{t.labels[0]}.{t.labels[1]}"
        return " ".join([t.kind] + t.labels)

    def path(self):
        """The path below the top-level block, with task and job cluster keys, for example task[etl].new_cluster."""
        parts, b = [], self
        while b.parent is not None and b.parent.parent is not None:
            key = literal(b.attrs.get("task_key", (None,))[0]) or literal(b.attrs.get("job_cluster_key", (None,))[0])
            parts.append(f"{b.kind}[{key}]" if key else b.kind)
            b = b.parent
        return ".".join(reversed(parts))

    def index_path(self):
        """The path below the top-level block, with the position of each block, for example task[0].new_cluster[0]."""
        parts, b = [], self
        while b.parent is not None and b.parent.parent is not None:
            if b.is_map:
                parts.append(b.kind)
            else:
                same = [c for c in b.parent.children if c.kind == b.kind and not c.is_map]
                parts.append(f"{b.kind}[{same.index(b)}]")
            b = b.parent
        return ".".join(reversed(parts))

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    # Accessors for attributes and nested blocks.
    def raw(self, name):
        return self.attrs.get(name, (None, None))[0]

    def line_of(self, name=None):
        """The line of an attribute or of the first nested block with this name, else the line of this block."""
        if name in self.attrs:
            return self.attrs[name][1]
        for c in self.children:
            if c.kind == name:
                return c.line
        return self.line

    def value(self, name):
        """The value of an attribute: a decoded string, a number, a boolean, a list, or "${...}" for an expression."""
        raw = self.raw(name)
        if raw is None:
            return None
        return decode(raw)

    def blocks(self, kind):
        return [c for c in self.children if c.kind == kind and not c.is_map]

    def block(self, kind):
        found = self.blocks(kind)
        return found[0] if found else None

    def has(self, name):
        return name in self.attrs or any(c.kind == name for c in self.children)

    def map(self, name):
        """The values of a map, for example spark_conf = { ... }, as a dict. Empty if there is no map."""
        for c in self.children:
            if c.kind == name and c.is_map:
                return {k: decode(v) for k, (v, _) in c.attrs.items()}
        raw = self.raw(name)
        if raw and raw.startswith("{"):  # a map on one line
            return {m.group(1) or m.group(2): decode(m.group(3).strip())
                    for m in re.finditer(r'(?:"([^"]+)"|([A-Za-z_][\w.-]*))\s*[=:]\s*("(?:[^"\\]|\\.)*"|[^,}]+)', raw)}
        return {}

    def map_lines(self, name):
        """The line of each key of a map on more than one line."""
        for c in self.children:
            if c.kind == name and c.is_map:
                return {k: line for k, (_, line) in c.attrs.items()}
        return {}


def code_only(line):
    """Return the line without the contents of double-quoted strings. Return None if a string is not closed."""
    out, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c == '"':
            out.append('"')
            i += 1
            while i < n and line[i] != '"':
                i += 2 if line[i] == "\\" else 1
            if i >= n:
                return None
            out.append('"')
            i += 1
        elif c == "#" or line.startswith("//", i):
            break
        else:
            out.append(c)
            i += 1
    return "".join(out)


def open_brackets(code):
    """The number of brackets that the code opens and does not close."""
    return sum(code.count(c) for c in "([{") - sum(code.count(c) for c in ")]}")


TOP_RE = re.compile(r'^(resource|data)\s+"([^"]+)"\s+"([^"]+)"\s*\{\s*$')
TOP1_RE = re.compile(r'^(variable|provider|output|module)\s+"([^"]+)"\s*\{\s*$')
TOP0_RE = re.compile(r'^(terraform|locals)\s*\{\s*$')
NESTED_RE = re.compile(r'^([A-Za-z_][\w-]*)((?:\s+"[^"]*")*)\s*\{\s*$')
ATTR_RE = re.compile(r'^("[^"]+"|[A-Za-z_][\w-]*)\s*=\s*(.*)$')
HEREDOC_RE = re.compile(r"<<(-?)\s*([A-Za-z_]\w*)\s*$")


def parse_tf(path, rel):
    """Read a .tf file. Return a root block whose children are the top-level blocks."""
    root = Block("root", [], rel, 0)
    stack = [root]
    lines = read_text(path).split("\n")
    i, heredoc, pending = 0, None, None
    while i < len(lines):
        no, raw = i + 1, lines[i]
        i += 1
        s = raw.strip()
        if heredoc is not None:
            key, start, marker, indented, body = heredoc
            if s == marker:
                text = "\n".join(body)
                if indented:  # <<- removes the common indentation
                    width = min((len(x) - len(x.lstrip()) for x in body if x.strip()), default=0)
                    text = "\n".join(x[width:] for x in body)
                stack[-1].attrs[key] = (json.dumps(text + "\n"), start)
                heredoc = None
            else:
                body.append(raw)
            continue
        if pending is not None:  # a value that continues on the next lines
            key, start, parts = pending
            parts.append(s)
            code = code_only(" ".join(parts)) or ""
            if open_brackets(code) <= 0:
                stack[-1].attrs[key] = (" ".join(parts), start)
                pending = None
            continue
        if not s or s.startswith("#") or s.startswith("//"):
            continue
        code = code_only(s)
        if code is None:
            continue
        if code.startswith("}"):
            if len(stack) > 1:
                stack[-1].end = no
                stack.pop()
            continue
        m = TOP_RE.match(s) or TOP1_RE.match(s) or TOP0_RE.match(s)
        if m and len(stack) == 1:
            b = Block(m.group(1), list(m.groups()[1:]), rel, no, stack[-1])
            stack[-1].children.append(b)
            stack.append(b)
            continue
        m = NESTED_RE.match(s)
        if m and len(stack) > 1:
            b = Block(m.group(1), re.findall(r'"([^"]*)"', m.group(2)), rel, no, stack[-1])
            stack[-1].children.append(b)
            stack.append(b)
            continue
        m = ATTR_RE.match(s)
        if m and len(stack) > 1:
            key, val = m.group(1).strip('"'), m.group(2).strip()
            vcode = code_only(val) or ""
            h = HEREDOC_RE.search(vcode)
            if h:
                heredoc = (key, no, h.group(2), h.group(1) == "-", [])
            elif vcode.strip() == "{":
                b = Block(key, [], rel, no, stack[-1])  # a map value, for example tags = { ... }
                b.is_map = True
                stack[-1].children.append(b)
                stack.append(b)
            elif open_brackets(vcode) > 0:
                pending = (key, no, [val])  # a list or a function call on more than one line
            else:
                stack[-1].attrs[key] = (val, no)
            continue
        if code.rstrip().endswith("{"):
            # Another block form. Track it, so that its closing brace does not close the parent block.
            b = Block(s.split()[0], [], rel, no, stack[-1])
            stack[-1].children.append(b)
            stack.append(b)
    return root


def hcl_string(raw):
    """Decode a quoted HCL string literal. Return None if raw is not a literal (for example a reference)."""
    if raw is None or len(raw) < 2 or raw[0] != '"' or raw[-1] != '"':
        return None
    body = raw[1:-1]
    if code_only(raw) != '""':
        return None  # more than one string, or text outside the string
    out, i = [], 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            e = body[i + 1]
            if e == "u" and i + 5 < len(body):
                out.append(chr(int(body[i + 2:i + 6], 16)))
                i += 6
                continue
            out.append({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}.get(e, e))
            i += 2
        elif body.startswith("$${", i) or body.startswith("%%{", i):
            out.append(body[i + 1:i + 3])
            i += 3
        elif body.startswith("${", i) or body.startswith("%{", i):
            return None  # a template with an interpolation
        else:
            out.append(c)
            i += 1
    return "".join(out)


def literal(raw):
    return hcl_string(raw) if raw else None


def hcl_list(raw):
    """Return (literal strings, number of items that are not literals) for a list value."""
    if not raw or not raw.startswith("["):
        return [], 1
    items, other, body = [], 0, raw.strip()[1:-1]
    for part in re.findall(r'"(?:[^"\\]|\\.)*"|[^,\s][^,]*', body):
        v = hcl_string(part.strip())
        if v is None:
            other += 1
        else:
            items.append(v)
    return items, other


def decode(raw):
    """Decode a raw value: a string, a number, a boolean, null, a list, or "${...}" for any other expression."""
    raw = raw.strip()
    s = hcl_string(raw)
    if s is not None:
        return s
    if raw in ("true", "false"):
        return raw == "true"
    if raw == "null":
        return None
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    if re.fullmatch(r"-?\d+\.\d+(?:[eE][-+]?\d+)?", raw):
        return float(raw)
    if raw.startswith("[") and raw.endswith("]") and open_brackets(code_only(raw) or "") == 0:
        parts = re.findall(r'"(?:[^"\\]|\\.)*"|[^,\s][^,]*', raw[1:-1])
        return [decode(p) for p in parts if p.strip()]
    return "${" + raw + "}"


def jsonencode_object(raw):
    """Return the JSON text of jsonencode({ ... }) with a literal object, or None for any other expression."""
    m = re.fullmatch(r"jsonencode\((.*)\)", raw.strip(), re.S)
    if not m:
        return None
    tokens = re.findall(r'"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|true|false|null|[A-Za-z_][\w-]*|[{}\[\],:=]',
                        m.group(1))
    out, prev = [], None
    for tok in tokens:
        if tok == "=":
            tok = ":"
        elif re.fullmatch(r"[A-Za-z_][\w-]*", tok) and tok not in ("true", "false", "null"):
            tok = json.dumps(tok)  # a key without quotes
        # HCL separates object items with a new line or a comma. JSON needs a comma.
        if prev is not None and prev not in "{[,:" and tok not in "}],:":
            out.append(",")
        out.append(tok)
        prev = tok if tok in "{}[],:" else "v"
    text = "".join(out)
    try:
        json.loads(text)
    except ValueError:
        return None
    return text
