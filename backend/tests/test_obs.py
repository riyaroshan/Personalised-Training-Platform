from fastapi.testclient import TestClient

from app.ai.prompts import CURRENT_COACH_PROMPT
from app.main import app


client = TestClient(app)


def _user() -> str:
    created = client.post(
        "/v1/users",
        json={
            "name": "Riya",
            "days_per_week": 3,
            "max_duration_minutes": 45,
            "available_equipment": ["dumbbell", "cable", "machine", "bodyweight", "kettlebell", "band"],
            "goal": "hypertrophy",
            "training_age": "beginner",
        },
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def test_coach_trace_explains_tools_and_prompt() -> None:
    user_id = _user()
    response = client.post(f"/v1/users/{user_id}/coach", json={"message": "Why hasn't my bench improved?"})
    assert response.status_code == 200, response.text
    body = response.json()
    trace_id = body["trace_id"]
    assert trace_id
    trace = client.get(f"/v1/traces/{trace_id}")
    assert trace.status_code == 200, trace.text
    payload = trace.json()
    assert payload["kind"] == "coach"
    assert payload["prompt_version"] == CURRENT_COACH_PROMPT
    assert payload["user_id"] == user_id
    names = [item["name"] for item in payload["tool_calls"]]
    assert "get_exercise_history" in names
    assert any(span["name"].startswith("tool.") for span in payload["spans"])
    assert payload["evaluation"]["grounded"] is True
    assert "cost_usd" in payload
    assert payload["latency_ms"] >= 0


def test_rag_trace_records_retrieved_documents() -> None:
    response = client.post(
        "/v1/rag/query",
        json={"question": "Should I train chest twice or three times a week?"},
    )
    assert response.status_code == 200, response.text
    trace_id = response.json()["trace_id"]
    payload = client.get(f"/v1/traces/{trace_id}").json()
    assert payload["kind"] == "rag"
    assert "hypertrophy_frequency" in payload["retrieved_documents"]
    assert payload["evaluation"]["cited"] is True


def test_coach_knowledge_trace_records_retrieved_documents() -> None:
    user_id = _user()
    response = client.post(
        f"/v1/users/{user_id}/coach",
        json={"message": "Should I train chest twice or three times a week?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "hypertrophy_frequency" in body["retrieved_documents"]
    payload = client.get(f"/v1/traces/{body['trace_id']}").json()
    assert payload["kind"] == "coach"
    assert "hypertrophy_frequency" in payload["retrieved_documents"]
    assert payload["evaluation"]["retrieved"] is True
    names = [item["name"] for item in payload["tool_calls"]]
    assert "search_knowledge" in names


def test_dashboard_has_latency_and_eval_fields() -> None:
    _user()
    client.post("/v1/rag/query", json={"question": "When should I deload?"})
    dash = client.get("/v1/obs/dashboard")
    assert dash.status_code == 200, dash.text
    body = dash.json()
    assert body["traces"] >= 1
    assert "p50_latency_ms" in body
    assert "p95_latency_ms" in body
    assert "cost_per_request" in body
    assert "tool_call_failures" in body
    assert "retrieval_hit_rate" in body
    assert "evaluation_score" in body
