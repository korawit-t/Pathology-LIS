from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.db.database import Base
from app.utils.time import local_now


class HisInboxFile(Base):
    """One order file the HIS dropped in HIS_FILE_DIR (HIS_TYPE=file), and
    what the LIS made of it.

    Records which version of each file was read (size + mtime, then a hash),
    so a file is parsed again only when the HIS overwrites it. Holds no
    patient data: that is in HisInboxOrder. Deleted with its orders once the
    file is older than HIS_FILE_RETENTION_DAYS; the scanner never reads a
    file that old, so the deletion cannot bring it back.
    """

    __tablename__ = "his_inbox_files"

    id = Column(Integer, primary_key=True)
    filename = Column(String, nullable=False, unique=True)

    # Version of the file last read, as the folder reports it.
    size = Column(BigInteger, nullable=False)
    mtime_ns = Column(BigInteger, nullable=False)
    content_sha256 = Column(String(64), nullable=True)

    # When the HIS wrote the first version of this file. The HIS sends no
    # order date, so this stands in for it, and keeps standing in after the
    # HIS overwrites the file with a correction.
    first_mtime = Column(DateTime, nullable=False, index=True)
    first_seen_at = Column(DateTime, nullable=False, default=local_now)
    last_read_at = Column(DateTime, nullable=False, default=local_now)

    status = Column(String(20), nullable=False, default="ok")  # ok | partial | error
    error_message = Column(Text, nullable=True)
    # Which version of backend/data/his_file_parser.py read it: a file the
    # parser rejected is read again once the hospital fixes the parser.
    parser_version = Column(String(64), nullable=True)

    orders = relationship(
        "HisInboxOrder",
        back_populates="file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class HisInboxOrder(Base):
    """One order line from a HIS file, waiting to be picked on the HIS button
    of case registration. Columns are HisPatientResult's (app/schemas/his.py),
    less age, which is worked out from birthday when searched."""

    __tablename__ = "his_inbox_orders"

    id = Column(Integer, primary_key=True)
    file_id = Column(
        Integer, ForeignKey("his_inbox_files.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no = Column(Integer, nullable=False)

    order_date = Column(DateTime, nullable=False, index=True)
    lab_order_number = Column(String, nullable=True, index=True)
    hn = Column(String, nullable=True, index=True)
    an = Column(String, nullable=True)
    vn = Column(String, nullable=True)
    pname = Column(String, nullable=True)
    fname = Column(String, nullable=True)
    lname = Column(String, nullable=True)
    gender = Column(String, nullable=True)
    gender_code = Column(Integer, nullable=True)
    birthday = Column(String, nullable=True)
    cid = Column(String, nullable=True)
    nationality = Column(String, nullable=True)
    doctor = Column(String, nullable=True)
    department = Column(String, nullable=True)
    ward = Column(String, nullable=True)
    form_name = Column(String, nullable=True)
    pttype = Column(String, nullable=True)

    created_at = Column(DateTime, nullable=False, default=local_now)

    file = relationship("HisInboxFile", back_populates="orders")
