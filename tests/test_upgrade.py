"""Run with python3 tests/test_upgrade.py. Disposable Git repos, no network or daemon."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class UpgradeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.checkout = self.root / "existing"
        self.env = dict(
            os.environ,
            PATH=f"{self.root}:{os.environ['PATH']}",
            SHORTLIST_BACKUPS=str(self.root / "backup"),
            LOG=str(self.root / "log"),
            GIT_CONFIG_GLOBAL="/dev/null",
            GIT_AUTHOR_NAME="Test",
            GIT_COMMITTER_NAME="Test",
            GIT_AUTHOR_EMAIL="test@local",
            GIT_COMMITTER_EMAIL="test@local",
        )
        self.env.pop("COMPOSE_PROFILES", None)
        self.git("init", "-b", "main")
        (self.source / ".gitignore").write_text(".env\n")
        (self.source / "docker-compose.yml").write_text("old")
        self.git("add", ".")
        self.git("commit", "-m", "old deployment")
        self.git("clone", str(self.source), str(self.checkout))
        (self.checkout / ".env").write_text("KEEP=unchanged\n")
        for name in ["start.sh", "upgrade.sh", "docker-compose.yml", ".env.example"]:
            shutil.copy2(ROOT / name, self.source / name)
        self.git("add", ".")
        self.git("commit", "-m", "upgrade")
        docker = self.root / "docker"
        docker.write_text("""#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
  'compose ps -q postgres') echo pg ;;
  'inspect '*working_dir*) pwd -P ;;
  'inspect '*project*) echo hermes ;;
  'inspect '*Mounts*) echo "${VOLUME:-hermes_shortlist_pgdata}" ;;
  'compose exec '*pg_dump*) [ -z "$FAIL_BACKUP" ] || exit 2; echo dump ;;
  'compose exec '*pg_restore*) grep -q dump && echo 'TABLE DATA public users shortlist' ;;
  'compose config --volumes')
    echo shortlist_pgdata
    if [ -n "$KEY_VOLUME" ]; then echo shortlist_keys; fi ;;
  'compose exec -T api '*provider.key*) printf '%s' "$SERVER_KEY" ;;
  'compose exec -T api '*APP_MASTER_KEY*) exit 1 ;;
  'compose exec -T postgres '*provider_ciphertext*) echo 1 ;;
  'compose config --quiet') exit 0 ;;
  'compose config --format json')
    echo '{
       "volumes":{"shortlist_pgdata":{"name":"hermes_shortlist_pgdata"}},
        "services":{"postgres":{"volumes":[
          {"source":"shortlist_pgdata","target":"/var/lib/postgresql/data"}
        ]}}}' ;;
  'compose up --build --detach --wait') test "$COMPOSE_PROJECT_NAME" = hermes ;;
  'compose exec -T api alembic current') echo head ;;
  *) exit 42 ;;
esac
""")
        docker.chmod(0o700)

    def git(self, *args):
        subprocess.run(
            ["git", *args],
            cwd=self.source,
            env=self.env,
            check=True,
            capture_output=True,
        )

    def upgrade(self, **options):
        return subprocess.run(
            ["sh", str(self.source / "upgrade.sh")],
            cwd=self.checkout,
            env=self.env | options,
            text=True,
            capture_output=True,
        )

    def assert_default_codex(self, directory):
        compose = (directory / "docker-compose.yml").read_text()
        self.assertIn("  codex:\n", compose)
        self.assertNotIn("profiles:", compose)

    def test_codex_launcher_survives_private_checkout(self):
        # The broker re-executes as a different UID after a umask 077 checkout.
        dockerfile = (ROOT / "codex/Dockerfile").read_text()
        self.assertIn("COPY --chmod=0644 broker.py policy.toml /opt/", dockerfile)

    def test_fresh_start(self):
        result = subprocess.run(
            ["./start.sh"],
            cwd=self.source,
            env=self.env | {"COMPOSE_PROJECT_NAME": "hermes"},
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_default_codex(self.source)
        env = (self.source / ".env").read_text()
        self.assertNotIn("COMPOSE_PROFILES", env)
        self.assertIn("LLM_API_KEY=\n", env)
        self.assertIn("MAX_DAILY_REQUESTS=0\n", env)
        self.assertEqual(
            (self.root / "log").read_text().strip(), "compose up --build --detach --wait"
        )

    def test_upgrade(self):
        result = self.upgrade()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_default_codex(self.checkout)
        log = (self.root / "log").read_text()
        self.assertLess(log.index("pg_dump"), log.index("compose up"))
        self.assertEqual((self.checkout / ".env").read_text(), "KEEP=unchanged\n")
        backup = next((self.root / "backup").iterdir())
        self.assertEqual((backup / ".env").read_text(), "KEEP=unchanged\n")
        self.assertTrue((backup / "db.dump").stat().st_size)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
        self.assertIn("Already at", self.upgrade().stdout)

    def test_legacy_codex_profile(self):
        env = self.checkout / ".env"
        env.write_text("KEEP=unchanged\nCOMPOSE_PROFILES=codex\n")
        result = self.upgrade()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("COMPOSE_PROFILES=codex", env.read_text())
        self.assert_default_codex(self.checkout)
        self.assertIn("compose up --build --detach --wait", (self.root / "log").read_text())

    def test_key_backup(self):
        missing = self.upgrade(KEY_VOLUME="1", SERVER_KEY="")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("server key is missing", missing.stderr)
        self.assertEqual((self.checkout / "docker-compose.yml").read_text(), "old")
        ok = self.upgrade(KEY_VOLUME="1", SERVER_KEY="synthetic")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertNotIn("synthetic", ok.stdout + ok.stderr)
        keys = list((self.root / "backup").glob("*/provider.key"))
        self.assertEqual(sorted(key.read_text() for key in keys), ["", "synthetic"])
        self.assertTrue(all(key.stat().st_mode & 0o777 == 0o600 for key in keys))

    def test_fail_closed(self):
        for env in [{"FAIL_BACKUP": "1"}, {"VOLUME": "wrong"}]:
            self.assertNotEqual(self.upgrade(**env).returncode, 0)
            self.assertEqual((self.checkout / "docker-compose.yml").read_text(), "old")
        (self.checkout / "docker-compose.yml").write_text("local changes")
        self.assertNotEqual(self.upgrade().returncode, 0)
        self.assertEqual((self.checkout / "docker-compose.yml").read_text(), "local changes")
        self.assertNotIn("compose up", (self.root / "log").read_text())


if __name__ == "__main__":
    unittest.main()
