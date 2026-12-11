from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from deploy.release import image_prune, pools
from deploy.release.common import TIMED_OUT, Lock, make_log, write_json
from deploy.release.release import Paths

NOW = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)
REGISTRY = 'ghcr.io/tariiq222'
PROJECT = 'liwan-shared-staging'
ANCIENT, OLDER, OLD, NEW = '9' * 40, '8' * 40, 'a' * 40, 'b' * 40
SERVED_CHECKOUT = Path('/opt/liwan/releases') / NEW
BUILDS = ''.join(f'{REGISTRY}/{name}\t{name}\t{name[6:]}\tDockerfile\t.\t\n' for name in ('liwan-odoo', 'liwan-web', 'liwan-caddy')) \
    + '-\tliwan-vendor-admin\tvendor-admin\tDockerfile\t.\t\n'
THIRD_PARTY = ('pgvector/pgvector', 'edoburu/pgbouncer', 'postgres', 'redis', 'ghcr.io/openship/openship', 'someone/else')
ALLOWED_SHAPES = (['docker', 'ps'], ['docker', 'inspect'], ['docker', 'rm'], ['docker', 'image', 'ls'], ['docker', 'image', 'rm'])
FORBIDDEN_WORDS = ('prune', 'system', 'volume', 'rmi', '--force', '-f', '--filter')


def image_id(letter: str) -> str:
    return 'sha256:' + letter * 64


def digest(letter: str) -> str:
    return 'sha256:' + letter * 64


def stamp(moment: datetime) -> str:
    return moment.strftime('%Y-%m-%dT%H:%M:%S') + '.123456789Z'


