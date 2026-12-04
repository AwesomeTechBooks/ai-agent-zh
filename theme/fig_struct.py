"""`struct` 图：把示例录制下来的请求体和响应体画成嵌套的图块。

数据不写在图的 JSON 里，构建时从 cassette 读出来，所以图里的每个字段、
每个数值都和那次真实运行一致；重新录制后图会跟着变。图的 JSON 只决定
看哪几次调用、显示哪些字段、给哪些字段加说明。

    {
      "kind": "struct",
      "title": "…", "alt": "…",
      "source": "code/ch02/2_1_first_call.cassette.jsonl",
      "show": "request",                      # 先显示哪一面（request/response）
      "rows": [
        {"call": 0, "label": "第 1 次",
         "request":  {"only": [...], "hide": [...], "fold": [...], "muted": [...],
                      "clip": 40, "clipAt": {...}, "full": [...],
                      "marks": {"路径": {"note": "短说明", "tone": "hot", "more": "悬停时的长说明", "rel": [...]}},
                      "tips":  {"路径": "悬停时的说明"}},
         "response": {..., "chunks": [0, 1, -1]}}
      ]
    }

路径用点分隔，数组下标写数字（负数从末尾数），`*` 匹配任意一段：
`choices.0.message.content`、`*.id`。流式响应（`chunks`）的根是 chunk 数组，
路径从 chunk 下标开始，例如 `-1.usage`。

说明文字里可以写 `代码` 和 **加粗**，还可以用占位符引用录制里的值：
`{=.}` 是这个字段自己的值，`{=usage.prompt_tokens}` 是同一面板里的字段，
`{=#1.response:usage.prompt_tokens}` 是第 2 行（从 0 数）响应体里的字段；
末尾加 `|len` 取长度（字符串的字数、数组的项数）：`{=messages.0.content|len}`。

只用 Python 标准库；fig_preprocess.py 和 scripts/check_figs.py 共用。
页面上的切换、悬停说明由 theme/fig-struct.js 负责，样式在 theme/fig-struct.css。
"""
from __future__ import annotations

import html
import json
import os
import re

SPEC_KEYS = {"kind", "title", "alt", "source", "rows", "show"}
ROW_KEYS = {"call", "label", "request", "response"}
PANEL_KEYS = {"only", "hide", "fold", "muted", "clip", "clipAt", "full", "marks", "tips", "chunks"}
MARK_KEYS = {"note", "tone", "more", "rel"}
TIP_KEYS = {"text", "rel"}
SIDES = ("request", "response")
TONES = {"hot", "ok", "bad", "wait", "muted"}
# 程序一般用不到的元数据（编号、时间戳、服务端指纹），画成灰色。
DEFAULT_MUTED = ["id", "created", "system_fingerprint", "*.id", "*.created", "*.system_fingerprint"]
ROLE_CLASS = {"system": "sys", "user": "usr", "assistant": "ast", "tool": "tool"}
DEFAULT_CLIP = 40
WIDE_AT = 14          # 比这长的字符串另起一行，占满整个宽度
NOTE_MAX = 40         # 图下编号说明的长度
MORE_MAX = 400        # 悬停说明的长度
FULL_MAX = 4000       # 悬停框里显示的完整字符串最多多长
TPL_RE = re.compile(r"\{=(?:#(\d+)\.(request|response):)?([^{}]*)\}")
SIDE_NAME = {"request": "请求体", "response": "响应体"}
# OpenAI SDK 没有的参数，代码里要放进 extra_body，发请求时合并到请求体顶层
EXTRA_BODY = {"thinking"}


class StructError(Exception):
    pass


def esc(text: object) -> str:
    return html.escape(str(text), quote=True)


def rich(text: object) -> str:
    """`代码` → <code>，**加粗** → <strong>，其余转义。"""
    s = str(text)
    out: list[str] = []
    i = 0
    bold = False
    while i < len(s):
        if s[i] == "`":
            j = s.find("`", i + 1)
            if j > i + 1:
                out.append("<code>" + esc(s[i + 1:j]) + "</code>")
                i = j + 1
                continue
        if s.startswith("**", i):
            out.append("</strong>" if bold else "<strong>")
            bold = not bold
            i += 2
            continue
        out.append(esc(s[i]))
        i += 1
    if bold:
        out.append("</strong>")
    return "".join(out)


