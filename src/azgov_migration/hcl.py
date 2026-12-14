"""A small reader for the HCL that the Databricks Terraform provider exporter writes.

The exporter writes Terraform code that `terraform fmt` formatted. This reader understands that output: top-level
blocks, nested blocks, attributes, maps, lists on more than one line, and heredocs. It is not a full HCL parser.

The same reader is in skills/check-export/scripts/check_export.py. Keep the two copies the same.
Python standard library only.
"""
import re


def read_text(path):
    data = open(path, "rb").read()
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16")  # For example, output that Windows PowerShell 5.1 redirected to a file.
    return data.decode("utf-8-sig")


class Block:
    def __init__(self, kind, labels, file, line, parent=None):
        self.kind, self.labels, self.file, self.line, self.parent = kind, labels, file, line, parent
        self.attrs = {}      # key -> (raw value, line)
        self.children = []
        self.is_map = False  # True for a map value, for example tags = { ... }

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
        parts, b = [], self
        while b.parent is not None and b.parent.parent is not None:
            key = literal(b.attrs.get("task_key", (None,))[0]) or literal(b.attrs.get("job_cluster_key", (None,))[0])
            parts.append(f"{b.kind}[{key}]" if key else b.kind)
            b = b.parent
        return ".".join(reversed(parts))

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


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


TOP_RE = re.compile(r'^(resource|data)\s+"([^"]+)"\s+"([^"]+)"\s*\{\s*$')
TOP1_RE = re.compile(r'^(variable|provider|output|module)\s+"([^"]+)"\s*\{\s*$')
TOP0_RE = re.compile(r'^(terraform|locals)\s*\{\s*$')
NESTED_RE = re.compile(r'^([A-Za-z_][\w-]*)((?:\s+"[^"]*")*)\s*\{\s*$')
ATTR_RE = re.compile(r'^("[^"]+"|[A-Za-z_][\w-]*)\s*=\s*(.*)$')


def parse_tf(path, rel):
    root = Block("root", [], rel, 0)
    stack = [root]
    lines = read_text(path).split("\n")
    i, heredoc, pending = 0, None, None
    while i < len(lines):
        no, raw = i + 1, lines[i]
        i += 1
        s = raw.strip()
        if heredoc:
            if s == heredoc:
                heredoc = None
            continue
        if pending is not None:  # a list that continues on the next lines
            key, start, parts = pending
            parts.append(s)
            code = code_only(" ".join(parts)) or ""
            if code.count("[") <= code.count("]"):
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
            h = re.search(r"<<-?\s*([A-Za-z_]\w*)\s*$", vcode)
            if h:
                heredoc = h.group(1)
                stack[-1].attrs[key] = ("<<heredoc>>", no)
            elif vcode.count("[") > vcode.count("]"):
                pending = (key, no, [val])  # a list on more than one line
            elif vcode.endswith("{"):
                b = Block(key, [], rel, no, stack[-1])  # a map value, for example tags = { ... }
                b.is_map = True
                stack[-1].children.append(b)
                stack.append(b)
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
