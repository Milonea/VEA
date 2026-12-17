"""R7 (AMO-11): offline license activation and re-verification."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from _r7_helpers import (  # noqa: F401  (pytest fixtures)
    OTHER_SEED,
    PRODUCTION_KEY_ID,
    PRODUCTION_SEED,
    SANDBOX_KEY_ID,
    SANDBOX_SEED,
    T0,
    clock,
    issue,
    keyring,
    machine,
    offline,
    release_build,
    write,
)
from vea import distribution_build, ed25519, licensing
from vea.cli import main

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCHEMA = REPOSITORY_ROOT / "contracts" / "schemas" / "vea-license-v1.schema.json"
EXAMPLE = REPOSITORY_ROOT / "contracts" / "examples" / "vea-license-v1.json"

# RFC 8032 §7.1 TEST 1 and TEST 2: (seed, public, message, signature) as hex.
RFC8032_VECTORS = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
]


# ---------------------------------------------------------------------------
# Ed25519


@pytest.mark.parametrize("vector", RFC8032_VECTORS)
def test_ed25519_matches_rfc8032_vectors(vector):
    seed_hex, public_hex, message_hex, signature_hex = vector
    seed, message = bytes.fromhex(seed_hex), bytes.fromhex(message_hex)
    assert ed25519.public_key(seed).hex() == public_hex
    assert ed25519.sign(seed, message).hex() == signature_hex
    assert ed25519.verify(bytes.fromhex(public_hex), message, bytes.fromhex(signature_hex))


def test_ed25519_rejects_changed_message_signature_and_bad_lengths():
    seed_hex, public_hex, message_hex, signature_hex = RFC8032_VECTORS[1]
    public, signature = bytes.fromhex(public_hex), bytes.fromhex(signature_hex)
    assert not ed25519.verify(public, b"\x73", signature)
    flipped = bytearray(signature)
    flipped[5] ^= 1
    assert not ed25519.verify(public, bytes.fromhex(message_hex), bytes(flipped))
    assert not ed25519.verify(public[:31], b"\x72", signature)
    assert not ed25519.verify(public, b"\x72", signature[:63])
    # s >= L is rejected (malleability)
    high_s = signature[:32] + (2**253).to_bytes(32, "little")
    assert not ed25519.verify(public, b"\x72", high_s)


# ---------------------------------------------------------------------------
# document verification


def _verify(document, **kwargs):
    kwargs.setdefault("keyring", keyring())
    kwargs.setdefault("now", T0 + timedelta(hours=1))
    return licensing.verify_document(licensing.parse_document(json.dumps(document).encode()), **kwargs)


def test_trial_and_standard_licenses_verify():
    assert _verify(issue())["edition"] == "trial"
    assert _verify(issue(edition="standard", max_version="1.0"))["expires_at"] is None


@pytest.mark.parametrize(
    "mutate, code",
    [
        (lambda d: d["payload"].update(expires_at="2099-01-01T00:00:00Z"), "LICENSE_SIGNATURE_INVALID"),
        (lambda d: d["payload"].update(edition="standard", expires_at=None), "LICENSE_SIGNATURE_INVALID"),
        (lambda d: d["signature"].update(key_id="unknown-key"), "LICENSE_UNTRUSTED_KEY"),
        (lambda d: d["signature"].update(value="!!"), "LICENSE_SIGNATURE_INVALID"),
        (lambda d: d["payload"].update(features=["x"]), "LICENSE_FILE_INVALID"),
        (lambda d: d.update(extra=True), "LICENSE_FILE_INVALID"),
        (lambda d: d["payload"].pop("expires_at"), "LICENSE_FILE_INVALID"),
        (lambda d: d["payload"].update(expires_at=None), "LICENSE_FILE_INVALID"),  # trial without expiry
        (lambda d: d["payload"].update(issued_at="2026-12-01 09:00"), "LICENSE_FILE_INVALID"),
        (lambda d: d["signature"].update(algorithm="RSA"), "LICENSE_FILE_INVALID"),
        (lambda d: d.update(schema="vea-license-v2"), "LICENSE_FILE_INVALID"),
    ],
)
def test_changed_or_malformed_licenses_are_rejected_with_codes(mutate, code):
    document = issue()
    mutate(document)
    with pytest.raises(licensing.LicenseError) as error:
        _verify(document)
    assert error.value.code == code


def test_signature_from_another_seller_is_rejected():
    forged = issue(seed_bytes=OTHER_SEED, key_id=PRODUCTION_KEY_ID)
    with pytest.raises(licensing.LicenseError) as error:
        _verify(forged)
    assert error.value.code == "LICENSE_SIGNATURE_INVALID"


def test_sandbox_license_needs_sandbox_key_and_production_key_cannot_vouch_for_sandbox():
    assert _verify(issue(environment="sandbox"))["environment"] == "sandbox"
    mixed = issue(environment="sandbox", seed_bytes=PRODUCTION_SEED, key_id=PRODUCTION_KEY_ID)
    with pytest.raises(licensing.LicenseError) as error:
        _verify(mixed)
    assert error.value.code == "LICENSE_UNTRUSTED_KEY"


@pytest.mark.parametrize(
    "document, now, version, code",
    [
        (issue(product="other"), T0, "0.1.0", "LICENSE_PRODUCT_MISMATCH"),
        (issue(not_before=T0 + timedelta(days=2)), T0, "0.1.0", "LICENSE_NOT_YET_VALID"),
        (issue(days=14), T0 + timedelta(days=14), "0.1.0", "LICENSE_EXPIRED"),
        (issue(edition="standard", max_version="0.1"), T0, "0.2.0", "LICENSE_VERSION_NOT_COVERED"),
        (issue(machine="0" * 32), T0, "0.1.0", "LICENSE_MACHINE_MISMATCH"),
    ],
)
def test_validity_window_version_and_machine_are_enforced(machine, document, now, version, code):
    with pytest.raises(licensing.LicenseError) as error:
        _verify(document, now=now, version=version)
    assert error.value.code == code


def test_clock_skew_and_last_valid_moment():
    assert _verify(issue(not_before=T0 + timedelta(minutes=4)), now=T0)
    assert _verify(issue(days=14), now=T0 + timedelta(days=14) - timedelta(seconds=1))
    assert _verify(issue(edition="standard", max_version="0.1.0"), version="0.1.0")
    assert _verify(issue(edition="standard", max_version="1"), version="1.0.0")


# ---------------------------------------------------------------------------
# activation and offline re-verification


def _installation(home):
    return json.loads((home / licensing.INSTALLATION_FILE).read_text(encoding="utf-8"))


def test_activation_then_offline_recheck_uses_local_files_only(tmp_path, machine, offline):
    home = tmp_path / "home"
    path = write(tmp_path / "trial.json", issue())
    status = licensing.activate(path, home=home, keyring=keyring(), now=T0)
    assert (status.valid, status.edition, status.days_remaining) == (True, "trial", 14)
    record = _installation(home)["activation"]
    assert record["license_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    # the record stores only a salted hash of the machine identity
    assert "test-machine-A" not in json.dumps(record)
    path.unlink()  # the original e-mail attachment is not needed after activation
    later = licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=3))
    assert later.valid and later.days_remaining == 11
    record = _installation(home)["activation"]
    assert record["last_verified_at"] == "2026-12-04T09:00:00Z"


def test_missing_license_and_activation_record_problems(tmp_path, machine):
    home = tmp_path / "home"
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0).code == "LICENSE_MISSING"
    licensing.activate(write(tmp_path / "l.json", issue()), home=home, keyring=keyring(), now=T0)

    path = home / licensing.INSTALLATION_FILE
    original = path.read_text(encoding="utf-8")
    installation = json.loads(original)
    installation["activation"]["last_verified_at"] = "2030-01-01T00:00:00Z"  # edited without fixing the hash
    path.write_text(json.dumps(installation), encoding="utf-8")
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0).code == "LICENSE_ACTIVATION_TAMPERED"
    path.write_text("{not json", encoding="utf-8")
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0).code == "LICENSE_ACTIVATION_TAMPERED"
    installation = json.loads(original)
    del installation["activation"]
    path.write_text(json.dumps(installation), encoding="utf-8")
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0).code == "LICENSE_ACTIVATION_TAMPERED"
    path.write_text(original, encoding="utf-8")
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0).valid

    # Swapping in another validly signed license still breaks the record link.
    installation = json.loads(original)
    installation["license"] = json.dumps(issue(license_id="trial-9999"))
    path.write_text(json.dumps(installation), encoding="utf-8")
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0).code == "LICENSE_ACTIVATION_TAMPERED"


def test_copied_license_folder_fails_on_another_machine(tmp_path, machine):
    home = tmp_path / "home"
    licensing.activate(write(tmp_path / "l.json", issue(edition="standard")), home=home, keyring=keyring(), now=T0)
    machine["id"] = "test-machine-B"
    status = licensing.check_installed(home=home, keyring=keyring(), now=T0)
    assert status.code == "LICENSE_MACHINE_MISMATCH"


def test_machine_bound_purchase_activates_only_on_that_machine(tmp_path, machine):
    code_a = licensing.machine_code()
    assert len(code_a) == 32 and "test-machine-A" not in code_a
    document = issue(edition="standard", machine=code_a)
    assert licensing.activate(write(tmp_path / "p.json", document), home=tmp_path / "a", keyring=keyring(), now=T0).valid
    machine["id"] = "test-machine-B"
    with pytest.raises(licensing.LicenseError) as error:
        licensing.activate(tmp_path / "p.json", home=tmp_path / "b", keyring=keyring(), now=T0)
    assert error.value.code == "LICENSE_MACHINE_MISMATCH"


def test_clock_rollback_beyond_tolerance_is_refused(tmp_path, machine):
    home = tmp_path / "home"
    licensing.activate(write(tmp_path / "l.json", issue()), home=home, keyring=keyring(), now=T0)
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=10)).valid
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=9, hours=1)).valid
    status = licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=2))
    assert status.code == "LICENSE_CLOCK_ROLLBACK"


def test_expired_trial_upgrade_to_purchase_and_no_downgrade(tmp_path, machine):
    home = tmp_path / "home"
    trial = write(tmp_path / "trial.json", issue())
    licensing.activate(trial, home=home, keyring=keyring(), now=T0)
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=15)).code == "LICENSE_EXPIRED"
    with pytest.raises(licensing.LicenseError) as error:
        licensing.activate(trial, home=home, keyring=keyring(), now=T0 + timedelta(days=15))
    assert error.value.code == "LICENSE_EXPIRED"
    purchased = write(tmp_path / "standard.json", issue(edition="standard", license_id="standard-0001", issued_at=T0 + timedelta(days=15)))
    status = licensing.activate(purchased, home=home, keyring=keyring(), now=T0 + timedelta(days=15))
    assert (status.edition, status.expires_at) == ("standard", None)
    second_trial = write(tmp_path / "trial2.json", issue(license_id="trial-0002", issued_at=T0 + timedelta(days=16)))
    with pytest.raises(licensing.LicenseError) as error:
        licensing.activate(second_trial, home=home, keyring=keyring(), now=T0 + timedelta(days=16))
    assert error.value.code == "LICENSE_DOWNGRADE_REFUSED"
    # re-activating the same purchased file is idempotent
    assert licensing.activate(purchased, home=home, keyring=keyring(), now=T0 + timedelta(days=17)).valid


def test_failed_activation_keeps_the_installed_license(tmp_path, machine):
    home = tmp_path / "home"
    licensing.activate(write(tmp_path / "ok.json", issue(edition="standard")), home=home, keyring=keyring(), now=T0)
    before = {path.name: path.read_bytes() for path in home.iterdir()}
    broken = issue(edition="standard", license_id="standard-0002")
    broken["payload"]["license_id"] = "standard-0003"
    with pytest.raises(licensing.LicenseError):
        licensing.activate(write(tmp_path / "bad.json", broken), home=home, keyring=keyring(), now=T0)
    assert {path.name: path.read_bytes() for path in home.iterdir()} == before


def test_write_failure_during_renewal_keeps_the_purchased_installation_valid(tmp_path, machine, monkeypatch, offline):
    """Review HOLD 3: the new license text and record switch together or not at all."""
    home = tmp_path / "home"
    licensing.activate(write(tmp_path / "old.json", issue(edition="standard", max_version="0.9")), home=home, keyring=keyring(), now=T0)
    before = {path.name: path.read_bytes() for path in home.iterdir()}
    renewal = write(tmp_path / "new.json", issue(edition="standard", license_id="standard-0002", max_version="1.9"))
    real_write = licensing.atomic_write_bytes
    calls = []

    def failing_write(path, payload):
        calls.append(Path(path).name)
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(licensing, "atomic_write_bytes", failing_write)
    with pytest.raises(OSError):
        licensing.activate(renewal, home=home, keyring=keyring(), now=T0 + timedelta(days=1))
    assert calls == [licensing.INSTALLATION_FILE]  # a single write carries both parts
    assert {path.name: path.read_bytes() for path in home.iterdir()} == before
    monkeypatch.setattr(licensing, "atomic_write_bytes", real_write)
    status = licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=2))
    assert (status.valid, status.license_id) == (True, "standard-0001")
    # the renewal succeeds once the disk recovers, and both parts move together
    assert licensing.activate(renewal, home=home, keyring=keyring(), now=T0 + timedelta(days=3)).license_id == "standard-0002"
    installation = _installation(home)
    assert json.loads(installation["license"])["payload"]["license_id"] == installation["activation"]["license_id"] == "standard-0002"


def test_interrupted_rename_leaves_previous_installation(tmp_path, machine, monkeypatch):
    home = tmp_path / "home"
    licensing.activate(write(tmp_path / "old.json", issue(edition="standard")), home=home, keyring=keyring(), now=T0)
    before = (home / licensing.INSTALLATION_FILE).read_bytes()
    import vea.checkpoint as checkpoint_module

    def crash(_src, _dst):
        raise OSError("power loss before rename (simulated)")

    monkeypatch.setattr(checkpoint_module.os, "replace", crash)
    with pytest.raises(OSError):
        licensing.activate(write(tmp_path / "new.json", issue(edition="standard", license_id="standard-0002")), home=home, keyring=keyring(), now=T0)
    monkeypatch.undo()
    machine_id = "test-machine-A"
    monkeypatch.setattr(licensing, "_machine_identifier", lambda: machine_id)
    assert (home / licensing.INSTALLATION_FILE).read_bytes() == before
    assert sorted(path.name for path in home.iterdir()) == [licensing.INSTALLATION_LOCK_FILE, licensing.INSTALLATION_FILE]  # temp file cleaned up
    assert licensing.check_installed(home=home, keyring=keyring(), now=T0).license_id == "standard-0001"


# ---------------------------------------------------------------------------
# keyring policy


def test_sandbox_keyring_only_in_source_builds_and_only_sandbox_keys(tmp_path, monkeypatch):
    keyring_path = tmp_path / "keyring.json"
    keyring_path.write_text(json.dumps(licensing.keyring_document({SANDBOX_KEY_ID: ed25519.public_key(SANDBOX_SEED)})), encoding="utf-8")
    env = {licensing.SANDBOX_KEYRING_ENV: str(keyring_path)}
    monkeypatch.setattr(distribution_build, "TRUSTED_LICENSE_KEYS", {})
    monkeypatch.setattr(distribution_build, "ALLOW_SANDBOX_KEYRING", True)
    assert set(licensing.load_keyring(env)) == {SANDBOX_KEY_ID}
    monkeypatch.setattr(distribution_build, "ALLOW_SANDBOX_KEYRING", False)
    assert licensing.load_keyring(env) == {}

    monkeypatch.setattr(distribution_build, "ALLOW_SANDBOX_KEYRING", True)
    document = json.loads(keyring_path.read_text(encoding="utf-8"))
    document["keys"][0]["environment"] = "production"
    keyring_path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(licensing.LicenseError) as error:
        licensing.load_keyring(env)
    assert error.value.code == "LICENSE_UNTRUSTED_KEY"


def test_public_source_build_trusts_no_production_key_and_requires_no_license():
    assert distribution_build.BUILD_CHANNEL == "source"
    assert distribution_build.REQUIRE_LICENSE is False
    assert distribution_build.TRUSTED_LICENSE_KEYS == {}


# ---------------------------------------------------------------------------
# contract


def test_license_contract_example_and_issued_documents_match_schema():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    validator.validate(example)
    # The example is really signed (by a key derived from a public label, sandbox only).
    seed = hashlib.sha256(b"vea-contract-example-v1").digest()
    payload = licensing.canonical_bytes(example["payload"])
    assert ed25519.verify(ed25519.public_key(seed), payload, base64.b64decode(example["signature"]["value"]))
    for document in (issue(), issue(edition="standard", max_version="1.2", order_ref="sim-1", machine="a" * 32)):
        validator.validate(document)
        licensing.parse_document(json.dumps(document).encode())
    bad = copy.deepcopy(example)
    bad["payload"]["expires_at"] = None
    assert list(validator.iter_errors(bad))
    with pytest.raises(licensing.LicenseError):
        licensing.parse_document(json.dumps(bad).encode())


# ---------------------------------------------------------------------------
# CLI and license gate (release build)


def test_release_build_gates_processing_commands_but_not_self_service_commands(tmp_path, release_build, machine, clock, capsys):
    assert main(["report", str(tmp_path / "none")]) == 3
    err = capsys.readouterr().err
    assert "LICENSE_MISSING" in err and "vea license activate" in err
    for argv in (["recover", "--list"], ["license", "machine-code"], ["setup", "check", "--json"]):
        main(argv)
        assert "LICENSE_MISSING: " not in capsys.readouterr().err

    path = write(tmp_path / "standard.json", issue(edition="standard"))
    assert main(["license", "activate", str(path)]) == 0
    assert "standard" in capsys.readouterr().out
    # past the gate: the command itself now runs (and fails for its own reason)
    assert main(["report", str(tmp_path / "none")]) == 1
    assert "LICENSE_" not in capsys.readouterr().err


def test_license_status_json_and_error_exit_codes(tmp_path, release_build, machine, clock, capsys):
    assert main(["license", "status", "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["code"] == "LICENSE_MISSING"
    tampered = issue()
    tampered["payload"]["expires_at"] = "2099-01-01T00:00:00Z"
    assert main(["license", "activate", str(write(tmp_path / "t.json", tampered)), "--lang", "en"]) == 3
    err = capsys.readouterr().err
    assert "LICENSE_SIGNATURE_INVALID" in err and "How to fix" in err
    sandbox = write(tmp_path / "s.json", issue(environment="sandbox"))
    assert main(["license", "activate", str(sandbox)]) == 3  # release build ignores sandbox keys
    assert "LICENSE_UNTRUSTED_KEY" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# review HOLD (2nd): a stale status check must not undo a finished purchase activation


def test_trial_status_check_racing_a_purchase_does_not_restore_the_trial(tmp_path, machine, monkeypatch):
    home = tmp_path / "home"
    licensing.activate(write(tmp_path / "trial.json", issue()), home=home, keyring=keyring(), now=T0)
    purchased = write(tmp_path / "standard.json", issue(edition="standard", license_id="standard-0001"))
    fired = []

    def purchase_completes_meanwhile(_path):
        # The status check has verified the trial; the purchase lands before it records.
        if not fired:
            fired.append(True)
            licensing.activate(purchased, home=home, keyring=keyring(), now=T0 + timedelta(days=2))

    monkeypatch.setattr(licensing, "_before_record_update", purchase_completes_meanwhile)
    stale = licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=3))
    assert fired and stale.edition == "trial"  # the result it already computed
    monkeypatch.setattr(licensing, "_before_record_update", lambda _path: None)

    installation = _installation(home)
    assert json.loads(installation["license"])["payload"]["license_id"] == "standard-0001"
    assert installation["activation"]["license_id"] == "standard-0001"
    # later offline checks keep returning the purchase
    later = licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=30))
    assert (later.valid, later.edition, later.license_id) == (True, "standard", "standard-0001")


def test_record_update_and_activation_share_one_lock(tmp_path, machine, monkeypatch):
    home = tmp_path / "home"
    licensing.activate(write(tmp_path / "trial.json", issue()), home=home, keyring=keyring(), now=T0)
    before = (home / licensing.INSTALLATION_FILE).read_bytes()
    monkeypatch.setattr(licensing, "INSTALLATION_LOCK_TIMEOUT_SECONDS", 0.1)
    with licensing._installation_lock(home):
        # an activation waiting on the lock gives up with its own recovery code
        with pytest.raises(licensing.LicenseError) as error:
            licensing.activate(write(tmp_path / "std.json", issue(edition="standard")), home=home, keyring=keyring(), now=T0)
        assert error.value.code == "LICENSE_INSTALL_BUSY"
        # a status check still answers, but skips its write instead of racing
        status = licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=1))
        assert status.valid
    assert (home / licensing.INSTALLATION_FILE).read_bytes() == before
    licensing.check_installed(home=home, keyring=keyring(), now=T0 + timedelta(days=1))
    assert _installation(home)["activation"]["last_verified_at"] == "2026-12-02T09:00:00Z"
