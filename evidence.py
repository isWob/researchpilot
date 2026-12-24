"""证据账本、声明支持关系和冲突检测。"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from .models import Claim, Evidence


class EvidenceLedger:
    def __init__(self, evidence: dict[str, Evidence] | None = None,
                 claims: dict[str, Claim] | None = None) -> None:
        self.evidence = evidence if evidence is not None else {}
        self.claims = claims if claims is not None else {}

    def add_evidence(self, item: Evidence) -> Evidence:
        """按 source/version 去重，避免同一来源重复占用上下文。"""
        for existing in self.evidence.values():
            if existing.source_id == item.source_id and existing.version == item.version:
                return existing
        self.evidence[item.id] = item
        return item

    def add_claim(self, claim: Claim) -> Claim:
        claim.evidence_ids = [eid for eid in claim.evidence_ids if eid in self.evidence]
        self.claims[claim.id] = claim
        return claim

    def merge(self, evidence: Iterable[Evidence], claims: Iterable[Claim]) -> None:
        for item in evidence:
            self.add_evidence(item)
        for claim in claims:
            self.add_claim(claim)
        self.refresh_statuses()

    def refresh_statuses(self) -> None:
        groups: dict[tuple[str, str], list[Claim]] = defaultdict(list)
        for claim in self.claims.values():
            groups[(claim.subject, claim.predicate)].append(claim)
        for group in groups.values():
            values = {claim.value for claim in group}
            status = "conflict" if len(values) > 1 else "supported"
            for claim in group:
                claim.status = status if claim.evidence_ids else "unsupported"

    def conflicts(self) -> list[dict[str, object]]:
        groups: dict[tuple[str, str], list[Claim]] = defaultdict(list)
        for claim in self.claims.values():
            groups[(claim.subject, claim.predicate)].append(claim)
        output = []
        for (subject, predicate), claims in sorted(groups.items()):
            if len({c.value for c in claims}) > 1:
                output.append({
                    "subject": subject, "predicate": predicate,
                    "claims": [{"id": c.id, "value": c.value,
                                 "evidence_ids": c.evidence_ids,
                                 "status": c.status} for c in claims],
                })
        return output

    def coverage(self) -> dict[str, float | int]:
        total = len(self.claims)
        supported = sum(bool(c.evidence_ids) for c in self.claims.values())
        return {
            "claims_total": total,
            "claims_with_evidence": supported,
            "evidence_coverage": round(supported / total, 4) if total else 1.0,
            "unsupported_claims": total - supported,
        }

    def best_claim(self, subject: str, predicate: str) -> Claim | None:
        candidates = [c for c in self.claims.values()
                      if c.subject == subject and c.predicate == predicate]
        if not candidates:
            return None
        return max(candidates, key=lambda c: max(
            (self.evidence[eid].trust for eid in c.evidence_ids if eid in self.evidence),
            default=0.0,
        ))
