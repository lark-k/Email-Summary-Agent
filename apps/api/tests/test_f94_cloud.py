"""Offline regression for repeated F94 requests: only the gated text reaches the model."""

import json
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import httpx2


def test_cloud_fields_and_checkpoint_resume(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    cloud = import_module("evals.f94_cloud")
    poc = import_module("evals.poc_models")
    data = cloud.synthetic_dataset()
    case = next(c for c in data.cases if c.split == "tuning")
    data = data.model_copy(update={"cases": (case,)})
    gate_checked = []
    calls = []

    def mocked_inputs(folder, split, smoke):
        return data, [case], lambda: gate_checked.append(True)

    def transport(request):
        payload = json.loads(request.content)
        supplied = json.loads(payload["messages"][1]["content"])
        assert supplied == {"subject": case.subject, "body": case.text}
        assert case.case_id not in request.content.decode()
        calls.append(1)
        return httpx2.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"scores": dict.fromkeys(cloud.CODES, 0.2)})
                        }
                    }
                ],
                "model": "fixture",
                "usage": {"prompt_tokens": 8, "completion_tokens": 3, "total_tokens": 11},
            },
        )

    def client(**kwargs):
        return poc.LLMClassifier(**kwargs, transport=httpx2.MockTransport(transport))

    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setattr(cloud, "inputs", mocked_inputs)
    monkeypatch.setattr(cloud, "LLMClassifier", client)
    budget = cloud._token_budget
    monkeypatch.setattr(cloud, "_token_budget", lambda settings, smoke: budget(settings, True))
    args = SimpleNamespace(
        run_dir=tmp_path,
        split="tuning",
        variant="plain",
        env_file=tmp_path / ".env",
        smoke=False,
        panel=False,
        workers=2,
    )
    first = cloud.score(args)
    second = cloud.score(args)
    assert first["initially_cached"] == 0 and second["initially_cached"] == 1
    assert len(gate_checked) == len(calls) == 1
    assert second["provider_reported_tokens_for_cached_and_new_successful_cases"] == 11
