import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import scan


class TestScan(unittest.TestCase):
    def run_scan(self, files, *args, status=1):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = scan.main([tmp, *args])
            self.assertEqual(code, status, out.getvalue())
            return json.loads(out.getvalue())

    def test_output_flags(self):
        files = {"Dockerfile": "FROM redis"}
        self.assertEqual(self.run_scan(files), self.run_scan(files, "--json"))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = scan.main([str(Path(__file__).resolve().parents[1] / "pyproject.toml"), "--text"])
        self.assertEqual(code, 0)
        self.assertIn("Scanned 1 files", out.getvalue())

    def refs(self, *args, **kwargs):
        return [x["reference"] for x in self.run_scan(*args, **kwargs)["findings"]]

    def test_build(self):
        self.assertEqual(self.refs({"app/Containerfile": """
ARG BASE=python:3.12.4-slim
FROM --platform=$BUILDPLATFORM \
    ${BASE} AS builder
FROM scratch
COPY --from=builder /a /a
COPY --from=0 /b /b
COPY --from=registry:5000/org/tool /c /c
RUN --mount=type=bind,from=alpine:edge,target=/mnt true
FROM builder
FROM $UNKNOWN
"""}), ["registry:5000/org/tool", "alpine:edge", "$UNKNOWN"])

    def test_tags(self):
        refs = ["node", "node:latest", "node:22", "node:22.3", "node:22.x", "node:stable",
                "node@sha256:abc", "node:22.3.4-alpine3.20", "node:latest@sha256:" + "a"*64]
        files = {"Dockerfile.prod": "\n".join("FROM " + r for r in refs)}
        self.assertEqual(self.refs(files), refs[:7])
        self.assertEqual(self.refs(files, "--allow-minor"), refs[:3] + refs[4:7])
        self.assertEqual(self.refs(files, "--require-digest"), refs[:-1])

    def test_compose(self):
        files = {"compose.yml": """
services:
  app: {build: ., image: app:latest}
  local: {image: myapp, pull_policy: never}
  another: {image: myapp:dev}
  db: {image: postgres}
  remote: {build: ., image: x:main, pull_policy: always}
  inline:
    build:
      dockerfile_inline: |
        FROM ubuntu
      additional_contexts: [base=docker-image://alpine, app=service:app]
  mapped:
    build:
      additional_contexts: {base: docker-image://busybox}
""", "docker-compose.override.yaml": 'services: {api: {image: "api:${TAG}"}}'}
        self.assertEqual(self.refs(files, "--local-image", "myapp:dev"),
                         ["postgres", "x:main", "ubuntu", "alpine", "busybox", "api:${TAG}"])

    def test_requirements(self):
        result = self.run_scan({"requirements/dev.txt": """
# test
-r other.txt
-e ./path
requests[socks]==2.3.4 ; python_version >= "3.9"
a==1.0 \\
  --hash=sha256:abc
b==1.*
c>=1
d
e @ git+https://example.org/repo@main
f @ git+https://example.org/repo@""" + "a"*40})
        self.assertEqual([x["line"] for x in result["findings"]], [8, 9, 10, 11])

    def test_python(self):
        result = self.run_scan({"pyproject.toml": """
[project]
dependencies=["a==1", "b~=2.0"]
[project.optional-dependencies]
dev=["c"]
[build-system]
requires=["setuptools"]
[tool.poetry.dependencies]
python="^3.11"
d="1.2.3"
e="^1"
f={path="."}
""", "Pipfile": '[packages]\ng="*"\nh="==1.2.3"'})
        self.assertEqual([x["dependency"] for x in result["findings"]],
                         ["g", "b", "setuptools", "c", "e"])

    def test_packages(self):
        result = self.run_scan({
            "package.json": json.dumps({"dependencies": {"a": "workspace:*", "b": "file:.",
                "c": "1.2.3-beta.2", "d": "^1.2.3"}, "peerDependencies": {"e": "*"},
                "devDependencies": {"f": "latest"}, "optionalDependencies": {"g": "~1.2.3"}}),
            "vendor/package.json": "bad",
            "composer.json": '{"require":{"php":">=8","a/b":"^1.2","c/d":"1.2.3"}}',
            "Cargo.toml": '[dependencies]\na="1.2.3"\nb="=1.2.3"\nc={path="."}',
            "go.mod": "require (\n a v1.0.0\n b latest\n)\nreplace a => ./a",
            "app.csproj": '<Project><PackageReference Include="x" Version="[1.2.3]"/>'
                          '<PackageReference Include="y" Version="1.*"/></Project>'})
        self.assertEqual(result["scanned"], 5)
        self.assertCountEqual([x["dependency"] for x in result["findings"]],
                              ["d", "e", "f", "g", "a/b", "a", "b", "y"])

    def test_failures_and_success(self):
        files = {"package.json": "{", "compose.yaml": "services: [", "Dockerfile": "FROM redis"}
        result = self.run_scan(files, status=2)
        self.assertEqual(len(result["errors"]), 2)
        self.assertEqual(len(result["findings"]), 1)
        self.run_scan({"README.md": ""}, status=2)
        self.run_scan({"prod.Dockerfile": "FROM redis:7.2.1"}, status=0)

    def test_maven(self):
        files = {"pom.xml": """<project xmlns="http://maven.apache.org/POM/4.0.0">
          <properties><release>2.1.0.Final</release></properties>
          <dependencies>
            <dependency><version>${release}</version></dependency>
            <dependency><version>1.0-SNAPSHOT</version></dependency>
            <dependency><version>[1.0,2)</version></dependency>
          </dependencies></project>"""}
        self.assertEqual(self.refs(files), ["1.0-SNAPSHOT", "[1.0,2)"])

    def test_uv_sources(self):
        result = self.run_scan({"pyproject.toml": """
[project]
dependencies = ["private", "wheel", "multi", "floating==1.0"]
[tool.uv.sources]
private = {index="internal"}
wheel = {url="https://example.org/file.whl#sha256:HASH"}
multi = [{path="lib", marker="sys_platform == 'win32'"}]
floating = {git="https://example.org/repo", rev="abc"}
""".replace("sha256:HASH", "sha256=" + "a"*64)})
        self.assertCountEqual([f["dependency"] for f in result["findings"]],
                              ["private", "multi", "floating"])

    def test_script_lock(self):
        files = {"example.py": "print('no metadata')", "example.py.lock": """
version = 1
[[package]]
name = "wheel"
source = {url="https://example.org/file.whl"}
wheels = [{hash="sha256:HASH"}]
[[package]]
name = "archive"
source = {url="https://example.org/file.tar.gz"}
""".replace("HASH", "b"*64)}
        result = self.run_scan(files)
        self.assertEqual(result["scanned"], 1)
        self.assertEqual([f["dependency"] for f in result["findings"]], ["archive"])

    def test_invalid_uv(self):
        result = self.run_scan({"uv.lock": "[[package", "bad.py": "# /// script\n"}, status=2)
        self.assertEqual(len(result["errors"]), 2)
