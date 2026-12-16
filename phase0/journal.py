"""Lecture publique et mise à jour optimiste d'un arbre Git à un seul fichier."""
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .budget_guard import Blocked, control, require, unique, validate

PUBLIC = "https://github.com/Exiane/ekerapublic.git"
WRITE = "git@github.com:Exiane/ekerapublic.git"
JOURNAL = "phase0-journal"
FILE = "ledger.json"


class GitJournal:
    def __init__(self, remote=PUBLIC):
        self.remote = str(remote)
        require(self.remote == PUBLIC or Path(self.remote).is_absolute(), 23)

    def _git(self, *args, data=None, write=False):
        env = dict(PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
                   GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="phase0", GIT_COMMITTER_NAME="phase0",
                   GIT_AUTHOR_EMAIL="phase0@example.invalid", GIT_COMMITTER_EMAIL="phase0@example.invalid")
        try:
            if write and self.remote == PUBLIC:
                key = Path(self.directory) / "key"
                key.touch(mode=0o600, exist_ok=False)
                key.write_text(os.environ["P0_JOURNAL_DEPLOY_KEY"].strip() + "\n")
                env["GIT_SSH_COMMAND"] = (
                    f"ssh -F /dev/null -o BatchMode=yes -o IdentitiesOnly=yes "
                    f"-o StrictHostKeyChecking=yes -i {key}")
            result = subprocess.run(["git", *args], cwd=self.directory, env=env, input=data,
                                    capture_output=True, timeout=6)
        except (OSError, KeyError, subprocess.SubprocessError):
            raise Blocked(23) from None
        if write:
            return result.returncode == 0
        require(result.returncode == 0, 23)
        return result.stdout

    def _read(self, branch, name):
        self._git("init", "--bare", "-q")
        self._git("fetch", "--quiet", "--no-tags", self.remote, "refs/heads/" + branch)
        head = self._git("rev-parse", "FETCH_HEAD").strip().decode()
        if branch == JOURNAL:
            require(self._git("ls-tree", "--name-only", head) == b"ledger.json\n", 23)
        return head, self._git("show", head + ":" + name)

    def check(self):
        reader = GitJournal(self.remote)
        with TemporaryDirectory() as reader.directory:
            control(reader._read("phase0-control", "CONTROL")[1])

    def _snapshot(self):
        head, raw = self._read(JOURNAL, FILE)
        try:
            book = json.loads(raw, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            raise Blocked(23) from None
        validate(book)
        return head, book

    def read(self):
        with TemporaryDirectory() as self.directory:
            return self._snapshot()[1]

    def update(self, change):
        refused = None
        for _ in range(3):
            with TemporaryDirectory() as self.directory:
                parent, book = self._snapshot()
                require(parent != refused, 23)
                value = change(book)
                validate(book)
                raw = json.dumps(book, sort_keys=True, allow_nan=False).encode() + b"\n"
                blob = self._git("hash-object", "-w", "--stdin", data=raw).strip()
                tree = self._git("mktree", data=b"100644 blob " + blob + b"\tledger.json\n").strip()
                # Un commit distinct même si deux auteurs réservent le même workflow.
                head = self._git("commit-tree", tree, "-p", parent, "-m",
                                 "[skip ci] phase0 " + os.urandom(8).hex()).strip().decode()
                target = WRITE if self.remote == PUBLIC else self.remote
                if self._git("push", target, head + ":refs/heads/" + JOURNAL, write=True):
                    return value
                refused = parent
        raise Blocked(23)
