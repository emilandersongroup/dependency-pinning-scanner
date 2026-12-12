"""Exercise recursive discovery and default JSON output through the CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

TESTS = Path(__file__).resolve().parent
FIXTURES = TESTS / "fixtures"
EXPECTED = {
    "dotnet/App.csproj": ["Newtonsoft.Json"],
    "dotnet/App.fsproj": ["Newtonsoft.Json"],
    "dotnet/App.vbproj": ["Newtonsoft.Json"],
    "dotnet/central/Directory.Packages.props": ["Serilog"],
    "go/go.mod": ["github.com/google/uuid"],
    "java/pom.xml": ["junit:junit"],
    "node/package.json": ["lodash", "typescript"],
    "oci/Containerfile": ["node:latest", "busybox"],
    "oci/Dockerfile": ["python:3.12", "registry.example.org:5000/tools:edge"],
    "oci/compose.yml": ["redis", "postgres:${DB_TAG}"],
    "oci/docker-compose.yaml": ["nginx@sha256:abc", "alpine:latest", "busybox:stable"],
    "php/composer.json": ["monolog/monolog"],
    "python/Pipfile": ["flask", "ruff"],
    "python/constraints.in": ["idna"],
    "python/pyproject.toml": ["httpx", "pytest"],
    "python/requirements.txt": ["requests", "urllib3", "certifi"],
    "uv/pyproject.toml": ["requests", "pytest", "mypy", "urllib3", "setuptools", "idna", "plugin"],
    "uv/uv.lock": ["urllib3", "plugin"],
    "uv/task.py": ["rich"],
    "rust/Cargo.toml": ["serde", "clap"],
}


class FixtureTests(unittest.TestCase):
    def scan_directory(self, directory, status):
        root = FIXTURES / directory
        paths = [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]
        self.assertCountEqual(paths, EXPECTED.keys())
        binary = os.environ.get("SCANNER_BINARY")
        command = [binary] if binary else [sys.executable, str(TESTS.parent / "scan.py")]
        result = subprocess.run(
            [*command, str(root)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, status, result.stderr or result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["scanned"], len(EXPECTED))
        return report["findings"]

    def test_pinned_and_local(self):
        self.assertEqual(self.scan_directory("pinned", 0), [])

    def test_unpinned(self):
        actual = []
        for finding in self.scan_directory("unpinned", 1):
            path = Path(finding["file"]).as_posix()
            key = "reference" if path.startswith("oci/") else "dependency"
            actual.append((path, finding[key]))
        expected = [(path, item) for path, items in EXPECTED.items() for item in items]
        self.assertCountEqual(actual, expected)
