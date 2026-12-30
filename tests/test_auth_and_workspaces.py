import uuid

import httpx
import pytest
from app.core.database import get_session_factory
from app.modules.auth.schemas import ForgotPasswordRequest
from app.modules.auth.service import AuthService
from app.modules.users.models import User
from sqlalchemy import delete


def _unique_email(prefix: str) -> str:
    return f"{prefix}.{uuid.uuid4().hex[:10]}@neurolearn.dev"


async def _cleanup_users(emails: list[str]) -> None:
    session_factory = get_session_factory()
    async with session_factory() as db:
        await db.execute(delete(User).where(User.email.in_(emails)))
        await db.commit()


@pytest.mark.asyncio
async def test_auth_lifecycle_and_profile_update(client: httpx.AsyncClient) -> None:
    email = _unique_email("alice")
    try:
        # 1. Register
        reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "StrongPassword123!",
                "full_name": "Alice Learner",
            },
        )
        assert reg.status_code == 201, reg.text
        reg_body = reg.json()
        assert reg_body["user"]["email"] == email
        assert reg_body["user"]["profile"]["display_name"] == "Alice Learner"
        assert "password_hash" not in reg_body["user"]
        access_token = reg_body["tokens"]["access_token"]
        refresh_token = reg_body["tokens"]["refresh_token"]

        # 2. Duplicate registration rejected with 409
        dup = await client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "StrongPassword123!",
                "full_name": "Alice Duplicate",
            },
        )
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"

        # 3. Unauthenticated /auth/me rejected
        unauth = await client.get("/api/v1/auth/me")
        assert unauth.status_code == 401

        # 4. Authenticated /auth/me succeeds
        headers = {"Authorization": f"Bearer {access_token}"}
        me = await client.get("/api/v1/auth/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["email"] == email

        # 5. Update profile & learning preferences
        prof = await client.patch(
            "/api/v1/users/me/profile",
            headers=headers,
            json={
                "display_name": "Alice N.",
                "learning_style": "socratic",
                "daily_study_minutes": 60,
                "preferred_language": "id",
                "learning_preferences": {"focus_mode": True},
            },
        )
        assert prof.status_code == 200
        assert prof.json()["profile"]["learning_style"] == "socratic"
        assert prof.json()["profile"]["daily_study_minutes"] == 60
        assert prof.json()["profile"]["learning_preferences"]["focus_mode"] is True

        # 6. Refresh token rotates and invalidates old refresh token
        refreshed = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": refresh_token},
        )
        assert refreshed.status_code == 200
        new_refresh = refreshed.json()["refresh_token"]
        assert new_refresh != refresh_token

        reused = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": refresh_token},
        )
        assert reused.status_code == 401

        # 7. Logout revokes new refresh token
        logged_out = await client.post(
            "/api/v1/auth/logout",
            json={"refresh_token": new_refresh},
        )
        assert logged_out.status_code == 200
        after_logout = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": new_refresh},
        )
        assert after_logout.status_code == 401

        # 8. Invalid login rejected
        bad_login = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "WrongPassword999"},
        )
        assert bad_login.status_code == 401

        # 9. Password reset flow via service token + API endpoint
        session_factory = get_session_factory()
        async with session_factory() as db:
            _, raw_reset_token = await AuthService(db).request_password_reset(
                ForgotPasswordRequest(email=email)
            )
        assert raw_reset_token is not None

        reset_res = await client.post(
            "/api/v1/auth/reset-password",
            json={"token": raw_reset_token, "new_password": "BrandNewPassword456!"},
        )
        assert reset_res.status_code == 200

        new_login = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "BrandNewPassword456!"},
        )
        assert new_login.status_code == 200
    finally:
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_workspace_crud_rbac_and_strict_isolation(client: httpx.AsyncClient) -> None:
    owner_email = _unique_email("owner")
    outsider_email = _unique_email("outsider")
    try:
        # Register Owner and Outsider
        r1 = await client.post(
            "/api/v1/auth/register",
            json={"email": owner_email, "password": "Password123!", "full_name": "Owner User"},
        )
        r2 = await client.post(
            "/api/v1/auth/register",
            json={
                "email": outsider_email,
                "password": "Password123!",
                "full_name": "Outsider User",
            },
        )
        assert r1.status_code == 201 and r2.status_code == 201
        owner_headers = {"Authorization": f"Bearer {r1.json()['tokens']['access_token']}"}
        outsider_headers = {"Authorization": f"Bearer {r2.json()['tokens']['access_token']}"}
        outsider_id = r2.json()["user"]["id"]

        # Owner creates a private workspace
        created = await client.post(
            "/api/v1/workspaces",
            headers=owner_headers,
            json={
                "name": "Algorithms & Data Structures",
                "description": "Private CS study space",
                "category": "computer_science",
                "color": "blue",
            },
        )
        assert created.status_code == 201, created.text
        ws_id = created.json()["id"]
        assert created.json()["current_user_role"] == "owner"

        # Outsider CANNOT list, read, update, or delete Owner's private workspace
        outsider_list = await client.get("/api/v1/workspaces", headers=outsider_headers)
        assert outsider_list.status_code == 200
        assert outsider_list.json()["total"] == 0

        assert (
            await client.get(f"/api/v1/workspaces/{ws_id}", headers=outsider_headers)
        ).status_code == 404
        assert (
            await client.patch(
                f"/api/v1/workspaces/{ws_id}",
                headers=outsider_headers,
                json={"name": "Hijacked"},
            )
        ).status_code == 404
        assert (
            await client.delete(f"/api/v1/workspaces/{ws_id}", headers=outsider_headers)
        ).status_code == 404

        # Owner adds Outsider as viewer
        added = await client.post(
            f"/api/v1/workspaces/{ws_id}/members",
            headers=owner_headers,
            json={"email": outsider_email, "role": "viewer"},
        )
        assert added.status_code == 201
        assert added.json()["role"] == "viewer"

        # Viewer CAN read workspace, but CANNOT update or delete it
        viewer_get = await client.get(f"/api/v1/workspaces/{ws_id}", headers=outsider_headers)
        assert viewer_get.status_code == 200
        assert viewer_get.json()["current_user_role"] == "viewer"

        viewer_patch = await client.patch(
            f"/api/v1/workspaces/{ws_id}",
            headers=outsider_headers,
            json={"name": "Viewer Attempt"},
        )
        assert viewer_patch.status_code == 403

        viewer_delete = await client.delete(f"/api/v1/workspaces/{ws_id}", headers=outsider_headers)
        assert viewer_delete.status_code == 403

        # Owner promotes member to editor -> editor CAN update but CANNOT delete
        promoted = await client.patch(
            f"/api/v1/workspaces/{ws_id}/members/{outsider_id}",
            headers=owner_headers,
            json={"role": "editor"},
        )
        assert promoted.status_code == 200
        assert promoted.json()["role"] == "editor"

        editor_patch = await client.patch(
            f"/api/v1/workspaces/{ws_id}",
            headers=outsider_headers,
            json={"description": "Updated collaboratively"},
        )
        assert editor_patch.status_code == 200
        assert editor_patch.json()["description"] == "Updated collaboratively"

        assert (
            await client.delete(f"/api/v1/workspaces/{ws_id}", headers=outsider_headers)
        ).status_code == 403

        # Activity history records lifecycle events
        activities = await client.get(
            f"/api/v1/workspaces/{ws_id}/activities",
            headers=owner_headers,
        )
        assert activities.status_code == 200
        actions = [item["action"] for item in activities.json()["items"]]
        assert "workspace.created" in actions
        assert "workspace.member_added" in actions
        assert "workspace.updated" in actions

        # Owner removes member & soft deletes workspace
        rem = await client.delete(
            f"/api/v1/workspaces/{ws_id}/members/{outsider_id}",
            headers=owner_headers,
        )
        assert rem.status_code == 204

        deleted = await client.delete(f"/api/v1/workspaces/{ws_id}", headers=owner_headers)
        assert deleted.status_code == 204

        after_del = await client.get(f"/api/v1/workspaces/{ws_id}", headers=owner_headers)
        assert after_del.status_code == 404
    finally:
        await _cleanup_users([owner_email, outsider_email])
