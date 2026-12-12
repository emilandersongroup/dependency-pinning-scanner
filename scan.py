#!/usr/bin/env python3
"""Report unpinned external images and declared package dependencies."""
import argparse
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import yaml

import images
import packages


SKIP = {".git", ".hg", ".svn", ".venv", "venv", "node_modules", "vendor",
        "__pycache__", ".tox", ".nox", ".yarn"}
MANIFESTS = {
    "package.json": packages.javascript_php,
    "composer.json": lambda src, report: packages.javascript_php(src, report, php=True),
    "pyproject.toml": packages.python_project,
    "uv.lock": packages.uv_lock,
    "pipfile": packages.python_project,
    "cargo.toml": packages.cargo,
    "go.mod": packages.go_mod,
    "pom.xml": packages.maven,
    "directory.packages.props": packages.dotnet,
}


def scanner(path):
    name = path.name.lower()
    if re.fullmatch(r"(?:(?:docker|podman)[-_])?compose(?:[._-].+)?\.ya?ml", name):
        return images.compose
    if re.fullmatch(r"(?:.*[._-])?(?:dockerfile|containerfile)(?:[._-].+)?", name) and not name.endswith(".dockerignore"):
        return images.dockerfile
    if (re.fullmatch(r"(?:.*[._-])?(?:requirements|constraints)(?:[._-].+)?\.(?:in|txt)", name)
            or (path.parent.name.lower() in {"requirements", "constraints"}
                and name.endswith((".in", ".txt")))):
        return packages.requirements
    if name.endswith(".py.lock"):
        return packages.uv_lock
    if name.endswith(".py"):
        return packages.uv_script
    if name.endswith((".csproj", ".fsproj", ".vbproj")):
        return packages.dotnet
    return MANIFESTS.get(name)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("path", type=Path, nargs="?", default=Path("."))
    cli.add_argument("--local-image", action="append", default=[], metavar="REF",
                     help="ignore this exact local image reference (repeatable)")
    policy = cli.add_mutually_exclusive_group()
    policy.add_argument("--allow-minor", action="store_true", help="also accept x.y image tags")
    policy.add_argument("--require-digest", action="store_true", help="require SHA-256 image digests")
    output = cli.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="write a JSON report (default)")
    output.add_argument("--text", dest="json", action="store_false", help="write a plain text report")
    cli.set_defaults(json=True)
    options = cli.parse_args(argv)
    root = options.path
    findings, errors = [], []
    count = 0

    def walk_error(exc):
        errors.append({"file": exc.filename, "error": exc.strerror})

    def candidates():
        if root.is_symlink():
            errors.append({"file": str(root), "error": "symlink target excluded"})
        elif root.is_file():
            yield root
        else:
            for directory, dirs, files in os.walk(root, onerror=walk_error):
                dirs[:] = sorted(set(dirs) - SKIP)
                for name in sorted(files):
                    yield Path(directory) / name

    for path in candidates():
        check = scanner(path)
        if check is None:
            continue
        display = str(path.relative_to(root)) if path != root else path.name

        def report(name, value, reason, line=None):
            if isinstance(value, str) and ("://" in value or "git@" in value):
                value = "<remote URL>"
            findings.append({"file": display, "line": line, "dependency": name,
                             "reference": value, "reason": reason})

        try:
            if path.is_symlink() or not path.is_file():
                errors.append({"file": display, "error": "expected regular file"})
                continue
            if check is packages.uv_script:
                with path.open("rb") as script:
                    if not any(line.rstrip().removeprefix(b"\xef\xbb\xbf") == b"# /// script"
                               for line in script):
                        continue
                    script.seek(0)
                    check(script.read().decode("utf-8-sig"), report)
            else:
                source = path.read_text(encoding="utf-8-sig")
                if check in (images.dockerfile, images.compose):
                    check(source, report, options)
                else:
                    check(source, report)
            count += 1
        except (OSError, ValueError, TypeError, AttributeError, LookupError, RecursionError,
                yaml.YAMLError, ET.ParseError) as exc:
            # Parser messages may include source lines containing credentials.
            errors.append({"file": display, "error": f"cannot scan file ({type(exc).__name__})"})
    if not count and not errors:
        errors.append({"file": str(root), "error": "no supported files found"})
    if options.json:
        print(json.dumps(dict(scanned=count, findings=findings, errors=errors), indent=2))
    else:
        for item in findings:
            location = item["file"] + (f":{item['line']}" if item["line"] else "")
            print(f"{location}: {item['dependency']} {item['reference'] or '(unspecified)'}"
                  f" — {item['reason']}")
        for item in errors:
            print(f"ERROR {item['file']}: {item['error']}")
        print(f"Scanned {count} files, {len(findings)} unpinned, {len(errors)} errors")
    return 2 if errors else int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
