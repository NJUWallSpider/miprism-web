import io
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from fixtures import private_archive, public_snapshots
from miprism.protocol.bundle import validate_bundle, write_bundle
from miprism.protocol.canonical import wire_data
from miprism.protocol.models import CustomSuite, CustomSuiteExperiment
from miprism.protocol.policy import custom_suite_digest
from sqlalchemy.engine import make_url

from miprism_web import catalog, datasets
from miprism_web.db import one, query
from miprism_web.ingest import accept
from miprism_web.main import create_app
from miprism_web.settings import MAX_UPLOAD, POLICY, Settings
from miprism_web.uploads import prepare

ORIGIN = "http://127.0.0.1:18082"


@pytest.fixture
def app(monkeypatch):
    url = os.getenv("MIPRISM_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Configure a dedicated miprism_test PostgreSQL database.")
    if not (make_url(url).database or "").startswith("miprism_test"):
        pytest.fail("The integration database must be named miprism_test or use that prefix.")
    from alembic.config import Config

    from alembic import command

    path = Path(__file__).resolve().parents[1] / "alembic.ini"
    monkeypatch.setenv("MIPRISM_DATABASE_URL", url)
    command.upgrade(Config(str(path)), "head")
    app = create_app(Settings(url, ORIGIN, b"x" * 32, dev_auth=True))
    with app.state.engine.begin() as db:
        query(db, "TRUNCATE accounts, archives, configurations, observations, dataset_releases CASCADE")
        catalog.seed(db)
    yield app
    app.state.engine.dispose()


def sign_in(app, person):
    client = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}, follow_redirects=False)
    assert client.post("/api/v1/auth/dev", params={"person": person}).status_code == 303
    account = client.get("/api/v1/account").json()
    client.headers["X-CSRF-Token"] = account["csrf_token"]
    return client, account


def credentials(client):
    result = client.post("/api/v1/account/tokens", json={"label": "Contract test"})
    assert result.status_code == 201, result.text
    return "Bearer " + result.json()["token"]


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def archive(snapshot, path):
    identity = write_bundle(path, snapshot, "public")
    return identity, path.read_bytes()


def upload(client, token, identity, binary, *, version=POLICY, content_type="application/zip"):
    return client.post("/api/v1/bundles", content=binary, headers={
        "Authorization": token, "Content-Type": content_type, "Idempotency-Key": identity,
        "Miprism-Consent-Version": version,
    })


def review(client, submission, state="published"):
    return checked(client.post("/api/v1/admin/receipts/" + submission["receipt_id"], json={
        "state": state, "reason": "Contract verification",
    }))


