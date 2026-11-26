"""End-to-end API integration & 60-student concurrent check-in load tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from starlette.testclient import TestClient

from tests.conftest import make_test_jpeg


def test_full_end_to_end_http_workflow(client: TestClient) -> None:
    headers = {"x-teacher-key": "testkey99"}

    # 1. Serve student & teacher pages
    assert client.get("/").status_code == 200
    assert client.get("/teacher").status_code == 200
    assert client.get("/api/teacher/state").status_code == 401

    # 2. Upload roster CSV
    r_up = client.post(
        "/api/teacher/roster/upload",
        headers=headers,
        json={"csvText": 'שם פרטי,שם משפחה,"דוא""ל",קבוצות\nדנה,לוי,dana@example.com,1\n'},
    )
    assert r_up.status_code == 200 and r_up.json()["count"] == 1

    # 3. Open session & fetch rotating QR
    assert client.post("/api/teacher/session/open", headers=headers, json={"title": "Demo"}).status_code == 200
    qr = client.get("/api/teacher/qr", headers=headers).json()
    assert "<svg" in qr["svg"] and len(qr["code"]) == 4

    # 4. Student scans -> gets ticket -> marks attendance
    assert client.post("/api/ticket", json={"token": qr["code"], "deviceId": "dev-dana"}).status_code == 200
    att = client.post("/api/attend", json={"email": "dana@example.com", "deviceId": "dev-dana", "token": ""})
    assert att.status_code == 200
    assert att.json()["record"]["status"] == "present"

    # 5. Photo headcount & Challenge mode
    photo_res = client.post(
        "/api/teacher/attendance/photo",
        headers=headers,
        data={"provider": "gemini"},
        files={"photo": ("class.jpg", make_test_jpeg(), "image/jpeg")},
    )
    assert photo_res.status_code == 200
    assert client.post("/api/teacher/challenge/toggle", headers=headers, json={"active": True}).status_code == 200

    # 6. Poll + participation % + comment
    assert client.post("/api/teacher/poll", headers=headers, json={"question": "Pace?", "options": ["Fast", "OK"]}).status_code == 200
    assert client.post("/api/vote", json={"email": "dana@example.com", "option": 1}).status_code == 200
    t_state = client.get("/api/teacher/state", headers=headers).json()
    assert t_state["poll"]["totalVotes"] == 1
    assert t_state["poll"]["classSize"] == 1
    assert t_state["poll"]["classBasis"] == "present"
    assert t_state["poll"]["responseRatePct"] == 100.0
    assert client.post("/api/comment", json={"email": "dana@example.com", "text": "Great demo"}).status_code == 200

    # 7. Export CSV & XLSX
    assert client.get("/api/teacher/export.csv", headers=headers).status_code == 200
    xlsx = client.get("/api/teacher/export.xlsx", headers=headers)
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"

    # 8. Close session deletes photo
    assert client.post("/api/teacher/session/close", headers=headers).status_code == 200
    assert client.get("/uploads/session_1.jpg").status_code == 404


def test_concurrent_60_student_checkins(client: TestClient) -> None:
    headers = {"x-teacher-key": "testkey99"}
    client.post("/api/teacher/session/open", headers=headers, json={"title": "Load Test"})
    code = client.get("/api/teacher/qr", headers=headers).json()["code"]

    def _checkin(i: int) -> int:
        r = client.post(
            "/api/attend",
            json={"email": f"student{i}@example.com", "name": f"Student {i}", "token": code, "deviceId": f"dev-{i}"},
        )
        return r.status_code

    with ThreadPoolExecutor(max_workers=16) as pool:
        statuses = list(pool.map(_checkin, range(60)))

    assert all(s == 200 for s in statuses)
    state = client.get("/api/teacher/state", headers=headers).json()
    assert len(state["session"]["attendance"]) == 60
