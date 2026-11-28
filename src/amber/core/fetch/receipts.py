from collections.abc import Callable
from datetime import datetime
from hashlib import sha256
from typing import Literal, TypedDict, Unpack
from uuid import uuid4

from pydantic import BaseModel, ConfigDict


# TODO(SP1): Replace this stand-in with the locked L-4 model.
class FetchReceipt(BaseModel):
    model_config = ConfigDict(extra="allow")

    receipt_id: str
    url: str
    final_url: str
    http_status: int
    fetched_at: datetime
    content_hash: str
    warc_record_id: str | None
    provider: str
    terms_decision: Literal["allowed", "transient_only", "denied", "unknown"]
    liveness_checked_at: datetime | None


class ReceiptFields(TypedDict):
    url: str
    final_url: str
    http_status: int
    fetched_at: datetime
    content_hash: str
    warc_record_id: str | None
    provider: str
    terms_decision: Literal["allowed", "transient_only", "denied", "unknown"]
    liveness_checked_at: datetime | None


class ReceiptCheck(BaseModel):
    valid: bool
    detail: str = ""


def content_hash(body: bytes) -> str:
    return sha256(body).hexdigest()


# TODO(SP2): Replace the in-memory ledger with the injected receipt repository.
class ReceiptLedger:
    def __init__(self) -> None:
        self._rows: dict[str, FetchReceipt] = {}

    def write(self, **values: Unpack[ReceiptFields]) -> FetchReceipt:
        receipt = FetchReceipt(receipt_id=str(uuid4()), **values)
        self._rows[receipt.receipt_id] = receipt
        return receipt.model_copy()

    def get(self, receipt_id: str) -> FetchReceipt | None:
        receipt = self._rows.get(receipt_id)
        return receipt.model_copy() if receipt else None

    def check(
        self, receipt_id: str, read: Callable[[str], bytes | None] | None = None
    ) -> ReceiptCheck:
        receipt = self.get(receipt_id)
        if receipt is None:
            return ReceiptCheck(valid=False, detail="receipt missing from ledger")
        if receipt.warc_record_id is not None:
            body = read(receipt.warc_record_id) if read else None
            if body is None or content_hash(body) != receipt.content_hash:
                return ReceiptCheck(valid=False, detail="WARC content hash mismatch")
        return ReceiptCheck(valid=True)

    def mark_liveness(self, receipt_id: str, checked_at: datetime) -> FetchReceipt:
        receipt = self._rows[receipt_id]
        self._rows[receipt_id] = receipt.model_copy(update={"liveness_checked_at": checked_at})
        return self._rows[receipt_id].model_copy()
