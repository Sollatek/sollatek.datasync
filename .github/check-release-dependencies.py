#!/usr/bin/env python3
"""Check reviewed dependency inputs before building a release artifact."""

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


REVIEW = ".github/release-dependency-review.json"
MANIFESTS = {
    ".dockerignore", "cargo.lock", "cargo.toml", "global.json", "go.mod", "go.sum", "go.work", "go.work.sum",
    "nuget.config", "package.json", "package-lock.json", "npm-shrinkwrap.json",
    "packages.lock.json", "pnpm-lock.yaml", "pom.xml", "requirements.txt",
    "rust-toolchain.toml", "yarn.lock",
}
IMAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*@sha256:[0-9a-f]{64}")
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
OS_PACKAGE_CHANGE = re.compile(
    r"\b(?:apk(?:\s+--\S+)*\s+(?:add|upgrade)|apt(?:-get)?(?:\s+-\S+)*\s+(?:install|upgrade|dist-upgrade)"
    r"|(?:micro|t)?dnf\s+(?:install|upgrade|update)|yum\s+(?:install|upgrade|update))\b"
)


def git(*args):
    return subprocess.check_output(["git", *args])


def dependency_inputs(extra_files):
    entries = {}
    tracked = set()
    for entry in git("ls-tree", "-r", "-z", "HEAD").split(b"\0"):
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        mode, kind, object_id = metadata.decode("ascii").split()
        path = raw_path.decode("utf-8")
        tracked.add(path)
        basename = PurePosixPath(path).name.lower()
        if (
            path in extra_files or basename in MANIFESTS or "dockerfile" in basename
            or basename.endswith((".csproj", ".fsproj", ".props", ".targets"))
            or path.startswith((".build-policy/", ".mvn/"))
            or basename.startswith("build-inputs.json")
        ):
            if kind != "blob" or mode == "120000":
                raise ValueError(f"Dependency input {path} must be a tracked regular file.")
            entries[path] = object_id
    if missing := extra_files.difference(tracked):
        raise ValueError("Missing tracked dependency inputs: " + ", ".join(sorted(missing)))
    if not entries:
        raise ValueError("No build dependency manifests were found at HEAD.")
    if subprocess.run(["git", "diff", "--quiet", "HEAD", "--", *entries]).returncode != 0:
        raise ValueError("Dependency files in the working tree differ from the checked-out revision.")
    return entries


def docker_images(dockerfiles, overrides, local_images):
    images = set()
    for dockerfile in dockerfiles:
        arguments = {}
        stages = set()
        text = Path(dockerfile).read_text(encoding="utf-8-sig")
        logical_lines = re.sub(r"\\[ \t]*\n", " ", text).splitlines()
        for line in logical_lines:
            fields = line.split(maxsplit=1)
            if not fields or fields[0].startswith("#"):
                continue
            instruction = fields[0].upper()
            value = fields[1] if len(fields) == 2 else ""
            if instruction == "ARG":
                name, _, default = value.partition("=")
                arguments[name.strip()] = overrides.get(name.strip(), default.strip())
            command = value
            if instruction == "RUN" and value.startswith("["):
                command = " ".join(json.loads(value))
            if instruction == "RUN" and OS_PACKAGE_CHANGE.search(command):
                raise ValueError(
                    f"{dockerfile} installs or upgrades OS packages during the build. "
                    "Resolve and scan those packages before building and make the recipe consume the reviewed inputs."
                )
            needed = []
            if instruction == "FROM":
                tokens = value.split()
                if not tokens:
                    raise ValueError(f"Missing FROM image in {dockerfile}.")
                if tokens[0].startswith("--platform="):
                    tokens.pop(0)
                if not tokens:
                    raise ValueError(f"Missing FROM image in {dockerfile}.")
                needed.append(tokens[0])
            elif instruction in ("COPY", "ADD"):
                # COPY can read from a registry image as well as a previous stage.
                needed.extend(re.findall(r"(?:^|\s)--from=([^\s]+)", value))
            for reference in needed:
                reference = VARIABLE.sub(lambda match: arguments.get(match.group(1) or match.group(2), ""), reference)
                if reference.lower() in stages or reference in local_images or reference == "scratch" or reference.isdecimal():
                    continue
                if not IMAGE.fullmatch(reference):
                    raise ValueError(f"{dockerfile} must use a digest-pinned external image: {reference!r}.")
                images.add(reference)
            if instruction == "FROM" and len(tokens) == 3 and tokens[1].lower() == "as":
                stages.add(tokens[2].lower())
    return sorted(images)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Run --fingerprint with the build's existing arguments and add the resulting review "
        "under reviews in .github/release-dependency-review.json. A maintainer records official "
        "sources, compatible stable versions, license terms and migration findings for that fingerprint.",
    )
    parser.add_argument("--source", help="The exact expected Git commit.")
    parser.add_argument("--file", action="append", default=[], help="Additional tracked dependency input.")
    parser.add_argument("--dockerfile", action="append", default=[])
    parser.add_argument("--build-arg", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--local-image", action="append", default=[], help="An input image built later in the same workflow.")
    parser.add_argument("--images-file", type=Path, help="Write the validated digest-pinned images here.")
    parser.add_argument("--fingerprint", action="store_true", help="Print review inputs for a maintainer without approving them.")
    args = parser.parse_args()
    revision = git("rev-parse", "HEAD").decode("ascii").strip()
    if args.source and revision != args.source:
        raise ValueError(f"Checked-out revision {revision} does not match {args.source}.")
    overrides = dict(argument.split("=", 1) for argument in args.build_arg)
    entries = dependency_inputs(set(args.file + args.dockerfile))
    images = docker_images(args.dockerfile, overrides, set(args.local_image))
    evidence = {"files": entries, "externalImages": images}
    fingerprint = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if args.fingerprint:
        template = {"schemaVersion": 1, "reviews": {fingerprint: {
            "reviewedBy": "", "reviewedOn": "", "sources": [],
            "versions": "", "licenses": "", "migration": "",
        }}}
        print(json.dumps({"sourceCommit": revision, "dependencyInputsSha256": fingerprint,
                          **evidence, "reviewPath": REVIEW, "reviewTemplate": template}, indent=2))
        return
    try:
        # Use the committed record so an untracked or modified receipt cannot approve a release.
        review = json.loads(git("show", f"HEAD:{REVIEW}"))
        record = review["reviews"][fingerprint]
        if review["schemaVersion"] != 1 or any(
            not isinstance(record[key], str) or not record[key].strip()
            for key in ("reviewedBy", "reviewedOn", "versions", "licenses", "migration")
        ):
            raise ValueError("Incomplete review receipt.")
        if not isinstance(record["sources"], list) or not record["sources"] or any(
            not isinstance(url, str) or not re.fullmatch(r"https://[^\s]+", url)
            for url in record["sources"]
        ):
            raise ValueError("Official source links are required.")
        if date.fromisoformat(record["reviewedOn"]) > date.today():
            raise ValueError("Review date is in the future.")
    except (subprocess.CalledProcessError, KeyError, TypeError, ValueError):
        raise ValueError(
            f"No complete dependency review in committed {REVIEW} for {fingerprint}. "
            "Use --fingerprint with the same build inputs. Have the maintainer record the stable-version "
            "and compatibility review, license and entitlement findings, migration outcome and official sources "
            "under reviews[dependencyInputsSha256] before running the build."
        ) from None
    if args.images_file:
        args.images_file.write_text("".join(image + "\n" for image in images), encoding="utf-8")
    print(f"Reviewed release dependencies {fingerprint} for source {revision} ({len(entries)} inputs).")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))