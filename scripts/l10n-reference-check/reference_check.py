#!/usr/bin/env python3
"""Check Lokalise key references against source strings. Never writes to Lokalise."""
import argparse
import collections
import json
import re
import sys
from pathlib import Path

REFERENCE = re.compile(r"\[%key:([^%]+)%\]")


def apply_overrides(records, overrides):
    """Use reviewed, key-specific targets for broken source references."""
    if not isinstance(overrides, dict):
        raise ValueError("Overrides must be an object")
    result = dict(records)
    for key, override in overrides.items():
        if not isinstance(override, dict) or set(override) != {"source", "target"}:
            raise ValueError(f"Invalid override: {key}")
        record = records.get(key)
        source = record.get("source") if isinstance(record, dict) else record
        if source != override["source"] or not isinstance(source, str) or not REFERENCE.fullmatch(source):
            raise ValueError(f"Source changed or is not a whole reference: {key}")
        target = override["target"]
        if not isinstance(target, str) or target not in records:
            raise ValueError(f"Override target missing: {key}")
        translated_source = f"[%key:{target}%]"
        result[key] = dict(record, source=translated_source) if isinstance(record, dict) else translated_source
    return result


def inspect(records, project, check=False):
    """Return one report per source string containing a key reference."""
    sources = {}
    translations = {}
    for key, value in records.items():
        if isinstance(value, str):
            sources[key] = value
        elif isinstance(value, dict) and isinstance(value.get("source"), str):
            sources[key] = value["source"]
            translations[key] = value.get("sv")
        else:
            raise ValueError(f"Invalid record: {key}")

    def target(name):
        if name in sources:
            return name
        if project == "ma":
            return name.replace("::", ".")
        return name

    def token(name):
        return f"[%key:{target(name)}%]"

    edges = {
        key: [target(m.group(1)) for m in REFERENCE.finditer(source)]
        for key, source in sources.items()
    }

    def problems(key):
        result = set()
        visited = set()
        stack = [(key, frozenset())]
        while stack:
            node, ancestors = stack.pop()
            if node in ancestors:
                result.add(f"cycle: {node}")
                continue
            if node in visited:
                continue
            visited.add(node)
            if node not in sources:
                result.add(f"missing: {node}")
                continue
            stack.extend((child, ancestors | {node}) for child in edges[node])
        return sorted(result)

    report = []
    for key, source in sources.items():
        matches = list(REFERENCE.finditer(source))
        if not matches:
            continue
        whole = REFERENCE.fullmatch(source)
        issues = problems(key)
        expected = token(whole.group(1)) if whole else None
        sv = translations.get(key)
        if check:
            if not isinstance(sv, str) or not sv:
                issues.append("missing Swedish translation")
            elif whole and sv != expected:
                issues.append("whole reference differs")
            elif not whole:
                wanted = collections.Counter(token(m.group(1)) for m in matches)
                actual = collections.Counter(m.group(0) for m in REFERENCE.finditer(sv))
                if wanted != actual:
                    issues.append("inline references differ")
        report.append({
            "key": key,
            "action": "invalid" if issues else "link" if whole else "translate-with-references",
            "target": expected,
            "references": [target(m.group(1)) for m in matches],
            "issues": issues,
        })
    return report


def plan_links(records, project):
    """Plan raw Swedish links only when their dependencies are already valid."""
    checked = {row["key"]: row for row in inspect(records, project, True)}
    plan = []
    for row in checked.values():
        if row["action"] != "invalid" or not row["target"]:
            continue
        key = row["key"]
        record = records[key]
        if not isinstance(record, dict):
            continue
        # A broken source graph cannot be repaired by changing the translation.
        pending = list(row["references"])
        seen = set()
        valid = True
        while pending:
            target = pending.pop()
            if target == key or target not in records:
                valid = False
                break
            if target in seen:
                continue
            seen.add(target)
            value = records[target]
            if not isinstance(value, dict) or not isinstance(value.get("sv"), str) or not value["sv"]:
                valid = False
                break
            dependency = checked.get(target)
            if dependency:
                if dependency["issues"]:
                    valid = False
                    break
                pending.extend(dependency["references"])
        if valid and not any(issue.startswith(("missing:", "cycle:")) for issue in row["issues"]):
            plan.append({"key": key, "before": record.get("sv"), "translation": row["target"]})
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", choices=("ha", "ma"), required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Also compare raw Swedish references")
    mode.add_argument("--plan-links", action="store_true", help="Output safe link changes for review; never writes")
    parser.add_argument("--reference-overrides", type=Path, help="Reviewed key-specific source reference corrections")
    parser.add_argument("input", type=Path, help="JSON object of key to source or {source, sv}")
    args = parser.parse_args()
    try:
        records = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(records, dict):
            raise ValueError("Input must be a JSON object")
        if args.reference_overrides:
            records = apply_overrides(records, json.loads(args.reference_overrides.read_text(encoding="utf-8")))
        report = plan_links(records, args.project) if args.plan_links else inspect(records, args.project, args.check)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 0 if args.plan_links else int(any(row["issues"] for row in report))


if __name__ == "__main__":
    sys.exit(main())