def test_publication_permissions_snapshots_and_releases(app, tmp_path):
    older, newer = public_snapshots()
    old_id, old_zip = archive(older, tmp_path / "old.zip")
    new_id, new_zip = archive(newer, tmp_path / "new.zip")
    admin, admin_account = sign_in(app, "admin")
    contributor, contributor_account = sign_in(app, "member")
    assert not contributor_account["can_contribute"]
    assert contributor.get("/api/v1/admin/receipts").status_code == 403
    assert contributor.post("/api/v1/account/tokens", json={"label": "Denied"}).status_code == 403
    checked(admin.post("/api/v1/admin/invitations", json={"github_id": contributor_account["github_id"]}), 201)
    first, second = credentials(admin), credentials(contributor)
    assert checked(admin.get("/api/v1/auth/me", headers={"Authorization": first}))["account_id"] == admin_account["account_id"]
    assert upload(admin, first, old_id, old_zip, version="other").status_code == 403
    assert upload(admin, first, old_id, old_zip, content_type="application/octet-stream").status_code == 415
    assert upload(admin, first, new_id, private_archive()).status_code == 422
    assert upload(admin, first, old_id, b"x").status_code == 400
    assert checked(admin.post("/api/v1/bundles", content=b"x", headers={
        "Authorization": first, "Content-Type": "application/zip", "Content-Length": str(MAX_UPLOAD + 1),
    }), 413)["error"]["code"] == "limit"
    assert upload(admin, first, old_id, new_zip).status_code == 422

    recent = checked(upload(admin, first, new_id, new_zip), 201)
    previous = checked(upload(admin, first, old_id, old_zip), 201)
    assert checked(upload(admin, first, new_id, new_zip)) == recent
    assert recent["experiment_url"] is None
    assert contributor.get("/api/v1/bundles/" + new_id, headers={"Authorization": second}).status_code == 404
    assert admin.get("/api/v1/bundles/" + new_id + "/download").status_code == 404
    assert checked(admin.get("/api/v1/runs"))["items"] == []
    review(admin, previous)
    assert len(checked(admin.get("/api/v1/runs?view=all"))["items"]) == 1
    published = review(admin, recent)
    assert published["experiment_url"].startswith(ORIGIN + "/experiments/")
    runs = checked(admin.get("/api/v1/runs?view=all&sort=wall_asc&limit=1"))
    next_page = checked(admin.get("/api/v1/runs", params={
        "view": "all", "sort": "wall_asc", "limit": 1, "cursor": runs["next_cursor"],
    }))
    back = checked(admin.get("/api/v1/runs", params={
        "view": "all", "sort": "wall_asc", "limit": 1, "cursor": next_page["previous_cursor"],
    }))
    assert back["items"] == runs["items"]
    latest = checked(admin.get("/api/v1/runs?view=latest&status=interrupted"))["items"]
    assert not any(run["task_id"] == 1 for run in latest)
    assert len(checked(admin.get("/api/v1/runs?view=all&status=interrupted"))["items"]) == 1

    conflict = replace(newer, runs=(
        newer.runs[0].model_copy(update={"finalized_at": "2026-12-08T08:02:01.000Z"}),
        *newer.runs[1:],
    ))
    conflict_id, conflict_zip = archive(conflict, tmp_path / "conflict.zip")
    assert upload(admin, first, conflict_id, conflict_zip).status_code == 409
    assert admin.get("/api/v1/bundles/" + conflict_id, headers={"Authorization": first}).status_code == 404

    download = admin.get("/api/v1/bundles/" + new_id + "/download")
    assert download.status_code == 200 and validate_bundle(download.content).bundle_id == new_id
    with ZipFile(io.BytesIO(download.content)) as clean, ZipFile(io.BytesIO(new_zip)) as original:
        assert all(clean.read(name) == original.read(name) for name in original.namelist())
    repost = checked(upload(contributor, second, new_id, new_zip), 201)
    review(admin, repost)
    assert len(checked(admin.get("/api/v1/runs?view=all"))["items"]) == len(newer.runs)
    assert checked(admin.get("/api/v1/summary"))["published_runs"] == len(newer.runs)

    release = datasets.create(app.state.engine, "contract-v1")
    assert release["counts"]["runs"] == len(newer.runs)
    assert admin.get("/api/v1/datasets/contract-v1/download").status_code == 200
    assert contributor.post("/api/v1/account/receipts/" + recent["receipt_id"] + "/withdraw").status_code == 404
    checked(admin.post("/api/v1/account/receipts/" + recent["receipt_id"] + "/withdraw"))
    assert admin.get("/api/v1/datasets/contract-v1/download").status_code == 410
    assert admin.get("/api/v1/bundles/" + new_id + "/download").status_code == 200
    checked(contributor.post("/api/v1/account/receipts/" + repost["receipt_id"] + "/withdraw"))
    assert len(checked(admin.get("/api/v1/runs?view=all"))["items"]) == 1
    assert admin.get("/api/v1/bundles/" + new_id + "/download").status_code == 404
    assert admin.post("/api/v1/admin/receipts/" + recent["receipt_id"], json={"state": "published"}).status_code == 409


