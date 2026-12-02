"""The service uses injected fake HTTP responses; no network is contacted."""

import json
from datetime import datetime, timedelta, timezone

from app.service import build_week_plan
from app.llm import LLMClient


KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 23, 9, tzinfo=KST)  # Monday
BUSY = "월 09:00-10:00"
SLEEP = "매일 23:00-07:00"
TASKS = "보고서|60|월 12:00|2"


def reply(content):
    return {"choices": [{"message": {"content": content}}]}


def valid_payload():
    return {
        "busy": [{"start": "2026-11-23T09:00:00+09:00", "end": "2026-11-23T10:00:00+09:00"}],
        "sleep": {"start": "23:00", "end": "07:00"},
        "tasks": [{"id": "보고서", "duration_minutes": 60, "deadline": "2026-11-23T12:00:00+09:00", "priority": 2}],
    }


def test_non_json_response_is_retried_exactly_once(monkeypatch):
    monkeypatch.setenv("FACTCHAT_API_KEY", "fake-test-key")
    calls = []
    responses = [reply("not json"), reply(json.dumps(valid_payload()))]

    def fake_post(url, *, headers, json, timeout):
        calls.append(url)
        return responses.pop(0)

    client = LLMClient(fake_post, base_url="https://example.invalid/v1", model="test-model")
    result = build_week_plan(NOW, BUSY, SLEEP, TASKS, client)
    assert len(calls) == 2
    assert result["source"] == "llm"
    assert result["metrics"] == {"llm_calls": 2, "llm_failures": 1, "discarded_items": 0, "fallbacks": 0}
    assert result["scheduled"][0]["start"] == NOW.replace(hour=10)


def test_non_json_twice_uses_rule_based_fallback(monkeypatch):
    monkeypatch.setenv("FACTCHAT_API_KEY", "fake-test-key")
    calls = []

    def fake_post(url, *, headers, json, timeout):
        calls.append(url)
        return reply("not json")

    client = LLMClient(fake_post, base_url="https://example.invalid/v1", model="test-model")
    result = build_week_plan(NOW, BUSY, SLEEP, TASKS, client)
    assert len(calls) == 2
    assert result["source"] == "rules"
    assert result["metrics"] == {"llm_calls": 2, "llm_failures": 2, "discarded_items": 0, "fallbacks": 1}
    assert result["scheduled"][0]["start"] == NOW.replace(hour=10)


def test_invalid_llm_items_are_discarded_and_counted(monkeypatch):
    monkeypatch.setenv("FACTCHAT_API_KEY", "fake-test-key")
    payload = valid_payload()
    payload["busy"].append({"start": "invalid", "end": "2026-11-23T11:00:00+09:00"})
    payload["tasks"].append({"id": "bad", "duration_minutes": -20, "deadline": "2026-11-23T12:00:00+09:00", "priority": 1})

    def fake_post(url, *, headers, json, timeout):
        return reply(__import__("json").dumps(payload))

    client = LLMClient(fake_post, base_url="https://example.invalid/v1", model="test-model")
    result = build_week_plan(NOW, BUSY, SLEEP, TASKS, client)
    assert result["source"] == "llm"
    assert result["rejected_count"] == 2
    assert result["metrics"] == {"llm_calls": 1, "llm_failures": 0, "discarded_items": 2, "fallbacks": 0}
    assert [item["task_id"] for item in result["scheduled"]] == ["보고서"]


def test_invalid_top_level_schema_counts_failure_and_fallback(monkeypatch):
    monkeypatch.setenv("FACTCHAT_API_KEY", "fake-test-key")

    def fake_post(url, *, headers, json, timeout):
        return reply('{"busy": "wrong", "tasks": []}')

    client = LLMClient(fake_post, base_url="https://example.invalid/v1", model="test-model")
    result = build_week_plan(NOW, BUSY, SLEEP, TASKS, client)
    assert result["source"] == "rules"
    assert result["metrics"] == {"llm_calls": 1, "llm_failures": 1, "discarded_items": 0, "fallbacks": 1}


def test_llm_utc_times_are_displayed_in_planner_timezone(monkeypatch):
    monkeypatch.setenv("FACTCHAT_API_KEY", "fake-test-key")
    payload = {
        "busy": [{"start": "2026-11-23T00:00:00+00:00", "end": "2026-11-23T01:00:00+00:00"}],
        "sleep": {"start": "23:00", "end": "07:00"},
        "tasks": [{"id": "보고서", "duration_minutes": 60, "deadline": "2026-11-23T03:00:00+00:00", "priority": 2}],
    }

    def fake_post(url, *, headers, json, timeout):
        return reply(__import__("json").dumps(payload))

    client = LLMClient(fake_post, base_url="https://example.invalid/v1", model="test-model")
    result = build_week_plan(NOW, BUSY, SLEEP, TASKS, client)
    assert result["source"] == "llm"
    assert result["scheduled"][0]["start"] == NOW.replace(hour=10)
    assert result["scheduled"][0]["start"].tzinfo == KST


def test_missing_key_uses_rules_without_calling_post(monkeypatch):
    monkeypatch.delenv("FACTCHAT_API_KEY", raising=False)

    def forbidden_post(*args, **kwargs):
        raise AssertionError("post must not be called")

    client = LLMClient(forbidden_post, base_url="https://example.invalid/v1", model="test-model")
    result = build_week_plan(NOW, BUSY, SLEEP, TASKS, client)
    assert result["source"] == "rules"
    assert result["metrics"] == {"llm_calls": 0, "llm_failures": 0, "discarded_items": 0, "fallbacks": 1}
    assert result["scheduled"][0]["start"] == NOW.replace(hour=10)


