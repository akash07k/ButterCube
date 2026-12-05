import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which("bash") and shutil.which("git"), "bash and git are required")
class SyncTest(unittest.TestCase):
    def test_rebase_preserves_fork_and_rejects_conflicts_and_concurrent_changes(self):
        workflow = (ROOT / ".github" / "workflows" / "buttercube.yml").read_text(
            encoding="utf-8")
        script = workflow.split("      - name: Rebase main onto upstream\n", 1)[1].split(
            "        run: |\n", 1)[1].split("\n      - ", 1)[0]
        script = textwrap.dedent(script)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            origin, source, checkout, upstream = (
                root / name for name in ("origin.git", "source", "checkout", "upstream"))

            def git(*args):
                return subprocess.run(["git", *map(str, args)], check=True,
                                      capture_output=True, text=True).stdout.strip()

            def commit(repo, message):
                git("-C", repo, "add", ".")
                git("-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "-m", message)
                return git("-C", repo, "rev-parse", "HEAD")

            git("init", "--bare", origin)
            git("init", "-b", "main", source)
            (source / "shared.txt").write_text("base\n", encoding="utf-8")
            commit(source, "base")
            git("-C", source, "remote", "add", "origin", origin)
            git("-C", source, "push", "origin", "HEAD:refs/heads/main")
            git("--git-dir", origin, "symbolic-ref", "HEAD", "refs/heads/main")
            git("clone", source, upstream)
            (upstream / "upstream.txt").write_text("upstream\n", encoding="utf-8")
            upstream_sha = commit(upstream, "upstream change")
            git("-C", upstream, "push", origin, "HEAD:refs/heads/upstream")
            (source / "fork.txt").write_text("fork\n", encoding="utf-8")
            commit(source, "fork change")
            git("-C", source, "push", "origin", "HEAD:refs/heads/main")
            git("clone", origin, checkout)
            git("-C", checkout, "fetch", "origin", "refs/heads/upstream")
            env = {**os.environ, "SYNC_TOKEN": "test-token", "UPSTREAM_SHA": upstream_sha,
                   "GITHUB_OUTPUT": "outputs.txt"}

            def rebase(prefix=""):
                return subprocess.run(["bash", "-c", prefix + script], cwd=checkout, env=env,
                                      capture_output=True, text=True)

            result = rebase()
            self.assertEqual(0, result.returncode, result.stderr)
            rebased = git("--git-dir", origin, "rev-parse", "refs/heads/main")
            self.assertEqual(rebased, git("-C", checkout, "rev-parse", "HEAD"))
            self.assertEqual(upstream_sha, git("-C", checkout, "rev-parse", "HEAD^"))
            self.assertEqual("fork", (checkout / "fork.txt").read_text().strip())
            self.assertEqual("upstream", (checkout / "upstream.txt").read_text().strip())
            self.assertEqual(0, rebase().returncode)
            self.assertEqual(rebased, git("--git-dir", origin, "rev-parse", "refs/heads/main"))

            tree = git("-C", checkout, "rev-parse", "HEAD^{tree}")
            raced = git("-C", checkout, "-c", "user.name=Test", "-c",
                        "user.email=test@example.com", "commit-tree", tree, "-p", rebased,
                        "-m", "concurrent change")
            git("-C", checkout, "push", "origin", f"{raced}:refs/heads/race")
            env.update(RACE_ORIGIN=str(origin), RACE_SHA=raced)
            wrapper = """
git() {
  if [ "$1" = push ]; then
    command git --git-dir="$RACE_ORIGIN" update-ref refs/heads/main "$RACE_SHA"
  fi
  command git "$@"
}
"""
            result = rebase(wrapper)
            self.assertNotEqual(0, result.returncode)
            self.assertEqual(raced, git("--git-dir", origin, "rev-parse", "refs/heads/main"))
            result = rebase()
            self.assertNotEqual(0, result.returncode)
            self.assertIn("main changed after this run started", result.stderr)

            git("-C", checkout, "pull", "--ff-only", "origin", "main")
            (checkout / "shared.txt").write_text("main edit\n", encoding="utf-8")
            main_edit = commit(checkout, "main edit")
            git("-C", checkout, "push", "origin", "HEAD:refs/heads/main")
            git("-C", checkout, "pull", "--ff-only", "origin", "main")
            (upstream / "shared.txt").write_text("upstream edit\n", encoding="utf-8")
            env["UPSTREAM_SHA"] = commit(upstream, "conflicting upstream edit")
            git("-C", upstream, "push", origin, "HEAD:refs/heads/upstream")
            git("-C", checkout, "fetch", "origin", "refs/heads/upstream")
            result = rebase()
            self.assertNotEqual(0, result.returncode)
            self.assertIn("CONFLICT (content): Merge conflict in shared.txt", result.stdout)
            self.assertEqual(main_edit, git("--git-dir", origin, "rev-parse", "refs/heads/main"))

            tree = git("-C", checkout, "rev-parse", f"{main_edit}^{{tree}}")
            merge_commit = git("-C", checkout, "-c", "user.name=Test", "-c",
                               "user.email=test@example.com", "commit-tree", tree,
                               "-p", main_edit, "-p", env["UPSTREAM_SHA"], "-m", "merge")
            git("-C", checkout, "push", "origin", f"{merge_commit}:refs/heads/main")
            merge_checkout = root / "merge-checkout"
            git("clone", origin, merge_checkout)
            result = subprocess.run(["bash", "-c", script], cwd=merge_checkout, env=env,
                                    capture_output=True, text=True)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("Fork history contains merges", result.stderr)
            self.assertEqual(merge_commit, git("--git-dir", origin, "rev-parse", "refs/heads/main"))

    def test_create_update_and_refuse_diverged_branch(self):
        workflow = (ROOT / ".github" / "workflows" / "buttercube.yml").read_text(
            encoding="utf-8")
        script = workflow.split("      - name: Fast-forward upstream branch\n", 1)[1].split(
            "        run: |\n", 1)[1].split("\n      - ", 1)[0]
        script = textwrap.dedent(script)
        git_wrapper = """
git() {
  if [ "$1" = fetch ] && [ "$3" = https://github.com/aaron-gh/SandFly.git ]; then
    command git "$1" "$2" "$TEST_UPSTREAM" "$4"
  else
    command git "$@"
  fi
}
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, upstream, origin, checkout = (
                root / name for name in ("source", "upstream.git", "origin.git", "checkout"))

            def git(*args):
                return subprocess.run(["git", *map(str, args)], check=True,
                                      capture_output=True, text=True).stdout.strip()

            git("init", "--bare", upstream)
            git("init", "--bare", origin)
            git("init", "-b", "master", source)
            git("-C", source, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                "commit", "--allow-empty", "-m", "first")
            first = git("-C", source, "rev-parse", "HEAD")
            git("-C", source, "push", upstream, "HEAD:refs/heads/master")
            git("init", checkout)
            git("-C", checkout, "remote", "add", "origin", origin)
            env = {**os.environ, "SYNC_TOKEN": "test-token", "TEST_UPSTREAM": str(upstream),
                   "GITHUB_OUTPUT": "outputs.txt"}

            def sync():
                return subprocess.run(["bash", "-c", git_wrapper + script], cwd=checkout,
                                      env=env, capture_output=True, text=True)

            for _ in range(2):
                result = sync()
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(first, git("--git-dir", origin, "rev-parse", "refs/heads/upstream"))

            git("-C", source, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                "commit", "--allow-empty", "-m", "second")
            second = git("-C", source, "rev-parse", "HEAD")
            git("-C", source, "push", upstream, "HEAD:refs/heads/master")
            result = sync()
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual(second, git("--git-dir", origin, "rev-parse", "refs/heads/upstream"))

            diverged = root / "diverged.git"
            git("init", "--bare", diverged)
            tree = git("-C", source, "rev-parse", f"{first}^{{tree}}")
            remote_only = git("-C", source, "-c", "user.name=Test", "-c",
                              "user.email=test@example.com", "commit-tree", tree, "-p", first,
                              "-m", "diverged")
            git("-C", source, "push", diverged, f"{remote_only}:refs/heads/upstream")
            git("-C", checkout, "remote", "set-url", "origin", diverged)
            result = sync()
            self.assertNotEqual(0, result.returncode)
            self.assertEqual(remote_only,
                             git("--git-dir", diverged, "rev-parse", "refs/heads/upstream"))


if __name__ == "__main__":
    unittest.main()
