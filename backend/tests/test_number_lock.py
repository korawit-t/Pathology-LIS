"""Two people registering at the same moment each get their own number. Before
app/utils/number_lock.py all but one failed on the unique constraint (500)."""

import threading

import pytest
from sqlalchemy.orm import sessionmaker

from app.crud.gyne_cyto_case import _get_next_gyne_accession_no
from app.crud.molecular_case import _get_next_molecular_accession_no
from app.crud.nongyne_cyto_case import _get_next_nongyne_accession_no
from app.crud.surgical_case import _get_next_accession_no
from app.models.gyne_cyto_case import GyneCytologyCase
from app.models.molecular_case import MolecularCase
from app.models.nongyne_cyto_case import NongyneCytologyCase
from app.models.surgical_case import SurgicalCase
from app.utils.time import local_now

from tests.conftest import _engine
from tests.factories import (
    clear_system_settings,
    make_anatomical_pathology_test,
    make_hospital,
    make_patient,
    make_system_setting,
)

AT_ONCE = 5
_Session = sessionmaker(bind=_engine, autoflush=False)


@pytest.fixture
def own_series(db):
    """Letters no factory uses: those number cases "S26-<hex>", which no
    running number can follow."""
    make_system_setting(
        db,
        surgical_accession_prefix="XS",
        gyne_accession_prefix="XC",
        nongyne_accession_prefix="XN",
        molecular_accession_prefix="XM",
    )
    yield
    clear_system_settings(db)


@pytest.mark.parametrize("next_no, model", [
    (_get_next_accession_no, SurgicalCase),
    (_get_next_gyne_accession_no, GyneCytologyCase),
    (_get_next_nongyne_accession_no, NongyneCytologyCase),
    (_get_next_molecular_accession_no, MolecularCase),
], ids=["surgical", "gyne", "nongyne", "molecular"])
def test_simultaneous_registrations_get_consecutive_numbers(db, admin_user, own_series, next_no, model):
    fields = dict(
        patient_id=make_patient(db).id, registrar_id=admin_user[0].id, registered_at=local_now()
    )
    if model is MolecularCase:
        fields["ap_test_id"] = make_anatomical_pathology_test(db, category="Molecular").id
    else:
        fields["hospital_id"] = make_hospital(db).id

    start = threading.Barrier(AT_ONCE)
    issued, errors = [], []

    def register():
        session = _Session()
        try:
            start.wait(timeout=10)
            number = next_no(session)
            session.add(model(accession_no=number, **fields))
            session.commit()
            issued.append(number)
        except Exception as exc:  # reported below, with the number of failures
            errors.append(repr(exc))
        finally:
            session.close()

    threads = [threading.Thread(target=register) for _ in range(AT_ONCE)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == []
    runs = sorted(int(n.split("-")[1]) for n in issued)
    assert runs == list(range(runs[0], runs[0] + AT_ONCE))
