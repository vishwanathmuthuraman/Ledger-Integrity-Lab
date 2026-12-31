"""Content-addressed input snapshot identity and reimport reconciliation.

Offline and in-memory only: nothing is persisted and no source system is contacted.
"""

import re

from .common import ContractError, digest, timestamp, unique, validate_shape

_KEYS = {
    "accounts": ("account_id", "mapping_version"),
    "periods": ("entity_id", "period_id", "calendar_version"),
    "evidence": ("evidence_id",),
    "entries": ("entity_id", "entry_id", "source_event_id", "recorded_at"),
}
_VERSIONED = ("accounts", "periods")
_SHA256 = re.compile("[0-9a-f]{64}")


def _index(records, kind):
    def key(record):
        return tuple(record[field] for field in _KEYS[kind])

    if kind != "entries":
        unique(records, key)
    result = {}
    for record in records:
        timestamp(record["available_at"])
        if kind == "entries":
            timestamp(record["recorded_at"])
        identity = (key(record), digest(record))
        result[identity] = {
            "key": list(identity[0]),
            "digest": identity[1],
            "available_at": record["available_at"],
        }
    return [result[k] for k in sorted(result)]


def snapshot_manifest(scenario):
    """Return a deterministic identity for one validated input; the input is not modified."""
    validate_shape(scenario, "scenario")
    timestamp(scenario["observed_as_of"])
    components = {kind: _index(scenario[kind], kind) for kind in _KEYS}
    body = {
        "organization_id": scenario["organization_id"],
        "engagement_id": scenario["engagement_id"],
        "observed_as_of": scenario["observed_as_of"],
        "scope_digest": digest(scenario["scope"]),
        "policy_digest": digest(scenario["policy"]),
        "components": components,
    }
    return {"kind": "input_snapshot_manifest", "snapshot_id": digest(body), **body}


def _check_prior(prior):
    if not isinstance(prior, dict) or prior.get("kind") != "input_snapshot_manifest":
        raise ContractError("prior value is not a snapshot manifest")
    fields = {"kind", "organization_id", "engagement_id", "observed_as_of"}
    fields.update({"scope_digest", "policy_digest", "components", "snapshot_id"})
    missing = sorted(fields - prior.keys())
    if missing:
        raise ContractError("prior manifest is missing " + ", ".join(missing))
    if prior.keys() != fields:
        raise ContractError("prior manifest has unexpected fields")
    for field in ("organization_id", "engagement_id"):
        if not isinstance(prior[field], str) or not prior[field]:
            raise ContractError("prior manifest " + field + " is malformed")
    for field in ("scope_digest", "policy_digest"):
        if not isinstance(prior[field], str) or not _SHA256.fullmatch(prior[field]):
            raise ContractError("prior manifest " + field + " is malformed")
    timestamp(prior["observed_as_of"])
    body = {k: v for k, v in prior.items() if k not in ("kind", "snapshot_id")}
    try:
        actual = digest(body)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ContractError("prior manifest is not canonical JSON") from exc
    components = prior["components"]
    if not isinstance(components, dict) or set(components) != set(_KEYS):
        raise ContractError("prior manifest components are malformed")
    for kind, rows in components.items():
        if not isinstance(rows, list):
            raise ContractError("prior manifest components are malformed")
        previous = None
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"key", "digest", "available_at"}:
                raise ContractError("prior manifest components are malformed")
            key = row["key"]
            if (
                not isinstance(key, list)
                or len(key) != len(_KEYS[kind])
                or not all(isinstance(part, str) and part for part in key)
                or not isinstance(row["digest"], str)
                or not _SHA256.fullmatch(row["digest"])
            ):
                raise ContractError("prior manifest components are malformed")
            if kind == "entries":
                timestamp(key[-1])
            timestamp(row["available_at"])
            identity = (key, row["digest"]) if kind == "entries" else key
            if previous is not None and identity <= previous:
                raise ContractError("prior manifest rows are duplicated or out of order")
            previous = identity
    if actual != prior["snapshot_id"]:
        raise ContractError("prior manifest id does not match its content")


def reconcile_reimport(prior, scenario):
    """Classify a reimport against a prior manifest; refuse silent rewrites of known inputs.

    Returns ``identical_replay`` for the same content or ``new_snapshot`` for a compatible
    later import. Raises ContractError when identity, scope, cutoff or history conflicts.
    """
    _check_prior(prior)
    current = snapshot_manifest(scenario)
    if (current["organization_id"], current["engagement_id"]) != (
        prior["organization_id"],
        prior["engagement_id"],
    ):
        raise ContractError("reimport organization or engagement mismatch")
    if current["snapshot_id"] == prior["snapshot_id"]:
        return {"status": "identical_replay", "snapshot_id": current["snapshot_id"]}
    if current["scope_digest"] != prior["scope_digest"]:
        raise ContractError("reimport changes authorized scope")
    prior_cutoff = timestamp(prior["observed_as_of"])
    if timestamp(current["observed_as_of"]) < prior_cutoff:
        raise ContractError("reimport moves knowledge cutoff backwards")
    for kind in _KEYS:
        now = {r["digest"]: r for r in current["components"][kind]}
        now_keys = {tuple(r["key"]) for r in current["components"][kind]}
        for row in prior["components"][kind]:
            if row["digest"] in now:
                if now[row["digest"]] != row:
                    raise ContractError("prior manifest row conflicts with the same record digest")
                continue
            if kind in _VERSIONED and tuple(row["key"]) in now_keys:
                raise ContractError("versioned " + kind + " content changed under the same version")
            if timestamp(row["available_at"]) <= prior_cutoff:
                raise ContractError("previously visible " + kind + " record changed or removed")
    return {
        "status": "new_snapshot",
        "snapshot_id": current["snapshot_id"],
        "supersedes_snapshot_id": prior["snapshot_id"],
    }