def paragraphs(text) -> list[str]:
    if isinstance(text, list):
        return [str(t) for t in text]
    return [p for p in str(text).split("\n\n") if p.strip()]


# ---------------------------------------------------------------------------
# 读 cassette
# ---------------------------------------------------------------------------

def load_calls(src_dir: str, source: str) -> list[dict]:
    path = os.path.normpath(os.path.join(src_dir, source))
    if not os.path.isfile(path):
        raise StructError("cassette not found: " + source)
    calls = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                calls.append(json.loads(line))
    return calls


def parse_body(call: dict):
    """返回 (kind, data, done)：kind 是 'json' 或 'sse'。"""
    ctype = call.get("content_type", "")
    body = call.get("body", "")
    if ctype.startswith("text/event-stream"):
        chunks, done = [], False
        for line in body.split("\n"):
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                done = True
                continue
            chunks.append(json.loads(payload))
        return "sse", chunks, done
    try:
        return "json", json.loads(body), False
    except (TypeError, ValueError):
        return "json", body, False


def side_root(call: dict, side: str):
    if side == "request":
        return call.get("request", {}), None
    kind, data, done = parse_body(call)
    return data, {"kind": kind, "done": done}


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------

def split(path: str) -> list[str]:
    return [p for p in str(path).split(".") if p != ""]


def normalize(parts: list[str], data) -> list[str] | None:
    """把负下标换成正下标；路径不存在（或含 `*`）返回 None。"""
    out = []
    node = data
    for part in parts:
        if isinstance(node, list):
            try:
                idx = int(part)
            except ValueError:
                return None
            if idx < 0:
                idx += len(node)
            if not 0 <= idx < len(node):
                return None
            out.append(str(idx))
            node = node[idx]
        elif isinstance(node, dict):
            if part not in node:
                return None
            out.append(part)
            node = node[part]
        else:
            return None
    return out


def get(data, parts: list[str]):
    node = data
    for part in parts:
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


def matches(pattern: list[str], parts: list[str]) -> bool:
    return len(pattern) == len(parts) and all(p == "*" or p == q for p, q in zip(pattern, parts))


def exists(pattern: list[str], data) -> bool:
    """模式（可含 `*`）至少匹配一个真实存在的节点。"""
    def walk(node, rest):
        if not rest:
            return True
        head, tail = rest[0], rest[1:]
        if isinstance(node, dict):
            if head == "*":
                return any(walk(v, tail) for v in node.values())
            return head in node and walk(node[head], tail)
        if isinstance(node, list):
            if head == "*":
                return any(walk(v, tail) for v in node)
            try:
                idx = int(head)
            except ValueError:
                return False
            if idx < 0:
                idx += len(node)
            return 0 <= idx < len(node) and walk(node[idx], tail)
        return False
    return walk(data, pattern)


def json_path(parts: list[str], chunked: bool) -> str:
    out = ""
    segs = parts[1:] if chunked else parts
    for p in segs:
        out += "[" + p + "]" if p.isdigit() else ("." + p if out else p)
    if chunked and parts:
        return "chunk " + str(int(parts[0]) + 1) + (" › " + out if out else "")
    return out or "（整个）"


def py_expr(parts: list[str], side: str, chunked: bool, status) -> str | None:
    """读者在代码里怎么拿到这个字段。"""
    if side == "request":
        if not parts:
            return None
        if len(parts) == 1:
            if parts[0] in EXTRA_BODY:
                return 'create(extra_body={"' + parts[0] + '": …})'
            return "create(" + parts[0] + "=…)"
        out = parts[0]
        for p in parts[1:]:
            out += "[" + p + "]" if p.isdigit() else '["' + p + '"]'
        return out
    if isinstance(status, int) and status >= 400:
        return None
    if chunked:
        if len(parts) <= 1:
            return "chunk"
        base, segs = "chunk", parts[1:]
    else:
        base, segs = "response", parts
    for p in segs:
        base += "[" + p + "]" if p.isdigit() else "." + p
    return base


