"""The owner can pause the collector in the dashboard (to save database space). The API then answers {"status": "paused"}."""

import httpx

from collector.config import Settings
from collector.sender import Sender


def sender_answering(*bodies):
    answers = iter(bodies)
    sent = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        body = next(answers)
        return httpx.Response(200, json=body) if isinstance(body, dict) else httpx.Response(200, text=body)

    return Sender("https://api.example", "wd_token", client=httpx.Client(transport=httpx.MockTransport(handle))), sent


def test_a_paused_answer_marks_the_sender_paused_and_the_sample_is_not_kept():
    sender, sent = sender_answering({"status": "paused"})
    sender.send({"collected_at": "2026-12-06T10:00:00+00:00"})
    assert sender.paused and sender.buffered == 0 and len(sent) == 1


def test_the_next_ok_answer_resumes_it():
    sender, _ = sender_answering({"status": "paused"}, {"status": "ok"})
    sender.send({"n": 1})
    sender.send({"n": 2})
    assert not sender.paused


def test_an_odd_or_empty_body_is_not_a_pause():
    sender, _ = sender_answering("not json", {})
    sender.send({"n": 1})
    assert not sender.paused
    sender.send({"n": 2})
    assert not sender.paused


def test_the_paused_check_stays_under_the_offline_alarm_by_default():
    settings = Settings(api_url="https://api.example", collector_token="wd_token", site_url="https://example.com")
    assert settings.paused_check_sec < 120
