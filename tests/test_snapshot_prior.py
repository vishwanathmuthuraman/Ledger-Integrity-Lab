import copy
import json
from pathlib import Path

import pytest

from ledger_integrity_lab.common import ContractError, digest
from ledger_integrity_lab.snapshot import reconcile_reimport, snapshot_manifest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def scenario():
    return json.loads((ROOT / "examples/normal-recurring.scenario.json").read_text())


def test_non_dict_prior_is_rejected(scenario):
    with pytest.raises(ContractError, match="not a snapshot manifest"):
        reconcile_reimport(None, scenario)


def test_prior_missing_field_is_contract_error(scenario):
    prior = snapshot_manifest(scenario)
    del prior["scope_digest"]
    with pytest.raises(ContractError, match="missing scope_digest"):
        reconcile_reimport(prior, scenario)


def test_prior_with_missing_component_is_rejected(scenario):
    prior = snapshot_manifest(scenario)
    del prior["components"]["evidence"]
    with pytest.raises(ContractError, match="malformed"):
        reconcile_reimport(prior, scenario)


def test_prior_with_malformed_row_is_rejected(scenario):
    prior = snapshot_manifest(scenario)
    prior["components"]["entries"].append({"key": ["x"]})
    with pytest.raises(ContractError, match="malformed"):
        reconcile_reimport(prior, scenario)


def test_tampered_prior_is_rejected(scenario):
    prior = snapshot_manifest(scenario)
    tampered = copy.deepcopy(prior)
    tampered["components"]["entries"] = []
    with pytest.raises(ContractError, match="does not match"):
        reconcile_reimport(tampered, scenario)


def _resign(manifest):
    body = {k: v for k, v in manifest.items() if k not in ("kind", "snapshot_id")}
    manifest["snapshot_id"] = digest(body)
    return manifest


@pytest.mark.parametrize(
    "change",
    [
        {"key": 5},
        {"key": [["a"]]},
        {"key": []},
        {"key": ["a", None, "b", "2026-04-11T00:00:00Z"]},
        {"key": ["a", "b", "c", "not a time"]},
        {"digest": 7},
        {"digest": "x"},
        {"digest": "z" * 64},
        {"available_at": "not a time"},
        {"available_at": 3},
        {"available_at": "9999-12-31T23:59:59-01:00"},
        {"unexpected": True},
    ],
)
def test_malformed_future_entry_is_rejected_even_with_recomputed_id(scenario, change):
    scenario["entries"][0]["available_at"] = "2026-04-11T00:00:00Z"
    prior = snapshot_manifest(scenario)
    prior["components"]["entries"][0].update(change)
    scenario["entries"] = []
    with pytest.raises(ContractError):
        reconcile_reimport(_resign(prior), scenario)


def test_duplicate_prior_row_is_rejected(scenario):
    prior = snapshot_manifest(scenario)
    rows = prior["components"]["entries"]
    rows.append(dict(rows[0]))
    with pytest.raises(ContractError):
        reconcile_reimport(_resign(prior), scenario)


def test_same_record_digest_cannot_move_availability(scenario):
    prior = snapshot_manifest(scenario)
    prior["components"]["entries"][0]["available_at"] = "2026-04-11T00:00:00Z"
    with pytest.raises(ContractError, match="digest"):
        reconcile_reimport(_resign(prior), scenario)


def test_removing_a_genuinely_future_entry_is_allowed(scenario):
    scenario["entries"][0]["available_at"] = "2026-04-11T00:00:00Z"
    prior = snapshot_manifest(scenario)
    scenario["entries"] = []
    assert reconcile_reimport(prior, scenario)["status"] == "new_snapshot"


def test_malformed_policy_digest_is_rejected(scenario):
    prior = snapshot_manifest(scenario)
    prior["policy_digest"] = ""
    with pytest.raises(ContractError, match="policy_digest"):
        reconcile_reimport(_resign(prior), scenario)


@pytest.mark.parametrize("field", ["available_at", "recorded_at"])
def test_builder_rejects_timestamps_that_cannot_be_replayed(scenario, field):
    scenario["entries"][0][field] = "invalid"
    with pytest.raises(ContractError):
        snapshot_manifest(scenario)


def test_resigned_bad_cutoff_or_scope_digest_is_contract_error(scenario):
    prior = snapshot_manifest(scenario)
    prior["observed_as_of"] = "yesterday"
    with pytest.raises(ContractError):
        reconcile_reimport(_resign(prior), scenario)
    prior = snapshot_manifest(scenario)
    prior["scope_digest"] = ["x"]
    with pytest.raises(ContractError, match="scope_digest"):
        reconcile_reimport(_resign(prior), scenario)


def test_non_canonical_prior_is_contract_error(scenario):
    prior = snapshot_manifest(scenario)
    prior["components"]["entries"].append(
        {"key": [float("nan")], "digest": "x", "available_at": "2026-04-10T00:00:00Z"}
    )
    with pytest.raises(ContractError, match="canonical"):
        reconcile_reimport(prior, scenario)


def test_untampered_prior_still_replays(scenario):
    prior = snapshot_manifest(scenario)
    assert reconcile_reimport(copy.deepcopy(prior), scenario)["status"] == "identical_replay"
