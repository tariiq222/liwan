"""Dedicated staging web publisher from pristine main or its controller archive.

No release tags, ordinary image tags, package creation, deployment or retry path.
Every subprocess receives an allowlisted environment; secret-bearing transports
are fixed-origin HTTPS or Docker password stdin and never execute candidate code.
"""
from __future__ import annotations

# Direct execution pins imports to pristine main before qualification, then its
# controller archive; imports never resolve through the candidate cwd.
import sys
from pathlib import Path
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import base64
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import tempfile
import time

from deploy.ci.lib import web_evidence
from deploy.ci.lib.web_candidate import validate_source

HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
IMAGE = re.compile(r"ghcr\.io/tariiq222/liwan-web@sha256:[0-9a-f]{64}")
PACKAGES = {"liwan-web", "liwan-release"}
MEDIA = {"application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def positive(value):
    return type(value) is int and 0 < value <= 9007199254740991


def object_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError("invalid JSON constant")))
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("invalid publisher JSON") from None
    require(isinstance(value, dict), "publisher JSON must be an object")
    return value


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def context(env):
    expected = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "tariiq222/liwan",
                "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                "RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_RUN_ATTEMPT": "1"}
    require(all(env.get(key) == value for key, value in expected.items()), "untrusted publisher context")
    sha, approved, tree = (env.get(key, "") for key in
                           ("GITHUB_SHA", "APPROVED_MAIN_SHA", "APPROVED_CANDIDATE_TREE"))
    require(HEX40.fullmatch(sha) and approved == sha and HEX40.fullmatch(tree), "owner inputs differ")
    raw = env.get("GITHUB_RUN_ID", "")
    require(re.fullmatch(r"[1-9][0-9]{0,15}", raw) and positive(int(raw)), "invalid publication run")
    return int(raw)


def check_evidence(value, env):
    run_id = context(env)
    require(isinstance(value, dict) and set(value) == {"source", "checkoutCommit", "mainCi", "webCi"},
            "invalid publisher evidence")
    source = validate_source(value["source"])
    require(source["mainCommit"] == env["GITHUB_SHA"] and source["candidateTree"] == env["APPROVED_CANDIDATE_TREE"]
            and isinstance(value["checkoutCommit"], str) and HEX40.fullmatch(value["checkoutCommit"]),
            "evidence differs from approved source")
    for key in ("mainCi", "webCi"):
        receipt = value[key]
        require(isinstance(receipt, dict) and set(receipt) == {"runId", "attempt", "jobsSha256"}
                and positive(receipt["runId"]) and positive(receipt["attempt"])
                and isinstance(receipt["jobsSha256"], str) and HEX64.fullmatch(receipt["jobsSha256"]),
                "invalid full CI receipt")
    require(value["webCi"]["runId"] < value["mainCi"]["runId"] < run_id, "invalid CI/publication order")
    return value


def qualify(repo, env, expected=None):
    context(env)
    result = check_evidence(web_evidence.collect(repo, environ=env), env)
    require(expected is None or result == check_evidence(expected, env), "publication proof changed")
    return result


def child_environment(env):
    allowed = ("PATH", "HOME", "PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "ODOO_PORT", "GITHUB_RUN_ID", "GITHUB_SHA",
               "LIWAN_IMAGE_PREBUILT", "LIWAN_IMAGE_BLOCK_HIGH")
    for flag in ("LIWAN_IMAGE_PREBUILT", "LIWAN_IMAGE_BLOCK_HIGH"):
        require(flag not in env or env[flag] == "1", "unsupported scan flag")
    return {**{key: env[key] for key in allowed if key in env}, "LC_ALL": "C", "LANG": "C",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1"}


def command(argv, *, env=None, cwd=None, data=None, timeout=120, capture=True):
    try:
        result = subprocess.run(argv, input=data, stdin=None if data is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                cwd=cwd, env=child_environment(os.environ if env is None else env),
                                timeout=timeout, check=True)
        require(not capture or len(result.stdout) <= 2 * 1024 * 1024, "publisher command exceeded output limit")
        return result.stdout if capture else b""
    except (OSError, subprocess.SubprocessError):
        raise ValueError("publisher command failed; ambiguous operations must be reconciled") from None


def native_platform():
    machine = platform.machine()
    require(machine in {"x86_64", "aarch64"}, "unsupported native runner")
    return "linux/" + ("amd64" if machine == "x86_64" else "arm64")


def inspect_image(reference, env):
    try:
        rows = json.loads(command(["docker", "image", "inspect", reference], env=env))
        require(isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict), "invalid local image")
        row = rows[0]
        require(DIGEST.fullmatch(row.get("Id", "")) and row.get("Os") == "linux"
                and row.get("Architecture") in {"amd64", "arm64"}, "invalid local image identity")
        return row["Id"], row["Os"] + "/" + row["Architecture"]
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("invalid local image identity") from None


