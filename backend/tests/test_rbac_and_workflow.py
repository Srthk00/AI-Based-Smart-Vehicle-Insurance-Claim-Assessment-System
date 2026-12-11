from datetime import timedelta
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.core.security import create_access_token
from backend.app.db.database import init_db
from backend.app.db.seed import seed_database

init_db()
seed_database()

client = TestClient(app)


def _login(email: str, password: str) -> str:
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def test_register_customer_and_prevent_privilege_escalation():
    import uuid
    email = f"cust_{uuid.uuid4().hex[:8]}@example.com"
    res = client.post(
        "/api/v1/auth/register",
        json={"name": "Test Customer", "email": email, "password": "password123", "role": "ADMIN"},
    )
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["user"]["role"] == "CUSTOMER"
    assert data["user"]["email"] == email

    # Verify /auth/me works with the issued token
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {data['access_token']}"})
    assert me.status_code == 200
    assert me.json()["role"] == "CUSTOMER"


def test_full_rbac_claim_workflow_and_isolation():
    import uuid
    # 1. Register two customers
    c1_email = f"c1_{uuid.uuid4().hex[:6]}@example.com"
    c2_email = f"c2_{uuid.uuid4().hex[:6]}@example.com"
    c1_token = client.post("/api/v1/auth/register", json={"name": "C1", "email": c1_email, "password": "password123"}).json()["access_token"]
    c2_token = client.post("/api/v1/auth/register", json={"name": "C2", "email": c2_email, "password": "password123"}).json()["access_token"]

    # 2. Customer 1 creates a claim
    sub = client.post(
        "/api/v1/claims/submit",
        headers={"Authorization": f"Bearer {c1_token}"},
        json={
            "policy_id": "POL-2026-004821",
            "vehicle": {"registration_no": "UK07AB1234", "tier": "SEDAN"},
            "photos": [],
        },
    )
    assert sub.status_code == 202, sub.text
    claim_id = sub.json()["claim_id"]

    # 3. Customer 2 cannot access Customer 1's claim
    c2_get = client.get(f"/api/v1/claims/{claim_id}", headers={"Authorization": f"Bearer {c2_token}"})
    assert c2_get.status_code == 403

    # 4. Customer 1 cannot reject or authorize
    assert client.post(
        f"/api/v1/claims/{claim_id}/reject",
        headers={"Authorization": f"Bearer {c1_token}"},
        json={"reason": "test"},
    ).status_code == 403
    assert client.post(
        f"/api/v1/claims/{claim_id}/authorize",
        headers={"Authorization": f"Bearer {c1_token}"},
        json={"remarks": "test"},
    ).status_code == 403

    # 5. Surveyer submits survey findings
    surv_token = _login("surveyer@autoclaim.ai", "surveyer123")
    surv_res = client.post(
        f"/api/v1/claims/{claim_id}/survey",
        headers={"Authorization": f"Bearer {surv_token}"},
        json={"survey_report": "Front bumper scratch confirmed.", "notes": "Clean"},
    )
    assert surv_res.status_code == 200, surv_res.text
    assert surv_res.json()["new_status"] == "SURVEY_COMPLETED"

    # Surveyer cannot authorize
    assert client.post(
        f"/api/v1/claims/{claim_id}/authorize",
        headers={"Authorization": f"Bearer {surv_token}"},
        json={"remarks": "try"},
    ).status_code == 403

    # 6. Middle man can assign/process but cannot authorize
    mid_token = _login("middleman@autoclaim.ai", "middle123")
    assert client.post(
        f"/api/v1/claims/{claim_id}/authorize",
        headers={"Authorization": f"Bearer {mid_token}"},
        json={"remarks": "try"},
    ).status_code == 403

    # 7. Admin authorizes the claim
    admin_token = _login("admin@autoclaim.ai", "admin123")
    auth_res = client.post(
        f"/api/v1/claims/{claim_id}/authorize",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"remarks": "Approved by Admin"},
    )
    assert auth_res.status_code == 200, auth_res.text
    assert auth_res.json()["final_status"] == "AUTHORIZED"

    # 8. Admin can also reject a new claim
    sub2 = client.post(
        "/api/v1/claims/submit",
        headers={"Authorization": f"Bearer {c1_token}"},
        json={
            "policy_id": "POL-2026-004821",
            "vehicle": {"registration_no": "UK07AB1234", "tier": "SEDAN"},
            "photos": [],
        },
    )
    claim2_id = sub2.json()["claim_id"]
    rej_res = client.post(
        f"/api/v1/claims/{claim2_id}/reject",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"reason": "Fraudulent photo"},
    )
    assert rej_res.status_code == 200, rej_res.text
    assert rej_res.json()["final_status"] == "REJECTED"


def test_invalid_expired_and_logged_out_tokens():
    # Invalid token
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code == 401

    # Expired token
    expired = create_access_token("admin1", "ADMIN", expires_delta=timedelta(seconds=-10))
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    # Logout invalidation
    token = _login("admin@autoclaim.ai", "admin123")
    assert client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
