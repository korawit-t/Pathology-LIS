"""Who may file, dispose of, or un-file blocks and slides.

Reading where something is stored stays open to the lab (the accession page
shows a block's location to whoever opens it). Changing it belongs to the roles
whose page it is on: slides on Slide Storage, blocks on Block Storage and on
the Block Storage / Block Disposal tabs of Block Management, which is gross's.
"""

import uuid

import pytest

from tests.conftest import _login, _make_user

BLOCK_WRITES = [
    ("post", "/block-storage/batch", {"user_id": 0, "items": []}),
    ("post", "/block-storage/dispose-blocks", {"detail_ids": []}),
    ("delete", "/block-storage/runs/999999", None),
]
SLIDE_WRITES = [
    ("post", "/slide-storage/batch", {"user_id": 0, "items": []}),
    ("post", "/slide-storage/dispose-runs", {"run_ids": []}),
    ("post", "/slide-storage/dispose-slides", {"detail_ids": []}),
    ("patch", "/slide-storage/runs/999999", {"remark": "x"}),
    ("delete", "/slide-storage/runs/999999", None),
]

OUTSIDE_BOTH = ["register", "immuno", "cytotechnologist", "financial", "pathologist", "senior_pathologist"]


def _client_as(client, db, role):
    user, pwd = _make_user(db, f"{role}_{uuid.uuid4().hex[:12]}", "RolePass1!", [role])
    return _login(client, user.username, pwd)


def _status(client, method, url, body):
    kwargs = {} if body is None else {"json": body}
    return getattr(client, method)(url, **kwargs).status_code


@pytest.mark.parametrize("role", OUTSIDE_BOTH)
def test_roles_without_the_page_are_refused(client, db, role):
    c = _client_as(client, db, role)
    for method, url, body in BLOCK_WRITES + SLIDE_WRITES:
        assert _status(c, method, url, body) == 403, f"{role} {method} {url}"


def test_gross_works_with_blocks_but_not_slides(client, db):
    c = _client_as(client, db, "gross")
    for method, url, body in BLOCK_WRITES:
        assert _status(c, method, url, body) != 403, f"{method} {url}"
    for method, url, body in SLIDE_WRITES:
        assert _status(c, method, url, body) == 403, f"{method} {url}"


@pytest.mark.parametrize("role", ["histo", "lab_manager", "admin"])
def test_the_roles_of_the_storage_pages_pass(client, db, role):
    c = _client_as(client, db, role)
    for method, url, body in BLOCK_WRITES + SLIDE_WRITES:
        assert _status(c, method, url, body) != 403, f"{role} {method} {url}"


def test_the_front_desk_can_still_look_up_where_a_block_is(client, db):
    c = _client_as(client, db, "register")
    assert c.get("/block-storage/search", params={"accession_no": "S26-00001"}).status_code == 200
    assert c.get("/slide-storage/runs").status_code == 200
