"""Check package declarations and resolved uv sources."""
import json
import re
import tomllib
import xml.etree.ElementTree as ET

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

VERSION = r"v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
COMMIT = r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})"
LOCAL = ("file:", "./", "../", "/", "workspace:", "link:", "portal:")


def remote_pin(url):
    return url.startswith(LOCAL) or re.search(
        rf"(?:[@#]{COMMIT}(?:#.*)?|#sha256=[a-fA-F0-9]{{64}})$", url)


def python_requirement(value, report, line=None, replaced=()):
    req = Requirement(value)
    if canonicalize_name(req.name) in replaced:
        return
    if req.url:
        if not remote_pin(req.url):
            report(req.name, "remote URL", "use a full commit or SHA-256 hash", line)
    elif not any(spec.operator in ("==", "===") and "*" not in spec.version
                 for spec in req.specifier):
        report(req.name, str(req.specifier), "expected == with an exact version", line)


def requirements(source, report):
    pending = ""
    for number, raw in enumerate(source.splitlines(), 1):
        if not pending:
            start = number
        value = pending + raw.strip()
        if value.endswith("\\"):
            pending = value[:-1] + " "
            continue
        pending = ""
        value = re.split(r"\s+(?:#|--)", value, maxsplit=1)[0].strip()
        value = re.sub(r"^(?:-e\s+|--editable[= ])", "", value)
        if not value or value.startswith(("#", "-", *LOCAL)):
            continue
        if "://" in value and not re.match(r"^[\w.\[\],-]+\s*@", value):
            if not remote_pin(value):
                report("remote requirement", "URL", "use a full commit or SHA-256 hash", start)
        else:
            python_requirement(value, report, start)
    if pending:
        raise ValueError("unfinished requirement")


def uv_sources(settings, report):
    """Return names whose source replaces the normal registry requirement."""
    replaced = set()
    for name, sources in settings.get("sources", {}).items():
        if isinstance(sources, dict):
            sources = [sources]
        for source in sources:
            if "git" in source:
                if not re.fullmatch(COMMIT, source.get("rev", "")):
                    report(name, "git", "expected a full Git commit in uv sources")
            elif "url" in source:
                if not remote_pin(source["url"]):
                    report(name, "remote URL", "expected a SHA-256 hash in uv sources")
            elif "path" not in source and not source.get("workspace"):
                continue  # An alternate index still requires an exact version.
            if not any(key in source for key in ("marker", "extra", "group")):
                replaced.add(canonicalize_name(name))
    return replaced


def uv_dependencies(doc, report):
    settings = doc.get("tool", {}).get("uv", {})
    replaced = uv_sources(settings, report)
    project = doc.get("project", {})
    groups = [project.get("dependencies", []), doc.get("build-system", {}).get("requires", []),
              *project.get("optional-dependencies", {}).values(),
              *doc.get("dependency-groups", {}).values(),
              settings.get("dev-dependencies", [])]
    for group in groups:
        for item in group:
            if isinstance(item, dict) and "include-group" in item:
                continue
            python_requirement(item, report, replaced=replaced)
    for key in ("constraint-dependencies", "build-constraint-dependencies",
                "override-dependencies"):
        for value in settings.get(key, []):
            for item in value["dependencies"] if isinstance(value, dict) else [value]:
                python_requirement(item, report)


def uv_script(source, report):
    lines = source.splitlines()
    starts = [i for i, line in enumerate(lines) if line.rstrip() == "# /// script"]
    if not starts:
        return False
    if len(starts) != 1:
        raise ValueError("multiple script metadata blocks")
    metadata = []
    for line in lines[starts[0] + 1:]:
        if line.rstrip() == "# ///":
            doc = tomllib.loads("\n".join(metadata))
            uv_dependencies({"project": doc, "tool": doc.get("tool", {})}, report)
            return True
        if line != "#" and not line.startswith("# "):
            break
        metadata.append(line[2:])
    raise ValueError("unterminated script metadata")


def uv_lock(source, report):
    doc = tomllib.loads(source)
    if not isinstance(doc.get("package", []), list) or not ("package" in doc or "version" in doc):
        raise ValueError("invalid uv lockfile")
    for package in doc.get("package", []):
        name = package["name"]
        origin = package["source"]
        if any(key in origin for key in ("virtual", "editable", "directory", "path", "workspace")):
            continue
        if "git" in origin:
            if not re.fullmatch(COMMIT, origin["git"].partition("#")[2]):
                report(name, "git", "expected a resolved Git commit in lockfile")
        elif "url" in origin:
            artifacts = [package.get("sdist", {}), *package.get("wheels", [])]
            if not remote_pin(origin["url"]) and not any(
                    re.fullmatch(r"sha256:[0-9a-fA-F]{64}", item.get("hash", ""))
                    for item in artifacts):
                report(name, "remote URL", "expected a SHA-256 hash in lockfile")
        elif "registry" in origin:
            version = package.get("version", "")
            try:
                Version(version)
            except InvalidVersion:
                report(name, version, "expected an exact locked Python version")
        else:
            raise ValueError("unrecognized lockfile source")


