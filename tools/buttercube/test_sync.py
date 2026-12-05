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
