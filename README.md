# 23. Cross-cloud naming convention generator and validator

`namectl` treats a resource name as **compiled output**. You declare intent once. The compiler emits a name for each cloud, checks it against two independent gates (what the cloud accepts, and what your company allows), and refuses when it cannot do so safely.

It covers 14 resource types across AWS, Azure and Google Cloud, runs offline and needs no cloud credentials.

**Contents:** [Quick start](#quick-start) · [Architecture atlas](#architecture-atlas) · [Hands-on labs](#hands-on-labs) · [Reference](#reference) · [Limits](#limits) · [Sources](#sources)

## Quick start

Run from this folder with Python 3 and a Unix-style shell (tested on Python 3.13, Linux).

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python3 -m pytest -q
```

```console
$ python3 namectl.py generate azure.storage_account --bu fin --workload ledger --env prod --region use1 --instance 01
stacmefinledgerp01dw2ae
[exit 0]
```

## Architecture atlas

These views were drawn for this design. **Solid lines are implemented in this repo. Dashed lines are a proposed enterprise extension that is not built.**

| # | View | Question it answers |
|---|------|---------------------|
| 1 | System context | Where does naming sit in a large estate? |
| 2 | Two-key compiler | Who is allowed to say yes to a name? |
| 3 | Name anatomy | Where does every character come from? |
| 4 | Budget state machine | What happens when a name is too long? |
| 5 | Identity lineage | Why do two trimmed names stay different? |
| 6 | Collision topology | When are two equal names a conflict? |
| 7 | Pull request gate | What happens between commit and merge? |
| 8 | Audit verdict router | Why did my resource fail? |
| 9 | Brownfield lifecycle | How do we adopt this with existing resources? |
| 10 | Governance blast radius | Who can change what, and what breaks? |
| 11 | Data model | What are the inputs and outputs? |

### 1. System context

```mermaid
flowchart LR
  subgraph people["People"]
    APP["Workload team<br/>declares intent"]
    PLAT["Platform team<br/>owns policy"]
  end
  subgraph repo["Git repository: implemented"]
    INV[("inventory.yaml<br/>intent + pinned names")]
    POL[("org.yaml")]
    RUL[("platform.yaml")]
    CTL{{"namectl"}}
    CI["PR gate"]
  end
  subgraph future["Enterprise extension: proposed"]
    REG[("Central name registry<br/>atomic reservation")]
    DISC["Cloud inventory exporter"]
    IAC["IaC pipeline"]
  end
  AWS["AWS"]
  AZ["Azure"]
  GCP["Google Cloud"]
  APP --> INV
  PLAT --> POL
  PLAT --> RUL
  INV --> CTL
  POL --> CTL
  RUL --> CTL
  CTL --> CI
  CI -.-> REG
  CI -.-> IAC
  IAC -.-> AWS & AZ & GCP
  AWS & AZ & GCP -.-> DISC
  DISC -.-> INV
  classDef proposed stroke-dasharray:6 4;
  class REG,DISC,IAC proposed;
```

### 2. Two-key compiler

A generated name needs **both keys**. Org policy can narrow what a cloud accepts, but it can never widen it.

```mermaid
flowchart TB
  I["Intent<br/>bu · workload · env · region · instance"] --> V{"Vocabulary and<br/>token format"}
  P[("ORG KEY<br/>org.yaml")] --> V
  V -- invalid --> X["REFUSE<br/>generate exits 2"]
  V -- valid --> H["Fingerprint the<br/>untruncated identity"]
  H --> R["Render ordered parts"]
  P --> R
  R --> B{"Within budget?"}
  L[("CLOUD KEY<br/>platform.yaml")] --> B
  B -- no --> T["Trim workload, then bu,<br/>never below the floor"]
  T --> S{"Fits, and any trimmed<br/>name carries a hash?"}
  S -- no --> X
  S -- yes --> G
  B -- yes --> G{"Platform gate<br/>length · chars · reserved words"}
  L --> G
  G -- fail --> X
  G -- pass --> N(["Compiled name + provenance"])
```

### 3. Name anatomy (generated from the compiler)

This SVG is not hand-drawn. `scripts/draw_anatomy.py` builds it from live compiler output, and CI fails if it goes stale. The red tick marks each budget (display capped at 64).

![One intent compiled into eight character budgets](docs/diagrams/name-anatomy.svg)

### 4. Budget state machine

```mermaid
stateDiagram-v2
  [*] --> Rendered
  Rendered --> Gate: fits
  Rendered --> TrimWorkload: over budget
  TrimWorkload --> Recheck: floor 3
  Recheck --> TrimBU: still over
  Recheck --> HashCheck: fits
  TrimBU --> FinalFit: floor 2
  FinalFit --> Refused: still over
  FinalFit --> HashCheck: fits
  HashCheck --> Refused: pattern has no hash
  HashCheck --> Gate: pattern has hash
  Gate --> Emitted: platform pass
  Gate --> Refused: platform fail
  Emitted --> [*]
  Refused --> [*]
```

### 5. Identity lineage: why trimming is safer here

The hash is taken **before** trimming. These two workloads share every visible character, yet stay distinct.

```mermaid
flowchart LR
  A["workload =<br/>reconciliationalpha"] --> FA["SHA-256 of policy version, org, type,<br/>all five FULL tokens"]
  B["workload =<br/>reconciliationbravo"] --> FB["SHA-256 of policy version, org, type,<br/>all five FULL tokens"]
  A --> TA["visible: reconci"]
  B --> TB["visible: reconci"]
  FA --> HA["suffix A"]
  FB --> HB["suffix B"]
  TA --> NA["storage name A"]
  HA --> NA
  TB --> NB["storage name B"]
  HB --> NB
```

The suffix is 5 base32 characters (25 bits). This makes collisions unlikely, not impossible: among 100 names sharing the same visible prefix, the chance of any matching pair is about 0.015%. It reaches about 50% near 6,800. `audit` catches collisions inside the inventory you give it.

### 6. Collision topology

The same string can be legal twice or fatal twice. It depends on type, scope and case rules.

```mermaid
flowchart TB
  subgraph G["global: type + name"]
    G1["S3 bucket · Storage account · Key Vault<br/>Container registry · GCS bucket · Project ID"]
  end
  subgraph A["wider: type + scope_id + name"]
    A1["IAM role · Resource group"]
  end
  subgraph R["narrower: type + scope_id + name"]
    R1["DynamoDB: account + region"]
    R2["VNet · VMs · AKS: resource group"]
    R3["Compute instance: project + location"]
  end
  Q{"Same key twice?"}
  G1 --> Q
  A1 --> Q
  R1 & R2 & R3 --> Q
  Q -- yes --> C["COLLISION"]
  Q -- no --> OK["No conflict within this inventory"]
```

`scope_id` is a string you choose, so use one format consistently. If it is missing, those resources share one unknown bucket and get an `ORG-NOSCOPE` warning. IAM and Azure types are compared case-insensitively. This models the scopes simply: for example, it does not model Azure's DNS-level uniqueness or GCP's project-wide VM DNS setting.

### 7. Pull request gate

```mermaid
sequenceDiagram
  autonumber
  actor Dev as Workload team
  participant PR as Pull request
  participant CI as naming-gate
  participant N as namectl
  Dev->>PR: add intent and pinned name
  PR->>CI: trigger
  CI->>N: pytest
  CI->>N: audit good.yaml and pinned.yaml
  N->>N: compile intent, compare with pinned name
  N->>N: platform gate, collision index
  alt any error
    N-->>CI: exit 1 or 2
    CI-->>PR: check fails
  else clean or warnings only
    N-->>CI: exit 0
    CI-->>PR: check passes
  end
  CI->>CI: diagram freshness, README commands
```

The workflow is in `.github/workflows/naming.yml`. To block merges, mark it as a required check in your branch rules. Point the audit step at your own inventory files.

### 8. Audit verdict router

```mermaid
flowchart TD
  S["One inventory resource"] --> I{"Has intent?"}
  I -- yes --> C{"Compiles?"}
  C -- no --> E1["ORG-INTENT: error"]
  C -- yes --> D{"Pinned name differs?"}
  D -- yes --> E2["ORG-DRIFT: error<br/>warning if legacy"]
  I -- no --> E3["ORG-UNMANAGED: error<br/>warning if legacy"]
  S --> P{"Literal or compiled name<br/>passes platform gate?"}
  P -- no --> E4["PLAT-*: error<br/>legacy never waives this"]
  S --> K{"Scope key already claimed?"}
  K -- yes --> E5["COLLISION: error"]
```

A resource can raise several findings. One with neither a name nor intent gets `ORG-EMPTY`.

### 9. Brownfield lifecycle

Many resource names cannot be changed in place. Do not turn adoption into a mass rename. `legacy: true` is implemented; the surrounding process is a recommendation.

```mermaid
stateDiagram-v2
  direction LR
  [*] --> Discovered
  Discovered --> Legacy: record literal name, legacy true
  Legacy --> Legacy: org findings are warnings
  Legacy --> Replacing: workload plans migration
  Replacing --> Managed: new resource from intent
  Replacing --> Retired: old resource removed
  Managed --> Managed: pinned name must not drift
  Retired --> [*]
```

Treat adding `legacy: true` as an exception that needs platform-team review. The tool does not enforce who adds it.

### 10. Governance blast radius

```mermaid
flowchart LR
  subgraph owners["Suggested code owners"]
    PT["Platform team"]
    AT["App team"]
  end
  PT --> V["version, org,<br/>hash_length"]
  PT --> Y["patterns, vocabulary,<br/>truncation floors"]
  PT --> Z["platform.yaml"]
  AT --> W["inventory entries"]
  V --> M["Can rename every name that<br/>contains the changed value or hash"]
  Y --> M2["Can rename or refuse<br/>affected names"]
  Z --> M3["Can change pass or fail,<br/>and trimming budgets"]
  W --> M4["Local to those resources,<br/>but may cause a collision"]
  M & M2 & M3 --> PIN{"Pinned inventory audit"}
  PIN --> STOP["ORG-DRIFT or error<br/>before merge"]
```

Pinning protects only the resources listed with both `name` and `intent`.

### 11. Data model

```mermaid
classDiagram
  class Intent {
    bu
    workload
    env
    region
    instance
  }
  class OrgPolicy {
    version
    org
    hash_length
    vocabulary
    token_format
    truncate
    types
  }
  class PlatformRule {
    scope
    min
    max
    regex
    reserved
  }
  class CompiledName {
    type
    name
    length
    max
    parts
    untruncated
    truncations
  }
  class Resource {
    id
    type
    name
    scope_id
    legacy
  }
  class Finding {
    id
    severity
    code
    message
  }
  Resource "1" o-- "0..1" Intent
  Intent --> CompiledName
  OrgPolicy --> CompiledName
  PlatformRule --> CompiledName
  Resource "1" --> "0..*" Finding
```

## Hands-on labs

No cloud account is needed. Run every command from this folder with the virtual environment active. Each block shows the command, its output and `[exit N]`. Type only the line after `$`.

### Lab 1: Compile a name and read its provenance

```console
$ python3 namectl.py explain azure.storage_account --bu fin --workload reconciliation --env prod --region weu --instance 01
name        stacmefinreconcip01m4pk5
budget      24/24
parts       abbr=st | org=acme | bu=fin | workload=reconci | env=p | instance=01 | hash=m4pk5
untruncated stacmefinreconciliationp01m4pk5
cuts        workload: reconciliation -> reconci
[exit 0]
```

**Checkpoint:** which token was shortened, and why did `env` survive?

### Lab 2: Fan one intent out to all 14 types

```console
$ python3 namectl.py fanout --bu fin --workload ledger --env prod --region use1 --instance 01
aws.s3_bucket               31/63  acme-fin-ledger-p-use1-01-tqpni
aws.iam_role                25/64  acme-fin-ledger-p-role-01
aws.dynamodb_table          24/255 acme-fin-ledger-p-ddb-01
azure.storage_account       23/24  stacmefinledgerp01dw2ae
azure.key_vault             21/24  kv-fin-ledger-p-ryv5a
azure.resource_group        28/90  rg-acme-fin-ledger-p-use1-01
azure.vnet                  30/64  vnet-acme-fin-ledger-p-use1-01
azure.linux_vm              23/64  vm-fin-ledger-p-use1-01
azure.windows_vm            13/15  wfinledgerp01
azure.container_registry    21/50  cracmefinledgerprigg7
azure.aks_cluster           29/63  aks-acme-fin-ledger-p-use1-01
gcp.compute_instance        23/63  vm-fin-ledger-p-use1-01
gcp.storage_bucket          31/63  acme-fin-ledger-p-use1-01-arc3b
gcp.project_id              23/30  acme-fin-ledger-p-hrlfn
[exit 0]
```

The command shows what each pattern would produce. It does not mean you should create all 14, and the region codes are shared labels, not each cloud's region IDs.

### Lab 3: Trigger a safe refusal, then fix it

```console
$ python3 namectl.py generate azure.windows_vm --bu fin --workload reconciliation --env prod --region weu --instance 01
error: azure.windows_vm needs truncation (workload: reconciliation -> reconcil) but its pattern has no hash; shorten the token
[exit 2]
```

Windows computer names get 15 characters here, and this pattern has no hash. Choose a short workload code:

```console
$ python3 namectl.py generate azure.windows_vm --bu fin --workload recon --env prod --region weu --instance 01
wfinreconp01
[exit 0]
```

**Notice:** this pattern leaves out `region`, so two regions produce the same name. Keep them in different resource groups, or change the pattern.

### Lab 4: Attack the platform gate

```console
$ python3 namectl.py check aws.s3_bucket 192.168.5.4
ERROR PLAT-IP      formatted as an IP address
FAIL
[exit 1]
```

```console
$ python3 namectl.py check azure.key_vault kv--prod
ERROR PLAT-SUBSTR  contains forbidden '--'
FAIL
[exit 1]
```

```console
$ python3 namectl.py check gcp.project_id acme-ssl-proxy
ERROR PLAT-SUBSTR  contains forbidden 'ssl'
FAIL
[exit 1]
```

**Your turn:** find a string that passes as `aws.iam_role` but fails as `azure.storage_account`.

### Lab 5: Audit a messy estate

```console
$ python3 namectl.py audit examples/brownfield.yaml
ERROR PLAT-CHARS    old-bucket: 'Finance_Reports': does not match [a-z0-9][a-z0-9.-]*[a-z0-9]
WARN  ORG-UNMANAGED old-bucket: 'Finance_Reports' has no declared intent
WARN  ORG-UNMANAGED old-storage: 'acmefinreports01' has no declared intent
ERROR PLAT-CHARS    copy-paste-storage: 'AcmeFinReports01': does not match [a-z0-9]+
ERROR ORG-UNMANAGED copy-paste-storage: 'AcmeFinReports01' has no declared intent
ERROR COLLISION     copy-paste-storage: 'AcmeFinReports01' already claimed by 'old-storage' in scope global
ERROR ORG-DRIFT     hand-edited-vault: is 'kv-fin-ledger-final', policy compiles 'kv-fin-ledger-p-z6ftf'
ERROR PLAT-SUBSTR   bad-project: 'acme-ssl-proxy': contains forbidden 'ssl'
ERROR ORG-UNMANAGED bad-project: 'acme-ssl-proxy' has no declared intent
7 error(s), 2 warning(s)
[exit 1]
```

Note `copy-paste-storage`: it differs from `old-storage` only by case, so the audit reports a collision as well as bad characters.

**Fix it:** copy the file to `.lab/brownfield.yaml` (run `mkdir -p .lab` first), then work through the errors. `legacy: true` downgrades `ORG-UNMANAGED` and `ORG-DRIFT` only. In real life, an illegal "existing" name usually means your inventory is wrong.

### Lab 6: Measure the blast radius of a policy change

Someone proposes a longer hash. Test it on a copy of the policy:

```console
$ mkdir -p .lab && sed 's/^hash_length: 5 /hash_length: 6 /' policy/org.yaml > .lab/org.yaml && python3 namectl.py --policy .lab/org.yaml audit examples/pinned.yaml
ERROR ORG-DRIFT     ledger-archive: is 'acme-fin-ledger-p-use1-01-tqpni', policy compiles 'acme-fin-ledger-p-use1-01-tqpni6'
1 error(s), 0 warning(s)
[exit 1]
```

The bucket drifts. The resource group does not, because its pattern has no hash. This is why inventories pin `name` next to `intent`.

### Lab 7: Feed another tool with JSON

```console
$ python3 namectl.py audit examples/brownfield.yaml --json | python3 -c 'import json,sys,collections; d=json.load(sys.stdin); print(sorted(collections.Counter(f["code"] for f in d["findings"]).items()))'
[('COLLISION', 1), ('ORG-DRIFT', 1), ('ORG-UNMANAGED', 4), ('PLAT-CHARS', 2), ('PLAT-SUBSTR', 1)]
[exit 0]
```

The `[exit 0]` here is the last command in the pipe. In CI, run `audit` on its own or enable `set -o pipefail`.

### Lab 8: Run the gate as CI does

```console
$ python3 namectl.py audit examples/good.yaml
0 error(s), 0 warning(s)
[exit 0]
```

```console
$ python3 namectl.py audit examples/pinned.yaml
0 error(s), 0 warning(s)
[exit 0]
```

```console
$ python3 scripts/draw_anatomy.py --check
diagram is current
[exit 0]
```

Then run `python3 scripts/verify_readme.py`. It re-runs every lab block above and fails on any difference. It executes shell commands, so review README changes from untrusted pull requests, and keep the workflow's token read-only.

### Capstone: add your own business unit and environment

1. In `policy/org.yaml`, add `dr: r` under `vocabulary.env`.
2. Run `fanout` with `--env dr` and your own `--bu`.
3. Add two resources to a new inventory, pin their names and audit it.
4. **Pass condition:** exit 0. Then change one pinned character and confirm you get exit 1.

## Reference

| Command | Purpose |
|---|---|
| `generate TYPE <tokens>` | Print one name |
| `explain TYPE <tokens>` | Show budget, parts and cuts |
| `fanout <tokens>` | Compile every type in the policy |
| `check TYPE NAME` | Platform gate only |
| `audit FILE [--json]` | Platform, policy and collision audit |

`--policy` and `--rules` go **before** the command.

**Exit codes:** `0` pass (warnings allowed) · `1` violation (`check`, `audit`, or any refusal in `fanout`) · `2` refused `generate`/`explain`, or invalid or unreadable input. Command-line usage errors also exit `2`.

| Path | Owns |
|---|---|
| `namectl.py` | Compiler, platform gate, audit, CLI |
| `rules/platform.yaml` | Cloud constraints and source links |
| `policy/org.yaml` | Company patterns and vocabulary |
| `examples/` | Clean, pinned and brownfield inventories |
| `tests/` | Unit tests and a seeded 3,000-case fuzz test |
| `scripts/` | Diagram generator and README verifier |

To add a resource type, add its limits and source to `platform.yaml`, a pattern to `org.yaml`, rejection tests, and its scope to diagram 6. A new kind of constraint also needs code.

## Limits

- **A pass is not a creation guarantee.** Nothing here calls a cloud API. It cannot tell whether a global name is taken, previously used or blocked.
- **The rules are a reviewed subset**, dated 2026-11-26, and are not updated automatically. The Azure rows were read from Microsoft's China mirror; confirm them against the global documentation before production use.
- **Stricter than the cloud:** Azure VM names are limited to ASCII letters, digits and hyphens.
- **Not modeled:** S3 account regional namespaces (`-an` names are rejected), S3 Transfer Acceleration's no-dot condition, GCS domain verification and most look-alike spellings of "google", IAM path length for Switch Role, and VM operating system hostname rules beyond those listed.
- **Hashes are predictable, not secrets.** Anyone who knows the inputs can compute a name. If bucket-name squatting is in your threat model, evaluate S3 account regional namespaces or add controlled randomness that you pin once.
- **Never put secrets or personal data in names.**
- **For Fortune 500 scale**, you would still need the dashed parts of diagram 1: concurrent reservation, discovery from live clouds, and access control and audit history for exceptions. Reservation in a registry would not reserve the name in the cloud.

## Sources

- [Amazon S3 general purpose bucket naming rules](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html)
- [IAM quotas and name requirements](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_iam-quotas.html)
- [DynamoDB constraints](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Constraints.html)
- [Azure resource name rules (China mirror)](https://docs.azure.cn/en-us/azure-resource-manager/management/resource-name-rules)
- [Compute Engine naming](https://docs.cloud.google.com/compute/docs/naming-resources)
- [Cloud Storage bucket names](https://docs.cloud.google.com/storage/docs/naming)
- [Google Cloud project IDs](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects)