class FakeDocker:
    """A small docker daemon: a list of images and containers, and the few commands the prune may send it.

    A command of any other shape fails the test, and a removal behaves as docker does: the reference goes, the image goes
    with its last reference, and an image that a container uses is refused without ``--force``.
    """

    def __init__(self, builds: str | None = None):
        self.images: list[dict] = []
        self.containers: list[dict] = []
        self.builds = builds
        self.calls: list[list[str]] = []
        self.timeouts: list = []
        self.fail: dict[str, tuple[int, str]] = {}  # a command key (`ps`, `inspect`, `image-ls`, `image-rm`, `rm`, `pins`) -> answer
        self.fail_once: set[str] = set()
        self.raises: Exception | None = None
        self.unreadable: set[str] = set()  # container ids that `ps` lists and `inspect` no longer finds

    # --- state --------------------------------------------------------------------------------------------------
    def image(self, repository: str, tag: str, letter: str, digest_letter: str | None = None) -> str:
        self.images.append({'Repository': repository, 'Tag': tag, 'Digest': digest(digest_letter) if digest_letter else '<none>',
                            'ID': image_id(letter)})
        return image_id(letter)

    def container(self, name: str, letter: str, status: str = 'exited', *, age: timedelta = timedelta(hours=5),
                  project: str = PROJECT, oneoff: str = 'True') -> None:
        self.containers.append({'Id': f'{len(self.containers) + 1:064x}', 'Name': '/' + name, 'Image': image_id(letter),
                                'Status': status, 'Created': stamp(NOW - age), 'Project': project, 'Oneoff': oneoff})

    def references(self) -> list[str]:
        return [item['Repository'] + (f':{item["Tag"]}' if item['Tag'] != '<none>' else f'@{item["Digest"]}') for item in self.images]

    # --- the runner ---------------------------------------------------------------------------------------------
    def handles(self, argv: list[str]) -> bool:
        """Whether a daemon of this kind answers ``argv``; another test double answers everything else."""
        if argv[:2] == ['docker', 'rm']:
            return any(item['Name'] == '/' + argv[2] for item in self.containers)
        if argv[0] == 'python3':
            return self.builds is not None and 'image_pins.py' in argv[2]
        return (argv == ['docker', 'ps', '-a', '-q', '--no-trunc'] or argv[:4] == ['docker', 'inspect', '--type', 'container']
                or argv[:3] in (['docker', 'image', 'ls'], ['docker', 'image', 'rm']))

    def attach(self, runner) -> FakeDocker:
        """Let ``runner`` (the release test's fake) send the daemon's commands here and keep everything else."""
        original = runner.answer
        runner.answer = lambda argv, stdin: self(argv) if self.handles(argv) else original(argv, stdin)
        return self

    def __call__(self, argv, *, check=True, timeout=None, **_):
        self.calls.append(list(argv))
        self.timeouts.append(timeout)
        if self.raises is not None:
            raise self.raises
        key = self.key(argv)
        if key in self.fail:
            if key in self.fail_once:
                self.fail_once.discard(key)
                return self.fail.pop(key)
            return self.fail[key]
        return getattr(self, 'answer_' + key.replace('-', '_'))(argv)

    @staticmethod
    def key(argv: list[str]) -> str:
        if argv[0] == 'python3':
            return 'pins'
        if argv[:3] == ['docker', 'image', 'ls']:
            return 'image-ls'
        if argv[:3] == ['docker', 'image', 'rm']:
            return 'image-rm'
        if argv[:2] in (['docker', 'ps'], ['docker', 'inspect'], ['docker', 'rm']):
            return argv[1]
        raise AssertionError(f'a command of a shape the prune must never send: {argv}')

    def answer_pins(self, argv):
        assert argv[3:] == ['--print-builds'], argv
        return 0, self.builds

    def answer_ps(self, argv):
        assert argv == ['docker', 'ps', '-a', '-q', '--no-trunc'], argv
        return 0, ''.join(item['Id'] + '\n' for item in self.containers)

    def answer_inspect(self, argv):
        assert argv[:3] == ['docker', 'inspect', '--type'] and argv[3] == 'container', argv
        wanted = argv[argv.index('--format') + 2:]
        rows = [item for item in self.containers if item['Id'] in wanted and item['Id'] not in self.unreadable]
        return 0, ''.join('|'.join((item['Id'], item['Name'], item['Image'], item['Status'], item['Created'], item['Project'],
                                    item['Oneoff'])) + '\n' for item in rows)

    def answer_rm(self, argv):
        assert len(argv) == 3, argv
        self.containers = [item for item in self.containers if item['Name'] != '/' + argv[2]]
        return 0, argv[2] + '\n'

    def answer_image_ls(self, argv):
        assert argv == ['docker', 'image', 'ls', '--no-trunc', '--digests', '--format', '{{json .}}'], argv
        return 0, 'WARNING: a warning line\n' + ''.join(json.dumps(item) + '\n' for item in self.images)

    def answer_image_rm(self, argv):
        assert len(argv) == 4, argv
        reference = argv[3]
        match = [item for item in self.images if reference in self.references_of(item)]
        if not match:
            return 1, f'Error response from daemon: No such image: {reference}'
        item = match[0]
        remaining = [other for other in self.images if other is not item and other['ID'] == item['ID']]
        if not remaining and any(container['Image'] == item['ID'] for container in self.containers):
            return 1, 'Error response from daemon: conflict: unable to remove repository reference: container is using its image'
        self.images.remove(item)
        return 0, f'Untagged: {reference}\n'

    @staticmethod
    def references_of(item: dict) -> list[str]:
        return [f'{item["Repository"]}:{item["Tag"]}'] if item['Tag'] != '<none>' else [f'{item["Repository"]}@{item["Digest"]}']

    # --- reading ------------------------------------------------------------------------------------------------
    def removals(self) -> list[str]:
        return [call[3] for call in self.calls if call[:3] == ['docker', 'image', 'rm']]

    def container_removals(self) -> list[str]:
        return [call[2] for call in self.calls if call[:2] == ['docker', 'rm']]