def type_desc(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "布尔"
    if isinstance(value, int):
        return "整数"
    if isinstance(value, float):
        return "小数"
    if isinstance(value, str):
        return "字符串 · " + str(len(value)) + " 字" if value else "字符串 · 空串"
    if isinstance(value, dict):
        return "对象 · " + str(len(value)) + " 个字段"
    return "数组 · " + str(len(value)) + " 项"


def short_value(value) -> str:
    """说明框里“另一列”的值：标量原样（字符串加引号、截短），容器写类型。"""
    if isinstance(value, (dict, list)):
        return type_desc(value)
    if isinstance(value, str):
        return '"' + (value if len(value) <= 24 else value[:24] + "…") + '"'
    return fmt_value(value)


def fmt_value(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


# ---------------------------------------------------------------------------
# 检查
# ---------------------------------------------------------------------------

def _panels(spec: dict, calls: list[dict]):
    """逐个产出 (行号, side, 面板配置, 数据根, 流式信息, call)。"""
    for r, row in enumerate(spec.get("rows") or []):
        if not isinstance(row, dict):
            continue
        call_no = row.get("call", 0)
        if not isinstance(call_no, int) or not 0 <= call_no < len(calls):
            continue
        for side in SIDES:
            cfg = row.get(side)
            if cfg in (None, False):
                continue
            if cfg is True:
                cfg = {}
            if not isinstance(cfg, dict):
                continue
            data, info = side_root(calls[call_no], side)
            yield r, side, cfg, data, info, calls[call_no]


def _check_text(errors: list[str], where: str, text, roots: dict, row: int, side: str, self_ok: bool):
    for para in paragraphs(text):
        for m in TPL_RE.finditer(para):
            r = int(m.group(1)) if m.group(1) else row
            s = m.group(2) or side
            path, _, filt = m.group(3).strip().partition("|")
            if filt not in ("", "len"):
                errors.append(f"{where}: {m.group(0)}: unknown filter {filt!r}")
            if path == ".":
                if not self_ok:
                    errors.append(f"{where}: {{=.}} needs a single field")
                continue
            if (r, s) not in roots:
                errors.append(f"{where}: {m.group(0)} points to a missing panel")
                continue
            if normalize(split(path), roots[(r, s)]) is None:
                errors.append(f"{where}: {m.group(0)}: no such field in the recording")


def validate(spec: dict, src_dir: str) -> list[str]:
    errors: list[str] = []
    for key in spec:
        if key not in SPEC_KEYS:
            errors.append(f"unknown field {key!r}")
    if spec.get("show", "request") not in SIDES:
        errors.append("show must be 'request' or 'response'")
    source = spec.get("source")
    if not isinstance(source, str) or not source:
        return errors + ["struct needs 'source' (a cassette under src/)"]
    try:
        calls = load_calls(src_dir, source)
    except (StructError, ValueError, OSError) as exc:
        return errors + [str(exc)]
    rows = spec.get("rows")
    if not isinstance(rows, list) or not rows:
        return errors + ["struct needs a non-empty 'rows' array"]
    if len(rows) > 2:
        errors.append("at most 2 rows (they are drawn side by side)")
    for r, row in enumerate(rows):
        where = f"rows[{r}]"
        if not isinstance(row, dict):
            errors.append(where + " is not an object")
            continue
        for key in row:
            if key not in ROW_KEYS:
                errors.append(f"{where}: unknown field {key!r}")
        call_no = row.get("call", 0)
        if not isinstance(call_no, int) or not 0 <= call_no < len(calls):
            errors.append(f"{where}: call {call_no!r} out of range (cassette has {len(calls)})")
            continue
        sides = [s for s in SIDES if row.get(s) not in (None, False)]
        if not sides:
            errors.append(where + ": needs 'request' or 'response'")
        for side in sides:
            if not isinstance(row[side], (dict, bool)):
                errors.append(f"{where}.{side} must be an object or true")

    roots = {(r, side): data for r, side, _cfg, data, _info, _call in _panels(spec, calls)}
    for r, side, panel, data, info, _call in _panels(spec, calls):
        where = f"rows[{r}].{side}"
        for key in panel:
            if key not in PANEL_KEYS:
                errors.append(f"{where}: unknown field {key!r}")
        if "chunks" in panel:
            if side != "response" or not info or info["kind"] != "sse":
                errors.append(f"{where}: 'chunks' only works on a streamed response")
                continue
            picks = panel["chunks"]
            if not isinstance(picks, list) or not picks:
                errors.append(f"{where}.chunks must be a non-empty list")
                continue
            for p in picks:
                if not isinstance(p, int) or not -len(data) <= p < len(data):
                    errors.append(f"{where}.chunks: {p!r} out of range ({len(data)} chunks)")
        elif info and info["kind"] == "sse":
            errors.append(f"{where}: streamed response needs 'chunks'")
        for key in ("only", "hide", "fold", "muted", "full"):
            value = panel.get(key, [])
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                errors.append(f"{where}.{key} must be a list of paths")
                continue
            for path in value:
                if not exists(split(path), data):
                    errors.append(f"{where}.{key}: no field at {path!r} in the recording")
        clip = panel.get("clip", DEFAULT_CLIP)
        if not isinstance(clip, int) or clip < 4:
            errors.append(f"{where}.clip must be an integer >= 4")
        clip_at = panel.get("clipAt", {})
        if not isinstance(clip_at, dict):
            errors.append(f"{where}.clipAt must be an object of path: length")
        else:
            for path, n in clip_at.items():
                if not isinstance(n, int) or n < 4:
                    errors.append(f"{where}.clipAt[{path!r}] must be an integer >= 4")
                if not exists(split(path), data):
                    errors.append(f"{where}.clipAt: no field at {path!r} in the recording")
        for group, allowed in (("marks", MARK_KEYS), ("tips", TIP_KEYS)):
            entries = panel.get(group, {})
            if not isinstance(entries, dict):
                errors.append(f"{where}.{group} must be an object")
                continue
            for path, entry in entries.items():
                w = f"{where}.{group}[{path!r}]"
                if "*" in split(path):
                    errors.append(f"{w}: no wildcards here")
                    continue
                if normalize(split(path), data) is None:
                    errors.append(f"{w}: no field at this path in the recording")
                    continue
                if isinstance(entry, str):
                    entry = {"note": entry} if group == "marks" else {"text": entry}
                if not isinstance(entry, dict):
                    errors.append(f"{w} must be a string or object")
                    continue
                extra = set(entry) - allowed
                if extra:
                    errors.append(f"{w}: unknown {sorted(extra)}")
                if group == "marks":
                    if entry.get("tone", "hot") not in TONES:
                        errors.append(f"{w}: unknown tone {entry.get('tone')!r}")
                    note = entry.get("note", "")
                    if not isinstance(note, str) or len(note) > NOTE_MAX:
                        errors.append(f"{w}: note must be a string of at most {NOTE_MAX} characters")
                    _check_text(errors, w, note, roots, r, side, True)
                body = entry.get("more" if group == "marks" else "text", "")
                if not isinstance(body, (str, list)):
                    errors.append(f"{w}: text must be a string or a list of paragraphs")
                    continue
                if sum(len(p) for p in paragraphs(body)) > MORE_MAX:
                    errors.append(f"{w}: hover text longer than {MORE_MAX} characters; split it or move it to the prose")
                _check_text(errors, w, body, roots, r, side, True)
                rel = entry.get("rel", [])
                if not isinstance(rel, list):
                    errors.append(f"{w}.rel must be a list of paths")
                    continue
                for rp in rel:
                    if normalize(split(str(rp)), data) is None:
                        errors.append(f"{w}.rel: no field at {rp!r} in the recording")
            if group == "tips":
                for path in set(entries) & set(panel.get("marks", {})):
                    errors.append(f"{where}: {path!r} is in both marks and tips; use the mark's 'more'")
    return errors


# ---------------------------------------------------------------------------
# 画
# ---------------------------------------------------------------------------

class Context:
    """整张图共用：编号、说明列表、悬停数据、各面板的数据根。"""

    def __init__(self, roots: dict):
        self.roots = roots
        self.counter = 0
        self.legend: list[dict] = []
        self.data: dict[str, dict] = {}
        self.next_key = 0

    def key(self) -> str:
        self.next_key += 1
        return str(self.next_key)

    def fill(self, text: str, row: int, side: str, parts: list[str]) -> str:
        def sub(m):
            r = int(m.group(1)) if m.group(1) else row
            s = m.group(2) or side
            path, _, filt = m.group(3).strip().partition("|")
            root = self.roots[(r, s)]
            target = parts if path == "." else normalize(split(path), root)
            value = get(root, target)
            if filt == "len":
                return str(len(value))
            return fmt_value(value)
        return TPL_RE.sub(sub, text)

    def html_text(self, text, row: int, side: str, parts: list[str]) -> str:
        return "".join("<p>" + rich(self.fill(p, row, side, parts)) + "</p>" for p in paragraphs(text))


class Panel:
    def __init__(self, ctx: Context, row: int, side: str, cfg: dict, data, call: dict, info):
        self.ctx = ctx
        self.row = row
        self.side = side
        self.data = data
        self.chunked = bool(info and info["kind"] == "sse")
        self.status = call.get("status") if side == "response" else None
        self.only = [split(p) for p in cfg.get("only", [])]
        self.hide = [split(p) for p in cfg.get("hide", [])]
        self.fold = [split(p) for p in cfg.get("fold", [])]
        self.muted = [split(p) for p in DEFAULT_MUTED + cfg.get("muted", [])]
        self.full = [split(p) for p in cfg.get("full", [])]
        self.clip = cfg.get("clip", DEFAULT_CLIP)
        self.clip_at = [(split(p), n) for p, n in (cfg.get("clipAt") or {}).items()]
        self.entries: dict[tuple, dict] = {}
        for path, mark in (cfg.get("marks") or {}).items():
            mark = {"note": mark} if isinstance(mark, str) else dict(mark)
            mark["_mark"] = True
            self.entries[tuple(normalize(split(path), data))] = mark
        for path, tip in (cfg.get("tips") or {}).items():
            tip = {"more": tip} if isinstance(tip, str) else {"more": tip.get("text", ""), "rel": tip.get("rel", [])}
            self.entries[tuple(normalize(split(path), data))] = tip
        self.keys: dict[tuple, str] = {}
        self.pending_rel: list[tuple[str, list[str]]] = []

    # -- 规则 ---------------------------------------------------------------

    def any_match(self, patterns, parts):
        return any(matches(p, parts) for p in patterns)

    def visible(self, parts: list[str]) -> bool:
        if self.any_match(self.hide, parts):
            return False
        if not self.only:
            return True
        for p in self.only:
            n = min(len(p), len(parts))
            if all(a == "*" or a == b for a, b in zip(p[:n], parts[:n])):
                return True
        return False

    # -- 悬停数据 -------------------------------------------------------------

    def hover(self, parts: list[str], value, clipped: bool) -> tuple[str, str, str]:
        """登记一个可悬停的元素，返回 (data-k 属性, 额外的 class, 编号小圆标)。"""
        k = self.ctx.key()
        self.keys[tuple(parts)] = k
        item = {
            "side": self.side,
            "path": json_path(parts, self.chunked),
            "type": type_desc(value),
            "short": short_value(value),
            "_id": (self.row, self.side, tuple(parts)),
        }
        py = py_expr(parts, self.side, self.chunked, self.status)
        if py:
            item["py"] = py
        if isinstance(value, str) and (clipped or len(value) > WIDE_AT):
            item["value"] = value[:FULL_MAX]
        cls, badge = "", ""
        entry = self.entries.get(tuple(parts))
        if entry:
            if entry.get("more"):
                item["more"] = self.ctx.html_text(entry["more"], self.row, self.side, parts)
                cls += " st-has-tip"
            if entry.get("rel"):
                self.pending_rel.append((k, [str(p) for p in entry["rel"]]))
            if entry.get("_mark"):
                tone = entry.get("tone", "hot")
                cls += " st-mark st-tone-" + tone
                item["tone"] = tone
                note = entry.get("note", "")
                if note:
                    self.ctx.counter += 1
                    num = self.ctx.counter
                    note_html = rich(self.ctx.fill(note, self.row, self.side, parts))
                    item["num"], item["note"] = num, note_html
                    badge = '<span class="st-badge st-badge-' + tone + '">' + str(num) + "</span>"
                    self.ctx.legend.append({"num": num, "tone": tone, "note": note_html, "k": k,
                                            "side": self.side, "more": item.get("more", "")})
        if self.any_match(self.muted, parts):
            cls += " st-muted"
        self.ctx.data[k] = item
        return ' data-k="' + k + '"', cls, badge

    def resolve_rel(self) -> None:
        for k, paths in self.pending_rel:
            ks = []
            for p in paths:
                target = self.keys.get(tuple(normalize(split(p), self.data) or []))
                if target:
                    ks.append(target)
            if ks:
                self.ctx.data[k]["rel"] = ks

    # -- 叶子 ---------------------------------------------------------------

    def limit(self, parts) -> int | None:
        if self.any_match(self.full, parts):
            return None
        limit = self.clip
        for pattern, n in self.clip_at:
            if matches(pattern, parts):
                limit = n
        return limit

    def scalar(self, value, parts) -> tuple[str, bool]:
        if value is None:
            return '<span class="st-val st-null">null</span>', False
        if isinstance(value, bool):
            return '<span class="st-val st-bool">' + ("true" if value else "false") + "</span>", False
        if isinstance(value, (int, float)):
            return '<span class="st-val st-num">' + esc(value) + "</span>", False
        text = str(value)
        if text == "":
            return '<span class="st-val st-str st-empty">""<span class="st-len">空串</span></span>', False
        limit = self.limit(parts)
        shown = text if limit is None or len(text) <= limit else text[:limit]
        body = esc(shown).replace("\n", '<span class="st-nl" title="换行">↵</span>')
        out = '<span class="st-val st-str">"' + body
        if shown != text:
            out += '<span class="st-more">…</span>"<span class="st-len">共 ' + str(len(text)) + " 字</span>"
        else:
            out += '"'
        return out + "</span>", shown != text

    # -- 容器 ---------------------------------------------------------------

    def type_tag(self, value) -> str:
        if isinstance(value, dict):
            return '<span class="st-type">{' + str(len(value)) + "}</span>"
        return '<span class="st-type">[' + str(len(value)) + "]</span>"

    def field(self, key: str, value, parts: list[str]) -> str:
        keyhtml = '<span class="st-key">' + esc(key) + "</span>"
        container = isinstance(value, (dict, list))
        if container and (self.any_match(self.fold, parts) or len(value) == 0):
            if len(value) == 0:
                body = ("{}" if isinstance(value, dict) else "[]") + '<span class="st-len">' + \
                       ("空对象" if isinstance(value, dict) else "空数组") + "</span>"
                cls0 = " st-empty"
            else:
                body = ("{…}" if isinstance(value, dict) else "[…]") + '<span class="st-len">' + \
                       (f"{len(value)} 个字段" if isinstance(value, dict) else f"{len(value)} 项") + "</span>"
                cls0 = ""
            attr, cls, badge = self.hover(parts, value, False)
            return ('<div class="st-kv' + cls + '"' + attr + '><span class="st-k">' + keyhtml + badge
                    + '</span><span class="st-val st-fold' + cls0 + '">' + body + "</span></div>")
        if not container:
            valhtml, clipped = self.scalar(value, parts)
            attr, cls, badge = self.hover(parts, value, clipped)
            if isinstance(value, str) and len(value) > WIDE_AT:
                cls += " st-wide"
            return ('<div class="st-kv' + cls + '"' + attr + '><span class="st-k">' + keyhtml + badge
                    + "</span>" + valhtml + "</div>")
        attr, cls, badge = self.hover(parts, value, False)
        inner = self.container(value, parts)
        return ('<div class="st-field' + cls + '"><div class="st-head"' + attr + ">" + keyhtml
                + self.type_tag(value) + badge + "</div>" + inner + "</div>")

    def container(self, value, parts: list[str]) -> str:
        if isinstance(value, dict):
            rows = [self.field(k, v, parts + [k]) for k, v in value.items() if self.visible(parts + [k])]
            return '<div class="st-obj">' + "".join(rows) + "</div>"
        items = []
        for i, item in enumerate(value):
            sub = parts + [str(i)]
            if self.visible(sub):
                items.append(self.item(i, item, sub))
        return '<div class="st-arr">' + "".join(items) + "</div>"

    def item(self, index: int, item, parts: list[str], label: str | None = None) -> str:
        attr, cls, badge = self.hover(parts, item, False)
        role = item.get("role") if isinstance(item, dict) else None
        if role in ROLE_CLASS:
            cls += " st-role-" + ROLE_CLASS[role]
        head = '<span class="st-idx">' + esc(label if label is not None else index) + "</span>"
        if role:
            head += '<span class="st-role">' + esc(role) + "</span>"
        if isinstance(item, (dict, list)):
            body = self.container(item, parts)
        else:
            valhtml, _ = self.scalar(item, parts)
            body = '<div class="st-obj"><div class="st-kv"><span class="st-k"></span>' + valhtml + "</div></div>"
        return ('<div class="st-card' + cls + '"><div class="st-card-head"' + attr + ">" + head + badge
                + "</div>" + body + "</div>")

    def root(self) -> str:
        if isinstance(self.data, (dict, list)):
            return self.container(self.data, [])
        valhtml, _ = self.scalar(self.data, [])
        return '<div class="st-obj"><div class="st-kv"><span class="st-k"></span>' + valhtml + "</div></div>"

    def chunks(self, picks: list[int], done: bool) -> str:
        n = len(self.data)
        order = sorted({p + n if p < 0 else p for p in picks})
        out, prev = [], -1
        for idx in order:
            if idx - prev > 1:
                out.append('<div class="st-gap">⋯ 中间 ' + str(idx - prev - 1) + " 个 chunk ⋯</div>")
            out.append(self.item(idx, self.data[idx], [str(idx)], label="chunk " + str(idx + 1)))
            prev = idx
        if prev < n - 1:
            out.append('<div class="st-gap">⋯ 后面 ' + str(n - 1 - prev) + " 个 chunk ⋯</div>")
        if done:
            out.append('<div class="st-done"><code>data: [DONE]</code><span class="st-len">流结束</span></div>')
        return '<div class="st-arr st-chunks">' + "".join(out) + "</div>"


def status_chip(status) -> str:
    tone = "ok" if isinstance(status, int) and status < 400 else "bad"
    return '<span class="st-status st-status-' + tone + '">' + esc(status) + "</span>"


def render(spec: dict, src_dir: str) -> tuple[str, str]:
    """返回 (图块 HTML, 图下说明 HTML)。调用前先 validate。"""
    calls = load_calls(src_dir, spec["source"])
    roots = {(r, side): data for r, side, _cfg, data, _info, _call in _panels(spec, calls)}
    ctx = Context(roots)
    rows = spec["rows"]
    sides_used = [s for s in SIDES if any(row.get(s) not in (None, False) for row in rows)]
    toggle = len(sides_used) == 2
    show = spec.get("show", "request") if toggle else sides_used[0]

    # 切换按钮上的说明：接口、状态码、chunk 数（取第一行的调用）
    first = calls[rows[0].get("call", 0)]
    endpoint = esc(first.get("method", "POST")) + " " + esc(first.get("path", ""))
    statuses = sorted({calls[row.get("call", 0)].get("status") for row in rows}, key=str)
    resp_extra = "".join(status_chip(s) for s in statuses)
    kind0, data0, _ = parse_body(first)
    if kind0 == "sse":
        resp_extra += '<span class="st-sub">流式 · ' + str(len(data0)) + " 个 chunk</span>"

    cols = []
    panels: list[Panel] = []
    for r, row in enumerate(rows):
        call = calls[row.get("call", 0)]
        parts_html = []
        for side in SIDES:
            cfg = row.get(side)
            if cfg in (None, False):
                continue
            if cfg is True:
                cfg = {}
            data, info = side_root(call, side)
            panel = Panel(ctx, r, side, cfg, data, call, info)
            panels.append(panel)
            if side == "request":
                head = '<span class="st-title">请求体</span><span class="st-endpoint">' + \
                       esc(call.get("method", "POST")) + " " + esc(call.get("path", "")) + "</span>"
                body = panel.root()
            else:
                head = '<span class="st-title">响应体</span>' + status_chip(call.get("status"))
                if info and info["kind"] == "sse":
                    head += '<span class="st-sub">流式 · ' + str(len(data)) + " 个 chunk</span>"
                    body = panel.chunks(cfg["chunks"], info["done"])
                else:
                    body = panel.root()
            parts_html.append('<div class="st-panel st-side-' + side + '"><div class="st-panel-head">'
                              + head + "</div>" + body + "</div>")
        label = row.get("label")
        head = '<div class="st-col-label">' + rich(label) + "</div>" if label else ""
        cols.append('<div class="st-col">' + head + "".join(parts_html) + "</div>")
    for panel in panels:
        panel.resolve_rel()
    # 两列对比：每个字段记下另一列里同一路径的字段，悬停时一起亮、说明框里给出对方的值
    if len(rows) == 2:
        index = {d["_id"]: k for k, d in ctx.data.items()}
        for k, d in ctx.data.items():
            r, side, parts = d["_id"]
            twin = index.get((1 - r, side, parts))
            if twin:
                d["twin"] = twin
                d["col"] = rows[r].get("label") or ("第 " + str(r + 1) + " 列")
    for d in ctx.data.values():
        del d["_id"]
        if "twin" not in d:
            del d["short"]

    bar = ""
    if toggle:
        def tab(side, extra):
            on = side == show
            return ('<button type="button" class="st-tab st-tab-' + side + '" data-side="' + side
                    + '" aria-pressed="' + ("true" if on else "false") + '"><span class="st-title">'
                    + SIDE_NAME[side] + "</span>" + extra + "</button>")
        bar = ('<div class="st-bar">' + tab("request", "")
               + '<span class="st-flow" aria-hidden="true"><span class="st-endpoint">' + endpoint
               + '</span><span class="st-flow-line"></span></span>'
               + tab("response", resp_extra) + "</div>")
    hint = ('<div class="st-hint"><span class="st-hint-hover">鼠标移到字段上，说明显示在图下方</span>'
            '<span class="st-hint-touch">点字段，说明显示在图下方</span>'
            + ("；编号色块是重点" if ctx.legend else "") + "</div>")
    body = ('<div class="st-root' + (" st-toggle" if toggle else "") + '" data-side="' + show + '">' + bar + hint
            + '<div class="st-cols st-cols-' + str(len(cols)) + '">' + "".join(cols) + "</div></div>")

    legend_html = ""
    if ctx.legend:
        items = []
        for e in ctx.legend:
            items.append('<li data-k="' + e["k"] + '" data-side="' + e["side"] + '"><span class="st-badge st-badge-'
                         + e["tone"] + '">' + str(e["num"]) + '</span><span class="st-legend-text"><span class="st-legend-note">'
                         + e["note"] + '</span><span class="st-legend-side">' + SIDE_NAME[e["side"]] + "</span>"
                         + ('<span class="st-legend-more">' + e["more"] + "</span>" if e["more"] else "")
                         + "</span></li>")
        legend_html = '<ol class="st-legend">' + "".join(items) + "</ol>"
    # 没有编号的悬停说明：不开 JS（或打印）时列在图下
    plain = [(d["path"], d["more"]) for d in ctx.data.values() if d.get("more") and not d.get("num")]
    if plain:
        legend_html += ('<dl class="st-notes">' + "".join(
            "<dt><code>" + esc(p) + "</code></dt><dd>" + m + "</dd>" for p, m in plain) + "</dl>")
    data_json = json.dumps(ctx.data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    legend_html += '<script type="application/json" class="st-data">' + data_json + "</script>"
    return body, legend_html
