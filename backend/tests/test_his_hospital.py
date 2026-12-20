"""The HIS belongs to one hospital (app/services/his_hospital.py): an HN is only
looked up there for that hospital's own patients, and nothing is guessed when
the LIS serves several hospitals and HIS_HOSPITAL_ID isn't set."""

import asyncio
import logging
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.his_adapters as his_adapters
import app.scheduled_notifications.worker as worker
from app.crud.notification_channel import create_channel
from app.crud.surgical_block_stain import create_outlab_run, get_outlab_runs, get_unkeyed_outlab_by_hn
from app.schemas.notification_channel import NotificationChannelCreate
from app.schemas.surgical_block_stain import OutlabRunCreate
from app.services import his_hospital
from app.services.his_hospital import get_his_hospital_id, is_his_patient

from tests.factories import (
    make_anatomical_pathology_test,
    make_block,
    make_block_stain,
    make_hospital,
    make_patient,
    make_signable_case,
)


@pytest.fixture
def two_hospitals(db):
    return make_hospital(db), make_hospital(db)


def _set(monkeypatch, value):
    monkeypatch.setattr(his_adapters, "HIS_HOSPITAL_ID", str(value))


def _outlab_case(db, user_id, hospital, hn, patient_name):
    """A case with one slide away at an outside lab, its charge not keyed yet."""
    case, specimen = make_signable_case(
        db, registrar_id=user_id, hospital=hospital, patient=make_patient(db, patient_name)
    )
    case.hn = hn
    if hospital is None:
        case.hospital_id = None
    db.commit()
    test = make_anatomical_pathology_test(
        db, category="IHC", name=f"IHC-{uuid.uuid4().hex[:6]}", is_external=True
    )
    stain = make_block_stain(db, make_block(db, specimen.id).id, test.id)
    create_outlab_run(db, OutlabRunCreate(destination_lab="Lab", stain_ids=[stain.id]), user_id)
    return case


def _mine(pending, hn):
    return {key: info for key, info in pending.items() if info["hn"] == hn}


class TestWhichHospital:
    def test_the_configured_one(self, db, two_hospitals, monkeypatch):
        _, second = two_hospitals
        _set(monkeypatch, second.id)
        assert get_his_hospital_id(db) == second.id

    @pytest.mark.parametrize("value", ["", "0", "999999999", "abc", "-1", "1.0", "๑", "99999999999999999999"])
    def test_unset_or_wrong_is_unknown_not_a_guess(self, db, two_hospitals, monkeypatch, value):
        _set(monkeypatch, value)
        assert get_his_hospital_id(db) is None

    def test_a_single_hospital_needs_no_setting(self, monkeypatch):
        _set(monkeypatch, "")
        db = MagicMock()
        db.query.return_value.order_by.return_value.limit.return_value = [(7,)]
        assert get_his_hospital_id(db) == 7

    def test_only_its_own_patients_are_looked_up(self, db, two_hospitals, monkeypatch):
        first, second = two_hospitals
        _set(monkeypatch, first.id)
        assert is_his_patient(db, first.id) is True
        assert is_his_patient(db, second.id) is False
        # No hospital on the case and more than one it could be from
        assert is_his_patient(db, None) is False

    def test_nobody_is_when_the_hospital_is_unknown(self, db, two_hospitals, monkeypatch):
        _set(monkeypatch, "")
        assert not any(is_his_patient(db, h.id) for h in two_hospitals)


class TestStartupWarning:
    def _run(self, db, monkeypatch, caplog, configured=True):
        adapter = MagicMock()
        adapter.is_configured.return_value = configured
        monkeypatch.setattr(his_adapters, "get_his_adapter_or_none", lambda: adapter)
        with caplog.at_level(logging.WARNING, logger=his_hospital.__name__):
            his_hospital.warn_if_his_hospital_unknown(db)
        return [r for r in caplog.records if "HIS_HOSPITAL_ID" in r.getMessage()]

    def test_says_so_when_it_has_to_be_set(self, db, two_hospitals, monkeypatch, caplog):
        _set(monkeypatch, "")
        assert len(self._run(db, monkeypatch, caplog)) == 1

    def test_quiet_when_it_is_set(self, db, two_hospitals, monkeypatch, caplog):
        _set(monkeypatch, two_hospitals[0].id)
        assert self._run(db, monkeypatch, caplog) == []

    def test_quiet_without_a_his(self, db, two_hospitals, monkeypatch, caplog):
        _set(monkeypatch, "")
        assert self._run(db, monkeypatch, caplog, configured=False) == []


def test_his_info_names_the_hospital(db, pathologist_client, two_hospitals, monkeypatch):
    adapter = MagicMock(display_name="HOSxP", supported_features=frozenset())
    adapter.is_configured.return_value = True
    monkeypatch.setattr("app.routers.his.get_his_adapter_or_none", lambda: adapter)
    _set(monkeypatch, two_hospitals[1].id)

    assert pathologist_client.get("/his/info").json()["hospital_id"] == two_hospitals[1].id


