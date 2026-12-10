"""Two-step AI review: gpt-6-luna screens every row, gpt-6-sol confirms only the rows luna is sure about
(Dec 2026 eval of 600 Unsure rows: luna alone made wrong "sure" matches, sol alone cost 14x as much)."""
import json
from types import SimpleNamespace

import pytest

from app.services import ai_budget, ai_credit, ai_review

C = [{"ws_code": "A"}, {"ws_code": "B"}]
ITEMS = [{"id": str(i), "text": f"line {i}", "candidates": C} for i in range(4)]


class ByModel:
    """OpenAI stand-in answering per model: answers[model] = {row id: (ws_code, sure)}."""

    def __init__(self, answers, fail=()):
        self.answers, self.fail, self.calls = answers, set(fail), []
        self.chat = SimpleNamespace(completions=self)

    async def create(self, **kw):
        model = kw["model"]
        ids = [l.split('"')[1] for l in kw["messages"][-1]["content"].splitlines() if l.startswith("<listing id=")]
        self.calls.append((model, ids))
        if model in self.fail:
            raise RuntimeError("boom")
        decs = [{"id": i, "ws_code": self.answers[model][i][0], "sure": self.answers[model][i][1],
                 "reason": f"{model} says", "alias": None} for i in ids]
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop",
                                     message=SimpleNamespace(content=json.dumps({"decisions": decs})))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=10))


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    ai_credit.reset()
    s = ai_review.settings
    monkeypatch.setattr(s, "OPENAI_API_KEY", "ok")
    monkeypatch.setattr(s, "AI_REVIEW_PROVIDER", "openai")
    monkeypatch.setattr(s, "OPENAI_REVIEW_MODEL", "sol")
    monkeypatch.setattr(s, "AI_REVIEW_SCREEN_MODEL", "luna")
    monkeypatch.setattr(s, "AI_REVIEW_PASSES", 1)

    async def ok(step=None):
        return True

    async def rec(*a, **k):
        return None
    monkeypatch.setattr(ai_budget, "allowed", ok)
    monkeypatch.setattr(ai_budget, "record", rec)
    yield
    ai_credit.reset()


LUNA = {"0": ("A", True), "1": ("A", True), "2": ("B", False), "3": ("A", True)}
SOL = {"0": ("A", True), "1": ("B", True), "2": ("B", True), "3": ("A", False)}


@pytest.mark.asyncio
async def test_sure_only_when_both_models_pick_the_same_watch():
    client = ByModel({"luna": LUNA, "sol": SOL})
    out = await ai_review._review_with("openai", client, ITEMS)
    assert out["0"].sure and out["0"].ws_code == "A"
    assert not out["1"].sure and out["1"].reason == "AI models disagreed on the watch"  # luna A, sol B
    assert not out["2"].sure and out["2"].reason == "luna says"  # luna unsure: sol never asked
    assert not out["3"].sure                                      # sol unsure
    assert [m for m, _ in client.calls] == ["luna", "sol"]
    assert sorted(client.calls[1][1]) == ["0", "1", "3"]          # only luna's sure rows go to sol


@pytest.mark.asyncio
async def test_rows_luna_is_unsure_about_cost_no_expensive_call():
    client = ByModel({"luna": {i: ("A", False) for i in "0123"}, "sol": SOL})
    out = await ai_review._review_with("openai", client, ITEMS)
    assert not any(d.sure for d in out.values()) and all(d.cacheable for d in out.values())
    assert [m for m, _ in client.calls] == ["luna"]


@pytest.mark.asyncio
async def test_a_failed_screen_falls_back_to_the_review_model_alone():
    client = ByModel({"sol": SOL}, fail={"luna"})
    out = await ai_review._review_with("openai", client, ITEMS)
    assert out["0"].sure and out["1"].sure and out["1"].ws_code == "B"
    assert [m for m, _ in client.calls] == ["luna", "sol"] and len(client.calls[1][1]) == 4


@pytest.mark.asyncio
async def test_without_a_screen_model_it_is_the_one_model_review(monkeypatch):
    monkeypatch.setattr(ai_review.settings, "AI_REVIEW_SCREEN_MODEL", "")
    client = ByModel({"sol": SOL})
    out = await ai_review._review_with("openai", client, ITEMS)
    assert out["1"].sure and [m for m, _ in client.calls] == ["sol"]


@pytest.mark.asyncio
async def test_budget_reached_sends_nothing(monkeypatch):
    async def no(step=None):
        return False
    monkeypatch.setattr(ai_budget, "allowed", no)
    client = ByModel({"luna": LUNA, "sol": SOL})
    out = await ai_review._review_with("openai", client, ITEMS)
    assert client.calls == [] and all(d.reason == ai_budget.BUDGET_REASON for d in out.values())


def test_verdict_cache_key_names_both_models(monkeypatch):
    assert ai_review._review_model() == "luna>solx1"
    monkeypatch.setattr(ai_review.settings, "AI_REVIEW_SCREEN_MODEL", "")
    assert ai_review._review_model() == "solx1"
