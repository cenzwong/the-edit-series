"""Line-preserving model for a user's crontab."""

from __future__ import annotations

import re
from dataclasses import dataclass

_LINE_ENDING = re.compile(r"\r\n|\n|\r")
_ENVIRONMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_STANDARD_JOB = re.compile(r"^(?P<schedule>\S+(?:[ \t]+\S+){4})[ \t]+(?P<command>\S.*)$")
_SPECIAL_JOB = re.compile(
    r"^(?P<schedule>@(?:reboot|yearly|annually|monthly|weekly|daily|midnight|hourly))"
    r"[ \t]+(?P<command>\S.*)$"
)
_FIELD_LABELS = ("minute", "hour", "day_of_month", "month", "day_of_week")


@dataclass(frozen=True)
class CrontabLine:
    content: str
    ending: str

    def render(self) -> str:
        return self.content + self.ending


@dataclass(frozen=True)
class CronJob:
    line_index: int
    line: str
    schedule: str
    command: str
    kind: str
    editable: bool = True
    reason: str = ""

    @property
    def fields(self) -> tuple[str, ...]:
        return tuple(self.schedule.split()) if self.kind == "standard" else ()

    @property
    def labeled_fields(self) -> dict[str, str]:
        return dict(zip(_FIELD_LABELS, self.fields, strict=True))


@dataclass(frozen=True)
class CronChange:
    line_index: int | None
    old_line: str | None
    new_line: str | None


@dataclass(frozen=True)
class ReadOnlyLine:
    line_index: int
    text: str
    reason: str


def parse_job_line(line: str, line_index: int = 0) -> CronJob | None:
    """Parse a standard five-field or supported special job without executing it."""
    if "\0" in line or "\n" in line or "\r" in line:
        return None
    special = _SPECIAL_JOB.fullmatch(line)
    if special is not None:
        return CronJob(
            line_index,
            line,
            special.group("schedule"),
            special.group("command"),
            "special",
        )
    if line.startswith("@"):
        return None
    standard = _STANDARD_JOB.fullmatch(line)
    if standard is None:
        return None
    return CronJob(
        line_index,
        line,
        standard.group("schedule"),
        standard.group("command"),
        "standard",
    )


def validate_job(schedule: str, command: str) -> tuple[str, str]:
    """Validate one single-line job and return its unchanged schedule and command."""
    if any(char in schedule or char in command for char in ("\0", "\n", "\r")):
        raise ValueError("A cron job must fit on one line and cannot contain NUL.")
    normalized_schedule = schedule.strip()
    if not normalized_schedule:
        raise ValueError("Enter a five-field schedule or a supported @ schedule.")
    fields = normalized_schedule.split()
    if len(fields) == 1:
        if fields[0] not in {
            "@reboot",
            "@yearly",
            "@annually",
            "@monthly",
            "@weekly",
            "@daily",
            "@midnight",
            "@hourly",
        }:
            raise ValueError("That special schedule is not supported by CronEdit.")
    elif len(fields) != 5:
        raise ValueError("A standard cron schedule must have exactly five fields.")
    if not command.strip():
        raise ValueError("Enter a command for this job.")
    return normalized_schedule, command


def render_job(schedule: str, command: str) -> str:
    normalized_schedule, command = validate_job(schedule, command)
    return f"{normalized_schedule} {command}"


def _duplicate_key(job: CronJob) -> tuple[str, str, str]:
    return job.kind, " ".join(job.schedule.split()), job.command


def _mark_duplicates(jobs: list[CronJob]) -> list[CronJob]:
    counts: dict[tuple[str, str, str], int] = {}
    for job in jobs:
        key = _duplicate_key(job)
        counts[key] = counts.get(key, 0) + 1
    return [
        CronJob(
            job.line_index,
            job.line,
            job.schedule,
            job.command,
            job.kind,
            False if counts[_duplicate_key(job)] > 1 else job.editable,
            "Duplicate job entries are read-only."
            if counts[_duplicate_key(job)] > 1
            else job.reason,
        )
        for job in jobs
    ]


def _split_lines(text: str) -> list[CrontabLine]:
    lines: list[CrontabLine] = []
    start = 0
    for match in _LINE_ENDING.finditer(text):
        lines.append(CrontabLine(text[start : match.start()], match.group()))
        start = match.end()
    if start < len(text):
        lines.append(CrontabLine(text[start:], ""))
    return lines