def test_custom_suite_review_filter_and_withdrawal(app, tmp_path):
    _, original = public_snapshots()
    official = original.instances[0]
    fingerprint = "sha256:" + "a" * 64
    model = official.model_copy(update={
        "instance_id": fingerprint, "name": "custom-" + fingerprint[7:19], "catalog_refs": [],
    })
    name = "实验一组"
    suite = CustomSuite(name=name, manifest_digest=custom_suite_digest(name, (model,)))
    snapshot = replace(
        original, instances=(model,),
        experiment=CustomSuiteExperiment(**wire_data(original.experiment), custom_suite=suite),
        tasks=tuple(task.model_copy(update={"instance_id": fingerprint}) for task in original.tasks),
    )
    bundle_id, binary = archive(snapshot, tmp_path / "custom.miprism.zip")
    client, _ = sign_in(app, "admin")
    token = credentials(client)
    instance_url = "/api/v1/instances/" + fingerprint
    key = "community-" + suite.manifest_digest[7:]
    submission = checked(upload(client, token, bundle_id, binary), 201)
    assert checked(upload(client, token, bundle_id, binary)) == submission
    preview = checked(client.post("/api/v1/account/previews", content=binary, headers={
        "Content-Type": "application/zip",
    }), 201)
    assert preview["custom_suite"] == wire_data(suite)
    assert client.get(instance_url).status_code == 404
    assert checked(client.get("/api/v1/facets"))["suite"] == []

    published = review(client, submission)
    assert published["custom_suite"] == wire_data(suite)
    experiment_url = published["experiment_url"].removeprefix(ORIGIN)
    assert checked(client.get("/api/v1" + experiment_url))["experiment"]["custom_suite"] == wire_data(suite)
    assert checked(client.get(instance_url))["catalog"][0]["label"] == name
    assert checked(client.get("/api/v1/instances", params={"q": fingerprint}))["items"][0]["suites"] == [name]
    assert checked(client.get("/api/v1/facets"))["suite"] == [
        {"value": key, "label": name, "count": 2},
    ]
    assert len(checked(client.get("/api/v1/runs", params={"suite": key, "view": "all"}))["items"]) == len(snapshot.runs)
    assert not checked(client.get("/api/v1/runs?suite=smoke"))["items"]
    download_url = "/api/v1/bundles/" + bundle_id + "/download"
    assert validate_bundle(client.get(download_url).content).bundle_id == bundle_id
    release = datasets.create(app.state.engine, "custom-suite-v1")
    assert release["protocol_versions"] == ["1.1"]
    assert "mbp-1.1.schema.json" in release["files"]

    checked(client.post("/api/v1/account/receipts/" + submission["receipt_id"] + "/withdraw"))
    assert client.get(instance_url).status_code == 404
    assert client.get(download_url).status_code == 404
    assert checked(client.get("/api/v1/facets"))["suite"] == []
    assert client.get("/api/v1/datasets/custom-suite-v1/download").status_code == 410


def test_simultaneous_database_inserts_reuse_receipt(app, tmp_path):
    _, snapshot = public_snapshots()
    path = tmp_path / "upload.zip"
    identity, raw = archive(snapshot, path)
    prepared = prepare(tmp_path)
    public = (tmp_path / "public.zip").read_bytes()
    client, account = sign_in(app, "admin")
    engine = app.state.engine

    with engine.connect() as db:
        owner = dict(one(db, "SELECT * FROM accounts WHERE id = :id", id=account["account_id"]))

    def insert():
        with engine.begin() as db:
            return accept(db, owner, prepared, raw, public, POLICY, ORIGIN)

    with ThreadPoolExecutor(2) as workers:
        first, second = list(workers.map(lambda _: insert(), range(2)))
    assert first[0] == second[0]
    assert {first[1], second[1]} == {True, False}
    assert first[0]["bundle_id"] == identity
    assert client.get("/api/v1/runs").json()["items"] == []
