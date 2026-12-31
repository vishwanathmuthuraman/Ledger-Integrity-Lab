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


def test_resigned_row_with_bad_types_is_contract_error(scenario):
    for row in (
        {"key": 5, "digest": "x", "available_at": "2026-04-10T00:00:00Z"},
        {"key": [["a"]], "digest": "x", "available_at": "2026-04-10T00:00:00Z"},
        {"key": ["a"], "digest": 7, "available_at": "2026-04-10T00:00:00Z"},
        {"key": ["a"], "digest": "x", "available_at": "not a time"},
        {"key": ["a"], "digest": "x", "available_at": 3},
    ):
        prior = snapshot_manifest(scenario)
        prior["components"]["entries"].append(row)
        with pytest.raises(ContractError):
            reconcile_reimport(_resign(prior), scenario)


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
