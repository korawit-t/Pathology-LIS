"""When a co-signer may still record their signature (surgical, gyne, non-gyne)."""
from fastapi import HTTPException


def assert_can_cosign(report, signer) -> None:
    """Refuse a signature on a cancelled report, and a second one on a published
    report: that would rewrite the opinion and signing time of a released result.

    A first signature after publication is normal (the co-sign worklist lists
    those), and until release a co-signer may still change their opinion.
    """
    status = getattr(report.status, "value", report.status)
    if status == "cancelled":
        raise HTTPException(status_code=409, detail="This report has been cancelled.")
    if status == "published" and signer.signed_at is not None:
        raise HTTPException(
            status_code=409,
            detail="You have already signed this report and it has been published.",
        )
