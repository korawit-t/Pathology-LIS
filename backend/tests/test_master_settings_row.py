"""One row of system_settings holds the site's rules; the others are only extra
login pages.

About fifty places read "the first row", and ``GET /system-settings/{id}?slug=``
added a row for any slug it did not know. Anyone signed in could therefore put
an all-defaults row in the table, and once Postgres returned that one first,
MFA, the gyne QC review and the signature rules were off for the whole site. A
site adding a second login page on purpose hit the same thing.
"""

import re
import uuid
from pathlib import Path

import pytest

from app.crud.system_setting import get_all_settings, get_master_settings, get_settings, update_settings
from app.dependencies.step_up import step_up_minutes
from app.models.system_setting import SystemSetting
from app.schemas.system_setting import SystemSettingUpdate
from tests.factories import clear_system_settings, make_system_setting

APP_DIR = Path(__file__).resolve().parent.parent / "app"


def _slugs(db):
    db.expire_all()
    return [s.hospital_slug for s in get_all_settings(db)]


@pytest.fixture
def master(db):
    clear_system_settings(db)
    yield make_system_setting(db, hospital_slug="master", mfa_enabled=False)
    clear_system_settings(db)


class TestReadingNeverAddsARow:
    @pytest.mark.parametrize("url", ["/system-settings/1", "/system-settings/report-templates"])
    def test_unknown_slug_is_404(self, db, master, staff_client, url):
        r = staff_client.get(url, params={"slug": f"nope-{uuid.uuid4().hex[:6]}"})

        assert r.status_code == 404
        assert _slugs(db) == ["master"]

    def test_the_referring_side_cannot_add_one_either(self, db, master, clinician_client):
        assert clinician_client.get("/system-settings/1", params={"slug": "x"}).status_code == 404
        assert _slugs(db) == ["master"]

    def test_login_page_of_an_unknown_slug_shows_the_main_one(self, db, master, client):
        r = client.get("/system-settings/public", params={"slug": "typo"})

        assert r.status_code == 200
        assert r.json()["hospital_slug"] == "master"
        assert _slugs(db) == ["master"]

    def test_the_normal_read_still_works(self, db, master, staff_client):
        assert staff_client.get("/system-settings/1").status_code == 200
        assert staff_client.get("/system-settings/report-templates").status_code == 200

    def test_a_new_install_still_gets_its_first_row(self, db):
        clear_system_settings(db)
        assert get_master_settings(db) is None
        assert get_settings(db).hospital_slug == "master"
        assert _slugs(db) == ["master"]


class TestOnlyTheAdminFormAddsALoginPage:
    def test_the_form_can(self, db, master, admin_client):
        r = admin_client.patch(
            "/system-settings/update", params={"slug": "branch"}, json={"lab_name_en": "Branch"}
        )
        assert r.status_code == 200
        assert _slugs(db) == ["master", "branch"]

    def test_the_template_picker_cannot(self, db, master, admin_client):
        r = admin_client.patch(
            "/system-settings/report-templates",
            params={"slug": "branch"},
            json={"report_type": "gyne", "template_name": "gyne_cyto_report_template.html"},
        )
        assert r.status_code == 404
        assert _slugs(db) == ["master"]

    def test_the_logo_upload_cannot(self, db, master, admin_client):
        r = admin_client.post(
            "/system-settings/upload-logo",
            params={"logo_type": "login", "slug": "branch"},
            files={"file": ("logo.png", b"not looked at", "image/png")},
        )
        assert r.status_code == 404
        assert _slugs(db) == ["master"]


class TestRulesComeFromTheMasterRow:
    def test_a_second_page_changes_no_rule(self, db, master, admin_client):
        update_settings(db, SystemSettingUpdate(lab_name_en="Branch"), hospital_slug="branch")
        # Postgres writes an updated row to a new place, which is what moved the
        # all-defaults row to the front.
        update_settings(
            db, SystemSettingUpdate(mfa_step_up_minutes=7, require_all_gyne_sign=True)
        )
        db.expire_all()
        assert db.query(SystemSetting).count() == 2

        settings = get_master_settings(db)
        assert settings.hospital_slug == "master"
        assert step_up_minutes(settings) == 7
        assert settings.require_all_gyne_sign is True

    def test_nothing_reads_the_table_any_other_way(self):
        """The bug was fifty separate queries. A new one belongs in the helper."""
        offenders = [
            f"{path.relative_to(APP_DIR)}: {line.strip()}"
            for path in APP_DIR.rglob("*.py")
            if path != APP_DIR / "crud" / "system_setting.py"
            for line in path.read_text().splitlines()
            if re.search(r"(query|select|get)\(\s*SystemSetting", line)
        ]
        assert offenders == []
