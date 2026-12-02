"""Turn weekly input into a validated, deterministic plan."""

import re
from datetime import datetime, time, timedelta

from app.planner import schedule_tasks
from app.quiz import validate_payload


WEEKDAYS = {day: index for index, day in enumerate("월화수목금토일")}
BUSY_PATTERN = re.compile(r"([월화수목금토일])\s+(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})")
TASK_PATTERN = re.compile(r"([^|]+?)\s*\|\s*(\d+)\s*\|\s*([월화수목금토일])\s+(\d{1,2}:\d{2})\s*\|\s*([1-5])")
SLEEP_PATTERN = re.compile(r"매일\s+(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})")


def _clock(value):
    hour_text, minute_text = value.split(":")
    return time(int(hour_text), int(minute_text))


def _day_time(week_start, day, clock):
    day_offset = (WEEKDAYS[day] - week_start.weekday()) % 7
    return datetime.combine(
        (week_start + timedelta(days=day_offset)).date(),
        _clock(clock),
        tzinfo=week_start.tzinfo,
    )


def _rule_input(busy_text, sleep_text, tasks_text, week_start):
    busy = []
    tasks = []
    rejected = 0
    rejected_details = []
    for part in re.split(r"[,\n]+", busy_text):
        if not part.strip():
            continue
        match = BUSY_PATTERN.fullmatch(part.strip())
        try:
            if match is None:
                raise ValueError("invalid busy input")
            day, start_text, end_text = match.groups()
            start = _day_time(week_start, day, start_text)
            end = _day_time(week_start, day, end_text)
            if end == start:
                raise ValueError("invalid busy interval")
            if end < start:
                end += timedelta(days=1)
            busy.append((start, end))
        except ValueError:
            rejected += 1
            rejected_details.append(f"바쁜 시간 형식/시각 오류: {part.strip()}")

    for part in tasks_text.splitlines():
        if not part.strip():
            continue
        match = TASK_PATTERN.fullmatch(part.strip())
        try:
            if match is None:
                raise ValueError("invalid task input")
            task_id, duration, day, deadline_text, priority = match.groups()
            if not task_id.strip() or int(duration) <= 0:
                raise ValueError("invalid task")
            tasks.append({"id": task_id.strip(), "duration_minutes": int(duration), "deadline": _day_time(week_start, day, deadline_text), "priority": int(priority)})
        except ValueError:
            rejected += 1
            rejected_details.append(f"할 일 형식/시각 오류: {part.strip()}")

    sleep = None
    match = SLEEP_PATTERN.fullmatch(sleep_text.strip())
    try:
        if match is None:
            raise ValueError("invalid sleep input")
        start, end = (_clock(value) for value in match.groups())
        if start == end:
            raise ValueError("invalid sleep interval")
        sleep = (start, end)
    except ValueError:
        rejected += 1
        rejected_details.append(f"수면 시간 형식/시각 오류: {sleep_text.strip()}")
    return {
        "busy": busy,
        "sleep": sleep,
        "tasks": tasks,
        "rejected_count": rejected,
        "rejected_details": rejected_details,
    }


def _sleep_intervals(week_start, week_end, sleep):
    if sleep is None:
        return []
    start_time, end_time = sleep
    intervals = []
    for offset in range(-1, 7):
        day = (week_start + timedelta(days=offset)).date()
        start = datetime.combine(day, start_time, tzinfo=week_start.tzinfo)
        end = datetime.combine(day, end_time, tzinfo=week_start.tzinfo)
        if end <= start:
            end += timedelta(days=1)
        start, end = max(start, week_start), min(end, week_end)
        if start < end:
            intervals.append((start, end))
    return intervals


def build_week_plan(now, busy_text, sleep_text, tasks_text, client=None):
    """Build a rolling seven-day schedule; fall back to local input syntax."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must include timezone")
    week_start = now
    week_end = now + timedelta(days=7)
    source = "rules"
    data = None
    validation_failure = 0
    if client is not None:
        try:
            raw = client.extract(busy_text, sleep_text, tasks_text, week_start, week_end)
        except Exception:
            # External calls and untrusted responses must not stop local planning.
            pass
        else:
            try:
                data = validate_payload(raw, week_start, week_end)
                source = "llm"
            except Exception:
                validation_failure = 1
    if data is None:
        data = _rule_input(busy_text, sleep_text, tasks_text, week_start)
    busy = data["busy"] + _sleep_intervals(week_start, week_end, data["sleep"])
    result = schedule_tasks(now, busy, data["tasks"])
    rejected_details = data.get("rejected_details", [])
    if source == "llm" and data["rejected_count"]:
        rejected_details = [f"LLM 응답의 무효 항목 {data['rejected_count']}개를 제외했습니다"]
    metrics = {
        "llm_calls": getattr(client, "calls", 0),
        "llm_failures": getattr(client, "failures", 0) + validation_failure,
        "discarded_items": data["rejected_count"],
        "fallbacks": int(source == "rules"),
    }
    return {
        **result,
        "source": source,
        "rejected_count": data["rejected_count"],
        "rejected_details": rejected_details,
        "metrics": metrics,
        "week_start": week_start,
        "week_end": week_end,
    }
