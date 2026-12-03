"""Research evidence archive: reproducible provenance per report.

Every archived record carries the strategy (scoring) version, the
config version below, the market snapshot id, the research as-of
moment and a sha256 over the canonical JSON of the evidence
payload. Reopening an old report therefore shows exactly which
quotes, rules and evidence produced it, and any later tampering /
drift changes the hash. Bump CONFIG_VERSION whenever scoring
weights, thresholds or evidence rules change in a way that alters
outputs without a SCORING_VERSION bump.
"""
import hashlib
import json

CONFIG_VERSION = "guanlan-config-v1-20261203"


def evidence_hash(payload):
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def archive(kind, payload, symbol="", research_as_of="unknown",
            snapshot_id="unknown", score_version="unknown",
            config_version=CONFIG_VERSION):
    """Persist one evidence record; returns its provenance dict."""
    from .. import database
    digest = evidence_hash(payload)
    archive_id = database.save_evidence_archive(
        kind=kind, symbol=symbol or "",
        research_as_of=str(research_as_of or "unknown"),
        snapshot_id=str(snapshot_id or "unknown"),
        score_version=str(score_version or "unknown"),
        config_version=str(config_version or "unknown"),
        evidence_hash=digest, payload=payload)
    return {"archive_id": archive_id, "evidence_hash": digest,
            "score_version": str(score_version or "unknown"),
            "config_version": str(config_version or "unknown"),
            "snapshot_id": str(snapshot_id or "unknown"),
            "research_as_of": str(research_as_of or "unknown")}
