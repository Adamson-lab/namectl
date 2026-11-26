#!/usr/bin/env python3
"""Draw docs/diagrams/name-anatomy.svg from REAL compiler output. --check fails if stale."""
import sys
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import namectl as n  # noqa: E402

INTENT = {"bu": "fin", "workload": "reconciliation", "env": "prod", "region": "weu", "instance": "01"}
ROWS = ["aws.s3_bucket", "aws.iam_role", "azure.storage_account", "azure.key_vault",
        "azure.windows_vm", "azure.container_registry", "gcp.project_id", "gcp.storage_bucket"]
COLORS = {"org": "#475569", "bu": "#7c3aed", "workload": "#0369a1", "env": "#b45309",
          "region": "#047857", "instance": "#be123c", "abbr": "#111827", "hash": "#a21caf"}
CELL, LEFT, ROW = 11, 210, 66


def draw():
    policy, rules = n.load_yaml(ROOT / "policy/org.yaml"), n.load_yaml(ROOT / "rules/platform.yaml")
    width, height = LEFT + 66 * CELL + 20, 96 + len(ROWS) * ROW
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
         f'viewBox="0 0 {width} {height}" font-family="Menlo,Consolas,monospace" font-size="12">',
         f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
         '<text x="16" y="26" font-size="17" font-weight="bold" fill="#111827">One intent, eight character budgets</text>',
         f'<text x="16" y="46" fill="#475569">{escape(" ".join(f"{k}={v}" for k, v in INTENT.items()))}</text>']
    x = 16
    for key, color in COLORS.items():
        o.append(f'<rect x="{x}" y="60" width="11" height="11" fill="{color}"/>'
                 f'<text x="{x + 16}" y="70" fill="#111827">{key}</text>')
        x += 38 + len(key) * 8
    for i, rtype in enumerate(ROWS):
        y = 94 + i * ROW
        o.append(f'<text x="16" y="{y + 15}" fill="#111827">{rtype}</text>')
        try:
            r = n.compile_name(rtype, INTENT, policy, rules)
        except n.NameError_:
            limit = rules["types"][rtype]["max"]
            o.append(f'<rect x="{LEFT}" y="{y}" width="{limit * CELL}" height="22" fill="#fee2e2" stroke="#b91c1c"/>'
                     f'<text x="{LEFT}" y="{y + 40}" fill="#b91c1c">REFUSED: over {limit} and no hash '
                     'to keep trimmed names apart</text>')
            continue
        pos = 0
        delim = policy["types"][rtype]["delimiter"]
        for j, (key, value) in enumerate(r["parts"]):
            text = value + (delim if j < len(r["parts"]) - 1 else "")
            o.append(f'<rect x="{LEFT + pos * CELL}" y="{y}" width="{len(value) * CELL}" height="22" fill="{COLORS[key]}"/>')
            for k, ch in enumerate(text):
                fill = "#ffffff" if k < len(value) else "#111827"
                o.append(f'<text x="{LEFT + (pos + k) * CELL + 5.5}" y="{y + 15}" text-anchor="middle" fill="{fill}">{escape(ch)}</text>')
            pos += len(text)
        limit = r["max"]
        end = LEFT + min(limit, 64) * CELL
        o.append(f'<line x1="{LEFT}" y1="{y + 28}" x2="{end}" y2="{y + 28}" stroke="#94a3b8"/>'
                 f'<line x1="{end}" y1="{y - 3}" x2="{end}" y2="{y + 32}" stroke="#b91c1c" stroke-width="2"/>')
        note = f'{r["length"]}/{limit}' + (f'  trimmed {"; ".join(r["truncations"])}' if r["truncations"] else "")
        o.append(f'<text x="{LEFT}" y="{y + 44}" fill="#475569">{escape(note)}</text>')
    return "\n".join(o + ["</svg>"]) + "\n"


if __name__ == "__main__":
    target = ROOT / "docs/diagrams/name-anatomy.svg"
    svg = draw()
    if "--check" in sys.argv:
        ok = target.exists() and target.read_text() == svg
        print("diagram is current" if ok else "diagram is STALE: run scripts/draw_anatomy.py")
        sys.exit(0 if ok else 1)
    target.write_text(svg)
    print("wrote docs/diagrams/name-anatomy.svg")
