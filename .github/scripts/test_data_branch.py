import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parent


class DataBranchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.origin = root / "origin.git"
        self.seed = root / "seed"
        self.log = root / "gh.log"
        self.env = os.environ.copy()
        self.env.update(
            GH_TOKEN="test-token",
            GITHUB_SERVER_URL="https://github.com",
            GITHUB_REPOSITORY="owner/repo",
            GH_LOG=str(self.log),
            GIT_CONFIG_COUNT="0",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            PATH=f"{root}:{self.env['PATH']}",
        )
        gh = root / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            "echo \"$*\" >> \"$GH_LOG\"\n"
            "if [ \"$2\" = list ]; then\n"
            "  [ \"${GH_PR_EXISTS:-0}\" = 1 ] && echo 42\n"
            "  exit 0\n"
            "fi\n"
            "[ \"$2\" = view ] && { echo \"$GH_VIEW\"; exit 0; }\n"
            "[ \"$2\" = merge ] && exit 0\n"
            "cat >/dev/null\n"
        )
        gh.chmod(0o755)
        self.run_cmd(root, "git", "init", "--bare", str(self.origin))
        self.run_cmd(root, "git", "init", "-b", "main", str(self.seed))
        self.run_cmd(self.seed, "git", "config", "user.name", "Test")
        self.run_cmd(self.seed, "git", "config", "user.email", "test@example.com")
        (self.seed / "data.csv").write_text("initial\n")
        (self.seed / "other.csv").write_text("initial\n")
        (self.seed / "latest").mkdir()
        (self.seed / "latest" / "data.csv").write_text("initial\n")
        self.run_cmd(self.seed, "git", "add", "data.csv", "other.csv", "latest/data.csv")
        self.run_cmd(self.seed, "git", "commit", "-m", "Initial")
        self.run_cmd(self.seed, "git", "remote", "add", "origin", str(self.origin))
        self.run_cmd(self.seed, "git", "push", "-u", "origin", "main")
        self.root = root

    def run_cmd(self, cwd, *args, check=True):
        return subprocess.run(
            args, cwd=cwd, env=self.env, check=check, text=True, capture_output=True
        )

    def checkout(self, name):
        path = self.root / name
        self.run_cmd(self.root, "git", "clone", "-b", "main", str(self.origin), str(path))
        return path

    def prepare(self, path, check=True):
        return self.run_cmd(path, "bash", str(SCRIPTS / "prepare-data-branch.sh"), check=check)

    def publish(self, path):
        return self.run_cmd(
            path, "bash", str(SCRIPTS / "publish-data-branch.sh"), "Data update"
        )

    def test_creates_then_updates_shared_branch_and_pr(self):
        first = self.checkout("first")
        self.prepare(first)
        self.publish(first)
        self.assertFalse(self.log.exists())

        (first / "latest" / "data.csv").write_text("first update\n")
        self.run_cmd(first, "git", "add", "latest/data.csv")
        self.publish(first)
        self.assertIn("pr create", self.log.read_text())

        second = self.checkout("second")
        self.prepare(second)
        self.assertEqual((second / "latest" / "data.csv").read_text(), "first update\n")
        (second / "latest" / "extra.csv").write_text("second update\n")
        self.run_cmd(second, "git", "add", "latest/extra.csv")
        self.env["GH_PR_EXISTS"] = "1"
        self.publish(second)
        self.assertEqual(self.log.read_text().count("pr create"), 1)

        third = self.checkout("third")
        self.prepare(third)
        self.assertEqual((third / "latest" / "data.csv").read_text(), "first update\n")
        self.assertEqual((third / "latest" / "extra.csv").read_text(), "second update\n")
        self.env["GH_PR_EXISTS"] = "0"
        self.publish(third)
        self.assertEqual(self.log.read_text().count("pr create"), 2)

    def test_replaces_squash_merged_data_branch(self):
        first = self.checkout("first")
        self.prepare(first)
        (first / "latest" / "data.csv").write_text("first update\n")
        self.run_cmd(first, "git", "add", "latest/data.csv")
        self.publish(first)

        (self.seed / "latest" / "data.csv").write_text("first update\n")
        self.run_cmd(self.seed, "git", "add", "latest/data.csv")
        self.run_cmd(self.seed, "git", "commit", "-m", "Squash-merged data update")
        self.run_cmd(self.seed, "git", "push")
        second = self.checkout("second")
        self.prepare(second)
        (second / "latest" / "data.csv").write_text("second update\n")
        self.run_cmd(second, "git", "add", "latest/data.csv")
        self.publish(second)

        third = self.checkout("third")
        self.prepare(third)
        self.assertEqual((third / "latest" / "data.csv").read_text(), "second update\n")

    def test_merged_branch_does_not_overwrite_fixes_on_main(self):
        first = self.checkout("first")
        self.prepare(first)
        (first / "latest" / "data.csv").write_text("collected\n")
        self.run_cmd(first, "git", "add", "latest/data.csv")
        self.publish(first)

        # main merges the data branch (merge commit), then fixes the data by hand
        self.run_cmd(self.seed, "git", "fetch", "origin", "automation/data")
        self.run_cmd(self.seed, "git", "merge", "--no-ff", "-m", "Merge data", "FETCH_HEAD")
        (self.seed / "latest" / "data.csv").write_text("repaired on main\n")
        self.run_cmd(self.seed, "git", "commit", "-am", "Repair data")
        self.run_cmd(self.seed, "git", "push")

        second = self.checkout("second")
        self.prepare(second)
        self.assertEqual((second / "latest" / "data.csv").read_text(), "repaired on main\n")

    def test_force_with_lease_rejects_concurrent_branch_update(self):
        first = self.checkout("first")
        self.prepare(first)
        (first / "latest" / "data.csv").write_text("first update\n")
        self.run_cmd(first, "git", "add", "latest/data.csv")
        self.publish(first)

        second = self.checkout("second")
        self.prepare(second)
        (second / "latest" / "data.csv").write_text("second update\n")
        self.run_cmd(second, "git", "add", "latest/data.csv")

        racer = self.root / "racer"
        self.run_cmd(
            self.root, "git", "clone", "--branch", "automation/data", str(self.origin), str(racer)
        )
        self.run_cmd(racer, "git", "config", "user.name", "Test")
        self.run_cmd(racer, "git", "config", "user.email", "test@example.com")
        (racer / "latest" / "concurrent.csv").write_text("concurrent update\n")
        self.run_cmd(racer, "git", "add", "latest/concurrent.csv")
        self.run_cmd(racer, "git", "commit", "-m", "Concurrent update")
        self.run_cmd(racer, "git", "push", "origin", "automation/data")

        result = self.run_cmd(
            second, "bash", str(SCRIPTS / "publish-data-branch.sh"), "Data update", check=False
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stale info", result.stderr)

    def test_conflicting_main_change_fails_before_collection(self):
        first = self.checkout("first")
        self.prepare(first)
        (first / "latest" / "data.csv").write_text("branch change\n")
        self.run_cmd(first, "git", "add", "latest/data.csv")
        self.publish(first)

        (self.seed / "latest" / "data.csv").write_text("main change\n")
        self.run_cmd(self.seed, "git", "add", "latest/data.csv")
        self.run_cmd(self.seed, "git", "commit", "-m", "Main change")
        self.run_cmd(self.seed, "git", "push")
        second = self.checkout("second")
        result = self.prepare(second, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CONFLICT", result.stdout)

    def test_merges_new_main_without_dropping_pending_outputs(self):
        first = self.checkout("first")
        self.prepare(first)
        (first / "latest" / "pending.csv").write_text("pending data\n")
        self.run_cmd(first, "git", "add", "latest/pending.csv")
        self.publish(first)

        (self.seed / "other.csv").write_text("main update\n")
        self.run_cmd(self.seed, "git", "add", "other.csv")
        self.run_cmd(self.seed, "git", "commit", "-m", "Main update")
        self.run_cmd(self.seed, "git", "push")
        second = self.checkout("second")
        self.prepare(second)
        self.assertEqual((second / "latest" / "pending.csv").read_text(), "pending data\n")
        self.assertEqual((second / "other.csv").read_text(), "main update\n")
        self.env["GH_PR_EXISTS"] = "1"
        self.publish(second)

    def test_discards_unstaged_outputs_before_merging_new_main(self):
        collector = self.checkout("collector")
        self.prepare(collector)
        (collector / "data.csv").write_text("selected output\n")
        (collector / "other.csv").write_text("unstaged output\n")
        self.run_cmd(collector, "git", "add", "data.csv")

        (self.seed / "other.csv").write_text("main update\n")
        self.run_cmd(self.seed, "git", "add", "other.csv")
        self.run_cmd(self.seed, "git", "commit", "-m", "Main update")
        self.run_cmd(self.seed, "git", "push")
        self.publish(collector)
        self.assertEqual((collector / "data.csv").read_text(), "selected output\n")
        self.assertEqual((collector / "other.csv").read_text(), "main update\n")

    def test_rejects_code_from_data_branch_before_checkout(self):
        first = self.checkout("first")
        self.prepare(first)
        (first / "data.csv").write_text("unreviewed code\n")
        self.run_cmd(first, "git", "add", "data.csv")
        self.publish(first)

        second = self.checkout("second")
        result = self.prepare(second, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected data branch change", result.stderr)
        self.assertEqual((second / "data.csv").read_text(), "initial\n")

    def test_rejects_symlink_from_data_branch_before_checkout(self):
        first = self.checkout("first")
        self.prepare(first)
        (first / "latest" / "data.csv").unlink()
        (first / "latest" / "data.csv").symlink_to("../data.csv")
        self.run_cmd(first, "git", "add", "latest/data.csv")
        self.publish(first)

        second = self.checkout("second")
        result = self.prepare(second, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unsafe data branch file mode", result.stderr)
        self.assertFalse((second / "latest" / "data.csv").is_symlink())

    def test_rejects_symlink_with_pathspec_metacharacters(self):
        first = self.checkout("first")
        self.prepare(first)
        (first / "latest" / "dataa.csv").write_text("data\n")
        (first / "latest" / "data[ab].csv").symlink_to("../data.csv")
        self.run_cmd(first, "git", "add", "--", "latest")
        self.publish(first)

        second = self.checkout("second")
        result = self.prepare(second, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unsafe data branch file mode", result.stderr)

    def test_preserves_each_collector_data_directory(self):
        first = self.checkout("first")
        self.prepare(first)
        for path in (
            "latest/state.json",
            "app/data/hit_eda/hits.csv",
            "dev/decision_science/impact_of_hits/data/hits.csv",
        ):
            output = first / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text("pending data\n")
            self.run_cmd(first, "git", "add", path)
        self.publish(first)

        second = self.checkout("second")
        self.prepare(second)
        for path in (
            "latest/state.json",
            "app/data/hit_eda/hits.csv",
            "dev/decision_science/impact_of_hits/data/hits.csv",
        ):
            self.assertEqual((second / path).read_text(), "pending data\n")

    def data_pr(self, change):
        """Publish a data branch and return a main checkout plus the branch head."""
        first = self.checkout("first")
        self.prepare(first)
        change(first)
        self.run_cmd(first, "git", "add", "-A")
        self.publish(first)
        sha = self.run_cmd(first, "git", "rev-parse", "HEAD").stdout.strip()
        self.env.update(GH_PR_EXISTS="1", CHECKED_SHA=sha, GH_VIEW=f"{sha} CLEAN",
                        MERGE_ATTEMPTS="2", MERGE_DELAY="0")
        return self.checkout("merger"), sha

    def merge(self, path):
        return self.run_cmd(path, "bash", str(SCRIPTS / "merge-data-pr.sh"), check=False)

    def update_data(self, path):
        (path / "latest" / "data.csv").write_text("update\n")

    def test_merges_checked_commit(self):
        merger, sha = self.data_pr(self.update_data)
        result = self.merge(merger)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"pr merge 42 --repo owner/repo --merge --match-head-commit {sha}", self.log.read_text())

    def test_does_not_merge_when_not_ready(self):
        merger, sha = self.data_pr(self.update_data)
        for view, code in ((f"{sha} BLOCKED", 1), (f"{sha} DIRTY", 1), ("newer CLEAN", 0)):
            with self.subTest(view=view):
                self.env["GH_VIEW"] = view
                self.assertEqual(self.merge(merger).returncode, code)
        self.assertNotIn("pr merge", self.log.read_text())

    def test_does_not_merge_superseded_commit(self):
        merger, _ = self.data_pr(self.update_data)
        self.env["CHECKED_SHA"] = self.run_cmd(merger, "git", "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(self.merge(merger).returncode, 0)
        self.assertNotIn("pr merge", self.log.read_text())

    def test_does_not_merge_code_changes(self):
        merger, _ = self.data_pr(lambda p: (p / "data.csv").write_text("code\n"))
        result = self.merge(merger)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected data branch change", result.stderr)
        self.assertNotIn("pr merge", self.log.read_text())

    def test_does_not_merge_deletions(self):
        merger, _ = self.data_pr(lambda p: (p / "latest" / "data.csv").unlink())
        result = self.merge(merger)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("deletes files", result.stdout)
        self.assertNotIn("pr merge", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
