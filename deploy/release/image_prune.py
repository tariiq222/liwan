#!/usr/bin/env python3
"""Remove the images of releases a host no longer keeps, and the one-off containers that pin them.

Every release pulls a full image set and nothing else removes it, so a host fills up. The release command calls
``prune_images`` after a commit; an operator runs the same function by hand::

    python3 -B /opt/liwan/current/deploy/release/image_prune.py --environment <name> [--dry-run]

The selection rule is the only safety, and it is closed by construction:

* The only names that can ever be removed are the release's own builds, the local references and registry names that
  ``deploy/image_pins.py --print-builds`` prints for the served checkout. A third-party image (database, pooler, cache,
  the deploy panel, anything else) is outside that set and is never named in a command.
* An image is removed only by its reference, ``repo:<40 hex commit>`` of a commit that is not kept, or ``repo@digest`` of an
  untagged pull. Nothing is forced, and no prune, system or volume command exists in this module.
* The image of every container in ``docker ps -a``, whatever its state, is protected, and so is every image a kept
  release's tag names. A reference to a protected image stays; docker refuses the removal anyway, and a reference that
  stays is a candidate again on the next run.
* The only container removed is a ``created`` one-off container of the release project's own effects that has sat for two
  hours, which no run will start any more; it pinned the image of the release that made it.

A failing or timed-out docker command never raises: it is logged and recorded in the result, and the caller carries on.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy.release import pools  # noqa: E402 - path set just above
from deploy.release.common import (  # noqa: E402
    EXIT_FAILED, EXIT_OK, EXIT_REFUSED, TIMED_OUT, CommandFailed, Lock, ReleaseError, Runner, make_log, read_json)

COMMIT_TAG = re.compile(r'[0-9a-f]{40}')
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
IMAGE_ID = DIGEST
CONTAINER_ID = re.compile(r'[0-9a-f]{64}')
# A repository as `image_pins.py` prints it. A name that starts with anything else (`-`) could be read as an option.
IMAGE_NAME = re.compile(r'[a-z0-9][a-z0-9._/-]*')
CREATED_AT = re.compile(r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?Z')
UNTAGGED = '<none>'
NOT_RUN = -1  # the command could not be run at all

STALE_ONEOFF_AGE = timedelta(hours=2)
COMPOSE_PROJECT_LABEL = 'com.docker.compose.project'
COMPOSE_ONEOFF_LABEL, COMPOSE_ONEOFF_TRUE = 'com.docker.compose.oneoff', 'True'
# `<project>-effect-<attempt id>-<step>`: the names tools/shared_saas_lifecycle/odoo_effect.py gives a `compose run` container.
EFFECT_CONTAINER_SUFFIX = r'-effect-[a-f0-9]{8}-'
CONTAINER_FORMAT = ('{{.Id}}|{{.Name}}|{{.Image}}|{{.State.Status}}|{{.Created}}|'
                    f'{{{{index .Config.Labels "{COMPOSE_PROJECT_LABEL}"}}}}|'
                    f'{{{{index .Config.Labels "{COMPOSE_ONEOFF_LABEL}"}}}}')
CONTAINER_FIELDS = 7
LIST_TIMEOUT_SECONDS = 60
REMOVE_TIMEOUT_SECONDS = 300

LEFT_CONTAINER = 'its image is used by a container'
LEFT_KEPT_RELEASE = 'it is the same image as a kept release'
LEFT_TAG = 'its tag is not a release commit'
LEFT_NAME = 'its name is not a build of the served release'

NO_KEPT_RELEASE = 'no kept release is known on this host'

Runnable = Callable[..., tuple]


class StepFailed(Exception):
    """A read the rule depends on failed; nothing after it can be decided, so the rest of the run is skipped."""


@dataclass
class PruneResult:
    """What one run did. In a dry run ``removed`` and ``containers_removed`` hold what a real run would remove."""
    dry_run: bool
    removed: list[str] = field(default_factory=list)
    left: dict[str, str] = field(default_factory=dict)
    containers_removed: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    images_checked: bool = False  # the build names, the containers and the images were all read

    def holds_record(self, references: Iterable[str]) -> bool:
        """Whether a release record that names ``references`` must stay: its images were not all inspected, or one of
        them is still there."""
        return not self.images_checked or any(reference in self.left for reference in references)


@dataclass(frozen=True)
class Container:
    name: str
    image_id: str
    status: str
    created: datetime | None
    project: str
    oneoff: str


@dataclass(frozen=True)
class LocalImage:
    repository: str
    tag: str
    digest: str
    image_id: str

    @property
    def reference(self) -> str | None:
        """The one string that removes exactly this entry; None for a dangling image, which carries neither."""
        if self.tag != UNTAGGED:
            return f'{self.repository}:{self.tag}'
        return f'{self.repository}@{self.digest}' if DIGEST.fullmatch(self.digest) else None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def describe_failure(code: int) -> str:
    return 'could not run' if code == NOT_RUN else 'timed out' if code == TIMED_OUT else f'exit {code}'


def call(run: Runnable, argv: list[str], timeout: int) -> tuple[int, str]:
    """One command; a command that cannot even start is a failed one, never an exception."""
    try:
        return run(argv, check=False, timeout=timeout)
    except (OSError, CommandFailed, subprocess.SubprocessError):
        return NOT_RUN, ''


def read(run: Runnable, argv: list[str], step: str) -> str:
    code, output = call(run, argv, LIST_TIMEOUT_SECONDS)
    if code != 0:
        raise StepFailed(f'{step} {describe_failure(code)}')
    return output


def build_names(run: Runnable, checkout: Path) -> set[str]:
    """Every name the served release's builds are known by: the local reference and, when published, the registry image."""
    output = read(run, ['python3', '-B', str(checkout / 'deploy/image_pins.py'), '--print-builds'], 'image_pins --print-builds')
    names = set()
    for line in output.splitlines():
        registry_image, reference = (line.split('\t') + [''])[:2]
        names.update(name for name in (registry_image, reference) if name != '-')
    if not names or not all(IMAGE_NAME.fullmatch(name) for name in names):
        raise StepFailed('image_pins --print-builds named no usable image')
    return names


