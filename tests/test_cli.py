"""The command-line planner can run without network or an API key."""

from datetime import datetime, timedelta, timezone

from app.cli import run_cli


def test_cli_collects_input_and_prints_weekly_plan():
    now = datetime(2026, 11, 23, 9, tzinfo=timezone(timedelta(hours=9)))
    answers = iter(["월 09:00-10:00", "매일 23:00-07:00", "보고서|60|월 12:00|2", ""])
    output = []

    run_cli(now, None, input_fn=lambda prompt: next(answers), output_fn=output.append)

    printed = "\n".join(output)
    assert "보고서" in printed
    assert "오늘 2026-11-23 (월) 기준" in printed
    assert "2026-11-23 10:00" in printed
    assert "미배치" in printed
    assert "LLM 호출 0회" in printed
    assert "대체 동작 1회" in printed


def test_cli_prints_which_input_was_rejected():
    now = datetime(2026, 11, 23, 9, tzinfo=timezone(timedelta(hours=9)))
    answers = iter(["월 09:00-10:00", "매일 23:00-07:00", "잘못된 할 일 입력", ""])
    output = []

    run_cli(now, None, input_fn=lambda prompt: next(answers), output_fn=output.append)

    assert "입력 확인 - 할 일 형식/시각 오류: 잘못된 할 일 입력" in "\n".join(output)
