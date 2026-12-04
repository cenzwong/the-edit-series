from __future__ import annotations

import pytest

from cronedit_cli.model import CronChange, CrontabDocument, parse_job_line, render_job, validate_job


def test_parses_standard_and_special_jobs_without_executing_commands() -> None:
    standard = parse_job_line("*/5 2 * JAN-MAR mon-fri printf '%s' '$HOME'", 3)
    special = parse_job_line("@reboot /usr/local/bin/refresh", 4)

    assert standard is not None
    assert standard.schedule == "*/5 2 * JAN-MAR mon-fri"
    assert standard.fields == ("*/5", "2", "*", "JAN-MAR", "mon-fri")
    assert standard.labeled_fields == {
        "minute": "*/5",
        "hour": "2",
        "day_of_month": "*",
        "month": "JAN-MAR",
        "day_of_week": "mon-fri",
    }
    assert standard.command == "printf '%s' '$HOME'"
    assert special is not None
    assert special.kind == "special"
    assert special.command == "/usr/local/bin/refresh"
    assert parse_job_line("@every-minute echo no", 5) is None


def test_lists_supported_jobs_and_warns_about_preserved_unrecognized_lines() -> None:
    document = CrontabDocument.from_bytes(
        b"# header\r\nMAILTO=user@example.test\r\n0 1 * * * /usr/bin/backup\r\nnot a cron job\r\n"
    )

    assert [job.command for job in document.jobs()] == ["/usr/bin/backup"]
    assert document.warnings() == ["Unrecognized line 4; preserved and left read-only."]
    assert [(line.reason, line.text) for line in document.read_only_lines()] == [
        ("comment", "# header"),
        ("environment setting", "MAILTO=user@example.test"),
        ("unrecognized", "not a cron job"),
    ]
    assert document.to_bytes().endswith(b"not a cron job\r\n")


def test_exact_duplicate_jobs_are_visible_but_read_only() -> None:
    document = CrontabDocument.from_bytes(
        b"0 3 * * * /usr/bin/backup\n0   3 * * * /usr/bin/backup\n"
    )

    jobs = document.jobs()
    assert len(jobs) == 2
    assert all(not job.editable for job in jobs)
    assert all("Duplicate" in job.reason for job in jobs)


def test_applies_edit_add_and_remove_without_changing_other_lines() -> None:
    original = (
        b"# keep this comment\r\n"
        b"MAILTO=ops@example.test\r\n"
        b"0 3 * * * /usr/bin/backup\r\n"
        b"not a recognized entry\r\n"
        b"@daily /usr/bin/report"
    )
    document = CrontabDocument.from_bytes(original)
    jobs = document.jobs()

    document.apply_changes(
        [
            CronChange(jobs[0].line_index, jobs[0].line, "15 3 * * * /usr/bin/backup"),
            CronChange(jobs[1].line_index, jobs[1].line, None),
            CronChange(None, None, "@hourly /usr/bin/metrics"),
        ]
    )

    assert document.to_bytes() == (
        b"# keep this comment\r\n"
        b"MAILTO=ops@example.test\r\n"
        b"15 3 * * * /usr/bin/backup\r\n"
        b"not a recognized entry\r\n"
        b"@hourly /usr/bin/metrics\r\n"
    )


def test_rejects_stale_read_only_duplicate_and_duplicate_new_job_changes() -> None:
    stale_document = CrontabDocument.from_bytes(b"0 3 * * * /usr/bin/a\n")
    with pytest.raises(ValueError, match="changed"):
        stale_document.apply_changes(
            [CronChange(0, "0 3 * * * /usr/bin/old", "0 3 * * * /usr/bin/new")]
        )

    duplicate_document = CrontabDocument.from_bytes(b"0 3 * * * /usr/bin/a\n0 3 * * * /usr/bin/a\n")
    duplicate = duplicate_document.jobs()[0]
    with pytest.raises(ValueError, match="read-only"):
        duplicate_document.apply_changes([CronChange(0, duplicate.line, "0 4 * * * /usr/bin/a")])

    single = CrontabDocument.from_bytes(b"0 3 * * * /usr/bin/a\n")
    with pytest.raises(ValueError, match="already exists"):
        single.apply_changes([CronChange(None, None, "0 3 * * * /usr/bin/a")])


def test_can_swap_two_explicitly_selected_jobs_without_transient_duplicate_error() -> None:
    document = CrontabDocument.from_bytes(b"0 1 * * * /usr/bin/a\n0 2 * * * /usr/bin/b\n")
    first, second = document.jobs()

    document.apply_changes(
        [
            CronChange(first.line_index, first.line, second.line),
            CronChange(second.line_index, second.line, first.line),
        ]
    )

    assert document.to_bytes() == b"0 2 * * * /usr/bin/b\n0 1 * * * /usr/bin/a\n"


def test_validates_single_line_five_field_or_supported_special_jobs() -> None:
    assert render_job("  */10 * * * 1-5  ", "/usr/bin/task") == "*/10 * * * 1-5 /usr/bin/task"
    assert validate_job("@monthly", "echo report") == ("@monthly", "echo report")
    for schedule, command in (
        ("* * * *", "echo short"),
        ("@unknown", "echo unknown"),
        ("* * * * *", "   "),
        ("* * * * *\necho injected", "echo safe"),
        ("* * * * *", "echo invalid\nnext"),
        ("* * * * *", "echo\0invalid"),
    ):
        with pytest.raises(ValueError):
            validate_job(schedule, command)


def test_refuses_nul_in_native_crontab_bytes() -> None:
    with pytest.raises(ValueError, match="NUL"):
        CrontabDocument.from_bytes(b"0 * * * * echo\0bad\n")
