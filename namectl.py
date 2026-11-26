#!/usr/bin/env python3
"""namectl: compile cloud resource names from intent, and audit existing ones."""
import argparse
import base64
import hashlib
import ipaddress
import json
import re
import sys
import unicodedata
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
INTENT_KEYS = ("bu", "workload", "env", "region", "instance")


class NameError_(Exception):
    """A request that cannot be compiled into a legal name."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """Reject duplicate keys; plain YAML would silently keep the last one."""


def _mapping(loader, node):
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node)
        if key in seen:
            raise NameError_(f"duplicate YAML key: {key}")
        seen.add(key)
    return loader.construct_mapping(node)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load_yaml(path):
    with open(path, encoding="utf-8") as fh:
        return yaml.load(fh, Loader=_UniqueKeyLoader)


def rg_char_ok(ch):
    cat = unicodedata.category(ch)
    return ch in "_-.()" or cat.startswith("L") or cat == "Nd"


def check_platform(rtype, name, rules):
    """Return a list of (severity, code, message)."""
    if rtype not in rules["types"]:
        return [("error", "PLAT-TYPE", f"unsupported resource type '{rtype}'")]
    r, out = rules["types"][rtype], []

    def err(code, msg):
        out.append(("error", code, msg))

    maximum = r["max"]
    if "max_without_dot" in r and "." not in name:
        maximum = r["max_without_dot"]
    if not r["min"] <= len(name) <= maximum:
        err("PLAT-LEN", f"length {len(name)} outside {r['min']}-{maximum}")
    if "regex" in r and not re.fullmatch(r["regex"], name):
        err("PLAT-CHARS", f"does not match {r['regex']}")
    if r.get("charset") == "azure_resource_group" and not all(map(rg_char_ok, name)):
        err("PLAT-CHARS", "contains a character not allowed in a resource group name")
    if "max_label" in r and any(len(p) > r["max_label"] for p in name.split(".")):
        err("PLAT-LABEL", f"a dot-separated part exceeds {r['max_label']}")
    for s in r.get("forbid_substrings", []):
        if s in name:
            err("PLAT-SUBSTR", f"contains forbidden '{s}'")
    for s in r.get("forbid_prefixes", []):
        if name.startswith(s):
            err("PLAT-PREFIX", f"starts with reserved '{s}'")
    for s in r.get("forbid_suffixes", []):
        if name.endswith(s):
            err("PLAT-SUFFIX", f"ends with forbidden '{s}'")
    if r.get("forbid_ipv4"):
        try:
            ipaddress.IPv4Address(name)
            err("PLAT-IP", "formatted as an IP address")
        except ValueError:
            pass
    for s in r.get("warn_substrings", []):
        if s in name:
            out.append(("warn", "PLAT-AVOID", f"provider advises against '{s}'"))
    if "warn_dots" in r and "." in name:
        out.append(("warn", "PLAT-DOTS", r["warn_dots"]))
    return out


def check_intent(rtype, intent, policy):
    if rtype not in policy["types"]:
        raise NameError_(f"no org pattern for '{rtype}'")
    if not isinstance(intent, dict):
        raise NameError_("intent must be a mapping")
    unknown = set(intent) - set(INTENT_KEYS)
    if unknown:
        raise NameError_(f"unknown intent keys: {sorted(unknown)}")
    for key in INTENT_KEYS:
        if key not in intent:
            raise NameError_(f"missing token '{key}'")
        value = intent[key]
        if not isinstance(value, str):
            raise NameError_(f"token '{key}' must be a string (quote it in YAML)")
        if key in policy["vocabulary"]:
            if value not in policy["vocabulary"][key]:
                raise NameError_(f"{key}='{value}' is not in the approved vocabulary")
        elif not re.fullmatch(policy["token_format"][key], value):
            raise NameError_(f"{key}='{value}' does not match {policy['token_format'][key]}")


def fingerprint(rtype, intent, policy):
    """Hash of the UNTRUNCATED identity, so two long workloads that trim alike still differ."""
    identity = [policy["version"], policy["org"], rtype] + [intent[k] for k in INTENT_KEYS]
    digest = hashlib.sha256(json.dumps(identity).encode()).digest()
    return base64.b32encode(digest).decode().lower()[: policy["hash_length"]]


def compile_name(rtype, intent, policy, rules):
    check_intent(rtype, intent, policy)
    if rtype not in rules["types"]:
        raise NameError_(f"no platform rules for '{rtype}'")
    pattern, limit = policy["types"][rtype], rules["types"][rtype]
    maximum = limit.get("max_without_dot", limit["max"])
    tokens = dict(intent, org=policy["org"], abbr=pattern["abbr"])
    tokens["env"] = policy["vocabulary"]["env"][intent["env"]]
    tokens["region"] = policy["vocabulary"]["region"][intent["region"]]
    tokens["hash"] = fingerprint(rtype, intent, policy)

    def render():
        return pattern["delimiter"].join(tokens[p] for p in pattern["parts"])

    full, cuts = render(), []
    for step in policy["truncate"]:
        key = step["token"]
        excess = len(render()) - maximum
        if excess > 0 and key in pattern["parts"]:
            before = tokens[key]
            tokens[key] = before[: max(step["floor"], len(before) - excess)]
            if tokens[key] != before:
                cuts.append(f"{key}: {before} -> {tokens[key]}")
    name = render()
    if len(name) > maximum:
        raise NameError_(f"'{name}' is {len(name)} chars; {rtype} allows {maximum} even after truncation")
    # Without a hash, a truncated name could silently collide: refuse instead.
    if cuts and "hash" not in pattern["parts"]:
        raise NameError_(f"{rtype} needs truncation ({'; '.join(cuts)}) but its pattern has no hash; "
                         "shorten the token")
    errors = [f"{c}: {m}" for s, c, m in check_platform(rtype, name, rules) if s == "error"]
    if errors:
        raise NameError_(f"'{name}' rejected by platform gate: " + "; ".join(errors))
    return {"type": rtype, "name": name, "length": len(name), "max": maximum,
            "untruncated": full, "truncations": cuts,
            "parts": [[p, tokens[p]] for p in pattern["parts"]]}


def audit(inventory, policy, rules):
    """Audit a list of {id, type, name?, scope_id?, intent?, legacy?}."""
    findings, owners = [], {}
    resources = inventory.get("resources") if isinstance(inventory, dict) else None
    if not isinstance(resources, list) or not resources:
        raise NameError_("inventory needs a non-empty 'resources' list")
    ids = set()
    for item in resources:
        if not isinstance(item, dict) or not {"id", "type"} <= set(item):
            raise NameError_("every resource needs 'id' and 'type'")
        rid, rtype = item["id"], item["type"]
        if not isinstance(rid, str) or not isinstance(rtype, str):
            raise NameError_("'id' and 'type' must be strings")
        if rid in ids:
            raise NameError_(f"duplicate resource id '{rid}'")
        ids.add(rid)

        def add(sev, code, msg):
            findings.append({"id": rid, "severity": sev, "code": code, "message": msg})

        expected = None
        if "intent" in item:
            try:
                expected = compile_name(rtype, item["intent"], policy, rules)["name"]
            except NameError_ as exc:
                add("error", "ORG-INTENT", str(exc))
        name = item.get("name", expected)
        if name is None:
            if "intent" not in item:
                add("error", "ORG-EMPTY", "resource has neither 'name' nor 'intent'")
            continue
        if not isinstance(name, str):
            add("error", "PLAT-CHARS", "name must be a string")
            continue
        platform = check_platform(rtype, name, rules)
        for sev, code, msg in platform:
            add(sev, code, f"'{name}': {msg}")
        legacy = item.get("legacy") is True
        if expected is not None and name != expected:
            add("warn" if legacy else "error", "ORG-DRIFT", f"is '{name}', policy compiles '{expected}'")
        if "intent" not in item:
            add("warn" if legacy else "error", "ORG-UNMANAGED", f"'{name}' has no declared intent")
        if rtype not in rules["types"]:
            continue
        rule = rules["types"][rtype]
        scope = rule["scope"]
        if scope == "global":
            where = "global"
        elif item.get("scope_id"):
            where = str(item["scope_id"])
        else:
            where = "?"
            add("warn", "ORG-NOSCOPE", f"no scope_id for {scope}-scoped name; collision check is conservative")
        key = (rtype, where, name.lower() if rule.get("case_insensitive") else name)
        if key in owners:
            add("error", "COLLISION", f"'{name}' already claimed by '{owners[key]}' in scope {where}")
        else:
            owners[key] = rid
    return findings


def main(argv=None):
    ap = argparse.ArgumentParser(prog="namectl", description=__doc__)
    ap.add_argument("--policy", default=ROOT / "policy/org.yaml")
    ap.add_argument("--rules", default=ROOT / "rules/platform.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("generate", "explain", "fanout"):
        p = sub.add_parser(cmd)
        if cmd != "fanout":
            p.add_argument("type")
        for key in INTENT_KEYS:
            p.add_argument(f"--{key}", required=True)
    p = sub.add_parser("check", help="platform gate only, for one literal name")
    p.add_argument("type")
    p.add_argument("name")
    p = sub.add_parser("audit", help="validate an inventory file")
    p.add_argument("file")
    p.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    # Exit codes: 0 pass, 1 policy/platform violation, 2 bad request or unreadable input.
    try:
        policy, rules = load_yaml(args.policy), load_yaml(args.rules)
        if args.cmd == "check":
            result = check_platform(args.type, args.name, rules)
            for sev, code, msg in result:
                print(f"{sev.upper():5} {code:12} {msg}")
            failed = any(s == "error" for s, _, _ in result)
            print("FAIL" if failed else "PASS (platform gate only)")
            return int(failed)
        if args.cmd == "audit":
            findings = audit(load_yaml(args.file), policy, rules)
            errors = sum(f["severity"] == "error" for f in findings)
            if args.json:
                print(json.dumps({"errors": errors, "findings": findings}, indent=2))
            else:
                for f in findings:
                    print(f"{f['severity'].upper():5} {f['code']:13} {f['id']}: {f['message']}")
                print(f"{errors} error(s), {len(findings) - errors} warning(s)")
            return int(errors > 0)
        intent = {k: getattr(args, k) for k in INTENT_KEYS}
        if args.cmd == "generate":
            print(compile_name(args.type, intent, policy, rules)["name"])
        elif args.cmd == "explain":
            r = compile_name(args.type, intent, policy, rules)
            print(f"name        {r['name']}")
            print(f"budget      {r['length']}/{r['max']}")
            print("parts       " + " | ".join(f"{k}={v}" for k, v in r["parts"]))
            print(f"untruncated {r['untruncated']}")
            print(f"cuts        {'; '.join(r['truncations']) or 'none'}")
        else:
            failed = False
            check_intent(next(iter(policy["types"])), intent, policy)
            for rtype in policy["types"]:
                try:
                    r = compile_name(rtype, intent, policy, rules)
                    print(f"{rtype:26} {r['length']:>3}/{r['max']:<3} {r['name']}")
                except NameError_ as exc:
                    failed = True
                    print(f"{rtype:26} REFUSED {exc}")
            return int(failed)
        return 0
    except (NameError_, OSError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
