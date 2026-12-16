"""Turn raw rows into one clean record per (proposal, student). No database writes here."""

import datetime as dt
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from catalog.models import Alias

from .mapping import ENTRY_FIELDS, LABELS, PROPOSAL_FIELDS, load_mapping, map_columns
from .models import FieldOverride, ImportBatch

EXCEL_ERRORS = {"#REF!", "#N/A", "#NAME?", "#VALUE!", "#DIV/0!", "#NULL!", "#NUM!", "#ERROR!"}
DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y")


def squeeze(value):
    return re.sub(r"\s+", " ", str(value)).strip()


def is_error(value):
    return isinstance(value, str) and value.strip().upper() in EXCEL_ERRORS


def is_blank(value):
    return value is None or squeeze(value) in ("", "-") or is_error(value)


def alias_key(text):
    return squeeze(text).lower()


def load_aliases():
    table = defaultdict(dict)
    for a in Alias.objects.all():
        table[a.kind][alias_key(a.source)] = squeeze(a.target)
    return table


def clean_nim(value):
    text = re.sub(r"\.0+$", "", squeeze(value)).replace(" ", "")
    return text.zfill(13) if text.isdigit() and len(text) == 12 else text


def clean_date(value):
    text = squeeze(value)
    if re.match(r"\d{4}-\d\d-\d\dT", text):
        text = text[:10]
    for fmt in DATE_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def rank_of(status):
    text = status.lower()
    if "harapan" in text:
        return "O"
    match = re.search(r"\bjuara\s*(?:ke\s*-?\s*)?(iii|ii|i|[123])\b", text)
    if match:
        return {"i": "1", "ii": "2", "iii": "3"}.get(match[1], match[1])
    if "finalis" in text:
        return "F"
    if "peserta" in text:
        return "P"
    return "O"


def clean_status(text):
    """'Juara I Lomba/Kompetisi' and 'Juara 1 Lomba/Kompetisi' are the same."""
    rank = rank_of(text)
    if rank in "123":
        return re.sub(r"(?i)\bjuara\s*(?:ke\s*-?\s*)?(iii|ii|i|[123])\b", f"Juara {rank}", text)
    return text


def clean_periode(text):
    """'2025-2 (Even)' -> '2025-2026 Even'"""
    match = re.fullmatch(r"(\d{4})-([12])\s*\((odd|even)\)", text, re.I)
    return f"{match[1]}-{int(match[1]) + 1} {match[3].title()}" if match else text


ALIASED = {"program": "program", "faculty": "faculty", "periode": "periode", "status": "rank", "competition": "event"}


def clean_value(name, value, aliases):
    """Return (clean value, problem). The clean value is None when it cannot be used."""
    if name in ("start_date", "end_date"):
        date = clean_date(value)
        return date, None if date else f"{LABELS[name]} is not a date"
    if name == "credit":
        try:
            return int(float(squeeze(value).replace(",", "."))), None
        except ValueError:
            return None, "Credit Point is not a number"
    if name == "nim":
        return clean_nim(value), None
    text = squeeze(value)
    if name in ALIASED:
        text = aliases[ALIASED[name]].get(alias_key(text), text)
    if name in ("supervisor1", "supervisor2"):
        text = aliases["supervisor"].get(alias_key(text), text)
    if name == "program":
        text = text.upper() if len(text) <= 10 else text
    if name == "status":
        text = clean_status(text)
    if name == "periode":
        text = clean_periode(text)
    return text, None


@dataclass
class Problems:
    """Problems grouped by message, with a few examples."""

    found: dict = field(default_factory=dict)

    def add(self, level, message, where=""):
        item = self.found.setdefault((level, message), {"level": level, "message": message, "count": 0, "where": []})
        item["count"] += 1
        if where and len(item["where"]) < 5:
            item["where"].append(where)

    def as_list(self):
        return sorted(self.found.values(), key=lambda p: (p["level"] != "error", -p["count"]))


def read_batch(batch, mapping, aliases):
    """Merge one file's sheets. The biggest sheet decides; other sheets only fill gaps."""
    rows, problems = {}, Problems()
    sheets = sorted(batch.sheets.prefetch_related("rows"), key=lambda s: (-s.row_count, s.position))
    for sheet in sheets:
        if not sheet.row_count:
            continue
        columns = map_columns(sheet.columns, mapping)
        missing = [LABELS[k] for k in ("proposal_no", "nim") if k not in columns.values()]
        if missing:
            problems.add(
                "error", f"Sheet has no {' or '.join(missing)} column, so its rows are stored but not counted", sheet.name
            )
            continue
        for source in sheet.rows.all():
            where = f"{sheet.name} row {source.row_no}" if batch.kind == ImportBatch.Kind.FILE else "typed in"
            values, extra = {}, {}
            for column, raw in source.cells.items():
                if is_error(raw):
                    problems.add("warning", f"Column “{column}” holds an Excel error ({squeeze(raw)}) and is not used", where)
                    continue
                if is_blank(raw):
                    continue
                name = columns.get(column)
                if not name:
                    extra[column] = raw
                    continue
                value, problem = clean_value(name, raw, aliases)
                if problem:
                    problems.add("warning", problem, f"{where}: {squeeze(raw)[:40]}")
                if value is not None:
                    values[name] = value
            if "proposal_no" not in values or "nim" not in values:
                problems.add("error", "Row has no Proposal No or no NIM, so it is stored but not counted", where)
                continue
            key = (values.pop("proposal_no"), values.pop("nim"))
            if not (key[1].isdigit() and len(key[1]) == 13):
                problems.add("warning", "NIM does not have 13 digits", f"{where}: {key[1]}")
            if key not in rows:
                rows[key] = {"values": values, "extra": extra}
                continue
            known = rows[key]
            for name, value in values.items():
                if known["values"].setdefault(name, value) != value:
                    problems.add("warning", f"{LABELS[name]} differs between sheets; the largest sheet is used", where)
            for name, value in extra.items():
                known["extra"].setdefault(name, value)
    return rows, problems


