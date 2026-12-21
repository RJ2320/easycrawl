"""Bring a revised credits sheet into a crawl that is already built.

Three versions of the rows are involved:

    base      what the client last sent (snapshot taken at import / last update)
    current   the project's rows now: base plus edits made in the app
    new       the revised sheet

Comparing base with new gives the *client's* changes. Each one is located in
`current` by lining base up with current, so edits made in the app (a typo
fixed, a logo row added) are kept, and only what the client changed is
offered. Where the client changed rows that were also edited here, the change
is marked as a conflict so it gets looked at.

    changes = diff(base, current, new)
    rows, shifts = apply(current, [c for c in changes if c.accepted])
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from typing import List, Optional, Sequence, Tuple

Row = Tuple[str, str, str]


@dataclass
class Change:
    kind: str                 # "add" | "remove" | "change"
    start: int                # zero-based range [start, end) in the current rows that is replaced
    end: int
    old: List[Row]            # the current rows in that range
    new: List[Row]            # what the client's sheet has instead
    conflict: bool = False    # these rows were also edited in the app
    sheet_row: int = 0        # 1-based row in the revised sheet (0 for a removal)
    accepted: bool = True
    insert_at: Optional[int] = None  # move destination in the original current rows

    cell_edits: Tuple["Change", ...] = ()  # source clear and destination write for a cell move
    column: int = -1

    @property
    def capitalization_only(self):
        return bool(self.old and len(self.old)==len(self.new) and self.old!=self.new
                    and [[value.casefold() for value in row] for row in self.old]
                    == [[value.casefold() for value in row] for row in self.new])

    def describe(self) -> str:
        where = f"row {self.start + 1}" if self.end - self.start <= 1 else f"rows {self.start + 1}–{self.end}"
        if self.cell_edits:
            letter="BCD"[self.column]
            return f"Move {self.old[0][self.column]} from {letter}{self.start+1} to {letter}{self.sheet_row}"
        if self.kind == "move" and self.old != self.new:
            return (f"Move row {self.start+1} to source paragraph {self.sheet_row} and change role: "
                    f"{row_text(self.old[0])} → {row_text(self.new[0])}")
        if self.kind == "move":
            return f"Move {row_text(self.old[0])} from current row {self.start+1} to incoming row {self.sheet_row}"
        if self.kind == "add":
            return f"Add after row {self.start}: " + " / ".join(row_text(r) for r in self.new)
        if self.kind == "remove":
            return f"Remove {where}: " + " / ".join(row_text(r) for r in self.old)
        return (f"Change {where}: " + " / ".join(row_text(r) for r in self.old) +
                "  →  " + " / ".join(row_text(r) for r in self.new))


def row_text(row: Sequence[str]) -> str:
    """One line for a row: 'Role — Name, Name' or the header/list text."""
    b, c, d = (str(x).strip() for x in (list(row) + ["", "", ""])[:3])
    names = ", ".join(n.strip() for n in d.split("\n") if n.strip())
    parts = [p for p in (b, c) if p]
    left = " ".join(parts)
    if left and names:
        return f"{left} — {names}"
    return left or names or "(blank row)"


def _rows(rows) -> List[Row]:
    return [tuple((list(r) + ["", "", ""])[:3]) for r in rows]


def _opcodes(a: List[Row], b: List[Row]):
    return SequenceMatcher(None, a, b, autojunk=False).get_opcodes()


def diff(base: Optional[Sequence], current: Sequence, new: Sequence) -> List[Change]:
    """The client's changes (base → new), located in `current`.

    With no base snapshot (an older project), current stands in for it: every
    difference between the project and the new sheet is then offered.
    """
    current, new = _rows(current), _rows(new)
    base = _rows(base) if base is not None else current

    # Line base up with current. A boundary p (between base rows p-1 and p)
    # corresponds to a position in current; where rows were inserted locally at
    # that boundary it corresponds to a span, so keep both ends:
    #   before[p]  ahead of anything inserted locally at p
    #   after[p]   past it
    n, m = len(base), len(current)
    before = [m] * (n + 1)
    after = [0] * (n + 1)
    edited = [False] * n            # base row was changed or deleted locally
    inside_edit = [False] * (n + 1) # boundary lies strictly inside a locally edited run

    def at(pos: int, j: int) -> None:
        before[pos] = min(before[pos], j)
        after[pos] = max(after[pos], j)

    for tag, i1, i2, j1, j2 in _opcodes(base, current):
        at(i1, j1)
        at(i2, j2)
        for pos in range(i1 + 1, i2):
            if tag == "equal":
                at(pos, j1 + pos - i1)
            else:
                at(pos, j1)
                at(pos, j2)
                inside_edit[pos] = True
        if tag != "equal":
            for i in range(i1, i2):
                edited[i] = True

    changes: List[Change] = []
    for tag, b1, b2, n1, n2 in _opcodes(base, new):
        if tag == "equal":
            continue
        if b1 == b2:
            # The client inserted rows: they go after anything inserted here at the same spot.
            start = end = after[b1]
            conflict = inside_edit[b1]
        else:
            # Replace or delete base rows b1..b2. Rows edited here widen the span
            # to their whole local replacement; untouched ends stop short of
            # anything inserted locally beside them.
            start = before[b1] if edited[b1] else after[b1]
            end = after[b2] if edited[b2 - 1] else before[b2]
            end = max(start, end)
            conflict = any(edited[b1:b2])
        old_rows, new_rows = current[start:end], new[n1:n2]
        if conflict and old_rows == new_rows:
            continue                       # edited here to the same thing the client sent
        if tag == "replace" and len(old_rows) == len(new_rows) and not conflict:
            # Row-for-row edits are separate decisions.
            for k, (o, w) in enumerate(zip(old_rows, new_rows)):
                if o != w:
                    changes.append(Change("change", start + k, start + k + 1, [o], [w], False, n1 + k + 1))
            continue
        kind = "add" if not old_rows else "remove" if not new_rows else "change"
        changes.append(Change(kind, start, end, old_rows, new_rows, conflict, n1 + 1 if new_rows else 0))
    return _pair_cell_moves(_pair_moves(changes,current,new),current,new)


def source_diff(current: Sequence, incoming: Sequence, protected_logos=()) -> List[Change]:
    """All current-to-source differences; the source is authoritative.

    Case-insensitive anchors keep capitalization-only edits separate from nearby
    insertions/deletions, without suppressing the actual case-sensitive changes.
    """
    current, incoming = _rows(current), _rows(incoming)
    from .ingest import logo_labels
    protected_logos = set(protected_logos)
    def slots(row):
        return logo_labels(row[0] or row[1]) if not row[2] else []
    def folded(rows):
        # Match source logo placeholders to configured logo rows independently
        # of their private artwork labels; source text remains authoritative.
        return [('__easycrawl_logo_slot__', '', '') if slots(row) else
                tuple(value.casefold() for value in row) for row in rows]
    result = []
    for tag,a,b,c,d in _opcodes(folded(current),folded(incoming)):
        if tag == 'equal' or (tag == 'replace' and b-a == d-c):
            for offset,(old,new) in enumerate(zip(current[a:b],incoming[c:d])):
                if old != new:
                    if slots(new) and protected_logos.intersection(slots(old)):
                        continue  # artwork configured in EasyCrawl is a separate layer
                    result.append(Change('change',a+offset,a+offset+1,[old],[new],False,c+offset+1))
        else:
            old, new = current[a:b], incoming[c:d]
            kind = 'add' if not old else 'remove' if not new else 'change'
            result.append(Change(kind,a,b,old,new,False,c+1 if new else 0))
    return _pair_cell_moves(_pair_moves(result,current,incoming),current,incoming)


def _pair_moves(changes,current,incoming):
    """Pair exact, unique rows across independent removal and addition decisions."""
    old_counts,new_counts=Counter(current),Counter(incoming)
    removed={row: change.start+i for change in changes if change.kind=="remove" and not change.conflict
             for i,row in enumerate(change.old)}
    added={row: (change.start,change.sheet_row+i) for change in changes if change.kind=="add" and not change.conflict
           for i,row in enumerate(change.new)}
    moved={row for row in removed.keys() & added.keys() if any(row) and old_counts[row]==new_counts[row]==1}
    if not moved:
        return changes
    result=[]
    for change in changes:
        values=change.old if change.kind=="remove" else change.new
        if change.conflict or change.kind not in ("add","remove") or not any(row in moved for row in values):
            result.append(change)
            continue
        i=0
        while i<len(values):
            row=values[i]
            if row in moved:
                if change.kind=="remove":
                    dest,sheet_row=added[row]
                    result.append(Change("move",removed[row],removed[row]+1,[row],[row],
                                         sheet_row=sheet_row,insert_at=dest))
                i+=1
                continue
            end=i+1
            while end<len(values) and values[end] not in moved:
                end+=1
            if change.kind=="remove":
                result.append(replace(change,start=change.start+i,end=change.start+end,old=values[i:end]))
            else:
                result.append(replace(change,sheet_row=change.sheet_row+i,new=values[i:end]))
            i=end
    return result


def _pair_cell_moves(changes,current,incoming):
    """Link exact values moving within one column, leaving the rest of each row alone."""
    sources,destinations={},{}
    candidates={}
    for i,ch in enumerate(changes):
        if ch.conflict or ch.kind!="change" or len(ch.old)!=1 or len(ch.new)!=1:
            continue
        cols=[c for c,(a,b) in enumerate(zip(ch.old[0],ch.new[0])) if a!=b]
        if len(cols)!=1:
            continue
        col=cols[0]
        candidates[i]=col
        sources[col,ch.old[0][col]]=i
        destinations[col,ch.new[0][col]]=i
    old_counts=Counter((c,v) for row in current for c,v in enumerate(row) if v)
    new_counts=Counter((c,v) for row in incoming for c,v in enumerate(row) if v)
    links={i:destinations[key] for key,i in sources.items() if key in destinations
           and old_counts[key]==new_counts[key]==1}
    if not links:
        return changes
    arrivals=set(links.values())
    result=[]
    for i,ch in enumerate(changes):
        if i in links:
            col=candidates[i]
            dest=changes[links[i]]
            cleared=list(ch.old[0])
            cleared[col]=""
            parts=(replace(ch,new=[tuple(cleared)]),dest)
            result.append(Change("cell_move",ch.start,ch.end,ch.old,dest.new,
                                 sheet_row=dest.sheet_row,cell_edits=parts,column=col))
        # The incoming replacement at the source may be a completely new name.
        if i not in arrivals and (i not in links or ch.new[0][candidates[i]]):
            result.append(ch)
    return result


def row_edits(changes):
    """Expand accepted review decisions into ordered source-coordinate edits."""
    edits=[]
    clears,writes={},{}
    for change in changes:
        if not change.accepted:
            continue
        if change.cell_edits:
            source,destination=change.cell_edits
            clears[source.start]=source
            writes[destination.start]=destination
        elif change.kind=="change" and len(change.old)==len(change.new)==1:
            writes[change.start]=change
        elif change.kind=="move":
            edits.append(replace(change,kind="remove",new=[]))
            edits.append(replace(change,kind="add",start=change.insert_at,end=change.insert_at,old=[]))
        else:
            edits.append(change)
    # Several moves can form a swap or chain. At a shared cell the incoming
    # value wins over clearing its previous occupant, regardless of check order.
    clears.update(writes)
    edits.extend(clears.values())
    return sorted(edits,key=lambda c:(c.start,c.end,c.sheet_row))


@dataclass
class Shift:
    """How a change moved rows, for re-pointing row ranges (arrangements, overrides)."""
    removed: List[int] = field(default_factory=list)   # zero-based rows deleted, in the rows as they were then
    inserted_at: int = 0
    inserted: int = 0


def apply(current: Sequence, changes: Sequence[Change]) -> Tuple[List[List[str]], List[Shift], List[Tuple[int, int]]]:
    """Apply accepted changes to the rows.

    Returns (rows, shifts, marks): `shifts` in the order they must be replayed
    on row-range bookkeeping (bottom of the sheet first, so earlier positions
    stay valid), and `marks` as (start, end) ranges of the rows that are new or
    different in the result.
    """
    rows = [list(r) for r in _rows(current)]
    shifts: List[Shift] = []
    edits=row_edits(changes)
    for change in reversed(edits):
        rows[change.start:change.end] = [list(r) for r in change.new]
        if len(change.old) != len(change.new):
            shifts.append(Shift(list(range(change.start, change.end)), change.start, len(change.new)))

    # Where the changed rows ended up, top to bottom.
    marks: List[Tuple[int, int]] = []
    offset = 0
    for change in edits:
        start = change.start + offset
        if change.new:
            marks.append((start, start + len(change.new) - 1))
        offset += len(change.new) - (change.end - change.start)
    return rows, shifts, marks


def replay(items: List[dict], shifts: Sequence[Shift]) -> None:
    """Move {start, end} row ranges the way `apply` moved the rows."""
    from . import arrangements
    for shift in shifts:
        if shift.removed:
            arrangements.delete_rows(items, shift.removed)
        for k in range(shift.inserted):
            arrangements.insert_row(items, shift.inserted_at + k)


def summary(changes: Sequence[Change]) -> str:
    """Counts in a sentence: '3 changed, 2 added, 1 removed (1 also edited here)'."""
    counts = {"change": 0, "add": 0, "remove": 0, "move": 0}
    for c in changes:
        counts["move" if c.cell_edits else c.kind] += 1
    parts = [f"{counts['change']} changed", f"{counts['add']} added", f"{counts['remove']} removed", f"{counts['move']} moved"]
    text = ", ".join(p for p in parts if not p.startswith("0 ")) or "no differences"
    conflicts = sum(c.conflict for c in changes)
    if conflicts:
        text += f" ({conflicts} also edited here)"
    return text


def report(changes: Sequence[Change], title: str = "Credit changes") -> str:
    """A plain-text change list, e.g. to send back as confirmation."""
    lines = [title, summary(changes), ""]
    lines += [("  " if c.accepted else "  (not applied) ") + c.describe() for c in changes]
    return "\n".join(lines) + "\n"


def merge_project_rows(project,current,new_rows,accepted,notes=()):
    """Apply reviewed source rows and remap the project's row-based formatting."""
    from . import arrangements, ingest
    moved_formats = {c.sheet_row: [dict(item) for item in project.cell_formats
                                   if item['start'] <= c.start <= item['end']]
                     for c in accepted if c.accepted and c.kind == 'move'}
    rows, shifts, marks = apply(current, accepted)
    for ranges in (project.arrangements, project.overrides, project.cell_formats, project.import_notes, project.music_blocks):
        replay(ranges, shifts)
    for shift in shifts:
        arrangements.delete_rows(project.spacer_rows,shift.removed)
        for k in range(shift.inserted):
            ingest.insert_hidden_row(project.spacer_rows,shift.inserted_at+k)
    # What each marked row used to say, for its tooltip.
    ordered = row_edits(accepted)
    with_new = [c for c in ordered if c.new]
    for (destination,_),change in zip(marks,with_new):
        if change.insert_at is None or change.sheet_row not in moved_formats:
            continue
        # Manual cell styles travel with the credit; adjacent section ranges
        # keep their normal insert/delete behavior.
        kept=[]
        for item in project.cell_formats:
            if not item['start'] <= destination <= item['end']:
                kept.append(item)
                continue
            if item['start'] < destination:
                kept.append(dict(item,end=destination-1))
            if destination < item['end']:
                kept.append(dict(item,start=destination+1))
        kept.extend(dict(item,start=destination,end=destination) for item in moved_formats[change.sheet_row])
        project.cell_formats[:]=kept
    change_marks = [
        dict(start=a, end=b, was=' / '.join(row_text(r) for r in c.old) if c.old else '')
        for (a, b), c in zip(marks, with_new)]
    # Import notes from the revised sheet apply to the rows that came from it.
    for note in notes:
        for (a, b), c in zip(marks, with_new):
            if c.sheet_row - 1 <= note['start'] < c.sheet_row - 1 + len(c.new):
                at = a + note['start'] - (c.sheet_row - 1)
                project.import_notes.append(dict(start=at, end=at, message=note['message']))
    project.base_rows = [list(r) for r in new_rows]
    project.hidden_rows[:] = ingest.map_hidden_rows(new_rows, rows)
    project.base_hidden_rows[:] = ingest.hidden_ranges(new_rows)
    return rows,change_marks