class PruneCase(unittest.TestCase):
    def setUp(self):
        self.daemon = FakeDocker(BUILDS)
        self.lines: list[str] = []

    def prune(self, keep=(OLD, NEW), *, dry_run=False, project=PROJECT):
        return image_prune.prune_images(self.daemon, keep=set(keep), project=project, checkout=SERVED_CHECKOUT, dry_run=dry_run,
                                        log=self.lines.append, now=lambda: NOW)

    def release_images(self, commit: str, letter: str, digest_letter: str):
        """The two references a release leaves per build: the tag of the commit and the pull by digest."""
        self.daemon.image('liwan-odoo', commit, letter)
        self.daemon.image(f'{REGISTRY}/liwan-odoo', '<none>', letter, digest_letter)


class SelectionTest(PruneCase):
    def test_old_tags_and_digest_pulls_are_removed_and_the_kept_releases_stay(self):
        self.release_images(ANCIENT, 'c', 'c')
        self.release_images(OLD, 'd', 'd')
        self.release_images(NEW, 'e', 'e')
        result = self.prune()
        self.assertEqual(self.daemon.removals(), [f'{REGISTRY}/liwan-odoo@{digest("c")}', f'liwan-odoo:{ANCIENT}'])
        self.assertEqual(result.removed, self.daemon.removals())
        self.assertEqual(sorted(self.daemon.references()), sorted([f'liwan-odoo:{OLD}', f'{REGISTRY}/liwan-odoo@{digest("d")}',
                                                                   f'liwan-odoo:{NEW}', f'{REGISTRY}/liwan-odoo@{digest("e")}']))
        self.assertTrue(result.images_checked)
        self.assertEqual(result.failures, [])
        self.assertEqual(sorted(result.left), sorted([f'{REGISTRY}/liwan-odoo@{digest("d")}', f'{REGISTRY}/liwan-odoo@{digest("e")}']))
        self.assertFalse(result.holds_record([f'liwan-odoo:{ANCIENT}', f'{REGISTRY}/liwan-odoo@{digest("c")}']))

    def test_an_image_a_container_uses_stays_in_every_state(self):
        for letter, status in (('1', 'created'), ('2', 'exited'), ('3', 'running'), ('4', 'paused'), ('5', 'restarting')):
            self.daemon.image('liwan-odoo', letter * 40, letter)
            self.daemon.container(f'used-{status}', letter, status)
        self.daemon.image('liwan-odoo', 'f' * 40, 'f')  # nothing uses this one
        result = self.prune()
        self.assertEqual(self.daemon.removals(), [f'liwan-odoo:{"f" * 40}'])
        self.assertEqual({reason for reference, reason in result.left.items()}, {image_prune.LEFT_CONTAINER})
        self.assertEqual(len(result.left), 5)
        self.assertTrue(result.holds_record([f'liwan-odoo:{"1" * 40}']))

    def test_an_old_tag_that_names_an_image_a_kept_release_uses_is_left(self):
        self.daemon.image('liwan-caddy', ANCIENT, 'c')
        self.daemon.image('liwan-caddy', NEW, 'c')  # the proxy did not change between the two releases
        result = self.prune()
        self.assertEqual(self.daemon.removals(), [])
        self.assertEqual(result.left, {f'liwan-caddy:{ANCIENT}': image_prune.LEFT_KEPT_RELEASE})
        self.assertTrue(result.holds_record([f'liwan-caddy:{ANCIENT}']))

    def test_no_name_outside_the_builds_appears_in_any_command(self):
        self.release_images(ANCIENT, 'c', 'c')
        for number, name in enumerate(THIRD_PARTY):
            self.daemon.image(name, '16', str(number + 4))
            self.daemon.image(name, '<none>', str(number + 4), 'f')
            self.daemon.image(name, ANCIENT, str(number + 4))  # even a commit-shaped tag of another name
        self.daemon.image('liwan-retired', ANCIENT, '0')  # a name that left image_pins
        self.prune()
        everything = [word for call in self.daemon.calls for word in call]
        for name in (*THIRD_PARTY, 'liwan-retired'):
            self.assertFalse([word for word in everything if name in word.replace(f'{REGISTRY}/liwan', '')], name)
        self.assertEqual(self.daemon.removals(), [f'{REGISTRY}/liwan-odoo@{digest("c")}', f'liwan-odoo:{ANCIENT}'])
        self.assertIn(f'liwan-retired:{ANCIENT}', self.prune().left)

    def test_a_tag_that_is_not_a_release_commit_is_left_and_logged(self):
        for tag in ('latest', 'dev', 'b' * 39, 'B' * 40, 'b' * 41, 'g' * 40):
            self.daemon.image('liwan-web', tag, 'c')
        self.daemon.image('liwan-odoo', ANCIENT, 'd')
        result = self.prune()
        self.assertEqual(self.daemon.removals(), [f'liwan-odoo:{ANCIENT}'])
        self.assertEqual({reason for reference, reason in result.left.items()}, {image_prune.LEFT_TAG})
        self.assertIn('image prune: left liwan-web:latest: ' + image_prune.LEFT_TAG, self.lines)

    def test_a_dangling_image_is_ignored(self):
        self.daemon.image('<none>', '<none>', 'c')
        self.prune()
        self.assertEqual(self.daemon.removals(), [])

    def test_a_failed_removal_is_a_candidate_again_on_the_next_run(self):
        self.release_images(ANCIENT, 'c', 'c')
        self.daemon.fail['image-rm'] = (1, 'Error response from daemon: unexpected')
        self.daemon.fail_once.add('image-rm')
        first = self.prune()
        self.assertEqual(len(first.failures), 1)
        self.assertEqual(len(first.left), 1)
        (reference,) = first.left
        self.assertTrue(first.holds_record([reference]))
        second = self.prune()
        self.assertEqual(second.failures, [])
        self.assertEqual(self.daemon.references(), [])
        self.assertFalse(second.holds_record([reference]))