def test_call_failure_uses_rules(monkeypatch):
    monkeypatch.setenv("FACTCHAT_API_KEY", "fake-test-key")

    def failed_post(*args, **kwargs):
        raise RuntimeError("request failed")

    client = LLMClient(failed_post, base_url="https://example.invalid/v1", model="test-model")
    result = build_week_plan(NOW, BUSY, SLEEP, TASKS, client)
    assert result["source"] == "rules"
    assert result["metrics"] == {"llm_calls": 1, "llm_failures": 1, "discarded_items": 0, "fallbacks": 1}
    assert result["scheduled"][0]["start"] == NOW.replace(hour=10)


def test_sleep_and_busy_time_are_kept_free_of_tasks_without_llm(monkeypatch):
    monkeypatch.delenv("FACTCHAT_API_KEY", raising=False)
    result = build_week_plan(
        NOW,
        "월 09:00-10:00",
        "매일 10:00-11:00",
        "보고서|60|월 13:00|2",
        None,
    )
    assert result["scheduled"][0]["start"] == NOW.replace(hour=11)


def test_busy_interval_can_cross_midnight_without_being_discarded():
    result = build_week_plan(
        datetime(2026, 11, 23, 22, tzinfo=KST),
        "월 23:00-01:00",
        "매일 06:00-07:00",
        "밤샘 과제|120|화 04:00|1",
        None,
    )

    assert result["rejected_count"] == 0
    assert result["scheduled"][0]["start"] == datetime(2026, 11, 24, 1, tzinfo=KST)


def test_zero_length_busy_interval_is_rejected():
    result = build_week_plan(
        NOW,
        "월 09:00-09:00",
        "매일 06:00-07:00",
        TASKS,
        None,
    )

    assert result["rejected_count"] == 1
    assert result["scheduled"][0]["start"] == NOW


def test_rule_fallback_reports_unparseable_input(monkeypatch):
    monkeypatch.delenv("FACTCHAT_API_KEY", raising=False)
    result = build_week_plan(NOW, "???", SLEEP, "??", None)
    assert result["source"] == "rules"
    assert result["rejected_count"] == 2
    assert result["scheduled"] == []
    assert result["metrics"] == {"llm_calls": 0, "llm_failures": 0, "discarded_items": 2, "fallbacks": 1}


def test_rule_fallback_accepts_single_digit_sleep_hour():
    result = build_week_plan(
        datetime(2026, 12, 2, 9, tzinfo=KST),
        "화 10:30-19:45, 목 10:30-19:45",
        "매일 2:00-10:00",
        "이동사회과제 | 120 | 일 23:59 | 3\n사텍과제|60|월 22:00|2\n마서프과제|60|일 23:59|1",
        None,
    )

    assert result["rejected_count"] == 0
    assert {item["task_id"] for item in result["scheduled"]} == {"사텍과제", "이동사회과제", "마서프과제"}


def test_week_window_starts_today_and_rolls_weekday_deadlines_forward():
    result = build_week_plan(
        datetime(2026, 12, 2, 9, tzinfo=KST),
        "화 10:30-19:45, 목 10:30-19:45",
        "매일 02:00-10:00",
        "월요일 과제|60|월 22:00|2",
        None,
    )

    assert result["week_start"] == datetime(2026, 12, 2, 9, tzinfo=KST)
    assert result["week_end"] == datetime(2026, 12, 9, 9, tzinfo=KST)
    assert result["scheduled"][0]["task_id"] == "월요일 과제"
    assert result["scheduled"][0]["start"] == datetime(2026, 12, 2, 10, tzinfo=KST)



def test_llm_busy_interval_spanning_now_stays_blocked(monkeypatch):
    monkeypatch.setenv("FACTCHAT_API_KEY", "fake-test-key")
    now = datetime(2026, 12, 2, 13, tzinfo=KST)
    payload = {
        "busy": [{"start": "2026-12-02T12:00:00+09:00", "end": "2026-12-02T15:00:00+09:00"}],
        "sleep": {"start": "23:00", "end": "07:00"},
        "tasks": [{"id": "보고서", "duration_minutes": 60, "deadline": "2026-12-02T17:00:00+09:00", "priority": 2}],
    }

    def fake_post(url, *, headers, json, timeout):
        return reply(__import__("json").dumps(payload))

    client = LLMClient(fake_post, base_url="https://example.invalid/v1", model="test-model")
    result = build_week_plan(now, "수 12:00-15:00", "매일 23:00-07:00", "보고서|60|수 17:00|2", client)

    assert result["source"] == "llm"
    assert result["rejected_count"] == 0
    assert result["scheduled"][0]["start"] == datetime(2026, 12, 2, 15, tzinfo=KST)


def test_rule_fallback_identifies_rejected_task_line():
    result = build_week_plan(
        NOW,
        BUSY,
        SLEEP,
        "보고서|60|월 12:00|2\n이동 사회 과제|120|일 23:59|3x",
        None,
    )

    assert result["rejected_count"] == 1
    assert result["rejected_details"] == ["할 일 형식/시각 오류: 이동 사회 과제|120|일 23:59|3x"]