def python_project(source, report):
    doc = tomllib.loads(source)
    uv_dependencies(doc, report)
    poetry = doc.get("tool", {}).get("poetry", {})
    pipfile = {k: doc[k] for k in ("packages", "dev-packages") if k in doc}
    for section in [pipfile, poetry, *poetry.get("group", {}).values()]:
        for key in ("packages", "dev-packages", "dependencies", "dev-dependencies"):
            for name, value in section.get(key, {}).items():
                if name == "python" and section is not pipfile:
                    continue
                for spec in value if isinstance(value, list) else [value]:
                    if isinstance(spec, dict):
                        if "path" in spec:
                            continue
                        if "git" in spec or "url" in spec:
                            if not re.fullmatch(COMMIT, spec.get("rev", spec.get("ref", ""))):
                                report(name, "remote URL", "expected a full commit")
                            continue
                        spec = spec.get("version", "*")
                    if section is not pipfile and spec[:1].isdigit():
                        spec = "==" + spec
                    if spec.startswith("=="):
                        python_requirement(name + spec.replace(" ", ""), report)
                    else:
                        report(name, spec, "expected exact version")


def javascript_php(source, report, php=False):
    doc = json.loads(source)
    keys = ("require", "require-dev") if php else (
        "dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
    for key in keys:
        for name, value in doc.get(key, {}).items():
            if php and (name in ("php", "php-64bit", "composer-plugin-api", "composer-runtime-api")
                        or name.startswith(("ext-", "lib-"))):
                continue
            spec = value.rsplit("@", 1)[-1] if value.startswith("npm:") else value
            if not (remote_pin(value) or re.fullmatch(r"=?\s*" + VERSION, spec)):
                report(name, value, f"{key} requires an exact version")


def cargo(source, report):
    doc = tomllib.loads(source)
    for section in [doc, doc.get("workspace", {}), *doc.get("target", {}).values()]:
        for key in ("dependencies", "dev-dependencies", "build-dependencies"):
            for name, value in section.get(key, {}).items():
                if isinstance(value, dict):
                    if "path" in value or value.get("workspace"):
                        continue
                    if "git" in value:
                        if not re.fullmatch(COMMIT, value.get("rev", "")):
                            report(name, "git", "expected a full rev")
                        continue
                    value = value.get("version", "")
                if not re.fullmatch(r"=\s*" + VERSION, value):
                    report(name, value, "Cargo requires = for an exact version")


def go_mod(source, report):
    block = None
    for line, raw in enumerate(source.splitlines(), 1):
        words = raw.partition("//")[0].split()
        if not words:
            continue
        if words == [")"]:
            block = None
            continue
        directive = block or words.pop(0)
        if words == ["("]:
            block = directive
            continue
        if directive == "replace":
            words = words[words.index("=>") + 1:]
            if words[0].startswith(LOCAL):
                continue
        elif directive != "require":
            continue
        version = words[1] if len(words) > 1 else ""
        if not version.startswith("v") or not re.fullmatch(VERSION, version):
            report(words[0], version, "expected a Go module version", line)


def dotnet(source, report):
    for item in ET.fromstring(source).iter():
        kind = item.tag.split("}")[-1]
        if kind not in ("PackageReference", "PackageVersion", "GlobalPackageReference"):
            continue
        fields = {child.tag.split("}")[-1]: child.text for child in item}
        fields.update(item.attrib)
        value = fields.get("VersionOverride", fields.get("Version"))
        if value is None and kind == "PackageReference":
            continue  # May be centrally managed in Directory.Packages.props.
        if not re.fullmatch(r"\[" + VERSION + r"\]", value or ""):
            report(fields.get("Include", fields.get("Update", kind)), value,
                   "use [x.y.z] for an exact NuGet version")


def maven(source, report):
    root = ET.fromstring(source)
    for element in root.iter():
        element.tag = element.tag.split("}")[-1]
    properties = {node.tag: node.text or "" for node in root.findall("properties/*")}
    for dep in root.findall(".//dependencies/dependency"):
        version = dep.findtext("version")
        if version is None:
            continue  # Inherited or managed version.
        version = version.strip()
        if match := re.fullmatch(r"\$\{([^}]+)\}", version):
            version = properties.get(match[1], version).strip()
        if not re.fullmatch(r"(?:\d+[\w.\-]*|\[\d+[\w.\-]*\])", version) or "SNAPSHOT" in version.upper():
            name = f"{dep.findtext('groupId')}:{dep.findtext('artifactId')}"
            report(name, version, "expected a fixed Maven release")