class SafetyTest(PruneCase):
    def populate(self):
        self.release_images(ANCIENT, 'c', 'c')
        self.release_images(OLDER, 'd', 'd')
        self.daemon.image('liwan-odoo', 'latest', 'e')
        self.daemon.container('liwan-shared-staging-odoo-1', 'd', 'running')
        self.daemon.container(f'{PROJECT}-effect-0123abcd-observe-9f', 'c', 'created')
        for name in THIRD_PARTY:
            self.daemon.image(name, '16', 'f')

    def assert_only_safe_commands(self):
        self.assertTrue(self.daemon.calls)
        for call in self.daemon.calls:
            if call[0] == 'python3':
                self.assertEqual(call[-1], '--print-builds')
                continue
            self.assertIn(call[:2] if call[:2] != ['docker', 'image'] else call[:3], ALLOWED_SHAPES, call)
            self.assertFalse([word for word in call if word in FORBIDDEN_WORDS], call)

    def test_no_command_prunes_forces_or_touches_a_volume(self):
        self.populate()
        self.prune()
        self.prune(dry_run=True)
        self.daemon.fail['image-rm'] = (1, 'refused')
        self.release_images('7' * 40, 'a', 'a')
        self.prune()
        self.assert_only_safe_commands()

    def test_the_only_commands_are_the_listed_shapes(self):
        self.populate()
        self.prune()
        self.assertEqual(sorted({tuple(call[:3]) if call[1] == 'image' else tuple(call[:2]) for call in self.daemon.calls}),
                         [('docker', 'image', 'ls'), ('docker', 'image', 'rm'), ('docker', 'inspect'), ('docker', 'ps'),
                          ('docker', 'rm'), ('python3', '-B')])

    def test_a_removal_names_exactly_one_reference_of_a_build_with_a_commit_tag_or_a_digest(self):
        self.populate()
        self.prune()
        self.assertTrue(self.daemon.removals())
        for reference in self.daemon.removals():
            by_digest = '@' in reference
            repository, value = reference.split('@') if by_digest else reference.rsplit(':', 1)
            self.assertIn(repository, {f'{REGISTRY}/liwan-odoo', 'liwan-odoo'})
            self.assertRegex(value, r'^sha256:[0-9a-f]{64}$' if by_digest else r'^[0-9a-f]{40}$')


