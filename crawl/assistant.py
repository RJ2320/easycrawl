"""Credit comparison and the small set of actions offered by local chat."""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from zipfile import ZipFile

from . import ingest


def clean(value):
    return " ".join(value.split())


def lines(rows):
    return [(i, clean(" ".join(row))) for i, row in enumerate(rows, 1) if any(row)]


def source_lines(path, columns=None):
    if Path(path).suffix.lower() != ".docx":
        return lines(ingest.read_sheet(path, sheet=None)[0])
    # Read inserted text and skip deletions, including redlines missed by
    # python-docx's paragraph.text. Keep paragraph numbers for review.
    from lxml import etree
    with ZipFile(path) as archive:
        tree = etree.fromstring(archive.read("word/document.xml"),
                                parser=etree.XMLParser(resolve_entities=False, no_network=True))
    ns = {"w": tree.nsmap["w"]}
    result = []
    for i, p in enumerate(tree.xpath("//w:body//w:p", namespaces=ns), 1):
        parts = p.xpath(".//w:t|.//w:tab|.//w:br", namespaces=ns)
        raw = "".join((e.text or "") if e.tag.endswith("}t") else "\t" for e in parts
                             if not e.xpath("ancestor::w:del|ancestor::w:moveFrom", namespaces=ns))
        text = clean(raw)
        if columns is not None:
            columns[i] = [clean(x) for x in raw.split("\t") if clean(x)]
        if text:
            result.append((i, text))
    return result


def compare(rows, source):
    current = lines(rows)
    matcher = difflib.SequenceMatcher(None, [s for _, s in current],
                                      [s for _, s in source], autojunk=False)
    out = []
    for op, a, b, c, d in matcher.get_opcodes():
        if op == "equal":
            continue
        out.extend(f"− Crawl {i} | {s}" for i, s in current[a:b])
        out.extend(f"+ Source {i} | {s}" for i, s in source[c:d])
    return "\n".join(out) or "No differences in nonblank text after whitespace normalization."


def proposal(answer, rows, selection):
    """No arbitrary tool execution. Rebuild a validated proposal for the UI."""
    answer = answer.replace(chr(96)*3 + "json", "").replace(chr(96)*3, "").strip()
    match = re.search(r"(?s)(?:^|\n)\s*(\{.*\})\s*$", answer)
    if not match:
        return answer, None
    try:
        obj = json.loads(match[1])
    except ValueError:
        return answer, None
    if not isinstance(obj, dict):
        return answer, None
    action = obj.get("action")
    body = answer[:match.start()].strip()
    if action == "jump":
        row = obj.get("row")
        if type(row) is int and 1 <= row <= len(rows):
            return body, ("jump", row, f"Show row {row}")
    if action == "replace":
        cell = re.fullmatch(r"([BCD])([1-9]\d{0,5})", str(obj.get("cell")))
        value = obj.get("value")
        if cell and isinstance(value, str) and value.strip() and len(value) <= 500 and not ingest.logo_labels(value):
            r, c = int(cell[2])-1, "BCD".index(cell[1])
            if r < len(rows) and rows[r][c] and not ingest.logo_labels(rows[r][c]):
                return body, ("replace", {(r, c): value}, f"{cell[0]} · {rows[r][c]} → {value}")
    if action == "format":
        opts = obj.get("options")
        cells = [(r, c) for r, c in selection if rows[r][c] and not ingest.logo_labels(rows[r][c])]
        if cells and isinstance(opts, dict) and opts and all(
                (k in ("bold", "italic", "uppercase", "wrap") and type(v) is bool)
                or (k == "alignment" and v in ("left", "center", "right"))
                or (k == "size" and type(v) is int and 1 <= v <= 2000)
                for k, v in opts.items()):
            names = ", ".join(f"{'BCD'[c]}{r+1}" for r, c in cells)
            return body, ("format", (opts, cells), f"{names}\n{json.dumps(opts)}")
    return body + "\nNo valid action available. Check the selection and try again.", None



def word_changes(rows, source, columns, *, skipped=None):
    """Align paragraphs to existing credits. Keep spreadsheet layout and artwork.
    The full unfiltered comparison is always available separately.
    """
    from .changes import Change
    current = [(i, s) for i, s in lines(rows) if not any(ingest.logo_labels(v) for v in rows[i-1])]
    notes = re.compile(r"^(?:note:|\(per |\(or other approved|mpaa certificate|.*\blogo(?:s)?\b)", re.I)
    logos = {clean(label).casefold() for row in rows for v in row for label in ingest.logo_labels(v)}
    logos -= {s.casefold() for _, s in current}
    incoming = []
    in_note = False
    for i, s in source:
        if (in_note and i == in_note + 1) or s.lower().startswith("(per "):
            in_note = i if not s.endswith(")") and not s.endswith(".") else False
        elif not notes.match(s) and s.casefold() not in logos:
            incoming.append((i, s))
            continue
        if skipped is not None:
            skipped.append((i, s))
    matcher = difflib.SequenceMatcher(None, [s for _, s in current],
                                      [s for _, s in incoming], autojunk=False)
    result = []
    for op, a, b, c, d in matcher.get_opcodes():
        if op == "equal":
            continue
        if a < b:
            start, end = current[a][0]-1, current[b-1][0]
        else:
            start = end = current[a-1][0] if a else 0
        old = rows[start:end]
        if any(any(ingest.logo_labels(v) for v in row) for row in old):
            if skipped is not None:
                skipped.extend(incoming[c:d])
            continue
        # A list addition immediately before a protected artwork block belongs
        # at the end of that list, even if a subsequent legal line changed.
        if a and old and d-c > len(old) and any(
                ingest.logo_labels(v) for row in rows[current[a-1][0]:start] for v in row):
            extra = d-c-len(old)
            if all(len(columns[i]) == 1 for i, _ in incoming[c:c+extra]):
                pos = current[a-1][0]
                result.append(Change("add", pos, pos, [], [[s, "", ""] for _, s in incoming[c:c+extra]],
                                     sheet_row=incoming[c][0], accepted=False))
                c += extra
        new = []
        for n, (number, text) in enumerate(incoming[c:d]):
            parts = columns[number]
            if len(parts) == 2:
                row = [parts[0], "", parts[1]]
            else:
                row = ["", "", ""]
                filled = [j for j, v in enumerate(old[n]) if v] if n < len(old) else []
                row[filled[0] if len(filled) == 1 else 0] = text
            new.append(row)
        result.append(Change("change" if old and new else "add" if new else "remove",
                             start, end, old, new, sheet_row=incoming[c][0] if new else 0,
                             accepted=False))
    # A moved credit can also have a new role. Keep both halves of the
    # decision together only when the name is unique on both sides.
    from collections import Counter
    old_names = Counter(clean(row[2]) for row in rows)
    new_names = Counter(columns[i][-1] for i,_ in incoming if columns[i])
    additions = {e.new[0][2]:e for e in result if e.kind=="add" and len(e.new)==1
                 and e.new[0][0] and e.new[0][2]}
    paired = set()
    for e in result:
        if e.kind!="remove" or len(e.old)!=1 or not e.old[0][0]:
            continue
        name = clean(e.old[0][2])
        add = additions.get(name)
        if add and old_names[name]==new_names[name]==1:
            e.kind = "move"
            e.new = add.new
            e.insert_at = add.start
            e.sheet_row = add.sheet_row
            paired.add(add.sheet_row)
    return [e for e in result if e.kind!="add" or e.sheet_row not in paired]