@dataclass
class Record:
    values: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)
    order: int = -1
    last_batch: int | None = None
    missing_in: int | None = None

    def copy(self):
        return Record(dict(self.values), dict(self.extra), self.order, self.last_batch, self.missing_in)


class Merger:
    """Replays batches from the oldest data to the newest. Newer values win; blanks never erase."""

    def __init__(self):
        self.mapping = load_mapping()
        self.aliases = load_aliases()
        self._cache = {}

    def batch(self, batch):
        if batch.pk not in self._cache:
            self._cache[batch.pk] = read_batch(batch, self.mapping, self.aliases)
        return self._cache[batch.pk]

    @staticmethod
    def ordered(batches):
        return sorted(batches, key=lambda b: (b.data_as_of, b.uploaded_at, b.pk))

    def replay(self, batches, after_each=None):
        state = {}
        for order, batch in enumerate(self.ordered(batches)):
            rows, _ = self.batch(batch)
            for key, row in rows.items():
                record = state.setdefault(key, Record())
                record.values.update(row["values"])
                record.extra.update(row["extra"])
                record.order, record.last_batch, record.missing_in = order, batch.pk, None
            if batch.kind == ImportBatch.Kind.FILE and batch.period_start and batch.period_end:
                for key, record in state.items():
                    end = record.values.get("end_date")
                    if key not in rows and end and batch.period_start <= end <= batch.period_end:
                        record.missing_in = record.missing_in or batch.pk
            if after_each:
                after_each(batch, state)
        return state

    def apply_overrides(self, state):
        """Put manual corrections on top. Returns overrides whose file value has moved since."""
        moved = []
        by_proposal, by_student = defaultdict(list), defaultdict(list)
        for key in state:
            by_proposal[key[0]].append(key)
            by_student[key[1]].append(key)
        for o in FieldOverride.objects.order_by("at"):
            if not o.proposal_no:  # a student's name, wherever the student appears
                keys = by_student.get(o.nim, [])
            elif o.nim:
                keys = [k for k in [(o.proposal_no, o.nim)] if k in state]
            else:
                keys = by_proposal.get(o.proposal_no, [])
            if not keys:
                continue
            newest = max(keys, key=lambda k: state[k].order)
            current = as_text(state[newest].values.get(o.field))
            disagrees = current != o.import_value and current != o.value
            if disagrees != o.file_disagrees:
                o.file_disagrees = disagrees
                moved.append(o)
            value = None if o.value == "" else clean_value(o.field, o.value, self.aliases)[0]
            for key in keys:
                state[key].values[o.field] = value
        return moved


def as_text(value):
    if value is None:
        return ""
    return value.strftime("%d-%m-%Y") if isinstance(value, dt.date) else str(value)


def proposal_values(records):
    """One value per proposal field, from the most recently imported row that has it."""
    result = {}
    for record in sorted(records, key=lambda r: r.order):
        for name in PROPOSAL_FIELDS:
            if name in record.values:
                result[name] = record.values[name]
    return result


def diff_states(before, after):
    """What an import would change, for the preview."""
    new = [k for k in after if k not in before]
    changed, by_field = [], Counter()
    for key, record in after.items():
        if key not in before:
            continue
        old = before[key]
        changes = []
        for name in (*ENTRY_FIELDS, *PROPOSAL_FIELDS):
            a, b = old.values.get(name), record.values.get(name)
            if a != b:
                changes.append([LABELS[name], as_text(a), as_text(b)])
        for name in sorted(set(record.extra) | set(old.extra)):
            if old.extra.get(name) != record.extra.get(name):
                changes.append([name, as_text(old.extra.get(name)), as_text(record.extra.get(name))])
        if changes:
            changed.append((key, record.values.get("name", ""), changes))
            by_field.update(c[0] for c in changes)
    return new, changed, by_field


_TITLES = {"dr", "drs", "dra", "ir", "prof", "drg", "apt", "ns", "hj", "h"}


def supervisor_key(name):
    """Same person with or without titles. Everything after the first comma is a title or certificate."""
    words = squeeze(name).split(",")[0].split()
    kept = [w.lower() for w in words if "." not in w and w.lower() not in _TITLES]
    return " ".join(kept) or squeeze(name).lower()


def competition_key(name):
    text = re.sub(r"[“”\"'‘’]", "", squeeze(name).lower())
    return re.sub(r"\s+", " ", text).strip()[:500]


