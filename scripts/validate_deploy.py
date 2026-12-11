#!/usr/bin/env python3
"""Static checks for the deployment configuration (P8.7, dry validation only).

Runs with any Python 3.10+ that has PyYAML. Needs no Docker, kubectl, kubeconform or promtool,
and it does NOT replace them: it parses every file and checks the structure and the cross-file
wiring (service names, ports, labels/selectors, probe paths, volume names, PromQL metric and label
names, Grafana datasource uids). See docs/DEPLOYMENT.md for the checks still to run with real tools.

    python scripts/validate_deploy.py            # exit 0 = all checks passed
    python scripts/validate_deploy.py -v         # also list every passed check
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
K8S = DEPLOY / "k8s"
NS = "medlink"

# --- metrics the api exposes ---------------------------------------------------------------------
TARGET_LABELS = {"job", "instance"}
# name -> (type, labels). Types: counter | histogram | summary | gauge.
METRICS: dict[str, tuple[str, set[str]]] = {
    # prometheus-fastapi-instrumentator defaults (metrics.default())
    "http_requests_total": ("counter", {"handler", "status", "method"}),
    "http_request_duration_seconds": ("histogram", {"handler", "method"}),
    "http_request_duration_highr_seconds": ("histogram", set()),
    "http_request_size_bytes": ("summary", {"handler"}),
    "http_response_size_bytes": ("summary", {"handler"}),
    # backend/app/metrics.py (P5.16)
    "medlink_pipeline_stage_seconds": ("histogram", {"stage"}),
    "medlink_chat_status_total": ("counter", {"status"}),
    "medlink_llm_provider_total": ("counter", {"provider"}),
    "medlink_llm_fallback_total": ("counter", set()),
    "medlink_urgency_total": ("counter", {"level"}),
    "medlink_bookings_total": ("counter", {"result"}),
    "medlink_prompt_trimmed_total": ("counter", set()),
    # Prometheus itself
    "up": ("gauge", set()),
}


def series_names() -> dict[str, set[str]]:
    """Every exposed series name -> allowed label names (incl. histogram/summary suffixes)."""
    out: dict[str, set[str]] = {}
    for name, (kind, labels) in METRICS.items():
        labels = labels | TARGET_LABELS
        if kind == "histogram":
            out[name + "_bucket"] = labels | {"le"}
            out[name + "_sum"] = labels
            out[name + "_count"] = labels
        elif kind == "summary":
            out[name] = labels | {"quantile"}
            out[name + "_sum"] = labels
            out[name + "_count"] = labels
        else:
            out[name] = labels
    return out


SERIES = series_names()
PROMQL_KEYWORDS = {
    "by",
    "without",
    "on",
    "ignoring",
    "group_left",
    "group_right",
    "bool",
    "and",
    "or",
    "unless",
    "offset",
    "inf",
    "nan",
}


class Report:
    def __init__(self, verbose: bool) -> None:
        self.verbose = verbose
        self.passed = 0
        self.failed: list[str] = []
        self.warnings: list[str] = []

    def check(self, ok: bool, name: str, detail: str = "") -> bool:
        if ok:
            self.passed += 1
            if self.verbose:
                print(f"PASS  {name}")
        else:
            self.failed.append(f"{name}{': ' + detail if detail else ''}")
            print(f"FAIL  {name}{': ' + detail if detail else ''}")
        return ok

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)
        print(f"WARN  {msg}")


def rel(p: Path) -> str:
    return str(p.relative_to(ROOT))


def load_yaml_docs(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [d for d in yaml.safe_load_all(fh) if d is not None]


# --- PromQL ----------------------------------------------------------------------------------------
def promql_refs(expr: str) -> tuple[list[tuple[str | None, list[str]]], set[str], set[str]]:
    """Return (selectors [(metric|None, [label names])], grouping labels, bare metric names)."""
    s = re.sub(r'"(?:[^"\\]|\\.)*"', '""', expr)
    selectors = []
    for m in re.finditer(r"([a-zA-Z_:][a-zA-Z0-9_:]*)?\s*\{([^}]*)\}", s):
        labels = re.findall(r"([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:=~|!~|!=|=)", m.group(2))
        selectors.append((m.group(1), labels))
    grouping: set[str] = set()
    for m in re.finditer(r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\(([^)]*)\)", s):
        grouping |= {x.strip() for x in m.group(1).split(",") if x.strip()}
    stripped = re.sub(r"\{[^}]*\}", " ", s)
    stripped = re.sub(r"\[[^\]]*\]", " ", stripped)
    stripped = re.sub(
        r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)", " ", stripped
    )
    names = set()
    for m in re.finditer(r"(?<![\w.$])([a-zA-Z_:][a-zA-Z0-9_:]*)\b(?!\s*\()", stripped):
        tok = m.group(1)
        if tok.lower() in PROMQL_KEYWORDS:
            continue
        names.add(tok)
    return selectors, grouping, names


def check_promql(r: Report, where: str, expr: str) -> set[str]:
    """Every metric must be one the api/Prometheus exposes, with labels it actually has."""
    selectors, grouping, names = promql_refs(expr)
    for metric, labels in selectors:
        if metric is None:
            r.check(False, f"{where}: selector has a metric name", expr)
            continue
        names.add(metric)
    unknown = sorted(n for n in names if n not in SERIES)
    r.check(not unknown, f"{where}: PromQL uses only known metrics", f"unknown {unknown}")
    known_labels: set[str] = set()
    for n in names:
        known_labels |= SERIES.get(n, set())
    for metric, labels in selectors:
        if metric in SERIES:
            bad = sorted(set(labels) - SERIES[metric])
            r.check(not bad, f"{where}: labels of {metric} exist", f"unknown labels {bad}")
    bad_group = sorted(grouping - known_labels)
    r.check(not bad_group, f"{where}: grouping labels exist", f"unknown {bad_group}")
    r.check(expr.count("(") == expr.count(")"), f"{where}: balanced parentheses", expr)
    return names


def backend_metric_cross_check(r: Report) -> None:
    """If backend/app/metrics.py exists, every medlink_* metric used here must be defined there."""
    path = ROOT / "backend" / "app" / "metrics.py"
    if not path.exists():
        r.warn("backend/app/metrics.py not found - medlink_* names not cross-checked")
        return
    tree = ast.parse(path.read_text(encoding="utf-8"))
    defined: dict[str, str] = {}
    stages: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"Counter", "Histogram", "Gauge", "Summary"}
            and node.args
        ):
            a0 = node.args[0]
            if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                name = a0.value
                if node.func.id == "Counter" and not name.endswith("_total"):
                    name += "_total"
                defined[name] = node.func.id
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "STAGES" for t in node.targets
        ):
            stages = set(ast.literal_eval(node.value))
    for name, (kind, _) in METRICS.items():
        if name.startswith("medlink_"):
            want = {"counter": "Counter", "histogram": "Histogram"}[kind]
            r.check(
                defined.get(name) == want,
                f"backend/app/metrics.py defines {name} as {want}",
                f"found {defined.get(name)}",
            )
    if stages:
        dash = (DEPLOY / "grafana" / "dashboards" / "medlink-overview.json").read_text()
        for m in re.finditer(r'stage=~\\"([^"\\]+)\\"', dash):
            used = set(m.group(1).split("|"))
            r.check(
                used <= stages,
                "dashboard stage values exist in metrics.STAGES",
                f"unknown {sorted(used - stages)}",
            )


# --- Dockerfiles -----------------------------------------------------------------------------------
def dockerfile_stages(text: str) -> list[dict]:
    args: dict[str, str] = {}
    stages: list[dict] = []
    lines = re.sub(r"\\\n", " ", text).splitlines()
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        instr, _, rest = line.partition(" ")
        instr = instr.upper()
        if instr == "ARG" and not stages:
            k, _, v = rest.partition("=")
            args[k.strip()] = v.strip()
        elif instr == "FROM":
            image = rest.split()[0]
            image = re.sub(r"\$\{(\w+)\}", lambda m: args.get(m.group(1), m.group(0)), image)
            stages.append({"image": image, "lines": [], "user": None})
        elif stages:
            stages[-1]["lines"].append((instr, rest))
            if instr == "USER":
                stages[-1]["user"] = rest.strip()
    return stages


def check_dockerfiles(r: Report) -> None:
    be = ROOT / "backend" / "Dockerfile"
    web = ROOT / "Dockerfile"
    for p in (be, web):
        r.check(p.exists(), f"{rel(p)} exists")
    if not (be.exists() and web.exists()):
        return

    st = dockerfile_stages(be.read_text(encoding="utf-8"))
    r.check(len(st) >= 2, "backend/Dockerfile is multi-stage", f"{len(st)} stage(s)")
    r.check(
        all(s["image"] == "python:3.11-slim" for s in st),
        "backend/Dockerfile uses python:3.11-slim",
        str([s["image"] for s in st]),
    )
    final = st[-1]
    r.check(
        final["user"] not in (None, "root", "0"),
        "backend final stage runs as non-root",
        f"USER={final['user']}",
    )
    pip_lines = [
        rest for s in st for instr, rest in s["lines"] if instr == "RUN" and "pip install" in rest
    ]
    r.check(
        not any(re.search(r"pip install[^&;]*\btorch\b", x) for x in pip_lines),
        "backend/Dockerfile does not pip-install torch",
    )
    cmd = " ".join(rest for instr, rest in final["lines"] if instr == "CMD")
    r.check(
        "uvicorn" in cmd and "app.main:app" in cmd and "8000" in cmd,
        "backend CMD runs uvicorn app.main:app on 8000",
        cmd,
    )
    expose = [rest for instr, rest in final["lines"] if instr == "EXPOSE"]
    r.check(expose == ["8000"], "backend EXPOSE 8000", str(expose))
    copies = " ".join(rest for s in st for instr, rest in s["lines"] if instr == "COPY")
    r.check(
        "artifacts" not in copies and "chroma" not in copies,
        "backend image does not COPY artefacts/Chroma (mounted instead)",
    )
    env_text = " ".join(rest for instr, rest in final["lines"] if instr == "ENV")
    for k, v in {
        "ARTIFACTS_DIR": "/app/artifacts",
        "CHROMA_DIR": "/app/artifacts/chroma",
        "TABLES_DIR": "/app/tables",
    }.items():
        r.check(f"{k}={v}" in env_text, f"backend image default {k}={v}")

    st = dockerfile_stages(web.read_text(encoding="utf-8"))
    r.check(len(st) >= 2, "web Dockerfile is multi-stage")
    r.check(
        all(s["image"] == "node:22-alpine" for s in st),
        "web Dockerfile uses node:22-alpine",
        str([s["image"] for s in st]),
    )
    final = st[-1]
    r.check(
        final["user"] not in (None, "root", "0"),
        "web final stage runs as non-root",
        f"USER={final['user']}",
    )
    copies = " ".join(rest for instr, rest in final["lines"] if instr == "COPY")
    r.check(
        ".next/standalone" in copies and ".next/static" in copies and "public" in copies,
        "web runner copies standalone output, static assets and public/",
    )
    r.check(
        '"server.js"' in " ".join(rest for instr, rest in final["lines"] if instr == "CMD"),
        "web CMD runs server.js",
    )
    r.check(
        [rest for instr, rest in final["lines"] if instr == "EXPOSE"] == ["3000"], "web EXPOSE 3000"
    )
    code = [
        ln for ln in web.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#")
    ]
    r.check(
        not any("NEXT_PUBLIC" in ln for ln in code), "web Dockerfile sets no NEXT_PUBLIC_* value"
    )

    for p, must in (
        (ROOT / ".dockerignore", [".env", "node_modules", "backend/", "ml/"]),
        (ROOT / "backend" / ".dockerignore", [".env", "tests/", ".venv/", "chroma/"]),
    ):
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        missing = [
            m
            for m in must
            if not any(
                line.strip().lstrip("*/").startswith(m.lstrip("*/")) for line in text.splitlines()
            )
        ]
        r.check(p.exists() and not missing, f"{rel(p)} excludes {must}", f"missing {missing}")


# --- docker compose --------------------------------------------------------------------------------
def check_compose(r: Report) -> dict:
    path = DEPLOY / "docker-compose.yml"
    try:
        c = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        r.check(False, "docker-compose.yml parses", str(e))
        return {}
    r.check(True, "docker-compose.yml parses")
    r.check("version" not in c, "compose file has no obsolete top-level 'version'")
    svcs: dict = c.get("services", {})
    want = {"web", "api", "db", "cache", "migrate-seed", "prometheus", "grafana"}
    r.check(want <= set(svcs), "compose has all services", f"missing {sorted(want - set(svcs))}")
    if not want <= set(svcs):
        return c
    oneshot = {"migrate-seed"}
    for name, s in svcs.items():
        if name in oneshot:
            r.check(str(s.get("restart")) == "no", f"compose {name} is one-shot (restart: no)")
            continue
        hc = s.get("healthcheck", {})
        r.check(bool(hc.get("test")), f"compose {name} has a healthcheck")
        for dep, cond in (s.get("depends_on") or {}).items():
            r.check(dep in svcs, f"compose {name} depends_on existing service {dep}")
            cond = cond.get("condition") if isinstance(cond, dict) else None
            r.check(
                cond in {"service_started", "service_healthy", "service_completed_successfully"},
                f"compose {name}->{dep} has a valid condition",
                str(cond),
            )
            if cond == "service_healthy":
                r.check(
                    bool(svcs.get(dep, {}).get("healthcheck")),
                    f"compose {name}->{dep}: service_healthy target has a healthcheck",
                )
            if cond == "service_completed_successfully":
                r.check(dep in oneshot, f"compose {name}->{dep}: completed target is one-shot")

    def dep(a: str, b: str) -> str | None:
        d = svcs[a].get("depends_on") or {}
        return (d.get(b) or {}).get("condition") if isinstance(d, dict) else None

    r.check(dep("api", "db") == "service_healthy", "api waits for healthy db")
    r.check(dep("api", "cache") == "service_healthy", "api waits for healthy cache")
    r.check(
        dep("api", "migrate-seed") == "service_completed_successfully", "api waits for migrate-seed"
    )
    r.check(dep("migrate-seed", "db") == "service_healthy", "migrate-seed waits for healthy db")
    r.check(dep("web", "api") in {"service_healthy", "service_started"}, "web depends on api")

    ports = {
        "web": "3000:3000",
        "api": "8000:8000",
        "prometheus": "9090:9090",
        "grafana": "3001:3000",
    }
    for name, p in ports.items():
        r.check(p in [str(x) for x in svcs[name].get("ports", [])], f"compose {name} publishes {p}")

    for name in ("api", "migrate-seed"):
        r.check(
            svcs[name].get("env_file") in (["../.env"], "../.env"),
            f"compose {name} env_file ../.env",
        )
        env = svcs[name].get("environment", {})
        for k, v in {
            "ARTIFACTS_DIR": "/app/artifacts",
            "CHROMA_DIR": "/app/artifacts/chroma",
            "TABLES_DIR": "/app/tables",
        }.items():
            r.check(env.get(k) == v, f"compose {name} {k}={v}")
        targets = {}
        for v in svcs[name].get("volumes", []):
            if isinstance(v, dict):
                targets[v["target"]] = v
        for t, src in {
            "/app/artifacts": "../ml/artifacts",
            "/app/artifacts/chroma": "../ml/artifacts/chroma",
            "/app/tables": "../ml/data/tables",
        }.items():
            r.check(targets.get(t, {}).get("source") == src, f"compose {name} mounts {src} at {t}")
            if name == "api" and not (DEPLOY / src).resolve().exists():
                r.warn(
                    f"{src} does not exist yet (needed before `compose up`; built by train/build-kb)"
                )
        r.check(
            targets.get("/app/artifacts", {}).get("read_only") is True
            and targets.get("/app/tables", {}).get("read_only") is True,
            f"compose {name}: artefacts and tables are read-only",
        )
    cmd = " ".join(svcs["migrate-seed"].get("command", []))
    r.check(
        "alembic upgrade head" in cmd and "python -m seeds" in cmd,
        "migrate-seed runs alembic upgrade head && python -m seeds",
    )
    r.check(
        "/readyz" in json.dumps(svcs["api"]["healthcheck"]["test"]), "api healthcheck uses /readyz"
    )
    r.check("env_file" not in svcs["web"], "web gets no env_file (no secrets in the web container)")
    r.check(
        svcs["web"].get("environment", {}).get("BACKEND_URL") == "http://api:8000",
        "web BACKEND_URL=http://api:8000",
    )
    r.check(
        svcs["web"].get("build", {}).get("args", {}).get("BACKEND_URL") == "http://api:8000",
        "web build arg BACKEND_URL=http://api:8000 (rewrites are baked at build time)",
    )

    for name in ("api", "web"):
        b = svcs[name]["build"]
        ctx = (DEPLOY / b["context"]).resolve()
        r.check(
            (ctx / b.get("dockerfile", "Dockerfile")).exists(),
            f"compose {name} build context has its Dockerfile",
        )
    r.check(
        svcs["migrate-seed"].get("image") == svcs["api"].get("image"),
        "migrate-seed uses the api image",
    )

    declared = set((c.get("volumes") or {}).keys())
    used = set()
    for s in svcs.values():
        for v in s.get("volumes", []):
            if isinstance(v, str):
                src = v.split(":")[0]
                if not src.startswith((".", "/", "~")):
                    used.add(src)
                elif src.startswith("."):
                    r.check((DEPLOY / src).exists(), f"compose bind source {src} exists")
            elif v.get("type") == "volume":
                used.add(v["source"])
    r.check(
        used <= declared,
        "compose named volumes are declared",
        f"undeclared {sorted(used - declared)}",
    )
    r.check({"pgdata", "redisdata"} <= used, "db and cache keep data in named volumes")

    prom_cmd = svcs["prometheus"].get("command", [])
    r.check(
        "--config.file=/etc/prometheus/prometheus.yml" in prom_cmd,
        "prometheus loads /etc/prometheus/prometheus.yml",
    )
    r.check(
        "./prometheus:/etc/prometheus:ro" in svcs["prometheus"].get("volumes", []),
        "prometheus mounts deploy/prometheus at /etc/prometheus",
    )
    gvols = svcs["grafana"].get("volumes", [])
    r.check(
        "./grafana/provisioning:/etc/grafana/provisioning:ro" in gvols,
        "grafana mounts provisioning",
    )
    r.check(
        "./grafana/dashboards:/var/lib/grafana/dashboards:ro" in gvols, "grafana mounts dashboards"
    )
    return c


# --- Kubernetes ------------------------------------------------------------------------------------
CLUSTER_SCOPED = {"Namespace"}


def check_k8s(r: Report) -> None:
    files = sorted(K8S.glob("*.yaml"))
    objs: list[tuple[Path, dict]] = []
    for f in files:
        try:
            for d in load_yaml_docs(f):
                objs.append((f, d))
            r.check(True, f"{rel(f)} parses")
        except Exception as e:  # noqa: BLE001
            r.check(False, f"{rel(f)} parses", str(e))
    kust = [d for _, d in objs if d.get("kind") == "Kustomization"]
    res = [(f, d) for f, d in objs if d.get("kind") != "Kustomization"]

    by_kind: dict[str, dict[str, dict]] = {}
    for f, d in res:
        where = f"{f.name}:{d.get('kind')}/{d.get('metadata', {}).get('name')}"
        ok = all(k in d for k in ("apiVersion", "kind", "metadata")) and d["metadata"].get("name")
        r.check(bool(ok), f"{where} has apiVersion/kind/metadata.name")
        if d.get("kind") not in CLUSTER_SCOPED:
            r.check(d["metadata"].get("namespace") == NS, f"{where} is in namespace {NS}")
        by_kind.setdefault(d["kind"], {})[d["metadata"]["name"]] = d

    if kust:
        listed = kust[0].get("resources", [])
        missing = [x for x in listed if not (K8S / x).exists()]
        r.check(not missing, "kustomization resources exist", str(missing))
        r.check(
            "secrets.example.yaml" not in listed, "secrets template is not applied by kustomization"
        )
        unlisted = sorted(
            {f.name for f, _ in res}
            - set(listed)
            - {"secrets.example.yaml", "artifacts-loader.yaml"}
        )
        r.check(
            not unlisted,
            "every manifest is in kustomization (except secrets template and loader)",
            str(unlisted),
        )

    want = {
        ("Namespace", NS),
        ("Deployment", "api"),
        ("Deployment", "web"),
        ("Service", "api"),
        ("Service", "web"),
        ("StatefulSet", "db"),
        ("StatefulSet", "cache"),
        ("ConfigMap", "medlink-config"),
        ("Secret", "medlink-secrets"),
        ("Ingress", "medlink"),
        ("HorizontalPodAutoscaler", "api"),
        ("PersistentVolumeClaim", "medlink-artifacts"),
        ("PersistentVolumeClaim", "medlink-chroma"),
        ("Job", "migrate-seed"),
    }
    have = {(k, n) for k, v in by_kind.items() for n in v}
    r.check(want <= have, "k8s has all required objects", f"missing {sorted(want - have)}")

    # Secrets template: placeholders only.
    for name, s in by_kind.get("Secret", {}).items():
        vals = {**(s.get("stringData") or {}), **(s.get("data") or {})}
        real = [k for k, v in vals.items() if v not in ("", None) and "CHANGE_ME" not in str(v)]
        r.check(not real, f"Secret {name} holds placeholders only", f"non-placeholder keys {real}")

    configmap_keys = {
        n: set((d.get("data") or {}).keys()) for n, d in by_kind.get("ConfigMap", {}).items()
    }
    secret_keys = {
        n: set(((d.get("stringData") or {}) | (d.get("data") or {})).keys())
        for n, d in by_kind.get("Secret", {}).items()
    }
    pvcs = set(by_kind.get("PersistentVolumeClaim", {}))

    workloads = {
        **{("Deployment", n): d for n, d in by_kind.get("Deployment", {}).items()},
        **{("StatefulSet", n): d for n, d in by_kind.get("StatefulSet", {}).items()},
        **{("Job", n): d for n, d in by_kind.get("Job", {}).items()},
        **{
            ("Pod", n): {"spec": {"template": {"metadata": d["metadata"], "spec": d["spec"]}}}
            for n, d in by_kind.get("Pod", {}).items()
        },
    }
    pod_labels: dict[tuple[str, str], dict] = {}
    pod_ports: dict[tuple[str, str], dict[str, int]] = {}
    for (kind, name), w in workloads.items():
        where = f"{kind}/{name}"
        spec = w["spec"]
        tpl = spec["template"]
        labels = tpl.get("metadata", {}).get("labels", {})
        pod_labels[(kind, name)] = labels
        if kind in ("Deployment", "StatefulSet"):
            sel = spec.get("selector", {}).get("matchLabels", {})
            r.check(
                bool(sel) and all(labels.get(k) == v for k, v in sel.items()),
                f"{where} selector matches its pod labels",
                f"{sel} vs {labels}",
            )
        pspec = tpl["spec"]
        vols = {v["name"]: v for v in pspec.get("volumes", [])}
        vct = {t["metadata"]["name"] for t in spec.get("volumeClaimTemplates", [])}
        ports: dict[str, int] = {}
        for c in pspec.get("initContainers", []) + pspec.get("containers", []):
            cw = f"{where}/{c['name']}"
            res_ = c.get("resources", {})
            r.check(
                bool(res_.get("requests")) and bool(res_.get("limits")),
                f"{cw} has requests and limits",
            )
            for p in c.get("ports", []):
                if "name" in p:
                    ports[p["name"]] = p["containerPort"]
                ports[str(p["containerPort"])] = p["containerPort"]
            for vm in c.get("volumeMounts", []):
                r.check(
                    vm["name"] in vols or vm["name"] in vct, f"{cw} mount {vm['name']} has a volume"
                )
            for ef in c.get("envFrom", []):
                if "configMapRef" in ef:
                    r.check(
                        ef["configMapRef"]["name"] in configmap_keys, f"{cw} configMapRef exists"
                    )
                if "secretRef" in ef:
                    r.check(ef["secretRef"]["name"] in secret_keys, f"{cw} secretRef exists")
            for e in c.get("env", []):
                vf = e.get("valueFrom", {})
                if "configMapKeyRef" in vf:
                    ref = vf["configMapKeyRef"]
                    r.check(
                        ref["key"] in configmap_keys.get(ref["name"], set()),
                        f"{cw} env {e['name']} key exists",
                    )
                if "secretKeyRef" in vf:
                    ref = vf["secretKeyRef"]
                    r.check(
                        ref["key"] in secret_keys.get(ref["name"], set()),
                        f"{cw} env {e['name']} key exists",
                    )
            for probe in ("readinessProbe", "livenessProbe", "startupProbe"):
                hg = c.get(probe, {}).get("httpGet")
                if hg:
                    r.check(
                        str(hg["port"]) in ports,
                        f"{cw} {probe} port {hg['port']} is a container port",
                    )
        pod_ports[(kind, name)] = ports
        for v in vols.values():
            if "persistentVolumeClaim" in v:
                r.check(
                    v["persistentVolumeClaim"]["claimName"] in pvcs,
                    f"{where} PVC {v['persistentVolumeClaim']['claimName']} exists",
                )
        if kind == "StatefulSet":
            svc = by_kind.get("Service", {}).get(spec.get("serviceName"))
            r.check(
                svc is not None and svc["spec"].get("clusterIP") == "None",
                f"{where} serviceName is a headless Service",
            )
        if kind in ("Deployment", "Job") and name in ("api", "web", "migrate-seed"):
            sc = pspec.get("securityContext", {})
            r.check(sc.get("runAsNonRoot") is True, f"{where} runs as non-root")

    api = by_kind.get("Deployment", {}).get("api")
    if api:
        c = api["spec"]["template"]["spec"]["containers"][0]
        r.check(
            c.get("readinessProbe", {}).get("httpGet", {}).get("path") == "/readyz",
            "api readiness probe is /readyz",
        )
        r.check(
            c.get("livenessProbe", {}).get("httpGet", {}).get("path") == "/healthz",
            "api liveness probe is /healthz",
        )
        env = {e["name"]: e.get("value") for e in c.get("env", [])}
        r.check(
            env.get("ARTIFACTS_DIR") == "/app/artifacts"
            and env.get("TABLES_DIR") == "/app/tables"
            and env.get("CHROMA_DIR"),
            "api sets ARTIFACTS_DIR, CHROMA_DIR, TABLES_DIR",
        )
        mounts = {m["mountPath"] for m in c.get("volumeMounts", [])}
        r.check(
            {"/app/artifacts", "/app/tables", env.get("CHROMA_DIR")} <= mounts,
            "api mounts artefacts, tables and the Chroma dir at the configured paths",
        )
    web = by_kind.get("Deployment", {}).get("web")
    if web:
        env = {
            e["name"]: e.get("value")
            for e in web["spec"]["template"]["spec"]["containers"][0].get("env", [])
        }
        r.check(
            env.get("BACKEND_URL") == "http://api:8000",
            "web BACKEND_URL=http://api:8000 (Service api)",
        )

    # Services select an existing workload and target one of its ports.
    for name, svc in by_kind.get("Service", {}).items():
        sel = svc["spec"].get("selector", {})
        matches = [
            k
            for k, labels in pod_labels.items()
            if k[0] in ("Deployment", "StatefulSet")
            and all(labels.get(a) == b for a, b in sel.items())
        ]
        r.check(len(matches) == 1, f"Service {name} selects exactly one workload", str(matches))
        for p in svc["spec"].get("ports", []):
            tp = str(p.get("targetPort", p["port"]))
            r.check(
                bool(matches) and tp in pod_ports.get(matches[0], {}),
                f"Service {name} targetPort {tp} exists on the pods",
            )
    svc_ports = {
        n: {str(p["port"]) for p in s["spec"]["ports"]}
        | {p.get("name") for p in s["spec"]["ports"]}
        for n, s in by_kind.get("Service", {}).items()
    }

    # Service names match the URLs the config uses.
    cm = by_kind.get("ConfigMap", {}).get("medlink-config", {}).get("data", {})
    r.check(
        cm.get("REDIS_URL", "").startswith("redis://cache:6379"),
        "REDIS_URL points at Service cache:6379",
    )
    sec = by_kind.get("Secret", {}).get("medlink-secrets", {}).get("stringData", {})
    r.check("@db:5432/" in sec.get("DATABASE_URL", ""), "DATABASE_URL points at Service db:5432")
    r.check(
        "6379" in svc_ports.get("cache", set()) and "5432" in svc_ports.get("db", set()),
        "db/cache Services expose 5432/6379",
    )

    ing = by_kind.get("Ingress", {}).get("medlink")
    if ing:
        r.check(
            bool(ing["spec"].get("tls")) and all(t.get("secretName") for t in ing["spec"]["tls"]),
            "Ingress has TLS with a secretName",
        )
        tls_hosts = {h for t in ing["spec"]["tls"] for h in t.get("hosts", [])}
        paths = {}
        for rule in ing["spec"]["rules"]:
            r.check(
                rule.get("host") in tls_hosts, f"Ingress host {rule.get('host')} is covered by TLS"
            )
            for p in rule["http"]["paths"]:
                svc = p["backend"]["service"]
                port = svc["port"].get("name") or str(svc["port"].get("number"))
                r.check(
                    svc["name"] in svc_ports and port in svc_ports[svc["name"]],
                    f"Ingress {p['path']} -> {svc['name']}:{port} exists",
                )
                paths[p["path"]] = svc["name"]
        r.check(
            paths.get("/api/v1") == "api" and paths.get("/") == "web",
            "Ingress routes /api/v1 to api and / to web",
        )

    hpa = by_kind.get("HorizontalPodAutoscaler", {}).get("api")
    if hpa:
        s = hpa["spec"]
        tgt = s["scaleTargetRef"]
        r.check(
            tgt["kind"] == "Deployment" and tgt["name"] in by_kind.get("Deployment", {}),
            "HPA targets the api Deployment",
        )
        r.check(s.get("minReplicas") == 2 and s.get("maxReplicas") == 6, "HPA 2-6 replicas")
        cpu = [m for m in s.get("metrics", []) if m.get("resource", {}).get("name") == "cpu"]
        r.check(
            bool(cpu)
            and cpu[0]["resource"]["target"] == {"type": "Utilization", "averageUtilization": 70},
            "HPA CPU utilisation target 70 %",
        )
        api_c = by_kind["Deployment"]["api"]["spec"]["template"]["spec"]["containers"][0]
        r.check(
            bool(api_c["resources"]["requests"].get("cpu")),
            "api has a CPU request (needed by the HPA)",
        )


# --- Prometheus ------------------------------------------------------------------------------------
REQUIRED_ALERTS = {
    "HighChatLatency": {
        "for": "10m",
        "must": ["histogram_quantile(0.95", 'handler="/api/v1/chat"', "[5m]", "> 11"],
    },
    "HighErrorRate": {"for": "5m", "must": ['status=~"5.."', "> 0.05", "http_requests_total"]},
    "LLMFallbackSpike": {"for": "10m", "must": ["medlink_llm_fallback_total", "> 0.20"]},
    "ApiDown": {"for": None, "must": ["up{", "== 0"]},
}


def check_prometheus(r: Report, compose: dict) -> None:
    pdir = DEPLOY / "prometheus"
    cfg = yaml.safe_load((pdir / "prometheus.yml").read_text(encoding="utf-8"))
    r.check(True, "prometheus.yml parses")
    for rf in cfg.get("rule_files", []):
        r.check((pdir / rf).exists(), f"prometheus rule file {rf} exists next to prometheus.yml")
    jobs = {j["job_name"]: j for j in cfg.get("scrape_configs", [])}
    api = jobs.get("medlink-api")
    r.check(api is not None, "prometheus scrapes job medlink-api")
    if api:
        targets = [t for sc in api.get("static_configs", []) for t in sc.get("targets", [])]
        r.check(
            targets == ["api:8000"],
            "medlink-api target is api:8000 (compose service name and port)",
            str(targets),
        )
        r.check(
            api.get("metrics_path", "/metrics") == "/metrics",
            "medlink-api metrics_path is /metrics",
        )
        if compose:
            r.check("api" in compose.get("services", {}), "scrape target host is a compose service")

    rules = yaml.safe_load((pdir / "alerts.yml").read_text(encoding="utf-8"))
    r.check(True, "alerts.yml parses")
    alerts = {}
    for g in rules.get("groups", []):
        for rule in g.get("rules", []):
            if "alert" in rule:
                alerts[rule["alert"]] = rule
                r.check(
                    bool(rule.get("labels", {}).get("severity")),
                    f"alert {rule['alert']} has a severity",
                )
                r.check(
                    bool(rule.get("annotations", {}).get("summary")),
                    f"alert {rule['alert']} has a summary",
                )
                names = check_promql(r, f"alert {rule['alert']}", rule["expr"])
                if rule["alert"] != "ApiDown":
                    r.check(
                        'job="medlink-api"' in rule["expr"],
                        f"alert {rule['alert']} is scoped to job medlink-api",
                    )
                del names
    r.check(
        set(REQUIRED_ALERTS) <= set(alerts),
        "all required alerts present",
        f"missing {sorted(set(REQUIRED_ALERTS) - set(alerts))}",
    )
    for name, req in REQUIRED_ALERTS.items():
        a = alerts.get(name)
        if not a:
            continue
        expr = " ".join(a["expr"].split())
        if req["for"]:
            r.check(
                a.get("for") == req["for"], f"alert {name} for: {req['for']}", str(a.get("for"))
            )
        for m in req["must"]:
            r.check(m in expr, f"alert {name} expr contains {m!r}")

    tpath = pdir / "alerts.test.yml"
    if tpath.exists():
        t = yaml.safe_load(tpath.read_text(encoding="utf-8"))
        r.check(t.get("rule_files") == ["alerts.yml"], "alerts.test.yml tests alerts.yml")
        firing = set()
        for case in t.get("tests", []):
            for s in case.get("input_series", []):
                check_promql(r, f"alerts.test.yml series in '{case['name']}'", s["series"])
            for art in case.get("alert_rule_test", []):
                an = art["alertname"]
                r.check(an in alerts, f"alerts.test.yml alert {an} exists")
                for e in art.get("exp_alerts", []):
                    firing.add(an)
                    r.check(
                        e.get("exp_annotations") == alerts.get(an, {}).get("annotations"),
                        f"alerts.test.yml annotations for {an} match alerts.yml",
                    )
                    want_labels = set(alerts.get(an, {}).get("labels", {}).items())
                    r.check(
                        want_labels <= set(e.get("exp_labels", {}).items()),
                        f"alerts.test.yml labels for {an} include the rule labels",
                    )
        r.check(
            set(alerts) <= firing,
            "every alert has a firing unit test",
            f"untested {sorted(set(alerts) - firing)}",
        )
    else:
        r.warn("deploy/prometheus/alerts.test.yml missing")


# --- Grafana ---------------------------------------------------------------------------------------
REQUIRED_PANELS = {
    "request rate": lambda e: "rate(http_requests_total" in e,
    "error rate": lambda e: 'status=~"5.."' in e,
    "latency p50": lambda e: (
        "histogram_quantile(0.5," in e and "http_request_duration_seconds_bucket" in e
    ),
    "latency p95": lambda e: (
        "histogram_quantile(0.95," in e and "http_request_duration_seconds_bucket" in e
    ),
    "per-stage pipeline latency": lambda e: (
        "medlink_pipeline_stage_seconds_bucket" in e and "stage" in e
    ),
    "chat status mix": lambda e: "medlink_chat_status_total" in e,
    "urgency mix": lambda e: "medlink_urgency_total" in e,
    "LLM provider mix": lambda e: "medlink_llm_provider_total" in e,
    "bookings": lambda e: "medlink_bookings_total" in e,
}


def check_grafana(r: Report, compose: dict) -> None:
    gdir = DEPLOY / "grafana"
    ds_files = sorted((gdir / "provisioning" / "datasources").glob("*.y*ml"))
    uids = set()
    for f in ds_files:
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        r.check(d.get("apiVersion") == 1, f"{rel(f)} apiVersion 1")
        for ds in d.get("datasources", []):
            uids.add(ds.get("uid"))
            if ds.get("type") == "prometheus":
                r.check(
                    ds.get("url") == "http://prometheus:9090",
                    "Grafana datasource URL is the prometheus service",
                )
                if compose:
                    r.check(
                        "prometheus" in compose.get("services", {}),
                        "datasource host is a compose service",
                    )
    r.check(bool(uids), "Grafana datasource provisioned")

    prov_files = sorted((gdir / "provisioning" / "dashboards").glob("*.y*ml"))
    paths = set()
    for f in prov_files:
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        r.check(d.get("apiVersion") == 1, f"{rel(f)} apiVersion 1")
        for p in d.get("providers", []):
            paths.add(p.get("options", {}).get("path"))
    r.check(
        "/var/lib/grafana/dashboards" in paths, "dashboard provider path matches the compose mount"
    )

    dashboards = sorted((gdir / "dashboards").glob("*.json"))
    r.check(len(dashboards) >= 1, "at least one dashboard JSON")
    for f in dashboards:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            r.check(False, f"{rel(f)} is valid JSON", str(e))
            continue
        r.check(True, f"{rel(f)} is valid JSON")
        r.check(bool(d.get("uid")) and bool(d.get("title")), f"{f.name} has uid and title")
        panels = d.get("panels", [])
        ids = [p.get("id") for p in panels]
        r.check(len(ids) == len(set(ids)), f"{f.name} panel ids are unique")
        cells = set()
        overlap = False
        for p in panels:
            g = p.get("gridPos", {})
            r.check(
                g.get("x", 0) + g.get("w", 0) <= 24,
                f"{f.name} panel '{p.get('title')}' fits the 24-column grid",
            )
            for x in range(g.get("x", 0), g.get("x", 0) + g.get("w", 0)):
                for y in range(g.get("y", 0), g.get("y", 0) + g.get("h", 0)):
                    overlap |= (x, y) in cells
                    cells.add((x, y))
            r.check(
                p.get("datasource", {}).get("uid") in uids,
                f"{f.name} panel '{p.get('title')}' uses a provisioned datasource",
            )
            for t in p.get("targets", []):
                r.check(
                    t.get("datasource", {}).get("uid") in uids,
                    f"{f.name} '{p.get('title')}' target datasource provisioned",
                )
                check_promql(r, f"{f.name} '{p.get('title')}'", t["expr"])
        r.check(not overlap, f"{f.name} panels do not overlap")
        exprs = [t["expr"] for p in panels for t in p.get("targets", [])]
        for need, pred in REQUIRED_PANELS.items():
            r.check(any(pred(e) for e in exprs), f"{f.name} has a panel for {need}")


# --- scripts ---------------------------------------------------------------------------------------
def check_scripts(r: Report) -> None:
    sh = ROOT / "scripts" / "dev.sh"
    ps = ROOT / "scripts" / "dev.ps1"
    for p in (sh, ps):
        if not r.check(p.exists(), f"{rel(p)} exists"):
            return
    sh_t, ps_t = sh.read_text(encoding="utf-8"), ps.read_text(encoding="utf-8")
    for cmd in ("up", "down", "migrate", "seed", "test", "build-kb", "train"):
        r.check(
            re.search(rf"^\s*{re.escape(cmd)}\)", sh_t, re.MULTILINE) is not None,
            f"dev.sh has '{cmd}'",
        )
        r.check(f"'{cmd}'" in ps_t, f"dev.ps1 has '{cmd}'")
    for needle in (
        "ml/src/build_kb.py",
        "ml/src/prepare_data.py",
        "ml/src/train_classifiers.py",
        "ml/eval/eval_classifier.py",
        "alembic upgrade head",
        "python -m seeds",
    ):
        r.check(needle in sh_t, f"dev.sh runs {needle}")
    for needle in (
        "ml/src/build_kb.py",
        "ml/src/prepare_data.py",
        "ml/src/train_classifiers.py",
        "ml/eval/eval_classifier.py",
        "'alembic', 'upgrade', 'head'",
        "'python', '-m', 'seeds'",
    ):
        r.check(needle in ps_t, f"dev.ps1 runs {needle}")
    bash = shutil.which("bash")
    if bash:
        res = subprocess.run([bash, "-n", str(sh)], check=False, capture_output=True, text=True)
        r.check(res.returncode == 0, "dev.sh passes bash -n", res.stderr.strip())
    else:
        r.warn("bash not found - dev.sh syntax not checked")
    if not shutil.which("pwsh"):
        r.warn("pwsh not found - dev.ps1 syntax not checked")


def main() -> int:
    global ROOT, DEPLOY, K8S
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--root", type=Path, default=ROOT, help="repository root (default: this repo)")
    args = ap.parse_args()
    ROOT = args.root.resolve()
    DEPLOY, K8S = ROOT / "deploy", ROOT / "deploy" / "k8s"
    r = Report(args.verbose)
    check_dockerfiles(r)
    compose = check_compose(r)
    check_k8s(r)
    check_prometheus(r, compose)
    check_grafana(r, compose)
    backend_metric_cross_check(r)
    check_scripts(r)
    print(f"\n{r.passed} checks passed, {len(r.failed)} failed, {len(r.warnings)} warning(s).")
    print("Static validation only: nothing was built, started or applied to a cluster.")
    return 1 if r.failed else 0


if __name__ == "__main__":
    sys.exit(main())