class DryRunTest(PruneCase):
    def populate(self):
        self.release_images(ANCIENT, 'c', 'c')
        self.release_images(OLD, 'd', 'd')
        self.daemon.image('liwan-web', OLDER, 'e')
        self.daemon.container(f'{PROJECT}-effect-0123abcd-observe-9f', 'e', 'created')
        self.daemon.container('pinned', 'c', 'exited')

    def test_a_dry_run_removes_nothing_and_says_what_a_real_run_removes(self):
        self.populate()
        dry = self.prune(dry_run=True)
        self.assertEqual(self.daemon.removals() + self.daemon.container_removals(), [])
        self.assertEqual(len(self.daemon.images), 5)
        self.assertEqual(len(self.daemon.containers), 2)
        planned = [line.removeprefix('image prune: would remove ') for line in self.lines if line.startswith('image prune: would remove ')]
        self.lines.clear()
        real = self.prune()
        self.assertEqual(dry.removed, real.removed)
        self.assertEqual(dry.containers_removed, real.containers_removed)
        self.assertEqual(sorted(planned), sorted([*real.removed, 'stale container ' + real.containers_removed[0]]))
        self.assertEqual(self.daemon.removals(), real.removed)
        self.assertEqual(real.removed, [f'liwan-web:{OLDER}'])  # the stale container's image goes once the container does

    def test_a_dry_run_issues_only_reads(self):
        self.populate()
        self.prune(dry_run=True)
        for call in self.daemon.calls:
            self.assertNotIn(call[:2], (['docker', 'rm'],))
            self.assertNotEqual(call[:3], ['docker', 'image', 'rm'])


class StaleContainerTest(PruneCase):
    def test_only_an_old_created_one_off_effect_container_of_the_project_is_removed(self):
        self.daemon.image('liwan-odoo', ANCIENT, 'c')
        self.daemon.image('liwan-odoo', OLDER, 'd')
        stale = f'{PROJECT}-effect-0123abcd-observe-9f'
        self.daemon.container(stale, 'c', 'created')
        for name, kwargs in (
                ('young', dict(name=f'{PROJECT}-effect-0123abcd-install', status='created', age=timedelta(hours=1, minutes=59))),
                ('exited', dict(name=f'{PROJECT}-effect-1123abcd-install', status='exited')),
                ('running', dict(name=f'{PROJECT}-effect-2123abcd-install', status='running')),
                ('other project', dict(name=f'{PROJECT}-effect-3123abcd-install', status='created', project='liwan-other')),
                ('no oneoff label', dict(name=f'{PROJECT}-effect-4123abcd-install', status='created', oneoff='')),
                ('oneoff false', dict(name=f'{PROJECT}-effect-5123abcd-install', status='created', oneoff='False')),
                ('not an effect', dict(name=f'{PROJECT}-odoo-run-6123abcd', status='created')),
                ('short attempt id', dict(name=f'{PROJECT}-effect-7123abc-install', status='created')),
                ('another prefix', dict(name=f'x{PROJECT}-effect-8123abcd-install', status='created'))):
            with self.subTest(name):
                kwargs = dict(kwargs)
                self.daemon.container(kwargs.pop('name'), 'd', **kwargs)
        result = self.prune()
        self.assertEqual(self.daemon.container_removals(), [stale])
        self.assertEqual(self.daemon.calls[[call[:2] for call in self.daemon.calls].index(['docker', 'rm'])], ['docker', 'rm', stale])
        self.assertEqual(result.containers_removed, [stale])
        self.assertEqual(self.daemon.removals(), [f'liwan-odoo:{ANCIENT}'])  # its image was only pinned by that container
        self.assertEqual(len(self.daemon.containers), 9)

    def test_a_container_without_a_readable_age_is_never_removed(self):
        self.daemon.image('liwan-odoo', ANCIENT, 'c')
        self.daemon.container(f'{PROJECT}-effect-0123abcd-observe-9f', 'c', 'created')
        self.daemon.containers[0]['Created'] = '0001-01-01 00:00:00'
        self.prune()
        self.assertEqual(self.daemon.container_removals(), [])
        self.assertEqual(self.daemon.removals(), [])

    def test_a_stale_container_that_cannot_be_removed_keeps_its_image(self):
        self.daemon.image('liwan-odoo', ANCIENT, 'c')
        self.daemon.container(f'{PROJECT}-effect-0123abcd-observe-9f', 'c', 'created')
        self.daemon.fail['rm'] = (1, 'Error response from daemon: busy')
        result = self.prune()
        self.assertEqual(result.containers_removed, [])
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(self.daemon.removals(), [])
        self.assertEqual(result.left, {f'liwan-odoo:{ANCIENT}': image_prune.LEFT_CONTAINER})
        self.assertTrue(result.images_checked)