def phase(name):
    print(compact({"event": "staging_web_publish_phase", "phase": name}), file=sys.stderr, flush=True)


def build_scan(root, env, evidence):
    check_evidence(evidence, env)
    selected = native_platform()
    run_id = context(env)
    ci_tag, alias = f"liwan-web:ci-{run_id}", f"liwan-web:staging-web-{run_id}-scanned"
    # Match the sole approved customer build in the candidate's catalog exactly.
    catalog = object_json(Path("deploy/production-images.json").read_bytes())
    builds = [row for row in catalog.get("builds", []) if row.get("reference") == "liwan-web"]
    require(builds == [{"reference": "liwan-web", "dockerfile": "apps/web/Dockerfile", "context": ".",
                        "args": ["LIWAN_TENANCY_MODE"], "local": "web", "target": "customer"}],
            "selected build differs from approved customer recipe")
    clean = child_environment(env)
    phase("native_build_started")
    command(["docker", "build", "--platform", selected, "-f", "apps/web/Dockerfile", "--target", "customer",
             "--build-arg", "LIWAN_TENANCY_MODE=shared", "-t", ci_tag, "."], env=clean, timeout=5400, capture=False)
    phase("native_build_completed")
    identity, actual_platform = inspect_image(ci_tag, clean)
    require(actual_platform == selected, "built image has wrong architecture")
    command(["docker", "tag", identity, alias], env=clean, capture=False)
    require(inspect_image(ci_tag, clean) == inspect_image(alias, clean) == (identity, selected),
            "pre-scan image/alias identity differs")
    # Unchanged candidate stage scans this exact prebuilt tag, including HIGH.
    # Its cleanup removes ci_tag; the independent alias retains the same ID.
    phase("native_scan_started")
    command(["bash", "deploy/ci/image.sh"], env={**clean, "LIWAN_IMAGE_PREBUILT": "1", "LIWAN_IMAGE_BLOCK_HIGH": "1"},
            timeout=5400, capture=False)
    require(inspect_image(alias, clean) == (identity, selected), "scanned image identity changed")
    phase("native_scan_completed")
    result = {"evidence": evidence, "platform": selected, "imageId": identity, "alias": alias}
    (root / "build.json").write_text(compact(result))
    return result


def request(host, method, path, *, headers, body=None, limit=2 * 1024 * 1024):
    require(host in {"api.github.com", "ghcr.io", "openship.liwanos.com"}, "unsupported transport origin")
    connection = http.client.HTTPSConnection(host, timeout=20)
    try:
        deadline = time.monotonic() + 40
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = bytearray()
        while True:
            require(time.monotonic() < deadline, "publisher transport exceeded deadline")
            block = response.read1(min(65536, limit + 1 - len(raw)))
            if not block:
                break
            raw.extend(block)
            require(len(raw) <= limit, "publisher response exceeded limit")
        return response.status, {key.lower(): value for key, value in response.getheaders()}, bytes(raw)
    except (OSError, http.client.HTTPException):
        raise ValueError("publisher transport unconfirmed; inspect before retry") from None
    finally:
        connection.close()