class CrontabDocument:
    """A crontab that edits job lines while preserving all other text."""

    def __init__(self, lines: list[CrontabLine] | None = None) -> None:
        self.lines = list(lines or [])

    @classmethod
    def from_bytes(cls, content: bytes) -> CrontabDocument:
        if b"\0" in content:
            raise ValueError("The current crontab contains NUL and cannot be edited safely.")
        return cls(_split_lines(content.decode("utf-8", errors="surrogateescape")))

    def to_bytes(self) -> bytes:
        text = "".join(line.render() for line in self.lines)
        return text.encode("utf-8", errors="surrogateescape")

    def clone(self) -> CrontabDocument:
        return CrontabDocument.from_bytes(self.to_bytes())

    def jobs(self) -> list[CronJob]:
        jobs = []
        for index, line in enumerate(self.lines):
            job = parse_job_line(line.content, index)
            if job is not None:
                jobs.append(job)
        return _mark_duplicates(jobs)

    def warnings(self) -> list[str]:
        return [
            f"Unrecognized line {line.line_index + 1}; preserved and left read-only."
            for line in self.read_only_lines()
            if line.reason == "unrecognized"
        ]

    def read_only_lines(self) -> list[ReadOnlyLine]:
        job_indexes = {job.line_index for job in self.jobs()}
        result = []
        for index, line in enumerate(self.lines):
            content = line.content
            if index in job_indexes or not content.strip():
                continue
            if content.lstrip().startswith("#"):
                reason = "comment"
            elif _ENVIRONMENT.match(content):
                reason = "environment setting"
            else:
                reason = "unrecognized"
            result.append(ReadOnlyLine(index, content, reason))
        return result

    def apply_changes(self, changes: list[CronChange]) -> None:
        seen_indexes: set[int] = set()
        additions: list[str] = []
        current_jobs = {job.line_index: job for job in self.jobs()}
        for change in changes:
            if change.line_index is None:
                if change.old_line is not None or change.new_line is None:
                    raise ValueError("A new job must contain only a proposed line.")
                parsed = parse_job_line(change.new_line)
                if parsed is None:
                    raise ValueError("The proposed line is not a supported cron job.")
                additions.append(change.new_line)
                continue
            if change.line_index in seen_indexes:
                raise ValueError("A change set cannot update one crontab line more than once.")
            seen_indexes.add(change.line_index)
            if change.line_index < 0 or change.line_index >= len(self.lines):
                raise ValueError("The selected crontab line no longer exists.")
            current = self.lines[change.line_index]
            job = current_jobs.get(change.line_index)
            if (
                change.old_line is None
                or current.content != change.old_line
                or job is None
                or not job.editable
            ):
                raise ValueError("The selected job is missing, changed, ambiguous, or read-only.")
            if change.new_line is not None and parse_job_line(change.new_line) is None:
                raise ValueError("The proposed line is not a supported cron job.")

        changed_keys: set[tuple[str, str, str]] = set()
        changed_indexes = {change.line_index for change in changes if change.line_index is not None}
        for change in changes:
            if change.new_line is None:
                continue
            parsed = parse_job_line(change.new_line)
            assert parsed is not None
            key = _duplicate_key(parsed)
            if key in changed_keys:
                raise ValueError("A change set cannot create duplicate cron jobs.")
            changed_keys.add(key)
            for index, existing in current_jobs.items():
                if index in changed_indexes:
                    continue
                if existing.line_index == index and _duplicate_key(existing) == key:
                    raise ValueError("That cron job already exists.")

        for change in sorted(
            (item for item in changes if item.line_index is not None),
            key=lambda item: item.line_index if item.line_index is not None else -1,
            reverse=True,
        ):
            assert change.line_index is not None
            if change.new_line is None:
                self.lines.pop(change.line_index)
            else:
                old = self.lines[change.line_index]
                self.lines[change.line_index] = CrontabLine(change.new_line, old.ending)

        for line in additions:
            if self.lines and not self.lines[-1].ending:
                self.lines[-1] = CrontabLine(self.lines[-1].content, self._preferred_ending())
            self.lines.append(CrontabLine(line, self._preferred_ending()))

    def _preferred_ending(self) -> str:
        for line in self.lines:
            if line.ending:
                return line.ending
        return "\n"
