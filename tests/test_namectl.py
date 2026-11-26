import itertools
import random
import string

import pytest

import namectl as n

POLICY = n.load_yaml(n.ROOT / "policy/org.yaml")
RULES = n.load_yaml(n.ROOT / "rules/platform.yaml")
BASE = {"bu": "fin", "workload": "ledger", "env": "prod", "region": "use1", "instance": "01"}


def codes(rtype, name):
    return {c for s, c, _ in n.check_platform(rtype, name, RULES) if s == "error"}


def test_policy_and_rules_cover_same_types():
    assert set(POLICY["types"]) == set(RULES["types"])


@pytest.mark.parametrize("rtype", sorted(POLICY["types"]))
def test_every_type_compiles_and_is_deterministic(rtype):
    a = n.compile_name(rtype, BASE, POLICY, RULES)
    assert a == n.compile_name(rtype, dict(BASE), POLICY, RULES)
    assert not codes(rtype, a["name"])


def test_fuzz_never_emits_an_illegal_name():
    rng = random.Random(23)
    emitted = refused = 0
    for _ in range(3000):
        def word(lo, hi):
            return rng.choice(string.ascii_lowercase) + "".join(
                rng.choice(string.ascii_lowercase + string.digits) for _ in range(rng.randint(lo, hi) - 1))
        intent = {"bu": word(2, 6), "workload": word(2, 24),
                  "env": rng.choice(list(POLICY["vocabulary"]["env"])),
                  "region": rng.choice(list(POLICY["vocabulary"]["region"])),
                  "instance": f"{rng.randint(0, 99):02}"}
        rtype = rng.choice(list(POLICY["types"]))
        try:
            r = n.compile_name(rtype, intent, POLICY, RULES)
        except n.NameError_:
            refused += 1
            continue
        emitted += 1
        assert not codes(rtype, r["name"])
    assert emitted > 1000 and refused > 0


def test_similar_long_workloads_stay_distinct_after_truncation():
    a, b = (n.compile_name("azure.storage_account", dict(BASE, workload=w), POLICY, RULES)
            for w in ("reconciliationalpha", "reconciliationbravo"))
    assert a["truncations"] and b["truncations"]
    assert a["name"][:-5] == b["name"][:-5]
    assert a["name"] != b["name"]


def test_truncation_without_hash_is_refused():
    with pytest.raises(n.NameError_, match="no hash"):
        n.compile_name("azure.windows_vm", dict(BASE, workload="reconciliation"), POLICY, RULES)


@pytest.mark.parametrize("rtype,name,code", [
    ("aws.s3_bucket", "192.168.5.4", "PLAT-IP"),
    ("aws.s3_bucket", "a..b", "PLAT-SUBSTR"),
    ("aws.s3_bucket", "xn--abc", "PLAT-PREFIX"),
    ("aws.s3_bucket", "abc-s3alias", "PLAT-SUFFIX"),
    ("aws.s3_bucket", "a" * 64, "PLAT-LEN"),
    ("aws.s3_bucket", "abc\n", "PLAT-CHARS"),
    ("azure.storage_account", "has-hyphen", "PLAT-CHARS"),
    ("azure.key_vault", "kv--x", "PLAT-SUBSTR"),
    ("azure.key_vault", "1vault", "PLAT-CHARS"),
    ("azure.resource_group", "rg.", "PLAT-SUFFIX"),
    ("azure.resource_group", "rg x", "PLAT-CHARS"),
    ("azure.windows_vm", "a" * 16, "PLAT-LEN"),
    ("gcp.storage_bucket", "goog-data", "PLAT-PREFIX"),
    ("gcp.storage_bucket", "a" * 64, "PLAT-LEN"),
    ("gcp.storage_bucket", "a" * 64 + ".b", "PLAT-LABEL"),
    ("gcp.project_id", "my-ssl-proj", "PLAT-SUBSTR"),
    ("gcp.compute_instance", "9vm", "PLAT-CHARS"),
    ("nope.thing", "x", "PLAT-TYPE"),
])
def test_platform_rejections(rtype, name, code):
    assert code in codes(rtype, name)


@pytest.mark.parametrize("change", [{"env": "production"}, {"instance": 1}, {"workload": "Led-ger"}])
def test_bad_intent(change):
    with pytest.raises(n.NameError_):
        n.compile_name("aws.s3_bucket", dict(BASE, **change), POLICY, RULES)


def test_collision_respects_scope_and_case():
    item = {"type": "azure.vnet", "name": "vnet-a", "legacy": True}
    inv = {"resources": [dict(item, id="a", scope_id="rg1"), dict(item, id="b", scope_id="rg2"),
                         dict(item, id="c", scope_id="rg1", name="VNET-A")]}
    hits = [f["id"] for f in n.audit(inv, POLICY, RULES) if f["code"] == "COLLISION"]
    assert hits == ["c"]


@pytest.mark.parametrize("inv", [None, {}, {"resources": []}, {"resources": ["x"]}])
def test_empty_or_malformed_inventory_does_not_pass(inv):
    with pytest.raises(n.NameError_):
        n.audit(inv, POLICY, RULES)


def test_legacy_waives_org_rules_but_not_platform_rules():
    inv = {"resources": [{"id": "x", "type": "aws.s3_bucket", "name": "BAD_NAME", "legacy": True}]}
    sev = {f["code"]: f["severity"] for f in n.audit(inv, POLICY, RULES)}
    assert sev == {"PLAT-CHARS": "error", "ORG-UNMANAGED": "warn"}


def test_duplicate_yaml_keys_are_rejected(tmp_path):
    p = tmp_path / "d.yaml"
    p.write_text("a: 1\na: 2\n")
    with pytest.raises(n.NameError_, match="duplicate"):
        n.load_yaml(p)


@pytest.mark.parametrize("argv,rc", [
    (["audit", "examples/good.yaml"], 0),
    (["audit", "examples/brownfield.yaml"], 1),
    (["audit", "examples/missing.yaml"], 2),
])
def test_exit_codes(argv, rc, monkeypatch):
    monkeypatch.chdir(n.ROOT)
    assert n.main(argv) == rc