class Registry:
    """Only existing private web/release packages and dedicated per-run tags."""

    def __init__(self, token, actor):
        require(isinstance(token, str) and token and all(33 <= ord(c) <= 126 for c in token)
                and isinstance(actor, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", actor), "invalid registry identity")
        self.token, self.actor, self.bearers = token, actor, {}
        self.request = request
        self.reader = None

    def require_private(self, package):
        require(package in PACKAGES, "unsupported package")
        status, _, raw = self.request("api.github.com", "GET", f"/users/tariiq222/packages/container/{package}",
                                      headers={"Authorization": "Bearer " + self.token,
                                               "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                                               "User-Agent": "liwan-staging-web-publisher"})
        require(status == 200, "private package existence is unknown")
        document = object_json(raw)
        require(document.get("name") == package and document.get("visibility") == "private", "package must already be private")

    def _headers(self, package):
        require(package in PACKAGES, "unsupported package")
        if package not in self.bearers:
            basic = base64.b64encode((self.actor + ":" + self.token).encode()).decode()
            status, _, raw = self.request("ghcr.io", "GET", f"/token?service=ghcr.io&scope=repository:tariiq222/{package}:pull",
                                          headers={"Authorization": "Basic " + basic, "User-Agent": "liwan-staging-web-publisher"})
            require(status == 200, "registry read authorization refused")
            token = object_json(raw).get("token")
            require(isinstance(token, str) and 0 < len(token) <= 16384 and all(33 <= ord(c) <= 126 for c in token),
                    "invalid registry read authorization")
            self.bearers[package] = token
        return {"Authorization": "Bearer " + self.bearers[package], "Accept": ", ".join(sorted(MEDIA)),
                "User-Agent": "liwan-staging-web-publisher"}

    def manifest(self, package, reference, absent=False):
        require(package in PACKAGES and isinstance(reference, str) and
                (DIGEST.fullmatch(reference) or re.fullmatch(r"staging-web-[1-9][0-9]{0,15}" +
                 (r"-(?:amd64|arm64)" if package == "liwan-web" else ""), reference)), "unsupported registry reference")
        status, headers, raw = self.request("ghcr.io", "GET", f"/v2/tariiq222/{package}/manifests/{reference}",
                                            headers=self._headers(package))
        if absent and status == 404:
            errors = object_json(raw).get("errors")
            require(isinstance(errors, list) and len(errors) == 1 and isinstance(errors[0], dict)
                    and errors[0].get("code") == "MANIFEST_UNKNOWN",
                    "registry tag absence is unknown")
            return None
        require(status == 200, "registry manifest unavailable")
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        require(headers.get("docker-content-digest") == digest and (not DIGEST.fullmatch(reference) or reference == digest),
                "registry manifest digest differs")
        document = object_json(raw)
        require(document.get("schemaVersion") == 2 and document.get("mediaType") in MEDIA, "single-platform manifest required")
        return digest, document

    def image(self, package, tag, expected_platform, image_id):
        require(self.reader is not None, "authenticated registry reader required")
        digest, document = self.manifest(package, tag)
        config = document.get("config")
        require(isinstance(config, dict) and config.get("digest") == image_id, "published image identity differs from scanned image")
        reference = f"ghcr.io/tariiq222/{package}@{digest}"
        identity = self.reader.image_identity(reference)
        require(identity == {"platform": expected_platform, "imageId": image_id}, "published image identity or architecture differs")
        return reference

    def document(self, tag):
        require(self.reader is not None, "authenticated carrier reader required")
        digest, _ = self.manifest("liwan-release", tag)
        run_id = int(tag.removeprefix("staging-web-"))
        return self.reader.delivery(run_id, expected_digest=digest)


@contextmanager
def docker_login(registry, root, env):
    directory = root / "docker-auth"
    directory.mkdir(mode=0o700)
    # Docker's configuration path is explicit argv, never inherited by candidate commands.
    base = ["docker", "--config", str(directory)]
    try:
        command([*base, "login", "ghcr.io", "--username", registry.actor, "--password-stdin"],
                env=env, data=registry.token.encode(), capture=False)
        (directory / "config.json").chmod(0o600)
        from deploy.release.web_registry import Registry as Reader
        registry.reader = Reader(directory)
        yield lambda args: command([*base, *args], env=env, timeout=1200, capture=args[0] not in {"push", "tag", "pull", "rm"})
    finally:
        registry.reader = None
        shutil.rmtree(directory)


def push_once(registry, package, tag, run):
    registry.require_private(package)
    require(registry.manifest(package, tag, absent=True) is None, "dedicated tag already exists; never overwrite")
    run(["push", f"ghcr.io/tariiq222/{package}:{tag}"])


def publish_image(registry, root, env, build, expected):
    require(isinstance(build, dict) and set(build) == {"evidence", "platform", "imageId", "alias"}
            and build["evidence"] == check_evidence(expected, env), "build receipt differs")
    selected = native_platform()
    run_id = context(env)
    alias = f"liwan-web:staging-web-{run_id}-scanned"
    require(build["alias"] == alias and build["platform"] == selected
            and inspect_image(alias, env) == (build["imageId"], selected), "scanned image identity differs")
    tag = f"staging-web-{run_id}-{selected.split('/')[1]}"
    registry.require_private("liwan-web")
    with docker_login(registry, root, env) as run:
        run(["tag", build["imageId"], "ghcr.io/tariiq222/liwan-web:" + tag])
        push_once(registry, "liwan-web", tag, run)
        image = registry.image("liwan-web", tag, selected, build["imageId"])
        # Read the immutable digest too, preventing stale tag/content disagreement.
        require(registry.image("liwan-web", image.split("@", 1)[1], selected, build["imageId"]) == image,
                "registry immutable image reread differs")
    return {"evidence": expected, "platform": selected, "imageId": build["imageId"], "image": image, "tag": tag}


def check_outputs(amd, arm, expected, env):
    check_evidence(expected, env)
    images = {}
    for row, arch in ((amd, "amd64"), (arm, "arm64")):
        require(isinstance(row, dict) and set(row) == {"evidence", "platform", "imageId", "image", "tag"}
                and row["evidence"] == expected and row["platform"] == "linux/" + arch
                and row["tag"] == f"staging-web-{context(env)}-{arch}"
                and isinstance(row["imageId"], str) and DIGEST.fullmatch(row["imageId"])
                and isinstance(row["image"], str) and IMAGE.fullmatch(row["image"]), "mixed or invalid native build outputs")
        images[row["platform"]] = row["image"]
    require(len(set(images.values())) == 2, "platform images must be distinct")
    return images


def verify_outputs(registry, root, amd, arm, expected, env):
    images = check_outputs(amd, arm, expected, env)
    registry.require_private("liwan-web")
    with docker_login(registry, root, env):
        for row in (amd, arm):
            for reference in (row["tag"], row["image"].split("@", 1)[1]):
                require(registry.image("liwan-web", reference, row["platform"], row["imageId"]) == row["image"],
                        "native registry outputs changed")
    return images


def issue(root, env, expected, amd, arm, registry):
    from deploy.release import proof, web_delivery
    # This step alone receives the key. Remove it from env before any subprocess.
    pem = os.environ.pop("LIWAN_STAGING_WEB_SIGNING_KEY", "")
    require(isinstance(pem, str) and 0 < len(pem) <= 8192, "signing credential unavailable")
    images = verify_outputs(registry, root, amd, arm, expected, env)
    private = root / "signing.pem"
    created = False
    try:
        descriptor = os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(descriptor, "w") as handle:
            handle.write(pem)
        pem = ""
        proof.private_key_path(private)
        command(["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(root / "signing.pub")], env=env)
        raw = web_delivery.issue_delivery(evidence=expected, images=images,
                    audience=env.get("LIWAN_STAGING_WEB_AUDIENCE", ""), run_id=context(env),
                    issued_at=int(time.time()), private_key=private)
    finally:
        if created:
            private.unlink(missing_ok=True)
    web_delivery.verify_delivery(raw, public_key=root / "signing.pub", expected_evidence=expected,
                expected_images=images, audience=env.get("LIWAN_STAGING_WEB_AUDIENCE", ""),
                run_id=context(env), now=int(time.time()))
    (root / "staging-web.json").write_bytes(raw)
    return raw


def signed_document(root, env, expected, amd, arm):
    from deploy.release import web_delivery
    raw = (root / "staging-web.json").read_bytes()
    images = check_outputs(amd, arm, expected, env)
    web_delivery.verify_delivery(raw, public_key=root / "signing.pub", expected_evidence=expected,
                expected_images=images, audience=env.get("LIWAN_STAGING_WEB_AUDIENCE", ""),
                run_id=context(env), now=int(time.time()))
    return raw


def publish_carrier(root, env, expected, amd, arm, registry):
    raw = signed_document(root, env, expected, amd, arm)
    verify_outputs(registry, root, amd, arm, expected, env)
    registry.require_private("liwan-release")
    tag = f"staging-web-{context(env)}"
    # A separate context contains only the signed public document, never the key/controller.
    with tempfile.TemporaryDirectory(prefix="carrier-", dir=root) as temporary:
        directory = Path(temporary)
        (directory / "staging-web.json").write_bytes(raw)
        command(["docker", "build", "--platform", "linux/amd64", "-t", "ghcr.io/tariiq222/liwan-release:" + tag,
                 "-f", "-", str(directory)], env=env,
                data=b"FROM scratch\nCOPY staging-web.json /staging-web.json\n", timeout=300, capture=False)
        with docker_login(registry, root, env) as run:
            push_once(registry, "liwan-release", tag, run)
            require(registry.document(tag) == raw, "carrier registry bytes differ")


def wake(env, transport=request):
    run_id = context(env)
    url, token = env.get("LIWAN_STAGING_WEB_HOOK_URL", ""), env.get("LIWAN_STAGING_WEB_HOOK_TOKEN", "")
    require(re.fullmatch(r"https://openship\.liwanos\.com/api/proxy/api/webhooks/incoming/iwh_[A-Za-z0-9_-]{16}", url)
            and re.fullmatch(r"[A-Za-z0-9_-]{32}", token), "invalid dedicated wake credentials")
    status, _, raw = transport("openship.liwanos.com", "POST", url.removeprefix("https://openship.liwanos.com"),
                 headers={"Authorization": "Bearer " + token, "Accept": "application/json",
                          "User-Agent": f"liwan-staging-web/{run_id}/1/{env['GITHUB_SHA']}"}, body=b'', limit=4096)
    require(200 <= status < 300 and len(raw) <= 4096, "wake unconfirmed; inspect operator job before retry")
    data = object_json(raw).get("data")
    require(isinstance(data, dict) and data.get("action") == "job" and isinstance(data.get("ref"), str)
            and re.fullmatch(r"jrun_[A-Za-z0-9_-]{16}", data["ref"]), "wake receipt unconfirmed")
    return data["ref"]


def main():
    try:
        require(len(sys.argv) == 2 and sys.argv[1] in {"qualify", "build", "push", "sign", "carrier", "wake"}, "invalid publisher operation")
        operation, env = sys.argv[1], os.environ
        run_id = context(env)
        root = Path(env["PUBLISH_ROOT"])
        require(root.is_absolute() and root.resolve(strict=True) == root and root.is_dir()
                and stat.S_IMODE(root.stat().st_mode) == 0o700, "private publisher root required")
        expected = object_json(env["EXPECTED_EVIDENCE"]) if env.get("EXPECTED_EVIDENCE") else None
        if operation == "qualify":
            result = qualify(Path.cwd(), env, expected)
            (root / "evidence.json").write_text(compact(result))
            print("evidence=" + compact(result))
            return 0
        require(expected is not None and object_json((root / "evidence.json").read_bytes()) == check_evidence(expected, env),
                "fresh local qualification receipt required")
        if operation == "build":
            build_scan(root, env, expected)
            return 0
        registry = Registry(env.get("GH_TOKEN", ""), env.get("GITHUB_ACTOR", ""))
        if operation == "push":
            result = publish_image(registry, root, env, object_json((root / "build.json").read_bytes()), expected)
            print("image=" + compact(result))
            return 0
        amd, arm = object_json(env["AMD64_OUTPUT"]), object_json(env["ARM64_OUTPUT"])
        if operation == "sign":
            issue(root, env, expected, amd, arm, registry)
        elif operation == "carrier":
            publish_carrier(root, env, expected, amd, arm, registry)
        else:
            raw = signed_document(root, env, expected, amd, arm)
            verify_outputs(registry, root, amd, arm, expected, env)
            registry.require_private("liwan-release")
            with docker_login(registry, root, env):
                require(registry.document(f"staging-web-{run_id}") == raw, "carrier changed before wake")
            job_ref = wake(env)
            print(compact({"event": "staging_web_wake_acknowledged", "runId": run_id, "jobRunRef": job_ref,
                           "deploymentVerified": False}))
        return 0
    except Exception:
        # No token, command output, registry answer or hook URL reaches logs.
        print("staging web publication refused or unconfirmed; inspect before retry", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