class FailureTest(PruneCase):
    def populate(self):
        self.release_images(ANCIENT, 'c', 'c')
        self.daemon.container('anything', 'd', 'exited')

    def test_a_failing_read_stops_the_run_without_removing_anything_or_raising(self):
        for key in ('ps', 'inspect', 'image-ls', 'pins'):
            with self.subTest(key):
                self.daemon = FakeDocker(BUILDS)
                self.lines.clear()
                self.populate()
                self.daemon.fail[key] = (1, 'Cannot connect to the Docker daemon')
                result = self.prune()
                self.assertEqual(self.daemon.removals(), [])
                self.assertEqual(len(result.failures), 1)
                self.assertFalse(result.images_checked)
                self.assertTrue(result.holds_record([f'liwan-odoo:{ANCIENT}']))
                self.assertTrue([line for line in self.lines if 'left for the next run' in line])

    def test_an_empty_keep_set_is_refused_before_any_command(self):
        self.populate()
        self.daemon.container('stale', 'f', 'created', age=timedelta(hours=5))
        self.daemon.container('effect', 'g', 'created', age=timedelta(hours=5))
        result = self.prune(keep=())
        self.assertEqual(self.daemon.calls, [])
        self.assertEqual(self.daemon.removals(), [])
        self.assertEqual(result.failures, ['no kept release is known on this host'])
        self.assertEqual((result.removed, result.containers_removed), ([], []))
        self.assertFalse(result.images_checked)
        self.assertTrue(result.holds_record([f'liwan-odoo:{ANCIENT}']))
        self.assertTrue([line for line in self.lines if 'no kept release is known' in line and 'left for the next run' in line])

    def test_a_timeout_is_a_recorded_failure(self):
        self.populate()
        self.daemon.fail['image-ls'] = (TIMED_OUT, '')
        result = self.prune()
        self.assertEqual(result.failures, ['docker image ls timed out'])
        self.assertEqual(self.daemon.removals(), [])

    def test_a_command_that_cannot_start_never_raises(self):
        self.populate()
        for error in (FileNotFoundError('docker'), PermissionError('docker'), OSError('boom')):
            with self.subTest(type(error).__name__):
                self.daemon.raises = error
                result = self.prune()
                self.assertEqual(result.failures, ['docker ps could not run'])
                self.assertFalse(result.images_checked)

    def test_a_timed_out_or_refused_removal_is_recorded_and_the_rest_still_go(self):
        self.release_images(ANCIENT, 'c', 'c')
        self.release_images(OLDER, 'd', 'd')
        self.daemon.fail['image-rm'] = (TIMED_OUT, '')
        self.daemon.fail_once.add('image-rm')
        result = self.prune()
        self.assertEqual(len(self.daemon.removals()), 4)
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(len(result.removed), 3)
        self.assertEqual(len(result.left), 1)

    def test_a_container_that_cannot_be_described_fails_the_step(self):
        self.populate()
        self.daemon.container('vanished', 'e')
        self.daemon.unreadable.add(self.daemon.containers[-1]['Id'])
        result = self.prune()
        self.assertEqual(self.daemon.removals(), [])
        self.assertFalse(result.images_checked)

    def test_an_unusable_list_of_builds_removes_nothing(self):
        for builds in ('', 'ghcr.io/x\n', '-\t-bad\tx\n', '-\t\tx\n'):
            with self.subTest(builds):
                self.daemon = FakeDocker(builds)
                self.populate()
                result = self.prune()
                self.assertEqual(self.daemon.removals(), [])
                self.assertFalse(result.images_checked)

    def test_an_unreadable_image_line_removes_nothing(self):
        self.populate()
        self.daemon.images[0]['ID'] = 'abc123'
        result = self.prune()
        self.assertEqual(self.daemon.removals(), [])
        self.assertFalse(result.images_checked)