def parse_created(text: str) -> datetime | None:
    match = CREATED_AT.fullmatch(text)
    return datetime.strptime(match.group(1), '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc) if match else None


def parse_container(line: str) -> Container | None:
    fields = line.split('|')
    if len(fields) != CONTAINER_FIELDS or not IMAGE_ID.fullmatch(fields[2]):
        return None
    _, name, image_id, status, created, project, oneoff = fields
    return Container(name.lstrip('/'), image_id, status, parse_created(created), project, oneoff)


def list_containers(run: Runnable) -> list[Container]:
    """Every container in every state. A container that cannot be read could be the one that pins an image, so an
    unreadable one fails the step."""
    ids = [word for word in read(run, ['docker', 'ps', '-a', '-q', '--no-trunc'], 'docker ps').split() if CONTAINER_ID.fullmatch(word)]
    if not ids:
        return []
    output = read(run, ['docker', 'inspect', '--type', 'container', '--format', CONTAINER_FORMAT, *ids], 'docker inspect')
    containers = [container for container in map(parse_container, output.splitlines()) if container]
    if len(containers) != len(ids):
        raise StepFailed('docker inspect did not describe every container')
    return containers


def list_images(run: Runnable) -> list[LocalImage]:
    output = read(run, ['docker', 'image', 'ls', '--no-trunc', '--digests', '--format', '{{json .}}'], 'docker image ls')
    images = []
    for line in output.splitlines():
        if not line.startswith('{'):
            continue
        try:
            row = json.loads(line)
            image = LocalImage(row['Repository'], row['Tag'], row['Digest'], row['ID'])
        except (ValueError, KeyError, TypeError):
            raise StepFailed('docker image ls printed a line that is not an image') from None
        if not IMAGE_ID.fullmatch(image.image_id):
            raise StepFailed('docker image ls printed an image without a full id')
        images.append(image)
    return images


def is_stale_oneoff(container: Container, project: str, now: datetime) -> bool:
    return (container.status == 'created' and container.project == project and container.oneoff == COMPOSE_ONEOFF_TRUE
            and re.match(re.escape(project) + EFFECT_CONTAINER_SUFFIX, container.name) is not None
            and container.created is not None and now - container.created > STALE_ONEOFF_AGE)


def remove_stale_containers(run: Runnable, containers: list[Container], project: str, now: datetime, result: PruneResult,
                            log: Callable[[str], None]) -> None:
    for container in sorted((item for item in containers if is_stale_oneoff(item, project, now)), key=lambda item: item.name):
        if result.dry_run:
            log(f'image prune: would remove stale container {container.name}')
        else:
            code, _ = call(run, ['docker', 'rm', container.name], REMOVE_TIMEOUT_SECONDS)
            if code != 0:
                result.failures.append(f'docker rm {container.name} {describe_failure(code)}')
                log(f'image prune: stale container {container.name} was not removed ({describe_failure(code)})')
                continue
            log(f'image prune: removed stale container {container.name}')
        result.containers_removed.append(container.name)


def why_it_stays(image: LocalImage, container_ids: set[str], kept_ids: set[str]) -> str | None:
    """The reason a build image is not a candidate, or None when it is: an old commit tag or an untagged digest pull of
    an image no container and no kept release uses."""
    if image.tag != UNTAGGED and not COMMIT_TAG.fullmatch(image.tag):
        return LEFT_TAG
    if image.image_id in container_ids:
        return LEFT_CONTAINER
    if image.image_id in kept_ids:
        return LEFT_KEPT_RELEASE
    return None


def select_candidates(images: list[LocalImage], allowed: set[str], keep: set[str], container_ids: set[str],
                      result: PruneResult) -> list[str]:
    """The references to remove; every reference that stays for a reason of its own goes to ``result.left``."""
    kept_ids = {image.image_id for image in images if image.tag in keep}
    candidates = []
    for image in images:
        reference = image.reference
        if reference is None or image.tag in keep:
            continue
        if image.repository not in allowed:
            if COMMIT_TAG.fullmatch(image.tag):  # a build name that left image_pins: logged, never removed
                result.left[reference] = LEFT_NAME
            continue
        reason = why_it_stays(image, container_ids, kept_ids)
        if reason:
            result.left[reference] = reason
        else:
            candidates.append(reference)
    return sorted(candidates)


def remove_images(run: Runnable, candidates: list[str], result: PruneResult, log: Callable[[str], None]) -> None:
    for reference in candidates:
        if result.dry_run:
            log(f'image prune: would remove {reference}')
        else:
            code, _ = call(run, ['docker', 'image', 'rm', reference], REMOVE_TIMEOUT_SECONDS)
            if code != 0:
                result.left[reference] = f'docker image rm {describe_failure(code)}'
                result.failures.append(f'docker image rm {reference} {describe_failure(code)}')
                log(f'image prune: {reference} was not removed ({describe_failure(code)}); the next run tries again')
                continue
            log(f'image prune: removed {reference}')
        result.removed.append(reference)


def log_left(result: PruneResult, log: Callable[[str], None]) -> None:
    shared = [reference for reference, reason in result.left.items() if reason == LEFT_KEPT_RELEASE]
    if shared:
        log(f'image prune: {len(shared)} image reference(s) stay, {LEFT_KEPT_RELEASE}')
    for reference, reason in sorted(result.left.items()):
        if reason != LEFT_KEPT_RELEASE:
            log(f'image prune: left {reference}: {reason}')


def prune_images(run: Runnable, *, keep: set[str], project: str, checkout: Path, dry_run: bool,
                 log: Callable[[str], None], now: Callable[[], datetime] = utcnow) -> PruneResult:
    """Remove the stale one-off containers of ``project``, then the images of every commit outside ``keep``.

    ``checkout`` is the served release's checkout: its ``image_pins.py`` names the builds that may be removed. Never
    raises. A step that cannot be read stops the run after it and is listed in ``failures``; ``images_checked`` stays
    False, so the caller keeps whatever record it holds for the images. An empty ``keep`` is refused the same way,
    before any docker command, so nothing is removed.
    """
    result = PruneResult(dry_run)
    if not keep:  # an empty keep set would make every unused release image a candidate
        result.failures.append(NO_KEPT_RELEASE)
        log(f'image prune: {NO_KEPT_RELEASE}; the images are left for the next run')
        return result
    try:
        containers = list_containers(run)
        remove_stale_containers(run, containers, project, now(), result, log)
        gone = set(result.containers_removed)
        container_ids = {container.image_id for container in containers if container.name not in gone}
        allowed = build_names(run, checkout)
        candidates = select_candidates(list_images(run), allowed, keep, container_ids, result)
    except StepFailed as error:
        result.failures.append(str(error))
        log(f'image prune: {error}; the images are left for the next run')
        return result
    result.images_checked = True
    remove_images(run, candidates, result, log)
    log_left(result, log)
    verb = 'would be removed' if dry_run else 'removed'
    log(f'image prune: {len(result.removed)} image reference(s) {verb}, {len(result.left)} left, '
        f'{len(result.failures)} failure(s)')
    return result


def host_kept_commits(plan: pools.Plan, releases: Path, release_folder: re.Pattern) -> set[str]:
    """What the host as a whole may not lose: what every pool serves or is upgrading (and its previous), and every
    commit that has a folder under ``releases``."""
    keep = set()
    for pool in plan.ordered_paths():
        served = read_json(pool.state / 'served.json')
        if served:
            keep.add(served['commit'])
        unfinished = read_json(pool.state / 'run.json')
        if unfinished:
            keep.add(unfinished['commit'])
            if unfinished.get('previous'):
                keep.add(unfinished['previous']['commit'])
    for folder in releases.glob('*'):
        match = release_folder.match(folder.name)
        if match:
            keep.add(match.group(1))
    return keep


def parse_args(argv):
    parser = argparse.ArgumentParser(description=(__doc__ or '').split('\n', 1)[0])
    parser.add_argument('--environment', required=True)
    parser.add_argument('--dry-run', action='store_true', help='print what would be removed and remove nothing')
    return parser.parse_args(argv)


def main(argv=None, paths=None, runner=None, log=None) -> int:
    from deploy.release import release  # not at the top: the release command imports this module

    args = parse_args(argv)
    paths = paths or release.Paths()
    log = log or make_log([])
    try:
        config = release.load_config(paths, args.environment)
        plan = pools.plan(config, args.environment, paths.state_root)
        checkout = paths.current.resolve(strict=True)
        run = runner or Runner(log)
        keep = host_kept_commits(plan, paths.releases, release.RELEASE_FOLDER)
        if args.dry_run:
            result = prune_images(run, keep=keep, project=config['LIWAN_RELEASE_PROJECT'], checkout=checkout,
                                  dry_run=True, log=log)
        else:  # a release run pulls and records images; never prune beside one
            with Lock(paths.state_root / 'lock') as held:
                if not held:
                    raise ReleaseError('release_running', EXIT_REFUSED, 'a release run holds the host lock; try again later')
                result = prune_images(run, keep=keep, project=config['LIWAN_RELEASE_PROJECT'], checkout=checkout,
                                      dry_run=False, log=log)
    except ReleaseError as error:
        if error.detail:
            log(error.detail)
        log(f'RESULT: refused {error.reason}')
        return error.exit_code
    except OSError as error:
        log(f'RESULT: refused {type(error).__name__}')
        return EXIT_REFUSED
    log(f'RESULT: image prune {"dry run " if args.dry_run else ""}{"incomplete" if result.failures else "complete"}')
    return EXIT_FAILED if result.failures else EXIT_OK


if __name__ == '__main__':
    raise SystemExit(main())
