"""A path a request supplies is checked for its drive or share before it is
resolved.

On Windows (the on-prem deploy), Path.resolve() of a UNC path such as
//attacker/share/x opens it, and opening it makes the server connect to that
host over SMB and sign in as the account running the backend. The containment
check after resolve() refused the path, but by then any machine on the LAN had
the account's NTLM hash — unauthenticated, through /public-assets.

These tests run on Linux/macOS, so they check the anchor logic with
PureWindowsPath and, for each entry point, that resolve() is never reached
for a path on another anchor: on POSIX "//host/share/x" keeps the "//"
anchor, which stands in for the UNC one.
"""
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import pdf_service
from app.utils import storage_paths
from app.utils.storage_paths import InvalidStorageKey, same_anchor

UNC = "//attacker/share/x.png"


@pytest.fixture
def resolved(monkeypatch):
    """Every path Path.resolve() is called on, so a test can show the UNC one
    never got there (on Windows, getting there is the leak)."""
    seen = []
    real = Path.resolve

    def spy(self, *args, **kwargs):
        seen.append(str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", spy)
    return seen


def _reached_resolve(seen):
    return [p for p in seen if p.startswith("//")]


class TestSameAnchor:
    root = PureWindowsPath(r"C:\New LIS\Pathology_LIS\backend\uploads")

    @pytest.mark.parametrize("key", [
        "//attacker/share/x.png",
        r"\\attacker\share\x.png",
        r"\\?\UNC\attacker\share\x.png",
        r"\\.\pipe\x",
        r"D:\x.png",
        "D:x.png",
    ])
    def test_a_key_on_another_drive_or_share_is_refused(self, key):
        assert not same_anchor(self.root / key, self.root)

    @pytest.mark.parametrize("key", [
        "gross_images/12/a.jpg",
        r"C:\New LIS\Pathology_LIS\backend\uploads\molecular\a.pdf",
        r"c:\new lis\pathology_lis\backend\uploads\molecular\a.pdf",
        "C:x.png",
        "../outside.txt",  # same drive: left to the containment check
    ])
    def test_a_key_on_the_roots_drive_is_left_to_the_containment_check(self, key):
        assert same_anchor(self.root / key, self.root)

    def test_an_upload_root_on_a_share_accepts_its_own_share(self):
        root = PureWindowsPath(r"\\fileserver\lis\uploads")
        assert same_anchor(root / r"\\FILESERVER\LIS\uploads\consults\a.pdf", root)
        assert not same_anchor(root / r"\\attacker\lis\x", root)


class TestStorageKeys:
    def test_resolve_refuses_a_unc_key_without_resolving_it(self, resolved):
        with pytest.raises(InvalidStorageKey):
            storage_paths.resolve(UNC)
        assert _reached_resolve(resolved) == []

    def test_public_assets_refuses_a_unc_path_unauthenticated(self, client, resolved):
        r = client.get(f"/public-assets/{UNC}")  # file_path "//attacker/…"

        assert r.status_code == 403
        assert _reached_resolve(resolved) == []

    def test_storage_refuses_a_unc_path(self, clinician_client, resolved):
        r = clinician_client.get(f"/storage/{UNC}")

        assert r.status_code == 403
        assert _reached_resolve(resolved) == []

    def test_an_absolute_path_inside_the_root_still_resolves(self, monkeypatch, tmp_path):
        from app.core import config

        monkeypatch.setattr(config.settings, "UPLOAD_ROOT", tmp_path)
        (tmp_path / "system").mkdir()
        (tmp_path / "system" / "logo.png").write_bytes(b"x")

        assert storage_paths.resolve(str(tmp_path / "system" / "logo.png")).is_file()


class TestStoredFiles:
    """resolve_stored_file reads an absolute path off a row (consult and
    out-lab PDFs, request files). The case PATCH let any account write those
    columns until 2026-11-01, so a UNC value may still be sitting in one."""

    @pytest.fixture
    def root(self, monkeypatch, tmp_path):
        from app.core import config

        monkeypatch.setattr(config.settings, "UPLOAD_ROOT", tmp_path)
        (tmp_path / "consults").mkdir()
        (tmp_path / "consults" / "x.pdf").write_bytes(b"%PDF")
        return tmp_path

    def test_a_unc_path_on_a_row_is_not_resolved(self, root, resolved):
        assert storage_paths.resolve_stored_file("//attacker/share/consults/missing.pdf") is None
        assert _reached_resolve(resolved) == []

    def test_a_unc_path_is_only_looked_up_under_the_root(self, root, resolved):
        found = storage_paths.resolve_stored_file("//attacker/share/consults/x.pdf")

        assert found == (root / "consults" / "x.pdf").resolve()
        assert _reached_resolve(resolved) == []

    def test_a_path_inside_the_root_still_resolves(self, root):
        found = storage_paths.resolve_stored_file(str(root / "consults" / "x.pdf"))

        assert found == (root / "consults" / "x.pdf").resolve()

    def test_a_path_under_an_earlier_root_is_found_under_this_one(self, root):
        found = storage_paths.resolve_stored_file("/srv/old-uploads/consults/x.pdf")

        assert found == (root / "consults" / "x.pdf").resolve()


class TestReportFetcher:
    def test_a_unc_file_url_is_refused_before_it_is_resolved(self, monkeypatch, resolved):
        # Windows' url2pathname turns file:////attacker/share/x.png into
        # \\attacker\share\x.png; POSIX's refuses it outright, which would
        # hide the check. Keep the path as Windows would.
        monkeypatch.setattr(pdf_service, "url2pathname", lambda path: path)

        with pytest.raises(ValueError):
            pdf_service._ReportURLFetcher().fetch(f"file://{UNC}")
        assert _reached_resolve(resolved) == []

    def test_a_font_still_loads(self):
        font = Path(pdf_service.FONT_DIR).resolve() / "Sarabun-Regular.ttf"
        fetched = pdf_service._ReportURLFetcher().fetch(font.as_uri())
        assert fetched is not None


class TestTemplateNames:
    def test_a_unc_template_name_is_refused(self, admin_client, resolved):
        r = admin_client.get(
            "/system-settings/report-templates/preview",
            params={"report_type": "surgical", "template_name": UNC},
        )

        assert r.status_code == 400
        assert _reached_resolve(resolved) == []

    def test_a_template_name_climbing_out_is_refused_before_it_is_resolved(self, admin_client, resolved):
        r = admin_client.get(
            "/system-settings/report-templates/preview",
            params={"report_type": "surgical", "template_name": "../../../.env"},
        )

        assert r.status_code == 400
        assert not [p for p in resolved if p.endswith(".env")]


class TestWsiPaths:
    def test_a_unc_slide_path_is_refused(self, monkeypatch, tmp_path, resolved):
        from app.crud import wsi_setting
        from app.routers import wsi_viewer

        monkeypatch.setattr(
            wsi_setting, "get_wsi_settings",
            lambda db: SimpleNamespace(wsi_root_path=str(tmp_path)),
        )

        with pytest.raises(HTTPException) as exc:
            wsi_viewer._open_slide(None, "//attacker/share/slide.svs")

        assert exc.value.status_code == 403
        assert _reached_resolve(resolved) == []

    def test_a_slide_under_the_configured_root_gets_past_the_check(self, monkeypatch, tmp_path):
        from app.crud import wsi_setting
        from app.routers import wsi_viewer

        monkeypatch.setattr(
            wsi_setting, "get_wsi_settings",
            lambda db: SimpleNamespace(wsi_root_path=str(tmp_path)),
        )

        with pytest.raises(HTTPException) as exc:
            wsi_viewer._open_slide(None, str(tmp_path / "missing.svs"))

        assert exc.value.status_code == 404  # past the path checks, file not there

    def test_a_slide_path_climbing_out_is_refused_before_it_is_resolved(self, monkeypatch, tmp_path, resolved):
        from app.crud import wsi_setting
        from app.routers import wsi_viewer

        root = tmp_path / "wsi"
        root.mkdir()
        monkeypatch.setattr(
            wsi_setting, "get_wsi_settings",
            lambda db: SimpleNamespace(wsi_root_path=str(root)),
        )

        with pytest.raises(HTTPException) as exc:
            wsi_viewer._open_slide(None, str(root / ".." / "elsewhere.svs"))

        assert exc.value.status_code == 403
        assert not [p for p in resolved if p.endswith("elsewhere.svs")]
