"""Static checks for Compose and Docker build inputs."""
import re
import shlex

import yaml


def check_image(ref, report, options, line=None, context="image"):
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f"invalid {context}")
    ref = ref.strip()
    if ref in options.local_image:
        return
    name, _, digest = ref.partition("@")
    if re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        return
    tag = name.split("/")[-1].partition(":")[2]
    if "@" in ref:
        reason = "invalid or unresolved SHA-256 digest"
    elif options.require_digest:
        reason = "SHA-256 digest required"
    elif "$" in tag or ("$" in name and not tag):
        reason = "unresolved image version"
    elif not tag:
        reason = "missing image tag"
    elif not re.fullmatch(r"v?\d+\.\d+" + (r"(?:\.\d+)?" if options.allow_minor else r"\.\d+")
                          + r"(?:[-_][A-Za-z0-9][A-Za-z0-9_.-]*)?", tag):
        reason = "floating or incomplete tag"
    else:
        return
    report(context, ref, reason, line)


def dockerfile(source, report, options):
    stages = {"scratch"}
    started = False
    args = {}
    pending = ""
    escape = "\\"
    for number, raw in enumerate(source.splitlines(), 1):
        part = raw.strip()
        if not part or part.startswith("#"):
            if match := re.fullmatch(r"#\s*syntax\s*=\s*(\S+)", part, re.I):
                check_image(match[1], report, options, number, "syntax")
            if match := re.fullmatch(r"#\s*escape\s*=\s*([\\`])", part, re.I):
                escape = match[1]
            continue
        if not pending:
            start = number
        if part.endswith(escape):
            pending += part[:-1]
            continue
        instruction, *rest = (pending + part).split(None, 1)
        pending = ""
        op = instruction.upper()
        body = rest[0] if rest else ""
        if op == "ARG" and not started:
            key, sep, value = body.partition("=")
            if sep:
                args[key.strip()] = value.strip().strip("\"'")
            continue
        if op == "FROM":
            words = shlex.split(body)
            while words and words[0].startswith("--"):
                words.pop(0)
            if not words:
                raise ValueError(f"missing FROM image on line {start}")
            ref = re.sub(r"\$\{(\w+)\}|\$(\w+)",
                         lambda m: args.get(m[1] or m[2], m[0]), words[0])
            if ref.lower() not in stages:
                check_image(ref, report, options, start, op)
            started = True
            if len(words) >= 3 and words[1].lower() == "as":
                stages.add(words[2].lower())
        elif op in ("COPY", "ADD", "RUN"):
            for flag in body.split():
                if not flag.startswith("--"):
                    break
                if flag.startswith("--mount="):
                    flag = flag[len("--mount="):]
                elif flag.startswith("--from="):
                    flag = flag[2:]
                else:
                    continue
                for field in flag.split(","):
                    if field.startswith("from="):
                        ref = field[5:].strip("\"'")
                        if not ref.isdigit() and ref.lower() not in stages:
                            check_image(ref, report, options, start, op)
    if pending:
        raise ValueError("unfinished line continuation")


def compose(source, report, options):
    doc = yaml.safe_load(source)
    services = doc.get("services", {})
    for name, service in services.items():
        ref = service.get("image")
        policy = service.get("pull_policy")
        if ref is not None and policy not in ("build", "never"):
            if not service.get("build") or policy is not None:
                check_image(ref, report, options, context=f"services.{name}.image")
        build = service.get("build")
        if isinstance(build, dict):
            if "dockerfile_inline" in build:
                dockerfile(build["dockerfile_inline"], report, options)
            contexts = build.get("additional_contexts", {})
            values = contexts.values() if isinstance(contexts, dict) else (
                item.partition("=")[2] for item in contexts)
            for value in values:
                if value.startswith("docker-image://"):
                    check_image(value.removeprefix("docker-image://"), report, options,
                                context=f"services.{name}.build.additional_contexts")
        for volume in service.get("volumes", []):
            if isinstance(volume, dict) and volume.get("type") == "image":
                check_image(volume["source"], report, options, context=f"services.{name}.volumes")