class RecordTest(unittest.TestCase):
    def test_a_record_stays_while_an_image_of_it_is_left_or_the_images_were_not_inspected(self):
        done = image_prune.PruneResult(False, images_checked=True, left={'liwan-odoo:x': 'why'})
        self.assertTrue(done.holds_record(['a', 'liwan-odoo:x']))
        self.assertFalse(done.holds_record(['a']))
        self.assertFalse(done.holds_record([]))
        self.assertTrue(image_prune.PruneResult(False).holds_record([]))


class HostKeepTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.releases = self.root / 'releases'
        self.releases.mkdir()

    def pool_state(self, pool: str, **files) -> None:
        state = self.root / 'pools' / pool / 'state'
        state.mkdir(parents=True)
        for name, value in files.items():
            write_json(state / f'{name}.json', value)

    def test_every_pool_and_every_release_folder_is_kept(self):
        plan = pools.Plan(ids=('a', 'b', 'c'), owner='a', order=('a', 'b', 'c'), root=self.root / 'pools')
        self.pool_state('a', served={'commit': NEW})
        self.pool_state('b', served={'commit': OLD}, run={'commit': OLDER, 'previous': {'commit': ANCIENT}})
        self.pool_state('c')
        for name in ('1' * 40, '2' * 40 + '.partial', '3' * 40 + '.tar', 'notes', '4' * 39, '5' * 40 + '.bak'):
            (self.releases / name).mkdir()
        keep = image_prune.host_kept_commits(plan, self.releases, re.compile(r'^([0-9a-f]{40})(\.partial|\.tar)?$'))
        self.assertEqual(keep, {NEW, OLD, OLDER, ANCIENT, '1' * 40, '2' * 40, '3' * 40})

    def test_a_second_pool_keeps_the_images_of_its_commit(self):
        daemon = FakeDocker(BUILDS)
        daemon.image('liwan-odoo', OLDER, 'c')  # served by the second pool only
        daemon.image('liwan-odoo', ANCIENT, 'd')
        plan = pools.Plan(ids=('a', 'b'), owner='a', order=('a', 'b'), root=self.root / 'pools')
        self.pool_state('a', served={'commit': NEW})
        self.pool_state('b', served={'commit': OLDER})
        keep = image_prune.host_kept_commits(plan, self.releases, re.compile(r'^([0-9a-f]{40})$'))
        image_prune.prune_images(daemon, keep=keep, project=PROJECT, checkout=SERVED_CHECKOUT, dry_run=False,
                                 log=lambda _: None, now=lambda: NOW)
        self.assertEqual(daemon.removals(), [f'liwan-odoo:{ANCIENT}'])


class ManualCommandTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.paths = Paths(config_root=self.root / 'etc', state_root=self.root / 'state', releases=self.root / 'releases',
                           current=self.root / 'current')
        self.paths.config_root.mkdir()
        config = self.paths.config_root / 'staging.env'
        config.write_text(''.join(f'{key}=x\n' for key in (
            'LIWAN_SHARED_ENV_FILE', 'LIWAN_RELEASE_PG_DUMP', 'LIWAN_RELEASE_PG_HOST', 'LIWAN_RELEASE_CONTROL_PG_HOST',
            'LIWAN_RELEASE_ODOO_DATA_DIR', 'LIWAN_RELEASE_DISK_PATH')) + f'LIWAN_RELEASE_PROJECT={PROJECT}\n')
        config.chmod(0o600)
        (self.paths.releases / NEW).mkdir(parents=True)
        (self.paths.releases / OLD).mkdir()  # a release folder keeps its images even when no pool serves it any more
        self.paths.current.symlink_to(self.paths.releases / NEW)
        state = self.paths.state_root / 'staging' / 'pools' / 'default' / 'state'
        state.mkdir(parents=True)
        write_json(state / 'served.json', {'commit': NEW})
        self.daemon = FakeDocker(BUILDS)
        self.daemon.image('liwan-odoo', ANCIENT, 'c')
        self.daemon.image('liwan-odoo', OLD, 'd')
        self.daemon.image('liwan-odoo', NEW, 'e')
        self.out = io.StringIO()
        self.log = make_log([], self.out)

    def main(self, *flags):
        return image_prune.main(['--environment', 'staging', *flags], paths=self.paths, runner=self.daemon, log=self.log)

    def test_the_keep_set_is_what_the_host_serves_plus_every_release_folder(self):
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.daemon.removals(), [f'liwan-odoo:{ANCIENT}'])
        self.assertIn('RESULT: image prune complete', self.out.getvalue())

    def test_a_host_that_knows_no_kept_release_deletes_nothing(self):
        (self.paths.state_root / 'staging' / 'pools' / 'default' / 'state' / 'served.json').unlink()
        (self.paths.releases / NEW).rmdir()
        (self.paths.releases / OLD).rmdir()
        self.paths.current.unlink()
        self.paths.current.symlink_to(self.root)  # the link still resolves, but no pool serves anything
        self.assertEqual(self.main(), 4)
        self.assertEqual(self.daemon.calls, [])
        self.assertEqual(self.daemon.removals(), [])
        self.assertIn('RESULT: image prune incomplete', self.out.getvalue())

    def test_a_dry_run_prints_the_removal_and_runs_none(self):
        self.assertEqual(self.main('--dry-run'), 0)
        self.assertEqual(self.daemon.removals(), [])
        self.assertIn(f'would remove liwan-odoo:{ANCIENT}', self.out.getvalue())
        self.assertIn('RESULT: image prune dry run complete', self.out.getvalue())

    def test_a_failed_removal_is_a_failed_exit(self):
        self.daemon.fail['image-rm'] = (1, 'refused')
        self.assertEqual(self.main(), 4)
        self.assertIn('RESULT: image prune incomplete', self.out.getvalue())

    def test_a_running_release_blocks_a_real_run_but_not_a_dry_run(self):
        with Lock(self.paths.state_root / 'lock') as held:
            self.assertTrue(held)
            self.assertEqual(self.main(), 2)
            self.assertEqual(self.daemon.removals(), [])
            self.assertEqual(self.main('--dry-run'), 0)
        self.assertIn('RESULT: refused release_running', self.out.getvalue())

    def test_a_missing_or_open_config_is_refused(self):
        (self.paths.config_root / 'staging.env').chmod(0o644)
        self.assertEqual(self.main(), 2)
        self.assertEqual(self.daemon.calls, [])
        self.assertIn('RESULT: refused config_not_private', self.out.getvalue())

    def test_a_missing_current_link_is_refused(self):
        self.paths.current.unlink()
        self.assertEqual(self.main(), 2)
        self.assertEqual(self.daemon.calls, [])


if __name__ == '__main__':
    unittest.main()