class TestMalignancyAlert:
    """The ward and the appointments in the alert are found by HN alone."""

    def _alert(self, db, client, case):
        channel = create_channel(
            db, NotificationChannelCreate(platform="line", name="Ch", credentials={"token": "x"})
        )
        with patch(
            "app.routers.critical_notification_log.broadcast_to_channels", new_callable=AsyncMock
        ) as broadcast, patch(
            "app.routers.critical_notification_log.build_his_patient_context",
            return_value=("\nWard 7", ""),
        ) as lookup:
            r = client.post("/critical-notification-logs", json={
                "case_id": case.id,
                "case_type": "SURGICAL",
                "notification_type": "malignancy",
                "notified_at": "2026-01-15T10:00:00",
                "channel_ids": [channel.id],
            })
        assert r.status_code == 201, r.text
        return lookup, broadcast.call_args.kwargs["data"]

    def test_another_hospitals_patient_is_not_looked_up(
        self, db, admin_user, pathologist_client, two_hospitals, monkeypatch
    ):
        his, other = two_hospitals
        _set(monkeypatch, his.id)
        case, _ = make_signable_case(db, registrar_id=admin_user[0].id, hospital=other)

        lookup, data = self._alert(db, pathologist_client, case)

        lookup.assert_not_called()
        assert "Ward 7" not in str(data)

    def test_its_own_patient_is(self, db, admin_user, pathologist_client, two_hospitals, monkeypatch):
        his, _ = two_hospitals
        _set(monkeypatch, his.id)
        case, _ = make_signable_case(db, registrar_id=admin_user[0].id, hospital=his)

        lookup, data = self._alert(db, pathologist_client, case)

        lookup.assert_called_once()
        assert "Ward 7" in str(data)


class TestPendingOutlabByHn:
    def test_same_hn_at_two_hospitals_stays_two_patients(self, db, admin_user, two_hospitals, monkeypatch):
        _set(monkeypatch, "")
        user, _ = admin_user
        hn = uuid.uuid4().hex[:9]
        first = _outlab_case(db, user.id, two_hospitals[0], hn, "Somchai")
        second = _outlab_case(db, user.id, two_hospitals[1], hn, "Malee")

        mine = _mine(get_unkeyed_outlab_by_hn(db), hn)

        assert set(mine) == {hn, f"{hn}#{two_hospitals[1].id}"}
        by_name = {i["patient_name"]: (i["hospital_name"], [x["accession_no"] for x in i["items"]]) for i in mine.values()}
        assert by_name == {
            "Somchai": (two_hospitals[0].name, [first.accession_no]),
            "Malee": (two_hospitals[1].name, [second.accession_no]),
        }

    def test_only_the_his_hospitals_cases_when_it_is_known(self, db, admin_user, two_hospitals, monkeypatch):
        user, _ = admin_user
        his, other = two_hospitals
        _set(monkeypatch, his.id)
        hn = uuid.uuid4().hex[:9]
        _outlab_case(db, user.id, other, hn, "Malee")
        case = _outlab_case(db, user.id, his, hn, "Somchai")

        mine = _mine(get_unkeyed_outlab_by_hn(db), hn)

        assert list(mine) == [hn]
        assert [i["accession_no"] for i in mine[hn]["items"]] == [case.accession_no]

    def test_two_names_on_one_hn_are_both_shown(self, db, admin_user, two_hospitals, monkeypatch):
        _set(monkeypatch, "")
        user, _ = admin_user
        hn = uuid.uuid4().hex[:9]
        _outlab_case(db, user.id, two_hospitals[0], hn, "Somchai")
        _outlab_case(db, user.id, two_hospitals[0], hn, "Malee")
        _outlab_case(db, user.id, two_hospitals[0], hn, "Malee")

        mine = _mine(get_unkeyed_outlab_by_hn(db), hn)

        assert mine[hn]["patient_name"] == "Somchai / Malee"
        assert len(mine[hn]["items"]) == 3

    def test_run_list_says_whose_hn_it_is(self, db, admin_user, two_hospitals):
        user, _ = admin_user
        case = _outlab_case(db, user.id, two_hospitals[1], uuid.uuid4().hex[:9], "Malee")

        rows = [d for run in get_outlab_runs(db) for d in (run["details"] if isinstance(run, dict) else run.details)]
        detail = next(d for d in rows if d["accession_no"] == case.accession_no)

        assert detail["hospital_id"] == two_hospitals[1].id

    def test_reminder_matches_the_visit_by_hn_and_reminds_once_per_patient(self, monkeypatch):
        """The second hospital's key carries the hospital; the HIS only knows HNs."""
        item = {"accession_no": "S26-00001", "block_code": "A1", "stain_name": "ER"}
        entry = {"hn": "123", "patient_name": "Somchai", "hospital_name": "A", "items": [item]}
        pending = {"123": entry, "123#2": {**entry, "patient_name": "Malee"}, "456": {**entry, "hn": "456"}}
        asked, added = [], []
        monkeypatch.setattr(worker, "_load_unkeyed_outlab_by_hn", lambda: pending)
        monkeypatch.setattr(worker, "_load_visiting_hns", lambda hns: asked.append(hns) or {"123"})
        session = MagicMock()
        session.query.return_value.filter.return_value.first.return_value = None
        session.add.side_effect = added.append
        monkeypatch.setattr(worker, "SessionLocal", lambda: session)
        sent = AsyncMock()
        monkeypatch.setattr(worker, "broadcast_to_channels", sent)

        asyncio.run(worker._check_outlab_pending_visit_today(MagicMock(id=1, message_template=None), []))

        assert asked == [["123", "456"]]
        assert [c.args[2]["name"] for c in sent.call_args_list] == ["Somchai", "Malee"]
        assert [c.args[2]["hn"] for c in sent.call_args_list] == ["123", "123"]
        assert [s.target_key.rsplit(":", 1)[0] for s in added] == ["123", "123#2"]
